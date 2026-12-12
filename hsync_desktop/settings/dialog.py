# mypy: disable-error-code="attr-defined"
# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
SettingsDialog for HSYNC Desktop.

The API-key / p2p-key prompts live in credential_dialogs.py and the
.hsyncignore editor in hsyncignore_dialog.py.
"""

from __future__ import annotations

import ssl
import weakref
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import cast

from hsync_common.constants import RDV_DEFAULT_PORT
from hsync_common.endpoint import (
    format_authority,
    parse_endpoint_list,
    server_fallback_url,
)
from hsync_common.format import bps_to_mbps
from hsync_common.protocol.capabilities import supports_cli_option, supports_subcommand
from hsync_common.protocol.rdv_tokens import (
    WeakGroupPassphrase,
    validate_group_passphrase,
)
from PySide6.QtCore import QSettings, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QKeySequence, QShowEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QWidget,
)

from hsync_desktop import autostart
from hsync_desktop.config import (
    DEFAULT_AUTO_APPLY,
    DEFAULT_AUTO_SYNC,
    DEFAULT_AUTOTUNE,
    DEFAULT_BUCKET,
    DEFAULT_CA_CERT,
    DEFAULT_COMPRESSION_ENABLED,
    DEFAULT_CONTINUOUS,
    DEFAULT_DELETION_POLICY,
    DEFAULT_DELTA_ENABLED,
    DEFAULT_DELTA_MIN_FILE_SIZE_KB,
    DEFAULT_DELTA_MIN_FILE_SIZE_P2P_KB,
    DEFAULT_DRY_RUN,
    DEFAULT_FILTER_PATH,
    DEFAULT_FONT_SCALE,
    DEFAULT_GROUP,
    DEFAULT_HTTP_TIMEOUT,
    DEFAULT_IGNORE_PATTERNS,
    DEFAULT_INSECURE,
    DEFAULT_LOGFILE,
    DEFAULT_MASS_DELETE_GUARD,
    DEFAULT_MASS_DELETE_PERCENT,
    DEFAULT_MASS_DELETE_THRESHOLD,
    DEFAULT_MAX_CONCURRENT_TRANSFERS,
    DEFAULT_MAX_INBOUND_SIZE,
    DEFAULT_MAX_WAIT,
    DEFAULT_MIN_FREE_DISK_SPACE,
    DEFAULT_NEVER_MASTER,
    DEFAULT_NO_COMPRESSION,
    DEFAULT_NOTIFICATIONS,
    DEFAULT_NTP_HOSTS,
    DEFAULT_P2P_ENABLED,
    DEFAULT_P2P_FETCH_FROM_PEERS,
    DEFAULT_P2P_KEY,
    DEFAULT_P2P_NO_MDNS,
    DEFAULT_P2P_PEER_READ_CAP,
    DEFAULT_P2P_PEER_SOURCES_MAX,
    DEFAULT_P2P_PORT,
    DEFAULT_P2P_PUBLISH_INVENTORY,
    DEFAULT_P2P_RENDEZVOUS,
    DEFAULT_P2P_RENDEZVOUS_TRANSPORT,
    DEFAULT_P2P_RENDEZVOUS_TRUST,
    DEFAULT_P2P_SERVE_BLOCKS,
    DEFAULT_P2P_TRUST,
    DEFAULT_P2P_UPNP_ENABLED,
    DEFAULT_PREFER_MASTER,
    DEFAULT_QUIET,
    DEFAULT_RENDEZVOUS_TIMEOUT,
    DEFAULT_RESYNC_INTERVAL,
    DEFAULT_RETRY_DELAY,
    DEFAULT_SERVER_TRUST,
    DEFAULT_SHOW_LOG_PANEL,
    DEFAULT_STABILITY_DELAY,
    DEFAULT_START_AT_LOGIN,
    DEFAULT_SYNC_DIRECTION,
    DEFAULT_TOOLTIPS,
    DEFAULT_TRASH_ENABLED,
    DEFAULT_TRASH_MAX_SIZE_GB,
    DEFAULT_TRASH_RETENTION_DAYS,
    DEFAULT_VERBOSE,
    DELETION_POLICIES,
    GUI_HTTP_TIMEOUT_MIN,
    MIN_RESYNC_INTERVAL,
    SETTINGS_APP,
    SETTINGS_ORG,
)
from hsync_desktop.crypto import load_secret, store_secret
from hsync_desktop.deletion_risk import forget_acknowledgement
from hsync_desktop.docs_links import SETTINGS_TAB_GUIDES, open_docs_link
from hsync_desktop.engine import (
    AsyncProbe,
    ProbeOutcome,
    ServerProbeResult,
    ShareTrust,
    build_probe_ssl_context,
    check_share_access,
    fetch_rendezvous_fingerprint,
    find_hsync_binary,
    get_binary_capabilities_cached,
    normalize_rendezvous_server_endpoints,
    normalize_server_endpoint,
    p2p_secret_mode,
    probe_server_health,
    provision_share_bucket,
    unverified_ssl_context,
)
from hsync_desktop.engine.server_trust_probe import (
    REASON_TRUST_CHANGED,
    REASON_TRUST_MISSING,
    REASON_TRUST_PIN_FAILED,
)
from hsync_desktop.i18n import (
    AUTO_LANGUAGE,
    register_language_callback,
    set_language,
    tr,
)
from hsync_desktop.icons import icon
from hsync_desktop.probe_messages import probe_reason_text
from hsync_desktop.settings.cli_args import (
    _relative_subdir,
    get_bandwidth_limits,
    save_bandwidth_limits,
    secure_config_file,
)
from hsync_desktop.settings.credential_dialogs import GroupKeyDialog, resolve_group_key
from hsync_desktop.settings.form_helpers import (
    _maybe_tip,
    _set_field_tooltip,
)
from hsync_desktop.settings.hsyncignore_dialog import HsyncIgnoreEditorDialog
from hsync_desktop.settings.instant_apply import (
    EDITING,
    TYPING,
    FieldSpec,
    SettingsApplier,
)
from hsync_desktop.settings.reset_state_dialog import ResetStateDialog
from hsync_desktop.settings.tab_builders import (
    build_advanced_tab,
    build_connection_banner,
    build_connection_tab,
    build_general_tab,
    build_sync_tab,
    finalize_size,
    fit_current_tab,
    set_tab_icons,
    setup_language_combo,
)
from hsync_desktop.settings.tab_indices import (
    _ADVANCED_TAB_INDEX,
    _CONNECTION_TAB_INDEX,
    _GENERAL_TAB_INDEX,
    _SYNC_TAB_INDEX,
)
from hsync_desktop.settings.tab_layout import (
    apply_label_column,
    reorganize_advanced_tab,
    reorganize_connection_tab,
    reorganize_general_tab,
    reorganize_sync_tab,
)
from hsync_desktop.settings.tab_translations import apply_translations
from hsync_desktop.settings.text_format import format_csv, format_csv_typing, format_text
from hsync_desktop.themes import THEME_DARK, THEME_LIGHT, THEME_SYSTEM
from hsync_desktop.trusted_keys import TrustedKeysDialog
from hsync_desktop.ui.loader import load_ui_widget
from hsync_desktop.widgets.dialogs import confirm, show_warning
from hsync_desktop.widgets.labels import muted_label
from hsync_desktop.widgets.secret_reveal import refresh_reveal_tooltip
from hsync_desktop.widgets.text import escape_mnemonics
from hsync_desktop.widgets.toggle_switch import ToggleSwitch
from hsync_desktop.widgets.validation import InlineError, set_field_error


def _populate_combo(combo: QComboBox, options: tuple[tuple[str, str], ...]) -> None:
    """Rebuild *combo* from ``(value, i18n key)`` options, preserving selection.

    Signals are **always** blocked: a rebuild is not a choice the user made, and
    it passes through the intermediate empty and first-item states. Every combo
    here is a live-apply field, so an unblocked rebuild would store those
    transient values (and a handler would pop its confirmation dialog) on every
    retranslation of an open window.
    """
    current = combo.currentData()
    previous = combo.blockSignals(True)
    try:
        combo.clear()
        for value, key in options:
            combo.addItem(tr(key), value)
        index = combo.findData(current)
        combo.setCurrentIndex(max(index, 0))
    finally:
        combo.blockSignals(previous)


# Windows that are open right now. A language change retranslates them, and the
# weak set means a closed (or garbage-collected) window is simply forgotten: a
# strong per-dialog i18n callback would keep every dialog ever opened alive and
# retranslate it on each change.
_OPEN_DIALOGS: weakref.WeakSet[SettingsDialog] = weakref.WeakSet()


def _retranslate_open_dialogs() -> None:
    """Retranslate every open Settings window (an i18n language-change callback)."""
    for dialog in list(_OPEN_DIALOGS):
        try:
            dialog._apply_translations()
        except RuntimeError:
            # The C++ object is already gone (Qt tore it down without ``done``):
            # the weak set drops it, and the other windows still get their text.
            continue


class SettingsDialog(QDialog):
    """Modal settings dialog with tabbed sections.

    The window applies every change as soon as its value is complete and valid
    (``hsync_desktop/settings/instant_apply.py``): it has no OK/Apply pair to
    press, only the title-bar close button (and Esc), so revealing the advanced
    options never closes it before they can be set. A value that cannot be
    applied says so inline, next to its field.
    """

    #: Emitted after a change was stored, with the area it belongs to, so the
    #: window re-applies what that area owns (theme and fonts, the path display,
    #: notifications…). Consumers: ``StartMixin._open_settings``.
    settings_applied = Signal(str)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        folder_in_use: Callable[[str], bool] | None = None,
        bucket_in_use: Callable[[str], bool] | None = None,
        engine_running: Callable[[], bool] | None = None,
        applied_ntp_hosts: Callable[[], str] | None = None,
    ) -> None:
        super().__init__(parent)
        # Optional share validators supplied by the window: a folder is owned by
        # exactly one share (one client state DB, one lock); a duplicate p2p
        # bucket means "same device" and only warns (non-blocking).
        self._folder_in_use = folder_in_use
        self._bucket_in_use = bucket_in_use
        # Time servers travel to the client only in the environment the engine is
        # launched with, so a running sync keeps the list it started with: the
        # window supplies the state and the applied value for the restart note.
        self._engine_running = engine_running
        self._applied_ntp_hosts = applied_ntp_hosts
        # Controls gated off by the binary's capabilities; never re-enabled
        # by the p2p-mode or connection-active state machines.
        self._unsupported_widgets: set[QWidget] = set()
        self._unsupported_labels: set[QLabel] = set()
        # Folder whose sync state the user asked to reset ("" = no request).
        self._reset_state_folder = ""
        # Folder the dialog opened with: the uniqueness check vetoes an edit
        # only, so a claim that predates the dialog cannot block a save.
        self._folder_loaded = ""
        # Snapshot of the stored p2p secret + its input mode, so save() can tell
        # an edited user password from an untouched legacy raw key.
        self._p2p_key_loaded = ""
        self._p2p_key_mode_loaded = "raw"
        # The stored API key: ``store_secret`` is a credential-store write, so a
        # commit only writes it when the field's value actually changed.
        self._api_key_loaded = ""
        # The stored language preference: only a change re-resolves the locale.
        self._language_loaded = "auto"
        # Values of the validated text fields as last applied: the field may show
        # an unapplied edit (its inline error), and no other commit may store it.
        self._shared_path_applied = ""
        self._share_name_applied = ""
        self._server_url_applied = ""
        self._rendezvous_applied = ""
        # Set while a refused autostart write is being rolled back, so the
        # restore's own ``toggled`` does not re-run the commit, and the state the
        # OS entry currently reflects (an unchanged switch writes nothing).
        self._restoring_start_at_login = False
        self._start_at_login_loaded = False
        # Set while the window is closing: the close-time flush stores the
        # pending values, but a share check started then would only be cancelled.
        self._closing = False
        # Values whose security question the user already declined: the flush at
        # close revisits every ``EDITING`` field and must not ask again.
        self._insecure_api_key_declined = ""
        self._rdv_key_declined = ""
        # Derived discovery-server key the dialog opened with, for the inline
        # warning and the apply-time reminder when the password changes.
        self._group_key_loaded = ""
        # Set once the user was shown the changed-password reminder in this
        # session (via "Show group key…"), so a later save does not re-ask.
        self._rdv_key_reminder_ack = False
        # Policy the dialog opened with: leaving ``keep`` is what needs a
        # confirmation, so the handler compares against this.
        self._deletion_policy_loaded = DEFAULT_DELETION_POLICY
        # Connection state owned by ``set_connection_active``; a finished probe
        # must not re-enable a button an active sync has locked.
        self._connection_active = False
        # One probe at a time for the two "Test Connection" actions. The probe
        # runs off the UI thread: the fingerprint subprocess and the HTTPS call
        # block up to their timeout, which froze the window.
        self._probe = AsyncProbe(self)
        self._probe.done.connect(self._on_probe_done)
        self._probe_target: str | None = None
        # (base_url, bucket, api_key, trust, timeout) of the share check, so the
        # explicit "create the share" action reuses exactly what was checked.
        self._share_check_args: tuple[str, str, str, ShareTrust, float] | None = None
        # The connection fields as the dialog loaded them: a commit compares
        # against this to tell a connection the user is entering (which the
        # share check verifies) from an unrelated preference.
        self._connection_loaded: tuple[object, ...] | None = None
        # One applier owns every field's trigger; it is built after load() and
        # the capability gates, so the values the dialog opens with never commit.
        self._applier: SettingsApplier | None = None

        self._load_ui()
        self.load()  # Load saved values BEFORE connecting signals
        self._connect_signals()  # Connect signals AFTER loading to avoid spurious events
        self._apply_capabilities()  # Gate controls the binary does not support
        # Initial visibility: the show-group-key row and the changed-password
        # warning follow the loaded value, not just later edits.
        self._refresh_group_key_button()
        self._refresh_rdv_key_warning()
        self._refresh_clock_group()
        self._refresh_ntp_restart_note()
        self._setup_help_shortcut()
        # Every control applies its own change from here on: there is no
        # OK/Apply button left to confirm anything.
        self._applier = SettingsApplier(self._build_apply_table(), self)
        self._applier.applied.connect(self._on_applied)
        # The loaded values are the baseline: the close-time flush skips them.
        self._applier.mark_applied()
        # A live language change retranslates this window while it stays open.
        self._join_language_callbacks()

    # ── Contextual help ───────────────────────────────────────────

    def _setup_help_shortcut(self) -> None:
        """Open the current tab's guide with the platform help key (F1).

        ``Help → Documentation`` binds F1 on the *main window* as a
        window-scoped shortcut, which stays inactive while this modal dialog is
        open, so the dialog can follow the desktop convention without stealing
        the menu command.
        """
        self._act_help_tab = QAction(self)
        self._act_help_tab.setShortcut(QKeySequence.StandardKey.HelpContents)
        self._act_help_tab.triggered.connect(self._open_tab_guide)
        self.addAction(self._act_help_tab)

    def _open_tab_guide(self) -> None:
        """Open the documentation page of the tab in front.

        The guides are ordered like the tabs (``docs_links.SETTINGS_TAB_GUIDES``
        indexes with ``tab_indices``), so an index out of range opens nothing
        instead of a wrong page.
        """
        index = self._tabs.currentIndex()
        if 0 <= index < len(SETTINGS_TAB_GUIDES):
            open_docs_link(SETTINGS_TAB_GUIDES[index])

    # ── UI loading from .ui file ─────────────────────────────────────────

    def _load_ui(self) -> None:
        """Load UI from .ui file and setup widget references."""
        load_ui_widget("settings_dialog", self)

        self._tabs: QTabWidget = self.findChild(QTabWidget, "tabWidget")  # type: ignore[assignment]

        # Advanced-visibility registries, filled by the reorganizers: whole
        # groups that appear only with the advanced options on, and individual
        # rows revealed in place inside an always-visible group.
        self._advanced_groups: list[QWidget] = []
        self._advanced_widgets: list[tuple[QWidget, ...]] = []

        build_connection_banner(self)
        build_sync_tab(self)
        build_connection_tab(self)
        build_advanced_tab(self)
        build_general_tab(self)
        set_tab_icons(self)
        setup_language_combo(self)

        self._apply_translations()
        self._apply_tooltips()
        apply_label_column(self)
        # The inline error/status rows belong to the rows the reorganizers just
        # built, so they are inserted last (the label column is already sized:
        # they span both columns and add no caption).
        self._build_inline_rows()

    # ── Sync tab grouping ─────────────────────────────────────────

    def _populate_rendezvous_trust(self) -> None:
        """Fill the rendezvous trust-policy combo (ADR-0035), preserving selection.

        The four values are the unified "identity check" set: ``auto`` (default),
        ``ask``, ``strict`` and ``none``. ``chain``/``accept-new`` stay CLI-only.
        """
        _populate_combo(
            self.p2p_rendezvous_trust,
            (
                ("auto", "trust_option.auto"),
                ("ask", "settings.p2p_rendezvous_trust_ask"),
                ("strict", "settings.p2p_rendezvous_trust_strict"),
                ("none", "settings.p2p_rendezvous_trust_none"),
            ),
        )

    def _populate_rendezvous_transport(self) -> None:
        """Fill the rendezvous transport combo (auto|quic|tcp), preserving selection.

        ``auto`` (default) races QUIC/UDP (preferred) and TLS/TCP per endpoint
        (RFC 8305); ``quic``/``tcp`` use one transport only. The vocabulary is
        the shared ``hsync_common.constants.RDV_TRANSPORTS``, so the desktop can
        never drift from the client's accepted values.
        """
        _populate_combo(
            self.p2p_rendezvous_transport,
            (
                ("auto", "settings.p2p_rendezvous_transport_auto"),
                ("quic", "settings.p2p_rendezvous_transport_quic"),
                ("tcp", "settings.p2p_rendezvous_transport_tcp"),
            ),
        )

    def _populate_deletion_policy(self) -> None:
        """Fill the deletion-policy combo, preserving the selection.

        Signals are blocked while the items are rebuilt: this runs again on
        every language change, and the intermediate (empty, then first-item)
        selections would otherwise re-enter `_on_deletion_policy_changed` and
        pop the confirmation dialog for a user who already chose `keep`.
        """
        _populate_combo(
            self.deletion_policy,
            (
                ("propagate", "settings.deletion_policy_propagate"),
                ("keep", "settings.deletion_policy_keep"),
            ),
        )

    def _populate_p2p_trust(self) -> None:
        """Fill the new-primary trust-policy combo (ADR-0040), preserving selection.

        ``auto`` (default), ``ask`` and ``strict``: the primary is self-signed, so
        ``none`` is not offered (it would disable the identity check entirely).
        """
        _populate_combo(
            self.p2p_trust,
            (
                ("auto", "trust_option.auto"),
                ("ask", "settings.p2p_trust_ask"),
                ("strict", "settings.p2p_trust_strict"),
            ),
        )

    def _open_trusted_keys(self) -> None:
        """Open the trust dialog on the rendezvous tab (p2p panel button)."""
        TrustedKeysDialog(self, initial_tab="rendezvouss").exec()

    def _open_server_trusted_keys(self) -> None:
        """Open the trust dialog on the server tab (server panel button)."""
        TrustedKeysDialog(self, initial_tab="servers").exec()

    def _populate_server_trust(self) -> None:
        """Fill the server trust-policy combo (ADR-0036), preserving selection.

        ``auto`` (default), ``ask``, ``strict`` and ``none``; ``chain`` and
        ``accept-new`` stay CLI-only.
        """
        _populate_combo(
            self.server_trust,
            (
                ("auto", "trust_option.auto"),
                ("ask", "settings.server_trust_ask"),
                ("strict", "settings.server_trust_strict"),
                ("none", "settings.server_trust_none"),
            ),
        )

    def _reorganize_general_tab(self) -> None:
        """Regroup the General tab (implementation in ``tab_layout.py``)."""
        reorganize_general_tab(self)

    def _reorganize_sync_tab(self) -> None:
        """Regroup the Sync tab (implementation in ``tab_layout.py``)."""
        reorganize_sync_tab(self)

    def _reorganize_connection_tab(self) -> None:
        """Regroup the connection tab (implementation in ``tab_layout.py``)."""
        reorganize_connection_tab(self)

    def _reorganize_advanced_tab(self) -> None:
        """Regroup the Advanced tab (implementation in ``tab_layout.py``)."""
        reorganize_advanced_tab(self)

    def _apply_translations(self) -> None:
        """Apply i18n strings (implementation in ``tab_translations.py``)."""
        apply_translations(self)
        # The restart note is not owned by ``apply_translations``; without this
        # a pending note keeps the language it was shown in.
        self._refresh_ntp_restart_note()
        # Longer labels (or a wider system font) can outgrow the fitted
        # width; re-fit so the new text is not clipped.
        self._fit_current_tab()

    def _apply_tooltips(self) -> None:
        """Apply tooltips to widgets if enabled."""
        tips = self._tips_enabled()

        for widget, key in (
            (self.shared_path, "tip.shared_path"),
            (self.bucket, "tip.bucket"),
            (self.continuous, "tip.watch"),
            (self.deletion_policy, "tip.deletion_policy"),
            (self.sync_direction_combo, "tip.sync_direction"),
            (self.resync, "tip.resync"),
            (self.retry_delay, "tip.retry_delay"),
            (self.stability_delay, "tip.stability_delay"),
            (self.max_wait, "tip.max_wait"),
            (self.min_free_disk_space, "tip.min_free_disk_space"),
            (self.max_inbound_size, "tip.max_inbound_size"),
            (self.filter_path, "tip.filter_path"),
            (self.compression_enabled, "tip.compression_enabled"),
            (self.dry_run, "tip.dry_run"),
            (self.auto_sync, "tip.auto_sync"),
            (self.auto_apply, "tip.auto_apply"),
            (self.trash_enabled, "tip.trash_enabled"),
            (self.trash_retention, "tip.trash_retention"),
            (self.trash_max_size, "tip.trash_max_size"),
            (self.ignore_patterns, "tip.ignore_patterns"),
            (self.btn_edit_hsyncignore, "tip.edit_hsyncignore"),
            (self.btn_reset_state, "tip.reset_state"),
            (self.btn_deletion_risk_reset, "tip.deletion_risk_reset"),
            (self.server_url, "tip.server_url"),
            (self.api_key, "tip.api_key"),
            (self.insecure, "tip.insecure"),
            (self.ca_cert, "tip.ca_cert"),
            (self.server_trust, "tip.server_trust"),
            (self.http_timeout, "tip.http_timeout"),
            (self.btn_manage_trusted_keys_server, "tip.manage_trusted_keys"),
            (self.mode_direct, "tip.p2p_mode"),
            (self.p2p_group, "tip.p2p_group"),
            (self.p2p_rendezvous, "tip.p2p_rendezvous"),
            (self.p2p_rendezvous_trust, "tip.p2p_rendezvous_trust"),
            (self.p2p_rendezvous_transport, "tip.p2p_rendezvous_transport"),
            (self.btn_manage_trusted_keys, "tip.manage_trusted_keys"),
            (self.btn_test_rendezvous, "tip.test_rendezvous"),
            (self.p2p_upnp, "tip.p2p_upnp"),
            (self.no_mdns, "tip.p2p_no_mdns"),
            (self.p2p_key, "tip.p2p_key"),
            (self.btn_show_group_key, "tip.show_group_key"),
            (self.p2p_port, "tip.p2p_port"),
            (self.rendezvous_timeout, "tip.rendezvous_timeout"),
            (self.ntp_hosts, "tip.ntp_hosts"),
            (self.prefer_master, "tip.prefer_master"),
            (self.never_master, "tip.never_master"),
            (self.p2p_trust, "tip.p2p_trust"),
            (self.serve_blocks, "tip.serve_blocks"),
            (self.fetch_from_peers, "tip.fetch_from_peers"),
            (self.publish_inventory, "tip.publish_inventory"),
            (self.peer_read_cap, "tip.peer_read_cap"),
            (self.peer_sources_max, "tip.peer_sources_max"),
            (self.autotune, "tip.autotune"),
            (self.max_concurrent_transfers, "tip.max_concurrent_transfers"),
            (self.delta_enabled, "tip.delta_enabled"),
            (self.delta_min_file_size, "tip.delta_min_file_size"),
            (self.delta_min_file_size_p2p, "tip.delta_min_file_size_p2p"),
            (self.mass_delete_guard, "tip.mass_delete_guard"),
            (self.mass_delete_threshold, "tip.mass_delete_threshold"),
            (self.mass_delete_percent, "tip.mass_delete_percent"),
            (self.bandwidth_upload, "tip.bandwidth_upload"),
            (self.bandwidth_download, "tip.bandwidth_download"),
            (self.verbose, "tip.verbose"),
            (self.quiet, "tip.quiet"),
            (self.logfile, "tip.logfile"),
            (self.lang_combo, "tip.language"),
            (self.theme_combo, "tip.theme"),
            (self.font_scale_combo, "tip.font_size"),
            (self.notifications_enabled, "tip.notifications"),
            (self._lbl_notifications_categories, "tip.notifications_categories"),
            (self.tooltips_enabled, "tip.tooltips"),
            (self.show_log_panel, "tip.show_log_panel"),
            (self.start_at_login, "tip.start_at_login"),
            (self.update_check, "tip.check_updates"),
        ):
            _maybe_tip(widget, key, tips)
        # A disabled toggle on a platform without an autostart mechanism still
        # explains itself, overriding the normal tooltip cleared above.
        if not autostart.is_supported():
            _set_field_tooltip(self.start_at_login, tr("tip.start_at_login_unsupported"))

        # Capability-gated controls always explain why they are unavailable,
        # overriding any normal tooltip cleared above.
        for widget in self._unsupported_widgets:
            _set_field_tooltip(widget, tr("tip.capability_unsupported"))

        # The inline reveal actions are not form fields: their tooltip/label
        # depends on the toggle state, so re-apply it here after a language or
        # preference change (and honour "show tooltips" like every other field).
        for action in (
            getattr(self, "_p2p_key_reveal", None),
            getattr(self, "_api_key_reveal", None),
        ):
            if action is not None:
                refresh_reveal_tooltip(action, tooltips_enabled=tips)

    def _apply_capabilities(self) -> None:
        """Gate p2p controls by the binary's advertised capabilities.

        Reads the capabilities document from the configured hsync binary and
        disables any p2p toggle the binary does not support — the ``p2p``
        subcommand gates the whole block, and each remaining toggle is gated by
        the flag the ``p2p`` subcommand advertises. The UI can never offer a
        control the client cannot honour. An unknown document (missing binary
        or parse failure) conservatively leaves every control enabled.
        """
        doc = get_binary_capabilities_cached()
        if doc is None:
            return
        p2p_supported = supports_subcommand(doc, "p2p")
        gated: list[tuple[str, QWidget, QLabel]] = [
            ("--prefer-master", self.prefer_master, self._lbl_prefer_master),
            ("--never-master", self.never_master, self._lbl_never_master),
            ("--p2p-trust", self.p2p_trust, self._lbl_p2p_trust),
            ("--map-data-port", self.p2p_upnp, self._lbl_p2p_upnp),
            ("--no-mdns", self.no_mdns, self._lbl_no_mdns),
        ]
        for flag, widget, label in gated:
            if p2p_supported and supports_cli_option(doc, flag, subcommand="p2p"):
                continue
            self._unsupported_widgets.add(widget)
            self._unsupported_labels.add(label)
            if isinstance(widget, ToggleSwitch) and widget.isChecked():
                widget.setChecked(False)
            widget.setEnabled(False)
            label.setEnabled(False)
            _set_field_tooltip(widget, tr("tip.capability_unsupported"))
        # The rendezvous-server field belongs to the cross-network plan: gate it
        # on the client's ``--rendezvous-server`` option.
        if not (
            p2p_supported and supports_cli_option(doc, "--rendezvous-server", subcommand="p2p")
        ):
            self._unsupported_widgets.add(self.p2p_rendezvous)
            self._unsupported_labels.add(self._lbl_p2p_rendezvous)
            self.p2p_rendezvous.setEnabled(False)
            self._lbl_p2p_rendezvous.setEnabled(False)
            _set_field_tooltip(self.p2p_rendezvous, tr("tip.capability_unsupported"))
        if not p2p_supported:
            # The p2p subcommand itself is the master gate for the direct mode:
            # without it the option is unavailable and the server is the only
            # way to reach the other devices.
            self._unsupported_widgets.add(self.mode_direct)
            self.mode_direct.setEnabled(False)
            _set_field_tooltip(self.mode_direct, tr("tip.capability_unsupported"))
            self.mode_server.setChecked(True)
        # Refresh dependent enable-state with the new gates in effect.
        self._apply_connection_mode()

        # The peer roles are p2p-only: each switch is gated on its own flag, and
        # the env-only caps on the serving flag, as the p2p subcommand advertises
        # them — an engine that lacks one flag disables exactly that control.
        role_gates: list[tuple[str, QWidget, QLabel]] = [
            ("--no-serve-peer-blocks", self.serve_blocks, self._lbl_serve_blocks),
            ("--no-fetch-from-peers", self.fetch_from_peers, self._lbl_fetch_from_peers),
            ("--no-publish-inventory", self.publish_inventory, self._lbl_publish_inventory),
            ("--no-serve-peer-blocks", self.peer_read_cap, self._lbl_peer_read_cap),
            ("--no-serve-peer-blocks", self.peer_sources_max, self._lbl_peer_sources_max),
        ]
        for role_flag, role_widget, role_label in role_gates:
            if p2p_supported and supports_cli_option(doc, role_flag, subcommand="p2p"):
                continue
            self._unsupported_widgets.add(role_widget)
            self._unsupported_labels.add(role_label)
            role_widget.setEnabled(False)
            role_label.setEnabled(False)
            _set_field_tooltip(role_widget, tr("tip.capability_unsupported"))

        # Advanced tab: engine-wide knobs are advertised by both subcommands
        # (union check, subcommand=None). Disable a control the binary cannot
        # honour rather than emitting a flag it would reject.
        advanced_gated: list[tuple[str, QWidget, QLabel]] = [
            ("--no-autotune", self.autotune, self._lbl_autotune),
            (
                "--max-concurrent-transfers",
                self.max_concurrent_transfers,
                self._lbl_max_concurrent,
            ),
            ("--no-delta", self.delta_enabled, self._lbl_delta_enabled),
            ("--delta-min-file-size", self.delta_min_file_size, self._lbl_delta_min),
            (
                "--delta-min-file-size-p2p",
                self.delta_min_file_size_p2p,
                self._lbl_delta_min_p2p,
            ),
            ("--mass-delete-guard", self.mass_delete_guard, self._lbl_mass_delete_guard),
            ("--mass-delete-threshold", self.mass_delete_threshold, self._lbl_guard_threshold),
            ("--mass-delete-percent", self.mass_delete_percent, self._lbl_guard_percent),
            ("--limit-upload", self.bandwidth_upload, self._lbl_bandwidth_upload),
            ("--limit-download", self.bandwidth_download, self._lbl_bandwidth_download),
        ]
        for adv_flag, adv_widget, adv_label in advanced_gated:
            if supports_cli_option(doc, adv_flag):
                continue
            self._unsupported_widgets.add(adv_widget)
            self._unsupported_labels.add(adv_label)
            adv_widget.setEnabled(False)
            adv_label.setEnabled(False)
            _set_field_tooltip(adv_widget, tr("tip.capability_unsupported"))

        # Sync-state reset: the maintenance ``state`` subcommand is the gate (it
        # is introspected into the capabilities document, so an older bundled
        # binary simply hides the button).
        if not supports_subcommand(doc, "state"):
            self._unsupported_widgets.add(self.btn_reset_state)
            self.btn_reset_state.setEnabled(False)
            _set_field_tooltip(self.btn_reset_state, tr("tip.capability_unsupported"))

    def _connect_signals(self) -> None:
        """Connect widget signals."""
        self.deletion_policy.currentIndexChanged.connect(self._on_deletion_policy_changed)
        self.btn_browse_shared.clicked.connect(self._on_browse_shared)
        self.prefer_master.toggled.connect(self._on_prefer_master_toggled)
        self.never_master.toggled.connect(self._on_never_master_toggled)
        self.verbose.toggled.connect(self._on_verbose_toggled)
        self.show_advanced.toggled.connect(self._on_show_advanced_toggled)
        self.dry_run.toggled.connect(self._on_simulation_toggled)
        self.sync_direction_combo.currentIndexChanged.connect(self._on_sync_direction_changed)
        self.btn_test_connection.clicked.connect(self._on_test_connection)
        self.btn_edit_hsyncignore.clicked.connect(self._on_edit_hsyncignore)
        self.btn_reset_state.clicked.connect(self._on_reset_state)
        self.btn_deletion_risk_reset.clicked.connect(self._on_reset_deletion_risk)
        self.resync.valueChanged.connect(self._normalize_resync)
        # Turning the explanations off must hide them at once, not on reopen.
        self.tooltips_enabled.toggled.connect(self._on_appearance_changed)
        self._tabs.currentChanged.connect(self._fit_current_tab)
        # The changed-password / discovery-server reminder follows either field;
        # the show-group-key row also depends on a configured discovery server.
        self.p2p_key.textChanged.connect(self._refresh_rdv_key_warning)
        self.p2p_rendezvous.textChanged.connect(self._refresh_rdv_key_warning)
        self.p2p_rendezvous.textChanged.connect(self._refresh_group_key_button)
        # "Exclude the local network" only applies while a discovery server is
        # configured, so it follows the rendezvous field.
        self.p2p_rendezvous.textChanged.connect(self._refresh_no_mdns_enabled)
        # The Clock group is always visible while no search server is configured
        # and joins the advanced rows when one is; the restart note follows the
        # field and the commits.
        self.p2p_rendezvous.textChanged.connect(self._refresh_clock_group)
        self.ntp_hosts.textChanged.connect(self._refresh_ntp_restart_note)

    def showEvent(self, event: QShowEvent) -> None:
        """Fit the first visible tab after the initial layout settles."""
        super().showEvent(event)
        QTimer.singleShot(0, self._fit_current_tab)

    def _fit_current_tab(self, _index: int | None = None) -> None:
        """Grow the dialog when the current tab would otherwise scroll."""
        fit_current_tab(self)

    def _normalize_resync(self, _value: int = 0) -> None:
        """Keep the periodic check disabled (0) or at least the client minimum."""
        value = self.resync.value()
        if 0 < value < MIN_RESYNC_INTERVAL:
            self.resync.blockSignals(True)
            self.resync.setValue(MIN_RESYNC_INTERVAL)
            self.resync.blockSignals(False)

    def _on_show_advanced_toggled(self, _checked: bool) -> None:
        """Reflect the advanced toggle immediately, then re-fit the dialog."""
        self._apply_advanced_visibility()
        finalize_size(self, allow_shrink=False)

    def _apply_advanced_visibility(self) -> None:
        """Show the Advanced tab and the advanced sections only when enabled.

        Advanced options that belong to an always-visible group are revealed *in
        place* (the reorganizers registered each row in ``_advanced_widgets``);
        groups that are wholly advanced are toggled as a unit
        (``_advanced_groups``). No "advanced" catch-all box remains.
        """
        show = self.show_advanced.isChecked()
        self._tabs.setTabVisible(_ADVANCED_TAB_INDEX, show)
        for group in self._advanced_groups:
            group.setVisible(show)
        for widgets in self._advanced_widgets:
            for widget in widgets:
                widget.setVisible(show)
        self._refresh_clock_group()
        if not show and self._tabs.currentIndex() == _ADVANCED_TAB_INDEX:
            self._tabs.setCurrentIndex(_GENERAL_TAB_INDEX)

    def _on_edit_hsyncignore(self) -> None:
        """Open the .hsyncignore editor for the currently configured shared folder."""
        shared = self.shared_path.text().strip()
        if not shared:
            QMessageBox.warning(
                self,
                tr("hsyncignore.title"),
                tr("hsyncignore.no_path_warning"),
            )
            return
        dlg = HsyncIgnoreEditorDialog(Path(shared), self)
        dlg.exec()

    def _on_reset_deletion_risk(self) -> None:
        """Bring the deletion-risk notice back after it was silenced.

        The acknowledgement is scoped to one folder and one posture, so
        forgetting it is the only way back. Nothing needs confirming before it
        happens (showing a warning again cannot destroy anything) and nothing in
        the settings changes, so there is no commit to run.
        """
        settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
        forget_acknowledgement(settings)
        settings.sync()
        QMessageBox.information(
            self,
            tr("settings.deletion_risk_reset"),
            tr("notif.deletion_risk_reset_done"),
        )

    def _on_reset_state(self) -> None:
        """Confirm a sync-state reset and hand the request to the main window.

        The dialog never touches the state DB: the window owns the engine (so it
        knows whether a sync is running) and calls the client, which takes the
        folder's instance lock. Accepting closes the dialog so the window can
        report the outcome in the log; every setting is already applied, so this
        only carries the request.
        """
        shared = self.shared_path.text().strip()
        if not shared:
            QMessageBox.warning(
                self,
                tr("settings.reset_state.title"),
                tr("settings.reset_state.no_folder"),
            )
            return
        dialog = ResetStateDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._reset_state_folder = shared
        self.accept()

    @property
    def reset_state_folder(self) -> str:
        """Folder whose sync state the user asked to reset (empty = none)."""
        return self._reset_state_folder

    def _on_deletion_policy_changed(self) -> None:
        """Ask before deletions start being applied on this device again.

        Leaving ``keep`` is the only transition that can destroy data, so it is
        the only one confirmed; cancelling puts the previous policy back.
        """
        policy = self.deletion_policy.currentData()
        if policy not in DELETION_POLICIES:
            return
        if policy == "propagate" and self._deletion_policy_loaded == "keep":
            if not confirm(
                self,
                title=tr("warn.deletion_policy_title"),
                text=tr("warn.deletion_policy_msg"),
                icon_name=QMessageBox.Icon.Warning,
            ):
                index = self.deletion_policy.findData("keep")
                self.deletion_policy.setCurrentIndex(max(index, 0))
                return
        self._deletion_policy_loaded = str(policy)
        self._refresh_dependent_controls()

    def _on_browse_shared(self) -> None:
        """Open a folder browser and store the picked folder at once.

        The picker returns a complete value, so it is committed here instead of
        waiting for a focus change the browser never triggers: the window's path
        display follows immediately, not at close.
        """
        current = self.shared_path.text() or ""
        folder = QFileDialog.getExistingDirectory(
            self,
            tr("settings.shared_path_browse"),
            current,
        )
        if folder:
            self.shared_path.setText(folder)
            if self._applier is not None:
                self._applier.commit_now(self.shared_path)

    def _direct_widgets(self) -> list[QWidget]:
        """The direct-mode controls, in the order the page presents them."""
        return [
            self.p2p_group,
            self.p2p_key,
            self.p2p_rendezvous,
            self.p2p_rendezvous_trust,
            self.p2p_rendezvous_transport,
            self.btn_manage_trusted_keys,
            self.btn_test_rendezvous,
            self.btn_show_group_key,
            self.p2p_upnp,
            self.no_mdns,
            self.p2p_port,
            self.rendezvous_timeout,
            self.ntp_hosts,
            self.prefer_master,
            self.never_master,
            self.p2p_trust,
            self.serve_blocks,
            self.fetch_from_peers,
            self.publish_inventory,
            self.peer_read_cap,
            self.peer_sources_max,
        ]

    def _server_widgets(self) -> list[QWidget]:
        """The server-mode controls, in the order the page presents them."""
        return [
            self.server_url,
            self.api_key,
            self.insecure,
            self.ca_cert,
            self.http_timeout,
            self.server_trust,
            self.btn_manage_trusted_keys_server,
            self.btn_test_connection,
        ]

    def _connection_hint_labels(self) -> tuple[QWidget, ...]:
        """The connection page's explanatory lines: the two option sentences."""
        labels: list[QWidget | None] = [
            getattr(self, "_lbl_mode_direct_desc", None),
            getattr(self, "_lbl_mode_server_desc", None),
        ]
        return tuple(label for label in labels if label is not None)

    def _apply_connection_mode(self, *_args: object) -> None:
        """Show and enable the options of the selected connection mode.

        The page carries one mode at a time: the selected half is shown and
        enabled, the other is hidden with its values intact (switching back finds
        them), and the two options above keep both modes' sentences on screen.
        This is also the one place that composes the page's three enable axes —
        the selected mode, a running sync (``_connection_active``) and the
        capabilities this binary advertises (``_unsupported_widgets``) — so they
        cannot override each other.
        """
        if not hasattr(self, "_direct_section"):
            # Wired before the page is regrouped: there is nothing to show yet.
            return
        direct = self.mode_direct.isChecked()
        locked = self._connection_active
        self._direct_section.setVisible(direct)
        self._server_section.setVisible(not direct)

        live = self._live_editable_widgets()
        for widget in self._direct_widgets() + self._server_widgets():
            widget.setEnabled(False)
        for widget in self._direct_widgets() if direct else self._server_widgets():
            widget.setEnabled(
                (not locked or widget in live) and widget not in self._unsupported_widgets
            )
        for radio in (self.mode_direct, self.mode_server):
            radio.setEnabled(not locked and radio not in self._unsupported_widgets)

        # Field labels mirror the widgets; the option sentences and the
        # inactive-mode line stay readable, they are what explains the page.
        self._set_tab_labels_enabled(
            _CONNECTION_TAB_INDEX,
            not locked,
            exclude=(*self._connection_hint_labels(), self._lbl_ntp_hosts, self._lbl_ntp_restart),
        )

        # The show-group-key action also needs a configured discovery server and
        # a non-empty shared password; the changed-password warning follows too.
        self._refresh_group_key_button()
        # "Exclude the local network" additionally needs a configured discovery
        # server, so re-evaluate it after the mode-based enable pass.
        self._refresh_no_mdns_enabled()
        self._refresh_rdv_key_warning()
        # The two halves carry different action buttons, so the reading column
        # must re-measure against the one now on screen.
        self._fit_current_tab()

    def _live_editable_widgets(self) -> set[QWidget]:
        """Direct controls that stay editable while a sync runs.

        The client reads ``HSYNC_NTP_HOSTS`` from the environment the engine is
        launched with, so a new list cannot disturb the running sync: the restart
        note under the field is the feedback (see ``_refresh_ntp_restart_note``).
        """
        return {self.ntp_hosts}

    def _set_tab_labels_enabled(
        self, tab_index: int, enabled: bool, exclude: tuple[QWidget, ...] = ()
    ) -> None:
        """Gray/restore a tab's field labels so a disabled panel reads as disabled.

        Mirrors the widget enable state: the Sync and Advanced tabs gray their
        labels while a sync is running, and the connection page composes its own
        (``_apply_connection_mode``). The tab's purpose description, the
        explanatory lines passed in ``exclude`` and labels unavailable in this
        build are left untouched.
        """
        tab = self._tabs.widget(tab_index)
        if not tab:
            return
        for label in tab.findChildren(QLabel):
            if label in exclude or label in self._unsupported_labels:
                continue
            label.setEnabled(enabled)

    def _on_prefer_master_toggled(self, checked: bool) -> None:
        """Prefer-master and never-master are mutually exclusive.

        Enabling prefer-master also meets the live incompatibility gate: with a
        non-bidirectional direction active, "Yes" returns the sync to
        bidirectional and jumps to the sync tab to review it.
        """
        if checked and self.never_master.isChecked():
            self.never_master.setChecked(False)
        if checked and self._prefer_master_conflict():
            proposed = self._maybe_warn_prefer_master(
                "warn.prefer_master_sync_msg",
                direction=self.sync_direction_combo.currentText(),
            )
            if proposed:
                self.sync_direction_combo.setCurrentIndex(0)
                self.set_current_tab(_SYNC_TAB_INDEX)
            else:
                # Keep the direction: prefer-master stays incompatible, so the
                # toggle must go back off (the invariant prefer-master =>
                # bidirectional must hold).
                self.prefer_master.setChecked(False)

    def _on_never_master_toggled(self, checked: bool) -> None:
        """Prefer-master and never-master are mutually exclusive."""
        if checked and self.prefer_master.isChecked():
            self.prefer_master.setChecked(False)

    def _set_notification_categories_enabled(self, enabled: bool) -> None:
        """Gate the per-event notification rows on the master switch.

        The category rows are plain form rows, so the master switch enables each
        caption and control instead of a container widget.
        """
        self._lbl_notifications_categories.setEnabled(enabled)
        for toggle, label in self.notification_toggles.values():
            label.setEnabled(enabled)
            toggle.setEnabled(enabled)

    def _set_trash_controls_enabled(self, enabled: bool) -> None:
        """Gate the trash spins on the "keep deleted files" switch.

        Both the restore window and the store budget are meaningless while the
        trash is off, so they follow the switch (the switch itself owns "off",
        and the spin min value would otherwise read as a number, not disabled).
        Called on the switch's ``toggled`` and once from ``load``: assigning the
        checked state does not emit ``toggled`` when it matches the widget's
        default (off), so the initial gate cannot rely on the signal.
        """
        self.trash_retention.setEnabled(enabled)
        self.trash_max_size.setEnabled(enabled)

    def _trash_and_guard_widgets(self) -> list[QWidget]:
        """Controls that only matter when this device applies a deletion."""
        return [
            self.trash_enabled,
            self.trash_retention,
            self.trash_max_size,
            self.mass_delete_guard,
            self.mass_delete_threshold,
            self.mass_delete_percent,
        ]

    def _simulation_inert_widgets(self) -> list[QWidget]:
        """Controls a Simulation Mode run makes meaningless.

        A simulated run never applies a plan, so the auto-apply toggle, the trash
        and the mass-deletion guard all change no outcome.
        """
        return [self.auto_apply, *self._trash_and_guard_widgets()]

    def _refresh_dependent_controls(self) -> None:
        """Disable the controls the current state makes inert, and say why.

        Two states are inert for these controls: **Simulation Mode** (no plan is
        applied, so the auto-apply toggle, the trash and the guard do nothing) and
        the **never-delete policy** (`keep`, so every deletion path refuses —
        watcher, reconcile, remote events and a peer's DELETE — leaving the trash
        and the guard with nothing to do; the auto-apply toggle still governs the
        no-deletion confirmation, so it stays live).

        The connection lock and the capability gates still win: this pass only
        tightens a control they left enabled, and never re-enables one they
        disabled. It restores the base tooltips before stamping the inert reason.
        """
        if not hasattr(self, "dry_run"):
            return
        if self._connection_active:
            # The running-sync lock already owns the enable state and its tip.
            return
        simulation = self.dry_run.isChecked()
        keep = self.deletion_policy.currentData() == "keep"
        if simulation:
            inert = set(self._simulation_inert_widgets())
            reason = tr("tip.inert_simulation")
        elif keep:
            inert = set(self._trash_and_guard_widgets())
            reason = tr("tip.inert_keep_deletions")
        else:
            inert = set()
            reason = ""

        for widget in self._simulation_inert_widgets():
            if widget not in self._unsupported_widgets:
                widget.setEnabled(True)
        if not inert:
            self._set_trash_controls_enabled(self.trash_enabled.isChecked())
        self._apply_tooltips()
        for widget in inert:
            if widget in self._unsupported_widgets:
                continue
            widget.setEnabled(False)
            _set_field_tooltip(widget, reason)

    def _on_simulation_toggled(self, _checked: bool) -> None:
        self._refresh_dependent_controls()

    def _on_verbose_toggled(self, checked: bool) -> None:
        """Offer to show the log panel when detailed logging would be invisible.

        Verbose output has nowhere to go while the log panel is hidden and no
        log file is configured. We do not block the option (file-only logging is
        legitimate) but offer to reveal the panel.
        """
        if not checked:
            return
        if self.show_log_panel.isChecked() or self.logfile.text().strip():
            return
        if confirm(
            self,
            title=tr("warn.verbose_no_log_title"),
            text=tr("warn.verbose_no_log_msg"),
            icon_name=QMessageBox.Icon.Question,
            default_yes=True,
        ):
            self.show_log_panel.setChecked(True)

    def _on_sync_direction_changed(self, _index: int) -> None:
        """Warn live when the picked direction conflicts with prefer-master.

        The fix here is disabling prefer-master (the user just chose the
        direction), so "Yes" turns the toggle off and jumps to its mode.
        """
        if not self._prefer_master_conflict():
            return
        if self._maybe_warn_prefer_master("warn.prefer_master_disable_msg"):
            # Do not blockSignals here: ToggleSwitch paints from the thumb
            # animation driven by `toggled`, so swallowing it leaves the
            # switch drawn as ON while checked is False and the user's click
            # re-enables it, re-triggering this prompt in a loop.
            self.prefer_master.setChecked(False)
            self.mode_direct.setChecked(True)
            self.set_current_tab(_CONNECTION_TAB_INDEX)
        else:
            # Keep prefer-master: the primary device always syncs both ways, so
            # the incompatible direction must not stay selected.
            self.sync_direction_combo.setCurrentIndex(0)

    def _normalize_server_endpoint(self) -> str | None:
        """Canonicalize the server field, or raise ``ValueError``.

        Accepts the same forms as ``HSYNC_SERVER_URL`` (bare ``host``/``host:port``/
        ``[IPv6]``/``[IPv6]:port`` or a full ``https://…`` URL) and returns the
        canonical HTTPS URL so ``_ensure_trust``/``urlsplit`` keep working.
        """
        return normalize_server_endpoint(self.server_url.text())

    def _normalize_rendezvous_server_endpoints(self) -> str | None:
        """Canonicalize the rendezvous-server field, or raise ``ValueError``."""
        return normalize_rendezvous_server_endpoints(self.p2p_rendezvous.text())

    def _on_test_connection(self) -> None:
        """Test the server connection by calling the /health endpoint."""
        if self._probe_target is not None:
            return  # a probe is already running
        url = self.server_url.text().strip()
        if not url:
            QMessageBox.warning(
                self,
                tr("settings.test_connection_title"),
                tr("settings.test_connection_no_url"),
            )
            return

        # Validate + normalize through the shared endpoint grammar to prevent
        # SSRF via file://, localhost probes, or other unexpected schemes.
        try:
            normalized = self._normalize_server_endpoint()
            assert normalized is not None  # url was non-empty above
            base = normalized.rstrip("/")
        except ValueError:
            QMessageBox.warning(
                self,
                tr("settings.test_connection_title"),
                tr("settings.invalid_server_endpoint"),
            )
            return
        ssl_context = self._test_connection_ssl_context()
        trust_policy = self.server_trust.currentData()
        timeout = float(max(GUI_HTTP_TIMEOUT_MIN, self.http_timeout.value()))
        self._start_probe(
            "server",
            lambda: self._server_probe_outcome(
                base, ssl_context, timeout, trust_policy=trust_policy
            ),
        )

    def _on_test_rendezvous(self) -> None:
        """Verify the configured rendezvous is reachable (probes its certificate)."""
        if self._probe_target is not None:
            return  # a probe is already running
        raw = self.p2p_rendezvous.text().strip()
        if not raw:
            QMessageBox.warning(
                self,
                tr("settings.test_connection_title"),
                tr("settings.test_rendezvous_no_host"),
            )
            return
        try:
            endpoints = parse_endpoint_list(raw, strict=True, default_port=RDV_DEFAULT_PORT)
        except ValueError:
            QMessageBox.warning(
                self,
                tr("settings.test_connection_title"),
                tr("settings.invalid_rendezvous_endpoint"),
            )
            return

        binary = find_hsync_binary()
        if not binary:
            QMessageBox.warning(
                self,
                tr("settings.test_connection_title"),
                tr("settings.test_rendezvous_no_binary"),
            )
            return

        # Contacting each server reads its certificate fingerprint (no pin is
        # written); every configured endpoint is probed, because the client
        # leases all of them and one unreachable server must be visible here.
        self._start_probe(
            "rendezvous",
            lambda: self._rendezvous_probe_outcome(binary, endpoints),
        )

    @Slot()
    def _on_show_group_key(self) -> None:
        """Reveal/copy the group key a protected discovery server expects."""
        if not self.p2p_key.text().strip():
            QMessageBox.warning(
                self,
                tr("settings.show_group_key_title"),
                tr("settings.show_group_key_no_password"),
            )
            return
        self._open_group_key_dialog()

    def _open_group_key_dialog(self) -> None:
        """Open the masked group-key dialog for the current Shared password.

        The key is derived from the Shared password (Settings → p2p Mode) —
        there is no token for the user to type. The dialog shows the 64-hex
        ``bucket=<key>`` line an operator needs in the server's key file.
        """
        secret = self.p2p_key.text().strip()
        if not secret:
            return
        group_key = resolve_group_key(secret, self._effective_p2p_key_mode())
        GroupKeyDialog(group_key, self.bucket.text().strip(), self).exec()

    def _group_key_from_field(self) -> str:
        """The derived key the current Shared-password field value would yield."""
        secret = self.p2p_key.text().strip()
        if not secret:
            return ""
        return resolve_group_key(secret, self._effective_p2p_key_mode())

    def _rdv_key_mismatch(self) -> bool:
        """True while a discovery server is set and the Shared password no
        longer derives the key it was provisioned with."""
        if not self.mode_direct.isChecked():
            return False
        if not str(self.p2p_rendezvous.text()).strip():
            return False
        current = self._group_key_from_field()
        return bool(current) and current != self._group_key_loaded

    def _refresh_rdv_key_warning(self) -> None:
        """Show the changed-password warning row exactly while the derived key
        for the configured discovery server no longer matches."""
        if not hasattr(self, "_lbl_p2p_key_rdv_warning"):
            return
        show = self._rdv_key_mismatch()
        self._lbl_p2p_key_rdv_warning.setVisible(show)
        group = getattr(self, "_grp_p2p_group", None)
        if isinstance(group, QGroupBox):
            layout = group.layout()
            if isinstance(layout, QFormLayout):
                layout.setRowVisible(self._lbl_p2p_key_rdv_warning, show)

    @Slot()
    def _refresh_group_key_button(self) -> None:
        """Show the Show-group-key action only when a discovery server is
        configured (the derived key matters only there) and gate it on the same
        rules as the other p2p controls, plus a non-empty Shared password."""
        if not hasattr(self, "btn_show_group_key"):
            return
        visible = self.mode_direct.isChecked() and bool(str(self.p2p_rendezvous.text()).strip())
        rendezvous_group = getattr(self, "_grp_p2p_rendezvous", None)
        if isinstance(rendezvous_group, QGroupBox):
            layout = rendezvous_group.layout()
            if isinstance(layout, QFormLayout):
                layout.setRowVisible(self.btn_show_group_key, visible)
        self.btn_show_group_key.setVisible(visible)
        usable = (
            visible
            and bool(self.p2p_key.text().strip())
            and not self._connection_active
            and self.btn_show_group_key not in self._unsupported_widgets
        )
        self.btn_show_group_key.setEnabled(usable)

    @Slot()
    def _refresh_clock_group(self) -> None:
        """Show the Clock group without Advanced while no search server is set.

        With a discovery server configured, the master/rendezvous anchors the
        clock and SNTP is only an override, so the row stays behind the advanced
        switch. Without one it is the only anchor: hiding it there would leave
        the user with no remedy for the unanchored warning.
        """
        if not hasattr(self, "_grp_p2p_clock"):
            return
        has_rendezvous = bool(str(self.p2p_rendezvous.text()).strip())
        self._grp_p2p_clock.setVisible(not has_rendezvous or self.show_advanced.isChecked())

    @Slot()
    def _refresh_ntp_restart_note(self) -> None:
        """Say that an edited Time-servers list reaches the client on the next start.

        The client reads ``HSYNC_NTP_HOSTS`` from the environment the engine is
        launched with, so a running sync keeps the list it started with; the note
        is the honest state until that restart, and disappears once it happened.
        """
        if not hasattr(self, "_lbl_ntp_restart"):
            return
        pending = (
            self._engine_running is not None
            and self._applied_ntp_hosts is not None
            and self._engine_running()
            and format_csv(self.ntp_hosts.text()) != format_csv(self._applied_ntp_hosts())
        )
        self._lbl_ntp_restart.setText(tr("settings.ntp_hosts_restart") if pending else "")
        self._lbl_ntp_restart.setVisible(pending)

    @Slot()
    def _refresh_no_mdns_enabled(self) -> None:
        """Enable "exclude the local network" only when it can apply.

        The flag removes mDNS discovery, so it is only meaningful while a
        discovery server is configured (otherwise there would be no discovery
        channel at all). It also follows the p2p-mode gate and the capability
        gate.
        """
        if not hasattr(self, "no_mdns"):
            return
        usable = (
            self.mode_direct.isChecked()
            and bool(str(self.p2p_rendezvous.text()).strip())
            and self.no_mdns not in self._unsupported_widgets
        )
        self.no_mdns.setEnabled(usable)

    def _confirm_rdv_key_update(self) -> bool:
        """Ask before applying a password change that invalidates the key on
        the configured discovery server.

        Options: "Show group key…" (opens the masked dialog with the new line,
        then continues and does not re-ask this session), "Apply" (store the
        password) and "Cancel" (keep the stored one). False leaves the stored
        password in place.
        """
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(tr("warn.p2p_key_rdv_mismatch_title"))
        box.setText(tr("warn.p2p_key_rdv_mismatch_msg"))
        show_btn = box.addButton(
            escape_mnemonics(tr("settings.show_group_key")),
            QMessageBox.ButtonRole.ActionRole,
        )
        apply_btn = box.addButton(tr("settings.apply"), QMessageBox.ButtonRole.AcceptRole)
        cancel_btn = box.addButton(tr("settings.cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(apply_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is show_btn:
            self._open_group_key_dialog()
            self._rdv_key_reminder_ack = True
            return True
        return clicked is not cancel_btn and clicked is not None

    # ── Connection probes (off the UI thread) ─────────────────────────────

    @staticmethod
    def _server_probe_outcome(
        base_url: str,
        ssl_context: ssl.SSLContext,
        timeout: float,
        *,
        trust_policy: str | None = None,
    ) -> ProbeOutcome:
        """Probe the server health endpoint, from the probe thread.

        A bare address carries the implicit default port; if that does not
        answer, try the shared 443 fallback (a reverse proxy) so this test agrees
        with the client's startup port resolution instead of failing a server
        the sync will actually reach.

        Under ``auto`` a failed chain check is retried without verification: the
        health probe sends no credentials, and ADR-0051 resolves ``auto`` to
        accept-new (TOFU) when the CA chain is not trusted, so a self-signed
        server is reachable here and pinned by the real sync.
        """
        tofu_context = unverified_ssl_context() if trust_policy == "auto" else None

        def probe(url: str) -> ServerProbeResult:
            result = probe_server_health(url, ssl_context=ssl_context, timeout=timeout)
            if not result.ok and tofu_context is not None:
                result = probe_server_health(url, ssl_context=tofu_context, timeout=timeout)
            return result

        result = probe(base_url)
        if not result.ok:
            fallback = server_fallback_url(base_url)
            if fallback is not None:
                fallback_result = probe(fallback)
                if fallback_result.ok:
                    return ProbeOutcome(True, fallback_result.status, reason=f"fallback:{fallback}")
        return ProbeOutcome(result.ok, result.status, reason=result.reason)

    @staticmethod
    def _rendezvous_probe_outcome(binary: str, endpoints: tuple) -> ProbeOutcome:
        """Read every discovery servers fingerprint, from the probe thread.

        The field accepts a list, so the outcome reports one line per server and
        fails only when none answered: a partial outage is exactly what the
        operator needs to see (the client keeps working through the others).
        """
        lines: list[str] = []
        reachable = 0
        for endpoint in endpoints:
            fingerprint = fetch_rendezvous_fingerprint(binary, endpoint.host, endpoint.port)
            where = format_authority(endpoint.host, endpoint.port or RDV_DEFAULT_PORT)
            if fingerprint:
                reachable += 1
                lines.append(f"✓ {where}: {fingerprint}")
            else:
                lines.append(f"✗ {where}: unreachable")
        return ProbeOutcome(
            reachable > 0,
            fingerprint="\n".join(lines),
            reason="" if reachable else "unreachable",
        )

    def _test_button(self, target: str) -> QPushButton:
        """The Test Connection button of the given panel."""
        return self.btn_test_connection if target == "server" else self.btn_test_rendezvous

    def _start_probe(self, target: str, job: Callable[[], ProbeOutcome]) -> None:
        """Run *job* off the UI thread, showing which panel is being tested."""
        self._probe_target = target
        # Both buttons are inert while one probe runs, so the other one must say
        # so instead of ignoring a click (``_restore_test_buttons`` reads the
        # target and only the clicked button then carries the progress label).
        self._restore_test_buttons()
        button = self._test_button(target)
        button.setText(tr("common.checking"))
        self._probe.start(job)

    # ── Share check (server mode) ─────────────────────────────────────────

    def _connection_signature(self) -> tuple[object, ...]:
        """The widget values the share check depends on, as one comparable tuple."""
        return (
            self.server_url.text().strip(),
            self.bucket.text().strip(),
            self.api_key.text(),
            self.server_trust.currentData(),
            self.insecure.isChecked(),
            self.ca_cert.text().strip(),
        )

    def _connection_changed(self) -> bool:
        """True when this session edited a field the share check depends on.

        A change that touches no connection field (theme, sync cadence,
        language…) must never depend on the server: a revoked key or an
        unreachable host would otherwise make every preference report a problem.
        """
        return (
            self._connection_loaded is not None
            and self._connection_signature() != self._connection_loaded
        )

    def _commit_connection(self) -> None:
        """Store the connection, then check a share a server has to confirm.

        The check is what turns "404 on the first sync" into an answer the user
        sees while still on the page, and it runs only when the change touched a
        field it depends on (``_connection_signature``).
        """
        changed = self._connection_changed()
        self._persist("connection")
        self._connection_loaded = self._connection_signature()
        if changed:
            self._start_share_check()
        else:
            self._hide_share_status()

    def _commit_share_name(self) -> None:
        """Record the share name as applied, then store and check the connection.

        The name has no validator, so this commit is what makes it the applied
        one: another connection field must never carry a name that is still
        being typed.
        """
        self._share_name_applied = self.bucket.text().strip()
        self._commit_connection()

    def _share_check_job(self) -> Callable[[], ProbeOutcome] | None:
        """The off-thread check of the configured share, or ``None``.

        Server mode only: the share lives on the server. A missing or
        unreachable one must be visible here instead of on the first sync, and a
        share the account cannot reach answers 404 exactly like a missing one.
        """
        if self.mode_direct.isChecked():
            return None
        try:
            normalized = self._normalize_server_endpoint()
        except ValueError:
            return None
        bucket = self.bucket.text().strip()
        api_key = self.api_key.text().strip()
        if not normalized or not bucket or not api_key:
            return None
        base = normalized.rstrip("/")
        trust = ShareTrust(
            policy=self.server_trust.currentData(),
            insecure=self.insecure.isChecked(),
            ca_cert=self.ca_cert.text().strip(),
            binary=find_hsync_binary(),
        )
        timeout = float(max(GUI_HTTP_TIMEOUT_MIN, self.http_timeout.value()))
        self._share_check_args = (base, bucket, api_key, trust, timeout)
        return lambda: check_share_access(base, bucket, api_key, trust=trust, timeout=timeout)

    def _start_share_check(self) -> None:
        """Run the share check, reporting its progress on the share row."""
        if self._closing:
            return  # the window is going away: a probe would be dropped
        job = self._share_check_job()
        if job is None:
            self._hide_share_status()
            return
        self._probe_target = "share"
        self._restore_test_buttons()
        self._show_share_hint(tr("common.checking"))
        self._probe.start(job)

    def _hide_share_status(self) -> None:
        """Clear the share row (the share is confirmed or not being checked)."""
        self._share_row.setVisible(False)
        self._lbl_share_error.show_message("")
        self._lbl_share_hint.setText("")
        self.btn_create_share.setVisible(False)

    def _show_share_hint(self, text: str) -> None:
        """Report a neutral share-check state (checking, offline, pinned)."""
        self._share_row.setVisible(True)
        self._lbl_share_error.show_message("")
        self._lbl_share_hint.setText(text)
        self._lbl_share_hint.setVisible(bool(text))
        self.btn_create_share.setVisible(False)

    def _show_share_error(self, text: str, *, offer_create: bool = False) -> None:
        """Report a share problem under the share name, optionally with the fix.

        The share name is already stored: an unreachable server or a missing
        share is a state of the connection, never a reason to drop the input.
        """
        self._share_row.setVisible(True)
        self._lbl_share_hint.setText("")
        self._lbl_share_hint.setVisible(False)
        set_field_error(self.bucket, self._lbl_share_error, text)
        self.btn_create_share.setVisible(offer_create)

    def _on_share_check_done(self, outcome: ProbeOutcome) -> None:
        """Render the share check: confirmed, or why the share is not usable."""
        if outcome.ok:
            if outcome.pinned:
                self._show_share_hint(
                    tr("settings.bucket_probe.tofu_saved").replace(
                        "{fingerprint}", outcome.fingerprint
                    )
                )
            else:
                self._hide_share_status()
            return
        if outcome.reason in (
            REASON_TRUST_MISSING,
            REASON_TRUST_CHANGED,
            REASON_TRUST_PIN_FAILED,
        ):
            self._show_share_error(
                tr(f"settings.bucket_probe.{outcome.reason}").replace(
                    "{fingerprint}", outcome.fingerprint
                )
            )
            return
        if outcome.reason == "share_missing":
            # 404 is ambiguous by design: missing *or* no membership. Creating it
            # is the only way forward when it is missing (the server makes the
            # creator the owner), but a typo would create an empty share, so the
            # creation stays an explicit action.
            self._show_share_error(tr("settings.bucket_probe.missing"), offer_create=True)
            return
        if outcome.reason == "create_quota":
            # The account owns as many shares as the server allows: only deleting
            # one (or raising the cap) can help, so name the limit.
            self._show_share_error(
                tr("settings.bucket_probe.quota").replace("{max}", str(outcome.limit or ""))
            )
            return
        if outcome.reason == "create_failed":
            self._show_share_error(tr("settings.bucket_probe.create_failed"))
            return
        # A rejected key, a malformed name or an unreachable host: the same
        # sentence the setup wizard shows for that reason.
        self._show_share_error(probe_reason_text(outcome.reason))

    @Slot()
    def _on_create_share(self) -> None:
        """Create the share on the server, then check it again.

        Runs off-thread like the check; its outcome is a fresh ``ProbeOutcome``
        so the same handler renders it (a 409 "already exists" is a success: the
        share is there, which is what the user asked for).
        """
        args = self._share_check_args
        if args is None:
            return
        base, bucket, api_key, trust, timeout = args
        self._probe_target = "share"
        self._restore_test_buttons()
        self._show_share_hint(tr("common.checking"))
        self._probe.start(
            lambda: provision_share_bucket(base, bucket, api_key, trust=trust, timeout=timeout)
        )

    @Slot(object)
    def _on_probe_done(self, outcome: object) -> None:
        """Render the probe result; the event loop stayed live meanwhile."""
        target = self._end_probe()
        if target is None or not isinstance(outcome, ProbeOutcome):
            return
        if target == "share":
            self._on_share_check_done(outcome)
            return
        if target == "rendezvous":
            # Keyed on the outcome, not on the text: the multi-server report is
            # always non-empty, so a failed probe must still take the failure
            # branch (and its warning, never a modal "success").
            if outcome.ok:
                QMessageBox.information(
                    self,
                    tr("settings.test_connection_title"),
                    tr("settings.test_rendezvous_success").replace(
                        "{fingerprint}", outcome.fingerprint
                    ),
                )
            else:
                QMessageBox.warning(
                    self,
                    tr("settings.test_connection_title"),
                    tr("settings.test_rendezvous_failure"),
                )
            return
        if outcome.ok:
            QMessageBox.information(
                self,
                tr("settings.test_connection_title"),
                tr("settings.test_connection_success"),
            )
        else:
            QMessageBox.warning(
                self,
                tr("settings.test_connection_title"),
                tr("settings.test_connection_failure"),
            )

    def _end_probe(self) -> str | None:
        """Leave the busy state; return the target whose result is still wanted."""
        target = self._probe_target
        if target is None:
            return None
        self._probe_target = None
        self._probe.cancel()
        self._restore_test_buttons()
        return target

    def _restore_test_buttons(self) -> None:
        """Restore both Test Connection labels and re-derive their enable state.

        The state belongs to the p2p-mode, capability and connection gates, so it
        is recomputed instead of blindly re-enabling a widget that an active sync
        or a missing capability must keep disabled.
        """
        p2p_enabled = self.mode_direct.isChecked()
        self.btn_test_connection.setText(tr("settings.test_connection"))
        self.btn_test_rendezvous.setText(tr("settings.test_connection"))
        busy = self._probe_target is not None
        self.btn_test_connection.setEnabled(
            not p2p_enabled
            and not busy
            and not self._connection_active
            and self.btn_test_connection not in self._unsupported_widgets
        )
        self.btn_test_rendezvous.setEnabled(
            p2p_enabled
            and not busy
            and not self._connection_active
            and self.btn_test_rendezvous not in self._unsupported_widgets
        )

    def done(self, result: int) -> None:
        """Apply a value still waiting for its typing pause, then close.

        The window closes through the title bar (or Esc), so a debounced field
        is committed here: typing a value and closing immediately must not drop
        it. Any pending probe is dropped with the dialog.
        """
        self._closing = True
        if self._applier is not None:
            self._applier.flush()
        _OPEN_DIALOGS.discard(self)
        self._end_probe()
        super().done(result)

    # ── Helpers ───────────────────────────────────────────────────────────

    def _test_connection_ssl_context(self) -> ssl.SSLContext:
        """SSL context for the Test Connection probe, honouring TLS settings.

        Delegates to the shared policy helper so the Settings probe and the setup
        wizard agree on the certificate handling.
        """
        return build_probe_ssl_context(
            insecure=self.insecure.isChecked(),
            trust_policy=self.server_trust.currentData(),
            ca_cert=self.ca_cert.text().strip(),
        )

    def _tips_enabled(self) -> bool:
        s = QSettings(SETTINGS_ORG, SETTINGS_APP)
        return bool(s.value("appearance/tooltips", True, bool))

    # ── Save / Load ──────────────────────────────────────────────────────

    def _prefer_master_conflict(self) -> bool:
        """True when an active prefer-master meets a non-bidirectional direction.

        `--prefer-master` is only emitted in p2p mode, so the conflict exists
        only while the p2p toggle is on (consumed by the live direction and
        prefer-master checks).
        """
        direction = self.sync_direction_combo.currentData() or DEFAULT_SYNC_DIRECTION
        return (
            self.mode_direct.isChecked()
            and self.prefer_master.isChecked()
            and direction != "bidirectional"
        )

    def _maybe_warn_prefer_master(self, msg_key: str, **fmt: str) -> bool:
        """Show the prefer-master/directional-sync warning for ``msg_key``.

        The message differs by trigger (direction changed vs prefer-master
        enabled) but the outcome is the same: True when the user accepts the
        proposed fix. ``fmt`` fills the placeholders of the localized message
        (e.g. the active direction label). Shared by the two live checks.
        """
        text = tr(msg_key).format(**fmt) if fmt else tr(msg_key)
        return confirm(
            self,
            title=tr("warn.prefer_master_title"),
            text=text,
            default_yes=True,
        )

    # ── Persistence (one writer per area) ────────────────────────────────

    def _persist(self, area: str) -> None:
        """Write one area's keys and flush them to disk.

        One writer per area is what lets a single field commit on its own: a
        secret is a credential-store write, so a bucket edit must not rewrite
        the API key, and a preference must never depend on the server.
        """
        s = QSettings(SETTINGS_ORG, SETTINGS_APP)
        writers: dict[str, Callable[[QSettings], None]] = {
            "connection": self._persist_connection,
            "sync": self._persist_sync,
            "advanced": self._persist_advanced,
            "p2p": self._persist_p2p,
            "output": self._persist_output,
            "appearance": self._persist_appearance,
        }
        writers[area](s)
        s.sync()
        secure_config_file()

    def _effective_p2p_key_mode(self) -> str:
        """Persist the input mode the current field value needs.

        An edited field is a user password (the existing contract). An untouched
        one keeps its stored mode, normalised by
        `engine.process.p2p_secret_mode`: a secret below the client's raw-key
        floor cannot be a group key, so it is a shared password. That also
        repairs legacy installs whose short secret was stored as ``raw`` before
        passphrases existed, instead of leaving them to the engine's startup
        error.
        """
        secret = self.p2p_key.text().strip()
        if not secret:
            return self._p2p_key_mode_loaded
        stored = "passphrase" if secret != self._p2p_key_loaded else self._p2p_key_mode_loaded
        return p2p_secret_mode(secret, stored)

    def _store_api_key(self, s: QSettings) -> None:
        """Write the API key only when it changed (a credential-store write)."""
        value = self.api_key.text()
        if value == self._api_key_loaded:
            return
        store_secret("connection/api_key", value, settings=s)
        self._api_key_loaded = value

    def _store_p2p_key(self, s: QSettings) -> None:
        """Write the Shared password and its input mode when they changed."""
        secret = self.p2p_key.text().strip()
        mode = self._effective_p2p_key_mode()
        if secret == self._p2p_key_loaded and mode == self._p2p_key_mode_loaded:
            return
        store_secret("p2p/key", secret, settings=s)
        s.setValue("p2p/key_mode", mode)
        self._p2p_key_loaded = secret
        self._p2p_key_mode_loaded = mode
        self._group_key_loaded = self._group_key_from_field()

    def _persist_connection(self, s: QSettings) -> None:
        """Write the local folder, the share name and the server connection."""
        s.setValue("path/local", self._shared_path_applied)
        self._folder_loaded = self._shared_path_applied.strip()
        s.setValue("sync/bucket", self._share_name_applied)
        s.setValue("connection/server_url", self._server_url_applied)
        self._store_api_key(s)
        s.setValue("connection/insecure", self.insecure.isChecked())
        s.setValue("connection/ca_cert", self.ca_cert.text())
        s.setValue("connection/server_trust", self.server_trust.currentData())
        s.setValue("connection/http_timeout", self.http_timeout.value())

    def _persist_sync(self, s: QSettings) -> None:
        """Write the Sync tab (the share name belongs to the connection)."""
        self._normalize_resync()
        s.setValue("sync/continuous", self.continuous.isChecked())
        s.setValue("sync/resync", self.resync.value())
        s.setValue("sync/retry_delay", self.retry_delay.value())
        s.setValue("sync/stability_delay", self.stability_delay.value())
        s.setValue("sync/max_wait", self.max_wait.value())
        s.setValue(
            "sync/deletion_policy",
            self.deletion_policy.currentData() or DEFAULT_DELETION_POLICY,
        )
        s.setValue("sync/direction", self.sync_direction_combo.currentData() or "bidirectional")
        s.setValue("sync/min_free_disk_space", self.min_free_disk_space.value())
        s.setValue("sync/max_inbound_size", self.max_inbound_size.value())
        s.setValue("sync/filter_path", self.filter_path.text())
        s.setValue("sync/compression_enabled", self.compression_enabled.isChecked())
        s.setValue("sync/dry_run", self.dry_run.isChecked())
        s.setValue("sync/auto_sync", self.auto_sync.isChecked())
        s.setValue("sync/auto_apply", self.auto_apply.isChecked())
        # From the first commit on, the key exists and the GUI's switch/window
        # win over the environment (``get_trash_enabled`` checks ``contains``).
        s.setValue("sync/trash_enabled", self.trash_enabled.isChecked())
        s.setValue("sync/trash_retention", self.trash_retention.value())
        s.setValue("sync/trash_max_size_gb", self.trash_max_size.value())
        s.setValue("sync/ignore_patterns", format_csv(self.ignore_patterns.text()))

    def _persist_advanced(self, s: QSettings) -> None:
        """Write the Advanced tab (engine tuning)."""
        s.setValue("advanced/autotune", self.autotune.isChecked())
        s.setValue("advanced/max_concurrent_transfers", self.max_concurrent_transfers.value())
        s.setValue("advanced/delta_enabled", self.delta_enabled.isChecked())
        s.setValue("advanced/delta_min_file_size_kb", self.delta_min_file_size.value())
        s.setValue("advanced/delta_min_file_size_p2p_kb", self.delta_min_file_size_p2p.value())
        s.setValue("advanced/mass_delete_guard", self.mass_delete_guard.isChecked())
        s.setValue("advanced/mass_delete_threshold", self.mass_delete_threshold.value())
        s.setValue("advanced/mass_delete_percent", self.mass_delete_percent.value())
        save_bandwidth_limits(
            self.bandwidth_upload.value() or None,
            self.bandwidth_download.value() or None,
        )

    def _persist_p2p(self, s: QSettings) -> None:
        """Write the connection mode and the direct-mode fields."""
        s.setValue("p2p/enabled", self.mode_direct.isChecked())
        s.setValue("p2p/group", self.p2p_group.text().strip())
        s.setValue("p2p/rendezvous_server_endpoints", self._rendezvous_applied)
        s.setValue(
            "p2p/rendezvous_server_trust",
            self.p2p_rendezvous_trust.currentData() or DEFAULT_P2P_RENDEZVOUS_TRUST,
        )
        s.setValue(
            "p2p/rendezvous_transport",
            self.p2p_rendezvous_transport.currentData() or DEFAULT_P2P_RENDEZVOUS_TRANSPORT,
        )
        s.setValue("p2p/upnp_enabled", self.p2p_upnp.isChecked())
        s.setValue("p2p/no_mdns", self.no_mdns.isChecked())
        self._store_p2p_key(s)
        s.setValue("p2p/port", self.p2p_port.value())
        s.setValue("p2p/rendezvous_timeout", self.rendezvous_timeout.value())
        s.setValue("p2p/ntp_hosts", format_csv(self.ntp_hosts.text()))
        s.setValue("p2p/prefer_master", self.prefer_master.isChecked())
        s.setValue("p2p/never_master", self.never_master.isChecked())
        s.setValue("p2p/trust", self.p2p_trust.currentData() or DEFAULT_P2P_TRUST)
        s.setValue("p2p/serve_blocks", self.serve_blocks.isChecked())
        s.setValue("p2p/fetch_from_peers", self.fetch_from_peers.isChecked())
        s.setValue("p2p/publish_inventory", self.publish_inventory.isChecked())
        s.setValue("p2p/peer_read_cap", self.peer_read_cap.value())
        s.setValue("p2p/peer_sources_max", self.peer_sources_max.value())

    def _persist_output(self, s: QSettings) -> None:
        """Write the logging fields."""
        s.setValue("output/verbose", self.verbose.isChecked())
        s.setValue("output/quiet", self.quiet.isChecked())
        s.setValue("output/logfile", self.logfile.text())

    def _persist_appearance(self, s: QSettings) -> None:
        """Write the General tab (appearance, notifications, startup, help)."""
        theme_value = self.theme_combo.currentData()
        if not isinstance(theme_value, str) or not theme_value:
            theme_value = THEME_DARK if self.theme_combo.currentIndex() == 1 else THEME_LIGHT
        s.setValue("appearance/theme", theme_value)
        s.setValue("appearance/font_scale", self.font_scale_combo.currentData())
        s.setValue("ui/show_advanced", self.show_advanced.isChecked())
        s.setValue("appearance/notifications", self.notifications_enabled.isChecked())
        for category, (toggle, _label) in self.notification_toggles.items():
            s.setValue(f"appearance/notifications/{category}", toggle.isChecked())
        lang_code = self.lang_combo.currentData()
        # ``set_language`` is the only writer of ``appearance/language``, and only
        # a language change itself calls it: every other appearance commit would
        # otherwise re-detect the system locale (and retranslate the open window)
        # for nothing.
        if lang_code and lang_code != self._language_loaded:
            set_language(lang_code)
            self._language_loaded = str(lang_code)
        s.setValue("appearance/tooltips", self.tooltips_enabled.isChecked())
        s.setValue("appearance/start_at_login", self.start_at_login.isChecked())
        # The update check owns its own QSettings key (``updates/check_enabled``):
        # write it through its API so the Help dialog and this tab can never
        # disagree on where the preference lives.
        from hsync_desktop import updates

        updates.set_enabled(self.update_check.isChecked())
        s.setValue("appearance/show_log", self.show_log_panel.isChecked())

    @Slot(str)
    def _on_applied(self, area: str) -> None:
        """Forward a stored change, so the window re-applies what it owns.

        An appearance change can resize the text (theme, language, font scale),
        so the page is re-fitted once the window has applied the new font: the
        deferred call runs after the window's own slot, and the fit only grows a
        window that became too small.
        """
        if area == "appearance":
            QTimer.singleShot(0, self._fit_current_tab)
        self.settings_applied.emit(area)

    # ── Per-field commits and their validation ───────────────────────────

    def _confirm_insecure_api_key(self) -> bool:
        """Warn when the API key would travel over an insecure channel.

        Mirrors the client gate that aborts when an API key is paired with
        an ``http://`` URL or with SSL verification disabled. Returns True to
        store the key, False to keep the stored one.
        """
        if self.mode_direct.isChecked():
            return True  # Server-mode settings are unused in p2p mode
        if not self.api_key.text().strip():
            return True
        url = self.server_url.text().strip().lower()
        insecure_url = url.startswith("http://")
        if not (insecure_url or self.insecure.isChecked()):
            return True
        return confirm(
            self,
            title=tr("warn.api_key_insecure_title"),
            text=tr("warn.api_key_insecure_msg"),
        )

    def _commit_api_key(self) -> None:
        """Store the API key, asking first when it would travel in the clear.

        An unchanged key is skipped, and so is one the user already declined to
        send in the clear: the close-time ``flush`` commits every ``EDITING``
        field, and re-asking a security question on every close would be a trap.
        """
        value = self.api_key.text()
        if value in (self._api_key_loaded, self._insecure_api_key_declined):
            return
        if not self._confirm_insecure_api_key():
            self._insecure_api_key_declined = value
            return
        self._commit_connection()

    def _commit_p2p_key(self) -> None:
        """Store the Shared password, asking first when it changes the group key.

        An untouched password never asks again, and neither does one whose group
        key the user already declined to publish: a declined reminder keeps the
        field and the mismatch as they are, so the close-time ``flush`` must not
        repeat the question.
        """
        secret = self.p2p_key.text().strip()
        mode = self._effective_p2p_key_mode()
        if secret == self._p2p_key_loaded and mode == self._p2p_key_mode_loaded:
            return
        if secret == self._rdv_key_declined:
            return
        if self._rdv_key_mismatch() and not self._rdv_key_reminder_ack:
            if not self._confirm_rdv_key_update():
                self._rdv_key_declined = secret
                return  # the user kept the stored password
        self._persist("p2p")

    def _commit_start_at_login(self) -> None:
        """Register/unregister the OS login item to match the toggle.

        The OS is the source of truth: a refused write puts the toggle back to
        the real state and nothing is stored, instead of a switch claiming
        something the platform refused. Restoring the switch emits ``toggled``
        again (``ToggleSwitch`` paints from that signal, so it cannot be
        swallowed), and the re-entrant commit is ignored.
        """
        if self._restoring_start_at_login:
            return
        if autostart.is_supported():
            if self.start_at_login.isChecked() == self._start_at_login_loaded:
                # The close-time flush repeats every committed field: an
                # unchanged switch must not rewrite the OS entry.
                self._persist("appearance")
                return
            try:
                autostart.set_enabled(self.start_at_login.isChecked())
                self._start_at_login_loaded = self.start_at_login.isChecked()
            except OSError as exc:
                show_warning(
                    self,
                    title=tr("settings.title"),
                    text=tr("warn.start_at_login_failed").format(error=exc),
                )
                self._restoring_start_at_login = True
                try:
                    self.start_at_login.setChecked(autostart.is_enabled())
                finally:
                    self._restoring_start_at_login = False
                return
        self._persist("appearance")

    def _validate_shared_path(self) -> str | None:
        """A folder belongs to exactly one share (one state DB, one lock)."""
        folder = self.shared_path.text().strip()
        if (
            self._folder_in_use is not None
            and folder != self._folder_loaded
            and self._folder_in_use(folder)
        ):
            return tr("shares.error.folder_duplicate")
        self._shared_path_applied = self.shared_path.text()
        return None

    def _validate_filter_path(self) -> str | None:
        """The subfolder filter is bucket-relative and never resolved."""
        try:
            _relative_subdir(self.filter_path.text())
        except ValueError:
            return tr("settings.invalid_filter_path")
        return None

    def _validate_server_url(self) -> str | None:
        """Canonicalize the server field, or report what is wrong with it."""
        try:
            normalized = self._normalize_server_endpoint()
        except ValueError:
            return tr("settings.invalid_server_endpoint")
        self._set_field_text_quietly(self.server_url, normalized)
        self._server_url_applied = str(normalized or self.server_url.text().strip())
        return None

    def _validate_rendezvous(self) -> str | None:
        """Canonicalize the discovery-server field, or report the problem."""
        try:
            normalized = self._normalize_rendezvous_server_endpoints()
        except ValueError:
            return tr("settings.invalid_rendezvous_endpoint")
        self._set_field_text_quietly(self.p2p_rendezvous, normalized)
        self._rendezvous_applied = str(normalized or self.p2p_rendezvous.text().strip())
        return None

    def _validate_p2p_key(self) -> str | None:
        """A user-typed Shared password must meet the client's strength rule."""
        if not self.mode_direct.isChecked():
            return None
        password = self.p2p_key.text().strip()
        if not password or self._effective_p2p_key_mode() != "passphrase":
            return None
        try:
            validate_group_passphrase(password)
        except WeakGroupPassphrase as exc:
            return tr(f"p2pauth.error.{exc.code}")
        return None

    @staticmethod
    def _set_field_text_quietly(field: QLineEdit, text: str | None) -> None:
        """Write *text* into *field* without re-triggering its commit.

        The value is already the one being committed (a canonical endpoint, or
        an untouched stored value put back after a rejected edit), so a second
        commit for it would only repeat the same write.
        """
        if text is None or text == field.text():
            return
        previous = field.blockSignals(True)
        field.setText(text)
        field.blockSignals(previous)

    # ── The apply table ──────────────────────────────────────────────────

    def _build_apply_table(self) -> list[FieldSpec]:
        """One spec per field: when it commits, what it writes, how it fails.

        Toggles, combos and spin boxes commit immediately (their value is
        deliberate when the signal fires); a text field waits for a pause in
        typing and a secret for the field to be left. A value that cannot be
        applied is reported under its row and stored no further.
        """
        return [
            # Sync tab: the folder and the share are the connection, and the
            # share check follows them.
            # The folder, the share and the server address commit when the field
            # is left: a half-typed value is never useful, and a pause would
            # rescan the folder and ask the server about a name being typed.
            FieldSpec(
                (self.shared_path,),
                "connection",
                self._commit_connection,
                validate=self._validate_shared_path,
                error_label=self._err_shared_path,
                mode=EDITING,
                current=self.shared_path.text,
                normalize=format_text,
            ),
            FieldSpec(
                (self.bucket,),
                "connection",
                self._commit_share_name,
                mode=EDITING,
                current=lambda: self.bucket.text().strip(),
                normalize=format_text,
            ),
            FieldSpec((self.sync_direction_combo,), "sync", partial(self._persist, "sync")),
            FieldSpec((self.continuous,), "sync", partial(self._persist, "sync")),
            FieldSpec((self.resync,), "sync", partial(self._persist, "sync")),
            FieldSpec((self.retry_delay,), "sync", partial(self._persist, "sync")),
            FieldSpec((self.stability_delay,), "sync", partial(self._persist, "sync")),
            FieldSpec((self.max_wait,), "sync", partial(self._persist, "sync")),
            FieldSpec((self.deletion_policy,), "sync", partial(self._persist, "sync")),
            FieldSpec((self.min_free_disk_space,), "sync", partial(self._persist, "sync")),
            FieldSpec((self.max_inbound_size,), "sync", partial(self._persist, "sync")),
            FieldSpec(
                (self.filter_path,),
                "sync",
                partial(self._persist, "sync"),
                validate=self._validate_filter_path,
                error_label=self._err_filter_path,
                mode=TYPING,
                current=self.filter_path.text,
                normalize=format_text,
            ),
            FieldSpec((self.compression_enabled,), "sync", partial(self._persist, "sync")),
            FieldSpec((self.dry_run,), "sync", partial(self._persist, "sync")),
            FieldSpec((self.auto_sync,), "sync", partial(self._persist, "sync")),
            FieldSpec((self.auto_apply,), "sync", partial(self._persist, "sync")),
            FieldSpec((self.trash_enabled,), "sync", partial(self._persist, "sync")),
            FieldSpec((self.trash_retention,), "sync", partial(self._persist, "sync")),
            FieldSpec((self.trash_max_size,), "sync", partial(self._persist, "sync")),
            FieldSpec(
                (self.ignore_patterns,),
                "sync",
                partial(self._persist, "sync"),
                mode=TYPING,
                current=self.ignore_patterns.text,
                normalize=format_csv_typing,
            ),
            # Connection tab, server half.
            FieldSpec(
                (self.server_url,),
                "connection",
                self._commit_connection,
                validate=self._validate_server_url,
                error_label=self._err_server_url,
                mode=EDITING,
                current=lambda: self.server_url.text().strip(),
                normalize=format_text,
            ),
            FieldSpec(
                (self.api_key,),
                "connection",
                self._commit_api_key,
                mode=EDITING,
                current=self.api_key.text,
                normalize=format_text,
            ),
            FieldSpec((self.insecure,), "connection", self._commit_connection),
            FieldSpec(
                (self.ca_cert,),
                "connection",
                self._commit_connection,
                mode=TYPING,
                current=lambda: self.ca_cert.text().strip(),
                normalize=format_text,
            ),
            FieldSpec((self.server_trust,), "connection", self._commit_connection),
            FieldSpec((self.http_timeout,), "connection", self._commit_connection),
            *self._direct_mode_specs(),
            *self._advanced_specs(),
            *self._general_specs(),
        ]

    def _direct_mode_specs(self) -> list[FieldSpec]:
        """The direct-mode half of the connection page."""
        persist = partial(self._persist, "p2p")
        return [
            FieldSpec((self.mode_direct,), "p2p", persist),
            FieldSpec(
                (self.p2p_group,),
                "p2p",
                persist,
                mode=TYPING,
                current=lambda: self.p2p_group.text().strip(),
                normalize=format_text,
            ),
            FieldSpec(
                (self.p2p_key,),
                "p2p",
                self._commit_p2p_key,
                validate=self._validate_p2p_key,
                error_label=self._err_p2p_key,
                mode=EDITING,
                current=lambda: (self.p2p_key.text().strip(), self._effective_p2p_key_mode()),
                normalize=format_text,
            ),
            FieldSpec(
                (self.p2p_rendezvous,),
                "p2p",
                persist,
                validate=self._validate_rendezvous,
                error_label=self._err_rendezvous,
                mode=TYPING,
                current=self.p2p_rendezvous.text,
                normalize=format_text,
            ),
            FieldSpec((self.p2p_rendezvous_trust,), "p2p", persist),
            FieldSpec((self.p2p_rendezvous_transport,), "p2p", persist),
            FieldSpec((self.p2p_upnp, self.no_mdns), "p2p", persist),
            FieldSpec((self.p2p_port, self.rendezvous_timeout), "p2p", persist),
            FieldSpec(
                (self.ntp_hosts,),
                "p2p",
                persist,
                mode=TYPING,
                current=self.ntp_hosts.text,
                normalize=format_csv_typing,
            ),
            FieldSpec((self.prefer_master, self.never_master), "p2p", persist),
            FieldSpec((self.p2p_trust,), "p2p", persist),
            FieldSpec(
                (self.serve_blocks, self.fetch_from_peers, self.publish_inventory), "p2p", persist
            ),
            FieldSpec((self.peer_read_cap, self.peer_sources_max), "p2p", persist),
        ]

    def _advanced_specs(self) -> list[FieldSpec]:
        """The Advanced tab: engine tuning and logging."""
        engine = partial(self._persist, "advanced")
        output = partial(self._persist, "output")
        return [
            FieldSpec((self.autotune,), "advanced", engine),
            FieldSpec((self.max_concurrent_transfers,), "advanced", engine),
            FieldSpec((self.delta_enabled,), "advanced", engine),
            FieldSpec((self.delta_min_file_size, self.delta_min_file_size_p2p), "advanced", engine),
            FieldSpec((self.mass_delete_guard,), "advanced", engine),
            FieldSpec((self.mass_delete_threshold, self.mass_delete_percent), "advanced", engine),
            FieldSpec((self.bandwidth_upload, self.bandwidth_download), "advanced", engine),
            FieldSpec((self.verbose,), "output", output),
            FieldSpec((self.quiet,), "output", output),
            FieldSpec(
                (self.logfile,),
                "output",
                output,
                mode=TYPING,
                current=self.logfile.text,
                normalize=format_text,
            ),
        ]

    def _general_specs(self) -> list[FieldSpec]:
        """The General tab: appearance, notifications, startup and help."""
        appearance = partial(self._persist, "appearance")
        specs = [
            FieldSpec((self.lang_combo,), "appearance", appearance),
            FieldSpec((self.theme_combo,), "appearance", appearance),
            FieldSpec((self.font_scale_combo,), "appearance", appearance),
            FieldSpec((self.notifications_enabled,), "appearance", appearance),
            FieldSpec((self.tooltips_enabled,), "appearance", appearance),
            FieldSpec((self.show_log_panel,), "appearance", appearance),
            FieldSpec((self.update_check,), "appearance", appearance),
            FieldSpec((self.show_advanced,), "appearance", appearance),
            # The OS login item is written first, so a refused write never
            # reaches the preferences.
            FieldSpec((self.start_at_login,), "appearance", self._commit_start_at_login),
        ]
        specs.extend(
            FieldSpec((toggle,), "appearance", appearance)
            for toggle, _label in self.notification_toggles.values()
        )
        return specs

    def _build_inline_rows(self) -> None:
        """Add the inline error rows and the share status row.

        A rejected value has no modal dialog to explain it, so each validating
        field carries a hidden row right below it; the share row also hosts the
        explicit *create the share* action.
        """
        self._err_shared_path = self._add_inline_error(self.shared_path)
        self._err_filter_path = self._add_inline_error(self.filter_path)
        self._err_server_url = self._add_inline_error(self.server_url)
        self._err_rendezvous = self._add_inline_error(self.p2p_rendezvous)
        self._err_p2p_key = self._add_inline_error(self.p2p_key)
        self._add_share_status_row()

    def _add_inline_error(self, anchor: QWidget) -> InlineError:
        """Create a hidden error label as a spanning row under *anchor*'s row."""
        error = InlineError(self)
        self._insert_spanning_row(anchor, error)
        return error

    def _add_share_status_row(self) -> None:
        """Build the share row: a hint or error line plus the create action."""
        self._share_row = QWidget(self)
        row = QHBoxLayout(self._share_row)
        row.setContentsMargins(0, 0, 0, 0)
        self._lbl_share_error = InlineError(self._share_row)
        self._lbl_share_hint = muted_label()
        self.btn_create_share = QPushButton(tr("settings.bucket_probe.create"), self._share_row)
        self.btn_create_share.setIcon(icon("list-add"))
        self.btn_create_share.setVisible(False)
        self.btn_create_share.clicked.connect(self._on_create_share)
        row.addWidget(self._lbl_share_error, 1)
        row.addWidget(self._lbl_share_hint, 1)
        row.addWidget(self.btn_create_share)
        self._share_row.setVisible(False)
        self._insert_spanning_row(self.bucket, self._share_row)

    @staticmethod
    def _insert_spanning_row(anchor: QWidget, row: QWidget) -> None:
        """Insert *row* across both columns, right below *anchor*'s form row."""
        parent = anchor.parent()
        layout = parent.layout() if isinstance(parent, QWidget) else None
        if not isinstance(layout, QFormLayout):
            return
        for index in range(layout.rowCount()):
            item = layout.itemAt(index, QFormLayout.ItemRole.FieldRole)
            if item is not None and item.widget() is anchor:
                layout.insertRow(index + 1, row)
                return

    @Slot()
    def _on_appearance_changed(self) -> None:
        """Apply a General-tab change that must be seen at once (tooltips)."""
        self._apply_tooltips()

    def _join_language_callbacks(self) -> None:
        """Take part in live language changes without keeping this window alive.

        ``register_language_callback`` ignores a callback it already holds, so
        registering per window is what re-arms the hook after a caller clears
        the list (the tests do, between cases).
        """
        _OPEN_DIALOGS.add(self)
        register_language_callback(_retranslate_open_dialogs)

    def load(self) -> None:
        """Restore settings from QSettings."""
        s = QSettings(SETTINGS_ORG, SETTINGS_APP)
        self._load_connection(s)
        self._load_sync(s)
        self._load_advanced(s)
        self._load_p2p(s)
        self._load_output(s)
        self._load_appearance(s)
        # Show the selected mode's half of the connection page.
        self._apply_connection_mode()

        # Size last: the advanced visibility and the p2p-mode gate above change
        # which rows are shown, and the size must clamp to the screen.
        finalize_size(self)
        self._connection_loaded = self._connection_signature()

    def _load_connection(self, s: QSettings) -> None:
        """Restore the local folder, the share name and the server fields.

        The share name is loaded here because the connection is what a server
        confirms: the folder, the share and the API key are one unit.
        """
        self.shared_path.setText(str(s.value("path/local", "", str)))
        self._shared_path_applied = self.shared_path.text()
        self._folder_loaded = self._shared_path_applied.strip()
        self.bucket.setText(str(s.value("sync/bucket", DEFAULT_BUCKET, str)))
        self._share_name_applied = self.bucket.text().strip()
        self.server_url.setText(str(s.value("connection/server_url", "", str)))
        self._server_url_applied = self.server_url.text().strip()
        self.api_key.setText(load_secret("connection/api_key", settings=s))
        self._api_key_loaded = self.api_key.text()
        self.insecure.setChecked(bool(s.value("connection/insecure", DEFAULT_INSECURE, bool)))
        self.ca_cert.setText(str(s.value("connection/ca_cert", DEFAULT_CA_CERT, str)))
        trust_index = self.server_trust.findData(
            s.value("connection/server_trust", DEFAULT_SERVER_TRUST, str)
        )
        self.server_trust.setCurrentIndex(max(trust_index, 0))
        self.http_timeout.setValue(
            cast(int, s.value("connection/http_timeout", DEFAULT_HTTP_TIMEOUT, int))
        )

    def _load_sync(self, s: QSettings) -> None:
        """Restore the Sync tab fields (the share name is a connection field)."""
        self.continuous.setChecked(bool(s.value("sync/continuous", DEFAULT_CONTINUOUS, bool)))
        self.resync.setValue(cast(int, s.value("sync/resync", DEFAULT_RESYNC_INTERVAL, int)))
        self.retry_delay.setValue(cast(int, s.value("sync/retry_delay", DEFAULT_RETRY_DELAY, int)))
        self.stability_delay.setValue(
            cast(int, s.value("sync/stability_delay", DEFAULT_STABILITY_DELAY, int))
        )
        self.max_wait.setValue(cast(int, s.value("sync/max_wait", DEFAULT_MAX_WAIT, int)))
        self._deletion_policy_loaded = str(
            s.value("sync/deletion_policy", DEFAULT_DELETION_POLICY, str)
        )
        index = self.deletion_policy.findData(self._deletion_policy_loaded)
        self.deletion_policy.setCurrentIndex(max(index, 0))
        saved_dir = s.value("sync/direction", DEFAULT_SYNC_DIRECTION, str)
        for i in range(self.sync_direction_combo.count()):
            if self.sync_direction_combo.itemData(i) == saved_dir:
                self.sync_direction_combo.setCurrentIndex(i)
                break
        self.min_free_disk_space.setValue(
            cast(int, s.value("sync/min_free_disk_space", DEFAULT_MIN_FREE_DISK_SPACE, int))
        )
        self.max_inbound_size.setValue(
            cast(int, s.value("sync/max_inbound_size", DEFAULT_MAX_INBOUND_SIZE, int))
        )
        self.filter_path.setText(str(s.value("sync/filter_path", DEFAULT_FILTER_PATH, str)))
        # Read new key; fall back to inverted legacy key for migration
        if s.contains("sync/compression_enabled"):
            self.compression_enabled.setChecked(
                bool(s.value("sync/compression_enabled", DEFAULT_COMPRESSION_ENABLED, bool))
            )
        else:
            # Migrate from legacy no_compression (inverted logic)
            legacy = bool(s.value("sync/no_compression", DEFAULT_NO_COMPRESSION, bool))
            self.compression_enabled.setChecked(not legacy)
        self.dry_run.setChecked(bool(s.value("sync/dry_run", DEFAULT_DRY_RUN, bool)))
        self.auto_sync.setChecked(bool(s.value("sync/auto_sync", DEFAULT_AUTO_SYNC, bool)))
        self.auto_apply.setChecked(bool(s.value("sync/auto_apply", DEFAULT_AUTO_APPLY, bool)))
        self.trash_enabled.setChecked(
            bool(s.value("sync/trash_enabled", DEFAULT_TRASH_ENABLED, bool))
        )
        self._set_trash_controls_enabled(self.trash_enabled.isChecked())
        self.trash_retention.setValue(
            # A window below one day would be "off" spelled as a number; the
            # switch owns that choice, so a stored 0 (an older build) clamps up.
            max(
                cast(int, s.value("sync/trash_retention", DEFAULT_TRASH_RETENTION_DAYS, int)),
                1,
            )
        )
        self.trash_max_size.setValue(
            cast(int, s.value("sync/trash_max_size_gb", DEFAULT_TRASH_MAX_SIZE_GB, int))
        )
        self.ignore_patterns.setText(
            str(s.value("sync/ignore_patterns", DEFAULT_IGNORE_PATTERNS, str))
        )

    def _load_advanced(self, s: QSettings) -> None:
        """Restore the Advanced tab (engine tuning) fields."""
        self.autotune.setChecked(bool(s.value("advanced/autotune", DEFAULT_AUTOTUNE, bool)))
        self.max_concurrent_transfers.setValue(
            cast(
                int,
                s.value("advanced/max_concurrent_transfers", DEFAULT_MAX_CONCURRENT_TRANSFERS, int),
            )
        )
        self.delta_enabled.setChecked(
            bool(s.value("advanced/delta_enabled", DEFAULT_DELTA_ENABLED, bool))
        )
        self.delta_min_file_size.setValue(
            cast(
                int,
                s.value("advanced/delta_min_file_size_kb", DEFAULT_DELTA_MIN_FILE_SIZE_KB, int),
            )
        )
        self.delta_min_file_size_p2p.setValue(
            cast(
                int,
                s.value(
                    "advanced/delta_min_file_size_p2p_kb",
                    DEFAULT_DELTA_MIN_FILE_SIZE_P2P_KB,
                    int,
                ),
            )
        )
        self.mass_delete_guard.setChecked(
            bool(s.value("advanced/mass_delete_guard", DEFAULT_MASS_DELETE_GUARD, bool))
        )
        self.mass_delete_threshold.setValue(
            cast(
                int,
                s.value("advanced/mass_delete_threshold", DEFAULT_MASS_DELETE_THRESHOLD, int),
            )
        )
        self.mass_delete_percent.setValue(
            cast(int, s.value("advanced/mass_delete_percent", DEFAULT_MASS_DELETE_PERCENT, int))
        )
        upload_bps, download_bps = get_bandwidth_limits()
        self.bandwidth_upload.setValue(bps_to_mbps(upload_bps))
        self.bandwidth_download.setValue(bps_to_mbps(download_bps))
        # A dialog opened with Simulation Mode already on starts with the inert
        # controls greyed out.
        self._refresh_dependent_controls()

    def _load_p2p(self, s: QSettings) -> None:
        """Restore the connection mode and the direct-mode fields."""
        direct = bool(s.value("p2p/enabled", DEFAULT_P2P_ENABLED, bool))
        self.mode_direct.setChecked(direct)
        self.mode_server.setChecked(not direct)
        self.p2p_group.setText(str(s.value("p2p/group", DEFAULT_GROUP, str)))
        self.p2p_rendezvous.setText(
            str(s.value("p2p/rendezvous_server_endpoints", DEFAULT_P2P_RENDEZVOUS, str))
        )
        self._rendezvous_applied = self.p2p_rendezvous.text().strip()
        index = self.p2p_rendezvous_trust.findData(
            str(s.value("p2p/rendezvous_server_trust", DEFAULT_P2P_RENDEZVOUS_TRUST, str))
        )
        self.p2p_rendezvous_trust.setCurrentIndex(max(index, 0))
        index = self.p2p_rendezvous_transport.findData(
            str(s.value("p2p/rendezvous_transport", DEFAULT_P2P_RENDEZVOUS_TRANSPORT, str))
        )
        self.p2p_rendezvous_transport.setCurrentIndex(max(index, 0))
        self.p2p_upnp.setChecked(bool(s.value("p2p/upnp_enabled", DEFAULT_P2P_UPNP_ENABLED, bool)))
        self.no_mdns.setChecked(bool(s.value("p2p/no_mdns", DEFAULT_P2P_NO_MDNS, bool)))
        self.p2p_key.setText(load_secret("p2p/key", DEFAULT_P2P_KEY, settings=s))
        self._p2p_key_loaded = self.p2p_key.text().strip()
        self._p2p_key_mode_loaded = str(s.value("p2p/key_mode", "raw", str)) or "raw"
        # Snapshot of the derived discovery-server key: the inline warning and
        # the apply-time reminder compare the current field against it.
        self._group_key_loaded = (
            resolve_group_key(self._p2p_key_loaded, self._p2p_key_mode_loaded)
            if self._p2p_key_loaded
            else ""
        )
        self.p2p_port.setValue(cast(int, s.value("p2p/port", DEFAULT_P2P_PORT, int)))
        self.rendezvous_timeout.setValue(
            cast(int, s.value("p2p/rendezvous_timeout", DEFAULT_RENDEZVOUS_TIMEOUT, int))
        )
        self.ntp_hosts.setText(str(s.value("p2p/ntp_hosts", DEFAULT_NTP_HOSTS, str)))
        self._refresh_clock_group()
        self._refresh_ntp_restart_note()
        self.prefer_master.setChecked(
            bool(s.value("p2p/prefer_master", DEFAULT_PREFER_MASTER, bool))
        )
        self.never_master.setChecked(bool(s.value("p2p/never_master", DEFAULT_NEVER_MASTER, bool)))
        index = self.p2p_trust.findData(str(s.value("p2p/trust", DEFAULT_P2P_TRUST, str)))
        self.p2p_trust.setCurrentIndex(max(index, 0))
        self.serve_blocks.setChecked(
            bool(s.value("p2p/serve_blocks", DEFAULT_P2P_SERVE_BLOCKS, bool))
        )
        self.fetch_from_peers.setChecked(
            bool(s.value("p2p/fetch_from_peers", DEFAULT_P2P_FETCH_FROM_PEERS, bool))
        )
        self.publish_inventory.setChecked(
            bool(s.value("p2p/publish_inventory", DEFAULT_P2P_PUBLISH_INVENTORY, bool))
        )
        self.peer_read_cap.setValue(
            cast(int, s.value("p2p/peer_read_cap", DEFAULT_P2P_PEER_READ_CAP, int))
        )
        self.peer_sources_max.setValue(
            cast(int, s.value("p2p/peer_sources_max", DEFAULT_P2P_PEER_SOURCES_MAX, int))
        )

    def _load_output(self, s: QSettings) -> None:
        """Restore the output (verbose/quiet/logfile) fields."""
        self.verbose.setChecked(bool(s.value("output/verbose", DEFAULT_VERBOSE, bool)))
        self.quiet.setChecked(bool(s.value("output/quiet", DEFAULT_QUIET, bool)))
        self.logfile.setText(str(s.value("output/logfile", DEFAULT_LOGFILE, str)))

    def _load_appearance(self, s: QSettings) -> None:
        """Restore the appearance, language, and notification fields."""
        theme_setting = str(s.value("appearance/theme", THEME_SYSTEM, str))
        theme_index = self.theme_combo.findData(theme_setting)
        if theme_index < 0:
            # Legacy values without item data: Light=0, Dark=1.
            theme_index = 1 if theme_setting == THEME_DARK else 0
        self.theme_combo.setCurrentIndex(theme_index)
        saved_font_scale = str(s.value("appearance/font_scale", DEFAULT_FONT_SCALE, str))
        font_index = self.font_scale_combo.findData(saved_font_scale)
        self.font_scale_combo.setCurrentIndex(max(font_index, 0))
        self.show_advanced.setChecked(bool(s.value("ui/show_advanced", False, bool)))
        self._apply_advanced_visibility()
        self.notifications_enabled.setChecked(
            bool(s.value("appearance/notifications", DEFAULT_NOTIFICATIONS, bool))
        )
        for category, (toggle, _label) in self.notification_toggles.items():
            toggle.setChecked(bool(s.value(f"appearance/notifications/{category}", True, bool)))
        self._set_notification_categories_enabled(self.notifications_enabled.isChecked())
        # Language
        saved_lang = str(s.value("appearance/language", AUTO_LANGUAGE, str))
        self._language_loaded = saved_lang
        for i in range(self.lang_combo.count()):
            if self.lang_combo.itemData(i) == saved_lang:
                self.lang_combo.setCurrentIndex(i)
                break
        # Tooltips
        self.tooltips_enabled.setChecked(
            bool(s.value("appearance/tooltips", DEFAULT_TOOLTIPS, bool))
        )
        # Start at OS login (minimized to the tray). On a supported platform the
        # on-disk autostart entry is the source of truth (the QSettings value is
        # only a mirror); where unsupported, disable and explain.
        if autostart.is_supported():
            self.start_at_login.setChecked(autostart.is_enabled())
        else:
            self.start_at_login.setChecked(
                bool(s.value("appearance/start_at_login", DEFAULT_START_AT_LOGIN, bool))
            )
            self.start_at_login.setEnabled(False)
            self._lbl_start_at_login.setEnabled(False)
            _set_field_tooltip(self.start_at_login, tr("tip.start_at_login_unsupported"))
        # Automatic update check (ADR-0048): read through ``updates`` so this tab
        # and the Help dialog always show the same persisted value.
        from hsync_desktop import updates

        self.update_check.setChecked(updates.is_enabled())
        # Show log panel (default: hidden)
        self.show_log_panel.setChecked(
            bool(s.value("appearance/show_log", DEFAULT_SHOW_LOG_PANEL, bool))
        )
        # The OS entry the dialog opened with: an unchanged switch writes nothing.
        self._start_at_login_loaded = self.start_at_login.isChecked()

    # ── Connection-active state management ────────────────────────────────

    def set_current_tab(self, index: int) -> None:
        """Switch the tab widget to the given index (first visible if hidden)."""
        if self._tabs and 0 <= index < self._tabs.count():
            if not self._tabs.isTabVisible(index):
                index = next(
                    (i for i in range(self._tabs.count()) if self._tabs.isTabVisible(i)),
                    index,
                )
            self._tabs.setCurrentIndex(index)

    def set_connection_active(self, active: bool) -> None:
        """Enable or disable settings that cannot be changed during sync.

        When sync is running, connection-critical settings are disabled
        (grayed out) to prevent confusing the user with changes that
        won't take effect until the next sync.

        Args:
            active: True if sync is running, False otherwise.
        """

        # Show/hide the info banner
        self._connection_banner.setVisible(active)
        self._connection_active = active
        if active:
            self._banner_text.setText(tr("settings.connection_active_warning"))

        # Tooltip to show on disabled widgets
        disabled_tip = tr("tip.disabled_during_sync") if active else ""

        # Connection page: the selected mode decides which fields apply, so its
        # enable state (mode, this lock and the capability gates) is composed in
        # one place; here it only needs the reason it is locked.
        if active:
            live = self._live_editable_widgets()
            for widget in (*self._server_widgets(), *self._direct_widgets()):
                if widget not in live:
                    _set_field_tooltip(widget, disabled_tip)
        self._apply_connection_mode()

        # Sync tab - all settings affect sync behavior
        sync_widgets: list[QWidget] = [
            self.shared_path,
            self.btn_browse_shared,
            self.bucket,
            self.auto_sync,
            self.auto_apply,
            self.trash_enabled,
            self.continuous,
            self.deletion_policy,
            self.sync_direction_combo,
            self.resync,
            self.retry_delay,
            self.stability_delay,
            self.max_wait,
            self.min_free_disk_space,
            self.max_inbound_size,
            self.filter_path,
            self.compression_enabled,
            self.dry_run,
            self.ignore_patterns,
            self.btn_edit_hsyncignore,
            self.btn_reset_state,
        ]

        # Advanced tab - engine tuning and logging need a restart
        advanced_widgets: list[QWidget] = [
            self.autotune,
            self.max_concurrent_transfers,
            self.delta_enabled,
            self.delta_min_file_size,
            self.delta_min_file_size_p2p,
            self.mass_delete_guard,
            self.mass_delete_threshold,
            self.mass_delete_percent,
            self.bandwidth_upload,
            self.bandwidth_download,
            self.verbose,
            self.logfile,
            self.btn_deletion_risk_reset,
        ]

        for widget in sync_widgets + advanced_widgets:
            widget.setEnabled(not active and widget not in self._unsupported_widgets)
            # Set tooltip explaining why it's disabled
            if active:
                _set_field_tooltip(widget, disabled_tip)

        # The two trash spins answer to two locks: this one and the trash switch.
        # The switch axis is applied last, so ending a sync cannot re-enable a
        # spin the switch keeps off (the switch itself is locked above).
        self._set_trash_controls_enabled(self.trash_enabled.isChecked() and not active)
        if active:
            _set_field_tooltip(self.trash_retention, disabled_tip)
            _set_field_tooltip(self.trash_max_size, disabled_tip)

        # Gray the field labels too, so a disabled panel reads as disabled. The
        # connection page's labels follow its own composition
        # (``_apply_connection_mode``); the General tab stays live, since
        # theme/language/startup change without a restart.
        self._set_tab_labels_enabled(_SYNC_TAB_INDEX, not active)
        self._set_tab_labels_enabled(_ADVANCED_TAB_INDEX, not active)
        if not active:
            self._apply_tooltips()

        # The Test Connection buttons follow the connection mode, the capability
        # gates and this lock: `_restore_test_buttons` owns that state and is
        # re-derived here, so a dialog opened during a sync starts consistent.
        self._restore_test_buttons()
        # Simulation Mode makes some controls meaningless; compose this after the
        # lock so it can only tighten, never re-enable a locked control.
        self._refresh_dependent_controls()
