# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Temporary-share lifecycle for the main window.

One state machine owns the session: create/join, engine start with an isolated
profile, the banner, the invite, the countdown, completion prompting and the
typed end. While a session is active the ordinary run controls are locked, so
the session ends through its own End action and not by a stray Start/Stop.

Consumers: ``hsync_desktop.main_window.window.MainWindow`` (base class).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

from PySide6.QtCore import Qt, QTimer, QUrl, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QWidget,
)

from hsync_desktop.engine import HsyncEngine
from hsync_desktop.file_panel import FilePanel
from hsync_desktop.i18n import register_language_callback, tr
from hsync_desktop.temporary_share.args import (
    build_launch_profile,
    build_temporary_share_args,
)
from hsync_desktop.temporary_share.banner import TemporaryShareBanner
from hsync_desktop.temporary_share.capabilities import probe_temporary_capabilities
from hsync_desktop.temporary_share.dialog import EndShareDialog, InviteDialog
from hsync_desktop.temporary_share.invite import InviteError, encode_invite
from hsync_desktop.temporary_share.model import (
    TemporarySharePlan,
    TemporaryShareSession,
    creator_direction_label,
)
from hsync_desktop.temporary_share.session import (
    SessionError,
    UnsafeCleanup,
    adopt_recovered_session,
    cleanup_orphan,
    cleanup_session,
    create_file_session,
    create_receive_session,
    create_session_in_place,
    discover_orphans,
    remove_created_receive_folder,
    update_marker_phase,
)
from hsync_desktop.temporary_share.wizard import (
    CreateTemporaryShareWizard,
    JoinTemporaryShareWizard,
)

__all__ = ["TemporaryShareMixin"]

# A short quiet period after the evidence settles; new activity invalidates the
# queued prompt instead of letting it fire on a stale pass.
COMPLETION_QUIET_MS = 1500


class TemporaryShareMixin:
    """Session state, banner and end/cleanup flow for the main window."""

    _temporary_session: TemporaryShareSession | None
    _temporary_banner: TemporaryShareBanner
    _temporary_ready: bool
    _temporary_last_signature: tuple[int, int, int, int, int] | None
    _temporary_invite_dialog: InviteDialog | None
    _temporary_state: str
    _temporary_expecting_stop: bool
    _temporary_invite_auto_opened: bool
    _temporary_prompted_cids: set[str]
    _temporary_stop_uncertain: bool
    _temporary_pass_complete: bool
    _temporary_invite_text: str | None
    _temporary_previous_title: str
    _temporary_menu_was_visible: bool
    _temporary_log_was_visible: bool
    _log_pane: Any
    _path_icon_label: Any
    _temporary_prompt_queued: bool
    _temporary_activity_generation: int
    _temporary_prompt_generation: int
    _path_label: Any
    _remote_label: Any
    _sync_dir_icon: Any
    _share_store: Any
    _temporary_last_counters: dict
    _temporary_copy_dialog: QProgressDialog | None
    _temporary_capability_ok: bool
    _update_path_display: Callable[[], None]
    _tray: Any
    _engine: HsyncEngine
    _menu_file: QMenu
    _menu_sync: QMenu
    _file_panel: FilePanel
    _btn_start: QPushButton
    _btn_stop: QPushButton
    _btn_preview_changes: QPushButton
    _act_start: Any
    _act_stop: Any
    _act_preview_changes: Any
    _act_file_send: Any
    _act_file_receive: Any
    _act_file_trash: Any
    _act_trash: Any
    _act_settings: Any
    _shares_button: Any
    _peers_total: int
    _local_path: str
    _set_path: Callable[[str], None]
    _connected: bool
    _p2p_enabled: bool
    _reset_ui_stopped: Callable[[], None]
    _update_menu_state: Callable[[], None]
    _append_desktop_log: Callable[[str, str], None]
    _show_info_banner: Callable[..., None]
    _prepare_engine_run: Callable[..., None]
    _start_engine: Callable[..., bool]
    _enter_running_ui: Callable[[], None]

    def _init_temporary_share(self) -> None:
        """Create the banner, timers and signal wiring (called once)."""
        self._temporary_session = None
        self._temporary_ready = False
        self._temporary_last_signature = None
        self._temporary_invite_dialog = None
        self._temporary_state = "idle"
        self._temporary_expecting_stop = False
        self._temporary_invite_auto_opened = False
        self._temporary_prompted_cids = set()
        self._temporary_stop_uncertain = False
        self._temporary_pass_complete = False
        self._temporary_invite_text = None
        self._temporary_previous_title = ""
        self._temporary_menu_was_visible = True
        self._temporary_log_was_visible = False
        self._temporary_prompt_queued = False
        self._temporary_activity_generation = 0
        self._temporary_prompt_generation = 0
        self._temporary_last_counters = {}
        self._temporary_copy_dialog = None
        self._temporary_capability_ok = False

        widget = cast(QMainWindow, self)
        self._temporary_banner = TemporaryShareBanner(widget.centralWidget())
        central = widget.centralWidget()
        root = cast(QBoxLayout, central.layout()) if central is not None else None
        if root is not None:
            # Below the action bar, above the file/log splitter.
            root.insertWidget(min(root.count(), 1), self._temporary_banner)
        self._temporary_banner.hide()
        self._temporary_banner.invite_requested.connect(self._on_temporary_invite)
        self._temporary_banner.open_folder_requested.connect(self._on_temporary_open_folder)
        self._temporary_banner.end_requested.connect(self._on_temporary_end)

        self._engine.temporary_host_ready.connect(self._on_temporary_host_ready)
        self._engine.sync_completed.connect(self._on_temporary_sync_completed)
        self._engine.peers_changed.connect(self._on_temporary_peers)
        self._engine.file_transferred.connect(self._on_temporary_activity)
        self._engine.process_finished.connect(self._on_temporary_process_finished)
        self._engine.auth_error_occurred.connect(self._on_temporary_auth_blocked)
        self._engine.fingerprint_changed.connect(self._on_temporary_trust_blocked)
        self._engine.stop_timeout.connect(self._on_temporary_stop_timeout)
        self._engine.client_ready.connect(self._on_temporary_client_ready)
        self._engine.status_pass_started.connect(self._on_temporary_pass_started)
        self._engine.status_pass_ended.connect(self._on_temporary_pass_ended)
        register_language_callback(self._retranslate_temporary)
        QTimer.singleShot(0, self._offer_temporary_recovery)
        QTimer.singleShot(0, self._refresh_temporary_capability)

    def _offer_temporary_recovery(self) -> None:
        """Offer cleanup of a share a previous run left behind (never automatic).

        Discovery only reads: the user chooses Delete (safe roots only) or Keep.
        A marker whose roots no longer match is left untouched for inspection.
        """
        try:
            orphans = discover_orphans()
        except OSError:
            return
        if not orphans:
            return
        folder = str(orphans[0].folder)
        box = QMessageBox(cast(QWidget, self))
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(tr("temporary.recovery.title"))
        box.setText(tr("temporary.recovery.text").replace("{folder}", folder))
        continue_button = None
        if any(orphan.continuable for orphan in orphans):
            continue_button = box.addButton(
                tr("temporary.recovery.continue"), QMessageBox.ButtonRole.AcceptRole
            )
        delete = box.addButton(
            tr("temporary.recovery.cleanup"), QMessageBox.ButtonRole.DestructiveRole
        )
        keep = box.addButton(tr("temporary.recovery.keep"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        if continue_button is not None and box.clickedButton() is continue_button:
            candidate = next(orphan for orphan in orphans if orphan.continuable)
            self._continue_recovered_share(candidate)
            return
        if box.clickedButton() is not delete:
            return
        for orphan in orphans:
            try:
                cleanup_orphan(orphan)
            except OSError as exc:
                self._append_desktop_log("WARNING", f"Temporary cleanup failed: {exc}")

    # ── Menu ─────────────────────────────────────────────────────────────

    def _create_temporary_share_menu(self) -> None:
        """Add the temporary workflow as a Sync submenu (before Trash)."""
        self._menu_temporary = self._menu_sync.addMenu(tr("temporary.menu.title"))
        self._act_temporary_create = self._menu_temporary.addAction(tr("temporary.menu.create"))
        self._act_temporary_create.triggered.connect(self._on_temporary_create)
        self._act_temporary_join = self._menu_temporary.addAction(tr("temporary.menu.join"))
        self._act_temporary_join.triggered.connect(self._on_temporary_join)
        self._menu_temporary.addSeparator()
        self._act_temporary_end = self._menu_temporary.addAction(tr("temporary.menu.end"))
        self._act_temporary_end.setEnabled(False)
        self._act_temporary_end.triggered.connect(self._on_temporary_end)

    def _retranslate_temporary(self) -> None:
        if hasattr(self, "_act_temporary_create"):
            self._menu_temporary.setTitle(tr("temporary.menu.title"))
            self._act_temporary_create.setText(tr("temporary.menu.create"))
            self._act_temporary_join.setText(tr("temporary.menu.join"))
            self._act_temporary_end.setText(tr("temporary.menu.end"))
        if hasattr(self, "_temporary_banner"):
            self._temporary_banner.retranslate()
            if self._temporary_session is not None:
                self._render_temporary_banner()

    # ── Create / join ────────────────────────────────────────────────────

    @Slot()
    def _refresh_temporary_capability(self) -> None:
        """Disable the entry points with a reason when the client is too old."""
        problem = self._temporary_capability_problem()
        self._temporary_capability_ok = problem is None
        for action in (
            getattr(self, "_act_temporary_create", None),
            getattr(self, "_act_temporary_join", None),
        ):
            if action is None:
                continue
            action.setEnabled(self._temporary_capability_ok and self._temporary_session is None)
            action.setToolTip(
                tr("temporary.capability.unsupported").replace("{reason}", problem or "")
                if problem
                else ""
            )

    def _temporary_capability_problem(self) -> str | None:
        binary = getattr(self._engine, "binary_path", "") or ""
        capabilities = probe_temporary_capabilities(binary)
        if capabilities.supported:
            return None
        if capabilities.reason == "missing_option" and capabilities.missing_options:
            return "missing " + ", ".join(capabilities.missing_options)
        return capabilities.reason

    def _temporary_preflight_problem(self, plan: TemporarySharePlan) -> str | None:
        """Refuse an unsupported client, an overlapping root or a name collision."""
        engine_direction = plan.direction if plan.role == "host" else plan.participant_direction
        if plan.selection_mode == "files" and engine_direction != "upload-only":
            return tr("temporary.select.error_files_not_allowed")
        if plan.selection_mode == "folder" and plan.receive_folder is None:
            return tr("temporary.select.error_no_folder")
        capability = self._temporary_capability_problem()
        if capability is not None:
            return tr("temporary.preflight.capability").replace("{reason}", capability)
        home = Path.home().resolve()
        roots: list[str] = [self._local_path] if self._local_path else []
        try:
            roots.extend(
                str(share.values.get("path/local", "")) for share in self._share_store.shares()
            )
        except Exception:
            pass
        for raw in roots:
            if not raw:
                continue
            try:
                root = Path(raw).resolve()
            except OSError:
                continue
            if root == home or root in home.parents:
                # A persistent share rooted at home (or above it) would contain
                # the generated folder: never create a temporary share inside it.
                return tr("temporary.preflight.path_conflict")
        if plan.role == "joiner" and plan.share_name:
            try:
                names = {share.name for share in self._share_store.shares()}
            except Exception:
                names = set()
            if plan.share_name in names:
                return tr("temporary.preflight.name_conflict")
        return None

    def _persistent_roots(self) -> list[Path]:
        roots: list[Path] = []
        if self._local_path:
            roots.append(Path(self._local_path))
        try:
            roots.extend(
                Path(str(share.values.get("path/local", "")))
                for share in self._share_store.shares()
                if share.values.get("path/local")
            )
        except Exception:
            pass
        resolved: list[Path] = []
        for root in roots:
            try:
                resolved.append(root.resolve())
            except OSError:
                continue
        return resolved

    @staticmethod
    def _paths_overlap(left: Path, right: Path) -> bool:
        return left == right or left.is_relative_to(right) or right.is_relative_to(left)

    def _confirm_temporary_folder(self, plan: TemporarySharePlan) -> bool:
        """Confirm reuse of a folder already owned by a persistent share."""
        if plan.selection_mode == "files":
            candidate = (Path.home() / "HSYNC Sessions").resolve()
            for root in self._persistent_roots():
                if self._paths_overlap(candidate, root):
                    QMessageBox.critical(
                        cast(QWidget, self),
                        tr("temporary.create.title"),
                        tr("temporary.preflight.path_conflict"),
                    )
                    return False
            return True
        if plan.receive_folder is None:
            return False
        try:
            candidate = plan.receive_folder.resolve()
        except OSError:
            return False
        overlapping = [
            root for root in self._persistent_roots() if self._paths_overlap(candidate, root)
        ]
        if not overlapping:
            return True
        box = QMessageBox(cast(QWidget, self))
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(tr("temporary.create.title"))
        box.setText(tr("temporary.preflight.persistent_folder"))
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes

    @Slot()
    def _on_temporary_create(self) -> None:
        if self._temporary_session is not None:
            self._show_temporary_active_hint()
            return
        initial = Path(self._local_path) if self._local_path else None
        dialog = CreateTemporaryShareWizard(cast(QWidget, self), initial_folder=initial)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        plan = dialog.result_plan()
        if plan is not None:
            self._begin_temporary_session(plan)

    @Slot()
    def _on_temporary_join(self) -> None:
        if self._temporary_session is not None:
            self._show_temporary_active_hint()
            return
        initial = Path(self._local_path) if self._local_path else None
        dialog = JoinTemporaryShareWizard(cast(QWidget, self), initial_folder=initial)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        plan = dialog.result_plan()
        if plan is not None:
            self._begin_temporary_session(plan)

    def _begin_temporary_session(self, plan: TemporarySharePlan) -> None:
        """Create the ephemeral roots and start the engine with its profile."""
        problem = self._temporary_preflight_problem(plan)
        if problem is not None:
            QMessageBox.critical(cast(QWidget, self), tr("temporary.create.title"), problem)
            return
        if not self._confirm_temporary_folder(plan):
            return
        if self._engine.is_running:
            box = QMessageBox(cast(QWidget, self))
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle(tr("temporary.create.title"))
            box.setText(tr("temporary.create.stop_current"))
            box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            box.setDefaultButton(QMessageBox.StandardButton.No)
            if box.exec() != QMessageBox.StandardButton.Yes:
                return
            self._engine.stop_and_wait()
            self._reset_ui_stopped()

        try:
            creator_cid = "" if plan.role == "host" else (plan.creator_cid or "")
            creator_fingerprint = "" if plan.role == "host" else (plan.creator_fingerprint or "")
            share_name = None if plan.role == "host" else plan.share_name
            if plan.selection_mode == "files":
                progress = self._temporary_copy_progress(len(plan.source_paths))
                try:
                    session = create_file_session(
                        plan,
                        creator_cid=creator_cid,
                        creator_fingerprint=creator_fingerprint,
                        share_name=share_name,
                        progress=progress,
                    )
                finally:
                    close_progress = getattr(self, "_temporary_copy_dialog", None)
                    if close_progress is not None:
                        close_progress.close()
                        self._temporary_copy_dialog = None
            else:
                if plan.receive_folder is None:
                    raise SessionError("no folder was selected")
                folder = plan.receive_folder
                engine_direction = (
                    plan.direction if plan.role == "host" else plan.participant_direction
                )
                if folder.exists():
                    session = create_session_in_place(
                        plan,
                        folder,
                        creator_cid=creator_cid,
                        creator_fingerprint=creator_fingerprint,
                        share_name=share_name,
                    )
                elif engine_direction == "upload-only":
                    raise SessionError("the selected folder does not exist")
                else:
                    session = create_receive_session(
                        plan,
                        folder,
                        creator_cid=creator_cid,
                        creator_fingerprint=creator_fingerprint,
                        share_name=share_name,
                        create=True,
                    )
        except (SessionError, OSError) as exc:
            if str(exc) != "cancelled":
                QMessageBox.critical(
                    cast(QWidget, self),
                    tr("temporary.create.title"),
                    tr("temporary.create.error").replace("{reason}", str(exc)),
                )
            return

        self._activate_temporary_session(session)

    def _temporary_copy_progress(self, total_files: int):
        dialog = QProgressDialog(
            tr("temporary.copy.progress"),
            tr("btn.cancel"),
            0,
            max(total_files, 1),
            cast(QWidget, self),
        )
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(0)
        self._temporary_copy_dialog = dialog

        def update(index: int, total: int, source: Path) -> bool:
            dialog.setMaximum(max(total, 1))
            dialog.setValue(index)
            dialog.setLabelText(tr("temporary.copy.file").replace("{name}", source.name))
            QApplication.processEvents()
            return not dialog.wasCanceled()

        return update

    def _activate_temporary_session(
        self, session: TemporaryShareSession, *, adopted: bool = False
    ) -> None:
        """Start an already allocated session with the isolated profile.

        ``adopted`` marks a recovered host whose folder already holds user data:
        a failed start keeps the roots for another recovery instead of deleting
        them.
        """
        self._temporary_previous_path = self._local_path
        self._temporary_session = session
        self._temporary_state = "starting"
        self._temporary_ready = False
        self._temporary_stop_uncertain = False
        self._temporary_expecting_stop = False
        self._temporary_invite_auto_opened = False
        self._temporary_prompted_cids.clear()
        self._temporary_pass_complete = False
        self._temporary_last_signature = None
        self._apply_temporary_file_policy(session)
        try:
            update_marker_phase(session, "prepared")
        except OSError:
            pass
        if not session.is_host and not self._pin_temporary_creator(session):
            self._discard_failed_temporary_session(session, keep_roots=adopted)
            return
        self._prepare_engine_run(str(session.folder), persist_path=False)
        self._p2p_enabled = True
        self._apply_temporary_header()
        args = build_temporary_share_args(session)
        profile = build_launch_profile(session)
        if not self._start_engine(args, profile=profile):
            self._discard_failed_temporary_session(session, keep_roots=adopted)
            return
        self._enter_running_ui()
        self._render_temporary_banner()
        self._temporary_banner.show()
        self._append_desktop_log(
            "INFO",
            tr("temporary.log.started")
            .replace("{role}", tr(f"temporary.role.{session.plan.role}"))
            .replace("{name}", session.share_name),
        )
        self._update_menu_state()

    def _pin_temporary_creator(self, session: TemporaryShareSession) -> bool:
        """Pin the invite's fingerprint in the session's known-peers store.

        The participant runs --p2p-trust strict, so the creator must be pinned
        before the engine starts. The pin is written by the client's own
        ``trust peer add`` subcommand (no client internals imported), into the
        session's isolated state directory, and only the invite fingerprint is
        trusted. A failure aborts the start instead of falling back to TOFU.
        """
        binary = self._engine.binary_path
        if not binary or not session.creator_cid or not session.creator_fingerprint:
            return False
        import os

        from hsync_desktop.engine.cli import add_peer_pin

        env = {key: value for key, value in os.environ.items() if not key.startswith("HSYNC_")}
        env["HSYNC_STATE_DIR"] = str(session.state_dir)
        env["HSYNC_LOCKS_DIR"] = str(session.state_dir / "locks")
        if not add_peer_pin(
            binary,
            session.creator_cid,
            session.share_name,
            session.creator_fingerprint,
            env=env,
        ):
            self._append_desktop_log("ERROR", tr("temporary.log.pin_failed"))
            return False
        return True

    def _discard_failed_temporary_session(
        self, session: TemporaryShareSession, *, keep_roots: bool = False
    ) -> None:
        """The engine never started: remove empty roots, or keep recovered data."""
        self._temporary_session = None
        self._temporary_state = "idle"
        self._file_panel.set_temporary_drop(False)
        self._restore_temporary_header(session)
        try:
            if keep_roots:
                update_marker_phase(session, "stopped")
            else:
                cleanup_session(session)
                remove_created_receive_folder(session)
        except (UnsafeCleanup, OSError) as exc:
            self._append_desktop_log("WARNING", f"Temporary cleanup failed: {exc}")
        self._temporary_banner.hide()
        self._update_menu_state()

    # ── Host readiness / invite ──────────────────────────────────────────

    @Slot(str, str)
    def _on_temporary_host_ready(self, cid: str, fingerprint: str) -> None:
        session = self._temporary_session
        if session is None or not session.is_host or not cid or not fingerprint:
            return
        self._temporary_session = replace(session, creator_cid=cid, creator_fingerprint=fingerprint)
        self._temporary_ready = True
        self._render_temporary_banner()
        self._append_desktop_log("INFO", tr("temporary.log.ready"))
        if not self._temporary_invite_auto_opened:
            self._temporary_invite_auto_opened = True
            self._open_temporary_invite()

    @Slot()
    def _on_temporary_invite(self) -> None:
        session = self._temporary_session
        if session is None or not session.is_host:
            return
        if not self._temporary_ready or not session.creator_fingerprint:
            QMessageBox.information(
                cast(QWidget, self), tr("temporary.invite.title"), tr("temporary.invite.not_ready")
            )
            return
        self._open_temporary_invite()

    def _open_temporary_invite(self) -> None:
        session = self._temporary_session
        if session is None:
            return
        try:
            text = encode_invite(session)
        except InviteError:  # pragma: no cover - guarded by the branch above
            return
        self._temporary_invite_text = text
        self._temporary_invite_dialog = InviteDialog(text, session.plan.code, cast(QWidget, self))
        self._temporary_invite_dialog.exec()
        self._temporary_invite_dialog = None

    @Slot()
    def _on_temporary_open_folder(self) -> None:
        session = self._temporary_session
        if session is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(session.folder)))

    def _apply_temporary_header(self) -> None:
        """Replace persistent-share indicators with the generic temporary surface."""
        window = cast(QMainWindow, self)
        self._temporary_previous_title = window.windowTitle()
        window.setWindowTitle(tr("temporary.window.title"))
        # Hide the persistent chrome where supported; the banner keeps Invite,
        # Open folder and End reachable.
        self._temporary_menu_was_visible = bool(window.menuBar().isVisible())
        window.menuBar().setVisible(False)
        log_pane = getattr(self, "_log_pane", None)
        if log_pane is not None:
            self._temporary_log_was_visible = bool(log_pane.isVisible())
            log_pane.setVisible(False)
        self._path_icon_label.setEnabled(False)
        self._path_label.setEnabled(False)
        self._remote_label.setEnabled(False)
        self._path_label.setText(tr("temporary.window.title"))
        self._path_label.setToolTip(tr("temporary.window.lan"))
        self._path_label.show()
        self._shares_button.setVisible(False)
        self._remote_label.setText(tr("temporary.window.lan"))

    def _restore_temporary_header(self, session: TemporaryShareSession) -> None:
        del session
        window = cast(QMainWindow, self)
        if self._temporary_previous_title:
            window.setWindowTitle(self._temporary_previous_title)
        window.menuBar().setVisible(self._temporary_menu_was_visible)
        log_pane = getattr(self, "_log_pane", None)
        if log_pane is not None:
            log_pane.setVisible(self._temporary_log_was_visible)
        self._path_icon_label.setEnabled(True)
        self._path_label.setEnabled(True)
        self._remote_label.setEnabled(True)
        for widget in (
            getattr(self, "_btn_start", None),
            getattr(self, "_btn_stop", None),
            getattr(self, "_btn_preview_changes", None),
        ):
            if widget is not None:
                widget.setVisible(True)
        self._update_path_display()
        self._shares_button.setVisible(self._share_store.has_shares())

    def _invalidate_temporary_invite(self) -> None:
        """Clear readiness: a stale invite must not be shown or copied."""
        if self._temporary_invite_dialog is not None:
            self._temporary_invite_dialog.reject()
            self._temporary_invite_dialog = None
        self._temporary_invite_text = None

    def _clear_temporary_clipboard(self) -> None:
        """Clear the clipboard only when it still holds this session's invite."""
        invite = self._temporary_invite_text
        self._temporary_invite_text = None
        if not invite:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None and clipboard.text() == invite:
            clipboard.clear()

    def _show_temporary_active_hint(self) -> None:
        QMessageBox.information(
            cast(QWidget, self), tr("temporary.menu.title"), tr("temporary.active.hint")
        )

    # ── Banner / countdown / presence ────────────────────────────────────

    def _render_temporary_banner(self) -> None:
        session = self._temporary_session
        if session is None:
            return
        key = "temporary.direction." + creator_direction_label(session.creator_direction)
        self._temporary_banner.set_state(
            share_name=session.share_name,
            direction_key=key,
            participants=max(getattr(self, "_peers_total", 1) - 1, 0),
            remaining=self._temporary_state_text(),
            is_host=session.is_host,
            is_open=session.plan.is_open,
            path_text=self._temporary_path_text(session),
        )

    def _temporary_path_text(self, session: TemporaryShareSession) -> str:
        if session.plan.selection_mode == "files":
            return tr("temporary.banner.sending_files").replace(
                "{path}", str(session.owned_root or session.folder)
            )
        direction = session.plan.direction
        if direction == "upload-only":
            key = "temporary.banner.sharing"
        elif direction == "download-only":
            key = "temporary.banner.receiving_into"
        else:
            key = "temporary.banner.exchange_folder"
        return tr(key).replace("{path}", str(session.folder))

    def _temporary_state_text(self) -> str:
        if self._temporary_state == "starting":
            return tr("temporary.state.starting")
        if self._temporary_state == "client_exited":
            return tr("temporary.state.client_exited")
        if self._temporary_state == "blocked":
            return tr("temporary.state.blocked")
        if self._temporary_state == "ending":
            return tr("temporary.state.ending")
        if self._temporary_state == "cleanup_failed":
            return tr("temporary.state.cleanup_failed")
        return ""

    @Slot(int, int)
    def _on_temporary_peers(self, connected: int, total: int) -> None:
        del connected
        session = self._temporary_session
        if session is not None:
            if not session.is_host and self._temporary_state == "starting" and total >= 2:
                self._temporary_state = "running"
                self._render_temporary_banner()
            self._temporary_banner.set_participants(max(total - 1, 0))

    @Slot(str, str, int, str)
    def _on_temporary_activity(self, _direction: str, _path: str, _size: int, _id: str) -> None:
        self._temporary_last_signature = None
        self._temporary_activity_generation += 1

    @Slot(dict)
    def _on_temporary_pass_started(self, _meta: dict | None = None) -> None:
        if self._temporary_session is not None:
            self._temporary_pass_complete = False

    @Slot(dict)
    def _on_temporary_pass_ended(self, meta: dict | None = None) -> None:
        if self._temporary_session is None:
            return
        self._temporary_pass_complete = str((meta or {}).get("outcome") or "") == "complete"
        if self._temporary_pass_complete:
            self._queue_temporary_completion_check()

    # ── Completion ───────────────────────────────────────────────────────

    @Slot(dict)
    def _on_temporary_sync_completed(self, counters: dict | None = None) -> None:
        self._temporary_last_counters = dict(counters or {})
        self._queue_temporary_completion_check()

    def _queue_temporary_completion_check(self) -> None:
        if self._temporary_prompt_queued or self._temporary_session is None:
            return
        self._temporary_prompt_queued = True
        self._temporary_prompt_generation = self._temporary_activity_generation
        QTimer.singleShot(COMPLETION_QUIET_MS, self._maybe_prompt_temporary_completion)

    def _maybe_prompt_temporary_completion(self) -> None:  # noqa: C901
        """Prompt only on verified convergence with content and a new device.

        Evidence: a complete serving pass for the current stint, a current
        (non-stale) roster, known zero per-device backlog, non-empty content, and
        at least one connected remote CID not prompted in this session. A later
        convergence of the same CID does not re-arm; a new CID does.
        """
        self._temporary_prompt_queued = False
        if self._temporary_prompt_generation != self._temporary_activity_generation:
            return
        session = self._temporary_session
        if session is None or self._temporary_state != "running":
            return
        if session.is_host and not self._temporary_ready:
            return
        if getattr(self, "_link_down", False):
            return
        counters = getattr(self, "_temporary_last_counters", {})
        if int(counters.get("failed", 0) or 0) > 0:
            return
        if not self._temporary_pass_complete:
            return
        roster = getattr(self, "_group_roster", None)
        if roster is not None:
            if roster.state != "current" or roster.pending_inventory:
                return
        authority = getattr(self, "_presence_authority_cid", "")
        if authority and session.creator_cid and authority != session.creator_cid:
            return
        serving = getattr(self, "_serving_sync_state", None)
        if callable(serving) and serving()[0] != "in_sync":
            return
        devices = getattr(self, "_group_devices", {}) or {}
        self_cid = getattr(self, "_self_cid", "")
        remote_cids = {
            cid
            for cid, device in devices.items()
            if cid != self_cid
            and device.get("connection") == "connected"
            and str(device.get("inventory") or "") == "published"
        }
        if not remote_cids:
            return
        stats = getattr(self, "_device_stats", {}) or {}
        if not remote_cids.issubset(set(stats)):
            return
        new_cids = remote_cids - self._temporary_prompted_cids
        if not new_cids:
            return
        actions = sum(
            int(counters.get(key, 0) or 0)
            for key in ("downloaded", "uploaded", "deleted", "renamed")
        )
        # "Non-empty content" is the verified sync set, never the filtered view.
        if actions <= 0 and int(getattr(self, "_share_total_bytes", 0) or 0) <= 0:
            return
        self._temporary_prompted_cids.update(remote_cids)
        if session.plan.auto_end_after_sync:
            self._end_temporary_session(after_sync=True)
            return
        self._prompt_temporary_converged()

    def _prompt_temporary_converged(self) -> None:
        if self._temporary_session is None:
            return
        box = QMessageBox(cast(QWidget, self))
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(tr("temporary.complete.title"))
        session = self._temporary_session
        text = tr("temporary.complete.text")
        if session is not None:
            text = f"{text}\n\n" + tr("temporary.complete.location").replace(
                "{path}", str(session.folder)
            )
        box.setText(text)
        end = box.addButton(tr("temporary.complete.end"), QMessageBox.ButtonRole.AcceptRole)
        keep = box.addButton(tr("temporary.complete.keep"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        if box.clickedButton() is end:
            self._on_temporary_end()

    # ── End / cleanup ────────────────────────────────────────────────────

    @Slot()
    def _on_temporary_end(self) -> None:
        self._end_temporary_session()

    def _end_temporary_session(self, *, after_sync: bool = False) -> None:
        session = self._temporary_session
        window = cast(QMainWindow, self)
        window.raise_()
        window.activateWindow()
        if session is None or self._temporary_state == "ending":
            return
        # No new drop/mutation is accepted once the end decision is open.
        self._file_panel.set_temporary_drop(
            True, allow_drops=False, allow_mutations=False, staging_dir=None
        )
        if after_sync:
            self._temporary_state = "ending"
            self._stop_temporary_engine()
            if self._temporary_state == "cleanup_failed":
                return
        else:
            dialog = EndShareDialog(
                self._end_summary(session),
                cast(QWidget, self),
                folder=str(session.folder),
                details=self._end_details(),
                folder_owned=session.folder_owned,
            )
            if dialog.exec() != QDialog.DialogCode.Accepted or dialog.choice is None:
                # Cancelled: restore the role's normal drop/mutation policy.
                self._temporary_state = (
                    "running" if self._temporary_ready else self._temporary_state
                )
                self._apply_temporary_file_policy(session)
                return
            self._temporary_state = "ending"
            self._stop_temporary_engine()
            if self._temporary_state == "cleanup_failed":
                return

        try:
            cleanup_session(session)
        except (UnsafeCleanup, OSError) as exc:
            self._temporary_state = "cleanup_failed"
            self._render_temporary_banner()
            self._update_menu_state()
            QMessageBox.warning(
                cast(QWidget, self),
                tr("temporary.end.title"),
                tr("temporary.end.cleanup_failed").replace("{reason}", str(exc)),
            )
            return

        self._clear_temporary_clipboard()
        self._temporary_session = None
        self._temporary_state = "idle"
        self._temporary_ready = False
        self._temporary_last_signature = None
        self._temporary_invite_dialog = None
        self._temporary_prompted_cids.clear()
        self._temporary_banner.hide()
        self._file_panel.set_temporary_drop(False)
        self._restore_temporary_header(session)
        previous = getattr(self, "_temporary_previous_path", "")
        if previous:
            self._set_path(previous)
            self._file_panel.load_local_files(previous)
        self._append_desktop_log(
            "INFO",
            tr("temporary.log.auto_ended") if after_sync else tr("temporary.log.ended"),
        )
        self._update_menu_state()

    def _apply_temporary_file_policy(self, session: TemporaryShareSession) -> None:
        """Receiving roles cannot drop or mutate: their changes would never sync."""
        receiving = session.engine_direction == "download-only"
        staging = (
            session.state_dir / "imports"
            if session.folder_owned
            else session.folder / f".hsync-import-{session.session_id}"
        )
        self._file_panel.set_temporary_drop(
            True,
            allow_drops=not receiving,
            # Delete/trash/rename are disabled in every temporary role,
            # including Exchange; drops/new files/content edits stay enabled.
            allow_mutations=False,
            staging_dir=str(staging),
        )

    def _stop_temporary_engine(self) -> None:
        """Stop the owned client and verify it actually exited before deletion.

        ``stop_and_wait`` only waits a bounded time and the child may outlive it;
        an uncertain stop must keep the session and its marker, never delete.
        """
        session = self._temporary_session
        if session is None:
            return
        imports_stopped = True
        shutdown_imports = getattr(self._file_panel, "shutdown_imports", None)
        if callable(shutdown_imports):
            imports_stopped = bool(shutdown_imports())
        if not imports_stopped:
            self._temporary_state = "cleanup_failed"
            self._render_temporary_banner()
            self._update_menu_state()
            QMessageBox.warning(
                cast(QWidget, self),
                tr("temporary.end.title"),
                tr("temporary.end.stop_unconfirmed"),
            )
            return
        if not self._engine.is_running:
            if self._temporary_stop_uncertain:
                self._temporary_state = "cleanup_failed"
                self._render_temporary_banner()
                self._update_menu_state()
            else:
                try:
                    update_marker_phase(session, "stopped")
                except (OSError, AttributeError):
                    pass
            return
        self._temporary_expecting_stop = True
        self._temporary_stop_uncertain = False
        self._engine.stop_and_wait()
        self._temporary_expecting_stop = False
        if not self._engine.is_running and not self._temporary_stop_uncertain:
            try:
                update_marker_phase(session, "stopped")
            except (OSError, AttributeError):
                pass
        if self._engine.is_running or self._temporary_stop_uncertain:
            self._temporary_state = "cleanup_failed"
            self._render_temporary_banner()
            self._update_menu_state()
            QMessageBox.warning(
                cast(QWidget, self),
                tr("temporary.end.title"),
                tr("temporary.end.stop_unconfirmed"),
            )

    def _end_details(self) -> str:
        files, size, in_flight = self._file_panel.temporary_file_stats()
        details = (
            tr("temporary.end.details")
            .replace("{files}", str(files))
            .replace("{size}", f"{size / (1024 * 1024):.1f}")
        )
        if in_flight:
            details = f"{details}\n" + tr("temporary.end.in_flight").replace(
                "{count}", str(in_flight)
            )
        return details

    def _end_summary(self, session: TemporaryShareSession) -> str:
        key = (
            "temporary.end.summary_snapshot"
            if session.folder_owned
            else "temporary.end.summary_kept"
        )
        return tr(key).replace("{folder}", str(session.owned_root or session.folder))

    def _temporary_prepare_quit(self) -> bool:
        """Quit guard: stop the client, remove only app-owned roots and exit.

        User folders are always kept; the selected-files snapshot is removed.
        Returns False to cancel the quit when shutdown cannot be verified.
        """
        session = self._temporary_session
        if session is None:
            return True
        dialog = EndShareDialog(
            self._end_summary(session),
            cast(QWidget, self),
            folder=str(session.folder),
            details=self._end_details(),
            folder_owned=session.folder_owned,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.choice is None:
            return False
        self._temporary_state = "ending"
        self._file_panel.set_temporary_drop(
            True, allow_drops=False, allow_mutations=False, staging_dir=None
        )
        self._stop_temporary_engine()
        if self._temporary_state == "cleanup_failed":
            return False
        try:
            cleanup_session(session)
        except (UnsafeCleanup, OSError) as exc:
            self._temporary_state = "cleanup_failed"
            self._render_temporary_banner()
            self._update_menu_state()
            QMessageBox.warning(
                cast(QWidget, self),
                tr("temporary.end.title"),
                tr("temporary.end.cleanup_failed").replace("{reason}", str(exc)),
            )
            return False
        self._clear_temporary_clipboard()
        self._temporary_session = None
        self._temporary_state = "idle"
        self._temporary_ready = False
        self._temporary_banner.hide()
        self._file_panel.set_temporary_drop(False)
        self._restore_temporary_header(session)
        return True

    # ── Ordinary-control lock ────────────────────────────────────────────

    def _apply_temporary_lock(self) -> None:  # noqa: C901
        """Apply the temporary state's control set after every menu refresh.

        Start exists only to restart a run that exited unexpectedly; Stop and End
        both enter the typed end flow; every ordinary run/recovery/settings path
        stays disabled until cleanup succeeds.
        """
        active = self._temporary_session is not None
        state = getattr(self, "_temporary_state", "idle")
        if hasattr(self, "_act_temporary_end"):
            self._act_temporary_create.setEnabled(not active and self._temporary_capability_ok)
            self._act_temporary_join.setEnabled(not active and self._temporary_capability_ok)
            self._act_temporary_end.setEnabled(active and state != "ending")
        tray_lock = getattr(getattr(self, "_tray", None), "set_temporary_locked", None)
        if callable(tray_lock):
            tray_lock(active, can_restart=state == "client_exited")
        if not active:
            # The lock disables some ordinary commands that no other refresh path
            # owns; restore them when the session ends.
            for widget in (
                getattr(self, "_act_settings", None),
                getattr(self, "_act_setup_wizard", None),
                getattr(self, "_shares_button", None),
            ):
                if widget is not None:
                    widget.setEnabled(True)
            for widget in (
                getattr(self, "_act_start", None),
                getattr(self, "_act_stop", None),
                getattr(self, "_act_preview_changes", None),
                getattr(self, "_btn_start", None),
                getattr(self, "_btn_stop", None),
                getattr(self, "_btn_preview_changes", None),
            ):
                if widget is not None:
                    widget.setVisible(True)
            return
        can_restart = state == "client_exited"
        can_end = state not in ("starting", "ending")
        for widget in (
            getattr(self, "_act_preview_changes", None),
            getattr(self, "_btn_preview_changes", None),
            getattr(self, "_act_file_send", None),
            getattr(self, "_act_file_receive", None),
            getattr(self, "_act_file_trash", None),
            getattr(self, "_act_file_rename", None),
            getattr(self, "_act_trash", None),
            getattr(self, "_act_settings", None),
            getattr(self, "_act_setup_wizard", None),
            getattr(self, "_shares_button", None),
        ):
            if widget is not None:
                widget.setEnabled(False)
        for widget in (
            getattr(self, "_act_start", None),
            getattr(self, "_btn_start", None),
            getattr(self, "_act_stop", None),
            getattr(self, "_btn_stop", None),
            getattr(self, "_act_preview_changes", None),
            getattr(self, "_btn_preview_changes", None),
        ):
            if widget is not None:
                widget.setVisible(False)
        for widget in (getattr(self, "_act_start", None), getattr(self, "_btn_start", None)):
            if widget is not None:
                widget.setEnabled(can_restart)
        for widget in (getattr(self, "_act_stop", None), getattr(self, "_btn_stop", None)):
            if widget is not None:
                widget.setEnabled(can_end)

    def _continue_recovered_share(self, orphan) -> None:
        """Continue a host recovery with the same folder/state and a new invite."""
        try:
            session = adopt_recovered_session(orphan)
        except (UnsafeCleanup, OSError, ValueError) as exc:
            QMessageBox.warning(
                cast(QWidget, self),
                tr("temporary.recovery.title"),
                tr("temporary.end.cleanup_failed").replace("{reason}", str(exc)),
            )
            return
        problem = self._temporary_preflight_problem(session.plan)
        if problem is not None:
            QMessageBox.critical(cast(QWidget, self), tr("temporary.create.title"), problem)
            return
        if self._engine.is_running:
            box = QMessageBox(cast(QWidget, self))
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle(tr("temporary.create.title"))
            box.setText(tr("temporary.create.stop_current"))
            box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            box.setDefaultButton(QMessageBox.StandardButton.No)
            if box.exec() != QMessageBox.StandardButton.Yes:
                return
            self._engine.stop_and_wait()
            self._reset_ui_stopped()
        self._activate_temporary_session(session, adopted=True)

    def _temporary_orphan_start_blocked(self) -> bool:
        """A kept recovery record blocks normal starts until it is resolved."""
        if self._temporary_session is not None:
            return False
        try:
            orphans = discover_orphans()
        except OSError:
            return False
        candidate = Path(self._local_path).resolve() if self._local_path else None
        overlapping = []
        for orphan in orphans:
            if candidate is None:
                overlapping.append(orphan)
                continue
            folder = orphan.folder
            if candidate == folder or candidate in folder.parents or folder in candidate.parents:
                overlapping.append(orphan)
        if not overlapping:
            return False
        self._show_info_banner(
            tr("temporary.orphan.blocked"),
            kind="warning",
            title=tr("temporary.recovery.title"),
        )
        return True

    def _temporary_start_blocked(self, *, preview: bool = False) -> bool:
        """Route Start after an unexpected exit; refuse every other start path."""
        if self._temporary_session is None:
            return False
        if self._temporary_state == "client_exited" and not preview:
            self._restart_temporary_session()
            return True
        self._show_info_banner(
            tr("temporary.locked.start"), kind="warning", title=tr("temporary.menu.title")
        )
        return True

    def _restart_temporary_session(self) -> None:
        """Restart the owned engine in the same live session (same identity/invite)."""
        session = self._temporary_session
        if session is None or self._temporary_state != "client_exited":
            return
        if self._engine.is_running:
            return
        self._temporary_state = "starting"
        self._temporary_ready = False
        self._temporary_stop_uncertain = False
        self._temporary_expecting_stop = False
        self._apply_temporary_file_policy(session)
        try:
            update_marker_phase(session, "prepared")
        except OSError:
            pass
        self._prepare_engine_run(str(session.folder), persist_path=False)
        self._p2p_enabled = True
        self._apply_temporary_header()
        args = build_temporary_share_args(session)
        profile = build_launch_profile(session)
        if not self._start_engine(args, profile=profile):
            self._temporary_state = "client_exited"
            self._render_temporary_banner()
            self._update_menu_state()
            return
        self._enter_running_ui()
        self._render_temporary_banner()
        self._update_menu_state()
        self._append_desktop_log("INFO", tr("temporary.log.restarted"))

    @Slot()
    def _on_temporary_client_ready(self) -> None:
        session = self._temporary_session
        if session is None:
            return
        try:
            update_marker_phase(session, "client_started")
        except OSError:
            pass

    @Slot(int, str)
    def _on_temporary_process_finished(self, _code: int, _desc: str) -> None:
        """The owned client exited: expected (end) or client_exited/blocked."""
        session = self._temporary_session
        if session is None:
            return
        if self._temporary_expecting_stop or self._temporary_state in (
            "ending",
            "cleanup_failed",
        ):
            return
        self._temporary_ready = False
        self._invalidate_temporary_invite()
        if self._temporary_state == "blocked":
            self._update_menu_state()
            return
        # Auth/trust failures arrive on their own signals and keep precedence;
        # give them one event-loop turn before classifying a plain exit.
        QTimer.singleShot(0, self._classify_temporary_exit)

    def _classify_temporary_exit(self) -> None:
        if self._temporary_session is None:
            return
        if self._temporary_state in ("blocked", "ending", "cleanup_failed"):
            return
        self._temporary_state = "client_exited"
        self._render_temporary_banner()
        self._append_desktop_log("WARNING", tr("temporary.log.client_exited"))
        self._update_menu_state()

    @Slot(str, str)
    def _on_temporary_auth_blocked(self, _message: str = "", _comparison_id: str = "") -> None:
        self._enter_temporary_blocked()

    @Slot(str, str, str, str)
    def _on_temporary_trust_blocked(
        self, _scope: str, _cid: str, _address: str, _fingerprint: str
    ) -> None:
        self._enter_temporary_blocked()

    def _enter_temporary_blocked(self) -> None:
        session = self._temporary_session
        if session is None or self._temporary_expecting_stop:
            return
        if self._temporary_state in ("ending", "cleanup_failed"):
            return
        self._temporary_state = "blocked"
        self._temporary_ready = False
        self._invalidate_temporary_invite()
        self._render_temporary_banner()
        self._append_desktop_log("ERROR", tr("temporary.log.blocked"))
        self._update_menu_state()

    @Slot()
    def _on_temporary_stop_timeout(self) -> None:
        if self._temporary_session is not None:
            self._temporary_stop_uncertain = True
