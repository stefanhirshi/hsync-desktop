# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for the MainWindow core flows (settings, start, quit)."""

from __future__ import annotations

import os
import re
import sys
from contextlib import contextmanager

import pytest
from hsync_common.protocol.events import UiEventName, build_event
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QFont, QGuiApplication, QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QWidgetAction,
)

from hsync_desktop.busy import SPINNER_FRAMES
from hsync_desktop.docs_links import TROUBLESHOOTING, UPNP_PORT_MAPPING, WATCHER_LIMITS
from hsync_desktop.fonts import ui_font
from hsync_desktop.i18n import tr
from hsync_desktop.settings import InvalidSubdirFilter, SettingsDialog
from hsync_desktop.sync_stamp import SyncStamp
from tests._helpers import _patch_all, _resolve_dialog, _settings


def _stop_the_deferred_timer(monkeypatch) -> None:
    """Neutralise ``QTimer.singleShot`` in the start mixin.

    ``_on_start`` defers the run by half a second; tests drive the deferred slot
    explicitly so they stay deterministic.
    """

    class _NoTimer:
        @staticmethod
        def singleShot(*_args, **_kwargs) -> None:
            return None

    import hsync_desktop.main_window.start as start_module

    monkeypatch.setattr(start_module, "QTimer", _NoTimer)


@contextmanager
def _engine_running(window):
    """Report the engine as running for the duration of a block.

    pytest-qt closes the widget in its own teardown, which runs *after* the
    fixture finalizers: a window still claiming a running engine then tries to
    quit a process that never existed and blocks on the confirmation dialog.
    The flag is restored inside the test, whatever the outcome.
    """
    window._engine._running = True
    try:
        yield
    finally:
        window._engine._running = False


def _spy_connection_notices(monkeypatch, window) -> list[tuple]:
    """Capture the warnings the window raises, with the user-stop flag cleared."""
    calls: list[tuple] = []
    monkeypatch.setattr(
        window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
    )
    window._user_stopped = False
    return calls


class TestOpenSettings:
    def test_second_open_raises_existing_dialog(self, window, monkeypatch, qtbot):
        """A tray re-click raises the open dialog instead of stacking a new one."""

        created: list[object] = []
        real_dialog = SettingsDialog

        class _SpyDialog(real_dialog):  # type: ignore[misc]
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                created.append(self)

        raised: list[str] = []
        _patch_all(monkeypatch, "SettingsDialog", _SpyDialog)
        monkeypatch.setattr(_SpyDialog, "raise_", lambda self: raised.append("raise"))
        monkeypatch.setattr(_SpyDialog, "activateWindow", lambda self: raised.append("activate"))
        monkeypatch.setattr(_SpyDialog, "exec", lambda self: 0)

        # Simulate a dialog already open (non-blocking show instead of exec).
        window._settings_dialog = _SpyDialog(window)
        qtbot.addWidget(window._settings_dialog)
        window._open_settings()
        assert len(created) == 1
        assert raised == ["raise", "activate"]

    def test_reference_cleared_after_exec(self, window, monkeypatch):
        """The guard resets once the modal dialog closes."""

        monkeypatch.setattr(SettingsDialog, "exec", lambda self: 0)
        window._open_settings()
        assert window._settings_dialog is None


class TestRemoteIcon:
    @staticmethod
    def _run_and_record(window, monkeypatch) -> list[str]:
        """Call _update_path_display recording every icon name it requests."""
        import hsync_desktop.icons as icons_mod

        names: list[str] = []
        orig = icons_mod.icon

        def spy(name: str):
            names.append(name)
            return orig(name)

        monkeypatch.setattr(icons_mod, "icon", spy)
        window._update_path_display()
        return names

    def test_p2p_without_rendezvous_uses_p2p_icon(self, window, monkeypatch, tmp_path):
        """p2p + no rendezvous shows the peer icon."""

        s = _settings(tmp_path)
        s.setValue("p2p/rendezvous_server_endpoints", "")
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: s)
        window._local_path = str(tmp_path)
        names = self._run_and_record(window, monkeypatch)
        assert "network-p2p" in names
        assert "network-cloud" not in names
        assert window._remote_label.text() == "my-group"  # unset key: the CLI default group

    def test_server_mode_uses_cloud_icon(self, window, monkeypatch, tmp_path):
        """Server mode always shows the cloud icon."""

        s = _settings(tmp_path)
        s.setValue("p2p/enabled", False)
        s.setValue("connection/server_url", "https://srv.example.com:9753")
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: s)
        window._local_path = str(tmp_path)
        names = self._run_and_record(window, monkeypatch)
        assert "network-cloud" in names
        assert window._remote_label.text() == "srv.example.com"

    def test_header_icons_fill_their_slot(self, window, monkeypatch, tmp_path):
        """The pixmap must be rendered at the label's fixed size.

        A 24px pixmap in a 20px slot is centered and clipped, which turned the
        edge-to-edge cloud glyph into a blob. Regression guard for that mismatch.
        """
        from PySide6.QtCore import QSize

        from hsync_desktop.icons import HEADER_ICON_PX

        s = _settings(tmp_path)
        s.setValue("p2p/enabled", False)
        s.setValue("connection/server_url", "https://srv.example.com:9753")
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: s)
        window._local_path = str(tmp_path)
        window._update_path_display()

        for label in (window._path_icon_label, window._sync_dir_icon, window._remote_icon):
            assert label.size() == QSize(HEADER_ICON_PX, HEADER_ICON_PX)
            assert label.pixmap().size() == QSize(HEADER_ICON_PX, HEADER_ICON_PX)

    @pytest.mark.parametrize(
        ("group_value", "expected_label", "expected_tip_key"),
        [
            pytest.param(
                None,
                "my-group",
                "label.remote_p2p_tip",
                id="unset-key-default-group",
            ),
            pytest.param(
                "",
                "no-group",
                "label.remote_p2p_no_group_tip",
                id="cleared-group-ungrouped",
            ),
            pytest.param(
                "engineering",
                "engineering",
                "label.remote_p2p_tip",
                id="configured-group",
            ),
        ],
    )
    def test_p2p_remote_label_mirrors_group_resolution(
        self,
        window,
        monkeypatch,
        tmp_path,
        group_value,
        expected_label,
        expected_tip_key,
    ):
        "The p2p remote label reflects the CLI --group resolution."

        s = _settings(tmp_path)
        if group_value is not None:
            s.setValue("p2p/group", group_value)
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: s)
        window._local_path = str(tmp_path)
        self._run_and_record(window, monkeypatch)
        if expected_label == "no-group":
            label = tr("label.remote_p2p_no_group")
        else:
            label = expected_label
        assert window._remote_label.text() == label
        assert window._remote_label.toolTip() == tr(expected_tip_key)

    @pytest.mark.parametrize(
        ("detected", "expected"),
        [
            pytest.param("engineering", "engineering", id="reported-group"),
            pytest.param("", "no-group", id="no-group-reported"),
        ],
    )
    def test_group_detected_sets_the_remote_label(
        self, window, monkeypatch, tmp_path, detected, expected
    ):
        "A detected group names the remote; an empty report uses the no-group label."

        s = _settings(tmp_path)
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: s)
        window._on_group_detected(detected)
        if expected == "no-group":
            label = tr("label.remote_p2p_no_group")
        else:
            label = expected
        assert window._remote_label.text() == label


class TestShutdown:
    """Quit paths: the tray action confirms while syncing, Ctrl+C never prompts."""

    @staticmethod
    def _record_quit(monkeypatch) -> list[int]:
        calls: list[int] = []
        monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: calls.append(1)))
        return calls

    @staticmethod
    def _answer(monkeypatch, answer: QMessageBox.StandardButton) -> None:
        monkeypatch.setattr(QMessageBox, "exec", lambda self: answer)

    @pytest.fixture(autouse=True)
    def _tray(self, window):
        """Tray stub that keeps ``MainWindow.closeEvent`` on the minimise branch.

        pytest-qt closes the window at teardown; ``isVisible()`` always True keeps
        that path (and ``_shutdown``) from touching a real tray or a modal dialog.
        """

        class _Tray:
            def __init__(self) -> None:
                self.hidden = 0

            def hide(self) -> None:
                self.hidden += 1

            def isVisible(self) -> bool:
                return True

            def set_window_visible(self, _visible: bool) -> None:
                pass

            def set_preview_changes_enabled(self, _enabled: bool) -> None:
                pass

            def set_preview_changes_tooltip(self, _text: str) -> None:
                pass

            def set_open_folder_enabled(self, _enabled: bool) -> None:
                pass

        tray = _Tray()
        window._tray = tray  # type: ignore[assignment]
        return tray

    def test_shutdown_quits_without_prompt(self, window, monkeypatch, _tray):

        quit_calls = self._record_quit(monkeypatch)
        prompts: list[int] = []
        monkeypatch.setattr(QMessageBox, "exec", lambda self: prompts.append(1) or 0)

        window._shutdown()

        assert prompts == []  # never blocks on a dialog
        assert _tray.hidden == 1
        assert quit_calls == [1]

    def test_quit_while_syncing_can_be_cancelled(self, window, monkeypatch):

        quit_calls = self._record_quit(monkeypatch)
        window._engine._running = True
        self._answer(monkeypatch, QMessageBox.StandardButton.No)

        window._quit()

        assert quit_calls == []  # user declined; nothing shut down

    def test_quit_while_syncing_stops_engine_and_quits(self, window, monkeypatch):

        quit_calls = self._record_quit(monkeypatch)
        window._engine._running = True
        stopped: list[int] = []
        monkeypatch.setattr(window._engine, "stop_and_wait", lambda: stopped.append(1))
        self._answer(monkeypatch, QMessageBox.StandardButton.Yes)

        window._quit()

        assert stopped == [1]
        assert quit_calls == [1]

    @staticmethod
    def _fire_sigint(window) -> None:
        import signal as signal_mod

        import hsync_desktop.main as main_mod

        previous = signal_mod.getsignal(signal_mod.SIGINT)
        try:
            main_mod._install_sigint_handler(window)
            handler = signal_mod.getsignal(signal_mod.SIGINT)
            assert callable(handler)
            handler(signal_mod.SIGINT, None)
        finally:
            signal_mod.signal(signal_mod.SIGINT, previous)

    def test_sigint_quits_when_idle(self, window, monkeypatch, _tray):

        quit_calls = self._record_quit(monkeypatch)

        self._fire_sigint(window)

        assert quit_calls == [1]

    def test_sigint_confirms_while_syncing_and_can_be_cancelled(self, window, monkeypatch, _tray):

        quit_calls = self._record_quit(monkeypatch)
        window._engine._running = True
        self._answer(monkeypatch, QMessageBox.StandardButton.No)

        self._fire_sigint(window)

        assert quit_calls == []  # user declined; sync keeps running

    def test_sigint_confirms_while_syncing_and_quits_on_yes(self, window, monkeypatch, _tray):

        quit_calls = self._record_quit(monkeypatch)
        window._engine._running = True
        stopped: list[int] = []
        monkeypatch.setattr(window._engine, "stop_and_wait", lambda: stopped.append(1))
        self._answer(monkeypatch, QMessageBox.StandardButton.Yes)

        self._fire_sigint(window)

        assert stopped == [1]
        assert quit_calls == [1]


class TestEngineStartFailure:
    """A failed engine start must be visible, not a silent no-op."""

    @staticmethod
    def _capture_dialogs(monkeypatch) -> list[QMessageBox]:
        shown: list[QMessageBox] = []
        monkeypatch.setattr(QMessageBox, "exec", lambda self: shown.append(self) or 0)
        return shown

    def test_start_engine_shows_dialog_and_logs_error(self, window, monkeypatch):
        shown = self._capture_dialogs(monkeypatch)

        def failing_start(_args, **kwargs):
            window._engine.error_occurred.emit("hsync binary not found.", "start", "", "")
            return False

        monkeypatch.setattr(window._engine, "start", failing_start)

        assert window._start_engine(["p2p"]) is False
        assert len(shown) == 1
        assert shown[0].text() == tr("notif.engine_start_failed")
        assert "hsync binary not found." in shown[0].informativeText()
        assert "hsync binary not found." in window._log_view.toPlainText()

    def test_start_engine_success_shows_no_dialog(self, window, monkeypatch):
        shown = self._capture_dialogs(monkeypatch)
        monkeypatch.setattr(window._engine, "start", lambda _args, **kwargs: True)

        assert window._start_engine(["p2p"]) is True
        assert shown == []

    def test_continue_after_disclaimer_reports_start_failure(self, window, monkeypatch, tmp_path):

        shown = self._capture_dialogs(monkeypatch)
        # Skip the pre-flight prompts so the start attempt is reached directly.
        monkeypatch.setattr(window, "_check_deletion_risk", lambda **_: True)
        monkeypatch.setattr(window, "_check_keyless_p2p", lambda: True)
        monkeypatch.setattr(window, "_check_disk_space", lambda: True)
        monkeypatch.setattr(window, "_ensure_trust", lambda continuation: continuation())
        _patch_all(monkeypatch, "build_hsync_args", lambda *a, **k: ["p2p"])
        window._local_path = str(tmp_path)
        window._pending_sync_path = str(tmp_path)

        def failing_start(_args, **kwargs):
            window._engine.error_occurred.emit("Failed to start hsync process.", "start", "", "")
            return False

        monkeypatch.setattr(window._engine, "start", failing_start)

        window._continue_start_after_disclaimer()

        assert len(shown) == 1
        assert shown[0].text() == tr("notif.engine_start_failed")
        # The window is left usable (start re-enabled), not stuck mid-start.
        assert window._btn_start.isEnabled()
        assert not window._btn_stop.isEnabled()

    def test_startup_exit_before_ready_reports_once(self, window, monkeypatch):
        """A config error exits normally with code 1: it must still be reported."""
        shown = self._capture_dialogs(monkeypatch)
        notified: list[tuple[str, str]] = []
        monkeypatch.setattr(window, "_notify_error", lambda t, m: notified.append((t, m)))
        monkeypatch.setattr(window._engine, "start", lambda _args, **kwargs: True)

        assert window._start_engine(["p2p"]) is True
        # Started, then died before readiness (the exit-time safety net).
        window._engine.startup_failed.emit(1, "ERROR: No API key configured")
        window._on_process_finished(1, "normal")

        assert len(shown) == 1
        assert tr("notif.engine_startup_failed").replace("{code}", "1") in shown[0].text()
        assert "No API key configured" in shown[0].informativeText()
        assert "No API key configured" in window._log_view.toPlainText()
        assert notified == []  # a manual start is modal, not a tray-only notice

    def test_structured_startup_error_is_reported_with_the_exit_code(self, window, monkeypatch):
        shown = self._capture_dialogs(monkeypatch)
        monkeypatch.setattr(window._engine, "start", lambda _args, **kwargs: True)

        assert window._start_engine(["p2p"]) is True
        # Structured event first, then the process exit carries the code.
        window._on_engine_error("No API key configured.", "startup")
        window._on_process_finished(1, "normal")

        assert len(shown) == 1
        assert shown[0].informativeText() == "No API key configured."
        assert tr("notif.engine_startup_failed").replace("{code}", "1") in shown[0].text()

    def test_automatic_startup_failure_uses_the_banner_not_a_modal(self, window, monkeypatch):
        """An autostart in the tray must not raise an invisible blocking modal."""
        shown = self._capture_dialogs(monkeypatch)
        notified: list[tuple[str, str]] = []
        monkeypatch.setattr(window, "_notify_error", lambda t, m: notified.append((t, m)))
        monkeypatch.setattr(window._engine, "start", lambda _args, **kwargs: True)

        window._start_is_automatic = True
        try:
            assert window._start_engine(["p2p"]) is True
            window._engine.startup_failed.emit(1, "ERROR: bad config")
        finally:
            window._start_is_automatic = False

        assert shown == []
        assert notified and "bad config" in notified[0][1]

    def test_ready_then_exit_is_not_a_startup_failure(self, window, monkeypatch):
        shown = self._capture_dialogs(monkeypatch)
        monkeypatch.setattr(window._engine, "start", lambda _args, **kwargs: True)

        assert window._start_engine(["p2p"]) is True
        window._engine._handle_event(build_event(UiEventName.ready))
        window._on_process_finished(0, "normal")

        assert shown == []

    def test_a_fatal_exit_after_ready_reports_the_client_reason(self, window, monkeypatch):
        """A refusal after readiness (the folder's instance lock) used to be silent."""
        shown = self._capture_dialogs(monkeypatch)
        monkeypatch.setattr(window._engine, "start", lambda _args, **kwargs: True)

        assert window._start_engine(["p2p"]) is True
        window._engine._handle_event(build_event(UiEventName.ready))
        window._engine.fatal_exit.emit(
            1, "Another hsync process is already syncing '/data/photos' (pid 42)."
        )

        assert len(shown) == 1
        assert shown[0].text() == tr("notif.engine_stopped").replace("{code}", "1")
        assert "already syncing" in shown[0].informativeText()
        assert "already syncing" in window._log_view.toPlainText()

    def test_a_fatal_exit_is_not_reported_twice(self, window, monkeypatch):
        """An error the client already explained must not raise a second report."""
        shown = self._capture_dialogs(monkeypatch)
        monkeypatch.setattr(window._engine, "start", lambda _args, **kwargs: True)
        monkeypatch.setattr(window, "_notify_error", lambda *_args: None)

        assert window._start_engine(["p2p"]) is True
        window._engine._handle_event(
            build_event(UiEventName.error, message="Connection lost", reason="connection")
        )
        window._engine.fatal_exit.emit(1, "Connection lost")

        assert shown == []

    def test_a_fatal_exit_after_a_user_stop_is_not_reported(self, window, monkeypatch):
        shown = self._capture_dialogs(monkeypatch)
        monkeypatch.setattr(window._engine, "start", lambda _args, **kwargs: True)

        assert window._start_engine(["p2p"]) is True
        window._user_stopped = True
        window._engine.fatal_exit.emit(1, "whatever")

        assert shown == []

    def test_an_automatic_fatal_exit_uses_the_banner(self, window, monkeypatch):
        """An autostart in the tray must not raise an invisible blocking modal."""
        shown = self._capture_dialogs(monkeypatch)
        notified: list[tuple[str, str]] = []
        monkeypatch.setattr(window, "_notify_error", lambda t, m: notified.append((t, m)))
        monkeypatch.setattr(window._engine, "start", lambda _args, **kwargs: True)

        window._start_is_automatic = True
        try:
            assert window._start_engine(["p2p"]) is True
            window._engine.fatal_exit.emit(1, "Another hsync process is already syncing")
        finally:
            window._start_is_automatic = False

        assert shown == []
        assert notified and "already syncing" in notified[0][1]


class TestAboutMenu:
    """The Help > About entry is just 'About' / 'Informazioni', not the app name."""

    def test_about_action_uses_the_short_label(self, window):
        assert window._act_help_about.text() == tr("menu.help.about")
        assert "HSYNC" not in window._act_help_about.text()


class TestSecurityRejectedLog:
    """An unsafe remote path refused by the client is surfaced to the user."""

    def test_logs_the_refusal_with_detail(self, window):
        window._on_security_rejected("download", "../../etc/passwd", "unsafe remote path rejected")
        text = window._log_view.toPlainText()
        assert "../../etc/passwd" in text
        assert "unsafe remote path rejected" in text


class TestStatusLifecycle:
    """The bottom-left status follows the engine lifecycle instead of sticking."""

    @staticmethod
    def _bypass_start_prompts(monkeypatch, window, tmp_path):
        monkeypatch.setattr(window, "_check_deletion_risk", lambda **_: True)
        monkeypatch.setattr(window, "_check_keyless_p2p", lambda: True)
        monkeypatch.setattr(window, "_check_disk_space", lambda: True)
        monkeypatch.setattr(window, "_ensure_trust", lambda continuation: continuation())
        _patch_all(monkeypatch, "build_hsync_args", lambda *a, **k: ["p2p"])
        window._local_path = str(tmp_path)
        window._pending_sync_path = str(tmp_path)

    def test_start_shows_connecting(self, window, monkeypatch, tmp_path):
        self._bypass_start_prompts(monkeypatch, window, tmp_path)
        monkeypatch.setattr(window, "_start_engine", lambda _args, **kwargs: True)

        window._continue_start_after_disclaimer()

        assert window._status_label.text() == tr("status.connecting")

    def test_process_finished_drops_to_disconnected(self, window):
        window._on_status("connecting")

        window._on_process_finished(0, "stopped")

        assert window._status_label.text() == tr("status.disconnected")

    def test_process_finished_avoids_the_connection_lost_side_effects(self, window, monkeypatch):
        called: list[str] = []
        monkeypatch.setattr(window, "_on_status", lambda status: called.append(status))

        window._on_process_finished(0, "stopped")

        # The terminal status is set through the side-effect-free helper, so a
        # normal stop never fires the "connection lost" notification.
        assert called == []
        assert window._status_label.text() == tr("status.disconnected")


class TestPeerCountLifecycle:
    """The device count is cleared when the link drops (no stale "N/M")."""

    def test_disconnected_clears_the_peer_count(self, window):
        window._on_peers(1, 2)
        assert window._peers_label.text() == "1/2"

        window._on_status("disconnected")

        assert window._peers_label.text() == "–"

    def test_waiting_clears_the_peer_count(self, window):
        window._on_peers(2, 2)

        window._on_status("waiting")

        assert window._peers_label.text() == "–"

    def test_process_finished_clears_the_peer_count(self, window):
        window._on_peers(1, 2)

        window._on_process_finished(0, "stopped")

        assert window._peers_label.text() == "–"


class TestConnectionLostNotification:
    """A live link that stays silent raises one "connection lost" toast.

    The client reports a drop as "waiting" (server mode, p2p) or, when the
    process ends, as "disconnected". The drop is a *suspicion* first — the client
    retries on its own — so the toast fires only when the confirmation window
    expires, exactly once per loss, and only when a link actually existed.
    """

    @staticmethod
    def _spy(monkeypatch, window) -> list[tuple]:
        return _spy_connection_notices(monkeypatch, window)

    def test_waiting_after_a_connection_suspends_the_loss(self, window, monkeypatch):
        """The drop is not announced while the client may still recover it."""
        calls = self._spy(monkeypatch, window)
        window._on_status("connected")

        window._on_status("waiting")

        assert calls == []
        assert window._link_loss_pending is True
        assert window._link_loss_timer.isActive() is True

    def test_the_window_expiry_announces_the_loss(self, window, monkeypatch):
        calls = self._spy(monkeypatch, window)
        window._on_status("connected")
        window._on_status("waiting")

        window._on_link_loss_confirmed()

        assert len(calls) == 1
        assert calls[0][0][0] == tr("notif.connection_lost")
        assert window._link_loss_pending is False

    def test_the_timer_announces_the_loss_when_it_expires(self, window, monkeypatch, qtbot):
        """The window is a real one-shot timer, not a deferred manual call."""
        import hsync_desktop.main_window.events as events_module

        monkeypatch.setattr(events_module, "LINK_LOSS_CONFIRM_MS", 10)
        calls = self._spy(monkeypatch, window)
        window._on_status("connected")

        window._on_status("waiting")

        qtbot.waitUntil(lambda: len(calls) == 1, timeout=2000)
        assert window._link_loss_pending is False

    def test_a_drop_notifies_only_once(self, window, monkeypatch):
        calls = self._spy(monkeypatch, window)
        window._on_status("connected")

        window._on_status("waiting")
        window._on_status("disconnected")
        window._on_link_loss_confirmed()
        window._on_link_loss_confirmed()

        assert len(calls) == 1

    def test_waiting_without_a_connection_stays_silent(self, window, monkeypatch):
        calls = self._spy(monkeypatch, window)

        window._on_status("waiting")

        assert calls == []
        assert window._link_loss_pending is False

    def test_a_reconnect_inside_the_window_cancels_it(self, window, monkeypatch):
        calls = self._spy(monkeypatch, window)
        window._on_status("connected")
        window._on_status("waiting")

        window._on_status("connected")

        assert window._link_loss_pending is False
        assert window._link_loss_timer.isActive() is False
        window._on_link_loss_confirmed()
        assert calls == []

    def test_a_reconnect_rearms_the_notification(self, window, monkeypatch):
        calls = self._spy(monkeypatch, window)

        for _ in range(2):
            window._on_status("connected")
            window._on_status("waiting")
            window._on_link_loss_confirmed()

        assert len(calls) == 2

    def test_a_user_stop_does_not_notify(self, window, monkeypatch):
        calls = self._spy(monkeypatch, window)
        window._on_status("connected")

        window._user_stopped = True
        window._on_status("waiting")

        assert calls == []
        assert window._link_loss_pending is False

    def test_a_stop_cancels_a_window_already_open(self, window, monkeypatch):
        """The run is being ended: its pending loss must not survive it."""
        calls = self._spy(monkeypatch, window)
        window._on_status("connected")
        window._on_status("waiting")

        window._mark_user_stopped()

        assert window._link_loss_pending is False
        assert window._link_loss_timer.isActive() is False
        window._on_link_loss_confirmed()
        assert calls == []

    def test_connecting_after_a_connection_stays_silent(self, window, monkeypatch):
        # "connecting" is the engine's own pre-start/auth-retry status, not a
        # link loss: it must not raise the notification.
        calls = self._spy(monkeypatch, window)
        window._on_status("connected")

        window._on_status("connecting")

        assert calls == []


class TestMasterAtRest:
    """A serving p2p master with no peer waits for a device; it is not offline.

    Having no peer is the master's normal state between cycles, so silence from
    the data plane must not be read as a loss — neither before the first link
    nor after it.
    """

    @staticmethod
    def _master(window) -> None:
        window._p2p_enabled = True
        window._is_master = True

    def test_a_master_at_rest_never_reports_a_loss(self, window, monkeypatch):
        calls = _spy_connection_notices(monkeypatch, window)
        self._master(window)
        window._on_status("connected")
        # The flag the "waiting" transition under test reads. Raised only here:
        # the connected transition would trigger a catch-up preview.
        with _engine_running(window):
            window._on_status("waiting")

        assert calls == []
        assert window._link_loss_pending is False

    def test_the_bar_keeps_the_file_set_state(self, window):
        self._master(window)
        window._on_status("connected")
        with _engine_running(window):
            window._set_sync_state("in_sync")

            window._on_status("waiting")

        # No peer is not "offline": the last comparison is still what the bar
        # knows about the file set.
        assert window._sync_state[0] == "in_sync"


class TestLinkLossBadge:
    """The endpoint badge separates a suspected loss from a confirmed one."""

    @staticmethod
    def _live(window, *, master: bool | None) -> None:
        window._p2p_enabled = master is not None
        window._is_master = master
        window._ever_connected = True
        window._link_status = "waiting"

    def test_a_master_at_rest_waits_for_a_device(self, window):
        self._live(window, master=True)

        with _engine_running(window):
            assert window._derived_connection_badge(True) == (
                "connecting",
                "conn.state.waiting_device",
            )

    def test_a_suspected_loss_keeps_searching(self, window):
        self._live(window, master=False)
        window._link_loss_pending = True

        with _engine_running(window):
            state = window._derived_connection_badge(True)

        assert state == ("connecting", "conn.state.searching")

    def test_a_confirmed_loss_reports_it(self, window):
        self._live(window, master=False)
        window._link_loss_pending = False

        with _engine_running(window):
            state = window._derived_connection_badge(True)

        assert state == ("lost", "conn.state.lost")


class TestConnectionProblemReasons:
    """The badge names the actual cause instead of the nearest familiar one."""

    @staticmethod
    def _live(window) -> None:
        window._p2p_enabled = True
        window._is_master = False
        window._ever_connected = False
        window._link_status = "connecting"

    def test_an_offline_host_wins_over_every_other_reason(self, window):
        """With no network nothing else can work, so it is the reason to show."""
        self._live(window)
        window._problems.record_warning(
            "network", "No network connection", "", reason="network_offline"
        )
        window._problems.record_warning("master", "No primary", "", reason="")

        with _engine_running(window):
            state = window._derived_connection_badge(True)

        assert state == ("problem", "conn.p2p.offline")

    def test_an_untrusted_search_server_is_not_reported_as_unreachable(self, window):
        self._live(window)
        window._problems.record_warning(
            "rendezvous", "identity changed", "", reason="rendezvous_untrusted"
        )

        with _engine_running(window):
            state = window._derived_connection_badge(True)

        assert state == ("problem", "conn.p2p.rendezvous_untrusted")

    def test_a_discovery_plan_is_named_in_the_tooltip(self, window):
        self._live(window)
        window._on_rendezvous_changed("mdns+rendezvous", "rdv.example.org:443")

        tip = window._connection_tooltip("problem", True)

        expected = tr("conn.tip.discovery").format(
            plan=f"{tr('conn.discovery.mdns_rendezvous')}: rdv.example.org:443"
        )
        assert expected in tip

    def test_an_unknown_plan_never_leaks_a_key(self, window):
        self._live(window)
        window._on_rendezvous_changed("carrier-pigeon", "")

        assert window._discovery_tip() == ""


class TestNoMasterWording:
    """The two causes of "no primary" carry different advice."""

    @staticmethod
    def _detail(window) -> str:
        problem = next(w for w in window._problems.warnings if w.key == "master")
        return problem.detail

    def test_no_other_device_says_to_start_the_other_device(self, window):
        window._on_no_master_warning("no master", "no_peers")

        assert self._detail(window) == tr("notif.no_master_msg_no_peers")

    def test_ineligible_devices_keep_the_role_advice(self, window):
        window._on_no_master_warning("no master", "no_eligible")

        assert self._detail(window) == tr("notif.no_master_msg")

    def test_an_unqualified_event_keeps_the_role_advice(self, window):
        """Older payload shape without a reason must stay readable."""
        window._on_no_master_warning("no master")

        assert self._detail(window) == tr("notif.no_master_msg")


class TestPeerJoinNotification:
    """A device joining is news; connect/disconnect churn is not."""

    class _Notifier:
        def __init__(self) -> None:
            self.calls: list[tuple[int, int]] = []

        def peer_joined(self, connected: int, total: int) -> None:
            self.calls.append((connected, total))

    def test_a_new_device_is_announced_once(self, window):
        notifier = self._Notifier()
        window._notifier = notifier
        window._notified_peers_total = 1

        window._on_peers(2, 2)  # a device joined
        window._on_peers(1, 2)  # the same device dropped its session
        window._on_peers(2, 2)  # it reconnected

        assert notifier.calls == [(2, 2)]

    def test_a_device_that_leaves_and_returns_is_announced_again(self, window):
        notifier = self._Notifier()
        window._notifier = notifier
        window._notified_peers_total = 1

        window._on_peers(2, 2)
        window._on_peers(1, 1)  # the device left the group
        window._on_peers(2, 2)  # and came back

        assert notifier.calls == [(2, 2), (2, 2)]


class TestSyncNotificationBatching:
    """A burst of downloads is one notification, and the engine feed reaches it.

    The policy it replaces announced every downloaded file, so a first copy of a
    folder raised one toast per file; the cycle feed also used to be connected
    before any notifier existed, which left it in place for nobody.
    """

    @staticmethod
    def _attached(window, clock):
        from unittest.mock import MagicMock

        from PySide6.QtWidgets import QSystemTrayIcon

        from hsync_desktop.notifications import NotificationManager

        tray = MagicMock(spec=QSystemTrayIcon)
        tray.isVisible.return_value = True
        notifier = NotificationManager(tray, now=lambda: clock[0])
        window.attach_notifier(notifier)
        return notifier, tray

    def test_a_burst_of_downloads_raises_one_notification(self, window):
        clock = [1000.0]
        notifier, tray = self._attached(window, clock)

        window._on_file_transferred("↓", "/share/a.bin", 10)
        window._on_file_transferred("↓", "/share/b.bin", 10)
        window._on_file_transferred("↓", "/share/c.bin", 10)
        clock[0] += 3.0
        notifier.flush()

        assert tray.showMessage.call_count == 1
        assert "3" in tray.showMessage.call_args[0][1]

    def test_a_single_download_is_still_named(self, window):
        clock = [1000.0]
        notifier, tray = self._attached(window, clock)

        window._on_file_transferred("↓", "/share/only.bin", 10)
        clock[0] += 3.0
        notifier.flush()

        assert "only.bin" in tray.showMessage.call_args[0][1]

    def test_an_upload_raises_no_notification(self, window):
        clock = [1000.0]
        notifier, tray = self._attached(window, clock)

        window._on_file_transferred("↑", "/share/a.bin", 10)
        clock[0] += 60.0
        notifier.flush()

        tray.showMessage.assert_not_called()

    def test_the_engine_cycle_reaches_the_attached_notifier(self, window):
        clock = [1000.0]
        notifier, tray = self._attached(window, clock)

        window._engine.sync_completed.emit({"downloaded": 4})
        clock[0] += 3.0
        notifier.flush()

        assert "4" in tray.showMessage.call_args[0][1]


class TestPeerLabelSemantics:
    """The title says what the counter counts: devices (p2p) or members (server)."""

    def test_p2p_mode_labels_devices(self, window, settings, monkeypatch):
        settings.setValue("p2p/enabled", True)
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: settings)

        window._update_peers_label_title()

        assert window._lbl_peers.text() == tr("label.peers")

    def test_server_mode_labels_connected_members(self, window, settings, monkeypatch):
        settings.setValue("p2p/enabled", False)
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: settings)

        window._update_peers_label_title()

        assert window._lbl_peers.text() == tr("label.users")

    def test_applying_settings_relabels_the_presence_title(self, window, settings, monkeypatch):
        settings.setValue("p2p/enabled", False)
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: settings)

        window._apply_settings_changes()

        assert window._lbl_peers.text() == tr("label.users")


class TestShareNameInActionBar:
    """The share name labels the local folder (next to the folder icon); the
    window title stays the app name and the path lives in the tooltip."""

    def test_title_stays_the_app_name(self, window):
        window._on_bucket_detected("demo-p2p")

        assert window.windowTitle() == tr("app.name")

    def test_empty_bucket_keeps_the_app_name_title(self, window):
        window._on_bucket_detected("demo-p2p")

        window._on_bucket_detected("")

        assert window.windowTitle() == tr("app.name")

    def test_bucket_name_labels_the_folder_with_path_tooltip(self, window, tmp_path):
        window._local_path = str(tmp_path)

        window._on_bucket_detected("demo-p2p")

        assert "demo-p2p" in window._path_label.text()
        assert window._path_label.toolTip() == str(tmp_path)

    def test_settings_change_refreshes_the_share_tooltip(
        self, window, settings, monkeypatch, tmp_path
    ):
        """Editing mode/sync settings must refresh the header tooltip.

        The tooltip is rendered from the active share record, but the Settings
        dialog writes only the flat keys: ``_apply_settings_changes`` must adopt
        them into the share *before* rebuilding the header, or the tooltip keeps
        the values from before the edit.
        """
        settings.setValue("path/local", str(tmp_path))
        settings.setValue("p2p/enabled", True)
        settings.setValue("p2p/group", "old-group")
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: settings)

        window._local_path = str(tmp_path)
        window._share_store.sync_from_flat()
        window._update_path_display()
        assert "old-group" in window._shares_button.toolTip()

        # The user changes the group in Settings: the dialog writes the flat key.
        settings.setValue("p2p/group", "new-group")
        window._apply_settings_changes()

        assert "new-group" in window._shares_button.toolTip()
        assert "old-group" not in window._shares_button.toolTip()

    def test_saved_share_name_is_used_before_detection(self, window, monkeypatch, tmp_path):
        s = _settings(tmp_path)
        s.setValue("sync/bucket", "saved-share")
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: s)
        window._local_path = str(tmp_path)
        window._bucket = ""

        window._update_path_display()

        assert "saved-share" in window._path_label.text()

    def test_status_bar_no_longer_hosts_the_share_name(self, window):
        assert window.findChild(QLabel, "bucketLabel") is None


class TestRoleVisibility:
    """The role exists only in p2p; its text appears once connected and known."""

    def test_indicator_hidden_before_the_election(self, window, monkeypatch, tmp_path):
        s = _settings(tmp_path)
        s.setValue("p2p/enabled", True)
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: s)
        window._local_path = str(tmp_path)

        window._update_path_display()

        assert window._role_icon.isHidden()
        assert window._role_label.isHidden()

    def test_text_appears_once_connected_and_known(self, window, monkeypatch, tmp_path):
        s = _settings(tmp_path)
        s.setValue("p2p/enabled", True)
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: s)
        window._local_path = str(tmp_path)

        window._on_master(True)
        window._on_status("connected")

        assert not window._role_icon.isHidden()
        assert not window._role_label.isHidden()

    def test_role_is_hidden_in_server_mode(self, window, monkeypatch, tmp_path):
        s = _settings(tmp_path)
        s.setValue("p2p/enabled", False)
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: s)
        window._local_path = str(tmp_path)

        window._update_path_display()

        assert window._role_label.isHidden()
        assert window._role_icon.isHidden()


class TestBottomBarGroupLabel:
    """The p2p group is the header remote label; the bottom bar never shows it."""

    def test_hidden_in_server_mode(self, window, monkeypatch, tmp_path):
        """Server Mode has no p2p group: never surface the "–" placeholder."""
        s = _settings(tmp_path)
        s.setValue("p2p/enabled", False)
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: s)
        window._local_path = str(tmp_path)

        window._update_path_display()

        assert window._group_label.isHidden()

    def test_hidden_in_p2p_mode(self, window, monkeypatch, tmp_path):
        """In p2p the group is already the header remote label."""
        s = _settings(tmp_path)
        s.setValue("p2p/enabled", True)
        s.setValue("p2p/group", "team")
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: s)
        window._local_path = str(tmp_path)

        window._update_path_display()

        assert window._group_label.isHidden()


class TestFilePanelConnectionState:
    """The file table grays "Local" rows only while a link is active."""

    def test_status_updates_the_table_connection_state(self, window, monkeypatch):
        seen: list[bool] = []
        monkeypatch.setattr(window._file_panel, "set_connected", seen.append)

        window._on_status("connected")
        window._on_status("disconnected")

        assert seen == [True, False]

    def test_process_finished_returns_the_table_to_idle(self, window, monkeypatch):
        seen: list[bool] = []
        monkeypatch.setattr(window._file_panel, "set_connected", seen.append)

        window._on_process_finished(0, "normal")

        assert seen == [False]


class TestLanguageChangeRetranslatesTable:
    """The file table column headers must follow a live language change."""

    def test_apply_translations_refreshes_table_columns(self, window, monkeypatch):
        called: list[int] = []
        monkeypatch.setattr(window._file_panel, "retranslate_columns", lambda: called.append(1))

        window._apply_translations()

        assert called == [1]


class TestHelpMenu:
    """Help menu: external links first, then the app actions (About last)."""

    def test_order_is_help_entries_then_app_dialogs(self, window):
        """Docs and onboarding first, then the app-info dialogs, About last."""
        from hsync_desktop.i18n import tr

        assert [action.text() for action in window._menu_help.actions()] == [
            tr("menu.help.docs"),
            tr("menu.setup_wizard"),
            tr("menu.help.github"),
            "",
            tr("menu.help.updates"),
            tr("menu.help.about"),
        ]

    def test_about_action_opens_the_dialog(self, window, monkeypatch):
        from hsync_desktop.about_dialog import AboutDialog

        opened: list[int] = []
        monkeypatch.setattr(AboutDialog, "exec", lambda self: opened.append(1))

        window._act_help_about.trigger()

        assert opened == [1]


class TestSelectionSync:
    """File/context menu "Send now" / "Receive now" act on a selection."""

    @staticmethod
    def _stub_preflight(window, monkeypatch):
        for name in (
            "_check_keyless_p2p",
            "_check_disk_space",
        ):
            monkeypatch.setattr(window, name, lambda: True)
        monkeypatch.setattr(window, "_ensure_trust", lambda continuation: continuation())

    def test_subdir_mapping_folders_and_files(self, window):
        assert window._selection_subdir("media/") == "media"
        assert window._selection_subdir("media/sub/file.txt") == "media/sub"
        assert window._selection_subdir("top.txt") == ""

    def test_display_name_maps_to_the_visible_row(self, window):
        assert window._selection_display_name("top.txt", "") == "top.txt"
        assert window._selection_display_name("media/file.txt", "media") == "file.txt"
        assert window._selection_display_name("media/sub/", "media") == "sub"
        assert window._selection_display_name("media/sub/file.txt", "media/sub") == "file.txt"

    def test_send_keeps_the_current_folder_and_row(self, window, monkeypatch, tmp_path):
        self._stub_preflight(window, monkeypatch)
        recorded: dict[str, object] = {}
        monkeypatch.setattr(
            window._file_panel,
            "load_local_files",
            lambda path, **kw: recorded.update(path=path, **kw),
        )
        monkeypatch.setattr(window, "_start_engine", lambda args: True)
        window._local_path = str(tmp_path)
        window._file_panel._table._current_path = "media"

        window._sync_selection("media/sub/file.txt", "upload-only")

        assert recorded["restore_view"] == ("media", "sub")

    def test_confirming_the_preview_keeps_the_view(self, window, monkeypatch, tmp_path):
        recorded: dict[str, object] = {}
        monkeypatch.setattr(
            window._file_panel,
            "load_local_files",
            lambda path, **kw: recorded.update(path=path, **kw),
        )
        monkeypatch.setattr(window, "_start_engine", lambda args: True)
        window._local_path = str(tmp_path)
        window._selection_sync_view = ("media", "sub")

        window._start_selection_run("media/sub", "upload-only")

        assert recorded["restore_view"] == ("media", "sub")

    def test_send_starts_a_scoped_dry_run_preview(self, window, monkeypatch, tmp_path):
        self._stub_preflight(window, monkeypatch)
        # Avoid the panel's worker thread: this test only checks args/start.
        monkeypatch.setattr(window._file_panel, "load_local_files", lambda _p, **_kw: None)
        seen: dict[str, object] = {}
        monkeypatch.setattr(
            "hsync_desktop.main_window.actions.build_selection_args",
            lambda local, subdir, direction, dry_run=False: (
                seen.update(subdir=subdir, direction=direction, dry_run=dry_run) or ["--once"]
            ),
        )
        started: list[list[str]] = []
        monkeypatch.setattr(window, "_start_engine", lambda args: started.append(args) or True)
        window._local_path = str(tmp_path)

        window._sync_selection("media/sub/", "upload-only")

        assert (seen["subdir"], seen["direction"], seen["dry_run"]) == (
            "media/sub",
            "upload-only",
            True,
        )
        assert started == [["--once"]]
        assert window._pending_selection_sync == ("media/sub", "upload-only")

    def test_receive_keeps_the_deletion_risk_gate(self, window, monkeypatch, tmp_path):
        self._stub_preflight(window, monkeypatch)
        monkeypatch.setattr(window, "_check_deletion_risk", lambda **_: False)
        started: list[list[str]] = []
        monkeypatch.setattr(window, "_start_engine", lambda args: started.append(args) or True)
        window._local_path = str(tmp_path)

        window._sync_selection("media/", "download-only")

        assert started == []  # declined the deletion-risk prompt → never starts

    def test_accepting_the_preview_runs_the_selection(self, window, monkeypatch):
        from hsync_desktop.preview_summary_dialog import PreviewSummaryDialog

        started: list[tuple] = []
        monkeypatch.setattr(
            window,
            "_start_selection_run",
            lambda subdir, direction: started.append((subdir, direction)),
        )
        window._selection_sync_active = True
        window._selection_sync_phase = "preview"
        window._pending_selection_sync = ("media", "upload-only")
        window._preview_stats.to_upload = 1
        monkeypatch.setattr(
            PreviewSummaryDialog, "exec", lambda self: PreviewSummaryDialog.DialogCode.Accepted
        )

        window._show_preview_summary()

        assert started == [("media", "upload-only")]
        # The confirmed op stays in flight until its result arrives.
        assert window._selection_sync_active is True
        assert window._pending_selection_sync == ("media", "upload-only")

    def test_cancelling_the_preview_runs_nothing(self, window, monkeypatch):
        from hsync_desktop.preview_summary_dialog import PreviewSummaryDialog

        started: list[tuple] = []
        monkeypatch.setattr(window, "_start_selection_run", lambda *a: started.append(a))
        window._selection_sync_active = True
        window._selection_sync_phase = "preview"
        window._pending_selection_sync = ("media", "download-only")
        window._preview_stats.to_download = 1
        monkeypatch.setattr(
            PreviewSummaryDialog, "exec", lambda self: PreviewSummaryDialog.DialogCode.Rejected
        )

        window._show_preview_summary()

        assert started == []
        assert window._selection_sync_active is False
        assert window._pending_selection_sync is None


class TestSelectionSyncMenu:
    """Send/Receive are enabled only with a selection and while stopped."""

    def test_enabled_with_selection_when_idle(self, window):
        assert not window._engine.is_running

        window._set_file_menu_enabled(True)

        assert window._act_file_send.isEnabled()
        assert window._act_file_receive.isEnabled()

    def test_disabled_while_running(self, window):
        # Force ``is_running`` True and restore it *within* the test so the
        # window teardown never runs against the patched property.
        engine_cls = type(window._engine)
        original = engine_cls.is_running
        engine_cls.is_running = property(lambda self: True)
        try:
            window._set_file_menu_enabled(True)

            assert not window._act_file_send.isEnabled()
            assert not window._act_file_receive.isEnabled()
            assert window._act_file_open.isEnabled()
        finally:
            engine_cls.is_running = original


class TestFileMenuVirtualRow:
    """Selecting a row with no FileTransfer enables the whole File menu.

    An aggregated folder (children on disk while the sync is stopped) has no
    transfer of its own. The row context menu synthesizes a resting entry for
    it, so the File menu must do the same when the row is selected — otherwise
    it stays disabled even though the context menu offers every action.
    """

    def test_clicking_a_virtual_folder_enables_the_file_menu(self, window):
        from hsync_desktop.file_panel.models import FileTransfer, TransferStatus

        table = window._file_panel.table
        table.set_base_directory("/share")
        # Only a child transfer: ``docs`` is an aggregated folder row.
        table.add_transfer(
            FileTransfer(filepath="docs/a.txt", direction="—", size=1, status=TransferStatus.LOCAL)
        )
        row = table._row_index["docs"]
        assert table._get_transfer_at_row(row) is None

        table._pending_click_row = row
        table._last_selected_row = -1
        table._on_single_click_confirmed()

        # Resting folder: every file action is usable, exactly as in the row
        # context menu ("Open With" stays hidden for folders).
        assert window._act_file_open.isEnabled()
        assert window._act_file_open_containing.isEnabled()
        assert not window._act_file_open_with.isEnabled()
        assert window._act_file_copy_to.isEnabled()
        assert window._act_file_copy_path.isEnabled()
        assert window._act_file_copy_path_relative.isEnabled()
        assert window._act_file_rename.isEnabled()
        assert window._act_file_trash.isEnabled()
        # Engine is stopped, so the one-shot Send/Receive are usable too.
        assert window._act_file_send.isEnabled()
        assert window._act_file_receive.isEnabled()
        assert window._act_file_properties.isEnabled()

    def test_send_and_receive_stay_disabled_for_a_virtual_row_while_running(self, window):
        """While the sync runs, Send/Receive are off in the File menu too."""
        from hsync_desktop.file_panel.models import FileTransfer, TransferStatus

        table = window._file_panel.table
        table.set_base_directory("/share")
        table.add_transfer(
            FileTransfer(filepath="docs/a.txt", direction="—", size=1, status=TransferStatus.LOCAL)
        )
        row = table._row_index["docs"]

        table._pending_click_row = row
        table._last_selected_row = -1
        table._on_single_click_confirmed()

        engine_cls = type(window._engine)
        original = engine_cls.is_running
        engine_cls.is_running = property(lambda self: True)
        try:
            window._update_menu_state()

            assert not window._act_file_send.isEnabled()
            assert not window._act_file_receive.isEnabled()
            # Read-only actions on a resting row keep working while a sync runs.
            assert window._act_file_open.isEnabled()
            assert window._act_file_copy_path.isEnabled()
        finally:
            engine_cls.is_running = original


class TestRemoteRenameMtime:
    """The rename event must not blank out the row's modified date."""

    def test_reads_the_source_mtime_before_the_local_rename_lands(
        self, window, tmp_path, monkeypatch
    ):
        old = tmp_path / "old.txt"
        old.write_text("x")
        os.utime(old, (1000, 1000))
        captured: dict = {}
        monkeypatch.setattr(
            window._file_panel, "rename_file", lambda *a, **k: captured.update(kwargs=k)
        )
        window._local_path = str(tmp_path)

        # Destination missing (event fired before the local rename): the source
        # still carries the mtime.
        window._on_file_renamed(str(old), str(tmp_path / "new.txt"))

        assert captured["kwargs"]["mtime"] == 1000.0


class TestLogLevelFilter:
    """The log toolbar filters by level groups and by a search string."""

    @staticmethod
    def _line(level: str, message: str) -> str:
        return f"2026-01-01T00:00:00.000Z - [1] [cid] {level}: {message}"

    def test_the_default_levels_hide_debug(self, window):
        from hsync_desktop.main_window.ui import _LOG_DEFAULT_LEVELS

        assert window._log_levels == set(_LOG_DEFAULT_LEVELS)
        window._log_active_share = "share-1"

        window._append_log(self._line("DEBUG", "dbg") + "\n" + self._line("INFO", "inf"))

        text = window._log_view.toPlainText()
        assert "dbg" not in text and "inf" in text

    def test_the_default_action_restores_the_preset(self, window):
        from hsync_desktop.main_window.ui import _LOG_DEFAULT_LEVELS

        window._log_levels = set()
        window._on_log_levels_default()

        assert window._log_levels == set(_LOG_DEFAULT_LEVELS)

    def test_a_group_toggle_enables_and_disables_its_levels(self, window):
        window._log_active_share = "share-1"
        window._append_log(self._line("WARNING", "warn") + "\n" + self._line("ERROR", "err"))

        window._log_level_actions["warning"].setChecked(False)
        text = window._log_view.toPlainText()
        assert "warn" not in text and "err" in text

        window._log_level_actions["warning"].setChecked(True)
        assert "warn" in window._log_view.toPlainText()

    def test_verbose_toggles_debug(self, window):
        window._log_active_share = "share-1"
        window._append_log(self._line("DEBUG", "dbg"))
        assert "dbg" not in window._log_view.toPlainText()

        window._log_level_actions["verbose"].setChecked(True)

        assert "dbg" in window._log_view.toPlainText()

    def test_the_search_keeps_only_matching_records(self, window):
        window._log_active_share = "share-1"
        window._append_log(self._line("INFO", "alpha one") + "\n" + self._line("ERROR", "beta two"))

        window._log_search.setText("beta")
        text = window._log_view.toPlainText()
        assert "alpha" not in text and "beta" in text

        window._log_search.clear()  # the little clear button
        assert "alpha" in window._log_view.toPlainText()

    def test_the_search_matches_continuation_lines(self, window):
        window._log_active_share = "share-1"
        window._append_log(self._line("INFO", "header") + "\n  needle detail")

        window._log_search.setText("needle")

        text = window._log_view.toPlainText()
        assert "header" in text and "needle detail" in text

    def test_the_levels_are_persisted_and_restored(self, window, settings, qtbot):
        from hsync_desktop.engine import HsyncEngine
        from hsync_desktop.main_window import MainWindow

        window._log_level_actions["verbose"].setChecked(True)
        assert "DEBUG" in str(settings.value("ui/log_levels"))

        fresh = MainWindow(HsyncEngine(binary_path="/fake/hsync"))
        qtbot.addWidget(fresh)

        assert "DEBUG" in fresh._log_levels

    def test_the_bar_clear_empties_the_view_and_the_buffer(self, window):
        window._log_active_share = "share-1"
        window._append_log(self._line("INFO", "one"))
        assert "one" in window._log_view.toPlainText()

        window._log_clear_button.click()

        assert window._log_view.toPlainText() == ""
        assert not window._log_buffers.get("share-1")


class TestLogViewerFont:
    """The log viewer uses the dedicated log font, not a QSS family."""

    def test_log_view_uses_the_log_monospace_font(self, qtbot, monkeypatch, settings):
        from PySide6.QtGui import QFont

        import hsync_desktop.main_window.ui as ui_module
        from hsync_desktop.engine import HsyncEngine
        from hsync_desktop.main_window import MainWindow

        _patch_all(monkeypatch, "QSettings", lambda *a, **k: settings)
        _patch_all(monkeypatch, "find_hsync_binary", lambda: "/fake/hsync")
        monkeypatch.setattr(ui_module, "log_monospace_font", lambda: QFont("Probe Log Mono"))

        win = MainWindow(HsyncEngine(binary_path="/fake/hsync"))
        qtbot.addWidget(win)

        assert win._log_view.font().family() == "Probe Log Mono"


class TestBreadcrumbMenu:
    """The path bar opens the folder it shows, an empty one included.

    The row menu needs a row, so without this menu a folder that holds nothing
    has no way out to the OS file manager.
    """

    @staticmethod
    def _share(panel, root, sub: str = "") -> None:
        panel._table.set_base_directory(str(root))
        if sub:
            panel._table._current_path = sub
        panel._update_breadcrumb()

    @staticmethod
    def _file_manager(monkeypatch, *, accepts: bool = True):
        """Stub ``QDesktopServices`` and record the folders handed over."""
        from hsync_desktop.file_panel import panel as panel_mod

        handed_over: list[str] = []

        class _FileManager:
            def openUrl(self, url) -> bool:
                handed_over.append(url.toLocalFile())
                return accepts

        monkeypatch.setattr(panel_mod, "QDesktopServices", _FileManager())
        return handed_over

    @staticmethod
    def _local(handed: list[str]) -> list[str]:
        """Folders the way the OS spells them: Qt hands back forward slashes."""
        return [os.path.normpath(path) for path in handed]

    def test_the_menu_offers_the_folder_the_list_shows(self, window, tmp_path):
        panel = window._file_panel
        self._share(panel, tmp_path, "docs/sub")

        menu = panel._build_breadcrumb_menu("docs/sub")
        entries = [action.text() for action in menu.actions() if not action.isSeparator()]

        assert entries == [tr("ctx.open_folder"), tr("ctx.open_containing"), tr("ctx.copy_path")]
        assert all(action.isEnabled() for action in menu.actions() if not action.isSeparator())

    def test_the_share_root_has_no_containing_folder(self, window, tmp_path):
        panel = window._file_panel
        self._share(panel, tmp_path)

        menu = panel._build_breadcrumb_menu("")
        entries = {action.text(): action for action in menu.actions()}

        assert entries[tr("ctx.open_folder")].isEnabled()
        assert not entries[tr("ctx.open_containing")].isEnabled()

    def test_opening_a_segment_hands_that_folder_to_the_file_manager(
        self, window, tmp_path, monkeypatch
    ):
        panel = window._file_panel
        self._share(panel, tmp_path, "docs/sub")
        handed_over = self._file_manager(monkeypatch)

        menu = panel._build_breadcrumb_menu("docs/sub")
        menu.actions()[0].trigger()

        assert self._local(handed_over) == [os.path.normpath(str(tmp_path / "docs" / "sub"))]

    def test_the_containing_folder_entry_opens_the_parent(self, window, tmp_path, monkeypatch):
        panel = window._file_panel
        self._share(panel, tmp_path, "docs/sub")
        handed_over = self._file_manager(monkeypatch)

        menu = panel._build_breadcrumb_menu("docs/sub")
        menu.actions()[1].trigger()

        assert self._local(handed_over) == [os.path.normpath(str(tmp_path / "docs"))]

    def test_copy_path_copies_the_folder(self, window, tmp_path):
        panel = window._file_panel
        self._share(panel, tmp_path, "docs/sub")

        menu = panel._build_breadcrumb_menu("docs/sub")
        menu.actions()[3].trigger()  # open, containing, separator, copy

        assert QGuiApplication.clipboard().text() == str(tmp_path / "docs" / "sub")

    def test_an_empty_folder_still_offers_the_menu(self, window, tmp_path, monkeypatch):
        """Regression: with no rows the row menu cannot exist, this one can."""
        panel = window._file_panel
        self._share(panel, tmp_path, "empty")
        handed_over = self._file_manager(monkeypatch)

        assert panel._table.model().rowCount() == 0
        panel.open_current_folder()

        assert self._local(handed_over) == [os.path.normpath(str(tmp_path / "empty"))]

    def test_a_click_on_a_middle_segment_targets_that_segment(self, window, tmp_path):
        from PySide6.QtCore import QPoint

        from hsync_desktop.file_panel import panel as panel_mod

        panel = window._file_panel
        self._share(panel, tmp_path, "docs/sub")
        metrics = panel._breadcrumb_label.fontMetrics()
        first = metrics.horizontalAdvance("docs")
        second = first + metrics.horizontalAdvance(panel_mod._breadcrumb_separator())

        assert panel._breadcrumb_target(QPoint(first // 2, 2), root=False) == "docs"
        assert panel._breadcrumb_target(QPoint(second + 2, 2), root=False) == "docs/sub"

    def test_a_click_off_the_segments_targets_the_folder_shown(self, window, tmp_path):
        from PySide6.QtCore import QPoint

        panel = window._file_panel
        self._share(panel, tmp_path, "docs/sub")

        assert panel._breadcrumb_target(QPoint(-4, 2), root=False) == "docs/sub"
        assert panel._breadcrumb_target(QPoint(5000, 2), root=False) == "docs/sub"

    def test_the_root_icon_targets_the_share_root(self, window, tmp_path):
        from PySide6.QtCore import QPoint

        panel = window._file_panel
        self._share(panel, tmp_path, "docs/sub")

        assert panel._breadcrumb_target(QPoint(2, 2), root=True) == ""

    def test_the_pending_list_targets_the_share_root(self, window, tmp_path):
        """The bar reads "Whole share" there: the root is the only folder it means."""
        from PySide6.QtCore import QPoint

        panel = window._file_panel
        self._share(panel, tmp_path, "docs/sub")

        panel._table.set_pending_scope(True)

        assert panel._breadcrumb_target(QPoint(2, 2), root=False) == ""

    def test_leaving_the_pending_list_restores_the_path_tooltip(self, window, tmp_path):
        panel = window._file_panel
        self._share(panel, tmp_path, "docs/sub")

        panel._table.set_pending_scope(True)
        panel._table.set_pending_scope(False)

        assert panel._breadcrumb_label.toolTip() == tr("tip.breadcrumb")

    def test_without_a_share_the_menu_is_inert(self, window, tmp_path, monkeypatch):
        panel = window._file_panel
        self._share(panel, tmp_path)
        panel._table.set_base_directory("")
        handed_over = self._file_manager(monkeypatch)

        menu = panel._build_breadcrumb_menu("")
        menu.actions()[0].trigger()

        assert not menu.actions()[0].isEnabled()
        assert handed_over == []

    def test_a_refused_hand_over_is_reported(self, window, tmp_path, monkeypatch):
        from hsync_desktop.file_panel import panel as panel_mod

        panel = window._file_panel
        self._share(panel, tmp_path, "docs")
        self._file_manager(monkeypatch, accepts=False)
        reported: list[str] = []

        class _Warning:
            @staticmethod
            def warning(_parent, _title, message) -> None:
                reported.append(message)

        monkeypatch.setattr(panel_mod, "QMessageBox", _Warning)
        panel.open_current_folder()

        assert reported == [tr("ctx.error_open").format(error=str(tmp_path / "docs"))]

    def test_the_file_menu_opens_the_browsed_folder(self, window, tmp_path, monkeypatch):
        panel = window._file_panel
        self._share(panel, tmp_path, "docs")
        handed_over = self._file_manager(monkeypatch)

        window._refresh_file_actions()
        assert window._act_file_open_folder.isEnabled()
        window._act_file_open_folder.trigger()

        assert self._local(handed_over) == [os.path.normpath(str(tmp_path / "docs"))]

    def test_the_file_menu_entry_is_disabled_without_a_share(self, window):
        window._refresh_file_actions()

        assert not window._act_file_open_folder.isEnabled()


class TestLastSyncStamp:
    """The bar, the card and the tray report when the last sync ran and if it worked."""

    def test_a_clean_cycle_names_the_last_sync(self, window):
        window._on_sync_completed({"downloaded": 1, "failed": 0})

        assert window._sync_stamp.last_success_at > 0
        assert not window._last_sync_label.isHidden()
        assert window._last_sync_label.text().startswith("Last sync")
        assert window._last_attempt_value.text() != "—"
        assert window._last_success_value.text() != "—"

    def test_a_cycle_with_a_failed_transfer_keeps_the_last_success(self, window):
        """A run that moved nothing must never read "synced just now"."""
        window._sync_stamp.last_success_at = 1_000.0

        window._on_sync_completed({"uploaded": 1, "failed": 2})

        assert window._sync_stamp.last_success_at == 1_000.0
        assert window._sync_stamp.last_attempt_failed is True
        assert "last attempt failed" in window._last_sync_label.text()

    def test_the_tray_carries_the_same_wording(self, window, monkeypatch):
        calls: list[tuple[str, str]] = []

        class _Tray:
            def set_last_sync(self, text: str, tooltip: str = "") -> None:
                calls.append((text, tooltip))

            def isVisible(self) -> bool:  # closeEvent asks before minimizing
                return False

            def hide(self) -> None:  # closeEvent hides the tray on quit
                return None

        monkeypatch.setattr(window, "_tray", _Tray(), raising=False)

        window._on_sync_completed({"failed": 0})

        assert calls and calls[-1][0].startswith("Last sync")
        assert "Last successful sync" in calls[-1][1]

    def test_an_unknown_stamp_shows_nothing(self, window):
        window._render_sync_stamp()

        assert window._last_sync_label.isHidden()
        assert window._last_success_value.text() == "—"

    def test_the_stamp_is_persisted_for_the_share(self, window, settings):
        window._local_path = "/share"

        window._on_sync_completed({"failed": 0})

        assert settings.value("sync/last_sync_share", "", str) == "/share"
        assert float(settings.value("sync/last_sync", 0.0, float)) > 0


class TestLinkStyling:
    """Clickable share/path labels use the default colour and are underlined."""

    def test_share_placeholder_is_plain_text(self, window):
        window._bucket = ""
        window._update_path_display()

        assert window._path_label.text() == tr("label.path_placeholder")
        assert "text-decoration:underline" not in window._path_label.text()

    def test_breadcrumb_links(self, window):
        from PySide6.QtGui import QPalette

        window._file_panel._table._current_path = "sub/dir"
        window._file_panel._update_breadcrumb()

        label = window._file_panel._breadcrumb_label
        colour = label.palette().color(QPalette.ColorRole.WindowText).name()
        assert "text-decoration:underline" in label.text()
        assert f"color:{colour}" in label.text()

    def test_detail_panel_filepath_link(self, window):
        from PySide6.QtGui import QPalette

        from hsync_desktop.file_panel import FileTransfer, TransferStatus

        window._file_panel._detail.show_transfer(
            FileTransfer(
                filepath="sub/f.txt",
                direction="↓",
                size=1,
                status=TransferStatus.LOCAL,
            )
        )

        label = window._file_panel._detail._lbl_filepath
        colour = label.palette().color(QPalette.ColorRole.WindowText).name()
        assert "text-decoration:underline" in label.text()
        assert f"color:{colour}" in label.text()

    def test_detail_panel_shows_device_coverage(self, window):
        from hsync_desktop.file_panel import FileTransfer, TransferStatus

        detail = window._file_panel._detail
        for holders, devices, expected in (
            (2, 3, "2/3"),
            (3, 3, "3/3"),
            (-1, -1, "—"),
        ):
            detail.show_transfer(
                FileTransfer(
                    filepath="sub/f.txt",
                    direction="—",
                    size=1,
                    status=TransferStatus.SYNCED,
                    holders=holders,
                    devices=devices,
                )
            )
            assert detail._lbl_devices.text() == expected
        assert detail._lbl_devices.toolTip() == tr("detail.devices_tip")

    def test_detail_panel_last_synced(self, window):
        import time

        from hsync_desktop.file_panel import FileTransfer, TransferStatus

        detail = window._file_panel._detail
        row = FileTransfer(
            filepath="sub/f.txt",
            direction="—",
            size=1,
            status=TransferStatus.SYNCED,
        )
        detail.show_transfer(row)
        assert detail._lbl_last_synced.text() == "—"
        row.last_synced_at = time.time()
        detail.show_transfer(row)
        assert detail._lbl_last_synced.text() != "—"

    def test_detail_panel_can_be_widened(self, window):
        """The Properties pane must grow past its old 300 px ceiling."""
        assert window._file_panel._detail._frame.maximumWidth() >= 420

    def test_synced_verdict_takes_the_engines_stamp(self, window):
        """The moment comes from the engine's state, never from this clock."""
        table = window._file_panel._table
        table.update_file_status("a.txt", "synced", size=1, synced_at=1_700_000_000)
        assert table._transfers["a.txt"].last_synced_at == 1_700_000_000
        # No recorded agreement: the row claims no moment (the pane shows "—").
        table.update_file_status("b.txt", "synced", size=1)
        assert table._transfers["b.txt"].last_synced_at == 0.0
        table.update_file_status("c.txt", "to_upload", size=1)
        assert table._transfers["c.txt"].last_synced_at == 0.0

    def test_breadcrumb_escapes_folder_names(self, window):
        window._file_panel._table._current_path = 'a<b>&"c'

        window._file_panel._update_breadcrumb()

        text = window._file_panel._breadcrumb_label.text()
        assert "<b>" not in text
        assert "&lt;" in text
        assert "&quot;" in text

    def test_current_breadcrumb_segment_is_a_link(self, window):
        """The current folder is a link too; its click refreshes, it never navigates."""
        window._file_panel._table._current_path = "sub/dir"

        window._file_panel._update_breadcrumb()

        text = window._file_panel._breadcrumb_label.text()
        assert 'href="nav:sub/dir"' in text
        assert 'href="nav:sub"' in text
        assert "text-decoration:underline" in text

    def test_single_segment_breadcrumb_is_a_link(self, window):
        from PySide6.QtCore import Qt

        window._file_panel._table._current_path = "dir"

        window._file_panel._update_breadcrumb()

        label = window._file_panel._breadcrumb_label
        assert '<a href="nav:dir"' in label.text()
        assert label.cursor().shape() == Qt.CursorShape.ArrowCursor

    def test_breadcrumb_click_on_current_folder_refreshes_without_navigating(
        self, window, monkeypatch
    ):
        panel = window._file_panel
        panel._table._current_path = "sub/dir"
        refreshed: list[int] = []
        monkeypatch.setattr(panel, "_check_directory_consistency", lambda: refreshed.append(1))
        navigated: list[str] = []
        monkeypatch.setattr(panel._table, "navigate_to", lambda path: navigated.append(path))

        panel._on_breadcrumb_clicked("nav:sub/dir")

        assert refreshed == [1]
        assert navigated == []

    def test_breadcrumb_click_on_an_ancestor_navigates(self, window, monkeypatch):
        panel = window._file_panel
        panel._table._current_path = "sub/dir"
        navigated: list[str] = []
        monkeypatch.setattr(panel._table, "navigate_to", lambda path: navigated.append(path))

        panel._on_breadcrumb_clicked("nav:sub")

        assert navigated == ["sub"]

    def test_root_icon_is_inert_at_root(self, window):
        from PySide6.QtCore import Qt

        panel = window._file_panel
        panel._table._current_path = ""
        panel._update_breadcrumb()
        assert panel._breadcrumb_icon.cursor().shape() == Qt.CursorShape.ArrowCursor

        panel._table._current_path = "sub"
        panel._update_breadcrumb()
        assert panel._breadcrumb_icon.cursor().shape() == Qt.CursorShape.PointingHandCursor

    def test_breadcrumb_uses_slashes_on_posix(self, window, monkeypatch):
        from hsync_desktop.file_panel import panel as panel_mod

        monkeypatch.setattr(panel_mod, "_platform", lambda: "linux")
        window._file_panel._table._current_path = "sub/dir"

        window._file_panel._update_breadcrumb()

        text = window._file_panel._breadcrumb_label.text()
        assert " / " in text
        assert "›" not in text
        # The root is the icon, so a leading slash would read as an absolute path.
        assert not text.startswith("/")

    def test_breadcrumb_uses_explorer_separator_on_windows(self, window, monkeypatch):
        from hsync_desktop.file_panel import panel as panel_mod

        monkeypatch.setattr(panel_mod, "_platform", lambda: "win32")
        window._file_panel._table._current_path = "sub/dir"

        window._file_panel._update_breadcrumb()

        text = window._file_panel._breadcrumb_label.text()
        assert " > " in text
        assert not text.startswith(">")

    def test_nav_buttons_use_the_larger_icon_size(self, window):
        from PySide6.QtCore import QSize

        panel = window._file_panel
        for button in (panel._btn_back, panel._btn_forward, panel._btn_up):
            assert button.iconSize() == QSize(20, 20)

    def test_root_icon_uses_the_larger_icon_size(self, window):
        from PySide6.QtCore import QSize

        panel = window._file_panel
        panel._table._current_path = "sub"

        panel._update_breadcrumb()

        pixmap = panel._breadcrumb_icon.pixmap()
        assert not pixmap.isNull()
        assert pixmap.size() == QSize(20, 20)
        assert panel._breadcrumb_icon.size() == QSize(24, 24)

    def test_detail_href_is_escaped(self, window):
        from hsync_desktop.file_panel import FileTransfer, TransferStatus

        window._file_panel._detail.set_base_directory("/base")
        window._file_panel._detail.show_transfer(
            FileTransfer(
                filepath='a"b/c.txt',
                direction="↓",
                size=1,
                status=TransferStatus.LOCAL,
            )
        )

        text = window._file_panel._detail._lbl_filepath.text()
        assert "&quot;" in text
        assert 'a"b' not in text

    def test_theme_refresh_rebuilds_both_link_labels(self, window, monkeypatch):
        calls: list[str] = []
        monkeypatch.setattr(
            window._file_panel, "_update_breadcrumb", lambda: calls.append("breadcrumb")
        )
        monkeypatch.setattr(
            window._file_panel._detail,
            "refresh_link_color",
            lambda: calls.append("detail"),
        )

        window._file_panel.refresh_icons_for_theme()

        assert calls == ["breadcrumb", "detail"]


class TestSystemThemeFollow:
    """With the "system" theme, a desktop scheme change re-applies it live."""

    def test_system_setting_reapplies_on_scheme_change(self, window, monkeypatch):
        import hsync_desktop.main_window.window as window_mod

        applied: list[str] = []
        monkeypatch.setattr(window_mod, "get_theme_setting", lambda: "system")
        monkeypatch.setattr(window_mod, "detect_system_theme", lambda: "dark")
        monkeypatch.setattr(window_mod, "apply_theme", lambda app, theme: applied.append(theme))
        monkeypatch.setattr(window, "_refresh_icons_for_theme", lambda: None)

        window._on_system_color_scheme_changed()

        assert applied == ["dark"]

    def test_fixed_theme_ignores_scheme_change(self, window, monkeypatch):
        import hsync_desktop.main_window.window as window_mod

        applied: list[str] = []
        monkeypatch.setattr(window_mod, "get_theme_setting", lambda: "dark")
        monkeypatch.setattr(window_mod, "apply_theme", lambda app, theme: applied.append(theme))

        window._on_system_color_scheme_changed()

        assert applied == []


class TestInfoToast:
    """The transient feedback is an overlay: it never reflows the window."""

    def test_banner_is_not_in_the_root_layout(self, window):
        from PySide6.QtWidgets import QVBoxLayout

        root = window.findChild(QVBoxLayout, "rootLayout")
        assert root is not None
        assert root.indexOf(window._info_banner) == -1
        assert window._info_banner.parent() is window.centralWidget()

    def test_showing_the_toast_does_not_reflow_the_splitter(self, window):
        sizes_before = window._main_splitter.sizes()

        window._show_info_banner("searching", auto_hide_ms=0, kind="progress")

        assert not window._info_banner.isHidden()
        assert window._main_splitter.sizes() == sizes_before
        assert not window._info_progress.isHidden()

    def test_toast_is_positioned_bottom_right_on_first_show(self, window):
        window.resize(900, 600)
        window.show()

        window._show_info_banner("searching", auto_hide_ms=0, kind="progress")

        central = window.centralWidget()
        pos = window._info_banner.pos()
        assert pos.x() >= 16
        assert pos.x() + window._info_banner.width() <= central.width()
        assert pos.y() >= 16

    def test_banner_is_enlarged_and_fits_the_window(self, window):
        window.resize(900, 600)
        window.show()

        window._show_info_banner("Invia e ricevi ora", auto_hide_ms=0, kind="progress")

        central = window.centralWidget()
        expected = min(640, max(220, central.width() - 32))
        assert window._info_banner.width() == expected
        assert window._info_banner.width() > 420  # clearly larger than the old cap
        assert window._info_banner.pos().x() + window._info_banner.width() <= central.width()

    def test_a_long_message_with_its_remedy_is_fully_visible(self, window):
        """A wrapped label reports the height it needs for its natural width.

        The banner is narrower than that, so a warning plus its remedy wraps
        into more lines than the hint accounts for: the toast must grow to show
        them instead of clipping the trailing ones.
        """
        window.resize(900, 600)
        window.show()
        message = (
            "UPnP port mapping unavailable: the router did not accept the "
            "mapping; the p2p endpoint is not reachable from outside (open the "
            "port manually)\n" + tr("notif.remedy_upnp_unavailable")
        )

        window._show_info_banner(message, kind="warning", title=tr("notif.warning"))

        label = window._info_banner_label
        assert label.height() >= label.heightForWidth(label.width())
        assert label.geometry().bottom() < window._info_banner.height()

    def test_a_shorter_message_shrinks_the_toast_again(self, window):
        """The height pinned for a long message must not outlive it."""
        window.resize(900, 600)
        window.show()
        window._show_info_banner(
            "UPnP port mapping unavailable\n" + tr("notif.remedy_upnp_unavailable"),
            kind="warning",
        )
        tall = window._info_banner.height()

        window._show_info_banner("done", kind="success")

        assert window._info_banner.height() < tall

    def test_progress_bar_is_only_for_progress(self, window):
        window._show_info_banner("searching", kind="progress")
        assert not window._info_progress.isHidden()

        window._show_info_banner("done", kind="success")
        assert window._info_progress.isHidden()

    def test_success_survives_process_finish(self, window):
        window._show_info_banner("done", kind="success")

        window._on_process_finished(0, "normal")

        assert not window._info_banner.isHidden()

    def test_progress_is_cleared_on_process_finish(self, window):
        window._show_info_banner("working", kind="progress")

        window._on_process_finished(0, "normal")

        assert window._info_banner.isHidden()

    def test_a_new_run_clears_the_toast(self, window, monkeypatch, tmp_path):
        window._show_info_banner("done", kind="success")
        monkeypatch.setattr(window._file_panel, "load_local_files", lambda *a, **k: None)

        window._prepare_engine_run(str(tmp_path))

        assert window._info_banner.isHidden()

    def test_banner_background_is_translucent(self, window):
        """The toast background is semi-transparent; the text stays opaque."""
        sheet = window._info_banner.styleSheet()
        match = re.search(
            r"#infoBanner\s*\{[^}]*background-color:\s*rgba\([^)]*,\s*([\d.]+)\)",
            sheet,
        )
        assert match is not None, sheet
        assert float(match.group(1)) < 1.0
        assert "color: #ffffff" in sheet

    def test_banner_link_overrides_the_theme_link_color(self, window):
        """The guide link is white and underlined, not the theme's blue.

        A rich-text anchor ignores a label's QSS ``color``, so without an inline
        colour the link kept the default blue, which does not contrast against the
        orange/red toast fills; the underline keeps it a link without colour.
        """
        text = window._info_banner_link.text()

        assert "color: #FFFFFF" in text
        assert "text-decoration: underline" in text
        assert TROUBLESHOOTING in text

    def test_error_toast_uses_the_error_severity(self, window):
        window._notify_error(tr("notif.error"), "boom")

        assert window._info_banner_kind == "error"
        assert window._info_banner.property("severity") == "error"
        assert "rgba(220, 53, 69, 0.85)" in window._info_banner.styleSheet()
        text = window._info_banner_label.text()
        assert text.startswith("⛔")
        assert tr("notif.error") in text and "boom" in text

    def test_warning_toast_uses_the_warning_severity(self, window):
        window._notify_warning(tr("notif.no_master_title"), "no master")

        assert window._info_banner_kind == "warning"
        assert window._info_banner.property("severity") == "warning"
        assert "rgba(180, 83, 9, 0.85)" in window._info_banner.styleSheet()
        assert window._info_banner_label.text().startswith("⚠")

    def test_an_engine_warning_uses_the_warning_channel(self, window, monkeypatch):
        """A non-fatal engine condition is a warning, never an error."""
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning("Rendezvous node:443 unreachable", "rendezvous")

        assert len(calls) == 1
        assert calls[0][1]["category"] == "warnings"
        assert "unreachable" in calls[0][0][1]

    def test_a_transient_warning_shows_an_ephemeral_toast(self, window, monkeypatch):
        """A self-healing warning must not persist nor reach the OS."""
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning(
            "Some real-time changes were queued faster than they could be sent",
            "events",
            True,
        )

        assert calls == []
        assert window._info_banner_kind == "notice"
        assert window._info_banner.property("severity") == "warning"
        assert window._info_timer.isActive()  # auto-hides

    def test_an_engine_warning_is_ignored_after_a_user_stop(self, window, monkeypatch):
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = True

        window._on_engine_warning("File watcher degraded to polling", "watcher")

        assert calls == []

    def test_a_watcher_warning_carries_the_remedy_and_the_guide(self, window, monkeypatch):
        """A degraded watcher is actionable: cause, numbers and the guide link."""
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning(
            "The shared folder needs more watches",
            "watcher",
            False,
            {
                "reason": "inotify_watches_exceeded",
                "needed": 12000,
                "limit": 8192,
                "path": "/share",
            },
        )

        message = calls[0][0][1]
        assert tr("notif.remedy_inotify_watches") in message
        assert tr("notif.remedy_numbers").format(needed=12000, limit=8192) in message
        assert calls[0][1]["help_url"] == WATCHER_LIMITS

    def test_a_remedy_warning_shows_the_guide_link_in_the_banner(self, window):
        window._user_stopped = False

        window._on_engine_warning(
            "The shared folder needs more watches",
            "watcher",
            False,
            {
                "reason": "inotify_watches_exceeded",
                "needed": 3,
                "limit": 2,
                "path": "/share",
            },
        )

        assert not window._info_banner_link.isHidden()
        assert window._info_banner_link.toolTip() == WATCHER_LIMITS
        assert window._info_banner_link.accessibleName() == tr("notif.open_guide")

    def test_a_non_watcher_warning_keeps_the_guide_without_a_remedy(self, window, monkeypatch):
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning("Rendezvous unreachable", "rendezvous", False, {"reason": ""})

        assert calls[0][0][1] == "Rendezvous unreachable"  # no remedy text invented
        assert calls[0][1]["help_url"] == TROUBLESHOOTING

    def test_a_token_required_rendezvous_warning_carries_the_remedy(self, window, monkeypatch):
        """A protected-bucket refusal tells the user where to set the key."""
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning(
            "Rendezvous rdv:443 refused the lease frame: token_required",
            "rendezvous",
            False,
            {"reason": "rendezvous_token_required", "url": "rdv:443", "path": "team"},
        )

        message = calls[0][0][1]
        assert tr("notif.remedy_rdv_token_required") in message
        assert calls[0][1]["help_url"] == TROUBLESHOOTING

    def test_a_relay_unavailable_warning_carries_the_remedy(self, window, monkeypatch):
        """A data-relay failure tells the user the concrete NAT/relay fix."""
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning(
            "[RELAY] master … is unreachable directly and the rendezvous node "
            "could not relay the data plane",
            "relay",
            False,
            {"reason": "relay_unavailable"},
        )

        message = calls[0][0][1]
        assert tr("notif.remedy_relay_unavailable") in message
        assert calls[0][1]["help_url"] == TROUBLESHOOTING

    def test_a_refused_upnp_mapping_carries_the_remedy(self, window, monkeypatch):
        """A refused UPnP mapping tells the user to forward the port by hand."""
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning(
            "UPnP port mapping unavailable: the router did not accept the mapping of TCP 8443",
            "upnp",
            False,
            {"reason": "upnp_refused", "port": 8443},
        )

        message = calls[0][0][1]
        assert tr("notif.remedy_upnp_unavailable") in message
        assert calls[0][1]["help_url"] == UPNP_PORT_MAPPING

    def test_a_refused_upnp_mapping_links_the_port_mapping_guide(self, window):
        """The guide link must open the router/host diagnosis, not the symptom list.

        The generic troubleshooting page carried no remedy for a refused
        mapping, so the one-click help the warning offers left the user where
        they started. The badge entry outlives the toast, so it must carry the
        same deep link.
        """
        window._user_stopped = False

        window._on_engine_warning(
            "UPnP port mapping unavailable: the router did not accept the mapping of TCP 8443",
            "upnp",
            False,
            {"reason": "upnp_refused", "port": 8443},
        )

        assert not window._info_banner_link.isHidden()
        assert window._info_banner_link.toolTip() == UPNP_PORT_MAPPING
        assert window._problems.warnings[0].help_url == UPNP_PORT_MAPPING

    def test_a_network_without_a_upnp_gateway_is_a_quiet_notice(self, window, monkeypatch):
        """A hotspot offers no router to forward on: the toast must not park.

        The devices still sync (through the relay), so the condition is a fact
        about the network instead of a problem with a remedy.
        """
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning(
            "UPnP: no internet gateway device found on this network",
            "upnp",
            True,
            {"reason": "upnp_no_gateway"},
        )

        assert calls == []
        assert window._problems.warning_count == 0
        assert window._info_banner_kind == "notice"
        assert tr("notif.upnp_no_gateway_msg") in window._info_banner_label.text()

    def test_an_offline_host_warning_carries_the_remedy(self, window, monkeypatch):
        """The one cause the user checks on the device itself."""
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning(
            "No network connection: this device has no route to any network",
            "network",
            False,
            {"reason": "network_offline"},
        )

        assert tr("notif.remedy_network_offline") in calls[0][0][1]
        assert calls[0][1]["help_url"] == TROUBLESHOOTING

    def test_a_clock_step_is_reported_without_a_remedy(self, window, monkeypatch):
        """The run re-anchored its own timestamps: the toast must not prescribe one."""
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning(
            "The system clock changed during the run; timestamps are re-anchored",
            "clock",
            False,
            {"reason": "clock_skew"},
        )

        assert calls[0][0][1] == tr("notif.warn_clock_skew")
        assert window._problems.warnings[0].detail == ""

    def test_an_unanchored_group_toast_carries_the_remedy(self, window, monkeypatch):
        """The condition states the fact and the remedy names the action, once each."""
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning(
            "The group clock is not anchored",
            "clock",
            False,
            {"reason": "clock_unanchored"},
        )

        message = calls[0][0][1]
        assert (
            message == f"{tr('notif.warn_clock_unanchored')}\n{tr('notif.remedy_clock_unanchored')}"
        )
        assert message.count("resolve by content") == 1

    def test_an_untrusted_search_server_warning_carries_the_remedy(self, window, monkeypatch):
        """An identity refusal points at the trust list, never at the network."""
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning(
            "Discovery server identity changed",
            "rendezvous",
            False,
            {"reason": "rendezvous_untrusted", "url": "rdv:443"},
        )

        assert tr("notif.remedy_rendezvous_untrusted") in calls[0][0][1]

    def test_a_relayed_session_is_a_quiet_notice_not_a_problem(self, window, monkeypatch):
        """A path fact must not park in the badge nor reach the OS."""
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning(
            "[P2P QUIC] master … has no punched udp path",
            "p2p_quic",
            True,
            {"reason": "direct_unavailable", "peer_cid": "master-1"},
        )

        assert calls == []
        assert window._problems.warning_count == 0
        assert window._info_banner_kind == "notice"
        assert tr("notif.direct_unavailable_msg") in window._info_banner_label.text()
        assert window._info_timer.isActive()

    def test_a_descriptor_limit_warning_also_deep_links(self, window, monkeypatch):
        """Every watcher remedy lives on the client page, not only inotify."""
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning(
            "Too many open files", "watcher", False, {"reason": "fd_exhaustion"}
        )

        assert calls[0][1]["help_url"] == WATCHER_LIMITS

    def test_an_unclassified_watcher_downgrade_keeps_the_desktop_guide(self, window, monkeypatch):
        """A downgrade with no actionable reason must not claim a remedy page."""
        calls: list[tuple] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda *a, **k: calls.append((a, k)), raising=False
        )
        window._user_stopped = False

        window._on_engine_warning(
            "File watcher degraded to polling",
            "watcher",
            False,
            {"reason": "polling_fallback"},
        )

        assert calls[0][1]["help_url"] == TROUBLESHOOTING

    def test_a_transient_warning_has_no_guide_link(self, window):
        window._user_stopped = False

        window._on_engine_warning(
            "Some changes were dropped", "events", True, {"reason": "events_dropped"}
        )

        assert window._info_banner_link.isHidden()

    def test_a_plain_toast_hides_the_guide_link(self, window):
        window._show_info_banner("plain info")

        assert window._info_banner_link.isHidden()

    def test_success_toast_is_green_and_auto_hides(self, window):
        window._report_result("sent")

        assert window._info_banner_kind == "success"
        assert window._info_banner.property("severity") == "success"
        assert "rgba(25, 135, 84, 0.85)" in window._info_banner.styleSheet()
        assert window._info_timer.isActive()

    def test_an_error_auto_hides(self, window):
        window._notify_error(tr("notif.error"), "boom")

        assert window._info_timer.isActive()
        assert not window._info_banner.isHidden()

    def test_an_error_survives_finish_and_a_new_run_clears_it(self, window, monkeypatch, tmp_path):
        window._notify_error(tr("notif.error"), "boom")

        window._on_process_finished(0, "normal")
        assert window._info_banner_kind == "error"
        assert not window._info_banner.isHidden()

        monkeypatch.setattr(window._file_panel, "load_local_files", lambda *a, **k: None)
        window._prepare_engine_run(str(tmp_path))
        assert window._info_banner.isHidden()

    def test_engine_error_shows_in_app_even_when_notifications_disabled(self, window):
        from unittest.mock import MagicMock

        from PySide6.QtWidgets import QSystemTrayIcon

        from hsync_desktop.notifications import NotificationManager

        tray = MagicMock(spec=QSystemTrayIcon)
        tray.isVisible.return_value = True
        window._notifier = NotificationManager(tray, is_foreground=lambda: True)
        window._notifier.enabled = False

        window._engine.error_occurred.emit("boom", "process", "", "")

        assert window._info_banner_kind == "error"
        assert not window._info_banner.isHidden()

    def test_aggregated_transfer_failures_surface_one_error_toast(self, window, tmp_path):
        window._on_transfer_failed("download", str(tmp_path / "a.bin"), "boom")
        window._on_transfer_failed("download", str(tmp_path / "b.bin"), "boom")

        window._on_process_finished(0, "normal")

        assert window._info_banner_kind == "error"
        expected = tr("notif.transfers_failed").replace("{count}", "2")
        assert expected in window._info_banner_label.text()

    def test_a_deferred_transfer_is_logged_as_a_warning_not_a_problem(self, window, tmp_path):
        """The source is still writing the file: a wait, not a failure.

        The row must stop showing progress (the attempt ended) while staying out
        of the error state, and nothing reaches the badge or a notification: the
        retry is already scheduled, so the user has nothing to act on.
        """
        path = str(tmp_path / "grew.bin")
        window._file_panel.update_transfer_progress(path, 10, 100, "download")

        window._on_transfer_deferred("download", path, 2, 2.0)

        from hsync_desktop.file_panel.models import TransferStatus

        row = window._file_panel.table._transfers[path]
        assert row.status is TransferStatus.DEFERRED
        assert window._problems.failure_count == 0
        assert window._problems_badge.isHidden()
        assert window._info_banner.isHidden()
        log = window._log_view.toPlainText()
        assert "WARNING" in log
        assert "grew.bin" in log and "retrying in 2s" in log

    def test_a_deferred_transfer_never_raises_a_system_notification(self, window, tmp_path):
        """Nothing is actionable: unlike a real failure, no OS notification."""
        from unittest.mock import MagicMock

        notifier = MagicMock()
        window._notifier = notifier

        window._on_transfer_deferred("download", str(tmp_path / "grew.bin"), 1, 1.0)

        assert notifier.method_calls == []
        assert window._problems.failure_count == 0

    def test_a_user_stop_does_not_aggregate_failures(self, window, tmp_path):
        window._on_transfer_failed("download", str(tmp_path / "a.bin"), "boom")
        window._hide_info_banner()
        window._user_stopped = True

        window._on_process_finished(0, "stopped")

        assert window._info_banner.isHidden()

    def test_a_transfer_failure_shows_an_in_app_error_toast(self, window, tmp_path):
        """A failed per-file transfer is visible in-window (continuous runs never
        reach _on_process_finished), consolidated into one updated toast."""
        window._on_transfer_failed("upload", str(tmp_path / "big.bin"), "boom")

        assert window._info_banner_kind == "error"
        assert not window._info_banner.isHidden()
        assert (
            tr("notif.transfers_failed").replace("{count}", "1") in window._info_banner_label.text()
        )

        window._on_transfer_failed("upload", str(tmp_path / "other.bin"), "boom")

        assert (
            tr("notif.transfers_failed").replace("{count}", "2") in window._info_banner_label.text()
        )


class TestProblemsBadge:
    """The status bar names the problems that hold, and they clear themselves."""

    def test_the_badge_is_hidden_while_nothing_holds(self, window):
        assert window._problems_badge.isHidden()

    def test_the_badge_shows_its_text(self, window):
        """A ``QToolButton`` defaults to IconOnly, which would hide the count."""
        from PySide6.QtCore import Qt

        assert window._problems_badge.toolButtonStyle() is Qt.ToolButtonStyle.ToolButtonTextOnly

    def test_a_failed_transfer_is_named_on_the_badge(self, window, tmp_path):
        window._on_transfer_failed("download", str(tmp_path / "a.bin"), "boom")

        assert not window._problems_badge.isHidden()
        assert window._problems_badge.property("severity") == "error"
        labels = [action.text() for action in window._problems_menu.actions()]
        assert any("a.bin" in label and "boom" in label for label in labels)

    def test_a_success_on_the_same_path_clears_the_problem(self, window, tmp_path):
        path = str(tmp_path / "a.bin")
        window._on_transfer_failed("download", path, "boom")

        window._on_file_transferred("↓", path, 10)

        assert window._problems_badge.isHidden()

    def test_a_clean_cycle_clears_the_failures(self, window, tmp_path):
        window._on_transfer_failed("download", str(tmp_path / "a.bin"), "boom")

        window._on_sync_completed({"failed": 0})

        assert window._problems_badge.isHidden()

    def test_a_cycle_that_still_fails_keeps_the_problem(self, window, tmp_path):
        window._on_transfer_failed("download", str(tmp_path / "a.bin"), "boom")

        window._on_sync_completed({"failed": 1})

        assert not window._problems_badge.isHidden()

    def test_a_warning_uses_the_warning_severity(self, window, monkeypatch):
        monkeypatch.setattr(window, "_notify_warning", lambda *a, **k: None, raising=False)
        window._user_stopped = False

        window._on_engine_warning("File watcher degraded to polling", "watcher")

        assert not window._problems_badge.isHidden()
        assert window._problems_badge.property("severity") == "warning"

    def test_a_cleared_warning_leaves_the_badge(self, window, monkeypatch):
        monkeypatch.setattr(window, "_notify_warning", lambda *a, **k: None, raising=False)
        window._user_stopped = False
        window._on_engine_warning("File watcher degraded to polling", "watcher")

        window._on_engine_warning_cleared("watcher")

        assert window._problems_badge.isHidden()

    def test_dismiss_all_drops_every_problem(self, window, tmp_path):
        window._on_transfer_failed("download", str(tmp_path / "a.bin"), "boom")

        window._dismiss_problems()

        assert window._problems_badge.isHidden()

    def test_the_menu_lists_every_problem_and_the_dismiss(self, window, tmp_path):
        window._on_transfer_failed("download", str(tmp_path / "a.bin"), "boom")
        window._on_transfer_failed("download", str(tmp_path / "b.bin"), "boom")

        labels = [action.text() for action in window._problems_menu.actions()]

        assert any("a.bin" in label for label in labels)
        assert any("b.bin" in label for label in labels)
        assert tr("problems.dismiss_all") in labels

    def test_a_problem_reveals_its_log_line(self, window, tmp_path):
        path = str(tmp_path / "a.bin")
        window._on_transfer_failed("download", path, "boom")

        window._reveal_log_line(path)

        assert path in window._log_view.textCursor().selectedText()

    def test_the_tooltip_names_the_reason(self, window, tmp_path):
        window._on_transfer_failed("download", str(tmp_path / "a.bin"), "boom")

        tooltip = window._problems_badge.toolTip()

        assert "a.bin" in tooltip
        assert "boom" in tooltip

    def test_a_warning_keeps_its_guide_reachable(self, window, monkeypatch):
        """The remedy must outlive the toast that used to carry it."""
        monkeypatch.setattr(window, "_notify_warning", lambda *a, **k: None, raising=False)
        window._user_stopped = False
        opened: list[str] = []
        monkeypatch.setattr(
            "hsync_desktop.main_window.ui.open_docs_link", lambda url: opened.append(url)
        )
        window._on_engine_warning("File watcher degraded to polling", "watcher")

        guide = next(
            action
            for action in window._problems_menu.actions()
            if action.text() == tr("problems.open_guide")
        )
        guide.trigger()

        assert opened == [TROUBLESHOOTING]

    def test_a_master_conflict_holds_until_a_takeover(self, window):
        window._on_master_conflict("conflict_lost", "peer-cid", "10.0.0.9")

        assert not window._problems_badge.isHidden()
        assert window._problems.warning_count == 1

        window._on_master_conflict("takeover", "peer-cid", "10.0.0.9")

        assert window._problems_badge.isHidden()

    def test_a_duplicate_identity_is_a_problem(self, window):
        window._on_duplicate_identity("peer-cid", "10.0.0.9")

        assert not window._problems_badge.isHidden()
        assert window._problems.warning_count == 1

    def test_the_deletion_guard_clears_on_a_quiet_cycle(self, window):
        window._on_sync_paused("absolute", 5, 100, "local")
        window._on_sync_completed({"failed": 0})  # the cycle that paused ends

        assert window._problems.warning_count == 1

        window._on_sync_completed({"failed": 0})  # the next, quiet cycle

        assert window._problems_badge.isHidden()

    def test_a_cycle_that_paused_keeps_the_guard_problem(self, window):
        window._on_sync_paused("absolute", 5, 100, "local")

        window._on_sync_completed({"failed": 0})  # the end of the cycle that paused

        assert window._problems.warning_count == 1

    def test_an_emptied_folder_pause_offers_the_confirmation(self, window):
        """The outgoing side is the one the operator can settle from the window."""
        window._on_sync_paused(
            "the local folder is empty while it still tracks files", 3, 3, "remote"
        )

        assert [p.key for p in window._problems.warnings] == ["deletion_guard_outgoing"]
        labels = [action.text() for action in window._problems_menu.actions()]
        assert tr("guard.override_action") in labels
        assert window._guard_pause_deletes == 3

    def test_an_incoming_pause_offers_no_confirmation(self, window):
        """Raising the limits, not a confirmation, is that side's remedy."""
        window._on_sync_paused("absolute", 5, 100, "local")

        assert [p.key for p in window._problems.warnings] == ["deletion_guard"]
        labels = [action.text() for action in window._problems_menu.actions()]
        assert tr("guard.override_action") not in labels
        assert window._guard_pause_deletes == 0

    def test_an_emptied_folder_problem_clears_on_a_quiet_cycle(self, window):
        window._on_sync_paused("empty", 2, 2, "remote")

        window._on_sync_completed({"failed": 0})  # the cycle that paused
        assert window._problems.warning_count == 1

        window._on_sync_completed({"failed": 0})  # the next, quiet cycle
        assert window._problems_badge.isHidden()

    def test_confirming_the_deletion_sends_the_one_shot_command(self, window, monkeypatch):
        sent: list[int] = []
        window._engine._running = True
        monkeypatch.setattr(window._engine, "allow_empty_folder_deletion", lambda: sent.append(1))
        _resolve_dialog(monkeypatch, tr("guard.override_apply"))
        window._on_sync_paused("empty", 2, 2, "remote")

        window._confirm_empty_folder_deletion()

        assert sent == [1]

    def test_keeping_the_files_sends_nothing(self, window, monkeypatch):
        sent: list[int] = []
        window._engine._running = True
        monkeypatch.setattr(window._engine, "allow_empty_folder_deletion", lambda: sent.append(1))
        _resolve_dialog(monkeypatch, tr("guard.override_keep"))
        window._on_sync_paused("empty", 2, 2, "remote")

        window._confirm_empty_folder_deletion()

        assert sent == []

    def test_the_confirmation_needs_a_running_sync(self, window, monkeypatch):
        window._engine._running = False
        monkeypatch.setattr(
            window._engine,
            "allow_empty_folder_deletion",
            lambda: pytest.fail("a stopped engine has no cycle to confirm"),
        )

        window._confirm_empty_folder_deletion()

        assert tr("guard.override_needs_run") in window._info_banner_label.text()


class TestInFlightRowsSurviveStatusFlap:
    """A link flap keeps an in-flight transfer visible (no progress wipe)."""

    def test_upload_progress_is_kept_across_a_waiting_status(self, window, tmp_path):
        from hsync_desktop.file_panel.models import TransferStatus

        window._local_path = str(tmp_path)
        window._file_panel._table.set_base_directory(str(tmp_path))

        window._on_file_progress(str(tmp_path / "big.bin"), 262144, 6924474, "upload")
        window._on_status("waiting")

        row = window._file_panel.table._transfers["big.bin"]
        assert row.status is TransferStatus.UPLOADING

    def test_preview_status_keeps_an_in_flight_row(self, window, tmp_path):
        from hsync_desktop.file_panel.models import TransferStatus

        window._local_path = str(tmp_path)
        window._file_panel._table.set_base_directory(str(tmp_path))

        window._on_file_progress(str(tmp_path / "big.bin"), 262144, 6924474, "upload")
        window._on_file_status("synced", str(tmp_path / "big.bin"), 6924474)

        row = window._file_panel.table._transfers["big.bin"]
        assert row.status is TransferStatus.UPLOADING


class TestSettledRowsSurviveStalePlan:
    """A comparison's snapshot never downgrades a path that settled while it ran.

    A scan-triggered preview overlaps live transfers (and the creation of empty
    directories): its plan still says ``to_download``/``to_upload`` for a path
    that a terminal event then settles before ``preview_end``. Applying the
    buffered plan would leave the row at "To download" with 100% progress, or
    an empty folder at "To sync", until the next comparison.
    """

    def test_a_completed_transfer_is_not_downgraded_by_the_stale_plan(self, window, tmp_path):
        from hsync_desktop.file_panel.models import TransferStatus

        window._local_path = str(tmp_path)
        window._file_panel._table.set_base_directory(str(tmp_path))
        path = str(tmp_path / "a.bin")

        window._on_preview_started()
        window._on_file_status("to_download", path, 10)  # plan from the snapshot
        window._on_file_progress(path, 10, 10, "download")
        window._on_file_transferred("↓", path, 10)  # terminal fact
        window._on_preview_ended()

        row = window._file_panel.table._transfers["a.bin"]
        assert row.status is TransferStatus.SYNCED
        assert row.bytes_transferred == 10

    def test_a_completed_transfer_is_retired_from_the_plan(self, window, tmp_path):
        window._local_path = str(tmp_path)
        window._file_panel._table.set_base_directory(str(tmp_path))
        path = str(tmp_path / "a.bin")

        window._on_preview_started()
        window._on_file_status("to_download", path, 10)
        window._on_file_progress(path, 10, 10, "download")
        window._on_file_transferred("↓", path, 10)
        window._on_preview_ended()

        stats = window._preview_stats
        assert stats.to_download == 0
        assert stats.download_size == 0
        assert stats.largest == []
        assert window._sync_state[0] != "pending"

    def test_a_settled_empty_folder_is_not_downgraded_by_the_stale_plan(self, window, tmp_path):
        from hsync_desktop.file_panel.models import TransferStatus

        window._local_path = str(tmp_path)
        window._file_panel._table.set_base_directory(str(tmp_path))
        folder = str(tmp_path / "empty")
        (tmp_path / "empty").mkdir()

        window._on_preview_started()
        window._on_directory_status(folder, "synced")  # live peer fact
        window._on_directory_status(folder, "to_upload")  # plan read earlier
        window._on_preview_ended()

        row = window._file_panel.table._transfers["empty/"]
        assert row.status is TransferStatus.SYNCED

    def test_a_plan_from_a_new_comparison_still_applies(self, window, tmp_path):
        from hsync_desktop.file_panel.models import TransferStatus

        window._local_path = str(tmp_path)
        window._file_panel._table.set_base_directory(str(tmp_path))
        path = str(tmp_path / "b.bin")

        window._on_preview_started()
        window._on_file_status("to_download", path, 10)
        window._on_file_progress(path, 10, 10, "download")
        window._on_file_transferred("↓", path, 10)  # settles while it runs
        window._on_preview_ended()

        window._on_preview_started()
        window._on_file_status("to_upload", path, 10)
        window._on_preview_ended()

        row = window._file_panel.table._transfers["b.bin"]
        assert row.status is TransferStatus.TO_UPLOAD


class TestAppliedSyncPlan:
    """An applied cycle's queue lists its rows at plan time (ADR 0061).

    The rows are applied as they arrive, so the user sees the whole queue before
    the first byte instead of one row per first progress sample; ``sync_plan_end``
    mirrors the backlog on the bar, and the plan never becomes a comparison.
    """

    def test_a_plan_row_is_created_before_any_progress(self, window, tmp_path):
        from hsync_desktop.file_panel.models import TransferStatus

        window._local_path = str(tmp_path)
        window._file_panel._table.set_base_directory(str(tmp_path))
        path = str(tmp_path / "big.bin")

        window._on_sync_plan_started()
        window._on_file_status("to_download", path, 10)
        window._on_sync_plan_ended()

        row = window._file_panel.table._transfers["big.bin"]
        assert row.status is TransferStatus.TO_DOWNLOAD

    def test_plan_end_mirrors_the_queued_backlog(self, window, tmp_path):
        window._local_path = str(tmp_path)
        window._file_panel._table.set_base_directory(str(tmp_path))

        window._on_sync_plan_started()
        window._on_file_status("to_download", str(tmp_path / "a.bin"), 10)
        window._on_file_status("to_upload", str(tmp_path / "b.bin"), 20)
        window._on_sync_plan_ended()

        assert window._sync_state == ("pending", 1, 1, 0)

    def test_plan_does_not_override_a_running_comparison(self, window, tmp_path):
        window._local_path = str(tmp_path)
        window._file_panel._table.set_base_directory(str(tmp_path))

        window._on_preview_started()
        window._on_sync_plan_started()
        window._on_file_status("to_download", str(tmp_path / "a.bin"), 10)
        window._on_sync_plan_ended()

        assert window._sync_state[0] == "checking"

    def test_plan_rows_do_not_feed_the_summary(self, window, tmp_path):
        window._local_path = str(tmp_path)
        window._file_panel._table.set_base_directory(str(tmp_path))

        window._on_preview_started()
        window._on_preview_ended()
        before = (window._preview_stats.to_download, window._preview_stats.to_upload)

        window._on_sync_plan_started()
        window._on_file_status("to_download", str(tmp_path / "a.bin"), 10)
        window._on_file_status("to_upload", str(tmp_path / "b.bin"), 20)
        window._on_sync_plan_ended()

        assert (window._preview_stats.to_download, window._preview_stats.to_upload) == before

    def test_a_plan_row_without_coverage_keeps_the_rows_coverage(self, window, tmp_path):
        window._local_path = str(tmp_path)
        window._file_panel._table.set_base_directory(str(tmp_path))
        path = str(tmp_path / "a.bin")

        window._on_preview_started()
        window._on_file_status("to_download", path, 10, holders=2, devices=3)
        window._on_preview_ended()

        window._on_sync_plan_started()
        window._on_file_status("to_download", path, 10)  # no per-device view
        window._on_sync_plan_ended()

        row = window._file_panel.table._transfers["a.bin"]
        assert (row.holders, row.devices) == (2, 3)

    def test_a_plan_burst_survives_a_preview_start(self, window, tmp_path):
        """A plan is a different producer: a preview must not reclassify its rows.

        The plan's ``file_status`` rows are applied immediately and stay out of
        the preview's summary counters; only a fresh engine run resets a lost
        plan marker.
        """
        from hsync_desktop.file_panel.models import TransferStatus

        window._local_path = str(tmp_path)
        window._file_panel._table.set_base_directory(str(tmp_path))

        window._on_sync_plan_started()
        window._on_preview_started()
        window._on_file_status("to_upload", str(tmp_path / "a.bin"), 10)
        window._on_sync_plan_ended()

        row = window._file_panel.table._transfers["a.bin"]
        assert row.status is TransferStatus.TO_UPLOAD
        assert window._preview_stats.to_upload == 0


class TestLogViewScrolling:
    """New log lines must not steal the user's scroll position."""

    def test_a_long_line_keeps_the_horizontal_position(self, window, qtbot):
        window.resize(900, 600)
        window.show()

        window._append_log("x" * 20_000)
        qtbot.wait(20)

        bar = window._log_view.horizontalScrollBar()
        assert bar.maximum() > 0
        assert bar.value() == 0  # left-aligned by default

        bar.setValue(10)
        window._append_log("y" * 20_000)
        qtbot.wait(20)
        assert bar.value() == 10  # the user's position is preserved

    def test_a_reader_scrolled_up_keeps_the_vertical_position(self, window, qtbot):
        window.resize(900, 600)
        window.show()
        for i in range(500):
            window._append_log(f"line {i}")
        qtbot.wait(20)

        bar = window._log_view.verticalScrollBar()
        assert bar.maximum() > 0
        bar.setValue(5)
        window._append_log("new line")
        qtbot.wait(20)

        assert bar.value() == 5


class TestLogPanelBounds:
    """The panel is bounded in lines and in line length, and a burst is one edit."""

    def test_a_burst_payload_appends_every_line(self, window):
        window._append_log("first\nsecond\nthird")

        assert window._log_view.toPlainText().splitlines()[-3:] == ["first", "second", "third"]

    def test_the_panel_keeps_at_most_the_configured_number_of_lines(self, window):
        from hsync_desktop.main_window.ui import _LOG_MAX_BLOCKS

        count = _LOG_MAX_BLOCKS + 50
        window._append_log("\n".join(f"line {i}" for i in range(count)))

        assert window._log_view.document().blockCount() <= _LOG_MAX_BLOCKS
        # The oldest lines are the ones evicted: the tail is what survives.
        assert window._log_view.toPlainText().splitlines()[-1] == f"line {count - 1}"

    def test_a_pathologically_long_line_is_truncated_and_marked(self, window):
        from hsync_desktop.main_window.ui import _LOG_LINE_MAX_CHARS

        window._append_log("x" * (_LOG_LINE_MAX_CHARS * 3))

        assert window._log_view.toPlainText().splitlines()[-1] == "x" * _LOG_LINE_MAX_CHARS + " …"

    def test_a_line_at_the_cap_is_not_marked(self, window):
        from hsync_desktop.main_window.ui import _LOG_LINE_MAX_CHARS

        window._append_log("x" * _LOG_LINE_MAX_CHARS)

        assert window._log_view.toPlainText().splitlines()[-1] == "x" * _LOG_LINE_MAX_CHARS

    def test_a_theme_change_re_renders_every_line(self, window):
        window._append_log("first\nsecond\nthird")
        before = window._log_view.toPlainText()

        window._rerender_log()

        assert window._log_view.toPlainText() == before


class TestInitialReconcile:
    """The first connect after the initial sync runs one real catch-up cycle."""

    @staticmethod
    def _stub(p2p: bool):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from hsync_desktop.main_window.events import EventsMixin
        from hsync_desktop.preview_summary_dialog import PreviewStats

        stub = SimpleNamespace(
            _engine=MagicMock(is_running=True),
            _file_panel=MagicMock(),
            _p2p_enabled=p2p,
            _is_master=None,  # role unknown yet: not a serving device
            _initial_reconcile_done=False,
            _pending_initial_reconcile=False,
            _awaiting_preview_for_sync=False,
            _plan_dialog_open=False,
            _preview_stats=PreviewStats(),
            _append_log=lambda *_a, **_k: None,
            _append_desktop_log=lambda *_a, **_k: None,
            _sync_state=("idle", 0, 0, 0),
            _sync_state_label=None,
            _set_sync_state=lambda *_a, **_k: None,
            _sync_state_after_preview=lambda: ("in_sync", 0, 0, 0),
            _device_stats={},
            _pending_inventory=None,
            _comparison_in_flight=False,
            _comparison_kind=None,
            _comparison_seq=0,
            _comparison_errored=False,
            _link_down=False,
            _pending_verdicts={},
            _settled_during_comparison=set(),
            _preview_run_to_stop=False,
            _preparing_plan=False,
            _exit_preparing_plan_ui=lambda: None,
            _sync_stamp=SyncStamp(),
            _record_cycle_outcome=lambda **_kwargs: None,
            _peers_total=0,
            _update_menu_state=lambda: None,
        )
        # The comparison helpers stay real: the slots under test delegate to them.
        stub._begin_comparison = EventsMixin._begin_comparison.__get__(stub)
        stub._finish_comparison = EventsMixin._finish_comparison.__get__(stub)
        stub._stamp_last_check = EventsMixin._stamp_last_check.__get__(stub)
        stub._end_comparison = EventsMixin._end_comparison.__get__(stub)
        stub._flush_verdicts = EventsMixin._flush_verdicts.__get__(stub)
        stub._set_comparison_in_flight = EventsMixin._set_comparison_in_flight.__get__(stub)
        # ``_end_comparison`` re-renders the state after clearing the flag; this
        # stub has no label/tooltip machinery, and the assertions here are about
        # the catch-up credit, so the render is a no-op.
        stub._render_sync_state = lambda: None
        stub._render_sync_stamp = lambda: None
        # The cycle stamp has its own surface (see ``TestLastSyncStamp``); the
        # comparison flow under test only needs it to not touch QSettings.
        stub._record_cycle_outcome = lambda **_kwargs: None
        return stub

    def test_first_connect_runs_preview_then_sync(self):
        from hsync_desktop.main_window.events import EventsMixin

        stub = self._stub(p2p=True)
        EventsMixin._on_connected_refresh(stub)

        stub._engine.preview.assert_called_once()
        stub._engine.sync.assert_called_once()

    def test_the_catch_up_is_credited_only_when_the_preview_answers(self):
        """A command the client never consumed must not burn the one-shot."""
        from hsync_desktop.main_window.events import EventsMixin

        stub = self._stub(p2p=True)
        EventsMixin._on_connected_refresh(stub)
        assert stub._pending_initial_reconcile is True
        assert stub._initial_reconcile_done is False

        # A reconnect before the preview answers still asks for the catch-up.
        EventsMixin._on_connected_refresh(stub)
        assert stub._engine.sync.call_count == 2

        EventsMixin._on_preview_started(stub)
        EventsMixin._on_preview_ended(stub)
        assert stub._initial_reconcile_done is True
        assert stub._pending_initial_reconcile is False

        # Once credited, a later reconnect only refreshes the preview.
        EventsMixin._on_connected_refresh(stub)
        assert stub._engine.preview.call_count == 3
        assert stub._engine.sync.call_count == 2

    def test_no_catch_up_in_server_mode(self):
        from hsync_desktop.main_window.events import EventsMixin

        stub = self._stub(p2p=False)
        EventsMixin._on_connected_refresh(stub)

        stub._engine.preview.assert_called_once()
        stub._engine.sync.assert_not_called()


class TestOpenShareFolder:
    """The tray's folder shortcut opens the configured sync folder."""

    def test_it_opens_the_configured_folder(self, window, tmp_path, monkeypatch):
        from PySide6.QtGui import QDesktopServices

        opened: list[str] = []
        monkeypatch.setattr(
            QDesktopServices, "openUrl", staticmethod(lambda url: opened.append(url.toLocalFile()))
        )
        window._local_path = str(tmp_path)

        window._open_share_folder()

        assert opened == [tmp_path.as_posix()]

    def test_it_stays_silent_without_a_reachable_folder(self, window, monkeypatch):
        from PySide6.QtGui import QDesktopServices

        opened: list[str] = []
        monkeypatch.setattr(
            QDesktopServices, "openUrl", staticmethod(lambda url: opened.append(url.toLocalFile()))
        )

        window._local_path = ""
        window._open_share_folder()
        window._local_path = "/nonexistent/hsync-folder"
        window._open_share_folder()

        assert opened == []

    def test_the_tray_entry_follows_the_folder(self, window, tmp_path):
        from unittest.mock import MagicMock

        tray = MagicMock()
        window._tray = tray

        window._local_path = str(tmp_path)
        window._update_menu_state()
        tray.set_open_folder_enabled.assert_called_with(True)

        window._local_path = "/nonexistent/hsync-folder"
        window._update_menu_state()
        tray.set_open_folder_enabled.assert_called_with(False)


class TestLinkAndActivity:
    """The link label and the file-set bar report independent facts."""

    def test_a_running_cycle_keeps_the_link_label_connected(self, window):
        """A cycle moving bytes is a live link: the label never reports the phase."""
        window._on_status("connected")

        window._on_activity("syncing")

        assert window._status_label.text() == tr("status.connected")
        assert window._connected is True

    def test_the_activity_animates_the_file_set_bar(self, window):
        window._on_status("connected")

        window._on_activity("syncing")
        window._sync_busy._begin()  # past the delay
        assert window._sync_busy.is_animating is True

        window._on_activity("idle")
        assert window._sync_busy.is_animating is False

    def test_a_dead_engine_clears_the_activity(self, window):
        window._on_activity("syncing")
        window._sync_busy._begin()
        assert window._sync_busy.is_animating is True

        window._on_status("disconnected")

        assert window._activity is None
        assert window._sync_busy.is_animating is False


class TestPostSyncStatusRefresh:
    """A completed cycle refreshes the file statuses (self-heals a stale Local)."""

    def test_a_completed_cycle_triggers_a_preview(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from hsync_desktop.main_window.events import EventsMixin
        from hsync_desktop.problems import ProblemRegistry

        stub = SimpleNamespace(
            _selection_sync_active=False,
            _selection_sync_phase="run",
            _plan_dialog_open=False,
            _preview_run_to_stop=False,
            _engine=MagicMock(is_running=True),
            _file_panel=MagicMock(),
            _problems=ProblemRegistry(),
            _guard_paused_this_cycle=False,
            _record_cycle_outcome=lambda **_kwargs: None,
        )

        EventsMixin._on_sync_completed(stub, {})

        stub._file_panel.refresh_share_size.assert_called_once()
        stub._engine.preview.assert_called_once()


class TestScanStatusRefresh:
    """A path found on disk outside the event flow triggers a preview."""

    @staticmethod
    def _stub(**overrides):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        values = {
            "_engine": MagicMock(is_running=True),
            "_connected": True,
            "_p2p_enabled": True,
            "_selection_sync_active": False,
            "_last_scan_preview_at": 0.0,
            "_plan_dialog_open": False,
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def test_a_new_on_disk_path_refreshes_the_statuses(self):
        from hsync_desktop.main_window.events import EventsMixin

        stub = self._stub()
        EventsMixin._on_files_added_on_disk(stub)
        stub._engine.preview.assert_called_once()

    def test_no_preview_while_disconnected_or_scoped(self):
        from hsync_desktop.main_window.events import EventsMixin

        for overrides in ({"_connected": False}, {"_selection_sync_active": True}):
            stub = self._stub(**overrides)
            EventsMixin._on_files_added_on_disk(stub)
            stub._engine.preview.assert_not_called()

    def test_the_scan_preview_is_rate_limited(self):
        """A burst of batches within the cooldown yields one extra scan."""
        from hsync_desktop.main_window.events import EventsMixin

        stub = self._stub()
        EventsMixin._on_files_added_on_disk(stub)
        stub._engine.preview.assert_called_once()

        EventsMixin._on_files_added_on_disk(stub)
        stub._engine.preview.assert_called_once()


class TestHelpMenuLinks:
    """Help menu targets are the centralised documentation constants."""

    def test_documentation_opens_the_docs_index(self, window):
        from unittest.mock import patch

        from hsync_desktop import docs_links

        with patch.object(docs_links.QDesktopServices, "openUrl") as open_url:
            window._open_documentation()

        open_url.assert_called_once()
        assert open_url.call_args.args[0].toString() == docs_links.DOCS_INDEX

    def test_github_opens_the_repository(self, window):
        from unittest.mock import patch

        from hsync_desktop import docs_links

        with patch.object(docs_links.QDesktopServices, "openUrl") as open_url:
            window._open_github()

        open_url.assert_called_once()
        assert open_url.call_args.args[0].toString() == docs_links.GITHUB_REPO


class TestMasterRoleNotification:
    """A prefer_master takeover is the expected outcome; only a real conflict warns."""

    def test_takeover_is_logged_without_a_toast(self, window):
        window._on_master_conflict("takeover", "peerCID", "10.0.0.9")

        expected = (
            tr("notif.master_takeover").replace("{cid}", "peerCID").replace("{ip}", "10.0.0.9")
        )
        log = window._log_view.toPlainText()
        assert expected in log
        assert "[desktop] INFO:" in log
        assert window._info_banner.isHidden()

    def test_conflict_lost_still_warns(self, window):
        window._on_master_conflict("conflict_lost", "peerCID", "10.0.0.9")

        assert window._info_banner_kind == "warning"
        assert not window._info_banner.isHidden()

    def test_conflict_won_still_warns(self, window):
        window._on_master_conflict("conflict_won", "peerCID", "10.0.0.9")

        assert window._info_banner_kind == "warning"
        assert not window._info_banner.isHidden()


class TestDesktopLogFormat:
    def test_desktop_line_has_the_client_layout(self, window):
        window._append_desktop_log("WARNING", "probe")

        line = window._log_view.toPlainText().splitlines()[-1]
        # Same grammar as the client: <ts> - [pid] [correlation field] LEVEL: msg
        # (the desktop has no CID, so "desktop" takes that slot).
        assert re.match(
            r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z"
            r" - \[\d+\] \[desktop\] WARNING: probe$",
            line,
        )

    def test_desktop_line_is_parseable_by_the_shared_grammar(self, window):
        from hsync_common.logger import LOG_LINE_RE

        window._append_desktop_log("ERROR", "[EVENT ERROR] boom")

        line = window._log_view.toPlainText().splitlines()[-1]
        parsed = LOG_LINE_RE.match(line)
        assert parsed is not None
        assert parsed.group("level") == "ERROR"
        assert parsed.group("message") == "[EVENT ERROR] boom"

    def test_timestamp_is_utc_like_the_client(self, window):
        from datetime import UTC, datetime

        from hsync_common.logger import LOG_LINE_RE

        window._append_desktop_log("INFO", "probe")

        line = window._log_view.toPlainText().splitlines()[-1]
        parsed = LOG_LINE_RE.match(line)
        assert parsed is not None
        # A local wall clock labelled "Z" would read hours off next to the
        # engine's own lines in the same panel.
        stamp = datetime.fromisoformat(parsed.group("timestamp"))
        assert abs((datetime.now(UTC) - stamp).total_seconds()) < 5

    def test_phase_marker_obeys_the_grammar(self, window):
        from hsync_common.logger import LOG_LINE_RE

        window._on_status_pass_started()

        line = window._log_view.toPlainText().splitlines()[-1]
        parsed = LOG_LINE_RE.match(line)
        assert parsed is not None
        assert parsed.group("level") == "INFO"
        assert parsed.group("message") == "--- Updating file status... ---"

    def test_malformed_engine_event_is_logged_under_the_desktop_identity(self, window):
        from hsync_common.logger import LOG_LINE_RE

        window._on_engine_event_error("{'event': 'peers', 'connected': 'NaN'}")

        line = window._log_view.toPlainText().splitlines()[-1]
        parsed = LOG_LINE_RE.match(line)
        assert parsed is not None
        assert parsed.group("level") == "ERROR"
        assert parsed.group("fields").endswith("[desktop] ")
        assert parsed.group("message").startswith("[EVENT ERROR] ")

    def test_selection_busy_logs_and_warns(self, window, monkeypatch):
        engine_cls = type(window._engine)
        original = engine_cls.is_running
        engine_cls.is_running = property(lambda self: True)
        try:
            window._sync_selection("file.txt", "upload-only")
        finally:
            engine_cls.is_running = original

        assert window._info_banner_kind == "info"
        assert not window._info_banner.isHidden()
        assert "[desktop] WARNING:" in window._log_view.toPlainText()

    def test_preview_with_no_actions_surfaces_an_info_result(self, window):
        window._selection_sync_active = False
        window._is_dry_run_preview = False
        window._preview_stats.reset()

        window._show_preview_summary()

        assert window._info_banner_kind == "info"
        assert not window._info_banner.isHidden()
        assert "[desktop] INFO:" in window._log_view.toPlainText()


class TestDirectoryCreatedStatus:
    def test_uses_the_trailing_slash_key(self, window, tmp_path, monkeypatch):
        window._local_path = str(tmp_path)
        captured: dict[str, object] = {}
        monkeypatch.setattr(
            window._file_panel,
            "update_file_status",
            lambda path, status, **kwargs: captured.update(path=path, status=status),
        )

        window._on_directory_created(str(tmp_path / "newdir"))

        assert captured == {"path": "newdir/", "status": "synced"}

    def test_a_trailing_slash_is_not_duplicated(self, window, tmp_path, monkeypatch):
        window._local_path = str(tmp_path)
        captured: dict[str, object] = {}
        monkeypatch.setattr(
            window._file_panel,
            "update_file_status",
            lambda path, status, **kwargs: captured.update(path=path, status=status),
        )

        window._on_directory_created(str(tmp_path / "newdir") + "/")

        assert captured["path"] == "newdir/"


class TestDirectoryStatus:
    """A directory's own verdict lands on its folder row (``dir_status``)."""

    @staticmethod
    def _capture_status(window, monkeypatch):
        captured: dict[str, object] = {}
        monkeypatch.setattr(
            window._file_panel,
            "update_file_status",
            lambda path, status, **kwargs: captured.update(path=path, status=status),
        )
        return captured

    def test_a_bucket_relative_directory_uses_the_trailing_slash_key(self, window, monkeypatch):
        window._local_path = "/share"
        captured = self._capture_status(window, monkeypatch)

        window._on_directory_status("docs/empty", "to_upload")

        assert captured == {"path": "docs/empty/", "status": "to_upload"}

    def test_an_absolute_directory_is_made_relative(self, window, tmp_path, monkeypatch):
        window._local_path = str(tmp_path)
        captured = self._capture_status(window, monkeypatch)

        window._on_directory_status(str(tmp_path / "docs" / "empty"), "synced")

        assert captured == {"path": "docs/empty/", "status": "synced"}

    def test_an_empty_path_is_ignored(self, window, monkeypatch):
        window._local_path = "/share"
        captured = self._capture_status(window, monkeypatch)

        window._on_directory_status("", "synced")

        assert captured == {}


class TestPeersLabel:
    def test_is_not_bold(self, window):
        assert window._peers_label.styleSheet() == ""


class TestShareSizeLabel:
    """The status-bar label renders the shared-folder size as ``local / total``."""

    def test_renders_dash_when_the_local_size_is_unknown(self, window):
        window._share_local_bytes = -1
        window._share_total_bytes = -1

        window._render_share_size()

        assert window._share_size_label.text() == "—"

    def test_renders_dash_when_the_total_is_unknown(self, window):
        from hsync_common.format import format_bytes

        from hsync_desktop.i18n import tr

        window._share_local_bytes = 1024
        window._share_total_bytes = -1

        window._render_share_size()

        expected = (
            tr("label.share_size_fmt")
            .replace("{local}", format_bytes(1024))
            .replace("{total}", "—")
        )
        assert window._share_size_label.text() == expected

    def test_renders_local_and_total(self, window):
        from hsync_common.format import format_bytes

        from hsync_desktop.i18n import tr

        window._share_local_bytes = 1024
        window._share_total_bytes = 4096

        window._render_share_size()

        expected = (
            tr("label.share_size_fmt")
            .replace("{local}", format_bytes(1024))
            .replace("{total}", format_bytes(4096))
        )
        assert window._share_size_label.text() == expected

    def test_folder_size_event_updates_both_values(self, window):
        from hsync_common.format import format_bytes

        window._on_folder_size(1024, 4096)

        assert window._share_local_bytes == 1024
        assert window._share_total_bytes == 4096
        assert format_bytes(4096) in window._share_size_label.text()

    def test_process_finish_clears_the_total(self, window):
        from hsync_common.format import format_bytes

        window._on_folder_size(1024, 4096)

        window._on_process_finished(0, "normal")

        assert window._share_total_bytes == -1
        assert format_bytes(4096) not in window._share_size_label.text()

    def test_scan_updates_the_local_size(self, window):
        window._file_panel._on_scan_size(2048)

        assert window._share_local_bytes == 2048

    def test_cycle_completion_rescans_the_local_size(self, window, monkeypatch):
        """A finished cycle must not leave the pre-transfer size on screen."""
        refreshes: list[str] = []
        monkeypatch.setattr(
            window._file_panel, "refresh_share_size", lambda: refreshes.append("refresh")
        )

        window._on_sync_completed({})

        assert refreshes == ["refresh"]

    def test_process_finish_rescans_the_local_size(self, window, monkeypatch):
        refreshes: list[str] = []
        monkeypatch.setattr(
            window._file_panel, "refresh_share_size", lambda: refreshes.append("refresh")
        )

        window._on_folder_size(1024, 4096)
        window._on_process_finished(0, "normal")

        assert refreshes == ["refresh"]
        assert window._share_total_bytes == -1


class _SpyWizard:
    """Stand-in for SetupWizard recording its lifecycle in the MainWindow."""

    def __init__(self, parent=None, settings=None):
        self.applied = False
        self.start_requested = False
        self.temporary_requested = False
        self.raised = 0
        self.activated = 0

    def exec(self):
        return 1

    def raise_(self):
        self.raised += 1

    def activateWindow(self):
        self.activated += 1


class TestSetupWizardIntegration:
    def _install_spy(self, monkeypatch) -> list[_SpyWizard]:
        import hsync_desktop.main_window.start as start_mod

        created: list[_SpyWizard] = []

        def factory(parent=None, settings=None, *, folder_in_use=None, **kwargs):
            wizard = _SpyWizard(parent)
            wizard.folder_in_use = folder_in_use
            wizard.kwargs = kwargs
            created.append(wizard)
            return wizard

        monkeypatch.setattr(start_mod, "SetupWizard", factory, raising=False)
        return created

    def test_menu_action_present(self, window):
        assert window._act_setup_wizard.text() == tr("menu.setup_wizard")

    def test_open_runs_and_clears_reference(self, window, monkeypatch):
        created = self._install_spy(monkeypatch)
        monkeypatch.setattr(window, "_apply_settings_changes", lambda: None)
        window._open_setup_wizard()
        assert len(created) == 1
        # The wizard must carry the window's folder validator: it is the only
        # thing that keeps the folder step on one folder per share.
        assert created[0].folder_in_use == window._folder_is_taken
        assert window._setup_wizard is None

    def test_second_open_raises_existing(self, window, monkeypatch):
        created = self._install_spy(monkeypatch)
        monkeypatch.setattr(window, "_apply_settings_changes", lambda: None)
        window._open_setup_wizard()
        first = created[0]
        window._setup_wizard = first  # simulate an open dialog
        window._open_setup_wizard()
        assert len(created) == 1
        assert first.raised == 1 and first.activated == 1

    def test_running_sync_prompts_and_can_abort(self, window, monkeypatch):
        created = self._install_spy(monkeypatch)
        # A fake engine + a no-op quit keep the teardown close from prompting.
        monkeypatch.setattr(window, "_quit", lambda: None)
        monkeypatch.setattr(window, "_engine", type("_Engine", (), {"is_running": True})())
        monkeypatch.setattr(window, "_confirm_stop_sync", lambda: False)
        window._open_setup_wizard()
        assert created == []

    def test_start_requested_triggers_start(self, window, monkeypatch):
        created = self._install_spy(monkeypatch)
        started: list[bool] = []
        monkeypatch.setattr(window, "_apply_settings_changes", lambda: None)
        monkeypatch.setattr(window, "_on_start", lambda: started.append(True))

        def factory(parent=None, settings=None, *, folder_in_use=None, **kwargs):
            wizard = _SpyWizard(parent)
            wizard.applied = True
            wizard.start_requested = True
            created.append(wizard)
            return wizard

        import hsync_desktop.main_window.start as start_mod

        monkeypatch.setattr(start_mod, "SetupWizard", factory, raising=False)
        window._open_setup_wizard()
        assert started == [True]

    def test_stop_confirm_has_translated_labels_and_icons(self, window):
        msg = window._build_stop_sync_dialog()
        yes = msg.button(QMessageBox.StandardButton.Yes)
        no = msg.button(QMessageBox.StandardButton.No)
        assert yes is not None and yes.text() == tr("action.yes")
        assert no is not None and no.text() == tr("action.no")
        assert not yes.icon().isNull()
        assert not no.icon().isNull()

    def test_maybe_show_opens_once_on_first_run(self, window, monkeypatch, settings):
        created = self._install_spy(monkeypatch)
        monkeypatch.setattr(window, "_apply_settings_changes", lambda: None)
        settings.remove("path/local")
        settings.setValue("wizard/auto_shown", False)
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: settings)
        window.maybe_show_setup_wizard()
        assert len(created) == 1
        assert settings.value("wizard/auto_shown", False, bool) is True

    def test_maybe_show_skips_when_configured(self, window, monkeypatch, settings):
        created = self._install_spy(monkeypatch)
        settings.setValue("path/local", "/data")
        settings.setValue("wizard/auto_shown", False)
        _patch_all(monkeypatch, "QSettings", lambda *a, **k: settings)
        window.maybe_show_setup_wizard()
        assert created == []

    def test_placeholder_routes_to_wizard_when_unconfigured(self, window, monkeypatch):
        window._local_path = ""
        opened: list[str] = []
        monkeypatch.setattr(window, "_open_setup_wizard", lambda: opened.append("wizard"))
        monkeypatch.setattr(window, "_open_settings", lambda *a, **k: opened.append("settings"))
        window._on_share_name_clicked()
        assert opened == ["wizard"]

    def test_placeholder_opens_settings_when_configured(self, window, monkeypatch, tmp_path):
        window._local_path = str(tmp_path)
        opened: list[str] = []
        monkeypatch.setattr(window, "_open_setup_wizard", lambda: opened.append("wizard"))
        monkeypatch.setattr(window, "_open_settings", lambda *a, **k: opened.append("settings"))
        window._on_share_name_clicked()
        assert opened == ["settings"]


class TestResetSyncState:
    """The window runs the client's `state reset` for the folder the dialog asked for."""

    @staticmethod
    def _patch_dialogs(monkeypatch, *, warning=None, information=None):
        if warning is not None:
            monkeypatch.setattr(QMessageBox, "warning", staticmethod(warning))
        if information is not None:
            monkeypatch.setattr(QMessageBox, "information", staticmethod(information))

    def test_runs_the_client_and_logs_the_outcome(self, window, monkeypatch):
        from hsync_desktop.engine import ResetStateResult

        calls: list[tuple[str, str]] = []
        info: list[str] = []
        monkeypatch.setattr(
            "hsync_desktop.main_window.start.reset_sync_state",
            lambda binary, folder: (
                calls.append((binary, folder))
                or ResetStateResult(ok=True, found=True, versions=7, tombstones=2)
            ),
        )
        self._patch_dialogs(monkeypatch, information=lambda *a: info.append(a[2]))

        window._reset_sync_state("/data/photos")

        assert calls == [(window._engine.binary_path, "/data/photos")]
        assert info == [
            tr("settings.reset_state.done").replace("{versions}", "7").replace("{tombstones}", "2")
        ]
        assert "[STATE RESET]" in window._log_view.toPlainText()

    def test_reports_an_empty_folder_as_a_noop(self, window, monkeypatch):
        from hsync_desktop.engine import ResetStateResult

        info: list[str] = []
        monkeypatch.setattr(
            "hsync_desktop.main_window.start.reset_sync_state",
            lambda binary, folder: ResetStateResult(ok=True, found=False),
        )
        self._patch_dialogs(monkeypatch, information=lambda *a: info.append(a[2]))

        window._reset_sync_state("/data/photos")

        assert info == [tr("settings.reset_state.nothing")]

    def test_reports_a_quarantined_database(self, window, monkeypatch):
        from hsync_desktop.engine import ResetStateResult

        info: list[str] = []
        monkeypatch.setattr(
            "hsync_desktop.main_window.start.reset_sync_state",
            lambda binary, folder: ResetStateResult(ok=True, found=True, quarantined=True),
        )
        self._patch_dialogs(monkeypatch, information=lambda *a: info.append(a[2]))

        window._reset_sync_state("/data/photos")

        assert info == [tr("settings.reset_state.quarantined")]

    def test_shows_the_client_error(self, window, monkeypatch):
        from hsync_desktop.engine import ResetStateResult

        warnings: list[str] = []
        monkeypatch.setattr(
            "hsync_desktop.main_window.start.reset_sync_state",
            lambda binary, folder: ResetStateResult(
                ok=False, message="Another hsync process is already syncing '/data/photos'"
            ),
        )
        self._patch_dialogs(monkeypatch, warning=lambda *a: warnings.append(a[2]))

        window._reset_sync_state("/data/photos")

        assert warnings == ["Another hsync process is already syncing '/data/photos'"]
        assert "[STATE RESET]" in window._log_view.toPlainText()

    def test_refuses_while_a_sync_is_running(self, window, monkeypatch):
        called: list[str] = []
        warnings: list[str] = []
        monkeypatch.setattr(
            "hsync_desktop.main_window.start.reset_sync_state",
            lambda binary, folder: called.append(folder),
        )
        self._patch_dialogs(monkeypatch, warning=lambda *a: warnings.append(a[2]))
        monkeypatch.setattr(type(window._engine), "is_running", property(lambda self: True))
        try:
            window._reset_sync_state("/data/photos")
        finally:
            # Teardown closes the window, which waits for a stop: restore the
            # real property first or the close would never complete.
            monkeypatch.undo()

        assert called == []
        assert warnings == [tr("settings.reset_state.stop_first")]

    def test_warns_when_no_binary_is_configured(self, window, monkeypatch):
        """A broken install (no client binary) must warn, not raise out of the slot."""
        called: list[str] = []
        warnings: list[str] = []
        monkeypatch.setattr(
            "hsync_desktop.main_window.start.reset_sync_state",
            lambda binary, folder: called.append(folder),
        )
        self._patch_dialogs(monkeypatch, warning=lambda *a: warnings.append(a[2]))
        monkeypatch.setattr(type(window._engine), "binary_path", property(lambda self: None))

        window._reset_sync_state("/data/photos")

        assert called == []
        assert warnings == [tr("settings.reset_state.failed")]


class TestSimulationModePreview:
    """Simulation Mode shows the preview and never asks the client to apply it."""

    @staticmethod
    def _spy_sync(window, monkeypatch) -> list[str]:
        sent: list[str] = []
        monkeypatch.setattr(type(window._engine), "sync", lambda self: sent.append("sync"))
        return sent

    @staticmethod
    def _answer_preview(monkeypatch, *, accepted: bool) -> None:
        from hsync_desktop.preview_summary_dialog import PreviewSummaryDialog

        code = (
            PreviewSummaryDialog.DialogCode.Accepted
            if accepted
            else PreviewSummaryDialog.DialogCode.Rejected
        )
        monkeypatch.setattr(PreviewSummaryDialog, "exec", lambda self: int(code))

    def test_accepted_preview_is_not_applied(self, window, monkeypatch):
        import hsync_desktop.main_window.actions as actions_module

        monkeypatch.setattr(actions_module, "is_simulation_mode", lambda: True)
        self._answer_preview(monkeypatch, accepted=True)
        sent = self._spy_sync(window, monkeypatch)
        window._preview_stats.reset()
        window._preview_stats.to_upload = 2
        window._is_dry_run_preview = True

        window._show_preview_summary()

        assert sent == []
        assert window._info_banner_label.text() == tr("preview.simulation_no_changes")
        assert window._is_dry_run_preview is False

    def test_accepted_preview_is_applied_when_simulation_is_off(self, window, monkeypatch):
        import hsync_desktop.main_window.actions as actions_module

        monkeypatch.setattr(actions_module, "is_simulation_mode", lambda: False)
        self._answer_preview(monkeypatch, accepted=True)
        sent = self._spy_sync(window, monkeypatch)
        window._preview_stats.reset()
        window._preview_stats.to_download = 1
        window._is_dry_run_preview = True

        window._show_preview_summary()

        assert sent == ["sync"]

    def test_nothing_to_sync_does_not_start_a_sync_either(self, window, monkeypatch):
        import hsync_desktop.main_window.actions as actions_module

        monkeypatch.setattr(actions_module, "is_simulation_mode", lambda: True)
        sent = self._spy_sync(window, monkeypatch)
        window._preview_stats.reset()
        window._is_dry_run_preview = True

        window._show_preview_summary()

        assert sent == []
        assert window._info_banner_label.text() == tr("preview.no_actions")


class TestPreviewChanges:
    """Preview changes: one entry point, in both engine states."""

    @staticmethod
    def _answer(monkeypatch, *, accepted: bool) -> list[str]:
        """Answer the dialog and record the intent it was built with."""
        from hsync_desktop.preview_summary_dialog import PreviewSummaryDialog

        seen: list[str] = []
        code = (
            PreviewSummaryDialog.DialogCode.Accepted
            if accepted
            else PreviewSummaryDialog.DialogCode.Rejected
        )

        def _exec(dialog):
            seen.append(dialog._intent)
            return int(code)

        monkeypatch.setattr(PreviewSummaryDialog, "exec", _exec)
        return seen

    @staticmethod
    def _spy_engine(window, monkeypatch) -> tuple[list, list]:
        sent: list = []
        stops: list = []
        monkeypatch.setattr(type(window._engine), "sync", lambda self: sent.append("sync"))
        monkeypatch.setattr(
            type(window._engine), "stop_and_wait", lambda self: stops.append("stop")
        )
        return sent, stops

    def test_the_action_needs_only_a_folder(self, window, tmp_path):
        """The run state is not part of the rule: the action answers in both."""
        window._local_path = ""
        window._update_menu_state()
        assert not window._act_preview_changes.isEnabled()
        window._local_path = str(tmp_path)
        window._update_menu_state()
        assert window._act_preview_changes.isEnabled()

        # A running engine keeps it available: that is what shows the plan.
        engine_cls = type(window._engine)
        original = engine_cls.is_running
        engine_cls.is_running = property(lambda self: True)
        try:
            window._update_menu_state()
            assert window._act_preview_changes.isEnabled()
        finally:
            engine_cls.is_running = original

        # A stop in flight, a comparison already running or a scoped Send/Receive
        # are the only states that disable it.
        window._stop_requested = True
        window._update_menu_state()
        assert not window._act_preview_changes.isEnabled()
        window._stop_requested = False

        window._comparison_in_flight = True
        window._update_menu_state()
        assert not window._act_preview_changes.isEnabled()
        window._comparison_in_flight = False

        window._selection_sync_active = True
        window._update_menu_state()
        assert not window._act_preview_changes.isEnabled()
        window._selection_sync_active = False

    def test_a_click_dispatches_on_the_run_state(self, window, monkeypatch):
        """Stopped starts the dry-run; running asks the live engine."""
        calls: list[str] = []
        monkeypatch.setattr(
            window, "_begin_start", lambda *, preview: calls.append(f"dry:{preview}")
        )
        monkeypatch.setattr(window, "_compare_running_engine", lambda: calls.append("compare"))

        window._on_preview_changes()
        assert calls == ["dry:True"]

        engine_cls = type(window._engine)
        original = engine_cls.is_running
        engine_cls.is_running = property(lambda self: True)
        try:
            window._on_preview_changes()
        finally:
            engine_cls.is_running = original
        assert calls == ["dry:True", "compare"]

    def test_an_accepted_preview_run_stops_once_the_plan_is_applied(self, window, monkeypatch):
        """A "Preview changes" run answers a question; it must not stay up.

        Accepting the plan sent SYNC and left the process running as a daemon:
        the window stayed on "sync in progress", and the next Preview behaved
        differently because a live engine was found. The run ends with the cycle
        it applied, exactly like an empty plan already did.
        """
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from hsync_desktop.main_window.events import EventsMixin
        from hsync_desktop.problems import ProblemRegistry

        sent, stops = self._spy_engine(window, monkeypatch)
        self._answer(monkeypatch, accepted=True)
        window._preview_stats.reset()
        window._preview_stats.to_upload = 2
        window._is_dry_run_preview = True
        window._preview_intent = "preview"

        window._show_preview_summary()

        assert sent == ["sync"]
        assert window._preview_run_to_stop is True

        stub = SimpleNamespace(
            _selection_sync_active=False,
            _selection_sync_phase="run",
            _plan_dialog_open=False,
            _preview_run_to_stop=True,
            _engine=MagicMock(is_running=True),
            _file_panel=MagicMock(),
            _problems=ProblemRegistry(),
            _guard_paused_this_cycle=False,
            _record_cycle_outcome=lambda **_kwargs: None,
            _stop_preview_run=lambda: stops.append("stop"),
            _append_desktop_log=lambda *_a, **_k: None,
            _report_result=lambda *_a, **_k: None,
        )
        EventsMixin._on_sync_completed(stub, {"uploaded": 2})

        assert stops == ["stop"]
        assert stub._preview_run_to_stop is False

    def test_a_start_run_keeps_running_after_the_plan(self, window, monkeypatch):
        """An explicit Start is the documented continuous mode: it must not stop."""
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from hsync_desktop.main_window.events import EventsMixin
        from hsync_desktop.problems import ProblemRegistry

        _sent, stops = self._spy_engine(window, monkeypatch)
        self._answer(monkeypatch, accepted=True)
        window._preview_stats.reset()
        window._preview_stats.to_upload = 1
        window._is_dry_run_preview = True
        window._preview_intent = "start"

        window._show_preview_summary()

        assert window._preview_run_to_stop is False

        stub = SimpleNamespace(
            _selection_sync_active=False,
            _selection_sync_phase="run",
            _plan_dialog_open=False,
            _preview_run_to_stop=False,
            _engine=MagicMock(is_running=True),
            _file_panel=MagicMock(),
            _problems=ProblemRegistry(),
            _guard_paused_this_cycle=False,
            _record_cycle_outcome=lambda **_kwargs: None,
            _stop_preview_run=lambda: stops.append("stop"),
        )
        EventsMixin._on_sync_completed(stub, {"uploaded": 1})

        assert stops == []

    def test_the_run_controls_read_in_the_action_bar_order(self, window):
        """Start and Stop are the transport pair; Compare follows them, as on the bar."""
        texts = [act.text() for act in window._menu_sync.actions() if not act.isSeparator()]

        assert texts[:3] == [
            tr("menu.sync.start"),
            tr("menu.sync.stop"),
            tr("menu.sync.preview"),
        ]
        assert [
            window._btn_start.text(),
            window._btn_stop.text(),
            window._btn_preview_changes.text(),
        ] == texts[:3]

    def test_the_action_carries_its_shortcuts_and_a_tooltip(self, window):
        """The menu names the action; the tooltip says which answer it gives.

        Without it "Preview changes" sits one row below "Start" with no visible
        difference, and the dialog it opens looks like the one a Start shows.
        QMenu hides tooltips by default, so the menu has to ask for them.
        """
        shortcuts = [seq.toString() for seq in window._act_preview_changes.shortcuts()]
        assert shortcuts == ["F5", "Ctrl+Shift+P"]
        assert window._act_preview_changes.toolTip() == tr("tip.preview_changes")
        assert window._menu_sync.toolTipsVisible()

    def test_it_starts_the_dry_run_with_the_preview_intent(self, window, monkeypatch, tmp_path):
        _stop_the_deferred_timer(monkeypatch)
        monkeypatch.setattr(window, "_show_disclaimer", lambda **_: True)
        monkeypatch.setattr(window, "_check_deletion_risk", lambda **_: True)
        for name in ("_check_keyless_p2p", "_check_disk_space"):
            monkeypatch.setattr(window, name, lambda: True)
        monkeypatch.setattr(window, "_ensure_trust", lambda continuation: continuation())
        started: list[str] = []
        monkeypatch.setattr(window, "_start_preview_run", lambda path: started.append(path))
        window._local_path = str(tmp_path)

        window._on_preview_changes()
        window._continue_start_after_disclaimer()

        assert started == [str(tmp_path)]
        assert window._preview_intent == "preview"

    def test_an_invalid_saved_filter_warns_instead_of_raising(self, window, monkeypatch, tmp_path):
        """A subfolder filter saved by an older version is rejected when the run
        arguments are built: the run aborts with the Settings dialog's message
        instead of raising a traceback out of the start callback."""
        warned: list[str] = []

        def _reject(*_args, **_kwargs):
            raise InvalidSubdirFilter("Invalid subdirectory filter: /abs/path")

        _patch_all(monkeypatch, "build_hsync_args", _reject)
        monkeypatch.setattr(
            QMessageBox, "warning", staticmethod(lambda *_a: warned.append("warned"))
        )
        window._local_path = str(tmp_path)

        window._start_preview_run(str(tmp_path))

        assert warned == ["warned"]
        # The UI is back in the stopped state, so Start is usable again.
        assert window._btn_start.isEnabled()
        assert not window._btn_stop.isEnabled()

    def test_start_keeps_the_start_intent(self, window, monkeypatch, tmp_path):
        _stop_the_deferred_timer(monkeypatch)
        monkeypatch.setattr(window, "_show_disclaimer", lambda **_: True)
        monkeypatch.setattr(window, "_start_preview_run", lambda path: None)
        window._local_path = str(tmp_path)

        window._on_start()

        assert window._preview_intent == "start"

    def test_the_dialog_offers_sync_now_for_a_preview_run(self, window, monkeypatch):
        seen = self._answer(monkeypatch, accepted=False)
        self._spy_engine(window, monkeypatch)
        window._preview_stats.reset()
        window._preview_stats.to_upload = 1
        window._is_dry_run_preview = True
        window._preview_intent = "preview"

        window._show_preview_summary()

        assert seen == ["preview"]

    def test_the_preparing_state_is_visible_and_ends_with_the_plan(self, window, monkeypatch):
        window._enter_preparing_plan_ui()

        assert window._preparing_plan is True
        assert window._info_banner_kind == "progress"
        assert tr("notif.preparing_plan") in window._info_banner_label.text()
        assert tr("notif.preparing_plan") in window._log_view.toPlainText()

        self._answer(monkeypatch, accepted=True)
        self._spy_engine(window, monkeypatch)
        window._preview_stats.reset()
        window._preview_stats.to_upload = 1
        window._is_dry_run_preview = True

        window._show_preview_summary()

        assert window._preparing_plan is False
        # The toast must not survive into the real sync.
        assert window._info_banner_kind is None

    def test_a_connect_keeps_the_preparing_toast(self, window):
        window._enter_preparing_plan_ui()

        window._on_status("connected")

        assert window._preparing_plan is True
        assert window._info_banner_kind == "progress"

    def test_a_preview_without_the_plan_still_ends_the_toast(self, window):
        """The dry-run phase can end without a summary: the toast must go too."""
        window._enter_preparing_plan_ui()
        window._awaiting_preview_for_sync = False

        window._on_preview_started()
        window._on_preview_ended()

        assert window._preparing_plan is False
        assert window._info_banner_kind is None

    def test_an_empty_preview_plan_ends_the_run_without_syncing(self, window, monkeypatch):
        sent, stops = self._spy_engine(window, monkeypatch)
        window._preview_stats.reset()
        window._is_dry_run_preview = True
        window._preview_intent = "preview"

        window._show_preview_summary()

        assert sent == []
        assert stops == ["stop"]
        assert window._is_dry_run_preview is False
        assert tr("preview.no_actions") in window._info_banner_label.text()

    def test_a_failed_dry_run_never_claims_everything_is_in_sync(self, window, monkeypatch):
        """A 404 on the first listing must not degrade into "nothing to sync".

        The dry-run produced no plan at all (the share is missing on the server).
        Reporting ``preview.no_actions`` pushed a blue toast that read as success,
        and the SYNC promoting the run failed again with the same 404.
        """
        sent, stops = self._spy_engine(window, monkeypatch)
        window._preview_stats.reset()
        window._is_dry_run_preview = True
        window._comparison_errored = True

        window._show_preview_summary()

        assert sent == []
        assert stops == ["stop"]
        assert window._is_dry_run_preview is False
        assert tr("preview.no_actions") not in window._info_banner_label.text()

    def test_an_accepted_preview_applies_in_the_same_session(self, window, monkeypatch):
        import hsync_desktop.main_window.actions as actions_module

        monkeypatch.setattr(actions_module, "is_simulation_mode", lambda: False)
        self._answer(monkeypatch, accepted=True)
        sent, _stops = self._spy_engine(window, monkeypatch)
        started: list[list[str]] = []
        monkeypatch.setattr(window, "_start_engine", lambda args: started.append(args) or True)
        window._preview_stats.reset()
        window._preview_stats.to_download = 1
        window._is_dry_run_preview = True
        window._preview_intent = "preview"

        window._show_preview_summary()

        assert sent == ["sync"]
        # Applying must reuse the running session: a restart would re-handshake
        # and could produce a plan different from the confirmed one.
        assert started == []

    def test_a_new_comparison_while_the_dialog_is_open_drops_the_plan(self, window, monkeypatch):
        """A pass that starts while the modal is open makes the plan stale."""
        import hsync_desktop.main_window.actions as actions_module
        from hsync_desktop.preview_summary_dialog import PreviewSummaryDialog

        monkeypatch.setattr(actions_module, "is_simulation_mode", lambda: False)
        monkeypatch.setattr(actions_module, "is_auto_apply_enabled", lambda: False)
        sent, stops = self._spy_engine(window, monkeypatch)

        def _exec(_dialog):
            window._on_status_pass_started()  # the awaited preview is superseded
            return int(PreviewSummaryDialog.DialogCode.Accepted)

        monkeypatch.setattr(PreviewSummaryDialog, "exec", _exec)
        window._preview_stats.reset()
        window._preview_stats.to_upload = 1
        window._preview_stats.to_delete = 1
        window._is_dry_run_preview = True
        window._dry_run_unattended = False

        window._show_preview_summary()

        assert sent == []
        assert stops == ["stop"]
        assert window._is_dry_run_preview is False
        # Close the pass the simulated overlap left open.
        window._on_status_pass_ended()

    def test_automatic_refreshes_wait_for_the_dialog(self, window, monkeypatch):
        """The app's own refresh must not supersede the plan on screen."""
        previews: list[str] = []
        syncs: list[str] = []
        monkeypatch.setattr(
            type(window._engine), "preview", lambda self: previews.append("preview")
        )
        monkeypatch.setattr(type(window._engine), "sync", lambda self: syncs.append("sync"))
        window._connected = True
        window._p2p_enabled = True
        window._selection_sync_active = False
        window._initial_reconcile_done = True
        window._last_scan_preview_at = 0.0
        window._plan_dialog_open = True
        window._engine._running = True

        try:
            window._on_connected_refresh()
            window._on_files_added_on_disk()
            window._on_sync_completed({})

            assert previews == []
            assert syncs == []

            window._plan_dialog_open = False
            window._on_files_added_on_disk()
            assert previews == ["preview"]
        finally:
            window._engine._running = False


class TestAutomaticPlan:
    """An unattended run applies a plan only when it deletes nothing."""

    @staticmethod
    def _stub(window, monkeypatch, *, to_delete: int) -> tuple[list, list, list]:
        import hsync_desktop.main_window.actions as actions_module
        from hsync_desktop.preview_summary_dialog import PreviewSummaryDialog

        monkeypatch.setattr(actions_module, "is_simulation_mode", lambda: False)
        opened: list = []
        monkeypatch.setattr(PreviewSummaryDialog, "exec", lambda self: opened.append(self) or 0)
        sent: list = []
        stops: list = []
        monkeypatch.setattr(type(window._engine), "sync", lambda self: sent.append("sync"))
        monkeypatch.setattr(
            type(window._engine), "stop_and_wait", lambda self: stops.append("stop")
        )
        window._preview_stats.reset()
        window._preview_stats.to_delete = to_delete
        window._preview_stats.to_upload = 1
        window._is_dry_run_preview = True
        window._start_is_automatic = True
        # The gate reads the per-dry-run origin, not the run's.
        window._dry_run_unattended = True
        return opened, sent, stops

    def test_a_plan_with_deletions_stops_and_asks_for_confirmation(self, window, monkeypatch):
        opened, sent, stops = self._stub(window, monkeypatch, to_delete=1)
        warned: list[tuple[str, str, str]] = []
        monkeypatch.setattr(
            window,
            "_notify_warning",
            lambda title, message, category="connection", **kw: warned.append(
                (title, message, category)
            ),
        )

        window._show_preview_summary()

        assert opened == []  # never a modal on an unattended run
        assert sent == []  # and nothing applied
        assert stops == ["stop"]
        # The synchronisation category, not the connection one: a user who muted
        # connection problems still needs to learn the run stopped.
        assert warned == [(tr("notif.warning"), tr("notif.plan_needs_confirmation"), "sync")]
        assert tr("notif.plan_needs_confirmation") in window._log_view.toPlainText()

    def test_a_plan_without_deletions_is_applied(self, window, monkeypatch):
        opened, sent, _stops = self._stub(window, monkeypatch, to_delete=0)
        notified: list[tuple[str, str, str]] = []

        class _Notifier:
            def info(self, title, message, category="sync"):
                notified.append((title, message, category))

        window._notifier = _Notifier()  # type: ignore[assignment]
        expected = tr("preview_summary.summary_changes").format(count=1)

        window._show_preview_summary()

        assert opened == []
        assert sent == ["sync"]
        assert window._info_banner_label.text() == expected
        # An unattended apply must reach the user while the window is in the tray.
        assert notified == [(tr("app.name"), expected, "sync")]


class TestAutoApplySetting:
    """*Apply changes that delete nothing* skips the dialog only for a plan that
    deletes nothing, and only once a confirmation has been shown."""

    @staticmethod
    def _stub(
        window,
        monkeypatch,
        *,
        enabled: bool,
        to_delete: int,
        intent: str = "start",
        seen: bool = True,
    ) -> tuple[list, list, list]:
        import hsync_desktop.main_window.actions as actions_module
        from hsync_desktop.preview_summary_dialog import PreviewSummaryDialog

        monkeypatch.setattr(actions_module, "is_simulation_mode", lambda: False)
        monkeypatch.setattr(actions_module, "is_auto_apply_enabled", lambda: enabled)
        monkeypatch.setattr(actions_module, "has_seen_plan_confirmation", lambda: seen)
        marked: list[int] = []
        monkeypatch.setattr(actions_module, "mark_plan_confirmation_seen", lambda: marked.append(1))
        opened: list = []
        monkeypatch.setattr(PreviewSummaryDialog, "exec", lambda self: opened.append(self) or 0)
        sent: list[str] = []
        monkeypatch.setattr(type(window._engine), "sync", lambda self: sent.append("sync"))
        window._preview_stats.reset()
        window._preview_stats.to_delete = to_delete
        window._preview_stats.to_upload = 1
        window._is_dry_run_preview = True
        window._preview_intent = intent
        # An interactive Start, not an unattended run.
        window._dry_run_unattended = False
        return opened, sent, marked

    def test_a_non_destructive_plan_is_applied_without_the_dialog(self, window, monkeypatch):
        opened, sent, _marked = self._stub(window, monkeypatch, enabled=True, to_delete=0)

        window._show_preview_summary()

        assert opened == []
        assert sent == ["sync"]

    def test_a_deletable_plan_still_opens_the_dialog(self, window, monkeypatch):
        opened, sent, _marked = self._stub(window, monkeypatch, enabled=True, to_delete=1)

        window._show_preview_summary()

        assert len(opened) == 1
        assert sent == []

    def test_an_explicit_preview_always_opens_the_dialog(self, window, monkeypatch):
        opened, sent, _marked = self._stub(
            window, monkeypatch, enabled=True, to_delete=0, intent="preview"
        )

        window._show_preview_summary()

        assert len(opened) == 1
        assert sent == []

    def test_the_setting_off_keeps_the_dialog(self, window, monkeypatch):
        opened, sent, _marked = self._stub(window, monkeypatch, enabled=False, to_delete=0)

        window._show_preview_summary()

        assert len(opened) == 1
        assert sent == []

    def test_the_first_plan_is_shown_before_any_automatic_apply(self, window, monkeypatch):
        """The default-on setting never hides the confirmation it replaces."""
        opened, sent, marked = self._stub(
            window, monkeypatch, enabled=True, to_delete=0, seen=False
        )

        window._show_preview_summary()

        assert len(opened) == 1
        assert sent == []
        # Showing it is what teaches: the next non-destructive plan may skip it.
        assert marked == [1]


class TestAuthRetryPlan:
    """A dry-run restarted after a credential prompt is watched again."""

    def test_the_retried_plan_is_confirmed_not_applied(self, window, monkeypatch, tmp_path):
        import hsync_desktop.main_window.actions as actions_module
        from hsync_desktop.preview_summary_dialog import PreviewSummaryDialog

        monkeypatch.setattr(actions_module, "is_simulation_mode", lambda: False)
        monkeypatch.setattr(window._file_panel, "load_local_files", lambda *a, **k: None)
        monkeypatch.setattr(window, "_start_engine", lambda args: True)
        shown: list[int] = []
        monkeypatch.setattr(
            PreviewSummaryDialog,
            "exec",
            lambda self: shown.append(1) or int(PreviewSummaryDialog.DialogCode.Rejected),
        )
        sent: list[str] = []
        monkeypatch.setattr(type(window._engine), "sync", lambda self: sent.append("sync"))
        stops: list[str] = []
        monkeypatch.setattr(
            type(window._engine), "stop_and_wait", lambda self: stops.append("stop")
        )
        # The run began unattended (auto-sync on startup) and hit an auth error.
        window._start_is_automatic = True
        window._dry_run_unattended = True
        window._local_path = str(tmp_path)

        window._retry_after_auth_fix()

        # The user just answered the credential prompt: this plan is theirs.
        assert window._dry_run_unattended is False
        assert window._preparing_plan is True

        window._preview_stats.reset()
        window._preview_stats.to_upload = 1
        window._show_preview_summary()

        assert shown == [1]  # the confirmation is offered, not skipped
        assert sent == []  # Close applies nothing
        assert stops == ["stop"]


class TestDeletionRiskGate:
    """The "File Deletion Risk" prompt only guards a run that can delete."""

    @staticmethod
    def _risky_folder(window, settings, tmp_path, name: str = "shared") -> str:
        """A non-empty folder with the one posture that can delete local files."""

        folder = tmp_path / name
        folder.mkdir()
        (folder / "file.txt").write_text("x", encoding="utf-8")
        settings.setValue("p2p/enabled", False)
        settings.setValue("sync/direction", "download-only")
        settings.setValue("sync/dry_run", False)
        settings.setValue("sync/deletion_policy", "propagate")
        window._local_path = str(folder)
        return str(folder)

    @staticmethod
    def _answer(monkeypatch, *, confirm: bool, dont_show: bool = False) -> list[QMessageBox]:
        """Answer the dialog, ticking the opt-out checkbox when asked to."""

        shown: list[QMessageBox] = []

        def fake_exec(box: QMessageBox) -> int:
            shown.append(box)
            checkbox = box.checkBox()
            if checkbox is not None:
                checkbox.setChecked(dont_show)
            answer = QMessageBox.StandardButton.Yes if confirm else QMessageBox.StandardButton.No
            return int(answer)

        monkeypatch.setattr(QMessageBox, "exec", fake_exec)
        return shown

    def test_simulation_mode_skips_the_prompt(self, window, settings, monkeypatch, tmp_path):
        """--dry-run only previews, so nothing can be deleted: no confirmation."""
        self._risky_folder(window, settings, tmp_path)
        import hsync_desktop.main_window.start as start_module

        monkeypatch.setattr(start_module, "is_simulation_mode", lambda: True)
        shown = self._answer(monkeypatch, confirm=True)

        assert window._check_deletion_risk() is True
        assert shown == []

    def test_keep_policy_skips_the_prompt(self, window, settings, monkeypatch, tmp_path):
        """Keep deleted files never removes anything: no confirmation."""
        self._risky_folder(window, settings, tmp_path)
        settings.setValue("sync/deletion_policy", "keep")
        import hsync_desktop.main_window.start as start_module

        monkeypatch.setattr(start_module, "is_simulation_mode", lambda: False)
        shown = self._answer(monkeypatch, confirm=True)

        assert window._check_deletion_risk() is True
        assert window._check_deletion_risk(interactive=False) is True
        assert shown == []

    def test_p2p_without_primary_role_does_not_prompt(
        self, window, settings, monkeypatch, tmp_path
    ):
        """Bidirectional p2p uploads the local-only files, it never deletes them."""
        folder = tmp_path / "shared"
        folder.mkdir()
        (folder / "file.txt").write_text("x", encoding="utf-8")
        settings.setValue("p2p/enabled", True)
        settings.setValue("p2p/prefer_master", False)
        settings.setValue("sync/direction", "bidirectional")
        window._local_path = str(folder)
        shown = self._answer(monkeypatch, confirm=True)

        assert window._check_deletion_risk() is True
        assert window._check_deletion_risk(interactive=False) is True
        assert shown == []

    def test_a_folder_with_only_sync_artefacts_does_not_prompt(
        self, window, settings, monkeypatch, tmp_path
    ):
        """The sentinel and the ignored entries are not data the user could lose."""
        folder = tmp_path / "shared"
        folder.mkdir()
        (folder / ".hsynckeep").write_text("", encoding="utf-8")
        (folder / "Thumbs.db").write_text("x", encoding="utf-8")
        settings.setValue("sync/direction", "download-only")
        settings.setValue("sync/dry_run", False)
        settings.setValue("sync/deletion_policy", "propagate")
        window._local_path = str(folder)
        import hsync_desktop.main_window.start as start_module

        monkeypatch.setattr(start_module, "is_simulation_mode", lambda: False)
        shown = self._answer(monkeypatch, confirm=True)

        assert window._check_deletion_risk() is True
        assert shown == []

    def test_risky_configuration_still_prompts(self, window, settings, monkeypatch, tmp_path):
        self._risky_folder(window, settings, tmp_path)
        import hsync_desktop.main_window.start as start_module

        monkeypatch.setattr(start_module, "is_simulation_mode", lambda: False)
        shown = self._answer(monkeypatch, confirm=True)

        assert window._check_deletion_risk() is True
        assert len(shown) == 1
        if sys.platform == "darwin":
            # macOS does not show message-box titles (Qt ignores them).
            assert shown[0].text() == tr("notif.deletion_risk_msg")
        else:
            assert shown[0].windowTitle() == tr("notif.deletion_risk")
        # Silence is always an explicit act: the opt-out starts unchecked.
        checkbox = shown[0].checkBox()
        assert checkbox is not None
        assert checkbox.text() == tr("notif.deletion_risk_dont_show")
        assert checkbox.isChecked() is False
        # The Yes/No buttons use the app theme icons, not the system ones.
        from hsync_desktop.icons import icon

        yes = shown[0].button(QMessageBox.StandardButton.Yes)
        no = shown[0].button(QMessageBox.StandardButton.No)
        assert yes.icon().cacheKey() == icon("dialog-ok").cacheKey()
        assert no.icon().cacheKey() == icon("dialog-cancel").cacheKey()

    def test_declining_never_silences_the_notice(self, window, settings, monkeypatch, tmp_path):
        """Only an explicit Yes can hide the notice, whatever the checkbox says."""
        from hsync_desktop.deletion_risk import _ACK_KEY

        self._risky_folder(window, settings, tmp_path)
        import hsync_desktop.main_window.start as start_module

        monkeypatch.setattr(start_module, "is_simulation_mode", lambda: False)
        shown = self._answer(monkeypatch, confirm=False, dont_show=True)

        assert window._check_deletion_risk() is False
        assert len(shown) == 1
        assert not settings.contains(_ACK_KEY)

    def test_an_acknowledged_risk_skips_the_prompt(self, window, settings, monkeypatch, tmp_path):
        """Yes plus the checkbox silences the notice for this folder and posture."""
        from hsync_desktop.deletion_risk import _ACK_KEY

        self._risky_folder(window, settings, tmp_path)
        import hsync_desktop.main_window.start as start_module

        monkeypatch.setattr(start_module, "is_simulation_mode", lambda: False)
        self._answer(monkeypatch, confirm=True, dont_show=True)
        assert window._check_deletion_risk() is True
        assert settings.contains(_ACK_KEY)

        shown = self._answer(monkeypatch, confirm=True)
        assert window._check_deletion_risk() is True
        assert window._check_deletion_risk(interactive=False) is True
        assert shown == []

    def test_the_acknowledgement_is_scoped_to_the_folder(
        self, window, settings, monkeypatch, tmp_path
    ):
        """A share the user never confirmed asks on its own."""
        self._risky_folder(window, settings, tmp_path)
        import hsync_desktop.main_window.start as start_module

        monkeypatch.setattr(start_module, "is_simulation_mode", lambda: False)
        self._answer(monkeypatch, confirm=True, dont_show=True)
        assert window._check_deletion_risk() is True

        self._risky_folder(window, settings, tmp_path, name="other")
        shown = self._answer(monkeypatch, confirm=True)
        assert window._check_deletion_risk() is True
        assert len(shown) == 1

    def test_a_changed_posture_asks_again(self, window, settings, monkeypatch, tmp_path):
        """The acknowledgement covers the settings it was given for, not more."""
        self._risky_folder(window, settings, tmp_path)
        import hsync_desktop.main_window.start as start_module

        monkeypatch.setattr(start_module, "is_simulation_mode", lambda: False)
        self._answer(monkeypatch, confirm=True, dont_show=True)
        assert window._check_deletion_risk() is True

        settings.setValue("p2p/enabled", True)
        shown = self._answer(monkeypatch, confirm=True)
        assert window._check_deletion_risk() is True
        assert len(shown) == 1

    def test_a_new_notice_version_asks_again(self, window, settings, monkeypatch, tmp_path):
        """An acknowledgement never covers a wording the user did not read."""
        self._risky_folder(window, settings, tmp_path)
        import hsync_desktop.deletion_risk as deletion_risk_module
        import hsync_desktop.main_window.start as start_module

        monkeypatch.setattr(start_module, "is_simulation_mode", lambda: False)
        self._answer(monkeypatch, confirm=True, dont_show=True)
        assert window._check_deletion_risk() is True

        monkeypatch.setattr(
            deletion_risk_module,
            "DELETION_RISK_NOTICE_VERSION",
            deletion_risk_module.DELETION_RISK_NOTICE_VERSION + 1,
        )
        shown = self._answer(monkeypatch, confirm=True)
        assert window._check_deletion_risk() is True
        assert len(shown) == 1

    def test_an_automatic_start_reports_the_risk_instead_of_prompting(
        self, window, settings, monkeypatch, tmp_path
    ):
        """A startup run must never start from a dialog nobody was asked to answer."""
        self._risky_folder(window, settings, tmp_path)
        import hsync_desktop.main_window.start as start_module

        monkeypatch.setattr(start_module, "is_simulation_mode", lambda: False)
        monkeypatch.setattr(window, "_show_disclaimer", lambda **_: True)
        _stop_the_deferred_timer(monkeypatch)
        shown = self._answer(monkeypatch, confirm=True)
        warned: list[tuple[str, str]] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda title, message: warned.append((title, message))
        )
        started: list[str] = []
        monkeypatch.setattr(window, "_start_preview_run", lambda path: started.append(path))

        window._on_auto_start()  # the startup path, flag included
        window._continue_start_after_disclaimer()  # the deferred continuation

        assert shown == []  # no blocking modal on a run the user did not trigger
        assert started == []  # and no destructive run either
        assert warned == [(tr("notif.deletion_risk"), tr("notif.deletion_risk_manual"))]
        assert tr("notif.deletion_risk_manual") in window._log_view.toPlainText()

    def test_an_acknowledged_risk_lets_the_automatic_start_preview(
        self, window, settings, monkeypatch, tmp_path
    ):
        """The acknowledgement replaces the pre-flight gate, not the per-run one."""
        self._risky_folder(window, settings, tmp_path)
        import hsync_desktop.main_window.start as start_module

        monkeypatch.setattr(start_module, "is_simulation_mode", lambda: False)
        monkeypatch.setattr(window, "_show_disclaimer", lambda **_: True)
        _stop_the_deferred_timer(monkeypatch)
        self._answer(monkeypatch, confirm=True, dont_show=True)
        assert window._check_deletion_risk() is True

        shown = self._answer(monkeypatch, confirm=True)
        started: list[str] = []
        monkeypatch.setattr(window, "_start_preview_run", lambda path: started.append(path))
        window._pending_sync_path = window._local_path
        window._start_is_automatic = True

        window._continue_start_after_disclaimer()

        assert shown == []
        assert started == [window._local_path]

    def test_an_automatic_start_proceeds_when_nothing_is_at_risk(
        self, window, settings, monkeypatch, tmp_path
    ):
        """Without a deletion risk the startup run follows the normal path."""
        folder = tmp_path / "shared"
        folder.mkdir()
        (folder / "file.txt").write_text("x", encoding="utf-8")
        settings.setValue("sync/direction", "bidirectional")
        window._local_path = str(folder)
        window._pending_sync_path = str(folder)
        shown = self._answer(monkeypatch, confirm=True)
        monkeypatch.setattr(window, "_check_keyless_p2p", lambda: True)
        monkeypatch.setattr(window, "_check_disk_space", lambda: True)
        monkeypatch.setattr(window, "_ensure_trust", lambda continuation: continuation())
        started: list[str] = []
        monkeypatch.setattr(window, "_start_preview_run", lambda path: started.append(path))
        window._start_is_automatic = True

        window._continue_start_after_disclaimer()

        assert shown == []
        assert started == [str(folder)]


class TestStartupAutoSync:
    """Auto-sync on startup is opt-in: the wizard must not enable it silently."""

    @staticmethod
    def _build(qtbot, monkeypatch, settings, scheduled: list[int]):
        from hsync_desktop.engine import HsyncEngine
        from hsync_desktop.main_window import MainWindow

        _patch_all(monkeypatch, "QSettings", lambda *a, **k: settings)
        import hsync_desktop.settings.cli_args as cli_args_module

        monkeypatch.setattr(cli_args_module, "QSettings", lambda *a, **k: settings)
        _patch_all(monkeypatch, "find_hsync_binary", lambda: "/fake/hsync")
        monkeypatch.setattr(MainWindow, "_check_auto_sync", lambda self: scheduled.append(1))
        win = MainWindow(HsyncEngine(binary_path="/fake/hsync"))
        qtbot.addWidget(win)
        return win

    def test_a_disabled_setting_schedules_no_startup_run(self, qtbot, monkeypatch, settings):
        settings.setValue("sync/auto_sync", False)
        scheduled: list[int] = []

        self._build(qtbot, monkeypatch, settings, scheduled)
        qtbot.wait(50)

        assert scheduled == []

    def test_an_enabled_setting_schedules_the_startup_run(self, qtbot, monkeypatch, settings):
        settings.setValue("sync/auto_sync", True)
        scheduled: list[int] = []

        self._build(qtbot, monkeypatch, settings, scheduled)
        qtbot.waitUntil(lambda: bool(scheduled), timeout=1000)

        assert scheduled == [1]

    def test_the_automatic_origin_survives_the_deferred_start(self, window, monkeypatch, tmp_path):
        """``_on_start`` defers the run: the origin must survive that delay."""
        _stop_the_deferred_timer(monkeypatch)
        monkeypatch.setattr(window, "_show_disclaimer", lambda **_: True)
        window._local_path = str(tmp_path)

        window._on_auto_start()

        assert window._start_is_automatic is True
        assert window._pending_start_automatic is False

    def test_a_manual_start_clears_a_stale_automatic_origin(self, window, monkeypatch, tmp_path):
        _stop_the_deferred_timer(monkeypatch)
        monkeypatch.setattr(window, "_show_disclaimer", lambda **_: True)
        window._local_path = str(tmp_path)
        window._start_is_automatic = True  # left over from an automatic run

        window._on_start()

        assert window._start_is_automatic is False

    def test_an_automatic_start_does_not_raise_the_disclaimer(self, window, monkeypatch, tmp_path):
        """A one-time notice must not appear on a window nobody opened."""
        _stop_the_deferred_timer(monkeypatch)
        shown: list[QMessageBox] = []
        monkeypatch.setattr(QMessageBox, "exec", lambda self: shown.append(self) or 0)
        warned: list[tuple[str, str]] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda title, message: warned.append((title, message))
        )
        started: list[str] = []
        monkeypatch.setattr(window, "_start_preview_run", lambda path: started.append(path))
        window._local_path = str(tmp_path)

        window._on_auto_start()

        assert shown == []
        assert started == []
        assert window._pending_sync_path == ""
        assert warned == [(tr("disclaimer.title"), tr("notif.disclaimer_manual"))]
        assert tr("notif.disclaimer_manual") in window._log_view.toPlainText()


class TestKeylessP2pPrompt:
    """The keyless-P2P confirmation uses the app theme icons too."""

    def test_yes_no_buttons_use_the_app_icons(self, window, settings, monkeypatch):
        settings.setValue("p2p/enabled", True)
        shown: list[QMessageBox] = []
        monkeypatch.setattr(
            QMessageBox,
            "exec",
            lambda self: shown.append(self) or int(QMessageBox.StandardButton.Yes),
        )

        assert window._check_keyless_p2p() is True

        assert len(shown) == 1
        if sys.platform == "darwin":
            # macOS does not show message-box titles (Qt ignores them).
            assert shown[0].text() == tr("warn.keyless_p2p_msg")
        else:
            assert shown[0].windowTitle() == tr("warn.keyless_p2p_title")
        from hsync_desktop.icons import icon

        yes = shown[0].button(QMessageBox.StandardButton.Yes)
        no = shown[0].button(QMessageBox.StandardButton.No)
        assert yes.icon().cacheKey() == icon("dialog-ok").cacheKey()
        assert no.icon().cacheKey() == icon("dialog-cancel").cacheKey()


class TestDeletionPolicyBadge:
    """The keep policy is visible from the main window, not only in Settings."""

    @staticmethod
    def _set_policy(monkeypatch, policy: str) -> None:
        import hsync_desktop.main_window.ui as ui_module

        monkeypatch.setattr(ui_module, "get_deletion_policy", lambda: policy)

    def test_badge_is_hidden_with_the_default_policy(self, window, monkeypatch):
        self._set_policy(monkeypatch, "propagate")
        window._refresh_deletion_badge()

        assert window._deletion_badge.isHidden()
        assert window._deletion_badge.toolTip() == ""

    def test_badge_appears_while_deletions_are_kept(self, window, monkeypatch):
        self._set_policy(monkeypatch, "keep")
        window._refresh_deletion_badge()

        assert not window._deletion_badge.isHidden()
        assert window._deletion_badge.text() == tr("deletion.badge")
        assert window._deletion_badge.toolTip() == tr("deletion.tip")

    def test_turning_the_policy_off_clears_the_badge(self, window, monkeypatch):
        self._set_policy(monkeypatch, "keep")
        window._refresh_deletion_badge()
        self._set_policy(monkeypatch, "propagate")
        window._refresh_deletion_badge()

        assert window._deletion_badge.isHidden()
        assert window._deletion_badge.toolTip() == ""

    def test_settings_save_refreshes_the_badge(self, window, monkeypatch):
        self._set_policy(monkeypatch, "propagate")
        window._refresh_deletion_badge()
        self._set_policy(monkeypatch, "keep")

        window._apply_settings_changes()

        assert not window._deletion_badge.isHidden()

    def test_the_two_badges_are_independent(self, window, monkeypatch):
        import hsync_desktop.main_window.ui as ui_module

        self._set_policy(monkeypatch, "keep")
        monkeypatch.setattr(ui_module, "is_simulation_mode", lambda: True)
        window._refresh_simulation_state()
        window._refresh_deletion_badge()

        assert not window._simulation_badge.isHidden()
        assert not window._deletion_badge.isHidden()


class TestSimulationIndicator:
    """Simulation Mode is visible from the main window, not only in Settings."""

    @staticmethod
    def _set_simulation(monkeypatch, enabled: bool) -> None:
        import hsync_desktop.main_window.ui as ui_module

        monkeypatch.setattr(ui_module, "is_simulation_mode", lambda: enabled)

    def test_badge_is_hidden_when_the_mode_is_off(self, window, monkeypatch):
        self._set_simulation(monkeypatch, False)
        window._refresh_simulation_state()

        assert window._simulation_badge.isHidden()
        assert window.windowTitle() == tr("app.name")
        assert window._btn_start.toolTip() == tr("tip.start")

    def test_badge_title_and_hints_appear_with_the_mode(self, window, monkeypatch):
        self._set_simulation(monkeypatch, True)
        window._refresh_simulation_state()

        assert not window._simulation_badge.isHidden()
        assert window._simulation_badge.text() == tr("simulation.badge")
        assert window._simulation_badge.toolTip() == tr("simulation.tip")
        assert window.windowTitle() == tr("app.name") + tr("simulation.window_title_suffix")
        assert window._btn_start.toolTip() == tr("tip.start_simulation")

    def test_turning_the_mode_off_clears_the_indicator(self, window, monkeypatch):
        self._set_simulation(monkeypatch, True)
        window._refresh_simulation_state()
        self._set_simulation(monkeypatch, False)
        window._refresh_simulation_state()

        assert window._simulation_badge.isHidden()
        assert window._simulation_badge.toolTip() == ""
        assert window.windowTitle() == tr("app.name")
        assert window._btn_start.toolTip() == tr("tip.start")

    def test_settings_save_refreshes_the_indicator(self, window, monkeypatch):
        import hsync_desktop.main_window.ui as ui_module

        self._set_simulation(monkeypatch, False)
        window._refresh_simulation_state()
        monkeypatch.setattr(ui_module, "is_simulation_mode", lambda: True)

        window._apply_settings_changes()

        assert not window._simulation_badge.isHidden()

    def test_run_start_logs_the_simulation_delimiter(self, window, monkeypatch, tmp_path):
        import hsync_desktop.main_window.ui as ui_module

        monkeypatch.setattr(ui_module, "is_simulation_mode", lambda: True)
        folder = tmp_path / "shared"
        folder.mkdir()
        window._log_view.clear()

        window._prepare_engine_run(str(folder))

        text = window._log_view.toPlainText()
        assert tr("simulation.log_start") in text
        # Simulation Mode keeps its own notice as the run boundary: one marker.
        assert tr("sync.log_start") not in text

    def test_run_start_logs_the_sync_delimiter_when_the_mode_is_off(
        self, window, monkeypatch, tmp_path
    ):
        import hsync_desktop.main_window.ui as ui_module

        monkeypatch.setattr(ui_module, "is_simulation_mode", lambda: False)
        folder = tmp_path / "shared"
        folder.mkdir()
        window._log_view.clear()

        window._prepare_engine_run(str(folder))

        text = window._log_view.toPlainText()
        assert tr("sync.log_start") in text
        assert tr("simulation.log_start") not in text


class TestLogRetentionAcrossRuns:
    """A restart appends to the log panel instead of wiping the previous run."""

    @staticmethod
    def _folder(tmp_path) -> str:
        folder = tmp_path / "shared"
        folder.mkdir()
        return str(folder)

    def test_a_restart_keeps_the_previous_run_lines(self, window, monkeypatch, tmp_path):
        import hsync_desktop.main_window.ui as ui_module

        monkeypatch.setattr(ui_module, "is_simulation_mode", lambda: False)
        window._append_log("2026-10-21T14:48:07Z - [1] [N/A] INFO: previous run line")

        window._prepare_engine_run(self._folder(tmp_path))

        text = window._log_view.toPlainText()
        assert "previous run line" in text
        assert tr("sync.log_start") in text
        # The boundary marker follows the previous run, so the order reads as one
        # continuous log.
        assert text.index("previous run line") < text.index(tr("sync.log_start"))

    def test_a_restart_brings_the_tail_into_view(self, window, monkeypatch, tmp_path, qtbot):
        import hsync_desktop.main_window.ui as ui_module

        monkeypatch.setattr(ui_module, "is_simulation_mode", lambda: False)
        window.resize(900, 600)
        window.show()
        for i in range(500):
            window._append_log(f"line {i}")
        qtbot.wait(20)
        bar = window._log_view.verticalScrollBar()
        bar.setValue(0)

        window._prepare_engine_run(self._folder(tmp_path))
        qtbot.wait(20)

        assert bar.value() == bar.maximum()

    def test_the_credential_retry_keeps_the_previous_run_lines(self, window, monkeypatch, tmp_path):
        import hsync_desktop.main_window.ui as ui_module

        monkeypatch.setattr(ui_module, "is_simulation_mode", lambda: False)
        monkeypatch.setattr(window._file_panel, "load_local_files", lambda *a, **k: None)
        monkeypatch.setattr(window, "_start_engine", lambda args: True)
        window._local_path = str(tmp_path)
        window._append_log("2026-10-21T14:48:07Z - [1] [N/A] INFO: before the retry")

        window._retry_after_auth_fix()

        text = window._log_view.toPlainText()
        assert "before the retry" in text
        assert tr("sync.log_start") in text


class TestColoredLog:
    """The log panel renders the client palette and recolors on a theme change."""

    @staticmethod
    def _first_line_colors(window) -> dict[str, str]:
        block = window._log_view.document().firstBlock()
        colors: dict[str, str] = {}
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            if fragment.isValid() and fragment.text().strip():
                colors[fragment.text()] = fragment.charFormat().foreground().color().name()
            iterator += 1
        return colors

    def test_client_sgr_is_rendered_and_stripped(self, window):
        from PySide6.QtGui import QColor

        from hsync_desktop.log_style import LOG_COLORS
        from hsync_desktop.themes import THEME_LIGHT

        window._log_view.clear()
        window._log_theme = THEME_LIGHT
        window._append_log(
            "\x1b[2m2026-10-21T14:48:07Z\x1b[0m - [1] [N/A] \x1b[33mWARNING\x1b[0m: x"
        )

        assert window._log_view.toPlainText() == "2026-10-21T14:48:07Z - [1] [N/A] WARNING: x"
        colors = self._first_line_colors(window)
        assert colors["WARNING"] == QColor(LOG_COLORS[THEME_LIGHT]["yellow"]).name()

    def test_desktop_lines_use_the_shared_categories(self, window):
        from PySide6.QtGui import QColor

        from hsync_desktop.log_style import LOG_COLORS
        from hsync_desktop.themes import THEME_LIGHT

        window._log_view.clear()
        window._log_theme = THEME_LIGHT
        window._append_log("2026-10-21T14:48:08Z - [41234] [desktop] ERROR: [EVENT ERROR] boom")

        colors = self._first_line_colors(window)
        assert colors["ERROR"] == QColor(LOG_COLORS[THEME_LIGHT]["red"]).name()

    def test_theme_change_recolors_the_existing_lines(self, window):
        from hsync_desktop.themes import THEME_DARK, THEME_LIGHT

        window._log_view.clear()
        window._log_theme = THEME_LIGHT
        window._append_log("2026-10-21T14:48:08Z - [41234] [desktop] ERROR: boom")
        light = self._first_line_colors(window)["ERROR"]

        window._log_theme = THEME_DARK
        window._rerender_log()
        dark = self._first_line_colors(window)["ERROR"]

        assert light != dark
        assert (
            window._log_view.toPlainText() == "2026-10-21T14:48:08Z - [41234] [desktop] ERROR: boom"
        )


class TestMenuFontRefresh:
    """A live font-size change must reach the menu bar and its popups."""

    def test_menu_and_popups_follow_the_resolved_font(self, window):
        bogus = QFont(window.menuBar().font())
        bogus.setPointSizeF(5.0)
        window.menuBar().setFont(bogus)
        popups = window.menuBar().findChildren(QMenu)
        for menu in popups:
            menu.setFont(bogus)

        window._refresh_menu_fonts()

        expected = ui_font().pointSizeF()
        assert window.menuBar().font().pointSizeF() == pytest.approx(expected)
        for menu in popups:
            assert menu.font().pointSizeF() == pytest.approx(expected)


class TestTableWidthFit:
    """A narrow window grows once so the file-table columns stay readable."""

    @staticmethod
    def _narrow_window_with_a_row(window, qtbot):
        """Show the window with one row, with the automatic fit suppressed."""
        from hsync_desktop.file_panel.models import FileTransfer, TransferStatus

        window._table_width_fitted = True  # keep the startup fit out of the way
        table = window._file_panel.table
        table.add_transfer(
            FileTransfer(filepath="a.bin", direction="—", size=10, status=TransferStatus.LOCAL)
        )
        window.show()
        qtbot.wait(1)
        window.resize(window.minimumWidth(), window.minimumHeight())
        window._table_width_fitted = False
        return table

    def test_fit_grows_the_window_by_the_column_deficit(self, window, qtbot, monkeypatch):
        """The deficit comes from the columns, never from the scrollbar."""
        table = self._narrow_window_with_a_row(window, qtbot)
        monkeypatch.setattr(window, "screen", lambda: None)
        monkeypatch.setattr(
            table, "required_viewport_width", lambda: table.viewport().width() + 300
        )
        before = window.width()

        window._fit_table_width()

        assert window.width() == before + 300
        assert window._table_width_fitted is True

    def test_the_growth_is_clamped_to_the_screen(self, window, qtbot, monkeypatch):
        from types import SimpleNamespace

        table = self._narrow_window_with_a_row(window, qtbot)
        monkeypatch.setattr(
            table, "required_viewport_width", lambda: table.viewport().width() + 300
        )
        limit = window.width() + 100
        screen = SimpleNamespace(availableGeometry=lambda: SimpleNamespace(width=lambda: limit))
        monkeypatch.setattr(window, "screen", lambda: screen)

        window._fit_table_width()

        assert window.width() == limit
        assert window._table_width_fitted is True

    def test_no_deficit_marks_the_fit_done_without_resizing(self, window, qtbot, monkeypatch):
        table = self._narrow_window_with_a_row(window, qtbot)
        monkeypatch.setattr(window, "screen", lambda: None)
        monkeypatch.setattr(table, "required_viewport_width", lambda: table.viewport().width())
        before = window.size().toTuple()

        window._fit_table_width()

        assert window.size().toTuple() == before
        assert window._table_width_fitted is True

    def test_an_empty_table_keeps_the_fit_retryable(self, window, qtbot):
        """Measuring before the share is loaded must not consume the fit."""
        window._table_width_fitted = True
        window.show()
        qtbot.wait(1)
        window._table_width_fitted = False
        window._file_panel.table.clear_transfers()

        window._fit_table_width()

        assert window._table_width_fitted is False

    def test_a_hidden_window_keeps_the_fit_retryable(self, window, monkeypatch):
        """A fit measured before the window is shown cannot be trusted."""
        from hsync_desktop.file_panel.models import FileTransfer, TransferStatus

        window._table_width_fitted = True
        window._file_panel.table.add_transfer(
            FileTransfer(filepath="a.bin", direction="—", size=10, status=TransferStatus.LOCAL)
        )
        window._table_width_fitted = False
        before = window.width()

        window._fit_table_width()

        assert window.width() == before
        assert window._table_width_fitted is False

    def test_a_maximized_window_is_left_alone(self, window, qtbot, monkeypatch):
        self._narrow_window_with_a_row(window, qtbot)
        monkeypatch.setattr(window, "isMaximized", lambda: True)
        before = window.width()

        window._fit_table_width()

        assert window.width() == before
        assert window._table_width_fitted is False


class TestSyncState:
    """The bottom bar answers "are my files in sync?" separately from the link."""

    def test_a_new_link_asks_for_a_comparison(self, window):
        window._on_status("connected")

        assert window._sync_state_label.text() == tr("sync.state.checking")

    def test_a_running_preview_reads_checking(self, window):
        window._on_preview_started()

        assert window._sync_state_label.text() == tr("sync.state.checking")

    def test_an_all_synced_preview_reads_in_sync(self, window):
        window._on_preview_started()
        window._preview_stats.synced = 4

        window._on_preview_ended()

        assert window._sync_state_label.text() == tr("sync.state.in_sync")

    def test_pending_transfers_are_counted(self, window):
        window._on_preview_started()
        window._preview_stats.to_download = 2
        window._preview_stats.to_upload = 1

        window._on_preview_ended()

        expected = tr("sync.state.pending").replace("{download}", "2").replace("{upload}", "1")
        assert window._sync_state_label.text() == expected

    def test_only_deletes_and_renames_read_as_pending_changes(self, window):
        window._on_preview_started()
        window._preview_stats.to_delete = 1
        window._preview_stats.to_rename = 2

        window._on_preview_ended()

        expected = tr("sync.state.pending_other").replace("{count}", "3")
        assert window._sync_state_label.text() == expected

    def test_pending_work_invites_the_click(self, window, tmp_path, monkeypatch):
        """The bar is the second entry point: pending work is clickable."""
        window._local_path = str(tmp_path)
        calls: list[str] = []
        monkeypatch.setattr(window, "_on_preview_changes", lambda: calls.append("preview"))
        press = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(1, 1),
            QPointF(1, 1),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )

        window._set_sync_state("pending", 2, 1, 0)
        assert window._sync_state_label.cursor().shape() == Qt.CursorShape.PointingHandCursor
        assert tr("tip.sync_state_click") in window._sync_state_label.toolTip()

        window.eventFilter(window._sync_state_label, press)
        assert calls == ["preview"]

        # A converged state keeps the label inert.
        window._set_sync_state("in_sync")
        assert window._sync_state_label.cursor().shape() == Qt.CursorShape.ArrowCursor
        assert tr("tip.sync_state_click") not in window._sync_state_label.toolTip()

        window.eventFilter(window._sync_state_label, press)
        assert calls == ["preview"]

    def test_a_lone_device_has_nothing_to_compare(self, window):
        window._p2p_enabled = True

        window._on_peers(1, 1)

        assert window._sync_state_label.text() == tr("sync.state.no_devices")

    def test_the_client_reporting_no_device_sets_the_label(self, window):
        window._on_no_peers("no device")

        assert window._sync_state_label.text() == tr("sync.state.no_devices")

    def test_no_devices_survives_the_preview_it_closes(self, window):
        """``no_peers`` is followed by `preview_end`: the reason must not be lost."""
        from hsync_desktop.file_panel.models import FileTransfer, TransferStatus

        window._file_panel.table.add_transfer(
            FileTransfer(filepath="a.bin", direction="—", size=1, status=TransferStatus.LOCAL)
        )
        window._on_preview_started()
        window._on_no_peers("no device")

        window._on_preview_ended()

        assert window._sync_state_label.text() == tr("sync.state.no_devices")

    def test_a_joined_device_waits_for_its_inventory(self, window):
        """A preview that classifies nothing is not "in sync"."""
        from hsync_desktop.file_panel.models import FileTransfer, TransferStatus

        window._p2p_enabled = True
        window._file_panel.table.add_transfer(
            FileTransfer(filepath="a.bin", direction="—", size=1, status=TransferStatus.LOCAL)
        )
        window._on_peers(1, 1)
        window._on_peers(2, 2)

        assert window._sync_state_label.text() == tr("sync.state.checking")

        window._on_preview_started()
        window._on_preview_ended()

        assert window._sync_state_label.text() == tr("sync.state.checking")

    def test_a_connected_device_without_inventory_reads_waiting_inventory(self, window):
        """A device that has not published its inventory is "waiting", not "no device"."""
        window._on_status_pass_started()
        window._on_status_pass_ended({"outcome": "awaiting_inventory"})

        assert window._sync_state[0] == "waiting_inventory"
        assert window._sync_state_label.text() == tr("sync.state.waiting_inventory")

    def test_no_device_pending_reads_no_devices(self, window):
        window._on_status_pass_started()
        window._on_status_pass_ended({"outcome": "no_comparable_devices"})

        assert window._sync_state[0] == "no_devices"
        assert window._sync_state_label.text() == tr("sync.state.no_devices")

    def test_a_dropped_link_keeps_the_last_known_file_status(self, window):
        """Losing the link makes the comparison stale; it does not reset rows to Local."""
        from hsync_desktop.file_panel.models import FileTransfer, TransferStatus

        window._on_status("connected")
        window._file_panel.table.add_transfer(
            FileTransfer(filepath="a.bin", direction="—", size=4, status=TransferStatus.SYNCED)
        )

        window._on_status("disconnected")

        assert window._file_panel.table._transfers["a.bin"].status is TransferStatus.SYNCED
        assert window._sync_state[0] == "offline"
        assert window._sync_state_label.text() == tr("sync.state.offline")

    def test_a_running_comparison_reaches_the_file_panel(self, window):
        """The panel's empty state says "comparing", so the flag must follow."""
        assert window._file_panel.is_comparing is False

        window._begin_comparison()

        assert window._file_panel.is_comparing is True

        window._end_comparison()

        assert window._file_panel.is_comparing is False

    def test_a_connection_failure_says_the_link_is_down(self, window):
        """The client retries a comparison whose link dropped: the state must say
        so instead of reading "checking" while nothing can progress."""
        window._ever_connected = True
        window._begin_comparison()
        assert window._sync_state[0] == "checking"

        window._on_engine_error("Preview failed: the peer is unreachable", "connection")

        assert window._sync_state[0] == "offline"

        # The retry the client runs on its own must not flip the label back.
        window._begin_comparison()
        assert window._sync_state[0] == "offline"

        # A real link clears it, and the next comparison reads "checking" again.
        window._on_status("connected")

        assert window._link_down is False
        window._begin_comparison()
        assert window._sync_state[0] == "checking"

    def test_an_engine_error_without_a_connection_reason_keeps_the_state(self, window):
        window._ever_connected = True
        window._begin_comparison()

        window._on_engine_error("Upload rejected: quota exceeded", "permission")

        assert window._link_down is False
        assert window._sync_state[0] == "checking"

    def test_a_missing_share_is_reported_in_the_users_terms(self, window, tmp_path):
        """The client's sentence names the bucket; the window names the share."""
        settings = window._share_store._s
        settings.setValue("path/local", str(tmp_path / "barbara"))
        settings.setValue("sync/bucket", "barbara")
        window._share_store.sync_from_flat()

        window._on_engine_error(
            "Sync failed: Bucket 'barbara' does not exist on the server", "share_missing"
        )

        warnings = [w for w in window._problems.warnings if w.key == "share_missing"]
        assert warnings
        assert "barbara" in warnings[0].detail
        assert "bucket" not in warnings[0].detail.lower()

    def test_a_missing_share_notifies_once_per_episode(self, window, tmp_path, monkeypatch):
        """The preview and the sync both fail: one notification, not two."""
        settings = window._share_store._s
        settings.setValue("path/local", str(tmp_path / "barbara"))
        settings.setValue("sync/bucket", "barbara")
        window._share_store.sync_from_flat()
        notified: list[str] = []
        monkeypatch.setattr(
            window, "_notify_warning", lambda title, _text, **_kw: notified.append(title)
        )

        window._on_engine_error("Preview failed: Bucket 'barbara' does not exist", "share_missing")
        window._on_engine_error("Sync failed: Bucket 'barbara' does not exist", "share_missing")

        assert notified == [tr("notif.share_missing_title")]

    def test_a_connection_failure_never_claims_a_lost_link_it_never_had(self, window):
        """A one-shot that never linked reads "idle", not "connection lost"."""
        window._ever_connected = False

        window._on_engine_error("Preview failed: the peer is unreachable", "connection")

        assert window._sync_state[0] == "idle"

    def test_a_lost_link_clears_the_state(self, window):
        window._on_preview_started()

        window._on_status("disconnected")

        assert window._sync_state_label.text() == tr("sync.state.idle")

    def test_a_language_change_rerenders_the_state(self, window):
        import hsync_desktop.i18n as i18n
        from hsync_desktop.locales import de

        window._on_preview_started()
        previous = i18n.get_language()
        try:
            i18n.set_language("de")
            window._apply_translations()
            assert window._sync_state_label.text() == de.translations["sync.state.checking"]
        finally:
            i18n.set_language(previous)

    def test_a_serving_device_classification_is_rendered(self, window):
        """A primary node answers with the per-device rows of its pass."""
        window._p2p_enabled = True
        window._on_status("connected")

        window._on_status_pass_started()
        assert window._sync_state_label.text() == tr("sync.state.checking")
        window._on_device_status("A" * 21, 0, 0, 1)
        window._on_file_status("synced", "/share/a.bin", 4)
        window._on_status_pass_ended()

        assert window._sync_state_label.text() == tr("sync.state.in_sync")

    def test_a_completed_download_retires_a_plan_item(self, window):
        """The pending counts are live, not the plan snapshot frozen at the preview."""
        window._on_preview_started()
        window._preview_stats.to_download = 2
        window._preview_stats.to_upload = 1
        window._on_preview_ended()

        window._on_file_transferred("↓", "/share/a.bin", 10)

        expected = tr("sync.state.pending").replace("{download}", "1").replace("{upload}", "1")
        assert window._sync_state_label.text() == expected

    def test_completing_the_plan_reads_in_sync(self, window):
        window._on_preview_started()
        window._preview_stats.to_download = 1
        window._preview_stats.to_upload = 1
        window._on_preview_ended()

        window._on_file_transferred("↓", "/share/a.bin", 10)
        window._on_file_transferred("↑", "/share/b.bin", 10)

        assert window._sync_state_label.text() == tr("sync.state.in_sync")

    def test_a_deleted_file_keeps_the_counters(self, window):
        window._on_preview_started()
        window._preview_stats.to_download = 1
        window._on_preview_ended()

        window._on_file_transferred("✕", "/share/gone.bin", 0)

        expected = tr("sync.state.pending").replace("{download}", "1").replace("{upload}", "0")
        assert window._sync_state_label.text() == expected

    def test_pending_other_survives_the_counters_reaching_zero(self, window):
        window._on_preview_started()
        window._preview_stats.to_download = 1
        window._preview_stats.to_delete = 1
        window._on_preview_ended()

        window._on_file_transferred("↓", "/share/a.bin", 10)

        assert window._sync_state_label.text() == tr("sync.state.pending_other").replace(
            "{count}", "1"
        )

    def test_a_transfer_while_checking_settles_from_the_plan_rows(self, window):
        """A file actually moving proves the peer is reconciled, not "checking"."""
        from hsync_desktop.file_panel.models import FileTransfer, TransferStatus

        window._on_preview_started()  # a comparison that left no verdict
        window._file_panel.table.add_transfer(
            FileTransfer(filepath="x.bin", direction="↑", size=1, status=TransferStatus.TO_UPLOAD)
        )

        window._on_file_transferred("↑", "/share/done.bin", 1)

        expected = tr("sync.state.pending").replace("{download}", "0").replace("{upload}", "1")
        assert window._sync_state_label.text() == expected

    def test_a_transfer_while_checking_without_plan_rows_reads_in_sync(self, window):
        window._on_preview_started()

        window._on_file_transferred("↑", "/share/done.bin", 1)

        assert window._sync_state_label.text() == tr("sync.state.in_sync")


class TestDryRunSyncRetry:
    """The SYNC that ends the initial dry-run is retried until the link is up."""

    def test_nothing_to_sync_keeps_the_phase_armed(self, window, monkeypatch):
        """A SYNC written while the client served as master is not lost."""
        from unittest.mock import MagicMock

        sync = MagicMock()
        monkeypatch.setattr(window._engine, "sync", sync)
        window._is_dry_run_preview = True
        window._awaiting_preview_for_sync = True

        window._show_preview_summary()

        assert sync.call_count == 1
        assert window._is_dry_run_preview is True
        assert window._awaiting_preview_for_sync is True

        # The next preview of the same phase sends it again.
        window._show_preview_summary()
        assert sync.call_count == 2

        # A live link ends the phase: no further retry.
        window._on_status("connected")
        assert window._is_dry_run_preview is False
        assert window._awaiting_preview_for_sync is False
        window._show_preview_summary()
        assert sync.call_count == 2


class TestTrashMenuCount:
    """The Sync → Trash… item shows how many files the trash holds."""

    @staticmethod
    def _entries(count: int):
        from hsync_common.protocol.cli_report import TrashListRow

        return tuple(TrashListRow(entry_id=f"e{i}", path=f"f{i}.txt") for i in range(count))

    def test_it_shows_the_count_when_the_trash_has_files(self, window, qtbot, monkeypatch):
        from hsync_desktop.engine.cli import TrashListResult

        window._local_path = "/home/user/Documents"
        monkeypatch.setattr(
            "hsync_desktop.main_window.actions.list_trash",
            lambda *a, **k: TrashListResult(ok=True, entries=self._entries(3)),
        )

        window._menu_sync.aboutToShow.emit()

        qtbot.waitUntil(
            lambda: window._act_trash.text() == tr("menu.sync.trash_count").format(count=3)
        )

    def test_it_keeps_the_plain_label_when_the_trash_is_empty(self, window, qtbot, monkeypatch):
        from hsync_desktop.engine.cli import TrashListResult

        window._local_path = "/home/user/Documents"
        window._act_trash.setText(tr("menu.sync.trash_count").format(count=9))
        monkeypatch.setattr(
            "hsync_desktop.main_window.actions.list_trash",
            lambda *a, **k: TrashListResult(ok=True),
        )

        window._menu_sync.aboutToShow.emit()

        qtbot.waitUntil(lambda: window._act_trash.text() == tr("menu.sync.trash"))

    def test_no_folder_keeps_the_plain_label_without_a_listing(self, window, monkeypatch):
        window._local_path = ""
        window._act_trash.setText(tr("menu.sync.trash_count").format(count=9))
        calls: list[int] = []
        monkeypatch.setattr(
            "hsync_desktop.main_window.actions.list_trash",
            lambda *a, **k: calls.append(1),
        )

        window._menu_sync.aboutToShow.emit()

        assert window._act_trash.text() == tr("menu.sync.trash")
        assert calls == []


class TestMenuConventions:
    """The bar and the menus follow the desktop conventions."""

    @staticmethod
    def _bar_texts(window) -> list[str]:
        return [action.text() for action in window.menuBar().actions()]

    @staticmethod
    def _texts(menu) -> list[str]:
        return [action.text() for action in menu.actions() if not action.isSeparator()]

    def test_the_bar_reads_file_sync_settings_help(self, window):
        assert self._bar_texts(window) == [
            tr("menu.file"),
            tr("menu.sync"),
            tr("menu.settings"),
            tr("menu.help"),
        ]

    def test_quit_lives_in_the_file_menu(self, window):
        """A run menu must not be able to close the window."""
        assert tr("menu.sync.quit") in self._texts(window._menu_file)
        assert tr("menu.sync.quit") not in self._texts(window._menu_sync)

    def test_the_scoped_runs_live_with_the_run_controls(self, window):
        """Send/Receive now act on the selection but are one-shot runs."""
        sync_texts = self._texts(window._menu_sync)
        file_texts = self._texts(window._menu_file)
        assert tr("action.send_now") in sync_texts
        assert tr("action.receive_now") in sync_texts
        assert tr("action.send_now") not in file_texts
        assert tr("action.receive_now") not in file_texts

    def test_the_setup_wizard_is_help_not_a_top_level_command(self, window):
        """Onboarding is re-run from Help, like a Welcome page."""
        assert tr("menu.setup_wizard") not in self._bar_texts(window)
        assert tr("menu.setup_wizard") in self._texts(window._menu_help)

    def test_the_sync_menu_has_only_the_temporary_submenu(self, window):
        """The direction is configured in Settings → Sync, never in the menu."""
        assert [action.menu() for action in window._menu_sync.actions() if action.menu()] == [
            window._menu_temporary
        ]
        assert window._menu_temporary.title() == tr("temporary.menu.title")
        assert tr("settings.sync_direction") not in self._texts(window._menu_sync)
        assert tr("temporary.menu.create") not in self._texts(window._menu_file)

    def test_the_trash_sits_after_the_scoped_runs(self, window):
        """Recovery closes the menu; only commands that start work lead it."""
        sync_texts = self._texts(window._menu_sync)
        trash, send = (
            sync_texts.index(tr("menu.sync.trash")),
            sync_texts.index(tr("action.send_now")),
        )
        assert trash > send
        assert trash > sync_texts.index(tr("action.receive_now"))
        assert sync_texts.index(tr("menu.sync.preview")) + 1 != trash

    def test_the_file_menu_offers_new_share_first(self, window):
        """Creating a profile leads File, and needs no selected row."""
        assert window._menu_file.actions()[0] is window._act_file_new_share
        assert window._act_file_new_share.text() == tr("shares.menu.new")

        window._set_file_menu_enabled(False)

        assert window._act_file_new_share.isEnabled()

    def test_the_new_share_entry_runs_the_share_flow(self, window, monkeypatch):
        calls: list[int] = []
        monkeypatch.setattr(window, "_on_new_share", lambda: calls.append(1))

        window._act_file_new_share.trigger()

        assert calls == [1]

    def test_both_new_share_entries_are_equally_available(self, window, monkeypatch):
        """The File entry and the dropdown entry reach one flow, alike."""
        calls: list[int] = []
        monkeypatch.setattr(window, "_on_new_share", lambda: calls.append(1))

        window._set_file_menu_enabled(False)
        window._rebuild_shares_menu()
        dropdown = next(
            action
            for action in window._shares_menu.actions()
            if action.text() == tr("shares.menu.new")
        )

        assert dropdown.isEnabled() is window._act_file_new_share.isEnabled()
        dropdown.trigger()
        window._act_file_new_share.trigger()

        assert calls == [1, 1]

    def test_a_language_change_relabels_the_new_share_entry(self, window):
        window._act_file_new_share.setText("stale")

        window._apply_translations()

        assert window._act_file_new_share.text() == tr("shares.menu.new")


class TestFileMenuCopyPath:
    """The copy-path commands are in the File menu, with conventional keys."""

    def test_the_copy_actions_are_grouped_in_the_file_menu(self, window):
        texts = [a.text() for a in window._menu_file.actions() if not a.isSeparator()]

        assert texts.index(tr("menu.file.copy_to")) + 1 == texts.index(tr("menu.file.copy_path"))
        assert texts.index(tr("menu.file.copy_path")) + 1 == texts.index(
            tr("menu.file.copy_path_relative")
        )
        assert texts.index(tr("menu.file.copy_path_relative")) + 1 == texts.index(
            tr("menu.file.rename")
        )
        # "Open containing folder" follows Open; Quit closes the menu last.
        assert texts.index(tr("menu.file.open")) + 1 == texts.index(tr("menu.file.open_containing"))
        # The folder action that needs no selection reuses the path-bar wording,
        # so the same entry reads the same wherever it appears.
        assert texts.index(tr("menu.file.open_containing")) + 1 == texts.index(
            tr("ctx.open_folder")
        )
        assert texts.index(tr("menu.file.properties")) + 1 == texts.index(tr("menu.sync.quit"))
        assert texts[-1] == tr("menu.sync.quit")

    def test_the_shortcuts_follow_the_platform_conventions(self, window):

        assert window._act_file_copy_path.shortcut().toString() == "Ctrl+Shift+C"
        assert window._act_file_copy_path_relative.shortcut().isEmpty()
        assert window._act_file_copy_to.shortcut().toString() == "Ctrl+Alt+C"
        assert window._act_file_properties.shortcut().toString() == "Alt+Return"
        assert window._act_help_docs.shortcut().toString() == "F1"

        open_keys = {shortcut.toString() for shortcut in window._act_file_open.shortcuts()}
        assert open_keys == {"Return", "Ctrl+O"}
        assert window._act_file_open_with.shortcut().isEmpty()

        # Platform-native chords: Qt maps them to Cmd on macOS and keeps the
        # conventional Ctrl chord when the platform theme reports no binding.
        assert {s.toString() for s in window._act_settings.shortcuts()} == {"Ctrl+,"}
        assert {s.toString() for s in window._act_quit.shortcuts()} == {"Ctrl+Q"}

    def test_copy_path_writes_the_selected_row(self, window):
        import os

        from PySide6.QtGui import QGuiApplication

        from hsync_desktop.file_panel.models import FileTransfer, TransferStatus

        table = window._file_panel.table
        table.set_base_directory("/share")
        # A root-level file: a nested path would add a folder row above it.
        table.add_transfer(
            FileTransfer(filepath="report.bin", direction="—", size=1, status=TransferStatus.LOCAL)
        )
        # The selection model is the source of truth for the File menu now.
        table.selectRow(0)
        window._refresh_file_actions()

        assert window._act_file_copy_path.isEnabled()
        assert window._act_file_copy_path_relative.isEnabled()
        assert window._act_file_open_containing.isEnabled()

        window._menu_file_copy_path()
        assert QGuiApplication.clipboard().text() == os.path.normpath("/share/report.bin")

        window._menu_file_copy_path_relative()
        assert QGuiApplication.clipboard().text() == os.path.normpath("report.bin")


class TestDeferredVerdicts:
    """A comparison's verdicts reach the rows only when the pass ends.

    Applying them per event made a folder row flip ``synced`` → ``to sync`` →
    ``synced`` (with its Modified time jumping forward and back) for as long as
    the classification ran, because a folder aggregates its children and each
    per-file verdict re-aggregated it.
    """

    @staticmethod
    def _rows(window) -> dict:
        from hsync_desktop.file_panel.models import FileTransfer, TransferStatus

        window._local_path = "/share"
        table = window._file_panel.table
        table.set_base_directory("/share")
        table.add_transfer(
            FileTransfer(filepath="dir/a.bin", direction="—", size=4, status=TransferStatus.SYNCED)
        )
        return table._transfers

    def test_a_verdict_does_not_move_a_row_while_the_pass_runs(self, window):
        rows = self._rows(window)

        window._on_status_pass_started()
        window._on_file_status("to_upload", "/share/dir/a.bin", 4)

        from hsync_desktop.file_panel.models import TransferStatus

        assert rows["dir/a.bin"].status is TransferStatus.SYNCED

    def test_an_incomplete_pass_keeps_waiting_and_does_not_verify(self, window, monkeypatch):
        verified: list[bool] = []
        stamped: list[bool] = []
        monkeypatch.setattr(window._file_panel, "mark_verified", lambda: verified.append(True))
        monkeypatch.setattr(window, "_stamp_last_check", lambda: stamped.append(True))

        window._on_status_pass_started(
            {"comparison_id": "p1", "producer": "serving", "group_generation": 1}
        )
        window._on_status_pass_ended(
            {
                "comparison_id": "p1",
                "producer": "serving",
                "outcome": "awaiting_inventory",
                "missing_cids": ["C"],
            }
        )

        assert verified == []
        assert stamped == []
        assert window._sync_state[0] == "waiting_inventory"

    def test_the_end_of_the_pass_applies_the_buffered_verdict(self, window):
        rows = self._rows(window)

        window._on_status_pass_started()
        window._on_file_status("to_upload", "/share/dir/a.bin", 4)
        window._on_status_pass_ended()

        from hsync_desktop.file_panel.models import TransferStatus

        assert rows["dir/a.bin"].status is TransferStatus.TO_UPLOAD

    def test_one_row_update_per_path_the_last_verdict_wins(self, window):
        rows = self._rows(window)

        window._on_status_pass_started()
        window._on_file_status("to_upload", "/share/dir/a.bin", 4)
        window._on_file_status("synced", "/share/dir/a.bin", 4)

        assert window._pending_verdicts == {"dir/a.bin": ("synced", 4, -1, -1, 0)}

        window._on_status_pass_ended()
        from hsync_desktop.file_panel.models import TransferStatus

        assert rows["dir/a.bin"].status is TransferStatus.SYNCED

    def test_a_verdict_outside_a_pass_is_applied_at_once(self, window):
        rows = self._rows(window)

        window._on_file_status("to_upload", "/share/dir/a.bin", 4)

        from hsync_desktop.file_panel.models import TransferStatus

        assert rows["dir/a.bin"].status is TransferStatus.TO_UPLOAD
        assert window._pending_verdicts == {}

    def test_a_directory_verdict_is_buffered_with_the_mtime_read_at_flush(self, window, tmp_path):
        import os
        import time

        rows = self._rows(window)
        folder = tmp_path / "dir"
        folder.mkdir()
        (folder / "a.bin").write_bytes(b"1234")
        old = time.time() - 3600
        os.utime(folder, (old, old))
        window._local_path = str(tmp_path)

        from hsync_desktop.file_panel.models import TransferStatus
        from hsync_desktop.file_panel.transfer_table import FileTransferTable

        assert isinstance(window._file_panel.table, FileTransferTable)
        window._file_panel.update_file_status("dir/", "synced", size=0, mtime=old)

        window._on_status_pass_started()
        window._on_directory_status(str(folder), "to_upload")
        assert rows["dir/a.bin"].status is TransferStatus.SYNCED

        window._on_status_pass_ended()
        assert rows["dir/"].status is TransferStatus.TO_UPLOAD
        assert abs(rows["dir/"].mtime - old) < 2

    def test_the_buffer_is_dropped_with_the_process(self, window):
        self._rows(window)
        window._on_status_pass_started()
        window._on_file_status("to_upload", "/share/dir/a.bin", 4)

        window._on_process_finished(0, 0)

        assert window._pending_verdicts == {}
        assert window._comparison_in_flight is False


class TestBusyIndicator:
    """The comparison shows a glyph only while it really runs, and only if slow."""

    def test_checking_without_a_comparison_never_animates(self, window):
        """``checking`` also means "waiting for an answer"; that is not work."""
        window._on_status("connected")

        assert window._sync_state_label.text() == tr("sync.state.checking")
        assert window._sync_busy.is_animating is False

    def test_a_slow_comparison_shows_the_glyph(self, window):
        window._on_preview_started()

        assert window._sync_state_label.text() == tr("sync.state.checking")
        window._sync_busy._begin()
        assert window._sync_state_label.text()[-1] in SPINNER_FRAMES

    def test_the_end_of_the_comparison_drops_the_glyph(self, window):
        window._on_preview_started()
        window._sync_busy._begin()

        window._on_preview_ended()

        assert window._sync_state_label.text() == tr("sync.state.in_sync")
        assert window._sync_busy.is_animating is False

    def test_a_waiting_state_after_the_pass_does_not_keep_animating(self, window):
        """A pass that classified nothing leaves ``checking``; work is over."""
        from hsync_desktop.file_panel.models import FileTransfer, TransferStatus

        table = window._file_panel.table
        table.set_base_directory("/share")
        table.add_transfer(
            FileTransfer(filepath="a.bin", direction="—", size=1, status=TransferStatus.LOCAL)
        )

        window._on_preview_started()
        window._sync_busy._begin()
        window._on_preview_ended()

        assert window._sync_state_label.text() == tr("sync.state.checking")
        assert window._sync_busy.is_animating is False

    def test_a_process_end_stops_the_animation(self, window):
        window._on_preview_started()
        window._sync_busy._begin()

        window._on_process_finished(0, 0)

        assert window._sync_busy.is_animating is False

    def test_the_glyph_does_not_widen_the_window(self, window):
        """The busy glyph replaces the ellipsis, so the layout never grows."""
        window._on_preview_started()
        window._sync_state_label.adjustSize()
        plain = window._sync_state_label.sizeHint().width()

        window._sync_busy._begin()
        window._sync_state_label.adjustSize()

        # Same cell count as the ellipsis: the width may differ by the glyph's
        # advance, but the label (and the window) must never get wider.
        assert window._sync_state_label.sizeHint().width() <= plain


class TestScopedOpSurvivesAStartupNoDevice:
    """A scoped Send/Receive must not be aborted by a transient "alone so far".

    A device elects itself before discovery answers, so the roster reads ``1/1``
    at the start of a run. Treating that as the scoped op's outcome closed the op
    while its engine kept running: the user got a fake "no device found", the
    plan result then arrived down the non-scoped path, and the toolbar was left
    with Start and Stop both disabled.
    """

    @staticmethod
    def _arm(window, *, running: bool) -> None:
        window._p2p_enabled = True
        window._selection_sync_active = True
        window._selection_sync_phase = "run"
        window._pending_selection_sync = ("media", "upload-only")
        engine_cls = type(window._engine)
        original = engine_cls.is_running
        engine_cls.is_running = property(lambda self: running)
        # Restored by the caller-side fixture teardown assertion below.
        window._test_engine_is_running = (engine_cls, original)

    def _restore(self, window) -> None:
        engine_cls, original = window._test_engine_is_running
        engine_cls.is_running = original

    def test_a_running_scoped_op_stays_waiting(self, window):
        self._arm(window, running=True)
        try:
            window._on_peers(1, 1)

            assert window._selection_sync_active is True
            assert window._pending_selection_sync == ("media", "upload-only")
            assert window._sync_state[0] == "no_devices"
        finally:
            self._restore(window)

    def test_a_finished_run_progresses_to_its_own_outcome(self, window):
        self._arm(window, running=False)
        try:
            window._on_peers(1, 1)
            assert window._selection_sync_active is True

            # The op's own result (not the transient roster) finalizes it.
            assert window._finish_selection_sync("no_devices") is True
            assert window._selection_sync_active is False
            assert window._pending_selection_sync is None
        finally:
            self._restore(window)

    def test_the_stop_button_follows_a_running_engine(self, window):
        """A reset while the engine runs must leave Stop clickable, not both off."""
        engine_cls = type(window._engine)
        original = engine_cls.is_running
        engine_cls.is_running = property(lambda self: True)
        try:
            window._reset_ui_stopped()

            assert window._btn_stop.isEnabled()
            assert not window._btn_start.isEnabled()
        finally:
            engine_cls.is_running = original


class TestPerDeviceSyncState:
    """The bar reports the device furthest behind, never a set union."""

    def test_the_worst_device_sets_the_counts(self, window):
        window._on_status_pass_started()
        window._on_device_status("A" * 21, 0, 1, 4)
        window._on_device_status("B" * 21, 2, 4, 4)
        window._on_status_pass_ended()

        expected = tr("sync.state.pending").replace("{download}", "2").replace("{upload}", "4")
        assert window._sync_state_label.text() == expected

    def test_every_device_converged_reads_in_sync(self, window):
        window._on_status_pass_started()
        window._on_device_status("A" * 21, 0, 0, 4)
        window._on_device_status("B" * 21, 0, 0, 7)
        window._on_status_pass_ended()

        assert window._sync_state_label.text() == tr("sync.state.in_sync")

    def test_the_tooltip_names_every_device(self, window):
        window._on_status_pass_started()
        window._on_device_status("A" * 21, 0, 1, 4)
        window._on_device_status("B" * 21, 2, 0, 4)
        window._on_status_pass_ended()

        tooltip = window._sync_state_label.toolTip()
        assert tooltip.startswith(tr("tip.sync_state"))
        assert "A" * 8 in tooltip and "B" * 8 in tooltip
        assert "↓ 2" in tooltip and "↑ 1" in tooltip

    def test_the_waiting_state_names_the_inventory_gap(self, window):
        from hsync_desktop.i18n import tr as translate

        window._on_status_pass_started()
        window._on_status_pass_ended(
            {
                "outcome": "awaiting_inventory",
                "expected": 2,
                "published": 1,
                "missing_cids": ["B" * 21],
            },
        )

        assert window._sync_state[0] == "waiting_inventory"
        assert f"{translate('label.peers')} 1/2" in window._sync_state_label.toolTip()

    def test_a_partially_synced_row_states_its_coverage(self, window):
        """A file only some devices hold is not plain "Synced"."""
        from hsync_desktop.file_panel.models import TransferStatus

        table = window._file_panel.table
        table.set_connected(True)
        window._on_file_status("synced", "/share/a.bin", 4, holders=2, devices=3)

        row = table._transfers["/share/a.bin"]
        text, status = table.model()._row_status(row, None, False)
        assert status is TransferStatus.SYNCED
        assert text == f"{tr('detail.synced')} · 2/3"

    def test_a_fully_covered_row_stays_plain_synced(self, window):
        table = window._file_panel.table
        table.set_connected(True)
        window._on_file_status("synced", "/share/a.bin", 4, holders=3, devices=3)

        row = table._transfers["/share/a.bin"]
        text, _status = table.model()._row_status(row, None, False)
        assert text == tr("detail.synced")


class TestGroupPresenceRoster:
    """The authoritative p2p roster drives the device summary and tooltip.

    A three-device group must read "3/3", mark exactly the local row as "this
    device", and project each device's independent connection/activity/inventory
    axes into a readable state. This is the desktop half of the same
    ``group_presence`` event the client emits in the three-node black-box test.
    """

    @staticmethod
    def _device(
        cid: str,
        label: str,
        *,
        connection: str = "connected",
        activity: str = "unknown",
        inventory: str = "published",
        backlog: dict | None = None,
    ) -> dict:
        return {
            "cid": cid,
            "label": label,
            "role": "member",
            "connection": connection,
            "activity": activity,
            "inventory": inventory,
            "last_seen": 0.0,
            "backlog": backlog,
        }

    @staticmethod
    def _presence(authority: str, devices: list[dict]) -> dict:
        return {
            "authority_cid": authority,
            "authority_instance": "stint",
            "generation": 1,
            "revision": len(devices),
            "updated_at": 0.0,
            "devices": devices,
        }

    def test_three_devices_mark_only_the_local_row(self, window):
        authority, local = "A" * 21, "A" * 21
        devices = [
            self._device(authority, "alpha"),
            self._device("B" * 21, "bravo"),
            self._device("C" * 21, "charlie"),
        ]

        window._on_group_presence(self._presence(authority, devices), local)

        assert window._peers_label.text() == "3/3"
        tip = window._peers_label.toolTip()
        assert "alpha" in tip and "bravo" in tip and "charlie" in tip
        assert tip.count(tr("state.this_device")) == 1
        assert f"alpha ({tr('state.this_device')}, {tr('state.serving')})" in tip

    def test_the_axes_project_into_readable_states(self, window):
        devices = [
            self._device("A" * 21, "alpha"),
            self._device("B" * 21, "bravo", inventory="pending"),
            self._device("C" * 21, "charlie", activity="transferring"),
            self._device(
                "D" * 21,
                "delta",
                backlog={"pending_here": 0, "pending_there": 0, "held": 3},
            ),
        ]

        window._on_group_presence(self._presence("A" * 21, devices), "A" * 21)

        tip = window._peers_label.toolTip()
        assert f"bravo · {tr('state.indexing')}" in tip
        assert f"charlie · {tr('state.syncing')}" in tip
        assert f"delta · {tr('state.up_to_date')}" in tip

    def test_an_offline_device_stays_visible(self, window):
        devices = [
            self._device("A" * 21, "alpha"),
            self._device("B" * 21, "bravo", connection="offline"),
        ]

        window._on_group_presence(self._presence("A" * 21, devices), "A" * 21)

        assert window._peers_label.text() == "1/2"
        assert f"bravo · {tr('state.offline')}" in window._peers_label.toolTip()

    def test_the_engine_signal_marks_this_device(self, window):
        devices = [self._device("A" * 21, "alpha"), self._device("B" * 21, "bravo")]

        window._engine.group_presence.emit(self._presence("A" * 21, devices), "A" * 21)

        assert window._peers_label.text() == "2/2"
        assert f"alpha ({tr('state.this_device')}, {tr('state.serving')})" in (
            window._peers_label.toolTip()
        )

    def test_a_lone_device_has_nothing_to_compare(self, window):
        window._p2p_enabled = True
        devices = [self._device("A" * 21, "alpha")]

        window._on_group_presence(self._presence("A" * 21, devices), "A" * 21)

        assert window._peers_label.text() == "1/1"
        assert window._sync_state[0] == "no_devices"


class TestGroupPresenceHardening:
    """The roster scopes the group's verdict to the current serving stint.

    A group with more than two devices can re-elect a new serving device at any
    time, admit a device after the last comparison, or echo labels that collide.
    The desktop must not let a superseded pass verify the share, must show a
    device that has not published yet as a wait, and must keep the roster
    readable and safe.
    """

    _device = staticmethod(TestGroupPresenceRoster._device)

    @staticmethod
    def _presence(
        authority: str,
        devices: list[dict],
        *,
        instance: str = "stint-1",
        generation: int = 1,
    ) -> dict:
        return {
            "authority_cid": authority,
            "authority_instance": instance,
            "generation": generation,
            "revision": len(devices),
            "updated_at": 0.0,
            "devices": devices,
        }

    def test_a_pass_from_a_previous_stint_is_not_verified(self, window):
        window._on_group_presence(
            self._presence("A" * 21, [self._device("A" * 21, "alpha")]),
            "B" * 21,
        )
        # A pass opened under stint-1.
        window._on_status_pass_started({"comparison_id": "p1", "authority_instance": "stint-1"})
        # The roster moves to a new authority before the pass ends.
        window._on_group_presence(
            self._presence(
                "C" * 21,
                [self._device("A" * 21, "alpha"), self._device("C" * 21, "charlie")],
                instance="stint-2",
            ),
            "B" * 21,
        )

        window._on_device_status("A" * 21, 0, 0, 4, "p1")
        window._file_panel.mark_stale = lambda *_a, **_k: None
        verified: list[bool] = []
        window._file_panel.mark_verified = lambda: verified.append(True)
        window._on_status_pass_ended(
            {"outcome": "complete", "comparison_id": "p1", "authority_instance": "stint-1"}
        )

        # The superseded pass never verified the share; the bar is re-derived.
        assert verified == []
        assert window._sync_state[0] != "in_sync"

    def test_a_pass_from_the_current_stint_is_verified(self, window):
        window._on_group_presence(
            self._presence("A" * 21, [self._device("A" * 21, "alpha")]), "A" * 21
        )
        window._on_status_pass_started({"comparison_id": "p1", "authority_instance": "stint-1"})
        window._on_device_status("A" * 21, 0, 0, 4, "p1")
        verified: list[bool] = []
        window._file_panel.mark_verified = lambda: verified.append(True)

        window._on_status_pass_ended(
            {"outcome": "complete", "comparison_id": "p1", "authority_instance": "stint-1"}
        )

        assert verified == [True]
        assert window._sync_state[0] == "in_sync"

    def test_a_device_admitted_after_a_pass_moves_the_bar_off_in_sync(self, window):
        two = [self._device("A" * 21, "alpha"), self._device("B" * 21, "bravo")]
        window._on_group_presence(self._presence("A" * 21, two), "A" * 21)
        window._on_status_pass_started({"comparison_id": "p1", "authority_instance": "stint-1"})
        window._on_device_status("A" * 21, 0, 0, 4, "p1")
        window._on_device_status("B" * 21, 0, 0, 4, "p1")
        window._on_status_pass_ended({"outcome": "complete", "comparison_id": "p1"})
        assert window._sync_state[0] == "in_sync"

        two.append(self._device("C" * 21, "charlie", inventory="pending"))
        window._on_group_presence(self._presence("A" * 21, two, generation=2), "A" * 21)

        assert window._sync_state[0] == "waiting_inventory"
        assert window._device_stats == {}

    def test_a_stint_change_updates_the_membership_fingerprint(self, window):
        """A handoff must not look like a second membership change afterwards."""
        one = [self._device("A" * 21, "alpha")]
        two = [self._device("A" * 21, "alpha"), self._device("C" * 21, "charlie")]
        window._on_group_presence(self._presence("A" * 21, one, instance="stint-1"), "A" * 21)
        window._on_group_presence(self._presence("C" * 21, two, instance="stint-2"), "A" * 21)

        assert window._roster_fingerprint == frozenset({"A" * 21, "C" * 21})
        window._device_stats["A" * 21] = (0, 0, 1)
        # Same stint and membership, only a newer revision: no spurious reset.
        window._on_group_presence(self._presence("C" * 21, two, instance="stint-2"), "A" * 21)

        assert window._device_stats["A" * 21] == (0, 0, 1)

    def test_a_peer_reconnect_pending_is_a_wait_without_a_membership_change(self, window):
        devices = [self._device("A" * 21, "alpha"), self._device("B" * 21, "bravo")]
        window._on_group_presence(self._presence("A" * 21, devices), "A" * 21)
        window._on_status_pass_started({"comparison_id": "p1", "authority_instance": "stint-1"})
        window._on_device_status("A" * 21, 0, 0, 4, "p1")
        window._on_device_status("B" * 21, 0, 0, 4, "p1")
        window._on_status_pass_ended({"outcome": "complete", "comparison_id": "p1"})
        assert window._sync_state[0] == "in_sync"

        # Same members; B reconnects and goes back to publishing its inventory.
        devices[1] = self._device("B" * 21, "bravo", inventory="pending")
        window._on_group_presence(self._presence("A" * 21, devices, generation=2), "A" * 21)

        assert window._sync_state[0] == "waiting_inventory"

    def test_a_membership_change_does_not_abort_a_preview(self, window):
        window._on_preview_started({"comparison_id": "preview-1"})
        window._on_group_presence(
            self._presence(
                "A" * 21,
                [self._device("A" * 21, "alpha"), self._device("B" * 21, "bravo")],
            ),
            "A" * 21,
        )
        window._on_group_presence(
            self._presence(
                "A" * 21,
                [
                    self._device("A" * 21, "alpha"),
                    self._device("B" * 21, "bravo"),
                    self._device("C" * 21, "charlie"),
                ],
                generation=2,
            ),
            "A" * 21,
        )

        assert window._comparison_kind == "preview"
        assert window._comparison_in_flight is True

    def test_the_bar_tooltip_names_devices_and_marks_self_and_serving(self, window):
        devices = [
            self._device("A" * 21, "alpha"),
            self._device("B" * 21, "bravo"),
            self._device("C" * 21, "charlie"),
        ]
        window._on_group_presence(self._presence("A" * 21, devices), "B" * 21)
        window._on_status_pass_started({"comparison_id": "p1"})
        window._on_device_status("A" * 21, 0, 0, 4, "p1")
        window._on_device_status("B" * 21, 1, 0, 4, "p1")
        window._on_device_status("C" * 21, 0, 2, 4, "p1")
        window._on_status_pass_ended({"outcome": "complete", "comparison_id": "p1"})

        tooltip = window._sync_state_label.toolTip()
        assert f"alpha ({tr('state.serving')})" in tooltip
        assert f"bravo ({tr('state.this_device')})" in tooltip
        assert "charlie" in tooltip
        # Worst device (charlie: ↓0 ↑2) is listed first among the non-marks.
        assert tooltip.index("charlie") < tooltip.index("alpha")

    def test_duplicate_labels_are_disambiguated_with_a_cid_suffix(self, window):
        devices = [
            self._device("A" * 21, "nas"),
            self._device("B" * 21, "nas"),
        ]

        window._on_group_presence(self._presence("A" * 21, devices), "A" * 21)

        tip = window._peers_label.toolTip()
        assert f"nas · {'A' * 8}" in tip
        assert f"nas · {'B' * 8}" in tip

    def test_a_large_roster_is_capped_but_keeps_self_and_serving(self, window):
        from hsync_desktop.main_window.events import ROSTER_DISPLAY_CAP

        authority, local = "A" * 21, "Z" * 21
        devices = [self._device(authority, "serving")]
        devices += [self._device(f"{i:021d}", f"dev{i:03d}") for i in range(ROSTER_DISPLAY_CAP + 4)]
        devices += [self._device(local, "me")]

        window._on_group_presence(self._presence(authority, devices), local)

        tip = window._peers_label.toolTip()
        assert f"serving ({tr('state.serving')})" in tip
        assert f"me ({tr('state.this_device')})" in tip
        assert tr("roster.more").replace("{count}", str(len(devices) - ROSTER_DISPLAY_CAP)) in tip
        assert len(tip.splitlines()) == ROSTER_DISPLAY_CAP + 1

    def test_an_untrusted_label_renders_as_plain_text(self, window):
        devices = [self._device("A" * 21, "<b>x</b>\x07y")]

        window._on_group_presence(self._presence("A" * 21, devices), "A" * 21)

        tip = window._peers_label.toolTip()
        assert "<b>" not in tip and "</b>" not in tip
        assert "\x07" not in tip

    def test_a_stale_comparison_row_is_discarded(self, window):
        window._on_status_pass_started({"comparison_id": "p2"})

        window._on_device_status("A" * 21, 9, 9, 1, "p1")
        assert window._device_stats == {}

        window._on_device_status("A" * 21, 0, 1, 4, "p2")
        assert window._device_stats["A" * 21] == (0, 1, 4)


class TestPreviewActionWhileRunning:
    """The comparison answers the running engine, in both roles."""

    @staticmethod
    @contextmanager
    def _running_engine(window, preview=None):
        """A running engine, restored on exit so teardown cannot prompt.

        ``closeEvent`` asks for confirmation while the engine reports a running
        sync: a fake that outlives the test would block the widget teardown.
        """
        from unittest.mock import MagicMock, patch

        spy = preview or MagicMock()
        with (
            patch.object(window._engine, "preview", spy),
            patch.object(type(window._engine), "is_running", property(lambda self: True)),
        ):
            yield spy

    def test_the_action_is_available_in_both_run_states(self, window, tmp_path):
        """One action: a running sync cannot hide the plan behind a grey entry."""
        window._local_path = str(tmp_path)

        with self._running_engine(window):
            window._enter_running_ui()

            assert window._btn_preview_changes.isEnabled()
            assert window._act_preview_changes.isEnabled()

        window._reset_ui_stopped()

        # Stopped with a folder: still the way to see a plan.
        assert window._btn_preview_changes.isEnabled()
        assert window._act_preview_changes.isEnabled()

    def test_a_serving_device_refresh_asks_for_a_classification(self, window):
        window._p2p_enabled = True
        window._is_master = True
        window._connected = True
        window._awaiting_preview_for_sync = False

        with self._running_engine(window) as preview:
            window._compare_running_engine()

            assert preview.call_count == 1
            # No summary dialog: there is nothing for the serving device to pull.
            assert window._awaiting_preview_for_sync is False

    def test_a_secondary_refresh_arms_the_sync_confirmation(self, window):
        window._p2p_enabled = True
        window._is_master = False
        window._connected = True

        with self._running_engine(window) as preview:
            window._compare_running_engine()

            assert preview.call_count == 1
            assert window._awaiting_preview_for_sync is True

    def test_a_refresh_while_stopped_only_logs(self, window, monkeypatch):
        from unittest.mock import MagicMock

        preview = MagicMock()
        monkeypatch.setattr(window._engine, "preview", preview)

        window._compare_running_engine()

        assert preview.call_count == 0

    def test_a_click_without_a_link_explains_instead_of_failing(self, window):
        """A PREVIEW before the link exists can only fail, and its end marker
        would read as "everything in sync": answer the click instead."""
        window._connected = False
        window._awaiting_preview_for_sync = False

        with self._running_engine(window) as preview:
            window._compare_running_engine()

            assert preview.call_count == 0
            assert window._awaiting_preview_for_sync is False
            assert window._info_banner.isHidden() is False
            assert tr("tip.compare_waiting") in window._log_view.toPlainText()

    def test_a_comparison_in_flight_disables_the_action(self, window, tmp_path):
        """A click must not queue a second full scan behind the running one."""
        window._local_path = str(tmp_path)
        with self._running_engine(window):
            window._enter_running_ui()
            window._on_preview_started()

            assert not window._btn_preview_changes.isEnabled()
            assert not window._act_preview_changes.isEnabled()

            window._on_preview_ended()

            assert window._btn_preview_changes.isEnabled()
            assert window._act_preview_changes.isEnabled()

        window._reset_ui_stopped()

    def test_a_serving_pass_disables_and_re_enables_the_action(self, window, tmp_path):
        """The serving-side pair owns the same window as a requester preview."""
        window._local_path = str(tmp_path)
        with self._running_engine(window):
            window._enter_running_ui()
            window._on_status_pass_started()

            assert not window._btn_preview_changes.isEnabled()

            window._on_status_pass_ended()

            assert window._btn_preview_changes.isEnabled()

        window._reset_ui_stopped()

    def test_a_dead_engine_cannot_leave_the_action_disabled(self, window, tmp_path):
        window._local_path = str(tmp_path)
        with self._running_engine(window):
            window._enter_running_ui()
            window._on_preview_started()

        window._on_process_finished(0, "stopped")

        assert not window._comparison_in_flight
        assert window._btn_preview_changes.isEnabled()

    def test_the_tooltip_names_the_last_check(self, window):
        window._connected = True
        window._on_preview_started()
        window._on_preview_ended()

        assert window._sync_stamp.last_check_at > 0
        last = tr("tip.compare_last").split("{time}")[0]
        assert last in window._btn_preview_changes.toolTip()

    def test_a_failed_comparison_is_not_a_last_check(self, window):
        window._connected = True
        window._on_preview_started()
        window._on_engine_error("preview failed")

        window._on_preview_ended()

        assert window._sync_stamp.last_check_at == 0

    def test_a_lone_device_is_not_reported_as_in_sync(self, window):
        """Nothing was compared, so the result must not claim "everything in sync"."""
        window._preview_stats.reset()
        window._p2p_enabled = True
        window._on_peers(1, 1)

        window._show_preview_summary()

        assert window._info_banner_label.text() == tr("compare.no_devices")

    def test_a_failed_preview_opens_no_summary(self, window, monkeypatch):
        """The error already surfaced: a plan that was never computed is not offered."""
        calls: list[str] = []
        monkeypatch.setattr(window, "_show_preview_summary", lambda: calls.append("summary"))
        window._awaiting_preview_for_sync = True
        window._pending_initial_reconcile = True
        window._is_dry_run_preview = False

        window._on_preview_started()
        window._on_engine_error("preview failed")
        window._on_preview_ended()

        assert calls == []
        assert window._awaiting_preview_for_sync is False
        # A failed preview is not an answer: the catch-up is not burned.
        assert window._pending_initial_reconcile is True
        assert window._sync_stamp.last_check_at == 0

    def test_the_button_shows_its_label_and_an_explanatory_tooltip(self, window):
        """The action bar is readable without hovering; the tooltip still explains."""
        assert window._btn_preview_changes.text() == tr("menu.sync.preview")
        assert not window._btn_preview_changes.icon().isNull()
        # Idle: one sentence covers both engine states and names the shortcut.
        tooltip = window._btn_preview_changes.toolTip()
        assert tooltip == tr("tip.preview_changes")
        assert "F5" in tooltip

    def test_the_action_bar_buttons_show_the_menu_labels(self, window):
        """Button, menu and tray share one wording: no icon-only primary action."""
        assert window._btn_start.text() == tr("menu.sync.start")
        assert window._btn_stop.text() == tr("menu.sync.stop")
        assert window._btn_preview_changes.text() == tr("menu.sync.preview")
        assert window._btn_start.text() == window._act_start.text()
        assert window._btn_stop.text() == window._act_stop.text()
        assert window._btn_preview_changes.text() == window._act_preview_changes.text()

    def test_the_action_bar_labels_follow_a_language_change(self, window):
        """``_apply_translations`` re-labels the buttons, not just the menu."""
        window._btn_start.setText("stale")
        window._btn_stop.setText("stale")
        window._btn_preview_changes.setText("stale")

        window._apply_translations()

        assert window._btn_start.text() == tr("menu.sync.start")
        assert window._btn_stop.text() == tr("menu.sync.stop")
        assert window._btn_preview_changes.text() == tr("menu.sync.preview")

    def test_stop_has_a_shortcut_like_start(self, window):
        """Stop is reachable from the keyboard, with the desktop-tools chord."""
        assert window._act_stop.shortcut().toString() == "Ctrl+F2"

    def test_the_waiting_hint_stays_out_of_the_click_toast(self, window):
        """The pointer belongs to the tooltip: a toast must stay a short message."""
        window._connected = False

        with self._running_engine(window):
            window._compare_running_engine()

        assert window._info_banner_label.text() == tr("tip.compare_waiting")

    def test_the_tooltip_follows_the_state(self, window):
        """One wording, three consumers: stopped, waiting for a link, checking."""
        assert window._btn_preview_changes.toolTip() == tr("tip.preview_changes")

        with self._running_engine(window):
            window._connected = False
            window._update_preview_changes_tooltip()

            assert window._btn_preview_changes.toolTip() == tr("tip.compare_waiting")
            assert window._act_preview_changes.toolTip() == tr("tip.compare_waiting")

            window._on_preview_started()

            assert window._btn_preview_changes.toolTip() == tr("sync.state.checking")

            window._on_preview_ended()

        window._reset_ui_stopped()


class TestStoppingFeedback:
    """Stop asks first, then reports the stopping state at once (no frozen window)."""

    @staticmethod
    def _answer_confirm(monkeypatch, *, accept: bool) -> list[dict]:
        """Stand in for the Stop confirmation and record what it asked."""
        import hsync_desktop.main_window.start as start_mod

        seen: list[dict] = []

        def _confirm(*_args, **kwargs):
            seen.append(kwargs)
            return accept

        monkeypatch.setattr(start_mod, "confirm", _confirm)
        return seen

    @pytest.fixture(autouse=True)
    def _confirm_stop(self, monkeypatch):
        """Confirm by default: the tests that decline install their own answer."""
        self._answer_confirm(monkeypatch, accept=True)

    @pytest.fixture(autouse=True)
    def _tray(self, window):
        """Tray stub that keeps ``MainWindow.closeEvent`` on the minimise branch.

        These tests mark the engine running to reach the stopping state; without
        a tray, pytest-qt closing the window at teardown would take the quit path
        and block on its modal confirmation dialog.
        """

        class _Tray:
            def hide(self) -> None:
                pass

            def isVisible(self) -> bool:
                return True

            def set_window_visible(self, _visible: bool) -> None:
                pass

            def update_status(self, _status: str) -> None:
                pass

            def set_running(self, _running: bool) -> None:
                pass

            def set_stopping(self) -> None:
                pass

            def set_start_enabled(self, _enabled: bool) -> None:
                pass

            def set_preview_changes_enabled(self, _enabled: bool) -> None:
                pass

            def set_preview_changes_tooltip(self, _text: str) -> None:
                pass

            def set_open_folder_enabled(self, _enabled: bool) -> None:
                pass

        tray = _Tray()
        window._tray = tray  # type: ignore[assignment]
        return tray

    @staticmethod
    def _running(window, monkeypatch) -> list[int]:
        window._local_path = "/some/share"
        window._engine._running = True
        requested: list[int] = []
        monkeypatch.setattr(window._engine, "request_stop", lambda: requested.append(1))
        return requested

    def test_stop_shows_the_stopping_state_immediately(self, window, monkeypatch):
        requested = self._running(window, monkeypatch)

        window._on_stop()

        assert requested == [1]
        assert window._status_label.text() == tr("status.stopping")
        assert not window._btn_stop.isEnabled()
        assert not window._btn_start.isEnabled()
        assert not window._btn_preview_changes.isEnabled()
        assert not window._info_banner.isHidden()
        assert tr("status.stopping") in window._log_view.toPlainText()

    def test_stop_asks_before_interrupting_a_run(self, window, monkeypatch):
        requested = self._running(window, monkeypatch)
        seen = self._answer_confirm(monkeypatch, accept=True)

        window._on_stop()

        assert seen and seen[0]["title"] == tr("menu.sync.confirm_stop_title")
        assert seen[0]["text"] == tr("menu.sync.confirm_stop")
        assert requested == [1]
        assert window._status_label.text() == tr("status.stopping")

    def test_a_declined_stop_leaves_the_run_alone(self, window, monkeypatch):
        """``No`` changes nothing: the sync keeps running."""
        requested = self._running(window, monkeypatch)
        self._answer_confirm(monkeypatch, accept=False)

        window._on_stop()

        assert requested == []
        assert window._stop_requested is False
        assert window._user_stopped is False
        assert window._status_label.text() != tr("status.stopping")
        assert window._info_banner.isHidden()

    def test_a_second_stop_while_stopping_is_ignored(self, window, monkeypatch):
        requested = self._running(window, monkeypatch)

        window._on_stop()
        window._on_stop()

        assert requested == [1]

    def test_process_finished_leaves_the_stopping_state(self, window, monkeypatch):
        from PySide6.QtCore import QProcess

        self._running(window, monkeypatch)
        window._on_stop()
        window._engine._stopping = True

        # The engine reports the exit before the window slot runs.
        window._engine._on_finished(0, QProcess.ExitStatus.NormalExit)

        assert window._stop_requested is False
        assert window._status_label.text() == tr("status.disconnected")
        assert window._btn_start.isEnabled()
        assert window._info_banner.isHidden()  # the progress toast is run-scoped

    def test_stop_timeout_restores_the_ui_with_a_warning(self, window, monkeypatch):
        self._running(window, monkeypatch)
        window._on_stop()

        # The kill escalation produced no "finished": the engine declares it.
        window._engine._on_stop_safety_elapsed()

        assert window._stop_requested is False
        assert window._status_label.text() == tr("status.disconnected")
        assert window._btn_start.isEnabled()
        assert not window._btn_stop.isEnabled()
        assert not window._info_banner.isHidden()
        assert tr("notif.stop_timeout") in window._log_view.toPlainText()


class TestFileMenuMultiSelection:
    """The File menu follows the whole selection, not just the last row."""

    @staticmethod
    def _setup(window, *filepaths):
        from hsync_desktop.file_panel.models import FileTransfer, TransferStatus

        table = window._file_panel.table
        table.set_base_directory("/share")
        for filepath in filepaths:
            table.add_transfer(
                FileTransfer(
                    filepath=filepath,
                    direction="—",
                    size=1,
                    status=TransferStatus.LOCAL,
                )
            )
        return table

    @staticmethod
    def _select(table, *rows):
        from PySide6.QtCore import QItemSelectionModel

        flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
        for row in rows:
            table.selectionModel().select(table.model().index(row, 0), flags)

    def test_two_files_enable_multi_actions_and_disable_single_ones(self, window):
        table = self._setup(window, "a.bin", "b.bin")

        self._select(table, 0, 1)

        assert window._act_file_trash.isEnabled()
        assert window._act_file_copy_to.isEnabled()
        assert window._act_file_copy_path.isEnabled()
        assert window._act_file_send.isEnabled()
        assert window._act_file_receive.isEnabled()
        # Inherently single-target.
        assert not window._act_file_rename.isEnabled()
        assert not window._act_file_properties.isEnabled()
        assert not window._act_file_open.isEnabled()
        assert not window._act_file_open_with.isEnabled()

    def test_folders_from_different_subfolders_disable_send_receive(self, window):
        table = self._setup(window, "dir1/a.bin", "dir2/b.bin")

        self._select(table, 0, 1)

        assert window._act_file_trash.isEnabled()
        assert not window._act_file_send.isEnabled()
        assert not window._act_file_receive.isEnabled()

    def test_a_keep_policy_disables_the_trash_action(self, window, settings):
        """Deletions kept by this device: the action cannot remove anything."""
        settings.setValue("sync/deletion_policy", "keep")
        table = self._setup(window, "a.bin", "b.bin")

        self._select(table, 0, 1)

        assert not window._act_file_trash.isEnabled()
        window._refresh_deletion_badge()
        assert window._act_file_trash.toolTip() == tr("ctx.trash_inert")

    def test_an_empty_selection_disables_the_whole_menu(self, window):
        table = self._setup(window, "a.bin")

        table.clearSelection()

        assert not window._act_file_trash.isEnabled()
        assert not window._act_file_copy_path.isEnabled()
        assert not window._act_file_send.isEnabled()

    def test_copy_path_copies_every_selected_path(self, window):
        from PySide6.QtGui import QGuiApplication

        table = self._setup(window, "a.bin", "b.bin")
        self._select(table, 0, 1)

        window._menu_file_copy_path()

        assert set(QGuiApplication.clipboard().text().splitlines()) == {
            os.path.normpath("/share/a.bin"),
            os.path.normpath("/share/b.bin"),
        }


class TestStatusBarDuringTransfer:
    """The bar must not claim "no device" while files are actually moving.

    A p2p sync runs before the slave opens its WebSocket, so the serving side
    legitimately reports zero clients during the transfer. The link facts are
    therefore held back while bytes move and applied once the last row settles.
    """

    @staticmethod
    def _transferring(window, filepath="a.bin", status=None):
        from hsync_desktop.file_panel.models import FileTransfer, TransferStatus

        # ``_rel_path`` maps a client path against the window's local path, so the
        # failure test must use the same base the table is keyed by.
        window._local_path = "/share"
        table = window._file_panel.table
        table.set_base_directory("/share")
        table.add_transfer(
            FileTransfer(
                filepath=filepath,
                direction="↓",
                size=100,
                status=status or TransferStatus.DOWNLOADING,
            )
        )

    def test_waiting_does_not_replace_the_label_while_receiving(self, window):
        self._transferring(window)
        window._set_sync_state("pending", 1, 0, 0)
        window._peers_label.setText("2/2")

        window._on_status("waiting")

        assert window._peers_label.text() == "2/2"
        assert window._sync_state[0] == "pending"

    def test_a_lone_device_does_not_claim_no_device_while_receiving(self, window):
        self._transferring(window)
        window._p2p_enabled = True
        window._set_sync_state("pending", 1, 0, 0)

        window._on_peers(1, 1)

        assert window._sync_state[0] == "pending"

    def test_a_lost_link_is_applied_once_the_transfer_settles(self, window):
        self._transferring(window)
        window._p2p_enabled = True
        window._ever_connected = True
        window._set_sync_state("pending", 1, 0, 0)

        window._on_status("waiting")
        # The transfer completes: the row leaves the in-flight state first.
        window._file_panel.table._transfers["a.bin"].stop_transfer()
        window._note_transfer_progress("↓")

        # The held-back link fact lands now (the bar kept the transfer on screen
        # until here), but the loss itself is still inside its window: nothing is
        # announced before it expires.
        assert window._peers_label.text() == "–"
        assert window._sync_state[0] == "in_sync"

        window._on_link_loss_confirmed()

        assert window._sync_state[0] == "offline"

    def test_a_loss_confirmed_mid_transfer_is_applied_at_settlement(self, window):
        """The window can expire while bytes still move: the bar waits for them."""
        self._transferring(window)
        window._p2p_enabled = True
        window._ever_connected = True
        window._set_sync_state("pending", 1, 0, 0)

        window._on_status("waiting")
        window._on_link_loss_confirmed()

        # The transfer still owns the bar; the fact is applied when it settles.
        assert window._sync_state[0] == "pending"

        window._file_panel.table._transfers["a.bin"].stop_transfer()
        window._note_transfer_progress("↓")

        assert window._sync_state[0] == "offline"

    def test_a_lone_device_is_applied_once_the_transfer_settles(self, window):
        self._transferring(window)
        window._p2p_enabled = True
        window._set_sync_state("pending", 1, 0, 0)

        window._on_peers(1, 1)
        window._file_panel.table._transfers["a.bin"].stop_transfer()
        window._note_transfer_progress("↓")

        assert window._peers_label.text() == "1/1"
        assert window._sync_state[0] == "no_devices"

    def test_settlement_happens_when_no_plan_item_is_left(self, window):
        """The counts can already be exhausted; the last transfer still settles.

        Once the pending counts reach zero the state is ``in_sync`` and a later
        completion takes the "nothing to retire" path. Skipping the settlement
        there would leave the deferred link facts unapplied forever.
        """
        self._transferring(window)
        window._p2p_enabled = True
        window._ever_connected = True
        window._set_sync_state("in_sync")

        window._on_status("waiting")
        window._file_panel.table._transfers["a.bin"].stop_transfer()
        window._note_transfer_progress("↓")

        # The deferred fact was consumed here, so the loss is applied by the
        # confirmation, which finds no transfer in flight any more.
        assert window._peers_label.text() == "–"

        window._on_link_loss_confirmed()

        assert window._sync_state[0] == "offline"

    def test_a_failed_transfer_also_settles_the_link_facts(self, window):
        """A failure leaves the in-flight set exactly like a completion."""
        self._transferring(window)
        window._p2p_enabled = True
        window._ever_connected = True
        window._set_sync_state("pending", 1, 0, 0)

        window._on_status("waiting")
        window._on_transfer_failed("download", "/share/a.bin", "boom")

        assert window._peers_label.text() == "–"

        window._on_link_loss_confirmed()

        assert window._sync_state[0] == "offline"

    def test_a_planned_row_does_not_suppress_the_link_state(self, window):
        """A plan is not a transfer: the bar must stay honest during a preview."""
        from hsync_desktop.file_panel.models import TransferStatus

        self._transferring(window, status=TransferStatus.TO_DOWNLOAD)

        assert window._transfer_in_flight() is False

    def test_the_connection_lost_notice_still_fires_while_receiving(self, window, monkeypatch):
        fired: list[str] = []
        monkeypatch.setattr(window, "_notify_warning", lambda title, message: fired.append(title))
        self._transferring(window)
        window._ever_connected = True
        window._link_lost_notified = False

        window._on_status("waiting")

        # The bar keeps the transfer on screen; the announcement waits for the
        # window, not for the transfer.
        assert fired == []

        window._on_link_loss_confirmed()

        assert fired == [tr("notif.connection_lost")]


class TestSendReport:
    """An upload-only send says who really receives the file.

    A device that is itself upload-only ignores incoming files, so "sent" alone
    would claim a delivery that never happens on those devices.
    """

    def test_the_report_names_the_devices_that_ignore_the_files(self, window):
        messages: list[str] = []
        window._report_result = lambda message, **_kw: messages.append(message)

        window._surface_selection_outcome(
            "done", direction="upload-only", count=3, send_report=(2, 1)
        )

        assert messages
        assert "2" in messages[0] and "1" in messages[0]
        assert tr("sync.sel_sent_report_fmt").split("{")[0] in messages[0]

    def test_without_ignoring_devices_the_plain_sent_message_is_kept(self, window):
        messages: list[str] = []
        window._report_result = lambda message, **_kw: messages.append(message)

        window._surface_selection_outcome(
            "done", direction="upload-only", count=3, send_report=(3, 0)
        )

        assert messages == [tr("sync.sel_sent_fmt").replace("{count}", "3")]

    def test_a_receive_never_uses_the_send_report(self, window):
        messages: list[str] = []
        window._report_result = lambda message, **_kw: messages.append(message)

        window._surface_selection_outcome(
            "done", direction="download-only", count=2, send_report=(2, 1)
        )

        assert messages == [tr("sync.sel_received_fmt").replace("{count}", "2")]

    def test_the_counters_are_forwarded_from_the_engine_event(self, window):
        """The engine payload carries the two keys; the window must not lose them."""
        seen: list[tuple[int, int] | None] = []
        window._selection_sync_active = True
        window._selection_sync_phase = "run"
        window._pending_selection_sync = ("dir", "upload-only")
        window._finish_selection_sync = lambda outcome, *, applied=0, send_report=None: seen.append(
            send_report
        )

        window._on_sync_completed(
            {
                "uploaded": 2,
                "failed": 0,
                "send_accepted": 2,
                "send_ignored": 1,
            }
        )

        assert seen == [(2, 1)]

    def test_a_payload_without_the_keys_reports_nothing(self, window):
        seen: list[tuple[int, int] | None] = []
        window._selection_sync_active = True
        window._selection_sync_phase = "run"
        window._pending_selection_sync = ("dir", "upload-only")
        window._finish_selection_sync = lambda outcome, *, applied=0, send_report=None: seen.append(
            send_report
        )

        window._on_sync_completed({"uploaded": 1, "failed": 0})

        assert seen == [None]


class TestConnectionBadge:
    """The endpoint badge reflects the shared link state in both modes."""

    @staticmethod
    @contextmanager
    def _engine_running(monkeypatch):
        from hsync_desktop.engine import HsyncEngine

        # Scoped so teardown closes the window with the real (stopped) engine and
        # does not prompt to interrupt a run.
        with monkeypatch.context() as scope:
            scope.setattr(HsyncEngine, "is_running", property(lambda self: True))
            yield

    def _setup_server(self, window, settings, tmp_path) -> None:
        settings.setValue("p2p/enabled", False)
        settings.setValue("connection/server_url", "https://server.example.com:9753")
        window._local_path = str(tmp_path)
        window._update_path_display()

    def _setup_p2p(self, window, settings, tmp_path) -> None:
        settings.setValue("p2p/enabled", True)
        settings.setValue("p2p/group", "team")
        window._local_path = str(tmp_path)
        window._update_path_display()

    def test_connected_hides_the_badge(self, window, settings, tmp_path, monkeypatch):
        with self._engine_running(monkeypatch):
            self._setup_server(window, settings, tmp_path)

            window._link_status = "connected"
            window._render_connection_badge()

            assert window._conn_state == "healthy"
            assert window._remote_icon.toolTip() == tr("label.remote_server_tip")

    def test_a_connection_error_shows_the_mapped_reason(
        self, window, settings, tmp_path, monkeypatch
    ):
        with self._engine_running(monkeypatch):
            self._setup_server(window, settings, tmp_path)

            window._link_status = "waiting"
            window._on_engine_error("Sync failed: Connection refused", "connection", "refused")

            assert window._conn_state == "problem"
            assert window._conn_reason == tr("conn.reason.refused")
            assert tr("conn.reason.refused") in window._remote_icon.toolTip()

    def test_a_lost_link_after_connection_is_red(self, window, settings, tmp_path, monkeypatch):
        with self._engine_running(monkeypatch):
            self._setup_server(window, settings, tmp_path)

            window._ever_connected = True
            window._link_status = "waiting"
            window._render_connection_badge()

            assert window._conn_state == "lost"
            assert window._conn_reason == tr("conn.state.lost")

    def test_p2p_waiting_without_a_link_is_not_a_failure(
        self, window, settings, tmp_path, monkeypatch
    ):
        with self._engine_running(monkeypatch):
            self._setup_p2p(window, settings, tmp_path)

            window._ever_connected = False
            window._link_status = "waiting"
            window._render_connection_badge()

            assert window._conn_state == "connecting"

    def test_p2p_no_master_turns_the_badge_red(self, window, settings, tmp_path, monkeypatch):
        with self._engine_running(monkeypatch):
            self._setup_p2p(window, settings, tmp_path)

            window._ever_connected = False
            window._link_status = "waiting"
            window._problems.record_warning("master", "No master", "none")

            assert window._conn_state == "problem"
            assert window._conn_reason == tr("conn.p2p.no_master")

    def test_a_connected_link_wins_over_a_warning(self, window, settings, tmp_path, monkeypatch):
        with self._engine_running(monkeypatch):
            self._setup_p2p(window, settings, tmp_path)

            window._problems.record_warning("relay", "Relay", "down")
            window._link_status = "connected"
            window._render_connection_badge()

            assert window._conn_state == "healthy"

    def test_no_peers_sets_the_reason(self, window, settings, tmp_path, monkeypatch):
        with self._engine_running(monkeypatch):
            self._setup_p2p(window, settings, tmp_path)

            window._ever_connected = False
            window._link_status = "waiting"
            window._on_no_peers("none")

            assert window._conn_state == "problem"
            assert window._conn_reason == tr("conn.p2p.no_peers")

    def test_an_alert_replaces_the_mode_icon(self, window, settings, tmp_path, monkeypatch):
        """A red badge must not sit on top of the p2p/server mode icon."""
        with self._engine_running(monkeypatch):
            self._setup_server(window, settings, tmp_path)

            window._ever_connected = True
            window._link_status = "waiting"
            window._render_connection_badge()
            assert window._conn_state == "lost"
            assert window._conn_badge_replaces_icon is True

            window._on_engine_error("Sync failed", "connection", "refused")
            assert window._conn_state == "problem"
            assert window._conn_badge_replaces_icon is True

    def test_a_stopped_run_replaces_the_mode_icon(self, window, settings, tmp_path):
        """A stopped/finished run shows the grey badge alone, not over the mode icon."""
        settings.setValue("p2p/enabled", False)
        settings.setValue("connection/server_url", "https://server.example.com:9753")
        window._local_path = str(tmp_path)
        window._user_stopped = True
        window._update_path_display()

        assert window._conn_state == "stopped"
        assert window._conn_badge_replaces_icon is True

    def test_the_mode_icon_returns_after_a_stopped_run(
        self, window, settings, tmp_path, monkeypatch
    ):
        with self._engine_running(monkeypatch):
            self._setup_server(window, settings, tmp_path)

            window._user_stopped = True
            window._link_status = "stopping"
            window._render_connection_badge()
            assert window._conn_state == "stopped"
            assert window._conn_badge_replaces_icon is True

            window._user_stopped = False
            window._link_status = "connected"
            window._render_connection_badge()
            assert window._conn_state == "healthy"
            assert window._conn_badge_replaces_icon is False

    def test_the_mode_icon_returns_when_the_problem_clears(
        self, window, settings, tmp_path, monkeypatch
    ):
        with self._engine_running(monkeypatch):
            self._setup_server(window, settings, tmp_path)

            window._link_status = "waiting"
            window._on_engine_error("Sync failed", "connection", "refused")
            assert window._conn_badge_replaces_icon is True

            window._link_status = "connected"
            window._render_connection_badge()
            assert window._conn_state == "healthy"
            assert window._conn_badge_replaces_icon is False
            assert window._remote_icon.toolTip() == tr("label.remote_server_tip")

    def test_connecting_keeps_the_mode_icon(self, window, settings, tmp_path, monkeypatch):
        """Only warnings replace the mode icon; in-progress overlays a corner dot."""
        with self._engine_running(monkeypatch):
            self._setup_p2p(window, settings, tmp_path)

            window._ever_connected = False
            window._link_status = "waiting"
            window._render_connection_badge()
            assert window._conn_state == "connecting"
            assert window._conn_badge_replaces_icon is False

    def test_the_overlay_dot_is_smaller_and_out_of_the_way(self, qapp):
        """The in-progress dot annotates the icon; a warning replaces it fully."""
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QPixmap

        from hsync_desktop.icons import HEADER_ICON_PX
        from hsync_desktop.main_window.ui import UiBuildMixin

        def composed(state: str, replace: bool):
            base = QPixmap(HEADER_ICON_PX, HEADER_ICON_PX)
            base.fill(Qt.GlobalColor.transparent)
            return UiBuildMixin._compose_status_badge(
                base, state, 1.0, HEADER_ICON_PX, replace_base=replace
            ).toImage()

        def painted_columns(image) -> int:
            return sum(
                any(image.pixelColor(x, y).alpha() > 0 for y in range(image.height()))
                for x in range(image.width())
            )

        overlay = composed("connecting", replace=False)
        warning = composed("problem", replace=True)
        # The overlay dot is smaller than the warning glyph ...
        assert painted_columns(overlay) < painted_columns(warning)
        # ... and sits in the corner, leaving the top-left of the icon clear.
        assert overlay.pixelColor(0, 0).alpha() == 0

    def test_an_idle_app_shows_no_badge(self, window, settings, tmp_path):
        settings.setValue("p2p/enabled", False)
        settings.setValue("connection/server_url", "https://server.example.com:9753")
        window._local_path = str(tmp_path)
        window._update_path_display()

        # Never started: nothing to announce, the endpoint keeps its own tooltip.
        assert window._conn_state == "healthy"

    def test_a_user_stop_is_neutral(self, window, settings, tmp_path):
        settings.setValue("p2p/enabled", False)
        settings.setValue("connection/server_url", "https://server.example.com:9753")
        window._local_path = str(tmp_path)
        window._user_stopped = True
        window._update_path_display()

        assert window._conn_state == "stopped"
        assert window._conn_reason == tr("conn.state.stopped")


class TestStatusBarLevels:
    """The bar answers the two questions that matter; the rest lives in Details."""

    @staticmethod
    def _bar_names(window) -> list[str]:
        layout = window.findChild(QHBoxLayout, "bottomBarLayout")
        names = []
        for index in range(layout.count()):
            widget = layout.itemAt(index).widget()
            if widget is not None:
                names.append(widget.objectName())
        return names

    def test_the_bar_keeps_only_the_primary_indicators(self, window):
        names = self._bar_names(window)

        assert names[:2] == ["statusDot", "statusLabel"]
        assert names.index("simulationBadge") > names.index("statusLabel")
        assert "deletionBadge" in names
        assert "problemsBadge" in names
        assert names[-1] == "btnDetails"
        for moved in ("roleLabel", "groupLabel", "lblPeers", "sentLabel", "recvLabel"):
            assert moved not in names

    def test_the_sync_state_sits_next_to_the_connection_state(self, window):
        layout = window.findChild(QHBoxLayout, "bottomBarLayout")
        status_idx = layout.indexOf(window._status_label)
        assert layout.indexOf(window._sync_state_label) == status_idx + 1
        # A stretch separates the two answers from the badges on the right.
        assert layout.itemAt(status_idx + 2).spacerItem() is not None

    def test_the_diagnostics_are_children_of_the_details_card(self, window):
        for widget in (
            window._role_icon,
            window._role_label,
            window._group_label,
            window._share_size_label,
            window._lbl_peers,
            window._peers_label,
            window._lbl_sent,
            window._sent_label,
            window._lbl_recv,
            window._recv_label,
        ):
            assert window._details_widget.isAncestorOf(widget)

    def test_the_details_menu_hosts_the_card_and_the_bandwidth_action(self, window):
        actions = window._details_menu.actions()
        assert isinstance(actions[0], QWidgetAction)
        assert actions[0].defaultWidget() is window._details_widget
        assert window._act_bandwidth is actions[-1]
        assert window._act_bandwidth.text() == tr("bandwidth.title")
        assert window._btn_details.menu() is window._details_menu

    def test_the_card_hides_the_role_row_until_the_election(self, window):
        window._is_master = None
        window._role_known = False
        window._retranslate_role()
        window._refresh_details_card()
        assert window._details_form.isRowVisible(0) is False

        window._is_master = True
        window._role_known = True
        window._connected = True
        window._retranslate_role()
        window._refresh_details_card()
        assert window._details_form.isRowVisible(0) is True


class TestTransferPathIdentity:
    """A transfer event and its status must land on the same relative row."""

    def test_an_absolute_transfer_lands_on_the_relative_row(self, window, tmp_path):
        from hsync_desktop.file_panel.models import TransferStatus

        base = str(tmp_path)
        window._local_path = base
        window._engine.local_root = base
        # The comparison planned the row under its bucket-relative key.
        window._on_file_status("to_download", "dir/f.txt", 1)

        # The client reports the finished download with an absolute local path;
        # on Windows its separators/case need not match ``_local_path``.
        window._engine._handle_transfer(
            {"file": os.path.join(base, "dir", "f.txt"), "op": "download", "size": 1}
        )

        table = window._file_panel.table
        assert "dir/f.txt" in table._transfers
        assert table._transfers["dir/f.txt"].status is TransferStatus.SYNCED
        # No stray absolute-key row: that row would be reconciled as "deleted"
        # by the consistency pass and flash the deletion marker.
        assert os.path.join(base, "dir", "f.txt").replace("\\", "/") not in table._transfers


class TestRemoteDeletionVerdict:
    def test_a_remote_removal_feeds_the_remote_counter(self, window):
        window._on_file_status("to_delete_remote", "gone.bin", 12, synced_at=5)

        stats = window._preview_stats
        assert (stats.to_delete, stats.to_delete_remote, stats.delete_size) == (1, 1, 12)
        from hsync_desktop.file_panel.models import TransferStatus

        row = window._file_panel.table._transfers["gone.bin"]
        assert row.status is TransferStatus.TO_DELETE

    def test_the_confirmation_reports_the_scoped_run_direction(self, window, monkeypatch):
        from hsync_desktop.main_window import actions as actions_mod

        captured: dict = {}

        class _Stub:
            class DialogCode:
                Accepted = 1
                Rejected = 0

            def __init__(self, *args, **kwargs):
                captured.update(kwargs)

            def exec(self):
                return self.DialogCode.Rejected

        monkeypatch.setattr(actions_mod, "PreviewSummaryDialog", _Stub)
        window._selection_sync_active = True
        window._selection_sync_phase = "preview"
        window._pending_selection_sync = ("media", "upload-only")
        window._preview_stats.to_upload = 1

        window._show_preview_summary()

        # Not the persisted setting: this run is a one-shot Send.
        assert captured["direction"] == "upload-only"


class TestSettingsAppliedRefresh:
    """A change the Settings dialog stores is re-applied while it is still open.

    The dialog reports the area it wrote (`settings_applied`); the window must
    follow at once, because how the modal is closed no longer decides anything.
    """

    def test_a_stored_theme_change_reaches_the_application(self, window, settings, monkeypatch):
        import hsync_desktop.main_window.start as start_mod

        applied: list[str] = []
        monkeypatch.setattr(start_mod, "apply_theme", lambda app, theme: applied.append(theme))
        settings.setValue("appearance/theme", "dark")

        window._on_settings_applied("appearance")

        assert applied == ["dark"]

    def test_a_theme_change_keeps_the_settings_section_titles_bold(self, window, qtbot):
        """The font reset re-polishes, so the stylesheet bold on the sections stays.

        The dialog is a child of the window, so the window's font reset reaches
        it: clearing the fonts without re-polishing left every section title in
        the open Settings tabs at normal weight as soon as the theme changed.
        """
        dlg = SettingsDialog(window)
        qtbot.addWidget(dlg)
        dlg.show()
        QApplication.instance().processEvents()
        groups = dlg.findChildren(QGroupBox)
        assert groups

        window._on_settings_applied("appearance")

        for group in groups:
            assert group.font().weight() == QFont.Weight.Bold, group.title()

    def test_a_stored_log_panel_change_reaches_the_window(self, window, settings):
        settings.setValue("appearance/show_log", True)

        window._on_settings_applied("appearance")

        assert not window._log_pane.isHidden()

        settings.setValue("appearance/show_log", False)
        window._on_settings_applied("appearance")
        assert window._log_pane.isHidden()


class TestComparisonScoping:
    """Rows are attributed by comparison/plan id, never by the current mode."""

    def test_a_scoped_row_from_an_unknown_comparison_is_discarded(self, window):
        updates: list[tuple] = []
        window._file_panel.update_file_status = lambda *a, **k: updates.append((a, k))
        window._on_file_status("to_upload", "/share/x.bin", 3, comparison_id="ghost")
        assert updates == []

    def test_a_serving_pass_does_not_capture_a_preview(self, window):
        window._on_preview_started({"comparison_id": "p", "producer": "preview"})
        window._on_status_pass_started({"comparison_id": "s", "producer": "serving"})
        assert window._comparison_kind == "preview"
        assert window._comparison_id == "p"
        assert not window._comparison_in_flight or window._comparison_id == "p"

        verified: list[bool] = []
        window._file_panel.mark_verified = lambda: verified.append(True)
        window._on_preview_ended(
            {"comparison_id": "p", "producer": "preview", "outcome": "complete"}
        )
        assert verified == [True]

    def test_a_failed_start_intent_preview_stops_the_dry_run(self, window):
        stopped: list[bool] = []
        window._is_dry_run_preview = True
        window._selection_sync_active = False
        window._stop_preview_run = lambda: stopped.append(True)
        window._on_preview_started({"comparison_id": "p", "producer": "preview"})
        window._on_preview_ended({"comparison_id": "p", "producer": "preview", "outcome": "failed"})
        assert stopped == [True]

    def test_a_failed_preview_does_not_verify_or_clear_the_stale_banner(self, window):
        verified: list[bool] = []
        stamped: list[bool] = []
        window._file_panel.mark_verified = lambda: verified.append(True)
        window._stamp_last_check = lambda: stamped.append(True)
        window._on_preview_started({"comparison_id": "p", "producer": "preview"})
        window._on_preview_ended({"comparison_id": "p", "producer": "preview", "outcome": "failed"})
        assert verified == []
        assert stamped == []
        assert not window._comparison_in_flight

    def test_a_scoped_error_from_another_comparison_is_discarded(self, window):
        window._last_engine_error = ""
        window._on_preview_started({"comparison_id": "p", "producer": "preview"})
        window._on_engine_error("stale failure", "", "", "other")
        assert window._last_engine_error == ""
        window._on_engine_error("current failure", "", "", "p")
        assert window._last_engine_error == "current failure"
        assert window._comparison_errored is True

    def test_a_cancelled_pass_does_not_hide_a_down_link(self, window):
        window._link_down = True
        window._set_sync_state("offline")
        meta = {
            "comparison_id": "p",
            "producer": "serving",
            "group_generation": 1,
            "authority_instance": "stint",
        }
        window._on_status_pass_started(meta)
        window._on_status_pass_ended({**meta, "outcome": "cancelled"})
        assert window._sync_state[0] == "offline"

    def test_a_cancelled_pass_is_not_verified(self, window):
        verified: list[bool] = []
        window._file_panel.mark_verified = lambda: verified.append(True)
        meta = {
            "comparison_id": "p",
            "producer": "serving",
            "group_generation": 1,
            "authority_instance": "stint",
        }
        window._on_status_pass_started(meta)
        window._on_status_pass_ended({**meta, "outcome": "cancelled"})
        assert verified == []

    def test_a_generation_change_rejects_a_complete_pass(self, window):
        def device(cid: str) -> dict:
            return {
                "cid": cid,
                "label": cid,
                "role": "member",
                "connection": "connected",
                "activity": "idle",
                "inventory": "published",
            }

        window._on_group_presence(
            {
                "authority_cid": "A" * 21,
                "authority_instance": "stint",
                "generation": 1,
                "revision": 1,
                "devices": [device("A" * 21), device("B" * 21)],
            },
            "B" * 21,
        )
        window._on_status_pass_started(
            {
                "comparison_id": "p",
                "producer": "serving",
                "group_generation": 1,
                "authority_instance": "stint",
            }
        )
        window._on_group_presence(
            {
                "authority_cid": "A" * 21,
                "authority_instance": "stint",
                "generation": 2,
                "revision": 2,
                "devices": [device("A" * 21), device("B" * 21), device("C" * 21)],
            },
            "B" * 21,
        )
        verified: list[bool] = []
        window._file_panel.mark_verified = lambda: verified.append(True)
        window._on_status_pass_ended(
            {"comparison_id": "p", "producer": "serving", "outcome": "complete"}
        )
        assert verified == []


class TestActivityCleanup:
    def test_an_id_terminal_closes_untagged_delivery_echoes(self, window):
        window._on_file_progress("/share/f.bin", 50, 100, "upload", "A" * 21)
        assert any(
            entry.get("path") == "/share/f.bin" for entry in window._activity_entries.values()
        )

        window._on_file_transferred("↑", "/share/f.bin", 100, "attempt-1")

        assert not any(
            entry.get("path") == "/share/f.bin" for entry in window._activity_entries.values()
        )
        assert not window._transfer_samples
        assert not window._transfer_rates


class TestTypedGroupRoster:
    @staticmethod
    def _presence(instance: str = "stint") -> dict:
        def device(cid: str, label: str) -> dict:
            return {
                "cid": cid,
                "label": label,
                "role": "member",
                "connection": "connected",
                "activity": "idle",
                "inventory": "published",
            }

        return {
            "authority_cid": "A" * 21,
            "authority_instance": instance,
            "generation": 1,
            "revision": 1,
            "devices": [device("A" * 21, "alpha"), device("B" * 21, "bravo")],
        }

    def test_a_lost_link_keeps_the_last_known_roster_as_stale(self, window):
        window._on_group_presence(self._presence(), "B" * 21)
        assert window._peers_label.text() == "2/2"

        window._on_status("disconnected")

        assert window._peers_label.text() == "–"
        tooltip = window._peers_label.toolTip()
        assert tr("roster.stale_tip") in tooltip
        assert "alpha" in tooltip

    def test_a_snapshot_after_the_link_returns_is_current_again(self, window):
        window._p2p_enabled = True
        window._on_status("disconnected")
        assert tr("roster.unavailable_tip") in window._peers_label.toolTip()

        window._on_group_presence(self._presence(), "B" * 21)

        assert window._peers_label.text() == "2/2"
        assert tr("roster.stale_tip") not in window._peers_label.toolTip()
