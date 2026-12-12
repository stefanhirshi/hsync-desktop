# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
CLI argument builder and helper functions for settings.

Provides functions to build hsync CLI arguments from saved settings
and utility functions to read common settings.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import cast

from hsync_common.defaults import HTTP_TIMEOUT_MAX
from hsync_common.format import bps_to_mbps, mbps_to_bps
from hsync_common.models.trash import resolve_trash_settings
from hsync_common.protocol.pairing import (
    SYNC_DIRECTION_BIDIRECTIONAL,
    SYNC_DIRECTION_DOWNLOAD_ONLY,
    SYNC_DIRECTION_UPLOAD_ONLY,
)
from PySide6.QtCore import QSettings

from hsync_desktop.config import (
    DEFAULT_AUTO_APPLY,
    DEFAULT_AUTOTUNE,
    DEFAULT_BUCKET,
    DEFAULT_DELETION_POLICY,
    DEFAULT_DELTA_ENABLED,
    DEFAULT_DELTA_MIN_FILE_SIZE_KB,
    DEFAULT_DELTA_MIN_FILE_SIZE_P2P_KB,
    DEFAULT_FONT_SCALE,
    DEFAULT_GROUP,
    DEFAULT_HTTP_TIMEOUT,
    DEFAULT_MASS_DELETE_GUARD,
    DEFAULT_MASS_DELETE_PERCENT,
    DEFAULT_MASS_DELETE_THRESHOLD,
    DEFAULT_MAX_INBOUND_SIZE,
    DEFAULT_MAX_WAIT,
    DEFAULT_MIN_FREE_DISK_SPACE,
    DEFAULT_P2P_ENABLED,
    DEFAULT_P2P_FETCH_FROM_PEERS,
    DEFAULT_P2P_NO_MDNS,
    DEFAULT_P2P_PUBLISH_INVENTORY,
    DEFAULT_P2P_RENDEZVOUS_TRANSPORT,
    DEFAULT_P2P_SERVE_BLOCKS,
    DEFAULT_P2P_TRUST,
    DEFAULT_RESYNC_INTERVAL,
    DEFAULT_RETRY_DELAY,
    DEFAULT_SYNC_DIRECTION,
    DEFAULT_TRASH_MAX_SIZE_GB,
    DEFAULT_TRASH_RETENTION_DAYS,
    DELETION_POLICIES,
    FONT_SCALE_COMPACT,
    FONT_SCALE_STANDARD,
    GUI_HTTP_TIMEOUT_MIN,
    GUI_MAX_WAIT_MIN,
    GUI_RETRY_DELAY_MIN,
    MAX_INBOUND_SIZE_MB_MAX,
    MAX_INBOUND_SIZE_MB_MIN,
    MAX_WAIT_MAX,
    MIN_FREE_DISK_SPACE_MB_MAX,
    MIN_FREE_DISK_SPACE_MB_MIN,
    MIN_RESYNC_INTERVAL,
    NOTIFICATION_CATEGORIES,
    RESYNC_MAX,
    RETRY_DELAY_MAX,
    SETTINGS_APP,
    SETTINGS_ORG,
    STABILITY_DELAY_MAX,
)
from hsync_desktop.settings.ignore_rules import extra_ignore_patterns


def secure_config_file() -> None:
    """Restrict the QSettings config file to owner-only access (0600).

    On POSIX systems the native QSettings backend writes a plain-text file under
    ``~/.config`` with umask-derived permissions (typically world-readable
    ``0644``). Secrets are Fernet-encrypted, but the file is still restricted so
    other local users cannot read the configuration. QSaveFile preserves the
    existing file's permissions on subsequent writes, so this only needs to run
    once the file exists (at startup and after the settings dialog saves).
    """
    if os.name != "posix":
        return
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    s.sync()
    path = s.fileName()
    try:
        if path and os.path.exists(path):
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


from hsync_desktop.settings.validators import (
    _validate_bucket,
    _validate_group_name,
    _validate_path,
)
from hsync_desktop.themes import THEME_DARK, THEME_LIGHT, THEME_SYSTEM, detect_system_theme


class InvalidSubdirFilter(ValueError):
    """A saved subfolder filter that cannot be a bucket-relative directory."""


def _relative_subdir(raw: str) -> str | None:
    """Return the bucket-relative subdirectory in *raw*, or None when it is blank.

    The engine's ``--subdir`` is bucket-relative (it prefixes bucket-relative
    paths), so an absolute value would silently match nothing; resolving it (as
    ``_validate_path`` does) is wrong. A non-empty value that cannot be a
    bucket-relative directory raises ``InvalidSubdirFilter`` so the caller fails
    closed instead of widening the sync to the whole bucket. ``.`` and empty components
    are dropped, matching how the engine compares the path.
    """
    rel = raw.replace("\\", "/").strip()
    if not rel:
        return None
    if rel.startswith("/") or (len(rel) >= 2 and rel[1] == ":" and rel[0].isalpha()):
        raise InvalidSubdirFilter(f"Invalid subdirectory filter: {raw}")
    parts = [part for part in rel.split("/") if part and part != "."]
    if not parts or ".." in parts:
        raise InvalidSubdirFilter(f"Invalid subdirectory filter: {raw}")
    return "/".join(parts)


def build_hsync_args(local_path: str, force_dry_run: bool = False) -> list[str]:
    """Read persisted settings and return hsync CLI argument list.

    Args:
        local_path: The local directory path to sync.
        force_dry_run: If True, always add --dry-run flag regardless of settings.

    Returns:
        List of command-line arguments for hsync binary.

    Raises:
        ValueError: If input validation fails.
    """
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    p2p_enabled = bool(s.value("p2p/enabled", DEFAULT_P2P_ENABLED, bool))
    args: list[str] = ["p2p" if p2p_enabled else "server"]
    _append_target_args(args, s, local_path)
    _append_connection_args(args, s, p2p_enabled)
    _append_sync_args(args, s, force_dry_run)
    _append_advanced_args(args, s)
    _append_p2p_args(args, s, p2p_enabled)
    _append_output_args(args, s)

    return args


def _append_target_args(args: list[str], s: QSettings, local_path: str) -> None:
    """Append the bucket and the validated local path."""
    # Validate local_path - must be a valid directory
    if local_path:
        validated_path = _validate_path(local_path)
        if validated_path is None:
            raise ValueError(f"Invalid local path: {local_path}")
        # Additional check: path must exist and be a directory
        if not Path(validated_path).is_dir():
            raise ValueError(f"Local path is not a valid directory: {local_path}")

    # Bucket – use default if not set
    bucket_raw = str(s.value("sync/bucket", DEFAULT_BUCKET, str))
    bucket = bucket_raw or DEFAULT_BUCKET
    validated_bucket = _validate_bucket(bucket)
    if validated_bucket is None:
        validated_bucket = DEFAULT_BUCKET  # Fallback to safe default
    args += ["-b", validated_bucket]

    # Path (validated above)
    if local_path:
        args += ["-p", local_path]


def _append_connection_args(args: list[str], s: QSettings, p2p_enabled: bool) -> None:
    """Append the server connection flags and the shared HTTP timeout."""
    # Connection (server subcommand only). The server endpoint travels on the
    # environment channel (engine.apply_settings_env exports HSYNC_SERVER_URL from
    # the same setting): the client CLI takes the bare host + --port and has no
    # URL flag, so the validated full URL is passed unchanged via env.
    if not p2p_enabled:
        if s.value("connection/insecure", False, bool):
            args.append("--insecure")

        # CA cert - validate it exists if specified
        ca_raw = str(s.value("connection/ca_cert", "", str))
        if ca_raw:
            # Only add if file exists and path is safe
            ca_path = _validate_path(ca_raw, allow_absolute=True)
            if ca_path and Path(ca_path).exists():
                args += ["--ca-cert", ca_path]

    # Validate HTTP timeout is in reasonable range
    http_timeout = cast(int, s.value("connection/http_timeout", DEFAULT_HTTP_TIMEOUT, int))
    http_timeout = max(GUI_HTTP_TIMEOUT_MIN, min(http_timeout, HTTP_TIMEOUT_MAX))
    args += ["--http-timeout", str(http_timeout)]


def _append_sync_args(args: list[str], s: QSettings, force_dry_run: bool) -> None:
    """Append the sync/timing/compression flags."""
    # Sync. Continuous/daemon mode is the client default: only the one-shot
    # opt-out is emitted. A simulation is inherently one-shot: the client must
    # exit after its preview, otherwise the preview's confirm step (a SYNC
    # command) would switch it to a real sync and apply the very changes the
    # setting promises to skip.
    simulation = bool(s.value("sync/dry_run", False, bool))
    if simulation or not s.value("sync/continuous", True, bool):
        args.append("--once")
    _append_timing_args(args, s)
    _append_sync_mode_args(args, s, simulation, force_dry_run)


def _append_timing_args(args: list[str], s: QSettings) -> None:
    """Append the periodic/timing and size-limit flags."""
    resync = cast(int, s.value("sync/resync", DEFAULT_RESYNC_INTERVAL, int))
    resync = max(0, min(resync, RESYNC_MAX))
    if 0 < resync < MIN_RESYNC_INTERVAL:
        resync = MIN_RESYNC_INTERVAL
    # Always explicit, 0 included: omitting the flag would let the client fall
    # back to its own default, so "Disabled" would silently keep running a check
    # every RESYNC_DEFAULT seconds.
    args += ["-i", str(resync)]

    retry_delay = cast(int, s.value("sync/retry_delay", DEFAULT_RETRY_DELAY, int))
    retry_delay = max(GUI_RETRY_DELAY_MIN, min(retry_delay, RETRY_DELAY_MAX))
    args += ["--retry-delay", str(retry_delay)]

    stability_delay = cast(int, s.value("sync/stability_delay", 0, int))
    stability_delay = max(0, min(stability_delay, STABILITY_DELAY_MAX))
    if stability_delay > 0:
        args += ["--stability-delay", str(stability_delay)]

    max_wait = cast(int, s.value("sync/max_wait", DEFAULT_MAX_WAIT, int))
    max_wait = max(GUI_MAX_WAIT_MIN, min(max_wait, MAX_WAIT_MAX))
    args += ["--max-wait-timeout", str(max_wait)]

    min_free = cast(int, s.value("sync/min_free_disk_space", DEFAULT_MIN_FREE_DISK_SPACE, int))
    min_free = max(MIN_FREE_DISK_SPACE_MB_MIN, min(min_free, MIN_FREE_DISK_SPACE_MB_MAX))
    # The CLI takes a size with an explicit unit (a bare number is rejected).
    args += ["--min-free-disk-space", f"{min_free}MB"]

    max_dl = cast(int, s.value("sync/max_inbound_size", DEFAULT_MAX_INBOUND_SIZE, int))
    max_dl = max(MAX_INBOUND_SIZE_MB_MIN, min(max_dl, MAX_INBOUND_SIZE_MB_MAX))
    args += ["--max-inbound-size", str(max_dl)]


def _append_sync_mode_args(
    args: list[str], s: QSettings, simulation: bool, force_dry_run: bool
) -> None:
    """Append the sync-mode, filter, ignore and compression flags."""
    args += ["--deletion-policy", get_deletion_policy()]

    # Trash (ADR-0056): the switch is emitted as ``--no-trash`` and the window as
    # ``--trash-retention``. Both are emitted only once the user stored them, so
    # an installation that never opened the Sync tab keeps honouring
    # ``HSYNC_TRASH_ENABLED``/``HSYNC_TRASH_RETENTION_DAYS`` or the client default.
    if s.contains("sync/trash_enabled") or s.contains("sync/trash_retention"):
        if get_trash_enabled():
            args += ["--trash-retention", str(get_trash_retention_days())]
        else:
            args += ["--no-trash"]
    # Same rule for the budget: an unstored key leaves the cap to the client,
    # which derives a share of the filesystem hosting the store. ``0`` is the
    # dialog's "Auto", so an explicit 0 emits nothing at all.
    if s.contains("sync/trash_max_size_gb"):
        gigabytes = get_trash_max_size_gb()
        if gigabytes > 0:
            args += ["--trash-max-size", f"{gigabytes}GB"]

    sync_dir = get_sync_direction()
    if sync_dir != DEFAULT_SYNC_DIRECTION:
        args += ["--sync-direction", sync_dir]

    _append_filter_args(args, s)
    _append_compression_args(args, s, simulation, force_dry_run)


def _append_filter_args(args: list[str], s: QSettings) -> None:
    """Append the subdirectory filter and extra ignore patterns."""
    # ``--subdir`` is bucket-relative: resolving it (as _validate_path does)
    # would make the filter match nothing, so keep the value relative.
    subdir = _relative_subdir(str(s.value("sync/filter_path", "", str)))
    if subdir:
        args += ["--subdir", subdir]

    # Extra ignore patterns (comma-separated, layered on .hsyncignore)
    for pattern in extra_ignore_patterns(s):
        args += ["--ignore-pattern", pattern]


def _append_compression_args(
    args: list[str], s: QSettings, simulation: bool, force_dry_run: bool
) -> None:
    """Append the compression and dry-run flags."""
    # Read new key; fall back to inverted legacy key for migration
    if s.contains("sync/compression_enabled"):
        compression_on = bool(s.value("sync/compression_enabled", True, bool))
    else:
        compression_on = not bool(s.value("sync/no_compression", False, bool))
    if not compression_on:
        args.append("--no-compression")
    if force_dry_run or simulation:
        args.append("-n")


def _append_advanced_args(args: list[str], s: QSettings) -> None:
    """Append the engine tuning flags."""
    # Advanced tab (engine tuning). Values matching the client default are
    # omitted so the engine keeps its own default/auto behaviour.
    if not s.value("advanced/autotune", DEFAULT_AUTOTUNE, bool):
        args.append("--no-autotune")
    max_concurrent = cast(int, s.value("advanced/max_concurrent_transfers", 0, int))
    max_concurrent = max(0, min(max_concurrent, 20))
    if max_concurrent > 0:
        args += ["--max-concurrent-transfers", str(max_concurrent)]

    if not s.value("advanced/delta_enabled", DEFAULT_DELTA_ENABLED, bool):
        args.append("--no-delta")
    delta_remote_kb = cast(
        int, s.value("advanced/delta_min_file_size_kb", DEFAULT_DELTA_MIN_FILE_SIZE_KB, int)
    )
    if delta_remote_kb != DEFAULT_DELTA_MIN_FILE_SIZE_KB:
        args += ["--delta-min-file-size", str(max(0, delta_remote_kb) * 1024)]
    delta_p2p_kb = cast(
        int, s.value("advanced/delta_min_file_size_p2p_kb", DEFAULT_DELTA_MIN_FILE_SIZE_P2P_KB, int)
    )
    if delta_p2p_kb != DEFAULT_DELTA_MIN_FILE_SIZE_P2P_KB:
        args += ["--delta-min-file-size-p2p", str(max(0, delta_p2p_kb) * 1024)]

    if not s.value("advanced/mass_delete_guard", DEFAULT_MASS_DELETE_GUARD, bool):
        args.append("--no-mass-delete-guard")
    guard_threshold = cast(
        int, s.value("advanced/mass_delete_threshold", DEFAULT_MASS_DELETE_THRESHOLD, int)
    )
    guard_threshold = max(0, min(guard_threshold, 1_000_000))
    args += ["--mass-delete-threshold", str(guard_threshold)]
    guard_percent = cast(
        int, s.value("advanced/mass_delete_percent", DEFAULT_MASS_DELETE_PERCENT, int)
    )
    guard_percent = max(0, min(guard_percent, 100))
    args += ["--mass-delete-percent", str(guard_percent)]


# P2P master trust policies the client accepts (ADR-0040). A stored value
# outside this set comes from a hand-edited settings file and is dropped.
_P2P_TRUST_POLICIES = frozenset({"auto", "ask", "strict"})


def _append_p2p_args(args: list[str], s: QSettings, p2p_enabled: bool) -> None:
    """Append the p2p flags; a no-op in server mode."""
    # p2p
    if p2p_enabled:
        from hsync_common.constants import RDV_TRANSPORTS

        # Transport selector (RFC 8305): how the client reaches every discovery
        # server. The shared vocabulary bounds a hand-edited settings value.
        transport = str(s.value("p2p/rendezvous_transport", DEFAULT_P2P_RENDEZVOUS_TRANSPORT, str))
        if transport not in RDV_TRANSPORTS:
            transport = DEFAULT_P2P_RENDEZVOUS_TRANSPORT
        args += ["--rendezvous-transport", transport]
        port = cast(int, s.value("p2p/port", 0, int))
        port = max(0, min(port, 65535))  # Valid port range
        if port:
            args += ["--listen-port", str(port)]

        # Validate rendezvous timeout (the client names it peer-rendezvous-timeout,
        # so the peer-rendezvous surface is distinct from the rendezvous-server one).
        rendezvous_timeout = cast(int, s.value("p2p/rendezvous_timeout", 10, int))
        rendezvous_timeout = max(5, min(rendezvous_timeout, 60))
        args += ["--peer-rendezvous-timeout", str(rendezvous_timeout)]

        # p2p group: an optional partition key (the client's --group is optional;
        # "no group" is its own partition). An emptied setting must clear the
        # group instead of silently re-applying a group name. Only a missing key
        # falls back to the default group (a fresh install seeds it in the UI).
        grp_raw = str(s.value("p2p/group", DEFAULT_GROUP, str)).strip()
        if grp_raw:
            validated_grp = _validate_group_name(grp_raw)
            args += ["--group", validated_grp or DEFAULT_GROUP]

        if s.value("p2p/prefer_master", False, bool):
            args.append("--prefer-master")
        if s.value("p2p/never_master", False, bool):
            args.append("--never-master")
        trust = str(s.value("p2p/trust", DEFAULT_P2P_TRUST, str))
        args += ["--p2p-trust", trust if trust in _P2P_TRUST_POLICIES else DEFAULT_P2P_TRUST]
        if not s.value("p2p/serve_blocks", DEFAULT_P2P_SERVE_BLOCKS, bool):
            args.append("--no-serve-peer-blocks")
        if not s.value("p2p/fetch_from_peers", DEFAULT_P2P_FETCH_FROM_PEERS, bool):
            args.append("--no-fetch-from-peers")
        if not s.value("p2p/publish_inventory", DEFAULT_P2P_PUBLISH_INVENTORY, bool):
            args.append("--no-publish-inventory")
        # The client refuses --no-mdns without a discovery server (nothing would
        # be left to find peers with), so emit it only while one is configured.
        rendezvous = str(s.value("p2p/rendezvous_server_endpoints", "", str)).strip()
        if s.value("p2p/no_mdns", DEFAULT_P2P_NO_MDNS, bool) and rendezvous:
            args.append("--no-mdns")


def _append_output_args(args: list[str], s: QSettings) -> None:
    """Append bandwidth, deletion, output and log-file flags."""
    # Bandwidth limits
    upload_bps, download_bps = get_bandwidth_limits()
    if upload_bps is not None:
        args += ["--limit-upload", str(upload_bps)]
    if download_bps is not None:
        args += ["--limit-download", str(download_bps)]

    # Always accept the deletion risk – hsync-desktop handles deletion-risk
    # confirmation via its own dialog.
    args.append("--allow-deletions")

    # Output – keep the client's own palette: --color=always forces the SGR
    # sequences over the (non-TTY) pipe so the log panel can render them. The
    # structured events fd, not stdout, is what drives the UI.
    # NOTE: We intentionally NEVER pass -q (quiet) because hsync-desktop needs
    # stdout for the log panel.
    args.append("--color=always")
    if s.value("output/verbose", False, bool):
        args.append("-v")

    # Validate logfile path
    logfile_raw = str(s.value("output/logfile", "", str))
    if logfile_raw:
        validated_logfile = _validate_path(logfile_raw, allow_absolute=True)
        if validated_logfile:
            args += ["--log-file", validated_logfile]


def _drop_option(args: list[str], flag: str, takes_value: bool = False) -> list[str]:
    """Return *args* without *flag* (and its following value when requested)."""
    out: list[str] = []
    i = 0
    while i < len(args):
        if args[i] == flag:
            i += 2 if takes_value else 1
            continue
        out.append(args[i])
        i += 1
    return out


def build_selection_args(
    local_path: str, subdir: str, direction: str, *, dry_run: bool = False
) -> list[str]:
    """Build a one-shot Send/Receive of a subdirectory.

    Starts from :func:`build_hsync_args` and forces a single cycle in a single
    direction scoped to *subdir*, so "Send/Receive now" on a selection never
    changes the persisted continuous flag, sync direction or folder filter.
    ``dry_run=True`` adds ``--dry-run`` for the confirmation preview.
    """
    args = build_hsync_args(local_path)
    args = _drop_option(args, "--once")
    args = _drop_option(args, "--sync-direction", takes_value=True)
    args = _drop_option(args, "--subdir", takes_value=True)
    if direction != "bidirectional":
        # The client rejects --prefer-master with a non-bidirectional
        # --sync-direction (the p2p master always syncs both ways,
        # hsync-client cli.py). build_hsync_args emits --prefer-master from the
        # persisted setting, which the settings dialog only screens for the
        # continuous combination; this transient one-shot override is not, so it
        # must drop the flag itself. A directed one-shot cannot act as a
        # bidirectional master anyway.
        args = _drop_option(args, "--prefer-master")
        args += ["--sync-direction", direction]
    rel = _relative_subdir(subdir)
    if rel:
        args += ["--subdir", rel]
    if dry_run:
        args.append("--dry-run")
    args.append("--once")
    return args


def get_theme_setting() -> str:
    """Return the raw theme preference: ``system``, ``light`` or ``dark``."""
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    return str(s.value("appearance/theme", THEME_SYSTEM, str))


def get_saved_theme() -> str:
    """Return the effective theme name, resolving "system" to the OS scheme."""
    setting = get_theme_setting()
    if setting in (THEME_LIGHT, THEME_DARK):
        return setting
    return detect_system_theme()


def get_saved_font_scale() -> str:
    """Return the saved global font scale ("standard" or "compact")."""
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    value = str(s.value("appearance/font_scale", DEFAULT_FONT_SCALE, str))
    return value if value in (FONT_SCALE_STANDARD, FONT_SCALE_COMPACT) else DEFAULT_FONT_SCALE


def are_notifications_enabled() -> bool:
    """Return whether notifications are enabled."""
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    return bool(s.value("appearance/notifications", True, bool))


def get_enabled_notification_categories() -> frozenset[str]:
    """Return the notification categories the user enabled (default: all)."""
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    return frozenset(
        category
        for category in NOTIFICATION_CATEGORIES
        if bool(s.value(f"appearance/notifications/{category}", True, bool))
    )


def is_log_panel_visible() -> bool:
    """Return whether the log panel should be visible (default: hidden)."""
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    return bool(s.value("appearance/show_log", False, bool))


def is_auto_sync_enabled() -> bool:
    """Return whether auto-sync on startup is enabled (default: disabled)."""
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    return bool(s.value("sync/auto_sync", False, bool))


def is_auto_apply_enabled() -> bool:
    """Return whether a plan is applied without confirmation (default: enabled).

    Applies to the plan only: a plan that deletes anything still asks, and so
    does the first plan of the installation (see
    ``has_seen_plan_confirmation``), so this setting never removes the
    confirmation on a destructive run nor the one that introduces the dialog.
    """
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    return bool(s.value("sync/auto_apply", DEFAULT_AUTO_APPLY, bool))


def has_seen_plan_confirmation() -> bool:
    """Return whether a plan confirmation was already shown (default: not yet).

    *Apply changes that delete nothing* skips the dialog only once this is true:
    the first plan of the installation is always confirmed, so the default-on
    setting cannot hide what the dialog reports.
    """
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    return bool(s.value("ui/plan_confirmation_seen", False, bool))


def mark_plan_confirmation_seen() -> None:
    """Record that the plan confirmation was shown (``has_seen_plan_confirmation``)."""
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    s.setValue("ui/plan_confirmation_seen", True)


def get_trash_enabled() -> bool:
    """Return whether applied deletions keep their bytes (default: on).

    ``sync/trash_enabled`` is written by the Settings dialog's switch; an
    installation that never saved it keeps honouring ``HSYNC_TRASH_ENABLED``.
    """
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    if s.contains("sync/trash_enabled"):
        return bool(s.value("sync/trash_enabled", True, bool))
    raw = os.environ.get("HSYNC_TRASH_ENABLED", "")
    return resolve_trash_settings(enabled=raw).enabled


def get_trash_retention_days() -> int:
    """Return the stored trash window in days (default: the shared 30).

    ``sync/trash_retention`` is written by the Settings dialog; the window is
    always at least one day, because "off" is the switch's job (ADR-0056).
    """
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    try:
        days = cast(int, s.value("sync/trash_retention", DEFAULT_TRASH_RETENTION_DAYS, int))
    except (TypeError, ValueError):
        return DEFAULT_TRASH_RETENTION_DAYS
    return max(resolve_trash_settings(retention_days=days).retention_days, 1)


def get_trash_max_size_gb() -> int:
    """Return the stored trash budget in whole GB (``0`` = derive it).

    ``sync/trash_max_size_gb`` is written by the Settings dialog; the client's
    ``--trash-max-size`` takes a size string, so this is emitted as ``NGB``.
    """
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    try:
        return max(cast(int, s.value("sync/trash_max_size_gb", DEFAULT_TRASH_MAX_SIZE_GB, int)), 0)
    except (TypeError, ValueError):
        return DEFAULT_TRASH_MAX_SIZE_GB


def trash_retention_days() -> int:
    """Days a deletion stays restorable, as the engine will run it (ADR-0056).

    One resolution order for the promise the plan dialog makes and for the flags
    the engine receives: the stored switch/window win (they are what
    ``build_hsync_args`` emits), then ``HSYNC_TRASH_ENABLED`` /
    ``HSYNC_TRASH_RETENTION_DAYS``, which the client reads too, then the shared
    default. ``0`` means "nothing is restorable": the trash is off.
    """
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    if s.contains("sync/trash_enabled"):
        return get_trash_retention_days() if get_trash_enabled() else 0
    if s.contains("sync/trash_retention"):
        return get_trash_retention_days()
    settings = resolve_trash_settings(
        enabled=os.environ.get("HSYNC_TRASH_ENABLED", ""),
        retention_days=os.environ.get("HSYNC_TRASH_RETENTION_DAYS", ""),
    )
    return settings.retention_days if settings.enabled else 0


def is_simulation_mode() -> bool:
    """Return whether Simulation Mode is enabled (default: disabled).

    Simulation Mode makes every run a preview-only one-shot (``--once -n``), so
    nothing is transferred or deleted. Callers use it to skip the prompts and
    follow-ups that only make sense for a run that applies changes.
    """
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    return bool(s.value("sync/dry_run", False, bool))


SYNC_DIRECTIONS: tuple[str, ...] = (
    SYNC_DIRECTION_BIDIRECTIONAL,
    SYNC_DIRECTION_UPLOAD_ONLY,
    SYNC_DIRECTION_DOWNLOAD_ONLY,
)


def get_sync_direction() -> str:
    """Return the saved sync direction, falling back to the product default.

    One read site for the engine arguments and for the confirmation dialog, so
    the direction a run applies and the direction the dialog states can never
    disagree.
    """
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    direction = str(s.value("sync/direction", DEFAULT_SYNC_DIRECTION, str))
    return direction if direction in SYNC_DIRECTIONS else DEFAULT_SYNC_DIRECTION


def get_deletion_policy() -> str:
    """Return the saved deletion policy (``propagate`` or ``keep``).

    One read site for the main-window badge and for the engine arguments, so the
    indicator can never disagree with the flag the engine actually receives.
    An unreadable value falls back to the product default.
    """
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    policy = str(s.value("sync/deletion_policy", DEFAULT_DELETION_POLICY, str))
    return policy if policy in DELETION_POLICIES else DEFAULT_DELETION_POLICY


def get_bandwidth_limits() -> tuple[int | None, int | None]:
    """Return the saved bandwidth limits (upload, download) in bytes/sec.

    Returns:
        Tuple of (upload_bps, download_bps) where None means unlimited.
    """
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    upload_raw = s.value("sync/bandwidth_upload", None)
    download_raw = s.value("sync/bandwidth_download", None)

    upload: int | None = None
    download: int | None = None

    # Validate and convert from MB/s to bytes/s if stored as float
    if upload_raw is not None:
        try:
            upload_val = float(
                str(upload_raw)
            )  # Convert to string first to handle weird QSettings values
            upload = mbps_to_bps(upload_val)
        except (ValueError, TypeError):
            # Invalid stored value - remove and treat as unlimited
            s.remove("sync/bandwidth_upload")

    if download_raw is not None:
        try:
            download_val = float(
                str(download_raw)
            )  # Convert to string first to handle weird QSettings values
            download = mbps_to_bps(download_val)
        except (ValueError, TypeError):
            # Invalid stored value - remove and treat as unlimited
            s.remove("sync/bandwidth_download")

    return upload, download


def save_bandwidth_limits(upload_mbps: float | None, download_mbps: float | None) -> None:
    """Save bandwidth limits to QSettings.

    Args:
        upload_mbps: Upload limit in MB/s, or None for unlimited.
        download_mbps: Download limit in MB/s, or None for unlimited.
    """
    s = QSettings(SETTINGS_ORG, SETTINGS_APP)
    upload_bps = mbps_to_bps(upload_mbps)
    if upload_bps is not None:
        s.setValue("sync/bandwidth_upload", bps_to_mbps(upload_bps))
    else:
        s.remove("sync/bandwidth_upload")

    download_bps = mbps_to_bps(download_mbps)
    if download_bps is not None:
        s.setValue("sync/bandwidth_download", bps_to_mbps(download_bps))
    else:
        s.remove("sync/bandwidth_download")
