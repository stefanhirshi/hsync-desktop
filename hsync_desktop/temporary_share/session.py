# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Session folders, ownership and crash recovery for temporary sharing.

Temporary sessions have two kinds of file root:

- a **user-owned folder** chosen for in-place sharing or as a receive/Exchange
  destination; the app never deletes it;
- an **app-owned snapshot** for selected files under
  ``~/HSYNC Sessions/<date time>/files``; End removes that snapshot.

Every session also owns a hidden state directory beside the home
(``.hsync-desktop-share-<id>``) and a marker in the desktop cache. Cleanup is
fail-closed and removes only verified app-owned roots plus the state/marker;
user folders are display/recovery metadata and are never removed.

Consumers: ``hsync_desktop.main_window.temporary_share``.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from hsync_desktop.temporary_share.model import TemporarySharePlan, TemporaryShareSession

__all__ = [
    "FOLDER_PREFIX",
    "SESSIONS_DIRNAME",
    "STATE_PREFIX",
    "OrphanedShare",
    "SessionError",
    "UnsafeCleanup",
    "adopt_recovered_session",
    "cache_dir",
    "cleanup_orphan",
    "cleanup_session",
    "create_file_session",
    "create_receive_session",
    "create_session_in_place",
    "default_downloads_dir",
    "discover_orphans",
    "remove_created_receive_folder",
    "suggested_receive_folder",
    "update_marker_phase",
    "write_marker",
]

FOLDER_PREFIX = "hsync_"
STATE_PREFIX = ".hsync-desktop-share-"
SESSIONS_DIRNAME = "HSYNC Sessions"
MARKER_VERSION = 2
_MAX_MARKERS = 64


class SessionError(RuntimeError):
    """A temporary-share folder could not be created or validated."""


class UnsafeCleanup(RuntimeError):
    """A recovery/cleanup target failed the ownership and identity checks."""


@dataclass(frozen=True, slots=True)
class OrphanedShare:
    """One v2 marker left behind by a previous run that did not clean up."""

    session_id: str
    share_name: str
    folder: Path
    owned_root: Path | None
    state_dir: Path
    marker_path: Path
    created_at: float
    folder_owned: bool
    folder_safe: bool
    owned_safe: bool
    state_safe: bool
    phase: str
    deletable: bool
    role: str
    direction: str
    open: bool
    selection_mode: str
    auto_end_after_sync: bool
    display_label: str
    continuable: bool


def cache_dir() -> Path:
    """The desktop cache directory that holds the recovery markers."""
    try:
        from PySide6.QtCore import QStandardPaths

        location = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
    except Exception:  # pragma: no cover - headless fallback
        location = ""
    if not location:
        base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
        location = str(Path(base) / "hsync-desktop")
    return Path(location)


def default_downloads_dir() -> Path:
    """The platform Downloads directory, with a home fallback."""
    try:
        from PySide6.QtCore import QStandardPaths

        location = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    except Exception:  # pragma: no cover - headless fallback
        location = ""
    if not location:
        location = str(Path.home() / "Downloads")
    return Path(location)


def _new_bucket() -> str:
    return f"{FOLDER_PREFIX}{secrets.token_hex(16)}"


def _safe_state_root(path: Path, *, home: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        return False
    if os.name == "nt" and int(getattr(info, "st_file_attributes", 0)) & 0x400:
        return False
    if ".." in path.parts or path.parent != home or not path.name.startswith(STATE_PREFIX):
        return False
    try:
        if path.resolve() != path:
            return False
    except OSError:
        return False
    if os.path.ismount(path):
        return False
    for current, _dirs, _files in os.walk(path, followlinks=False):
        if current != str(path) and os.path.ismount(current):
            return False
    return True


def _safe_owned_snapshot_root(path: Path, *, home: Path) -> bool:
    """A direct child of the app-owned ``~/HSYNC Sessions`` directory."""
    sessions_parent = (home / SESSIONS_DIRNAME).resolve()
    try:
        info = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        return False
    if os.name == "nt" and int(getattr(info, "st_file_attributes", 0)) & 0x400:
        return False
    if path.parent != sessions_parent or not path.name.startswith("HSYNC "):
        return False
    try:
        if path.resolve() != path:
            return False
    except OSError:
        return False
    return not os.path.ismount(path)


def _identity(path: Path) -> list[int | None]:
    try:
        info = path.lstat()
    except OSError:
        return [None, None]
    return [info.st_dev, info.st_ino]


def _same_identity(path: Path, expected: object) -> bool:
    if not isinstance(expected, list) or len(expected) != 2:
        return False
    try:
        info = path.lstat()
    except OSError:
        return False
    return [info.st_dev, info.st_ino] == expected


def _restrict_windows_acl(path: Path) -> None:
    """Give only the current user full access to an app-owned root on Windows."""
    if os.name != "nt":
        return
    import subprocess
    from getpass import getuser

    result = subprocess.run(
        [
            "icacls",
            str(path),
            "/inheritance:r",
            "/grant:r",
            f"{getuser()}:(OI)(CI)F",
            "/T",
            "/C",
            "/Q",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if result.returncode != 0:
        raise OSError(f"could not restrict the temporary-share ACL: {result.stderr.strip()}")


def _remove_tree(path: Path) -> None:
    if path.is_symlink():
        path.unlink()
        return
    shutil.rmtree(path)


def _new_state_dir(home: Path) -> Path:
    path = home / f"{STATE_PREFIX}{secrets.token_hex(8)}"
    path.mkdir(mode=stat.S_IRWXU)
    _restrict_windows_acl(path)
    return path


def _new_snapshot_root(home: Path, label: str) -> Path:
    parent = home / SESSIONS_DIRNAME
    parent.mkdir(mode=stat.S_IRWXU, exist_ok=True)
    _restrict_windows_acl(parent)
    candidate = parent / label
    suffix = 2
    while candidate.exists():
        candidate = parent / f"{label} ({suffix})"
        suffix += 1
    candidate.mkdir(mode=stat.S_IRWXU)
    _restrict_windows_acl(candidate)
    return candidate


def _new_session(
    plan: TemporarySharePlan,
    *,
    folder: Path,
    owned_root: Path | None,
    folder_owned: bool,
    display_label: str,
    share_name: str,
    creator_cid: str,
    creator_fingerprint: str,
    home: Path,
    cache_root: Path | None,
    folder_created: bool,
) -> TemporaryShareSession:
    session_id = secrets.token_hex(8)
    state_dir = _new_state_dir(home)
    marker_dir = (cache_root or cache_dir()) / "temporary-shares"
    marker_path = marker_dir / f"{session_id}.json"
    session = TemporaryShareSession(
        session_id=session_id,
        plan=plan,
        share_name=share_name,
        folder=folder,
        state_dir=state_dir,
        marker_path=marker_path,
        creator_cid=creator_cid,
        creator_fingerprint=creator_fingerprint,
        created_at=time.time(),
        folder_owned=folder_owned,
        owned_root=owned_root,
        display_label=display_label,
        folder_created=folder_created,
    )
    try:
        write_marker(session, phase="allocated")
    except OSError:
        _remove_tree(state_dir)
        if owned_root is not None and owned_root.exists():
            _remove_tree(owned_root)
        if folder_created and folder.exists():
            try:
                folder.rmdir()
            except OSError:
                pass
        raise
    return session


def _validate_user_folder(folder: Path, *, home: Path, writable: bool) -> Path:
    try:
        resolved = folder.resolve(strict=True)
    except OSError as exc:
        raise SessionError("the chosen folder does not exist") from exc
    if not resolved.is_dir():
        raise SessionError("the chosen path is not a folder")
    if resolved == Path(resolved.anchor) or resolved == home:
        raise SessionError("this folder cannot be used as a temporary-share root")
    app_root = home / SESSIONS_DIRNAME
    if resolved == app_root or app_root in resolved.parents:
        raise SessionError("the app-managed sessions folder cannot be shared")
    if resolved.parent == home and resolved.name.startswith(STATE_PREFIX):
        raise SessionError("the session state folder cannot be shared")
    if writable and not os.access(resolved, os.W_OK | os.X_OK):
        raise SessionError("the chosen folder is not writable")
    return resolved


def create_session_in_place(
    plan: TemporarySharePlan,
    folder: Path,
    *,
    creator_cid: str,
    creator_fingerprint: str,
    home: Path | None = None,
    cache_root: Path | None = None,
    share_name: str | None = None,
) -> TemporaryShareSession:
    """Share an existing folder in place; the folder is never app-owned."""
    base_home = (home or Path.home()).resolve()
    resolved = _validate_user_folder(folder, home=base_home, writable=True)
    return _new_session(
        plan,
        folder=resolved,
        owned_root=None,
        folder_owned=False,
        display_label=resolved.name,
        share_name=share_name or _new_bucket(),
        creator_cid=creator_cid,
        creator_fingerprint=creator_fingerprint,
        home=base_home,
        cache_root=cache_root,
        folder_created=False,
    )


def create_receive_session(
    plan: TemporarySharePlan,
    folder: Path,
    *,
    creator_cid: str,
    creator_fingerprint: str,
    home: Path | None = None,
    cache_root: Path | None = None,
    share_name: str | None = None,
    create: bool = False,
) -> TemporaryShareSession:
    """Receive into a user-owned folder (created on request, never deleted by End)."""
    base_home = (home or Path.home()).resolve()
    folder = Path(folder)
    candidate = folder.expanduser().resolve(strict=False)
    app_root = (base_home / SESSIONS_DIRNAME).resolve()
    if candidate == Path(candidate.anchor) or candidate == base_home:
        raise SessionError("this folder cannot be used as a temporary-share root")
    if candidate == app_root or app_root in candidate.parents:
        raise SessionError("the app-managed sessions folder cannot be shared")
    if candidate.parent == base_home and candidate.name.startswith(STATE_PREFIX):
        raise SessionError("the session state folder cannot be shared")
    created = False
    if not folder.exists():
        if not create:
            raise SessionError("the receive folder does not exist")
        folder.parent.mkdir(mode=stat.S_IRWXU, parents=True, exist_ok=True)
        folder.mkdir(mode=stat.S_IRWXU, parents=False)
        created = True
    resolved = _validate_user_folder(folder, home=base_home, writable=True)
    return _new_session(
        plan,
        folder=resolved,
        owned_root=None,
        folder_owned=False,
        display_label=resolved.name,
        share_name=share_name or _new_bucket(),
        creator_cid=creator_cid,
        creator_fingerprint=creator_fingerprint,
        home=base_home,
        cache_root=cache_root,
        folder_created=created,
    )


def _snapshot_name() -> str:
    return "HSYNC " + time.strftime("%Y-%m-%d %H-%M-%S")


def _copy_snapshot(
    sources: tuple[Path, ...],
    destination: Path,
    progress: Callable[[int, int, Path], bool] | None = None,
) -> None:
    total = 0
    for source in sources:
        try:
            info = source.lstat()
        except OSError as exc:
            raise SessionError(f"a selected file is unavailable: {source.name}") from exc
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise SessionError(f"a selected item is not a regular file: {source.name}")
        if not os.access(source, os.R_OK):
            raise SessionError(f"a selected file is unreadable: {source.name}")
        total += int(info.st_size)
    free = shutil.disk_usage(destination).free
    if total > free:
        raise SessionError("not enough free space for the selected files")
    used: set[str] = set()
    for index, source in enumerate(sources, start=1):
        if progress is not None:
            keep_going = progress(index, len(sources), source)
            if keep_going is False:
                raise SessionError("cancelled")
        name = source.name
        stem, suffix = os.path.splitext(name)
        candidate = name
        suffix_index = 2
        while candidate.casefold() in used or (destination / candidate).exists():
            candidate = f"{stem} ({suffix_index}){suffix}"
            suffix_index += 1
        used.add(candidate.casefold())
        try:
            shutil.copy2(source, destination / candidate)
        except OSError as exc:
            raise SessionError(f"could not copy {source.name}: {exc}") from exc


def create_file_session(
    plan: TemporarySharePlan,
    *,
    creator_cid: str,
    creator_fingerprint: str,
    home: Path | None = None,
    cache_root: Path | None = None,
    share_name: str | None = None,
    label: str | None = None,
    progress: Callable[[int, int, Path], bool] | None = None,
) -> TemporaryShareSession:
    """Copy the selected files into a removable, app-owned snapshot folder."""
    if not plan.source_paths:
        raise SessionError("no files were selected")
    base_home = (home or Path.home()).resolve()
    owned_root = _new_snapshot_root(base_home, label or _snapshot_name())
    files_dir = owned_root / "files"
    files_dir.mkdir(mode=stat.S_IRWXU)
    _restrict_windows_acl(files_dir)
    session = _new_session(
        plan,
        folder=files_dir,
        owned_root=owned_root,
        folder_owned=True,
        display_label=owned_root.name,
        share_name=share_name or _new_bucket(),
        creator_cid=creator_cid,
        creator_fingerprint=creator_fingerprint,
        home=base_home,
        cache_root=cache_root,
        folder_created=False,
    )
    try:
        update_marker_phase(session, "copying")
        _copy_snapshot(plan.source_paths, files_dir, progress)
        update_marker_phase(session, "allocated")
    except BaseException:
        cleanup_session(session)
        raise
    return session


def suggested_receive_folder(
    *, parent: Path | None = None, now: time.struct_time | None = None
) -> Path:
    """A new per-session receive folder under Downloads (not yet created)."""
    base = parent or default_downloads_dir()
    stamp = time.strftime("%Y-%m-%d %H-%M", now or time.localtime())
    candidate = base / f"HSYNC {stamp}"
    if candidate.exists():
        candidate = base / f"HSYNC {time.strftime('%Y-%m-%d %H-%M-%S', now or time.localtime())}"
    index = 2
    while candidate.exists():
        candidate = base / f"HSYNC {stamp} ({index})"
        index += 1
    return candidate


def remove_created_receive_folder(session: TemporaryShareSession) -> None:
    """Remove only an empty receive folder this session created before starting."""
    if session.folder_owned or not session.folder_created:
        return
    try:
        session.folder.rmdir()
    except OSError:
        pass


def write_marker(
    session: TemporaryShareSession,
    *,
    cache_root: Path | None = None,
    phase: str | None = None,
) -> Path:
    """Persist the v2 recovery record atomically (0600); no secrets."""
    marker_dir = cache_root or session.marker_path.parent
    marker_dir.mkdir(parents=True, exist_ok=True, mode=stat.S_IRWXU)
    marker = marker_dir / f"{session.session_id}.json"
    payload = {
        "version": MARKER_VERSION,
        "session_id": session.session_id,
        "share_name": session.share_name,
        "folder": str(session.folder),
        "owned_root": str(session.owned_root) if session.owned_root else None,
        "folder_owned": session.folder_owned,
        "folder_created": session.folder_created,
        "state_dir": str(session.state_dir),
        "display_label": session.display_label,
        "selection_mode": session.plan.selection_mode,
        "auto_end_after_sync": session.plan.auto_end_after_sync,
        "receive_folder": str(session.plan.receive_folder) if session.plan.receive_folder else None,
        "created_at": session.created_at,
        "creator_cid": session.creator_cid,
        "creator_fingerprint": session.creator_fingerprint,
        "role": session.plan.role,
        "direction": session.plan.direction,
        "open": session.plan.is_open,
        "launch_phase": phase or _read_phase(session.marker_path) or "allocated",
        "folder_identity": _identity(session.folder),
        "owned_identity": _identity(session.owned_root) if session.owned_root else None,
        "state_identity": _identity(session.state_dir),
    }
    tmp = marker_dir / f".{session.session_id}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=True, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, marker)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return marker


def update_marker_phase(session: TemporaryShareSession, phase: str) -> None:
    write_marker(session, phase=phase)


def _read_phase(marker_path: Path) -> str | None:
    record = _read_marker(marker_path)
    phase = record.get("launch_phase") if record else None
    return phase if isinstance(phase, str) else None


def _lock_is_free(state_dir: Path, folder: Path) -> bool:
    from hsync_common.filelock import lock_path_for, try_lock, unlock

    lock_path = lock_path_for(state_dir / "locks", str(folder))
    if not lock_path.exists():
        return False
    try:
        fd = os.open(lock_path, os.O_RDWR)
    except OSError:
        return False
    try:
        if not try_lock(fd):
            return False
        unlock(fd)
        return True
    finally:
        os.close(fd)


def cleanup_session(session: TemporaryShareSession, *, home: Path | None = None) -> None:
    """Remove app-owned roots, state and marker; never a user folder."""
    marker = _read_marker(session.marker_path)
    base_home = (home or session.state_dir.parent).resolve()
    expected = marker or {}
    roots: list[tuple[Path, str, bool]] = [(session.state_dir, "state_identity", True)]
    if session.folder_owned:
        owned = session.owned_root or session.folder.parent
        roots.insert(0, (owned, "owned_identity", False))
    for path, key, is_state in roots:
        if not path.exists():
            continue
        if is_state:
            safe = _safe_state_root(path, home=base_home)
        else:
            safe = _safe_owned_snapshot_root(path, home=base_home)
        if not safe:
            raise UnsafeCleanup(f"refusing to delete an unsafe path: {path}")
        if expected and not _same_identity(path, expected.get(key)):
            raise UnsafeCleanup(f"refusing to delete a path that changed identity: {path}")
        _remove_tree(path)
    staging = session.folder / f".hsync-import-{session.session_id}"
    if staging.exists() and not staging.is_symlink():
        _remove_tree(staging)
    try:
        session.marker_path.unlink()
    except FileNotFoundError:
        pass


def adopt_recovered_session(
    orphan: OrphanedShare,
    *,
    home: Path | None = None,
    cache_root: Path | None = None,
) -> TemporaryShareSession:
    """Rebuild a host session over a recovered folder/state with a fresh invite."""
    del home
    if not orphan.continuable:
        raise UnsafeCleanup("the recovered share cannot be continued safely")
    from secrets import token_urlsafe

    from hsync_desktop.temporary_share.model import TemporarySharePlan

    plan = TemporarySharePlan(
        role="host",
        direction=orphan.direction,  # type: ignore[arg-type]
        password="" if orphan.open else token_urlsafe(18),
        share_name=orphan.share_name,
        selection_mode=orphan.selection_mode,  # type: ignore[arg-type]
        receive_folder=orphan.folder if not orphan.folder_owned else None,
        auto_end_after_sync=orphan.auto_end_after_sync,
    )
    session_id = secrets.token_hex(8)
    marker_dir = (cache_root or cache_dir()) / "temporary-shares"
    marker_dir.mkdir(parents=True, exist_ok=True, mode=stat.S_IRWXU)
    session = TemporaryShareSession(
        session_id=session_id,
        plan=plan,
        share_name=orphan.share_name,
        folder=orphan.folder,
        state_dir=orphan.state_dir,
        marker_path=marker_dir / f"{session_id}.json",
        creator_cid="",
        creator_fingerprint="",
        created_at=time.time(),
        folder_owned=orphan.folder_owned,
        owned_root=orphan.owned_root,
        display_label=orphan.display_label,
    )
    write_marker(session, phase="allocated")
    try:
        orphan.marker_path.unlink()
    except FileNotFoundError:
        pass
    return session


def cleanup_orphan(orphan: OrphanedShare, *, home: Path | None = None) -> None:
    """Remove only verified app-owned roots, state and marker; never a user folder."""
    if not orphan.deletable:
        raise UnsafeCleanup("the recovered share cannot prove that no writer is alive")
    base_home = (home or Path.home()).resolve()
    unsafe = False
    if orphan.folder_owned:
        owned = orphan.owned_root or orphan.folder.parent
        if owned.exists():
            if not orphan.owned_safe or not _safe_owned_snapshot_root(owned, home=base_home):
                unsafe = True
            else:
                _remove_tree(owned)
    if orphan.state_dir.exists():
        if not orphan.state_safe or not _safe_state_root(orphan.state_dir, home=base_home):
            unsafe = True
        else:
            _remove_tree(orphan.state_dir)
    staging = orphan.folder / f".hsync-import-{orphan.session_id}"
    if staging.exists() and not staging.is_symlink():
        _remove_tree(staging)
    if unsafe:
        return
    try:
        orphan.marker_path.unlink()
    except FileNotFoundError:
        pass


def discover_orphans(
    cache_root: Path | None = None, *, home: Path | None = None
) -> list[OrphanedShare]:
    """Read v2 recovery records; never deletes or guesses ownership."""
    root = (cache_root or cache_dir()) / "temporary-shares"
    try:
        candidates = sorted(root.glob("*.json"))[:_MAX_MARKERS]
    except OSError:
        return []
    base_home = (home or Path.home()).resolve()
    orphans: list[OrphanedShare] = []
    for marker_path in candidates:
        record = _read_marker(marker_path)
        if record is None or record.get("version") != MARKER_VERSION:
            continue
        try:
            folder = Path(str(record["folder"]))
            state_dir = Path(str(record["state_dir"]))
            session_id = str(record["session_id"])
            share_name = str(record["share_name"])
            created_at = float(record.get("created_at", 0.0))
            folder_owned = record.get("folder_owned") is True
            owned_raw = record.get("owned_root")
            owned_root = Path(str(owned_raw)) if owned_raw else None
            role = str(record.get("role") or "")
            direction = str(record.get("direction") or "")
            is_open = record.get("open") is True
            selection_mode = str(record.get("selection_mode") or "folder")
            auto_end_after_sync = record.get("auto_end_after_sync") is True
            display_label = str(record.get("display_label") or folder.name)
            if selection_mode not in ("folder", "files"):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        if not session_id or marker_path.stem != session_id:
            continue
        state_safe = _safe_state_root(state_dir, home=base_home) and _same_identity(
            state_dir, record.get("state_identity")
        )
        owned_safe = bool(
            owned_root
            and _safe_owned_snapshot_root(owned_root, home=base_home)
            and _same_identity(owned_root, record.get("owned_identity"))
        )
        folder_safe = folder.is_dir()
        phase = str(record.get("launch_phase") or "")
        lock_free = _lock_is_free(state_dir, folder)
        roots_safe = state_safe and (not folder_owned or owned_safe)
        # ``allocated`` and ``copying`` have no client writer yet; a free lock after
        # ``client_started``/``stopped`` proves the writer exited. ``prepared``
        # remains uncertain (spawn may be in flight) and is kept for inspection.
        if phase in ("allocated", "copying"):
            deletable = roots_safe
        elif phase in ("client_started", "stopped"):
            deletable = roots_safe and lock_free
        else:
            deletable = False
        continuable = (
            state_safe
            and folder_safe
            and (not folder_owned or owned_safe)
            and lock_free
            and role == "host"
            and direction in ("upload-only", "download-only", "bidirectional")
        )
        orphans.append(
            OrphanedShare(
                session_id=session_id,
                share_name=share_name,
                folder=folder,
                owned_root=owned_root,
                state_dir=state_dir,
                marker_path=marker_path,
                created_at=created_at,
                folder_owned=folder_owned,
                folder_safe=folder_safe,
                owned_safe=owned_safe,
                state_safe=state_safe,
                phase=phase,
                deletable=deletable,
                role=role,
                direction=direction,
                open=is_open,
                selection_mode=selection_mode,
                auto_end_after_sync=auto_end_after_sync,
                display_label=display_label,
                continuable=continuable,
            )
        )
    orphans.sort(key=lambda orphan: orphan.created_at, reverse=True)
    return orphans


def _read_marker(marker_path: Path) -> dict | None:
    try:
        with open(marker_path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
