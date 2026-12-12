# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Temporary-share dialogs, banner and main-window lock."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from hsync_common.ids import mint_cid
from PySide6.QtWidgets import QDialog, QLineEdit

from hsync_desktop.i18n import tr
from hsync_desktop.temporary_share.banner import TemporaryShareBanner
from hsync_desktop.temporary_share.dialog import InviteDialog
from hsync_desktop.temporary_share.invite import encode_invite
from hsync_desktop.temporary_share.model import TemporarySharePlan, TemporaryShareSession
from hsync_desktop.temporary_share.session import create_session_in_place
from hsync_desktop.temporary_share.wizard import (
    CreateTemporaryShareWizard,
    JoinTemporaryShareWizard,
)

PASSWORD = "correct horse battery staple"
FINGERPRINT = "a" * 64
CREATOR = mint_cid()


def _session(plan: TemporarySharePlan, tmp_path: Path) -> TemporaryShareSession:
    return TemporaryShareSession(
        session_id="deadbeef",
        plan=plan,
        share_name="hsync_" + "0123456789abcdef" * 2,
        folder=tmp_path / "folder",
        state_dir=tmp_path / "state",
        marker_path=tmp_path / "marker.json",
        creator_cid=CREATOR,
        creator_fingerprint=FINGERPRINT,
        created_at=1.0,
    )


class TestCreateWizard:
    def test_protected_default_produces_a_host_plan(self, qtbot, tmp_path):
        folder = tmp_path / "shared"
        folder.mkdir()
        wizard = CreateTemporaryShareWizard(initial_folder=folder)
        qtbot.addWidget(wizard)
        assert wizard._protect.isChecked()
        wizard._direction_cards["download-only"].set_selected(True)
        wizard._selection.set_folder(folder)
        wizard._password_edit.setText(PASSWORD)
        plan = wizard.build_plan()
        assert plan is not None
        assert plan.role == "host"
        assert plan.direction == "download-only"
        assert plan.password == PASSWORD
        assert plan.code is None
        assert plan.auto_end_after_sync is False

    def test_open_share_has_no_password(self, qtbot, tmp_path):
        wizard = CreateTemporaryShareWizard(initial_folder=tmp_path)
        qtbot.addWidget(wizard)
        wizard._protect.setChecked(False)
        assert wizard._password_edit.isEnabled() is False
        assert not wizard._open_warning.isHidden()
        wizard._confirm_open_share = lambda: True
        plan = wizard.build_plan()
        assert plan is not None and plan.password == "" and plan.code is None

    def test_weak_password_is_refused(self, qtbot, tmp_path):
        wizard = CreateTemporaryShareWizard(initial_folder=tmp_path)
        qtbot.addWidget(wizard)
        wizard._password_edit.setText("short")
        assert wizard.validate_page(2) is not None
        assert wizard.build_plan() is not None  # build is gated by navigation only

    def test_direction_cards_and_content_step(self, qtbot, tmp_path):
        wizard = CreateTemporaryShareWizard(initial_folder=tmp_path)
        qtbot.addWidget(wizard)
        assert set(wizard._direction_cards) == {"upload-only", "download-only", "bidirectional"}
        wizard._direction_cards["upload-only"].set_selected(True)
        assert not wizard._selection.files_radio.isHidden()
        assert wizard._selection.folder_label.text() == tr("temporary.select.share_folder")
        wizard._direction_cards["download-only"].set_selected(True)
        assert wizard._selection.files_radio.isHidden()

    def test_review_includes_auto_end_state(self, qtbot, tmp_path):
        wizard = CreateTemporaryShareWizard(initial_folder=tmp_path)
        qtbot.addWidget(wizard)
        wizard._auto_end.setChecked(True)
        wizard.on_page_shown(3)
        assert tr("temporary.summary.auto_end_on") in wizard._review.text()


class TestOptionalCode:
    def test_code_is_off_by_default(self, qtbot, tmp_path):
        wizard = CreateTemporaryShareWizard(initial_folder=tmp_path)
        qtbot.addWidget(wizard)
        assert wizard._code.isChecked() is False
        plan = wizard.build_plan()
        assert plan is not None and plan.code is None

    def test_code_is_generated_only_when_requested(self, qtbot, tmp_path):
        wizard = CreateTemporaryShareWizard(initial_folder=tmp_path)
        qtbot.addWidget(wizard)
        wizard._code.setChecked(True)
        plan = wizard.build_plan()
        assert plan is not None and plan.code and len(plan.code) == 5


class TestJoinWizard:
    def _host(self, tmp_path, direction="upload-only"):
        return _session(
            TemporarySharePlan(role="host", direction=direction, password=PASSWORD, code="12345"),
            tmp_path,
        )

    def test_a_valid_invite_reaches_content_and_review(self, qtbot, tmp_path):
        wizard = JoinTemporaryShareWizard(initial_folder=tmp_path)
        qtbot.addWidget(wizard)
        wizard._invite_text.setPlainText(encode_invite(self._host(tmp_path)))
        assert wizard.validate_page(0) is None
        wizard._show_page(1)
        folder = tmp_path / "received"
        folder.mkdir()
        wizard._join_selection.set_folder(folder)
        plan = wizard.build_plan()
        assert plan is not None
        assert plan.role == "joiner"
        assert plan.creator_cid == CREATOR
        assert plan.creator_fingerprint == FINGERPRINT
        assert plan.receive_folder == folder

    def test_invalid_text_shows_the_generic_error(self, qtbot):
        wizard = JoinTemporaryShareWizard()
        qtbot.addWidget(wizard)
        wizard._invite_text.setPlainText("nope")
        assert wizard.validate_page(0) == tr("temporary.join.error.generic")

    def test_join_sender_can_select_files(self, qtbot, tmp_path):
        wizard = JoinTemporaryShareWizard(initial_folder=tmp_path)
        qtbot.addWidget(wizard)
        wizard._invite_text.setPlainText(encode_invite(self._host(tmp_path, "download-only")))
        assert wizard.validate_page(0) is None
        wizard._show_page(1)
        assert not wizard._join_selection.files_radio.isHidden()
        wizard._join_selection.files_radio.setChecked(True)
        source = tmp_path / "send.txt"
        source.write_text("send")
        wizard._join_selection._sources = (source,)
        plan = wizard.build_plan()
        assert plan is not None and plan.selection_mode == "files"


class TestInviteDialog:
    def test_shows_the_copyable_invite(self, qtbot, tmp_path):
        host = _session(
            TemporarySharePlan(
                role="host", direction="bidirectional", password=PASSWORD, code="12345"
            ),
            tmp_path,
        )
        text = encode_invite(host)
        dialog = InviteDialog(text, "12345")
        qtbot.addWidget(dialog)
        assert dialog.invite_text() == text


class TestBanner:
    def test_renders_the_session_facts(self, qtbot):
        banner = TemporaryShareBanner()
        qtbot.addWidget(banner)
        banner.set_state(
            share_name="hsync_abc",
            direction_key="temporary.direction.send_only",
            participants=2,
            remaining="59:00",
            is_host=True,
            is_open=False,
        )
        assert "hsync_abc" not in banner._title.text()
        assert banner._title.text()
        assert "2" in banner._detail.text()
        assert not banner._invite_btn.isHidden()

    def test_open_host_still_offers_the_invite(self, qtbot):
        banner = TemporaryShareBanner()
        qtbot.addWidget(banner)
        banner.set_state(
            share_name="hsync_abc",
            direction_key="temporary.direction.receive_only",
            participants=0,
            remaining="",
            is_host=True,
            is_open=True,
        )
        assert not banner._invite_btn.isHidden()


class TestMainWindowLock:
    def test_the_temporary_menu_exists(self, window, monkeypatch):
        assert hasattr(window, "_act_temporary_create")
        monkeypatch.setattr(window, "_temporary_capability_problem", lambda: None)
        window._refresh_temporary_capability()
        assert window._act_temporary_create.isEnabled()
        assert not window._act_temporary_end.isEnabled()

    def test_an_older_client_disables_the_entry_points(self, window, monkeypatch):
        monkeypatch.setattr(
            window, "_temporary_capability_problem", lambda: "missing --temporary-host"
        )
        window._refresh_temporary_capability()
        assert not window._act_temporary_create.isEnabled()
        assert "missing" in window._act_temporary_create.toolTip()

    def test_an_active_session_locks_the_run_controls(self, window, tmp_path):
        session = _session(
            TemporarySharePlan(role="host", direction="download-only", password=PASSWORD),
            tmp_path,
        )
        window._temporary_session = session
        window._temporary_state = "running"
        window._apply_temporary_lock()
        assert not window._btn_start.isEnabled()
        assert window._btn_stop.isEnabled()
        assert not window._act_preview_changes.isEnabled()
        assert not window._act_settings.isEnabled()
        assert window._act_temporary_end.isEnabled()
        window._temporary_session = None

    def test_end_flow_keeps_files_and_unlocks(self, window, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        user_folder = home / "Shared"
        user_folder.mkdir()
        session = create_session_in_place(
            TemporarySharePlan(role="host", direction="download-only", password=PASSWORD),
            user_folder,
            creator_cid=CREATOR,
            creator_fingerprint=FINGERPRINT,
            home=home,
            cache_root=tmp_path / "cache",
        )
        window._temporary_session = session
        window._apply_temporary_lock()
        with (
            patch("hsync_desktop.main_window.temporary_share.cleanup_session") as cleanup,
            patch("hsync_desktop.main_window.temporary_share.EndShareDialog") as dialog_cls,
        ):
            dialog_cls.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog_cls.return_value.choice = "keep"
            window._on_temporary_end()
        cleanup.assert_called_once()
        assert "keep_folder" not in cleanup.call_args.kwargs
        assert window._temporary_session is None
        assert window._act_temporary_end.isEnabled() is False
        assert window._btn_start.isEnabled() or not window._local_path


class TestCreatorPinning:
    def _joiner(self, tmp_path):
        return _session(
            TemporarySharePlan(
                role="joiner",
                direction="download-only",
                password=PASSWORD,
                share_name="hsync_" + "0123456789abcdef" * 2,
            ),
            tmp_path,
        )

    def test_pins_the_invite_fingerprint_in_the_session_state(self, window, tmp_path):
        from unittest.mock import patch

        session = self._joiner(tmp_path)
        with patch("subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = "Pinned"
            run.return_value.stderr = ""
            assert window._pin_temporary_creator(session) is True
        args = run.call_args.args[0]
        assert args[1:4] == ["trust", "peer", "add"]
        assert args[args.index("--bucket") + 1] == session.share_name
        assert args[-2:] == [CREATOR, FINGERPRINT]
        assert run.call_args.kwargs["env"]["HSYNC_STATE_DIR"] == str(session.state_dir)

    def test_a_failed_pin_aborts_the_start(self, window, tmp_path):
        from unittest.mock import patch

        session = self._joiner(tmp_path)
        with patch("subprocess.run") as run:
            run.return_value.returncode = 1
            run.return_value.stdout = ""
            run.return_value.stderr = "bad fingerprint"
            assert window._pin_temporary_creator(session) is False


class TestClientExitedState:
    def test_an_unexpected_exit_enters_client_exited_and_enables_restart(self, window, tmp_path):
        session = _session(
            TemporarySharePlan(role="host", direction="download-only", password=PASSWORD),
            tmp_path,
        )
        window._temporary_session = session
        window._temporary_state = "running"
        window._temporary_ready = True
        window._on_temporary_process_finished(1, "crash")
        window._classify_temporary_exit()
        assert window._temporary_state == "client_exited"
        window._apply_temporary_lock()
        assert window._btn_start.isEnabled()
        assert window._btn_stop.isEnabled()
        window._temporary_session = None

    def test_start_restarts_the_same_session(self, window, tmp_path, monkeypatch):
        session = _session(
            TemporarySharePlan(role="host", direction="download-only", password=PASSWORD),
            tmp_path,
        )
        window._temporary_session = session
        window._temporary_state = "client_exited"
        calls = []
        monkeypatch.setattr(window, "_restart_temporary_session", lambda: calls.append(True))
        assert window._temporary_start_blocked() is True
        assert calls == [True]
        window._temporary_session = None


class TestCompletionEvidence:
    def _prepare(self, window, tmp_path):
        session = _session(
            TemporarySharePlan(role="host", direction="bidirectional", password=PASSWORD),
            tmp_path,
        )
        window._temporary_session = session
        window._temporary_state = "running"
        window._temporary_ready = True
        window._temporary_pass_complete = True
        window._link_down = False
        window._self_cid = "self"
        window._group_devices = {
            "self": {"connection": "connected"},
            "peer": {"connection": "connected", "inventory": "published"},
        }
        window._device_stats = {"peer": {}}
        window._share_total_bytes = 10
        window._serving_sync_state = lambda: ("in_sync", 0, 0, 0)
        window._group_roster = None
        window._temporary_last_counters = {"failed": 0, "downloaded": 1}
        window._temporary_prompted_cids.clear()

    def test_verified_convergence_prompts_once_for_a_new_cid(self, window, tmp_path, monkeypatch):
        from PySide6.QtWidgets import QMessageBox

        self._prepare(window, tmp_path)
        prompts = []
        monkeypatch.setattr(window, "_prompt_temporary_converged", lambda: prompts.append("prompt"))
        monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
        window._maybe_prompt_temporary_completion()
        assert prompts == ["prompt"]
        assert window._temporary_prompted_cids == {"peer"}
        window._maybe_prompt_temporary_completion()
        assert prompts == ["prompt"]
        window._temporary_session = None

    def test_empty_or_unknown_evidence_does_not_prompt(self, window, tmp_path, monkeypatch):
        self._prepare(window, tmp_path)
        prompts = []
        monkeypatch.setattr(window, "_prompt_temporary_converged", lambda: prompts.append("prompt"))
        window._temporary_pass_complete = False
        window._maybe_prompt_temporary_completion()
        window._temporary_pass_complete = True
        window._share_total_bytes = 0
        window._temporary_last_counters = {"failed": 0}
        window._maybe_prompt_temporary_completion()
        window._temporary_last_counters = {"failed": 0, "downloaded": 1}
        window._serving_sync_state = lambda: ("pending", 1, 0, 0)
        window._maybe_prompt_temporary_completion()
        assert prompts == []
        window._temporary_session = None


class TestReceivingRoleDrops:
    def test_a_receiving_role_forbids_drops_and_mutations(self, window, tmp_path):
        session = _session(
            TemporarySharePlan(
                role="joiner",
                direction="upload-only",
                password=PASSWORD,
                share_name="hsync_" + "0123456789abcdef" * 2,
            ),
            tmp_path,
        )
        # Joiner in a send-only share is download-only (a receiving role).
        assert session.engine_direction == "download-only"
        window._apply_temporary_file_policy(session)
        assert window._file_panel._temporary_drops_forbidden is True
        assert not window._file_panel._table._mutations_enabled
        window._temporary_session = None

    def test_a_sending_role_keeps_copy_drops(self, window, tmp_path):
        session = _session(
            TemporarySharePlan(role="host", direction="upload-only", password=PASSWORD),
            tmp_path,
        )
        window._apply_temporary_file_policy(session)
        assert window._file_panel._temporary_drops_forbidden is False
        assert not window._file_panel._table._mutations_enabled
        window._temporary_session = None


class TestCapabilityProbe:
    def test_probe_requires_every_option_and_the_event_schema(self, tmp_path):
        from hsync_desktop.temporary_share.capabilities import probe_temporary_capabilities

        script = tmp_path / "cap-client"
        script.write_text(
            "#!/usr/bin/env python3\n"
            "import json\n"
            "print(json.dumps({'app_version': '9.9.9', 'events_schema_version': 4, "
            "'cli_options': {'p2p': ['--temporary-host', '--temporary-creator-cid', "
            "'--never-master', '--no-delta', '--no-serve-peer-blocks', "
            "'--no-fetch-from-peers', '--p2p-passphrase-fd', '--events-json-fd', "
            "'--sync-direction', '--deletion-policy', '--allow-deletions', "
            "'--allow-unauthenticated-p2p', '--allow-unauthenticated-writes']}}))\n"
        )
        script.chmod(0o755)
        assert probe_temporary_capabilities(str(script)).supported is True

        too_old = tmp_path / "old-client"
        too_old.write_text(
            "#!/usr/bin/env python3\n"
            "import json\n"
            "print(json.dumps({'app_version': '1.0', 'events_schema_version': 3, "
            "'cli_options': {'p2p': ['--temporary-host']}}))\n"
        )
        too_old.chmod(0o755)
        result = probe_temporary_capabilities(str(too_old))
        assert result.supported is False
        assert result.reason == "missing_option"

    def test_a_missing_binary_is_never_permissive(self):
        from hsync_desktop.temporary_share.capabilities import probe_temporary_capabilities

        assert probe_temporary_capabilities("/does/not/exist").supported is False


class TestWizardEntry:
    def test_the_temporary_card_is_disabled_with_a_reason(self, qtbot):
        from hsync_desktop.wizard.dialog import SetupWizard

        wizard = SetupWizard(temporary_enabled=False, temporary_reason="old client")
        qtbot.addWidget(wizard)
        assert not wizard.mode_page._temporary.isEnabled()
        assert "old client" in wizard.mode_page._temporary.toolTip()

    def test_the_card_closes_the_wizard_without_saving(self, qtbot):
        from hsync_desktop.wizard.dialog import SetupWizard

        wizard = SetupWizard(temporary_enabled=True)
        qtbot.addWidget(wizard)
        wizard.mode_page.temporary_requested.emit()
        assert wizard.temporary_requested is True
        assert wizard.result() == QDialog.DialogCode.Rejected


class TestQuitGuard:
    def _session(self, tmp_path):
        return _session(
            TemporarySharePlan(role="host", direction="download-only", password=PASSWORD),
            tmp_path,
        )

    def test_cancel_keeps_the_session(self, window, tmp_path, monkeypatch):
        from PySide6.QtWidgets import QDialog

        window._temporary_session = self._session(tmp_path)
        window._temporary_state = "running"
        monkeypatch.setattr(
            "hsync_desktop.main_window.temporary_share.EndShareDialog.exec",
            lambda self: QDialog.DialogCode.Rejected,
        )
        assert window._temporary_prepare_quit() is False
        assert window._temporary_session is not None
        window._temporary_session = None

    def test_keep_stops_without_deleting(self, window, tmp_path, monkeypatch):
        from PySide6.QtWidgets import QDialog

        window._temporary_session = self._session(tmp_path)
        window._temporary_state = "running"
        monkeypatch.setattr(window, "_stop_temporary_engine", lambda: None)
        monkeypatch.setattr(
            "hsync_desktop.main_window.temporary_share.EndShareDialog.exec",
            lambda self: QDialog.DialogCode.Accepted,
        )
        monkeypatch.setattr(
            "hsync_desktop.main_window.temporary_share.EndShareDialog.__init__",
            lambda self, *a, **k: _fake_end_init(self, "keep"),
        )
        calls = []
        monkeypatch.setattr(
            "hsync_desktop.main_window.temporary_share.cleanup_session",
            lambda *a, **k: calls.append(k),
        )
        assert window._temporary_prepare_quit() is True
        assert calls == [{}]
        assert window._temporary_session is None


def _fake_end_init(self, choice):
    from PySide6.QtWidgets import QDialog

    QDialog.__init__(self)
    self.choice = choice


class TestPersistentFolderConfirmation:
    def test_reusing_a_saved_share_root_requires_confirmation(self, window, tmp_path, monkeypatch):
        from PySide6.QtWidgets import QMessageBox

        folder = tmp_path / "persistent"
        folder.mkdir()
        plan = TemporarySharePlan(
            role="host",
            direction="bidirectional",
            password=PASSWORD,
            selection_mode="folder",
            receive_folder=folder,
        )
        monkeypatch.setattr(window, "_persistent_roots", lambda: [folder])
        monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Yes)
        assert window._confirm_temporary_folder(plan) is True
        monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.No)
        assert window._confirm_temporary_folder(plan) is False

    def test_file_snapshot_cannot_overlap_a_persistent_root(self, window, tmp_path, monkeypatch):
        from PySide6.QtWidgets import QMessageBox

        home = Path.home()
        monkeypatch.setattr(window, "_persistent_roots", lambda: [home])
        monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: None)
        plan = TemporarySharePlan(
            role="host",
            direction="upload-only",
            password=PASSWORD,
            selection_mode="files",
            source_paths=(tmp_path / "a.txt",),
        )
        assert window._confirm_temporary_folder(plan) is False


class TestAutoEnd:
    def test_auto_end_uses_verified_completion_without_prompt(self, window, tmp_path, monkeypatch):
        from dataclasses import replace

        TestCompletionEvidence()._prepare(window, tmp_path)
        session = window._temporary_session
        assert session is not None
        window._temporary_session = replace(
            session, plan=replace(session.plan, auto_end_after_sync=True)
        )
        calls = []
        monkeypatch.setattr(
            window,
            "_end_temporary_session",
            lambda *, after_sync=False: calls.append(after_sync),
        )
        monkeypatch.setattr(window, "_prompt_temporary_converged", lambda: calls.append("prompt"))
        window._maybe_prompt_temporary_completion()
        assert calls == [True]
        window._temporary_session = None

    def test_auto_end_is_off_by_default(self, qtbot, tmp_path):
        wizard = CreateTemporaryShareWizard(initial_folder=tmp_path)
        qtbot.addWidget(wizard)
        assert wizard._auto_end.isChecked() is False
        assert wizard.build_plan() is not None
        assert wizard.build_plan().auto_end_after_sync is False


class TestWizardControls:
    def test_uses_settings_controls_and_direction_cards(self, qtbot, tmp_path):
        from hsync_desktop.widgets.toggle_switch import ToggleSwitch

        wizard = CreateTemporaryShareWizard(initial_folder=tmp_path)
        qtbot.addWidget(wizard)
        assert isinstance(wizard._protect, ToggleSwitch)
        assert isinstance(wizard._code, ToggleSwitch)
        assert isinstance(wizard._auto_end, ToggleSwitch)
        assert set(wizard._direction_cards) == {
            "upload-only",
            "download-only",
            "bidirectional",
        }
        assert not hasattr(wizard, "_show")

    def test_password_reveal_is_the_inline_action(self, qtbot, tmp_path):
        wizard = CreateTemporaryShareWizard(initial_folder=tmp_path)
        qtbot.addWidget(wizard)
        assert wizard._password_edit.echoMode() == QLineEdit.EchoMode.Password
        wizard._reveal_action.setChecked(True)
        assert wizard._password_edit.echoMode() == QLineEdit.EchoMode.Normal


class TestTemporaryMenuPlacement:
    def test_actions_are_in_the_sync_submenu_before_trash(self, window):
        assert window._act_temporary_create in window._menu_temporary.actions()
        assert window._menu_temporary in [a.menu() for a in window._menu_sync.actions()]
        actions = window._menu_sync.actions()
        temp_index = next(
            i for i, action in enumerate(actions) if action.menu() is window._menu_temporary
        )
        trash_index = next(i for i, action in enumerate(actions) if action is window._act_trash)
        assert temp_index < trash_index
        assert window._act_temporary_create not in window._menu_file.actions()

    def test_capability_failure_survives_menu_refresh(self, window, monkeypatch):
        monkeypatch.setattr(
            window, "_temporary_capability_problem", lambda: "missing --temporary-host"
        )
        window._refresh_temporary_capability()
        window._update_menu_state()
        assert not window._act_temporary_create.isEnabled()
        assert not window._act_temporary_join.isEnabled()


class TestLockRestoration:
    def test_help_wizard_and_settings_return_after_the_session(self, window, tmp_path):
        session = _session(
            TemporarySharePlan(role="host", direction="download-only", password=PASSWORD),
            tmp_path,
        )
        window._temporary_session = session
        window._temporary_state = "running"
        window._apply_temporary_lock()
        assert not window._act_setup_wizard.isEnabled()
        assert not window._act_settings.isEnabled()

        window._temporary_session = None
        window._temporary_state = "idle"
        window._apply_temporary_lock()
        assert window._act_setup_wizard.isEnabled()
        assert window._act_settings.isEnabled()
        assert window._act_start.isVisible()

    def test_back_is_hidden_on_the_first_page(self, qtbot, tmp_path):
        wizard = CreateTemporaryShareWizard(initial_folder=tmp_path)
        qtbot.addWidget(wizard)
        assert wizard._back.isHidden()
        wizard._show_page(1)
        assert not wizard._back.isHidden()

    def test_only_the_chosen_selector_is_visible(self, qtbot, tmp_path):
        wizard = CreateTemporaryShareWizard(initial_folder=tmp_path)
        qtbot.addWidget(wizard)
        wizard._direction_cards["upload-only"].set_selected(True)
        wizard._selection.files_radio.setChecked(True)
        assert wizard._selection.folder_edit.isHidden()
        assert not wizard._selection.files_button.isHidden()
        wizard._selection.folder_radio.setChecked(True)
        assert not wizard._selection.folder_edit.isHidden()
        assert wizard._selection.files_button.isHidden()
