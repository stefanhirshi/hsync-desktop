# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Value objects for a temporary share (desktop).

A share is one creator (``host``) plus any number of participants (``joiner``).
The creator chooses a direction once; everyone else is configured from the
versioned invite, never from the invite text being authoritative. Nothing here
performs I/O: :mod:`hsync_desktop.temporary_share.session` resolves paths and
:mod:`hsync_desktop.temporary_share.args` builds the engine command line.

Consumers: ``hsync_desktop.temporary_share.invite`` (codec),
``hsync_desktop.temporary_share.args`` (CLI/profile) and
``hsync_desktop.main_window.temporary_share`` (UI state machine).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

__all__ = [
    "PARTICIPANT_DIRECTION",
    "SELECTION_MODES",
    "SHARE_DIRECTIONS",
    "TemporarySharePlan",
    "TemporaryShareSession",
    "creator_direction_label",
    "participant_direction",
]

ShareDirection = Literal["upload-only", "download-only", "bidirectional"]
ShareRole = Literal["host", "joiner"]
SelectionMode = Literal["folder", "files"]

SHARE_DIRECTIONS: tuple[str, ...] = ("upload-only", "download-only", "bidirectional")
SELECTION_MODES: tuple[str, ...] = ("folder", "files")

# The creator's direction and the participant's are complementary: the host
# serves what the participant consumes. Exchange is its own complement.
PARTICIPANT_DIRECTION = {
    "upload-only": "download-only",
    "download-only": "upload-only",
    "bidirectional": "bidirectional",
}


def participant_direction(creator_direction: str) -> str:
    """Return the direction a participant uses for *creator_direction*."""
    try:
        return PARTICIPANT_DIRECTION[creator_direction]
    except KeyError as exc:
        raise ValueError(f"unknown share direction: {creator_direction!r}") from exc


def creator_direction_label(direction: str) -> str:
    """Stable token for the creator's choice (UI translation key suffix)."""
    return {
        "upload-only": "send_only",
        "download-only": "receive_only",
        "bidirectional": "exchange",
    }.get(direction, "exchange")


@dataclass(frozen=True, slots=True)
class TemporarySharePlan:
    """What the user asked for, before any path or identity exists.

    ``password`` is the generated session passphrase or an empty string for an
    explicit open share; it is excluded from ``repr`` so a diagnostic can never
    print the group secret. ``code`` is the short safety code shown on both
    screens; it is not a credential.
    """

    role: ShareRole
    direction: ShareDirection
    password: str = field(default="", repr=False)
    code: str | None = None
    share_name: str | None = None
    creator_cid: str | None = None
    creator_fingerprint: str | None = None
    selection_mode: SelectionMode = "folder"
    source_paths: tuple[Path, ...] = ()
    receive_folder: Path | None = None
    auto_end_after_sync: bool = False

    def __post_init__(self) -> None:
        if self.role not in ("host", "joiner"):
            raise ValueError(f"unknown role: {self.role!r}")
        if self.direction not in SHARE_DIRECTIONS:
            raise ValueError(f"unknown direction: {self.direction!r}")
        if self.selection_mode not in SELECTION_MODES:
            raise ValueError(f"unknown selection mode: {self.selection_mode!r}")

    @property
    def is_open(self) -> bool:
        """Whether the share has no passphrase (explicit open mode)."""
        return not self.password

    @property
    def participant_direction(self) -> str:
        return participant_direction(self.direction)


@dataclass(frozen=True, slots=True)
class TemporaryShareSession:
    """A started or planned share with its resolved paths.

    ``folder`` is the engine root (a user folder or the app-owned selected-files
    snapshot); only ``folder_owned`` roots are removed at End. ``state_dir`` and
    ``marker_path`` are always ephemeral. ``plan`` carries the secret and is never
    serialized into the marker.
    """

    session_id: str
    plan: TemporarySharePlan
    share_name: str
    folder: Path
    state_dir: Path
    marker_path: Path
    creator_cid: str
    creator_fingerprint: str
    created_at: float
    folder_owned: bool = False
    owned_root: Path | None = None
    display_label: str = ""
    folder_created: bool = False

    @property
    def is_host(self) -> bool:
        return self.plan.role == "host"

    @property
    def creator_direction(self) -> str:
        return self.plan.direction

    @property
    def participant_direction(self) -> str:
        return self.plan.participant_direction

    @property
    def is_selected_files(self) -> bool:
        return self.plan.selection_mode == "files"

    @property
    def engine_direction(self) -> str:
        """The direction this run's engine uses (creator from the host, mapped from the joiner)."""
        return self.plan.direction if self.is_host else self.plan.participant_direction
