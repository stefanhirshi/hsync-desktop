# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
System tray integration for HSYNC Desktop.

Provides a tray icon with context menu for quick access to
Show/Hide, Start/Stop, Preview changes, the notification pause, Settings and Quit.
"""

from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

from hsync_desktop.i18n import register_language_callback, tr
from hsync_desktop.themes import COLOR_CONNECTED, COLOR_DISCONNECTED, COLOR_WAITING

# Connection status → i18n key, shared by the tooltip builder.
_STATUS_KEYS = {
    "connected": "status.connected",
    "disconnected": "status.disconnected",
    "connecting": "status.connecting",
    "waiting": "status.waiting",
    "stopping": "status.stopping",
    "error": "status.error",
}


def _make_icon(color: QColor, letter: str = "H") -> QIcon:
    """Create a simple colored icon with a letter for the tray."""
    size = 64
    pix = QPixmap(size, size)
    pix.fill(QColor(0, 0, 0, 0))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(color)
    painter.setPen(QColor(0, 0, 0, 0))
    painter.drawRoundedRect(4, 4, size - 8, size - 8, 12, 12)
    painter.setPen(QColor("#FFFFFF"))
    font = QFont("Arial", 32, QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(pix.rect(), 0x0084, letter)  # AlignCenter
    painter.end()
    return QIcon(pix)


class SystemTray(QSystemTrayIcon):
    """System tray icon with context menu."""

    # Signals for menu actions
    toggle_window = Signal()
    start_requested = Signal()
    preview_changes_requested = Signal()
    stop_requested = Signal()
    settings_requested = Signal()
    wizard_requested = Signal()
    about_requested = Signal()
    open_folder_requested = Signal()
    quit_requested = Signal()
    # A system notification raised by this icon was clicked: the window must come
    # forward. Qt forwards the platform event (a balloon/notification-centre
    # click) through ``messageClicked``; this signal spells out what the window
    # should do with it.
    notification_clicked = Signal()
    # Silence every system notification for the given number of seconds, or end
    # that silence now.
    pause_notifications_requested = Signal(int)
    resume_notifications_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icons = {
            "connected": _make_icon(COLOR_CONNECTED),
            "disconnected": _make_icon(COLOR_DISCONNECTED),
            "waiting": _make_icon(COLOR_WAITING),
        }
        self.setIcon(self._icons["disconnected"])
        self.setToolTip("HSYNC Desktop - Disconnected")

        # Track whether the main window is currently visible
        self._window_visible = False

        # Context menu. The order follows the desktop convention for a status
        # icon: current state, window/folder navigation, run controls, the
        # configuration flows, app info, then Quit.
        menu = QMenu()
        # The run entries carry a tooltip (see below); a menu shows them only
        # when asked, and QMenu defaults to off.
        menu.setToolTipsVisible(True)

        # The state line is a label, not an action: the icon and the tooltip
        # carry the same fact, and naming it keeps the menu readable when the
        # icon is small.
        self._act_status = QAction("", menu)
        self._act_status.setEnabled(False)
        menu.addAction(self._act_status)
        menu.addSeparator()

        self._act_show = QAction(tr("tray.show"), menu)
        self._act_show.triggered.connect(self.toggle_window.emit)
        menu.addAction(self._act_show)

        # Navigation, not a run control: opening the synced folder from a
        # tray-only window is the everyday shortcut of a sync agent.
        self._act_open_folder = QAction(tr("tray.open_folder"), menu)
        self._act_open_folder.triggered.connect(self.open_folder_requested.emit)
        self._act_open_folder.setEnabled(False)
        menu.addAction(self._act_open_folder)

        menu.addSeparator()

        self._act_start = QAction(tr("tray.start"), menu)
        self._act_start.setToolTip(tr("tip.start"))
        self._act_start.triggered.connect(self.start_requested.emit)
        menu.addAction(self._act_start)

        self._act_stop = QAction(tr("tray.stop"), menu)
        self._act_stop.triggered.connect(self.stop_requested.emit)
        self._act_stop.setEnabled(False)
        menu.addAction(self._act_stop)

        self._act_preview_changes = QAction(tr("tray.preview_changes"), menu)
        self._act_preview_changes.setToolTip(tr("tip.preview_changes"))
        self._act_preview_changes.triggered.connect(self.preview_changes_requested.emit)
        menu.addAction(self._act_preview_changes)

        # Muting must not cost a trip to Settings: the pause lives where the
        # icon is, the way every mainstream sync client offers it.
        self._menu_notifications = QMenu(tr("tray.notifications"), menu)
        self._act_pause_30 = QAction(tr("tray.notifications_pause_30"), self._menu_notifications)
        self._act_pause_30.triggered.connect(
            lambda: self.pause_notifications_requested.emit(30 * 60)
        )
        self._menu_notifications.addAction(self._act_pause_30)
        self._act_pause_60 = QAction(tr("tray.notifications_pause_60"), self._menu_notifications)
        self._act_pause_60.triggered.connect(
            lambda: self.pause_notifications_requested.emit(60 * 60)
        )
        self._menu_notifications.addAction(self._act_pause_60)
        # Only meaningful while a pause runs; the timer below retires it on its
        # own, so the entry can never outlive the silence it describes.
        self._act_resume = QAction(tr("tray.notifications_resume"), self._menu_notifications)
        self._act_resume.setVisible(False)
        self._act_resume.triggered.connect(self.resume_notifications_requested.emit)
        self._menu_notifications.addAction(self._act_resume)
        menu.addMenu(self._menu_notifications)
        self._notifications_paused = False
        self._pause_timer = QTimer(self)
        self._pause_timer.setSingleShot(True)
        self._pause_timer.timeout.connect(self.clear_notifications_paused)

        menu.addSeparator()
        self._act_settings = QAction(tr("tray.settings"), menu)
        self._act_settings.triggered.connect(self.settings_requested.emit)
        menu.addAction(self._act_settings)

        self._act_setup_wizard = QAction(tr("tray.setup_wizard"), menu)
        self._act_setup_wizard.triggered.connect(self.wizard_requested.emit)
        menu.addAction(self._act_setup_wizard)

        menu.addSeparator()
        # App info: the About window is the same one the Help menu opens.
        self._act_about = QAction(tr("menu.help.about"), menu)
        self._act_about.triggered.connect(self.about_requested.emit)
        menu.addAction(self._act_about)

        menu.addSeparator()
        self._act_quit = QAction(tr("tray.quit"), menu)
        self._act_quit.triggered.connect(self.quit_requested.emit)
        menu.addAction(self._act_quit)

        self.setContextMenu(menu)
        self.activated.connect(self._on_activated)
        self.messageClicked.connect(self.notification_clicked.emit)

        # Track current status for tooltip updates
        self._current_status = "disconnected"
        # Simulation Mode note in the tooltip (set by the main window).
        self._simulation = False
        # The window's "last sync" wording, mirrored so the tooltip answers the
        # same question the status bar does while the window is closed.
        self._last_sync = ""
        self._last_sync_tooltip = ""
        self._act_status.setText(self._status_text())

        # Register for language change notifications
        register_language_callback(self._apply_translations)

    # ── Public helpers ───────────────────────────────────────────────────

    def update_status(self, status: str) -> None:
        """Update the tray icon, the state line and the tooltip."""
        self._current_status = status
        icon_key = (
            "connected"
            if status == "connected"
            else ("waiting" if status in ("connecting", "waiting", "stopping") else "disconnected")
        )
        self.setIcon(self._icons[icon_key])
        self._act_status.setText(self._status_text())
        self._update_tooltip()

    def _status_text(self) -> str:
        """Translated label of the current link state (the disabled state line)."""
        return tr(_STATUS_KEYS.get(self._current_status, "status.unknown"))

    def set_open_folder_enabled(self, enabled: bool) -> None:
        """Enable the "open synced folder" entry when a folder can be opened."""
        self._act_open_folder.setEnabled(enabled)

    def set_simulation(self, simulation: bool) -> None:
        """Append the Simulation Mode note to the tooltip while it is active."""
        self._simulation = simulation
        self._update_tooltip()

    def _update_tooltip(self) -> None:
        """Tray tooltip: app, connection status, last sync and, if active, the mode."""
        key = _STATUS_KEYS.get(self._current_status, self._current_status)
        text = f"HSYNC Desktop - {tr(key)}"
        if self._last_sync:
            text += f"\n{self._last_sync}"
        if self._simulation:
            text += f" ({tr('simulation.badge')})"
        self.setToolTip(text)

    def set_last_sync(self, text: str, tooltip: str = "") -> None:
        """Mirror the window's last-sync wording into the tray tooltip."""
        self._last_sync = text
        self._last_sync_tooltip = tooltip
        self._update_tooltip()

    def set_running(self, running: bool) -> None:
        """Update the run actions; the comparison entry is set by the window.

        ``set_preview_changes_enabled`` carries the window's own rule (a
        comparison in flight disables it), so this method must not touch it: the
        comparison answers while a sync runs too.
        """
        self._act_start.setEnabled(not running)
        self._act_stop.setEnabled(running)

    def set_preview_changes_enabled(self, enabled: bool) -> None:
        """Mirror the window's "can compare now" rule for the tray entry."""
        self._act_preview_changes.setEnabled(enabled)

    def set_preview_changes_tooltip(self, text: str) -> None:
        """Show the window's state-dependent wording on the comparison entry.

        The entry means the same in both engine states, but *how* it answers
        changes with the state, and only the window knows which one holds.
        """
        self._act_preview_changes.setToolTip(text)

    def set_stopping(self) -> None:
        """Disable the run actions while a stop is in flight.

        The run is still alive until the engine reports its exit, so Start must
        stay disabled too. ``set_running(False)`` restores the menu afterwards.
        """
        self._act_start.setEnabled(False)
        self._act_preview_changes.setEnabled(False)
        self._act_stop.setEnabled(False)

    def set_window_visible(self, visible: bool) -> None:
        """Update the Show/Minimize action text based on window visibility."""
        self._window_visible = visible
        self._act_show.setText(tr("tray.minimize") if visible else tr("tray.show"))

    def set_temporary_locked(self, locked: bool, *, can_restart: bool = False) -> None:
        """Gate the tray controls while a temporary share owns the engine.

        Start exists only to restart an exited session; Stop enters the typed end
        flow; Preview, Settings and the setup wizard stay disabled.
        """
        if not locked:
            self._act_preview_changes.setEnabled(True)
            self._act_settings.setEnabled(True)
            self._act_setup_wizard.setEnabled(True)
            return
        self._act_start.setEnabled(can_restart)
        self._act_stop.setEnabled(True)
        self._act_preview_changes.setEnabled(False)
        self._act_settings.setEnabled(False)
        self._act_setup_wizard.setEnabled(False)

    def set_start_enabled(self, enabled: bool) -> None:
        """Enable or disable the Start entry in the tray menu.

        The comparison entry has its own rule (it answers while a sync runs too),
        set by ``set_preview_changes_enabled``.
        """
        self._act_start.setEnabled(enabled)

    def show_notifications_paused(self, seconds: int) -> None:
        """Show the Resume entry for as long as the pause lasts."""
        self._notifications_paused = True
        self._act_resume.setVisible(True)
        self._pause_timer.start(max(int(seconds * 1000), 1))

    def clear_notifications_paused(self) -> None:
        """Retire the Resume entry: the pause ended, or the user ended it."""
        self._notifications_paused = False
        self._pause_timer.stop()
        self._act_resume.setVisible(False)

    @property
    def notifications_paused(self) -> bool:
        """True while the menu offers *Resume notifications*."""
        return self._notifications_paused

    def _apply_translations(self) -> None:
        """Apply i18n translations to menu items."""
        self._act_show.setText(tr("tray.minimize") if self._window_visible else tr("tray.show"))
        self._act_start.setText(tr("tray.start"))
        self._act_start.setToolTip(tr("tip.start"))
        self._act_preview_changes.setText(tr("tray.preview_changes"))
        # Default wording only: the window overwrites it with the state-dependent
        # text (``set_preview_changes_tooltip``).
        self._act_preview_changes.setToolTip(tr("tip.preview_changes"))
        self._menu_notifications.setTitle(tr("tray.notifications"))
        self._act_pause_30.setText(tr("tray.notifications_pause_30"))
        self._act_pause_60.setText(tr("tray.notifications_pause_60"))
        self._act_resume.setText(tr("tray.notifications_resume"))
        self._act_stop.setText(tr("tray.stop"))
        self._act_settings.setText(tr("tray.settings"))
        self._act_setup_wizard.setText(tr("tray.setup_wizard"))
        self._act_open_folder.setText(tr("tray.open_folder"))
        self._act_about.setText(tr("menu.help.about"))
        self._act_status.setText(self._status_text())
        self._act_quit.setText(tr("tray.quit"))
        self._update_tooltip()

    # ── Slots ────────────────────────────────────────────────────────────

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle_window.emit()
