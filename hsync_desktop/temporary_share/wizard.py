# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Step-by-step create/join wizards for temporary sharing.

The wizard only owns presentation and validation; the main window owns paths,
the engine and lifecycle. It replaces the former single create/join dialogs so
the user sees one decision at a time and the same visual language as the Setup
wizard: direction cards, Settings toggle switches and the inline password
reveal.
"""

from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path
from typing import cast

from hsync_common.protocol.rdv_tokens import WeakGroupPassphrase, validate_group_passphrase
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from hsync_desktop.i18n import tr
from hsync_desktop.icons import icon, themed_icon
from hsync_desktop.temporary_share.dialog import (
    FolderSelectionControls,
    generate_passphrase,
    generate_safety_code,
)
from hsync_desktop.temporary_share.invite import InviteError, decode_invite
from hsync_desktop.temporary_share.model import SelectionMode, ShareDirection, TemporarySharePlan
from hsync_desktop.temporary_share.session import suggested_receive_folder
from hsync_desktop.widgets.secret_reveal import add_reveal_toggle
from hsync_desktop.widgets.toggle_switch import ToggleSwitch
from hsync_desktop.wizard.stepper import StepIndicator
from hsync_desktop.wizard.widgets import PrimaryButton, RadioCard, section_title

__all__ = ["CreateTemporaryShareWizard", "JoinTemporaryShareWizard"]

_DIRECTIONS = (
    ("upload-only", "temporary.direction.send_only", "sync-upload"),
    ("download-only", "temporary.direction.receive_only", "sync-download"),
    ("bidirectional", "temporary.direction.exchange", "sync-bidirectional"),
)


def _direction_label_key(direction: str) -> str:
    return {
        "upload-only": "temporary.direction.send_only",
        "download-only": "temporary.direction.receive_only",
        "bidirectional": "temporary.direction.exchange",
    }[direction]


def _toggle_row(label: str, toggle: ToggleSwitch, description: str = "") -> QWidget:
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    text = QVBoxLayout()
    title = QLabel(label, row)
    title.setWordWrap(True)
    text.addWidget(title)
    if description:
        detail = QLabel(description, row)
        detail.setWordWrap(True)
        detail.setEnabled(False)
        text.addWidget(detail)
    layout.addLayout(text, 1)
    layout.addWidget(toggle)
    return row


class _TemporaryWizard(QDialog):
    """Shared navigation shell; subclasses provide the pages."""

    def __init__(
        self,
        title: str,
        parent: QWidget | None = None,
        *,
        steps: int,
        step_keys: tuple[str, ...],
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumSize(560, 520)
        self._steps = steps
        self._index = 0
        self._plan: TemporarySharePlan | None = None

        root = QVBoxLayout(self)
        self._subtitle = QLabel(title, self)
        self._subtitle.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        root.addWidget(self._subtitle)
        self._stepper = StepIndicator(steps, step_keys=step_keys)
        root.addWidget(self._stepper)
        self._page_title = section_title("")
        root.addWidget(self._page_title)
        self._stack = QStackedWidget(self)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self._stack)
        root.addWidget(scroll, 1)
        self._error = QLabel("", self)
        self._error.setStyleSheet("color: #b91c1c;")
        self._error.setWordWrap(True)
        self._error.hide()
        root.addWidget(self._error)
        buttons = QHBoxLayout()
        self._back = QPushButton(tr("wizard.action.back"), self)
        self._back.setIcon(icon("go-previous"))
        self._back.clicked.connect(self._on_back)
        buttons.addWidget(self._back)
        buttons.addStretch(1)
        self._cancel = QPushButton(tr("btn.cancel"), self)
        self._cancel.clicked.connect(self.reject)
        buttons.addWidget(self._cancel)
        self._next = PrimaryButton(tr("wizard.action.continue"))
        self._next.setTrailingIcon(themed_icon("go-next", "#FFFFFF"))
        self._next.clicked.connect(self._on_next)
        buttons.addWidget(self._next)
        root.addLayout(buttons)

    def add_page(self, page: QWidget, title: str) -> None:
        page.setProperty("wizardTitle", title)
        self._stack.addWidget(page)

    def _show_page(self, index: int) -> None:
        self._index = max(0, min(index, self._steps - 1))
        self._stack.setCurrentIndex(self._index)
        self._stepper.set_current(self._index)
        current = self._stack.currentWidget()
        self._page_title.setText(str(current.property("wizardTitle") or "") if current else "")
        self._back.setVisible(self._index > 0)
        self._next.setTrailingIcon(themed_icon("go-next", "#FFFFFF"))
        self._next.setText(
            tr("temporary.create.action")
            if self._index == self._steps - 1 and isinstance(self, CreateTemporaryShareWizard)
            else (
                tr("temporary.join.action")
                if self._index == self._steps - 1
                else tr("wizard.action.continue")
            )
        )
        self._error.hide()
        self.on_page_shown(self._index)

    def on_page_shown(self, index: int) -> None:
        del index

    def validate_page(self, index: int) -> str | None:
        del index
        return None

    def build_plan(self) -> TemporarySharePlan | None:
        return None

    def _on_back(self) -> None:
        self._show_page(self._index - 1)

    def _on_next(self) -> None:
        problem = self.validate_page(self._index)
        if problem:
            self._show_error(problem)
            return
        if self._index < self._steps - 1:
            self._show_page(self._index + 1)
            return
        plan = self.build_plan()
        if plan is None:
            return
        self._plan = plan
        self.accept()

    def _show_error(self, message: str) -> None:
        self._error.setText(message)
        self._error.show()

    def result_plan(self) -> TemporarySharePlan | None:
        return self._plan


class CreateTemporaryShareWizard(_TemporaryWizard):
    """Direction → content → protection/options → review."""

    def __init__(
        self, parent: QWidget | None = None, *, initial_folder: Path | None = None
    ) -> None:
        super().__init__(
            tr("temporary.create.title"),
            parent,
            steps=4,
            step_keys=(
                "temporary.wizard.step.direction",
                "temporary.wizard.step.content",
                "temporary.wizard.step.protection",
                "temporary.wizard.step.review",
            ),
        )
        self._direction = "bidirectional"

        # 1 — direction cards
        direction_page = QWidget(self)
        direction_layout = QVBoxLayout(direction_page)
        self._direction_group = QButtonGroup(self)
        self._direction_cards: dict[str, RadioCard] = {}
        for direction, key, icon_name in _DIRECTIONS:
            card = RadioCard(
                direction,
                tr(key),
                tr(f"{key}.desc"),
                icon_name,
            )
            card.selected.connect(self._on_direction)
            self._direction_group.addButton(card.radio)
            self._direction_cards[direction] = card
            direction_layout.addWidget(card)
        self._direction_cards["bidirectional"].set_selected(True)
        direction_layout.addStretch(1)
        self.add_page(direction_page, tr("wizard.direction_title"))

        # 2 — content
        content_page = QWidget(self)
        content_layout = QVBoxLayout(content_page)
        self._content_hint = QLabel(content_page)
        self._content_hint.setWordWrap(True)
        content_layout.addWidget(self._content_hint)
        self._selection = FolderSelectionControls(
            content_page,
            allow_files=True,
            initial_folder=initial_folder,
            default_folder=suggested_receive_folder(),
            folder_label=tr("temporary.select.share_folder"),
        )
        content_layout.addWidget(self._selection)
        content_layout.addStretch(1)
        self.add_page(content_page, tr("wizard.content_title"))

        # 3 — protection and options
        protection_page = QWidget(self)
        protection_layout = QVBoxLayout(protection_page)
        access_hint = QLabel(tr("wizard.protection_hint"), protection_page)
        access_hint.setWordWrap(True)
        protection_layout.addWidget(access_hint)
        self._protect = ToggleSwitch(protection_page)
        self._protect.setChecked(True)
        protection_layout.addWidget(_toggle_row(tr("temporary.create.protect"), self._protect))
        password_row = QHBoxLayout()
        self._password_edit = QLineEdit(generate_passphrase(), protection_page)
        self._password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        password_row.addWidget(self._password_edit, 1)
        self._reveal_action = add_reveal_toggle(self._password_edit)
        self._regenerate = QPushButton(tr("temporary.create.regenerate"), protection_page)
        self._regenerate.clicked.connect(lambda: self._password_edit.setText(generate_passphrase()))
        password_row.addWidget(self._regenerate)
        protection_layout.addLayout(password_row)
        self._open_warning = QLabel(tr("temporary.create.open_warning"), protection_page)
        self._open_warning.setWordWrap(True)
        self._open_warning.hide()
        protection_layout.addWidget(self._open_warning)
        self._code = ToggleSwitch(protection_page)
        protection_layout.addWidget(_toggle_row(tr("temporary.create.code"), self._code))
        self._auto_end = ToggleSwitch(protection_page)
        protection_layout.addWidget(
            _toggle_row(
                tr("temporary.auto_end.title"),
                self._auto_end,
                tr("temporary.auto_end.desc"),
            )
        )
        protection_layout.addStretch(1)
        self.add_page(protection_page, tr("wizard.protection_title"))

        # 4 — review
        review_page = QWidget(self)
        review_layout = QVBoxLayout(review_page)
        self._review = QLabel(review_page)
        self._review.setWordWrap(True)
        review_layout.addWidget(self._review)
        review_layout.addWidget(QLabel(tr("temporary.summary.stop_warning"), review_page))
        review_layout.addStretch(1)
        self.add_page(review_page, tr("wizard.review_title"))

        self._protect.toggled.connect(self._on_protection)
        self._on_protection(True)
        self._on_direction("bidirectional")
        self._show_page(0)

    def _on_direction(self, direction: object) -> None:
        self._direction = str(direction)
        if not hasattr(self, "_selection"):
            return
        sender_only = self._direction == "upload-only"
        self._selection.set_allow_files(sender_only)
        if sender_only:
            self._selection.set_folder_label(tr("temporary.select.share_folder"))
        elif self._direction == "download-only":
            self._selection.set_folder_label(tr("temporary.select.receive_folder"))
        else:
            self._selection.set_folder_label(tr("temporary.select.exchange_folder"))

    def _on_protection(self, protected: bool) -> None:
        self._password_edit.setEnabled(protected)
        self._reveal_action.setEnabled(protected)
        self._regenerate.setEnabled(protected)
        self._open_warning.setVisible(not protected)

    def on_page_shown(self, index: int) -> None:
        if index == 1:
            sender_only = self._direction == "upload-only"
            self._content_hint.setText(
                tr("wizard.content_hint" if sender_only else "wizard.folder_hint")
            )
        if index == 3:
            mode, folder, sources, _problem = self._selection.selection()
            parts = [
                tr("temporary.summary.direction").replace(
                    "{direction}", tr(_direction_label_key(self._direction))
                ),
                tr("temporary.summary.open")
                if not self._protect.isChecked()
                else tr("temporary.summary.protected"),
                tr("temporary.summary.code_on")
                if self._code.isChecked()
                else tr("temporary.summary.code_off"),
                tr("temporary.summary.auto_end_on")
                if self._auto_end.isChecked()
                else tr("temporary.summary.auto_end_off"),
            ]
            if mode == "files":
                parts.append(tr("temporary.summary.files").replace("{count}", str(len(sources))))
            elif folder is not None:
                parts.append(tr("temporary.summary.folder_path").replace("{path}", str(folder)))
            try:
                free_mb = shutil.disk_usage(folder or Path.home()).free // (1024 * 1024)
                parts.append(tr("temporary.summary.free").replace("{free}", str(free_mb)))
            except OSError:
                pass
            self._review.setText("\n\n".join(parts))

    def validate_page(self, index: int) -> str | None:
        if index == 2 and self._protect.isChecked():
            try:
                validate_group_passphrase(self._password_edit.text())
            except WeakGroupPassphrase:
                return tr("temporary.create.weak_password")
        if index == 1:
            _mode, _folder, _sources, problem = self._selection.selection()
            return problem
        if index == 3:
            _mode, _folder, _sources, problem = self._selection.selection()
            return problem
        return None

    def _build_plan(self) -> TemporarySharePlan:
        mode, folder, sources, _problem = self._selection.selection()
        return TemporarySharePlan(
            role="host",
            direction=cast(ShareDirection, self._direction),
            password=self._password_edit.text() if self._protect.isChecked() else "",
            code=generate_safety_code() if self._code.isChecked() else None,
            selection_mode=cast(SelectionMode, mode),
            source_paths=sources,
            receive_folder=folder,
            auto_end_after_sync=self._auto_end.isChecked(),
        )

    def build_plan(self) -> TemporarySharePlan | None:
        plan = self._build_plan()
        if plan.is_open and not self._confirm_open_share():
            return None
        return plan

    def _confirm_open_share(self) -> bool:
        warning = QMessageBox(self)
        warning.setIcon(QMessageBox.Icon.Warning)
        warning.setWindowTitle(tr("temporary.create.title"))
        warning.setText(tr("temporary.create.open_confirmation"))
        yes = warning.addButton(
            tr("temporary.create.open_confirm"), QMessageBox.ButtonRole.DestructiveRole
        )
        cancel = warning.addButton(tr("btn.cancel"), QMessageBox.ButtonRole.RejectRole)
        warning.setDefaultButton(cancel)
        warning.exec()
        return warning.clickedButton() is yes


class JoinTemporaryShareWizard(_TemporaryWizard):
    """Invite → local content → review/options."""

    def __init__(
        self, parent: QWidget | None = None, *, initial_folder: Path | None = None
    ) -> None:
        super().__init__(
            tr("temporary.join.title"),
            parent,
            steps=3,
            step_keys=(
                "temporary.wizard.step.invite",
                "temporary.wizard.step.content",
                "temporary.wizard.step.review",
            ),
        )
        self._invite_plan: TemporarySharePlan | None = None
        self._initial_folder = initial_folder
        self._selection_direction = ""

        invite_page = QWidget(self)
        invite_layout = QVBoxLayout(invite_page)
        invite_layout.addWidget(QLabel(tr("temporary.join.intro"), invite_page))
        self._invite_text = QPlainTextEdit(invite_page)
        self._invite_text.setPlaceholderText(tr("temporary.join.placeholder"))
        self._invite_text.setFixedHeight(110)
        self._invite_text.textChanged.connect(self._update_invite_preview)
        invite_layout.addWidget(self._invite_text)
        self._invite_preview = QLabel("", invite_page)
        self._invite_preview.setWordWrap(True)
        self._invite_preview.hide()
        invite_layout.addWidget(self._invite_preview)
        invite_layout.addStretch(1)
        self.add_page(invite_page, tr("wizard.invite_title"))

        content_page = QWidget(self)
        content_layout = QVBoxLayout(content_page)
        self._join_hint = QLabel(content_page)
        self._join_hint.setWordWrap(True)
        content_layout.addWidget(self._join_hint)
        self._join_selection = FolderSelectionControls(
            content_page,
            allow_files=False,
            initial_folder=initial_folder,
            default_folder=suggested_receive_folder(),
            folder_label=tr("temporary.select.receive_folder"),
        )
        self._join_selection.setVisible(False)
        content_layout.addWidget(self._join_selection)
        content_layout.addStretch(1)
        self.add_page(content_page, tr("wizard.join_content_title"))

        review_page = QWidget(self)
        review_layout = QVBoxLayout(review_page)
        self._join_review = QLabel(review_page)
        self._join_review.setWordWrap(True)
        review_layout.addWidget(self._join_review)
        self._join_auto_end = ToggleSwitch(review_page)
        self._join_auto_end.toggled.connect(lambda _checked: self.on_page_shown(2))
        review_layout.addWidget(
            _toggle_row(
                tr("temporary.auto_end.title"),
                self._join_auto_end,
                tr("temporary.auto_end.desc"),
            )
        )
        review_layout.addWidget(QLabel(tr("temporary.summary.stop_warning"), review_page))
        review_layout.addStretch(1)
        self.add_page(review_page, tr("wizard.review_title"))
        self._show_page(0)

    def _decode(self) -> TemporarySharePlan | None:
        try:
            return decode_invite(self._invite_text.toPlainText())
        except InviteError:
            return None

    def _update_invite_preview(self) -> None:
        plan = self._decode()
        if plan is None:
            self._invite_preview.hide()
            return
        direction = tr(_direction_label_key(plan.participant_direction))
        text = tr("temporary.summary.direction").replace("{direction}", direction)
        if plan.is_open:
            text = f"{text} · {tr('temporary.summary.open')}"
        if plan.code:
            text = f"{text} · {tr('temporary.invite.code')}: {plan.code}"
        self._invite_preview.setText(text)
        self._invite_preview.show()

    def _configure_join_selection(self, participant_direction: str) -> None:
        if participant_direction == self._selection_direction:
            self._join_selection.setVisible(True)
            return
        self._selection_direction = participant_direction
        self._join_selection.set_allow_files(participant_direction == "upload-only")
        if participant_direction == "upload-only":
            self._join_selection.set_folder_label(tr("temporary.select.share_folder"))
        elif participant_direction == "download-only":
            self._join_selection.set_folder_label(tr("temporary.select.receive_folder"))
            self._join_selection.set_folder(suggested_receive_folder())
        else:
            self._join_selection.set_folder_label(tr("temporary.select.exchange_folder"))
        self._join_selection.setVisible(True)

    def on_page_shown(self, index: int) -> None:
        if index == 1:
            plan = self._decode()
            if plan is not None:
                self._configure_join_selection(plan.participant_direction)
                self._join_hint.setText(
                    tr("wizard.join_content_hint").replace(
                        "{direction}",
                        tr(_direction_label_key(plan.participant_direction)),
                    )
                )
        if index == 2:
            plan = self._decode()
            if plan is None:
                self._join_review.setText("")
                return
            direction = tr(_direction_label_key(plan.participant_direction))
            mode, folder, sources, _problem = self._join_selection.selection()
            parts = [
                tr("temporary.summary.direction").replace("{direction}", direction),
                tr("temporary.summary.open") if plan.is_open else tr("temporary.summary.protected"),
                tr("temporary.summary.code_on") if plan.code else tr("temporary.summary.code_off"),
                tr("temporary.summary.auto_end_on")
                if self._join_auto_end.isChecked()
                else tr("temporary.summary.auto_end_off"),
            ]
            if mode == "files":
                parts.append(tr("temporary.summary.files").replace("{count}", str(len(sources))))
            elif folder is not None:
                parts.append(tr("temporary.summary.folder_path").replace("{path}", str(folder)))
            try:
                free_mb = shutil.disk_usage(folder or Path.home()).free // (1024 * 1024)
                parts.append(tr("temporary.summary.free").replace("{free}", str(free_mb)))
            except OSError:
                pass
            self._join_review.setText("\n\n".join(parts))

    def validate_page(self, index: int) -> str | None:
        if index == 0:
            plan = self._decode()
            if plan is None:
                return tr("temporary.join.error.generic")
            self._invite_plan = plan
        if index == 1:
            _mode, _folder, _sources, problem = self._join_selection.selection()
            return problem
        return None

    def build_plan(self) -> TemporarySharePlan | None:
        if self._invite_plan is None:
            return None
        mode, folder, sources, _problem = self._join_selection.selection()
        return replace(
            self._invite_plan,
            selection_mode=cast(SelectionMode, mode),
            source_paths=sources,
            receive_folder=folder,
            auto_end_after_sync=self._join_auto_end.isChecked(),
        )
