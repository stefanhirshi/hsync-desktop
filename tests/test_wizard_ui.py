# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Setup wizard UI tests (navigation, validation, apply, resume)."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QLabel

import hsync_desktop.wizard.apply as apply_mod
from hsync_desktop.i18n import tr
from hsync_desktop.wizard.dialog import SetupWizard
from hsync_desktop.wizard.model import WizardDraft, WizardMode, save_draft
from hsync_desktop.wizard.validation import STEP_REVIEW


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


@pytest.fixture(autouse=True)
def fake_autostart(monkeypatch):
    class _Autostart:
        @staticmethod
        def is_supported() -> bool:
            return True

        @staticmethod
        def set_enabled(_value: bool) -> None:
            pass

    monkeypatch.setattr(apply_mod, "autostart", _Autostart)


@pytest.fixture
def wizard(qtbot, settings):
    dlg = SetupWizard(settings=settings)
    qtbot.addWidget(dlg)
    yield dlg
    dlg.close()


def _select_backup(wizard):
    wizard.mode_page._cards[WizardMode.BACKUP].set_selected(True)


class TestFirstRun:
    def test_opens_at_purpose(self, wizard):
        assert wizard._step == 0
        assert wizard._draft.mode is None

    def test_inferred_mode_preselects(self, qtbot, settings, tmp_path):
        settings.setValue("path/local", str(tmp_path))
        settings.setValue("p2p/enabled", False)
        settings.setValue("sync/direction", "upload-only")
        dlg = SetupWizard(settings=settings)
        qtbot.addWidget(dlg)
        assert dlg._draft.mode == WizardMode.BACKUP
        dlg.close()


class TestNavigation:
    def test_purpose_requires_a_mode(self, wizard):
        wizard._on_primary()
        assert wizard._step == 0
        assert not wizard._general_error.isHidden()

    def test_folder_step_blocks_on_missing(self, wizard):
        _select_backup(wizard)
        wizard._on_primary()  # -> folder
        assert wizard._step == 1
        wizard._on_primary()  # empty folder -> blocked
        assert wizard._step == 1

    def test_back_returns_to_purpose(self, wizard):
        _select_backup(wizard)
        wizard._on_primary()
        wizard._on_back()
        assert wizard._step == 0


class TestBackupFlow:
    def test_full_flow_applies(self, wizard, settings, tmp_path):
        _select_backup(wizard)
        wizard._on_primary()  # -> folder
        wizard.folder_page.path.setText(str(tmp_path))
        wizard._on_primary()  # -> connection
        assert wizard._step == 2
        wizard.connection_page.server_url.setText("host.example.com")
        wizard.connection_page.api_key.setText("api-secret")
        wizard.connection_page.bucket.setText("data")
        wizard._on_primary()  # -> review
        assert wizard._step == STEP_REVIEW
        wizard._on_primary()  # finish
        assert wizard.applied is True
        assert wizard._stack.currentIndex() == 4  # success
        assert settings.value("p2p/enabled", True, bool) is False
        assert settings.value("connection/server_url") == "https://host.example.com:9753"
        assert settings.value("path/local") == str(tmp_path)

    def test_dashboard_closes(self, wizard, tmp_path):
        _select_backup(wizard)
        wizard._on_primary()
        wizard.folder_page.path.setText(str(tmp_path))
        wizard._on_primary()
        wizard.connection_page.server_url.setText("host")
        wizard.connection_page.api_key.setText("k")
        wizard.connection_page.bucket.setText("data")
        wizard._on_primary()
        wizard._on_primary()  # finish
        wizard.success_page.dashboard_requested.emit()
        assert wizard.result() == SetupWizard.DialogCode.Accepted
        assert wizard.start_requested is False


class TestLanFlow:
    def test_group_and_password_defaults(self, wizard, tmp_path):
        wizard.mode_page._cards[WizardMode.LAN_SYNC].set_selected(True)
        wizard._on_primary()
        wizard.folder_page.path.setText(str(tmp_path))
        wizard._on_primary()
        assert wizard._draft.p2p_group
        assert wizard._draft.p2p_key
        assert wizard._draft.direction == "bidirectional"


class TestResume:
    def test_resumes_from_draft(self, qtbot, settings):
        save_draft(settings, WizardDraft(mode=WizardMode.LAN_SYNC, local_path="/data"), step=2)
        dlg = SetupWizard(settings=settings)
        qtbot.addWidget(dlg)
        assert dlg._step == 2
        dlg.close()


class TestFooter:
    def test_later_only_before_the_app_is_configured(self, qtbot, settings):
        first_run = SetupWizard(settings=settings)
        qtbot.addWidget(first_run)
        assert not first_run._later.isHidden()
        first_run.close()

        settings.setValue("path/local", "/data")
        configured = SetupWizard(settings=settings)
        qtbot.addWidget(configured)
        assert configured._later.isHidden()
        configured.close()

    def test_skip_button_is_short_and_explains_itself(self, wizard):
        wizard._set_step(2)
        assert not wizard._skip_defaults.isHidden()
        assert wizard._skip_defaults.text() == tr("wizard.action.skip_defaults")
        assert wizard._skip_defaults.toolTip() == tr("wizard.action.skip_defaults_tip")


class TestHelpDialog:
    def test_team_path_needs_only_the_first_answer(self, qtbot):
        from hsync_desktop.wizard.pages.mode import HelpChoiceDialog

        dlg = HelpChoiceDialog()
        qtbot.addWidget(dlg)
        assert not dlg._ok.isEnabled()
        dlg._team.setChecked(True)
        assert dlg._ok.isEnabled()
        assert dlg.mode() == WizardMode.TEAM_SHARE
        dlg.close()

    def test_copy_needs_no_network_answer(self, qtbot):
        from hsync_desktop.wizard.pages.mode import HelpChoiceDialog

        dlg = HelpChoiceDialog()
        qtbot.addWidget(dlg)
        dlg._personal.setChecked(True)
        assert not dlg._ok.isEnabled()  # copy/edits still unanswered
        dlg._copy_only.setChecked(True)
        assert dlg._ok.isEnabled()
        assert dlg.mode() == WizardMode.BACKUP
        # A backup copy is server-side, so the network question never applies.
        assert not dlg._same_box.isEnabled()
        assert dlg._note.text() == tr("wizard.help.note_backup")
        dlg.close()

    def test_personal_same_network_maps_to_lan(self, qtbot):
        from hsync_desktop.wizard.pages.mode import HelpChoiceDialog

        dlg = HelpChoiceDialog()
        qtbot.addWidget(dlg)
        dlg._personal.setChecked(True)
        dlg._edits_both.setChecked(True)
        assert not dlg._ok.isEnabled()  # network still unanswered
        dlg._same_yes.setChecked(True)
        assert dlg._ok.isEnabled()
        assert dlg.mode() == WizardMode.LAN_SYNC
        dlg.close()

    def test_edits_across_networks_maps_to_remote(self, qtbot):
        from hsync_desktop.wizard.pages.mode import HelpChoiceDialog

        dlg = HelpChoiceDialog()
        qtbot.addWidget(dlg)
        dlg._personal.setChecked(True)
        dlg._edits_both.setChecked(True)
        dlg._same_no.setChecked(True)
        assert dlg._ok.isEnabled()
        assert dlg.mode() == WizardMode.REMOTE_SYNC
        dlg.close()

    def test_network_question_follows_the_copy_choice(self, qtbot):
        """The network question is asked only for sync, never for a backup copy."""
        from hsync_desktop.wizard.pages.mode import HelpChoiceDialog

        dlg = HelpChoiceDialog()
        qtbot.addWidget(dlg)
        assert not dlg._need_box.isEnabled() and not dlg._same_box.isEnabled()
        dlg._personal.setChecked(True)
        assert dlg._need_box.isEnabled()
        assert not dlg._same_box.isEnabled()  # direction not chosen yet
        dlg._copy_only.setChecked(True)
        assert not dlg._same_box.isEnabled()  # a copy needs no network
        dlg._edits_both.setChecked(True)
        assert dlg._same_box.isEnabled()  # syncing needs the network answer
        dlg.close()

    def test_all_four_modes_are_reachable(self, qtbot):
        from hsync_desktop.wizard.pages.mode import HelpChoiceDialog

        reached = set()
        for mode in WizardMode:
            dlg = HelpChoiceDialog(mode)
            qtbot.addWidget(dlg)
            reached.add(dlg.mode())
            dlg.close()
        assert reached == set(WizardMode)

    def test_follow_ups_stay_visible_but_are_disabled_with_a_note(self, qtbot):
        from hsync_desktop.wizard.pages.mode import HelpChoiceDialog

        dlg = HelpChoiceDialog()
        qtbot.addWidget(dlg)
        # Nothing is hidden: the follow-ups exist and are merely disabled.
        assert not dlg._need_box.isHidden() and not dlg._same_box.isHidden()
        assert not dlg._need_box.isEnabled() and not dlg._same_box.isEnabled()
        assert dlg._note.isHidden()
        dlg._personal.setChecked(True)
        assert dlg._need_box.isEnabled()
        assert not dlg._same_box.isEnabled()
        dlg._copy_only.setChecked(True)
        assert not dlg._note.isHidden()
        assert dlg._note.text() == tr("wizard.help.note_backup")
        dlg._edits_both.setChecked(True)
        assert dlg._note.isHidden()
        dlg._team.setChecked(True)
        assert not dlg._need_box.isEnabled() and not dlg._same_box.isEnabled()
        assert not dlg._note.isHidden()
        assert dlg._note.text() == tr("wizard.help.note_team")
        dlg.close()

    def test_buttons_are_translated(self, qtbot):
        from hsync_desktop.wizard.pages.mode import HelpChoiceDialog

        dlg = HelpChoiceDialog()
        qtbot.addWidget(dlg)
        assert dlg._q_share.text() == tr("wizard.help.q_share")
        assert dlg._team.text() == tr("wizard.help.team")
        assert dlg._personal.text() == tr("wizard.help.personal")
        assert dlg._copy_only.text() == tr("wizard.help.copy_only")
        assert dlg._edits_both.text() == tr("wizard.help.edits_both")
        assert dlg._same_yes.text() == tr("action.yes")
        dlg.close()


class TestModeExclusivity:
    def test_only_one_card_selected(self, wizard):
        wizard.mode_page._cards[WizardMode.BACKUP].set_selected(True)
        wizard.mode_page._cards[WizardMode.LAN_SYNC].set_selected(True)
        assert wizard.mode_page._cards[WizardMode.LAN_SYNC].is_selected()
        assert not wizard.mode_page._cards[WizardMode.BACKUP].is_selected()
        assert wizard.mode_page._current_mode() == WizardMode.LAN_SYNC


class TestTestGating:
    def test_server_test_needs_url_and_key(self, wizard):
        page = wizard.connection_page
        page.set_mode(WizardMode.BACKUP)
        assert not page.test_server.isEnabled()
        page.server_url.setText("host.example.com")
        assert not page.test_server.isEnabled()
        page.api_key.setText("key")
        assert page.test_server.isEnabled()

    def test_rendezvous_server_test_needs_rendezvous_server(self, wizard):
        page = wizard.connection_page
        page.set_mode(WizardMode.REMOTE_SYNC)
        assert not page.test_rendezvous_server.isEnabled()
        page.rendezvous_server.setText("rdv.example.net")
        assert page.test_rendezvous_server.isEnabled()


class TestSwitches:
    def test_switches_store_into_draft(self, wizard):
        page = wizard.connection_page
        page.continuous.setChecked(False)
        page.auto_sync.setChecked(False)
        page.start_at_login.setChecked(True)
        page.receive_only.setChecked(True)
        page.cert_switch.setChecked(True)
        draft = WizardDraft(mode=WizardMode.LAN_SYNC)
        page.store(draft)
        assert draft.continuous is False
        assert draft.auto_sync is False
        assert draft.start_at_login is True
        assert draft.accept_server_cert is True
        assert draft.direction == "download-only"

    def test_rendezvous_transport_round_trips_through_the_draft(self, wizard):
        """The wizard's transport selector survives the load/store cycle."""
        page = wizard.connection_page
        draft = WizardDraft(mode=WizardMode.REMOTE_SYNC)
        page.load(draft)
        # Default: the shared RFC 8305 default (auto).
        assert draft.rendezvous_transport == "auto"
        assert page.rendezvous_transport.currentData() == "auto"
        # A stored choice is loaded and a UI choice is stored.
        page.load(WizardDraft(mode=WizardMode.REMOTE_SYNC, rendezvous_transport="tcp"))
        assert page.rendezvous_transport.currentData() == "tcp"
        idx = page.rendezvous_transport.findData("quic")
        page.rendezvous_transport.setCurrentIndex(max(idx, 0))
        out = WizardDraft(mode=WizardMode.REMOTE_SYNC)
        page.store(out)
        assert out.rendezvous_transport == "quic"

    def test_auto_sync_stays_off_by_default(self, wizard):
        """A startup run begins on its own, so the wizard must not opt in."""
        from hsync_desktop.config import DEFAULT_AUTO_SYNC

        assert DEFAULT_AUTO_SYNC is False
        assert WizardDraft().auto_sync is False
        assert wizard.connection_page.auto_sync.isChecked() is False

    def test_skip_defaults_does_not_enable_auto_sync(self, wizard):
        """'Skip' applies the recommended sync behaviour, not a startup run."""
        _select_backup(wizard)
        wizard._apply_mode_defaults(WizardMode.BACKUP)
        wizard.connection_page.load(wizard._draft)
        wizard._set_step(3)

        wizard._on_skip_defaults()

        assert wizard._draft.auto_sync is False
        assert wizard.connection_page.auto_sync.isChecked() is False


class TestCharValidators:
    def test_bucket_and_group_reject_disallowed_chars(self, wizard):
        from PySide6.QtGui import QValidator

        page = wizard.connection_page
        assert page.bucket.validator().validate("ok-123_", 0)[0] == QValidator.State.Acceptable
        assert page.bucket.validator().validate("bad name!", 0)[0] == QValidator.State.Invalid
        assert page.group.validator().validate("grp.1-x", 0)[0] == QValidator.State.Acceptable
        assert page.group.validator().validate("bad/name", 0)[0] == QValidator.State.Invalid


class TestFreeSpaceFormat:
    def test_shows_human_readable_unit(self, wizard, tmp_path):
        from hsync_common.format import format_bytes

        from hsync_desktop.settings.validators import validate_sync_folder

        wizard.folder_page.path.setText(str(tmp_path))
        check = validate_sync_folder(str(tmp_path))
        expected = tr("wizard.folder.free_space").format(free=format_bytes(check.free_bytes))
        assert wizard.folder_page.free_space.text() == expected


class TestProbeStatus:
    def test_server_success_lands_on_server_status(self, wizard):
        from hsync_desktop.engine import ProbeOutcome

        page = wizard.connection_page
        page.set_mode(WizardMode.BACKUP)
        page._active_target = "server"
        page._on_probe_done(ProbeOutcome(True, 200))
        assert not page.server_status.isHidden()
        assert page.server_status.text() == tr("settings.test_connection_success")
        assert page.rendezvous_server_status.isHidden()

    def test_server_error_lands_on_server_status(self, wizard):
        from hsync_desktop.engine import ProbeOutcome

        page = wizard.connection_page
        page.set_mode(WizardMode.BACKUP)
        page._active_target = "server"
        page._on_probe_done(ProbeOutcome(False, None, reason="unreachable"))
        assert page.server_status.text() == tr("wizard.probe.unreachable")
        assert page.rendezvous_server_status.isHidden()

    def test_a_missing_share_offers_to_create_it(self, wizard):
        """The first upload never creates the share, so the page offers the action."""
        from hsync_desktop.engine import ProbeOutcome

        page = wizard.connection_page
        page.set_mode(WizardMode.BACKUP)
        page._active_target = "server"
        page._on_probe_done(ProbeOutcome(False, 404, reason="share_missing"))

        assert page.server_status.text() == tr("wizard.probe.404_team")
        assert not page.create_server_share.isHidden()
        assert page.create_server_share.text() == tr("settings.bucket_probe.create")

    def test_a_verified_share_hides_the_create_action(self, wizard):
        from hsync_desktop.engine import ProbeOutcome

        page = wizard.connection_page
        page.set_mode(WizardMode.BACKUP)
        page._active_target = "server"
        page._on_probe_done(ProbeOutcome(False, 404, reason="share_missing"))
        page._on_probe_done(ProbeOutcome(True, 200))

        assert page.create_server_share.isHidden()

    def test_a_failed_creation_reports_it_on_the_status(self, wizard):
        from hsync_desktop.engine import ProbeOutcome

        page = wizard.connection_page
        page.set_mode(WizardMode.BACKUP)
        page._active_target = "server"
        page._on_probe_done(ProbeOutcome(False, 403, reason="create_failed"))

        assert page.server_status.text() == tr("settings.bucket_probe.create_failed")

    def test_a_quota_refusal_names_the_limit(self, wizard):
        from hsync_desktop.engine import ProbeOutcome

        page = wizard.connection_page
        page.set_mode(WizardMode.BACKUP)
        page._active_target = "server"
        page._on_probe_done(ProbeOutcome(False, 403, reason="create_quota", limit=3))

        assert page.server_status.text() == tr("settings.bucket_probe.quota").replace("{max}", "3")

    def test_rendezvous_server_success_lands_on_rendezvous_server_status(self, wizard):
        from hsync_desktop.engine import ProbeOutcome

        page = wizard.connection_page
        page.set_mode(WizardMode.REMOTE_SYNC)
        page._active_target = "rendezvous_server"
        page._on_probe_done(ProbeOutcome(True, fingerprint="AA:BB"))
        assert page.rendezvous_server_status.text() == tr(
            "wizard.connection.test_rendezvous_server_ok"
        ).format(fingerprint="AA:BB")
        assert not page.rendezvous_server_trust_box.isHidden()
        assert page.server_status.isHidden()

    def test_rendezvous_server_error_uses_rendezvous_server_message(self, wizard):
        from hsync_desktop.engine import ProbeOutcome

        page = wizard.connection_page
        page.set_mode(WizardMode.REMOTE_SYNC)
        page._active_target = "rendezvous_server"
        page._on_probe_done(ProbeOutcome(False, reason="unreachable"))
        assert page.rendezvous_server_status.text() == tr(
            "wizard.connection.rendezvous_server_unreachable"
        )

    def test_result_ignored_when_section_hidden(self, wizard):
        from hsync_desktop.engine import ProbeOutcome

        page = wizard.connection_page
        page.set_mode(WizardMode.LAN_SYNC)  # server section hidden
        page._active_target = "server"
        page._on_probe_done(ProbeOutcome(True, 200))
        assert page.server_status.isHidden()

    def test_editing_server_clears_status_and_fingerprint(self, wizard):
        page = wizard.connection_page
        page.set_mode(WizardMode.BACKUP)
        page.server_status.setVisible(True)
        page.server_status.setText("ok")
        page._server_fingerprint = "AA:BB"
        page.server_url.setText("host.example.com")
        assert page.server_status.isHidden()
        assert page._server_fingerprint == ""

    def test_editing_rendezvous_server_clears_status_fingerprint_and_trust(self, wizard):
        page = wizard.connection_page
        page.set_mode(WizardMode.REMOTE_SYNC)
        page.rendezvous_server_status.setVisible(True)
        page.rendezvous_server_status.setText("ok")
        page.rendezvous_server_trust_box.setVisible(True)
        page.trust_save.setChecked(True)
        page._rendezvous_server_fingerprint = "AA:BB"
        page.rendezvous_server.setText("rdv.example.net")
        assert page.rendezvous_server_status.isHidden()
        assert page._rendezvous_server_fingerprint == ""
        assert page.rendezvous_server_trust_box.isHidden()
        assert not page.trust_save.isChecked()


class TestReviewChecks:
    def _checks(self, wizard) -> str:
        return wizard.review_page._sections["checks"][1].text()

    def test_unverified_by_default(self, wizard):
        wizard.review_page.load(WizardDraft(mode=WizardMode.BACKUP))
        assert self._checks(wizard) == tr("wizard.review.not_verified")

    def test_server_verified_shows_time(self, wizard):
        wizard.review_page.load(
            WizardDraft(
                mode=WizardMode.BACKUP,
                server_verified=True,
                server_verified_at="2026-01-02T10:00:00+00:00",
            )
        )
        text = self._checks(wizard)
        assert text and text != tr("wizard.review.not_verified")

    def test_remote_verified_shows_fingerprint(self, wizard):
        wizard.review_page.load(
            WizardDraft(
                mode=WizardMode.REMOTE_SYNC,
                rendezvous_server_verified=True,
                rendezvous_server_fingerprint="AA:BB",
            )
        )
        assert "AA:BB" in self._checks(wizard)

    def test_lan_reports_no_prestart_test(self, wizard):
        wizard.review_page.load(WizardDraft(mode=WizardMode.LAN_SYNC))
        assert self._checks(wizard) == tr("wizard.connection.lan_no_test")

    def test_probe_success_sets_verification_and_edit_clears_it(self, wizard):
        from hsync_desktop.engine import ProbeOutcome

        page = wizard.connection_page
        page.set_mode(WizardMode.BACKUP)
        page._active_target = "server"
        page._on_probe_done(ProbeOutcome(True, 200))
        draft = WizardDraft(mode=WizardMode.BACKUP)
        page.store(draft)
        assert draft.server_verified is True and draft.server_verified_at
        page.server_url.setText("edited.example.com")
        page.store(draft)
        assert draft.server_verified is False and draft.server_verified_at == ""


class TestLayoutImprovements:
    def test_mode_card_exposes_selected_property(self, wizard):
        backup = wizard.mode_page._cards[WizardMode.BACKUP]
        lan = wizard.mode_page._cards[WizardMode.LAN_SYNC]
        backup.set_selected(True)
        assert backup.property("selected") is True
        lan.set_selected(True)
        assert backup.property("selected") is False
        assert lan.property("selected") is True

    def test_connection_uses_a_subpage_per_topology(self, wizard):
        page = wizard.connection_page
        page.set_mode(WizardMode.BACKUP)
        assert page._stack.currentWidget() is page._server_page
        page.set_mode(WizardMode.REMOTE_SYNC)
        assert page._stack.currentWidget() is page._network_page

    def test_invite_is_selectable(self, wizard):
        wizard.success_page.load(
            WizardDraft(
                mode=WizardMode.LAN_SYNC,
                bucket="share-a",
                p2p_group="grp",
                p2p_key="pw",
            )
        )
        text = wizard.success_page._invite_text.toPlainText()
        assert wizard.success_page._invite_text.isReadOnly()
        assert "share-a" in text
        assert "grp" in text

    def test_invite_uses_the_connection_labels(self, wizard):
        """The invite names each value exactly as the Connection step does."""
        wizard.success_page.load(
            WizardDraft(
                mode=WizardMode.LAN_SYNC,
                bucket="share-a",
                p2p_group="grp",
                p2p_key="pw",
            )
        )
        text = wizard.success_page._invite_text.toPlainText()
        # The invite and the Connection step print the Settings labels for the
        # same values (one copy of each caption in the app).
        for key in (
            "settings.bucket",
            "settings.p2p_group",
            "settings.p2p_key",
        ):
            assert tr(key) in text, key
        assert "::" not in text

    def test_invite_height_fits_all_lines(self, wizard):
        """Three lines (share, group, password) must fit without clipping."""
        invite = wizard.success_page._invite_text
        assert invite.height() >= invite.fontMetrics().lineSpacing() * 3

    def test_stepper_exposes_progress(self, wizard):
        wizard._set_step(1)
        assert "2" in wizard._stepper.accessibleName()

    def test_page_title_follows_the_step(self, wizard):
        wizard._set_step(2)
        assert wizard._page_title.text() == tr("wizard.step.connection")

    def test_stepper_labels_keep_equal_weight(self, wizard):
        wizard._set_step(2)
        assert all(not label.font().bold() for label in wizard._stepper._labels)

    def test_footer_arrows(self, wizard):
        assert not wizard._back.icon().isNull()
        wizard._set_step(1)
        assert not wizard._primary._icon_label.isHidden()  # Continue: trailing arrow
        wizard._set_step(3)  # review
        assert wizard._primary._icon_label.isHidden()  # Finish: no arrow

    def test_connection_fields_have_tooltips(self, wizard):
        page = wizard.connection_page
        assert page.server_url.toolTip() == tr("wizard.tip.server_url")
        assert page.api_key.edit.toolTip() == tr("wizard.tip.api_key")
        assert page.bucket.toolTip() == tr("wizard.tip.share_name")
        assert page.rendezvous_server.toolTip() == tr("wizard.tip.rendezvous_server")
        assert page.continuous.toolTip() == tr("wizard.tip.continuous")

    def test_folder_suggestions_have_icons(self, wizard):
        assert wizard.folder_page._suggestion_buttons
        for button in wizard.folder_page._suggestion_buttons:
            assert not button.icon().isNull(), button.property("wizardKey")

    def test_connection_placeholders(self, wizard):
        page = wizard.connection_page
        assert page.server_url.placeholderText() == "https://hsync.example.com:9753"
        assert page.rendezvous_server.placeholderText() == "rdv.example.net"
        assert page.bucket.placeholderText() == "my-share"
        assert page.group.placeholderText() == "my-devices"

    def test_success_hides_the_progress_header(self, wizard):
        wizard._set_step(1)
        assert not wizard._subtitle.isHidden()
        assert not wizard._stepper.isHidden()
        wizard._set_step(4)  # success screen
        assert wizard._subtitle.isHidden()
        assert wizard._stepper.isHidden()

    def test_form_labels_have_no_trailing_colon(self, wizard):
        rows = wizard.connection_page._rows
        for name in (
            "bucket",
            "server_url",
            "api_key",
            "direction",
            "p2p_group",
            "p2p_key",
            "rendezvous_server",
        ):
            text = rows[name][3].text()
            assert not text.rstrip().endswith((":", "：")), text

    def test_switch_labels_have_no_colon(self, wizard):
        page = wizard.connection_page
        for name in ("cert", "receive_only"):
            assert not page._rows[name][3].text().endswith((":", "："))
        for label, _switch, _key in page._automation_rows:
            assert not label.text().endswith((":", "："))

    def test_share_field_shares_the_label_column(self, wizard):
        rows = wizard.connection_page._rows
        widths = {
            name: rows[name][3].minimumWidth()
            for name in ("bucket", "server_url", "p2p_group", "p2p_key")
        }
        assert len(set(widths.values())) == 1
        assert next(iter(widths.values())) > 0

    def test_review_uses_the_label_with_one_separator(self, wizard):
        wizard.review_page.load(
            WizardDraft(mode=WizardMode.BACKUP, bucket="data", server_url="h", api_key="k")
        )
        connection = wizard.review_page._sections["connection"][1].text()
        label = tr("settings.bucket")
        assert not label.endswith((":", "："))
        assert connection.startswith(f"{label}: ")
        assert "::" not in connection


class TestFolderPlaceholder:
    def test_shows_an_example_path_instead_of_the_label(self, wizard):
        from hsync_desktop.wizard.defaults import suggested_folders

        expected = next(
            path for key, path in suggested_folders() if key == "wizard.folder.suggest_home"
        )
        page = wizard.folder_page
        assert page.path.placeholderText() == expected
        assert page.path.placeholderText() != tr("settings.shared_path")


class TestReviewRefresh:
    def test_direction_change_reaches_the_review(self, wizard, tmp_path):
        """Entering the review reloads it: it used to show the initial draft."""
        wizard.mode_page._cards[WizardMode.LAN_SYNC].set_selected(True)
        wizard._on_primary()  # -> folder
        wizard.folder_page.path.setText(str(tmp_path))
        wizard._on_primary()  # -> connection
        wizard.connection_page.receive_only.setChecked(True)
        wizard._on_primary()  # -> review
        behaviour = wizard.review_page._sections["behaviour"][1].text()
        assert tr("settings.sync_direction.download_only") in behaviour
        assert wizard._draft.direction == "download-only"


class TestSuccessLayout:
    def test_the_confirmation_is_centered(self, wizard):
        from PySide6.QtCore import Qt

        desc = wizard.success_page._desc
        assert desc.alignment() & Qt.AlignmentFlag.AlignHCenter

    def test_the_invite_explains_how_to_use_the_details(self, wizard):
        wizard.success_page.load(WizardDraft(mode=WizardMode.LAN_SYNC))
        assert wizard.success_page._invite_title.text() == tr("wizard.success.invite")


class TestSuccessRendezvousKeyHint:
    """The success screen offers the derived discovery-server key only when
    the draft configures a discovery server."""

    def test_hidden_without_a_discovery_server(self, wizard):
        wizard.success_page.load(WizardDraft(mode=WizardMode.LAN_SYNC, p2p_key="pw"))
        assert wizard.success_page._rdv_key_hint.isHidden()
        assert wizard.success_page._show_group_key.isHidden()

    def test_visible_for_a_remote_sync_draft(self, wizard):
        wizard.success_page.load(
            WizardDraft(
                mode=WizardMode.REMOTE_SYNC,
                p2p_key="shared-password-1234",
                rendezvous_server="rdv.example.net",
                bucket="photos",
            )
        )
        assert not wizard.success_page._rdv_key_hint.isHidden()
        assert not wizard.success_page._show_group_key.isHidden()
        assert wizard.success_page._draft is not None

    def test_show_opens_the_masked_group_key_dialog(self, wizard, monkeypatch):
        import hsync_desktop.wizard.pages.success as success_mod

        opened: list[tuple[str, str]] = []

        class _FakeGroupKeyDialog:
            def __init__(self, group_key: str, bucket: str, parent=None):
                opened.append((group_key, bucket))

            def exec(self):
                return None

        monkeypatch.setattr(success_mod, "GroupKeyDialog", _FakeGroupKeyDialog)
        wizard.success_page.load(
            WizardDraft(
                mode=WizardMode.REMOTE_SYNC,
                p2p_key="shared-password-1234",
                rendezvous_server="rdv.example.net",
                bucket="photos",
            )
        )
        wizard.success_page._on_show_group_key()

        assert len(opened) == 1
        assert len(opened[0][0]) == 64
        assert opened[0][1] == "photos"


class TestModeDocumentationLink:
    """The mode step links to the desktop choose-connection guide."""

    def test_the_mode_page_links_to_the_modes_guide(self, wizard):
        from hsync_desktop import docs_links

        label = wizard.mode_page._modes_link
        assert label.objectName() == "helpLink"
        assert label.property("docsUrl") == docs_links.CONNECTION_MODES
        assert docs_links.CONNECTION_MODES in label.text()
        assert tr("help.connection_modes") in label.text()

    def test_the_help_choice_dialog_links_to_the_modes_guide(self, qtbot):
        from hsync_desktop import docs_links
        from hsync_desktop.wizard.pages.mode import HelpChoiceDialog

        dlg = HelpChoiceDialog()
        qtbot.addWidget(dlg)
        label = dlg.findChild(QLabel, "helpLink")
        assert label is not None
        assert label.property("docsUrl") == docs_links.CONNECTION_MODES


class TestServerTrust:
    """The server test and the share creation never send the key unverified."""

    @staticmethod
    def _page(wizard):
        page = wizard.connection_page
        page.set_mode(WizardMode.TEAM_SHARE)
        page.server_url.setText("https://server.example.com:9753")
        page.api_key.setText("hs_1_secret")
        page.bucket.setText("team")
        return page

    def test_the_switch_selects_the_pinning_policy(self, monkeypatch):
        """The switch accepts the certificate, so ``auto`` resolves ADR-0051."""
        import ssl

        from hsync_desktop.engine.server_trust_probe import BucketTrust
        from hsync_desktop.wizard.pages import connection as conn

        seen: list[str] = []

        def fake_resolve(**kwargs):
            seen.append(kwargs["policy"])
            return BucketTrust(ssl.create_default_context())

        monkeypatch.setattr(conn, "resolve_bucket_trust", fake_resolve)

        conn._resolve_server_trust(
            "https://host:9753", accept_certificate=True, binary="hsync", timeout=5.0
        )
        conn._resolve_server_trust(
            "https://host:9753", accept_certificate=False, binary="hsync", timeout=5.0
        )

        # The probe never writes the store: Finish pins with the draft's choice.
        assert seen == ["auto", "chain"]

    def test_the_create_path_uses_the_shared_verified_provisioner(self, wizard, qtbot, monkeypatch):
        """Regression: the creation goes through the authenticated helper."""
        from hsync_desktop.engine import ProbeOutcome
        from hsync_desktop.wizard.pages import connection as conn

        page = self._page(wizard)
        page.cert_switch.setChecked(True)
        seen: list[tuple[str | None, bool]] = []

        def fake_provision(_base, _bucket, _key, *, trust, timeout, pin_first_sighting):
            seen.append((trust.policy, pin_first_sighting))
            return ProbeOutcome(True, 201)

        monkeypatch.setattr(conn, "provision_share_bucket", fake_provision)

        page._on_create_server_share()
        qtbot.waitUntil(lambda: not page._probing, timeout=5000)

        # The switch accepts the certificate, and the wizard never pins here:
        # Finish pins with the draft's choice (see share_access tests for the
        # "the resolved context is the only one used" guarantee).
        assert seen == [("auto", False)]

    def test_a_changed_pin_refuses_before_sending_the_key(self, wizard, qtbot, monkeypatch):
        from hsync_desktop.engine import ProbeOutcome
        from hsync_desktop.engine.server_trust_probe import REASON_TRUST_CHANGED
        from hsync_desktop.wizard.pages import connection as conn

        changed = "bb" * 32
        page = self._page(wizard)
        page.cert_switch.setChecked(True)
        seen: list[str | None] = []

        def fake_check(_base, _bucket, _key, *, trust, timeout, pin_first_sighting):
            seen.append(trust.policy)
            return ProbeOutcome(False, None, fingerprint=changed, reason=REASON_TRUST_CHANGED)

        monkeypatch.setattr(conn, "check_share_access", fake_check)

        page._on_test_server()
        qtbot.waitUntil(lambda: not page._probing, timeout=5000)

        assert seen == ["auto"]
        assert page.server_status.text() == tr("settings.bucket_probe.trust_changed").replace(
            "{fingerprint}", changed
        )

    def test_the_verified_fingerprint_reaches_the_draft(self, wizard):
        """Finish pins the certificate the test verified, not a later one."""
        from hsync_desktop.engine import ProbeOutcome

        page = self._page(wizard)
        page._active_target = "server"
        page._on_probe_done(ProbeOutcome(True, 200, fingerprint="AA:BB"))

        draft = WizardDraft()
        page.store(draft)

        assert draft.server_fingerprint == "AA:BB"

    def test_the_verified_certificate_is_reported_with_its_fingerprint(self, wizard):
        from hsync_desktop.engine import ProbeOutcome

        page = self._page(wizard)
        page._active_target = "server"
        page._on_probe_done(ProbeOutcome(True, 200, fingerprint="AA:BB"))

        assert page.server_status.text() == tr("wizard.connection.test_server_ok").format(
            fingerprint="AA:BB"
        )


class TestModePageFitsWithoutClipping:
    """The mode cards keep their wrapped caption readable on a short window."""

    def test_the_pages_are_hosted_in_a_scroll_area(self, wizard):
        from PySide6.QtWidgets import QScrollArea

        assert isinstance(wizard._stack_scroll, QScrollArea)
        assert wizard._stack_scroll.widget() is wizard._stack

    def test_no_card_description_is_clipped_at_the_minimum_size(self, wizard, qtbot):
        wizard.resize(wizard.minimumWidth(), wizard.minimumHeight())
        wizard.show()
        qtbot.wait(20)

        for mode, card in wizard.mode_page._cards.items():
            description = card._description
            needed = description.heightForWidth(description.width())
            assert description.height() >= needed, (mode, description.height(), needed)

    def test_a_short_window_scrolls_instead_of_squeezing(self, wizard, qtbot):
        wizard.resize(wizard.minimumWidth(), wizard.minimumHeight())
        wizard.show()
        qtbot.wait(20)

        page = wizard.mode_page
        assert page.height() >= page.minimumSizeHint().height()
        assert wizard._stack_scroll.verticalScrollBar().maximum() > 0


class TestTemporaryActionCardPlacement:
    def test_action_card_precedes_the_permanent_modes(self, qtbot):
        from hsync_desktop.wizard.pages.mode import ModePage

        page = ModePage()
        qtbot.addWidget(page)
        layout = page.layout()
        assert layout is not None
        temp_index = layout.indexOf(page._temporary)
        section_index = layout.indexOf(page._permanent_title)
        first_card = layout.indexOf(next(iter(page._cards.values())))
        assert 0 <= temp_index < section_index < first_card

    def test_suggested_focus_targets_the_action_card(self, qtbot):
        from hsync_desktop.wizard.pages.mode import ModePage

        page = ModePage()
        qtbot.addWidget(page)
        page.set_temporary_capability(True)
        page.set_temporary_suggested(True)
        page.focus_first()
        assert page._suggested is True
