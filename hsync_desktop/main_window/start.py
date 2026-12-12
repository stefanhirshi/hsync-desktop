# mypy: disable-error-code="attr-defined, has-type, assignment, call-overload, arg-type, operator, index, union-attr, return-value"
# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""StartMixin: engine lifecycle, sync orchestration and settings application."""

from __future__ import annotations

import os
from typing import cast

from PySide6.QtCore import QSettings, Qt, QTimer, Slot
from PySide6.QtGui import (
    QFontMetrics,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QMenu,
    QMessageBox,
    QPushButton,
)

from hsync_desktop.config import (
    DEFAULT_GROUP,
    DEFAULT_P2P_ENABLED,
    DEFAULT_SYNC_DIRECTION,
)
from hsync_desktop.crypto import load_secret
from hsync_desktop.deletion_risk import (
    REASON_DOWNLOAD_ONLY,
    acknowledge,
    folder_has_user_content,
    is_acknowledged,
)
from hsync_desktop.engine import (
    reset_sync_state,
)
from hsync_desktop.fonts import (
    apply_system_fonts,
    log_monospace_font,
    reset_widget_fonts,
    ui_font,
)
from hsync_desktop.i18n import tr
from hsync_desktop.icons import icon
from hsync_desktop.settings import (
    SETTINGS_APP,
    SETTINGS_ORG,
    InvalidSubdirFilter,
    SettingsDialog,
    are_notifications_enabled,
    build_hsync_args,
    get_deletion_policy,
    get_enabled_notification_categories,
    get_saved_font_scale,
    get_saved_theme,
    is_simulation_mode,
)
from hsync_desktop.sync_stamp import load_stamp
from hsync_desktop.themes import (
    apply_theme,
)
from hsync_desktop.widgets.dialogs import (
    build_confirm_box,
    build_optout_confirm_box,
    confirm,
    dialog_parent,
)
from hsync_desktop.wizard import SetupWizard
from hsync_desktop.wizard.model import mark_auto_shown, should_auto_open

# ── Startup disclaimer ───────────────────────────────────────────────────────
# Bumped when the wording changes, so an earlier acknowledgement does not cover
# a text the user never saw. The legacy boolean from previous releases counts as
# acceptance of version 1 only.
DISCLAIMER_VERSION = 1
_DISCLAIMER_VERSION_KEY = "ui/disclaimer_version"
_LEGACY_DISCLAIMER_KEY = "ui/disclaimer_accepted"
_LEGACY_DISCLAIMER_VERSION = 1


def _accepted_disclaimer_version(settings: QSettings) -> int:
    """Highest disclaimer version the user acknowledged."""
    version = int(settings.value(_DISCLAIMER_VERSION_KEY, 0) or 0)
    if version == 0 and settings.value(_LEGACY_DISCLAIMER_KEY, False, bool):
        version = _LEGACY_DISCLAIMER_VERSION
    return version


class StartMixin:
    # Open settings dialog, if any (re-declared here so the mixin typing agrees
    # with MainWindow.__init__).
    _settings_dialog: SettingsDialog | None
    # Open setup wizard, if any (re-declared so the mixin typing agrees with
    # MainWindow.__init__).
    _setup_wizard: SetupWizard | None
    # Scoped Send/Receive target, cleared by a normal start (re-declared so the
    # mixin typing agrees with MainWindow.__init__).
    _pending_selection_sync: tuple[str, str] | None

    def _reset_ui_stopped(self) -> None:
        """Reset UI buttons to the stopped state."""
        self._stop_requested = False
        # No run means no plan in flight: the preparing state ends with it.
        self._preparing_plan = False
        self._btn_start.setEnabled(bool(self._local_path))
        self._btn_stop.setEnabled(False)
        if self._tray:
            self._tray.set_running(False)
        # Keep result/error toasts visible; only run-scoped toasts are cleared.
        self._clear_run_toast()
        self._apply_button_styles()
        self._update_menu_state()

    def _set_path(self, path: str) -> None:
        """Set the local path and update the display."""
        self._local_path = path.strip()
        # Feed the engine's distinct-file identity keys, so an absolute transfer
        # path and its bucket-relative form collapse to one key.
        self._engine.local_root = self._local_path
        self._update_path_display()
        self._update_menu_state()

    def _share_display_name(self) -> str:
        """User-facing share name shown next to the folder icon.

        The active share's label is the identity; before any share exists (fresh
        install or a test that does not configure one) it falls back to the
        engine-detected bucket, the saved bucket, then the folder's own name.
        """
        share = self._share_store.active()
        if share is not None and share.name.strip():
            return share.name.strip()
        if self._bucket:
            return self._bucket
        s = QSettings(SETTINGS_ORG, SETTINGS_APP)
        bucket = str(s.value("sync/bucket", "", str)).strip()
        if bucket:
            return bucket
        from pathlib import Path as _Path

        return _Path(self._local_path).name or self._local_path

    def _update_path_display(self) -> None:
        """Update the path label, sync direction icon, and remote endpoint."""
        if getattr(self, "_temporary_session", None) is not None:
            # The temporary surface owns the header: never let a later settings
            # or path refresh reveal the persistent share name again.
            self._path_label.setText(tr("temporary.window.title"))
            self._path_label.setToolTip(tr("temporary.window.lan"))
            self._path_label.show()
            self._shares_button.setVisible(False)
            self._remote_label.setText(tr("temporary.window.lan"))
            return
        from hsync_desktop.icons import HEADER_ICON_PX
        from hsync_desktop.icons import icon as get_icon

        # Primary/secondary is a p2p concept; Server Mode has no such role, so
        # hide the label and its icon there instead of a permanent "Secondary".
        p2p_enabled = bool(
            QSettings(SETTINGS_ORG, SETTINGS_APP).value("p2p/enabled", DEFAULT_P2P_ENABLED, bool)
        )
        self._apply_role_visibility()

        if self._local_path:
            # ── Folder icon + share name (local path in the tooltip) ──────
            self._path_icon_label.setPixmap(
                get_icon("folder-open").pixmap(HEADER_ICON_PX, HEADER_ICON_PX)
            )
            self._path_icon_label.show()
            share_name = self._share_display_name()
            has_shares = self._share_store.has_shares()
            # The selector button owns the name when there is a share: one hit
            # area for the menu, and the chevron makes it look like one control.
            target = self._shares_button if has_shares else self._path_label
            chevron = " ▾" if has_shares else ""
            fm = QFontMetrics(target.font())
            # Elide the name if it's too long (~300px, chevron included).
            max_name_px = 300 - fm.horizontalAdvance(" ▾")
            elided = fm.elidedText(share_name, Qt.TextElideMode.ElideMiddle, max_name_px)
            # The name is the active share's identity (the selector, and the
            # folder icon, own the click actions); the tooltip carries the rest.
            target.setText(f"{elided}{chevron}")
            # The full local path + bucket/direction/target are always reachable
            # here: this tooltip is intentionally exempt from the "Show tooltips"
            # preference, which only governs the settings fields.
            target.setToolTip(self._active_header_tooltip())
            # Only the placeholder keeps the clickable label; a real share uses
            # the button (keyboard reachable, native dropdown), so the label goes.
            self._path_label.setVisible(not has_shares)
            if not has_shares:
                self._path_label.setCursor(Qt.CursorShape.PointingHandCursor)

            # ── Sync direction icon ───────────────────────────────────
            s = QSettings(SETTINGS_ORG, SETTINGS_APP)
            direction = str(s.value("sync/direction", DEFAULT_SYNC_DIRECTION, str))
            dir_icon_map = {
                "bidirectional": "sync-bidirectional",
                "upload-only": "sync-upload",
                "download-only": "sync-download",
            }
            dir_tip_map = {
                "bidirectional": tr("settings.sync_direction.bidirectional"),
                "upload-only": tr("settings.sync_direction.upload_only"),
                "download-only": tr("settings.sync_direction.download_only"),
            }
            icon_name = dir_icon_map.get(direction, "sync-bidirectional")
            self._sync_dir_icon.setPixmap(
                get_icon(icon_name).pixmap(HEADER_ICON_PX, HEADER_ICON_PX)
            )
            self._sync_dir_icon.setToolTip(dir_tip_map.get(direction, ""))
            self._sync_dir_icon.show()

            # ── Remote endpoint icon + label ──────────────────────────
            if p2p_enabled:
                self._remote_icon.setPixmap(
                    get_icon("network-p2p").pixmap(HEADER_ICON_PX, HEADER_ICON_PX)
                )
                group = str(s.value("p2p/group", DEFAULT_GROUP, str)).strip()
                if group:
                    self._remote_label.setText(group)
                    tip_key = "label.remote_p2p_tip"
                else:
                    # An empty group is the client's ungrouped partition.
                    self._remote_label.setText(tr("label.remote_p2p_no_group"))
                    tip_key = "label.remote_p2p_no_group_tip"
                self._remote_base_tip = tr(tip_key)
                self._remote_icon.setToolTip(self._remote_base_tip)
                self._remote_label.setToolTip(self._remote_base_tip)
                # The group is the remote label; hide the bottom-bar twin in p2p
                self._group_label.hide()
            else:
                self._remote_icon.setPixmap(
                    get_icon("network-cloud").pixmap(HEADER_ICON_PX, HEADER_ICON_PX)
                )
                server_ip = self._engine.server_ip or ""
                if not server_ip:
                    server_url = str(s.value("connection/server_url", "", str))
                    if server_url:
                        from urllib.parse import urlparse

                        parsed = urlparse(server_url)
                        server_ip = parsed.hostname or ""
                self._remote_label.setText(server_ip or tr("label.remote_server"))
                self._remote_base_tip = tr("label.remote_server_tip")
                self._remote_icon.setToolTip(self._remote_base_tip)
                self._remote_label.setToolTip(self._remote_base_tip)
                # Server Mode has no p2p group, so keep the bottom-bar group
                # label hidden instead of leaving its "–" placeholder visible.
                self._group_label.hide()
            self._remote_icon.show()
            self._remote_label.show()
            self._render_connection_badge()
        else:
            self._path_icon_label.hide()
            self._sync_dir_icon.hide()
            self._remote_icon.hide()
            self._remote_label.hide()
            self._path_label.setText(tr("label.path_placeholder"))
            self._path_label.setToolTip(tr("label.path_placeholder_tip"))
            self._path_label.setCursor(Qt.CursorShape.PointingHandCursor)
            self._path_label.show()

    def _build_disclaimer_dialog(
        self,
    ) -> tuple[QMessageBox, QPushButton, QPushButton, QCheckBox]:
        """Disclaimer with explicit acknowledge/defer labels and the app's icons."""
        msg = QMessageBox(self)
        msg.setIcon(QMessageBox.Icon.Warning)
        msg.setWindowTitle(tr("disclaimer.title"))
        msg.setText(tr("disclaimer.message"))

        acknowledge = msg.addButton(tr("disclaimer.acknowledge"), QMessageBox.ButtonRole.AcceptRole)
        acknowledge.setIcon(icon("dialog-ok"))
        not_now = msg.addButton(tr("disclaimer.not_now"), QMessageBox.ButtonRole.RejectRole)
        not_now.setIcon(icon("dialog-cancel"))
        msg.setDefaultButton(acknowledge)
        # Closing the window or pressing Esc defers; it never acknowledges.
        msg.setEscapeButton(not_now)

        dont_show = QCheckBox(tr("disclaimer.dont_show"))
        msg.setCheckBox(dont_show)
        return msg, acknowledge, not_now, dont_show

    def _show_disclaimer(self, *, interactive: bool = True) -> bool:
        """Show the disclaimer; True only when the user acknowledges it.

        ``interactive=False`` is for a run the user did not trigger: a one-time
        notice must not appear on a window nobody opened (a tray-only
        ``--minimized`` start), so the run is dropped and the caller surfaces it.
        """
        s = QSettings(SETTINGS_ORG, SETTINGS_APP)
        if _accepted_disclaimer_version(s) >= DISCLAIMER_VERSION:
            return True
        if not interactive:
            return False

        msg, acknowledge, _not_now, dont_show = self._build_disclaimer_dialog()
        msg.exec()
        # Window close and Esc leave clickedButton() empty: no acknowledgement.
        if msg.clickedButton() is not acknowledge:
            return False
        if dont_show.isChecked():
            s.setValue(_DISCLAIMER_VERSION_KEY, DISCLAIMER_VERSION)
        return True

    def _check_auto_sync(self) -> None:
        """Auto-start synchronization if a saved path exists."""
        # Do not race the setup wizard: defer until it has closed.
        if self._setup_wizard is not None:
            QTimer.singleShot(500, self._check_auto_sync)
            return
        local_path = self._local_path
        if local_path:
            self._on_auto_start()

    def _on_auto_start(self) -> None:
        """Auto-start from a saved folder or the OS autostart entry.

        Marks the run as automatic so a startup failure is reported through the
        tray/banner instead of a modal dialog that would be invisible while the
        app sits in the tray (``--minimized``), and so the deletion-risk gate
        never turns into a prompt nobody asked for. ``_on_start`` defers the run,
        so the origin is handed over as pending state instead of a scope exit.
        """
        self._pending_start_automatic = True
        self._on_start()

    def _check_deletion_risk(self, *, interactive: bool = True) -> bool:
        """Check if sync settings could cause local file deletion.

        Returns True if safe to proceed (no risk or user confirmed). Only
        *Receive only* can remove a local file at the initial sync, so it is the
        only posture that asks: a bidirectional run (server or p2p) uploads the
        files that exist only here, *Send only* never deletes on this device,
        Simulation Mode only previews and the keep policy cannot delete.

        An acknowledgement (``deletion_risk``) covers the folder and the
        settings it was given for. It also lets an automatic start proceed: that
        run can only preview, and the plan it computes still stops at the
        per-run confirmation before applying a deletion.

        ``interactive=False`` is for a run the user did not trigger (auto-sync on
        startup): a confirmation answered by nobody must never start a
        destructive run, so the check reports the risk instead of asking.
        """
        local_path = self._local_path
        if not local_path or not os.path.exists(local_path):
            return True

        # Simulation Mode never applies changes (the run is a preview-only
        # one-shot), so nothing can be deleted and the confirmation would be a
        # false alarm.
        if is_simulation_mode():
            return True
        # Keep deleted files: this device never removes a file, so there is no
        # risk to confirm (and an automatic startup run must not be dropped for
        # a deletion that cannot happen).
        if get_deletion_policy() == "keep":
            return True

        # Only Receive only can wipe the local-only files of a non-empty folder;
        # every other posture uploads them instead of deleting (this mirrors the
        # client's ``_check_deletion_risk``, the guard it has to agree with).
        s = QSettings(SETTINGS_ORG, SETTINGS_APP)
        if s.value("sync/direction", DEFAULT_SYNC_DIRECTION, str) != "download-only":
            return True

        # An acknowledgement covers this folder and this posture only, and it
        # lets an automatic start through as well: that run previews only, and
        # its plan still asks before deleting.
        if is_acknowledged(s, local_path, REASON_DOWNLOAD_ONLY):
            return True
        if not folder_has_user_content(local_path):
            return True

        if not interactive:
            return False

        box, dont_show = build_optout_confirm_box(
            self,
            title=tr("notif.deletion_risk"),
            text=tr("notif.deletion_risk_msg"),
            checkbox_text=tr("notif.deletion_risk_dont_show"),
        )
        # Closing the window answers nothing: only an explicit Yes can silence
        # the notice, and only for this folder and these settings.
        confirmed = box.exec() == QMessageBox.StandardButton.Yes
        if confirmed and dont_show.isChecked():
            acknowledge(s, local_path, REASON_DOWNLOAD_ONLY)
        return confirmed

    def _report_deletion_risk_needed(self) -> None:
        """Surface a startup run stopped by the deletion-risk gate.

        The run is dropped rather than queued: the user reviews the settings and
        presses Start, which prompts through the normal interactive path.
        """
        message = tr("notif.deletion_risk_manual")
        self._append_desktop_log("WARNING", message)
        self._notify_warning(tr("notif.deletion_risk"), message)

    def _report_disclaimer_needed(self) -> None:
        """Surface a startup run stopped by the unacknowledged disclaimer."""
        message = tr("notif.disclaimer_manual")
        self._append_desktop_log("WARNING", message)
        self._notify_warning(tr("disclaimer.title"), message)

    def _check_keyless_p2p(self) -> bool:
        """Confirm keyless P2P operation before connecting.

        Without a shared key the transport hides traffic but authenticates nobody:
        reads are open and peers cannot be verified. Returns True when a key is
        set or the operator accepts the risk.
        """
        s = QSettings(SETTINGS_ORG, SETTINGS_APP)
        if not s.value("p2p/enabled", DEFAULT_P2P_ENABLED, bool):
            return True
        p2p_key = load_secret("p2p/key", settings=s)
        if p2p_key:
            return True

        return confirm(
            self,
            title=tr("warn.keyless_p2p_title"),
            text=tr("warn.keyless_p2p_msg"),
            icon_name=QMessageBox.Icon.Question,
            with_icons=True,
        )

    def _check_disk_space(self) -> bool:
        """Check if sufficient disk space is available. Returns False if insufficient."""
        from hsync_common.disk import BYTES_PER_MB, check_free_space

        s = QSettings(SETTINGS_ORG, SETTINGS_APP)
        min_free_mb = cast(int, s.value("sync/min_free_disk_space", 500, int))

        if min_free_mb <= 0:
            return True

        # Same rule as the client/server (``check_free_space``); the setting is
        # edited in whole MB, the shared guard is byte-based.
        space = check_free_space(self._local_path, reserve_bytes=min_free_mb * BYTES_PER_MB)
        if space.error is not None:
            self._append_desktop_log("WARNING", f"Could not check disk space: {space.error}")
            return True
        if not space.ok:
            QMessageBox.critical(
                self,
                tr("error.insufficient_disk_space"),
                tr("error.insufficient_disk_space_msg").format(
                    required=min_free_mb,
                    available=space.free_mb,
                ),
            )
            return False
        return True

    def _on_start(self) -> None:
        """Start a sync: the run confirms the plan before applying it."""
        self._begin_start(preview=False)

    def _on_preview_changes(self) -> None:
        """Show what a sync would do, whichever state the engine is in.

        One entry point for both states, the model the comparison-first tools
        use (FreeFileSync/GoodSync *Compare*, ``rsync --dry-run``): with the
        engine stopped it starts the dry-run whose plan offers "Sync now", with
        the engine running it asks that engine for a fresh comparison. A
        continuous sync therefore never hides the plan behind a disabled entry.
        """
        if self._engine.is_running:
            self._compare_running_engine()
        else:
            self._begin_start(preview=True)

    def _begin_start(self, *, preview: bool) -> None:
        """Shared prologue of Start and Preview changes.

        Records which intent owns the dry-run this prologue starts, then runs
        the gates that must pass before any engine starts. The two entry points
        differ only in that intent, so they cannot drift apart.
        """
        # A temporary share owns the engine: its own End action is the only way
        # to finish the run, so a stray Start/Preview cannot replace it.
        temporary_blocked = getattr(self, "_temporary_start_blocked", None)
        if callable(temporary_blocked) and temporary_blocked(preview=preview):
            return
        orphan_blocked = getattr(self, "_temporary_orphan_start_blocked", None)
        if callable(orphan_blocked) and orphan_blocked():
            return
        # Consume the queued origin first: a manual Start clears it, an automatic
        # one keeps it for the whole run (delayed continue + startup failures).
        self._start_is_automatic = self._pending_start_automatic
        self._pending_start_automatic = False
        # A new session may legitimately re-prompt for fingerprints dismissed in
        # the previous one.
        self._trust_prompted.clear()
        self._preview_intent = "preview" if preview else "start"
        automatic = self._start_is_automatic
        # Show the disclaimer first. An automatic start never raises it: the
        # notice is surfaced and the run waits for a manual Start.
        if not self._show_disclaimer(interactive=not automatic):
            if automatic:
                self._report_disclaimer_needed()
            return

        local_path = self._local_path
        if not local_path:
            self._append_desktop_log("WARNING", "Please select a local directory first.")
            return

        # Delay the deletion risk check to prevent accidental double-clicks
        # This gives the user time to read the disclaimer before the next dialog appears
        self._pending_sync_path = local_path
        QTimer.singleShot(500, self._continue_start_after_disclaimer)

    def _continue_start_after_disclaimer(self) -> None:
        """Continue startup after disclaimer delay - check deletion risk and start sync."""
        local_path = self._pending_sync_path
        if not local_path:
            return

        # A normal start supersedes any pending Send/Receive preview.
        self._pending_selection_sync = None

        # Check for file deletion risk. A run started automatically (auto-sync on
        # startup) stops here when the settings could delete files: the warning is
        # surfaced and the user must press Start, which prompts interactively.
        automatic = self._start_is_automatic
        if not self._check_deletion_risk(interactive=not automatic):
            if automatic:
                self._report_deletion_risk_needed()
            return

        # Confirm keyless P2P posture before any connection is made
        if not self._check_keyless_p2p():
            return

        # Check disk space
        if not self._check_disk_space():
            return

        # Resolve rendezvous/server trust before the client starts (the client
        # cannot prompt without a terminal). The fingerprint probe runs off the
        # UI thread, so the start continues from its callback.
        self._ensure_trust(lambda: self._start_preview_run(local_path))

    def _build_run_args(self, local_path: str, *, force_dry_run: bool) -> list[str] | None:
        """Build the engine arguments, or None after warning about a bad filter.

        A subfolder filter saved by an older version (absolute, ``..``, or a drive
        letter) is rejected when the arguments are built; raising out of a run
        callback would show a traceback instead of the message the Settings dialog
        already uses, so the caller aborts the run instead.
        """
        try:
            return build_hsync_args(local_path, force_dry_run=force_dry_run)
        except InvalidSubdirFilter:
            QMessageBox.warning(self, tr("settings.title"), tr("settings.invalid_filter_path"))
            return None

    def _start_preview_run(self, local_path: str) -> None:
        """Start the dry-run preview that precedes a full sync."""
        args = self._build_run_args(local_path, force_dry_run=True)
        if args is None:
            self._reset_ui_stopped()
            return

        self._prepare_engine_run(local_path)
        # Set flags to show preview summary when dry-run completes
        self._awaiting_preview_for_sync = True
        self._is_dry_run_preview = True  # We're in dry-run mode for initial preview
        # The run's origin decides whether its plan is applied without asking.
        self._dry_run_unattended = self._start_is_automatic
        self._pending_sync_path = local_path  # Save path for actual sync
        if not self._start_engine(args):
            self._reset_ui_stopped()
            return
        self._enter_running_ui()
        self._enter_preparing_plan_ui()

    def _enter_preparing_plan_ui(self) -> None:
        """Make the wait for the plan visible instead of a silent one.

        The progress toast and the log marker cover the interval between the
        dry-run start and its plan; the run actions stay disabled because the
        engine is already running.
        """
        self._preparing_plan = True
        self._append_desktop_log("INFO", f"--- {tr('notif.preparing_plan')} ---")
        # Shown at once: it acknowledges the click. The toast already carries the
        # indeterminate bar, which is the shared "busy" language, so no glyph is
        # added here (it would duplicate the signal).
        self._show_info_banner(tr("notif.preparing_plan"), kind="progress")

    def _exit_preparing_plan_ui(self) -> None:
        """Leave the preparing state and drop its progress toast.

        Every path that ends the wait calls this — the plan arriving, an empty
        plan, a failed comparison and a stop — so the toast can never leak into
        the real sync.
        """
        if not self._preparing_plan:
            return
        self._preparing_plan = False
        if self._info_banner_kind == "progress":
            self._hide_info_banner()

    def _report_plan_needs_confirmation(self) -> None:
        """Surface an automatic run whose plan deletes files.

        The run is dropped rather than applied: deletions are the user's call,
        so the plan waits for a manual Preview/Start (same shape as the
        disclaimer and deletion-risk gates). The category follows the
        *synchronisation events* switch, not the connection one: the run stopped
        over a plan, and a user who muted connection problems still needs to
        hear that nothing was applied.
        """
        message = tr("notif.plan_needs_confirmation")
        self._append_desktop_log("WARNING", message)
        self._notify_warning(tr("notif.warning"), message, category="sync")

    def _start_engine(self, args: list[str], *, profile=None) -> bool:
        """Start the engine, surfacing a visible dialog when it fails.

        A failed start (missing/incompatible binary, spawn failure) used to
        leave the window unchanged and only raise a desktop notification, so the
        Start click looked like a no-op. Returns the engine result; the caller
        owns the post-success UI state and the failure reset.
        """
        self._last_engine_error = ""
        # Fresh startup-failure state for this run (see ``_on_startup_failed``).
        self._startup_failure_surfaced = False
        self._startup_error_message = ""
        self._startup_failure_tail = ""
        self._engine.local_root = self._local_path
        self._engine_starting = True
        try:
            started = self._engine.start(args, profile=profile)
        finally:
            self._engine_starting = False
        if started:
            return True
        # A scoped Send/Receive that could not launch is ended silently: the
        # start-failure dialog below is its single, more specific report.
        if self._selection_sync_active:
            self._finish_selection_sync("cancelled")
        self._report_engine_start_failure(
            detail=self._last_engine_error, automatic=self._start_is_automatic
        )
        return False

    def _report_engine_start_failure(
        self,
        *,
        code: int = 0,
        detail: str = "",
        automatic: bool = False,
    ) -> None:
        """Show why the engine could not start instead of failing silently.

        A manual start gets a modal dialog; an automatic start gets the
        persistent error banner plus the tray notification (a modal would be
        invisible and blocking while the app runs minimized in the tray).
        """
        detail = (detail or self._last_engine_error).strip()
        text = tr("notif.engine_start_failed")
        if code:
            text = f"{text}\n\n{tr('notif.engine_startup_failed').replace('{code}', str(code))}"
        self._report_engine_failure(text=text, detail=detail, automatic=automatic)

    def _report_engine_stop_failure(self, *, code: int, detail: str, automatic: bool) -> None:
        """Show why an engine that had already started died.

        A fatal exit *after* readiness has no startup phase left to blame and
        used to look like a clean stop, so it carries its own wording; the
        presentation matches the start failure.
        """
        self._report_engine_failure(
            text=tr("notif.engine_stopped").replace("{code}", str(code)),
            detail=detail.strip(),
            automatic=automatic,
        )

    def _report_engine_failure(self, *, text: str, detail: str, automatic: bool) -> None:
        """Present *text* plus *detail* as a modal, or as banner + tray notice.

        An automatic run must not raise a blocking dialog while the app sits in
        the tray: it gets the persistent error banner and the system
        notification, and the same message is recorded in the log panel.
        """
        if automatic:
            message = f"{text}\n{detail}".strip()
            self._append_desktop_log("ERROR", message.replace("\n", " "))
            self._notify_error(tr("notif.error"), message)
            return
        msg = QMessageBox(self)
        msg.setIcon(QMessageBox.Icon.Critical)
        msg.setWindowTitle(tr("notif.error"))
        msg.setText(text)
        if detail:
            msg.setInformativeText(detail)
        msg.setStandardButtons(QMessageBox.StandardButton.Ok)
        show_log = msg.addButton(tr("settings.show_log_panel"), QMessageBox.ButtonRole.ActionRole)
        msg.exec()
        if msg.clickedButton() is show_log:
            self._show_log_panel()

    def _mark_user_stopped(self) -> None:
        """Per-run bookkeeping shared by every user-initiated stop.

        Runs even when the engine is not running: the flag also gates the
        "connection lost" and engine-warning suppressions, so callers set it
        before deciding whether there is a process to stop.
        """
        self._user_stopped = True
        self._trust_prompted.clear()
        # A suspected loss belongs to a run the user is ending: its window must
        # not expire into an announcement (or into an "offline" bar) afterwards.
        self._cancel_link_loss_confirm()
        if self._notifier:
            self._notifier.user_stopped = True

    def _on_stop(self) -> None:
        # A temporary share ends through its typed end flow, never a bare stop.
        if getattr(self, "_temporary_session", None) is not None:
            end = getattr(self, "_on_temporary_end", None)
            if callable(end):
                end()
            return
        # The Stop action is disabled once stopping, so a second request can only
        # come from a click queued before the repaint: ignore it.
        if self._stop_requested:
            return
        # Only an actual run is worth a confirmation; the per-run bookkeeping
        # below must happen either way (it also gates the "connection lost" and
        # engine-warning suppressions for a stop with no process left to kill).
        if self._engine.is_running and not self._confirm_stop_running():
            return
        self._mark_user_stopped()
        if not self._engine.is_running:
            return
        self._enter_stopping_ui()
        # Non-blocking: the window stays responsive while the child unwinds; the
        # engine's grace/safety timers escalate and settle the state.
        self._engine.request_stop()

    def _confirm_stop_running(self) -> bool:
        """Ask before interrupting a run; ``True`` when the user confirms.

        Stopping abandons the transfers in flight (a partial upload resumes on
        the next run, a partial download is re-fetched), so the click must be
        deliberate — the same rule the Quit action follows. A declined
        confirmation changes nothing: the run keeps going.
        """
        return confirm(
            self,
            title=tr("menu.sync.confirm_stop_title"),
            text=tr("menu.sync.confirm_stop"),
            icon_name=QMessageBox.Icon.Question,
        )

    def _enter_stopping_ui(self) -> None:
        """Show the stopping state at once, before the child has exited.

        The badge changes immediately, Start/Stop/Check-changes are disabled and a
        progress toast plus a log marker make the click visible. The state is
        cleared by ``EventsMixin._on_process_finished`` or, if the child never
        reports its exit, by the engine's ``stop_timeout``.
        """
        self._stop_requested = True
        # A plan still being computed will never arrive: its toast must not
        # compete with the stopping one.
        self._exit_preparing_plan_ui()
        self._set_status_label("stopping")
        self._btn_start.setEnabled(False)
        self._btn_stop.setEnabled(False)
        if self._tray:
            self._tray.set_stopping()
        self._apply_button_styles()
        self._update_menu_state()
        self._show_info_banner(tr("status.stopping"), kind="progress")
        self._append_desktop_log("INFO", f"--- {tr('status.stopping')} ---")

    @Slot()
    def _on_stop_timeout(self) -> None:
        """Settle the UI when the engine could not confirm the child exit.

        ``HsyncEngine.stop_timeout`` means the kill escalation produced no
        ``finished`` and the engine already reset its own state: leaving
        "Stopping…" and telling the user beats waiting forever.
        """
        self._set_status_label("disconnected")
        self._reset_ui_stopped()
        self._append_desktop_log("WARNING", tr("notif.stop_timeout"))
        self._show_info_banner(tr("notif.stop_timeout"), kind="warning", title=tr("notif.warning"))

    def _can_preview_changes(self) -> bool:
        """Whether the comparison entry point can answer right now.

        One predicate for the menu action, the action-bar button and the tray
        entry, so the three never disagree. The run state is deliberately not
        part of it: the action answers in both (``_on_preview_changes``), so only
        a missing folder, a stop in flight, a comparison already running or a
        scoped Send/Receive can disable it.
        """
        return (
            bool(self._local_path)
            and not self._stop_requested
            and not self._comparison_in_flight
            and not self._selection_sync_active
        )

    def _compare_running_engine(self) -> None:
        """Ask the running engine for a fresh comparison of the share.

        Writes ``PREVIEW`` on the client's stdin and lets the role decide the
        answer: a **secondary** node replies with the preview cycle this window
        confirms (``preview_start``/``preview_end``), so the summary dialog can
        offer the sync, while a **primary** node serves the share and replies with
        its own classification pass (``status_pass_start``/``status_pass_end``),
        which re-renders the rows and the file-set state — there is nothing for the
        serving device to pull.

        The guards keep the click honest: no comparison queued behind a running
        one, none while Simulation Mode (the whole run is already a preview) and
        none before a link exists — the client's preview would fail and still
        report an end marker, which reads as "everything in sync". The app itself
        compares on every connect, so nothing is lost.
        """
        if not self._engine.is_running:
            # The caller dispatches on the run state; a click queued before the
            # child exited still lands here.
            self._append_desktop_log("WARNING", "Please start synchronization first.")
            return
        if self._comparison_in_flight:
            # The control is disabled while one runs; this covers a queued click.
            return
        if is_simulation_mode():
            self._append_desktop_log("INFO", tr("simulation.tip"))
            self._show_info_banner(tr("simulation.tip"), kind="info")
            return
        if not self._connected:
            self._append_desktop_log("INFO", tr("tip.compare_waiting"))
            self._show_info_banner(tr("tip.compare_waiting"), kind="info")
            return
        # The action name is the menu entry: one vocabulary for the tooltip,
        # the menu, the tray and the log line this click writes.
        self._append_desktop_log("INFO", f"--- {tr('menu.sync.preview')} ---")
        # Only the requester-side preview cycle may confirm a sync: a serving
        # device answers with a classification, whose markers own the rendering.
        self._awaiting_preview_for_sync = not (self._p2p_enabled and self._is_master)
        self._is_dry_run_preview = False  # stdin preview, not dry-run mode
        self._engine.preview()

    def _load_local_files(self, path: str) -> None:
        """Load files from the selected directory into the file panel."""
        if path:
            # The stamp belongs to the share on screen: another folder's "last
            # sync" would be a claim about a folder the user is not looking at.
            self._sync_stamp = load_stamp(path)
            self._render_sync_stamp()
            self._file_panel.load_local_files(path)

    def _open_settings(self, initial_tab: int | None = None) -> None:
        if getattr(self, "_temporary_session", None) is not None:
            self._show_info_banner(
                tr("temporary.locked.settings"),
                kind="warning",
                title=tr("temporary.menu.title"),
            )
            return
        if self._settings_dialog is not None:
            if isinstance(initial_tab, int) and not isinstance(initial_tab, bool):
                self._settings_dialog.set_current_tab(initial_tab)
            self._settings_dialog.raise_()
            self._settings_dialog.activateWindow()
            return
        dlg = SettingsDialog(
            self,
            folder_in_use=self._folder_is_taken,
            bucket_in_use=self._bucket_is_taken,
            engine_running=lambda: self._engine.is_running,
            applied_ntp_hosts=lambda: self._engine.ntp_hosts_applied,
        )
        self._settings_dialog = dlg
        try:
            # Disable connection-critical settings while sync is running
            dlg.set_connection_active(self._engine.is_running)
            # The dialog applies every change as it is made, so the window
            # follows it live instead of waiting for an accepted result: how the
            # modal is closed (title bar, Esc) says nothing about what was saved.
            dlg.settings_applied.connect(self._on_settings_applied)
            # initial_tab may receive a bool from Qt signal triggered(bool) — ignore that
            if isinstance(initial_tab, int) and not isinstance(initial_tab, bool):
                dlg.set_current_tab(initial_tab)
            dlg.exec()
        finally:
            self._settings_dialog = None
        # The dialog only *asks* for the reset; the window owns the engine and
        # performs the call once the modal is gone (the log shows the outcome).
        reset_folder = dlg.reset_state_folder
        if reset_folder:
            self._reset_sync_state(reset_folder)

    @Slot(str)
    def _on_settings_applied(self, _area: str) -> None:
        """Re-apply what a saved Settings change affects, while it is open.

        One refresh path for every area: ``_apply_settings_changes`` is
        idempotent, and a change that only stored a cadence costs one cheap pass
        (it never touches the engine, which reads the settings when it starts).
        """
        self._apply_settings_changes()

    def _reset_sync_state(self, folder: str) -> None:
        """Forget *folder*'s client-side sync state (Settings → Sync → Advanced).

        The client takes the folder's instance lock, so a running sync makes the
        command refuse; the button is disabled in that state and this guard only
        covers a race.
        """
        if self._engine.is_running:
            QMessageBox.warning(
                dialog_parent(self),
                tr("settings.reset_state.title"),
                tr("settings.reset_state.stop_first"),
            )
            return
        binary = self._engine.binary_path
        if not binary:
            # No bundled client (broken install): report it instead of letting
            # ``subprocess.run([None, ...])`` raise out of this slot.
            QMessageBox.warning(
                dialog_parent(self),
                tr("settings.reset_state.title"),
                tr("settings.reset_state.failed"),
            )
            return
        result = reset_sync_state(binary, folder)
        if not result.ok:
            detail = result.message or tr("settings.reset_state.failed")
            self._append_desktop_log("ERROR", f"[STATE RESET] {detail}")
            QMessageBox.warning(dialog_parent(self), tr("settings.reset_state.title"), detail)
            return
        if not result.found:
            message = tr("settings.reset_state.nothing")
        elif result.quarantined:
            message = tr("settings.reset_state.quarantined")
        else:
            message = (
                tr("settings.reset_state.done")
                .replace("{versions}", str(result.versions))
                .replace("{tombstones}", str(result.tombstones))
            )
        self._append_desktop_log("INFO", f"[STATE RESET] {message}")
        QMessageBox.information(dialog_parent(self), tr("settings.reset_state.title"), message)

    def _refresh_menu_fonts(self) -> None:
        """Re-apply the resolved app font to the menu bar and its popups.

        QMenu caches the font it was created with, so a live font-size change
        otherwise leaves the menus at the previous scale until the next launch.
        """
        font = ui_font()
        self.menuBar().setFont(font)
        for menu in self.menuBar().findChildren(QMenu):
            menu.setFont(font)

    def _apply_settings_changes(self) -> None:
        """Re-apply settings that changed on disk (Settings dialog or wizard).

        One refresh path so both the Settings dialog and the setup wizard
        converge: theme/icons/notifications/log visibility plus the local path
        reload and the path display.
        """
        theme = get_saved_theme()
        app = QApplication.instance()
        if app:
            apply_theme(app, theme)  # type: ignore[arg-type]
            apply_system_fonts(app, get_saved_font_scale())
            # The stylesheet resolved every widget's font at polish time, so the
            # new application font must be re-inherited explicitly; the widgets
            # that use another font are re-applied right below.
            reset_widget_fonts(self)
            self._refresh_menu_fonts()
            self._refresh_icons_for_theme()
            self._log_view.setFont(log_monospace_font())
            self._file_panel.refresh_fonts()
        if theme != self._log_theme:
            # The log colors are baked into the text formats: recolor on change.
            self._log_theme = theme
            self._rerender_log()
        if self._notifier:
            self._notifier.enabled = are_notifications_enabled()
            self._notifier.categories = get_enabled_notification_categories()
        self._apply_log_visibility()
        # The Simulation Mode badge/title/tray and the backup-policy badge
        # follow the saved settings too.
        self._refresh_simulation_state()
        self._refresh_deletion_badge()
        # Reload path in case it changed in settings
        s = QSettings(SETTINGS_ORG, SETTINGS_APP)
        new_path = str(s.value("path/local", "", str))
        if new_path != self._local_path:
            self._set_path(new_path)
            if new_path:
                self._load_local_files(new_path)
        # The Settings dialog and the wizard both land here: adopt the flat keys
        # into the active share's record before rebuilding the header, because the
        # share name and its tooltip are rendered from that record (adopting after
        # would leave them showing the values from before the edit).
        conflict = self._share_store.sync_from_flat()
        if conflict is not None:
            # Only a direct write can reach this: every entry point refuses a
            # folder another share claims, so the share kept its own folder and
            # the log names the claim that was discarded.
            self._append_desktop_log(
                "WARNING",
                f"[SHARE] {tr('shares.error.folder_duplicate')} ({conflict.name})",
            )
        self._sync_shares_button()
        # Refresh path display (settings may have changed p2p/server/direction)
        self._update_path_display()
        # The presence title follows the mode (devices vs connected members).
        self._update_peers_label_title()
        self._adopt_log_share()

    def _open_setup_wizard(self, *, suggest_temporary: bool = False) -> None:
        """Open the guided setup wizard (stop a running sync first)."""
        if self._setup_wizard is not None:
            self._setup_wizard.raise_()
            self._setup_wizard.activateWindow()
            return
        if self._engine.is_running:
            if not self._confirm_stop_sync():
                return
            self._mark_user_stopped()
            # The wizard may start the engine right after, so the child must
            # really be gone: this path waits instead of showing "Stopping…".
            self._engine.stop_and_wait()
        capability_problem = getattr(self, "_temporary_capability_problem", None)
        reason = capability_problem() if callable(capability_problem) else ""
        dlg = SetupWizard(
            self,
            folder_in_use=self._folder_is_taken,
            temporary_enabled=reason is None,
            temporary_reason=reason or "",
            suggest_temporary=suggest_temporary,
        )
        self._setup_wizard = dlg
        try:
            dlg.exec()
        finally:
            self._setup_wizard = None
        if dlg.temporary_requested:
            self._on_temporary_create()
            return
        if dlg.applied:
            self._apply_settings_changes()
            if dlg.start_requested:
                self._on_start()

    def _build_stop_sync_dialog(self) -> QMessageBox:
        """Stop-to-reconfigure confirmation with translated labels and app icons."""
        return build_confirm_box(
            self,
            title=tr("wizard.title"),
            text=tr("wizard.stop_prompt"),
            icon_name=QMessageBox.Icon.Question,
            with_icons=True,
        )

    def _confirm_stop_sync(self) -> bool:
        return self._build_stop_sync_dialog().exec() == QMessageBox.StandardButton.Yes

    def maybe_show_setup_wizard(self) -> None:
        """Auto-open the wizard once on a first run (no folder configured)."""
        if self._setup_wizard is not None:
            return
        s = QSettings(SETTINGS_ORG, SETTINGS_APP)
        if not should_auto_open(s):
            return
        mark_auto_shown(s)
        s.sync()
        self._open_setup_wizard(suggest_temporary=True)
