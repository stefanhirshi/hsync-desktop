# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Temporary-share model, invite codec, session lifecycle and engine args."""

from __future__ import annotations

import base64
import json
import os
import stat
from pathlib import Path

import pytest
from hsync_common.ids import mint_cid

from hsync_desktop.temporary_share.args import (
    build_launch_profile,
    build_temporary_share_args,
)
from hsync_desktop.temporary_share.invite import (
    INVITE_PREFIX,
    InviteError,
    decode_invite,
    encode_invite,
)
from hsync_desktop.temporary_share.model import (
    TemporarySharePlan,
    TemporaryShareSession,
    participant_direction,
)
from hsync_desktop.temporary_share.session import (
    UnsafeCleanup,
    cleanup_session,
    discover_orphans,
)

PASSWORD = "correct horse battery staple"
FINGERPRINT = "a" * 64
CREATOR = mint_cid()


def _session(plan: TemporarySharePlan, tmp_path: Path, **overrides) -> TemporaryShareSession:
    folder = tmp_path / "hsync_0123456789abcdef0123456789abcdef"
    state = tmp_path / ".hsync-desktop-share-deadbeef"
    values = {
        "session_id": "deadbeef",
        "plan": plan,
        "share_name": folder.name,
        "folder": folder,
        "state_dir": state,
        "marker_path": tmp_path / "marker.json",
        "creator_cid": CREATOR,
        "creator_fingerprint": FINGERPRINT,
        "created_at": 1.0,
    }
    values.update(overrides)
    return TemporaryShareSession(**values)


def _host_plan(direction: str, password: str = PASSWORD) -> TemporarySharePlan:
    return TemporarySharePlan(role="host", direction=direction, password=password, code="12345")


class TestModel:
    def test_participant_direction_is_complementary(self):
        assert participant_direction("upload-only") == "download-only"
        assert participant_direction("download-only") == "upload-only"
        assert participant_direction("bidirectional") == "bidirectional"

    def test_unknown_direction_fails_closed(self):
        with pytest.raises(ValueError):
            participant_direction("sideways")

    def test_repr_hides_the_passphrase(self):
        plan = _host_plan("download-only")
        assert PASSWORD not in repr(plan)


class TestInvite:
    def test_round_trip_preserves_every_coordinate(self, tmp_path):
        session = _session(_host_plan("download-only"), tmp_path)
        text = encode_invite(session)
        assert text.startswith(INVITE_PREFIX)
        plan = decode_invite(text)
        assert plan.role == "joiner"
        assert plan.password == PASSWORD
        assert plan.direction == "download-only"
        assert plan.share_name == session.share_name
        assert plan.creator_cid == CREATOR
        assert plan.creator_fingerprint == FINGERPRINT
        assert plan.code == "12345"

    def test_tampered_body_is_rejected(self, tmp_path):
        session = _session(_host_plan("bidirectional"), tmp_path)
        text = encode_invite(session)
        body = text[len(INVITE_PREFIX) :]
        tampered = body[:-1] + ("A" if body[-1] != "A" else "B")
        with pytest.raises(InviteError):
            decode_invite(INVITE_PREFIX + tampered)

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "hsync-share:v1:",
            "hsync-share:v2:AAAA",
            "just some text",
        ],
    )
    def test_malformed_forms_are_rejected(self, text):
        with pytest.raises(InviteError):
            decode_invite(text)

    def test_non_canonical_base64_is_rejected(self, tmp_path):
        session = _session(_host_plan("upload-only"), tmp_path)
        text = encode_invite(session)
        # Adding padding is a semantically equal but non-canonical spelling.
        body = text[len(INVITE_PREFIX) :]
        with pytest.raises(InviteError):
            decode_invite(INVITE_PREFIX + body + "=")

    def _raw(self, payload: dict) -> str:
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return INVITE_PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")

    def _payload(self) -> dict:
        return {
            "name": "hsync_" + "0123456789abcdef" * 2,
            "password": PASSWORD,
            "direction": "download-only",
            "creator_cid": CREATOR,
            "creator_fingerprint": FINGERPRINT,
        }

    def test_unknown_fields_are_rejected(self):
        payload = self._payload()
        payload["extra"] = "x"
        with pytest.raises(InviteError):
            decode_invite(self._raw(payload))

    def test_duplicate_json_keys_are_rejected(self):
        raw = (
            '{"name":"hsync_'
            + "0123456789abcdef" * 2
            + '","name":"hsync_x","password":"'
            + PASSWORD
            + '","direction":"download-only","creator_cid":"'
            + CREATOR
            + '","creator_fingerprint":"'
            + FINGERPRINT
            + '"}'
        ).encode()
        text = INVITE_PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")
        with pytest.raises(InviteError):
            decode_invite(text)

    @pytest.mark.parametrize(
        ("field", "value", "reason"),
        [
            ("name", "not_a_share", "invalid_name"),
            ("direction", "sideways", "invalid_direction"),
            ("creator_cid", "bad", "invalid_creator_cid"),
            ("creator_fingerprint", "zz", "invalid_fingerprint"),
            ("password", "short", "invalid_password"),
            ("code", "abc", "invalid_code"),
        ],
    )
    def test_invalid_fields_are_rejected(self, field, value, reason):
        payload = self._payload()
        payload[field] = value
        with pytest.raises(InviteError) as exc:
            decode_invite(self._raw(payload))
        assert exc.value.reason == reason

    def test_a_qr_matrix_is_available_for_the_invite(self, tmp_path):
        from hsync_desktop.temporary_share.invite import qr_available, qr_matrix

        session = _session(_host_plan("download-only"), tmp_path)
        text = encode_invite(session)
        assert qr_available() is True
        matrix = qr_matrix(text)
        assert matrix and len(matrix) == len(matrix[0])

    def test_an_open_share_still_has_an_invite(self, tmp_path):
        session = _session(_host_plan("download-only", password=""), tmp_path)
        plan = decode_invite(encode_invite(session))
        assert plan.password == ""
        assert plan.creator_cid == CREATOR
        assert plan.creator_fingerprint == FINGERPRINT


class TestSessionLifecycle:
    def _in_place(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        folder = home / "Shared Folder"
        folder.mkdir()
        cache = tmp_path / "cache"
        from hsync_desktop.temporary_share.session import create_session_in_place

        session = create_session_in_place(
            _host_plan("download-only"),
            folder,
            creator_cid=CREATOR,
            creator_fingerprint=FINGERPRINT,
            home=home,
            cache_root=cache,
        )
        return session, home, cache, folder

    def test_in_place_keeps_the_user_folder(self, tmp_path):
        session, home, cache, folder = self._in_place(tmp_path)
        assert session.folder == folder.resolve()
        assert session.folder_owned is False
        assert stat.S_IMODE(session.state_dir.stat().st_mode) == 0o700
        assert stat.S_IMODE(session.marker_path.stat().st_mode) == 0o600
        assert PASSWORD not in session.marker_path.read_text()

        cleanup_session(session, home=home)
        assert folder.exists()
        assert not session.state_dir.exists()
        assert not session.marker_path.exists()

    def test_receive_folder_is_created_and_kept(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        cache = tmp_path / "cache"
        from hsync_desktop.temporary_share.session import create_receive_session

        folder = home / "Downloads" / "HSYNC 2026-12-12 10-00"
        session = create_receive_session(
            _host_plan("download-only"),
            folder,
            creator_cid=CREATOR,
            creator_fingerprint=FINGERPRINT,
            home=home,
            cache_root=cache,
            create=True,
        )
        assert session.folder_created is True
        assert folder.is_dir()
        cleanup_session(session, home=home)
        assert folder.is_dir()
        assert not session.state_dir.exists()

    def test_file_snapshot_copies_and_is_removed(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        cache = tmp_path / "cache"
        source = tmp_path / "original.txt"
        source.write_bytes(b"original")
        from hsync_desktop.temporary_share.session import create_file_session

        plan = TemporarySharePlan(
            role="host",
            direction="upload-only",
            password=PASSWORD,
            selection_mode="files",
            source_paths=(source,),
        )
        session = create_file_session(
            plan,
            creator_cid=CREATOR,
            creator_fingerprint=FINGERPRINT,
            home=home,
            cache_root=cache,
        )
        assert session.folder_owned is True
        assert session.owned_root is not None
        assert (session.folder / "original.txt").read_bytes() == b"original"
        assert source.read_bytes() == b"original"
        cleanup_session(session, home=home)
        assert source.read_bytes() == b"original"
        assert not session.owned_root.exists()
        assert not session.state_dir.exists()

    def test_snapshot_flattens_duplicate_names(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        cache = tmp_path / "cache"
        left = tmp_path / "left" / "same.txt"
        right = tmp_path / "right" / "same.txt"
        left.parent.mkdir()
        right.parent.mkdir()
        left.write_bytes(b"left")
        right.write_bytes(b"right")
        from hsync_desktop.temporary_share.session import create_file_session

        plan = TemporarySharePlan(
            role="host",
            direction="upload-only",
            password=PASSWORD,
            selection_mode="files",
            source_paths=(left, right),
        )
        session = create_file_session(
            plan,
            creator_cid=CREATOR,
            creator_fingerprint=FINGERPRINT,
            home=home,
            cache_root=cache,
        )
        assert (session.folder / "same.txt").read_bytes() == b"left"
        assert (session.folder / "same (2).txt").read_bytes() == b"right"

    def test_snapshot_rejects_symlinks(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        cache = tmp_path / "cache"
        real = tmp_path / "real.txt"
        real.write_bytes(b"data")
        link = tmp_path / "link.txt"
        os.symlink(real, link)
        from hsync_desktop.temporary_share.session import SessionError, create_file_session

        plan = TemporarySharePlan(
            role="host",
            direction="upload-only",
            password=PASSWORD,
            selection_mode="files",
            source_paths=(link,),
        )
        with pytest.raises(SessionError):
            create_file_session(
                plan,
                creator_cid=CREATOR,
                creator_fingerprint=FINGERPRINT,
                home=home,
                cache_root=cache,
            )
        assert not list((home / "HSYNC Sessions").glob("HSYNC *"))

    def test_cleanup_refuses_a_replaced_state_root(self, tmp_path):
        session, home, cache, folder = self._in_place(tmp_path)
        session.state_dir.rmdir()
        session.state_dir.mkdir()
        with pytest.raises(UnsafeCleanup):
            cleanup_session(session, home=home)
        assert folder.exists()
        assert session.state_dir.exists()

    def test_orphan_discovery_and_cleanup_keep_the_user_folder(self, tmp_path):
        session, home, cache, folder = self._in_place(tmp_path)
        from hsync_common.filelock import lock_path_for

        from hsync_desktop.temporary_share.session import (
            cleanup_orphan,
            update_marker_phase,
        )

        locks = session.state_dir / "locks"
        locks.mkdir()
        lock_path = lock_path_for(locks, str(session.folder))
        lock_path.write_text("")
        update_marker_phase(session, "stopped")
        orphan = discover_orphans(cache, home=home)[0]
        assert orphan.folder_owned is False
        assert orphan.deletable is True
        cleanup_orphan(orphan, home=home)
        assert folder.exists()
        assert not session.state_dir.exists()
        assert not session.marker_path.exists()

    def test_snapshot_orphan_cleanup_removes_the_owned_root(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        cache = tmp_path / "cache"
        source = tmp_path / "source.txt"
        source.write_bytes(b"data")
        from hsync_common.filelock import lock_path_for

        from hsync_desktop.temporary_share.session import (
            cleanup_orphan,
            create_file_session,
            update_marker_phase,
        )

        plan = TemporarySharePlan(
            role="host",
            direction="upload-only",
            password=PASSWORD,
            selection_mode="files",
            source_paths=(source,),
        )
        session = create_file_session(
            plan,
            creator_cid=CREATOR,
            creator_fingerprint=FINGERPRINT,
            home=home,
            cache_root=cache,
        )
        locks = session.state_dir / "locks"
        locks.mkdir(exist_ok=True)
        lock_path_for(locks, str(session.folder)).write_text("")
        update_marker_phase(session, "stopped")
        orphan = discover_orphans(cache, home=home)[0]
        assert orphan.folder_owned is True
        cleanup_orphan(orphan, home=home)
        assert not session.owned_root.exists()
        assert source.read_bytes() == b"data"

    def test_default_receive_folder_naming_and_collision(self, tmp_path):
        from hsync_desktop.temporary_share.session import suggested_receive_folder

        parent = tmp_path / "Downloads"
        parent.mkdir()
        first = suggested_receive_folder(parent=parent)
        assert first.name.startswith("HSYNC ")
        first.mkdir()
        second = suggested_receive_folder(parent=parent)
        assert second != first


class TestEngineArgs:
    @pytest.mark.parametrize(
        ("creator_direction", "host_direction", "writes_flag"),
        [
            ("upload-only", "upload-only", "--allow-unauthenticated-writes"),
            ("download-only", "download-only", "--allow-unauthenticated-writes"),
            ("bidirectional", "bidirectional", "--allow-unauthenticated-writes"),
        ],
    )
    def test_host_args_follow_the_direction(
        self, tmp_path, creator_direction, host_direction, writes_flag
    ):
        session = _session(_host_plan(creator_direction, password=""), tmp_path)
        args = build_temporary_share_args(session)
        assert "--temporary-host" in args
        assert args[args.index("--sync-direction") + 1] == host_direction
        assert "--temporary-creator-cid" not in args
        assert writes_flag in args
        for flag in ("--no-delta", "--no-serve-peer-blocks", "--no-fetch-from-peers"):
            assert flag in args

    @pytest.mark.parametrize(
        ("creator_direction", "participant_engine", "writes_flag"),
        [
            ("upload-only", "download-only", "--allow-unauthenticated-p2p"),
            ("download-only", "upload-only", "--allow-unauthenticated-writes"),
            ("bidirectional", "bidirectional", "--allow-unauthenticated-writes"),
        ],
    )
    def test_joiner_args_map_the_direction(
        self, tmp_path, creator_direction, participant_engine, writes_flag
    ):
        plan = TemporarySharePlan(
            role="joiner",
            direction=creator_direction,
            password="",
            share_name="hsync_" + "0123456789abcdef" * 2,
        )
        session = _session(plan, tmp_path)
        args = build_temporary_share_args(session)
        assert "--temporary-host" not in args
        assert args[args.index("--temporary-creator-cid") + 1] == CREATOR
        assert "--never-master" in args
        assert args[args.index("--p2p-trust") + 1] == "strict"
        assert args[args.index("--sync-direction") + 1] == participant_engine
        assert writes_flag in args

    @pytest.mark.parametrize("direction", ["upload-only", "download-only", "bidirectional"])
    def test_every_mode_keeps_deletions(self, tmp_path, direction):
        session = _session(_host_plan(direction), tmp_path)
        args = build_temporary_share_args(session)
        assert "--allow-deletions" not in args
        assert args[args.index("--deletion-policy") + 1] == "keep"

    def test_the_passphrase_is_never_in_argv(self, tmp_path):
        session = _session(_host_plan("download-only"), tmp_path)
        assert PASSWORD not in " ".join(build_temporary_share_args(session))

    def test_profile_isolates_state_and_carries_the_secret(self, tmp_path):
        session = _session(_host_plan("download-only"), tmp_path)
        profile = build_launch_profile(session)
        assert profile.env["HSYNC_STATE_DIR"] == str(session.state_dir)
        assert profile.env["HSYNC_LOCKS_DIR"] == str(session.state_dir / "locks")
        assert profile.p2p_passphrase == PASSWORD
        assert PASSWORD not in repr(profile)

    def test_open_profile_has_no_secret(self, tmp_path):
        session = _session(_host_plan("download-only", password=""), tmp_path)
        assert build_launch_profile(session).p2p_passphrase is None


class TestMarkerPhases:
    def _session(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        folder = home / "Shared"
        folder.mkdir()
        cache = tmp_path / "cache"
        from hsync_desktop.temporary_share.session import create_session_in_place

        return (
            create_session_in_place(
                _host_plan("download-only"),
                folder,
                creator_cid=CREATOR,
                creator_fingerprint=FINGERPRINT,
                home=home,
                cache_root=cache,
            ),
            home,
            cache,
        )

    def test_marker_lives_in_the_temporary_shares_subdirectory(self, tmp_path):
        session, home, cache = self._session(tmp_path)
        assert session.marker_path.parent == cache / "temporary-shares"
        record = json.loads(session.marker_path.read_text())
        assert record["version"] == 2
        assert record["folder_owned"] is False
        assert record["launch_phase"] == "allocated"

    def test_an_unverified_record_is_not_deletable(self, tmp_path):
        session, home, cache = self._session(tmp_path)
        from hsync_desktop.temporary_share.session import update_marker_phase

        update_marker_phase(session, "client_started")
        orphan = discover_orphans(cache, home=home)[0]
        assert orphan.deletable is False


class TestRecoveryContinue:
    def _orphan(self, tmp_path, password=PASSWORD):
        home = tmp_path / "home"
        home.mkdir()
        folder = home / "Shared"
        folder.mkdir()
        cache = tmp_path / "cache"
        from hsync_common.filelock import lock_path_for

        from hsync_desktop.temporary_share.session import (
            create_session_in_place,
            update_marker_phase,
        )

        session = create_session_in_place(
            _host_plan("download-only", password=password),
            folder,
            creator_cid=CREATOR,
            creator_fingerprint=FINGERPRINT,
            home=home,
            cache_root=cache,
        )
        locks = session.state_dir / "locks"
        locks.mkdir()
        lock_path_for(locks, str(session.folder)).write_text("")
        update_marker_phase(session, "client_started")
        orphan = discover_orphans(cache, home=home)[0]
        return session, orphan, home, cache

    def test_a_crashed_host_is_continuable_with_a_new_password(self, tmp_path):
        from hsync_desktop.temporary_share.session import adopt_recovered_session

        session, orphan, home, cache = self._orphan(tmp_path)
        assert orphan.continuable is True
        continued = adopt_recovered_session(orphan, home=home, cache_root=cache)
        assert continued.folder == session.folder
        assert continued.plan.role == "host"
        assert continued.plan.direction == "download-only"
        assert continued.plan.password and continued.plan.password != PASSWORD
        assert not session.marker_path.exists()
        assert continued.marker_path.exists()

    def test_an_open_host_stays_open(self, tmp_path):
        from hsync_desktop.temporary_share.session import adopt_recovered_session

        _, orphan, home, cache = self._orphan(tmp_path, password="")
        continued = adopt_recovered_session(orphan, home=home, cache_root=cache)
        assert continued.plan.password == ""


class TestAutoEndMarker:
    def test_marker_and_recovery_keep_the_local_auto_end_option(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        folder = home / "shared"
        folder.mkdir()
        cache = tmp_path / "cache"
        from hsync_common.filelock import lock_path_for

        from hsync_desktop.temporary_share.session import (
            adopt_recovered_session,
            create_session_in_place,
            update_marker_phase,
        )

        plan = TemporarySharePlan(
            role="host",
            direction="upload-only",
            password=PASSWORD,
            auto_end_after_sync=True,
        )
        session = create_session_in_place(
            plan,
            folder,
            creator_cid=CREATOR,
            creator_fingerprint=FINGERPRINT,
            home=home,
            cache_root=cache,
        )
        record = json.loads(session.marker_path.read_text())
        assert record["auto_end_after_sync"] is True
        locks = session.state_dir / "locks"
        locks.mkdir()
        lock_path_for(locks, str(session.folder)).write_text("")
        update_marker_phase(session, "client_started")
        orphan = discover_orphans(cache, home=home)[0]
        assert orphan.auto_end_after_sync is True
        continued = adopt_recovered_session(orphan, home=home, cache_root=cache)
        assert continued.plan.auto_end_after_sync is True
