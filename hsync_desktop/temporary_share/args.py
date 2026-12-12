# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Engine command line and launch profile for a temporary share.

The creator's direction is the key: the creator's own engine uses it, a
participant uses the complementary direction, and the serving side enforces the
same table. Temporary sessions never use the peer mesh, delta transfer or
symlinks, run continuously over mDNS and, when open, acknowledge exactly the
keyless posture their permitted operations require.

Consumers: ``hsync_desktop.main_window.temporary_share`` (start) and
``hsync_desktop.engine.process.HsyncEngine.start`` (profile application).
"""

from __future__ import annotations

from hsync_desktop.engine.launch import EngineLaunchProfile
from hsync_desktop.temporary_share.model import TemporaryShareSession

__all__ = ["build_launch_profile", "build_temporary_share_args"]


def build_temporary_share_args(session: TemporaryShareSession) -> list[str]:
    """Return the client argv for *session* (no secret, no events fd).

    The events fd and the passphrase fd are appended by the engine at spawn
    time, so the secret never appears here.
    """
    direction = session.engine_direction
    args: list[str] = [
        "p2p",
        "-b",
        session.share_name,
        "-p",
        str(session.folder),
        "--group",
        session.share_name,
        "--sync-direction",
        direction,
        "--no-delta",
        "--no-serve-peer-blocks",
        "--no-fetch-from-peers",
        "--color",
        "always",
    ]

    if session.is_host:
        args.append("--temporary-host")
    else:
        args.extend(
            [
                "--temporary-creator-cid",
                session.creator_cid,
                "--never-master",
                "--p2p-trust",
                "strict",
            ]
        )

    # Temporary sharing never propagates delete/rename/permission-only changes;
    # Exchange is additions and content modifications only.
    args.extend(["--deletion-policy", "keep"])

    if session.plan.is_open:
        # Open mode acknowledges only the posture it needs: a process with no
        # permitted writes takes the keyless-P2P flag, while one that accepts
        # uploads must take the stronger writes flag.
        if _accepts_writes(session):
            args.append("--allow-unauthenticated-writes")
        else:
            args.append("--allow-unauthenticated-p2p")
    return args


def _accepts_writes(session: TemporaryShareSession) -> bool:
    """Whether this run accepts or initiates mutations that need the write opt-in.

    The creator always needs the writes opt-in: an upload-only creator sends
    local content, a download-only creator receives inbound uploads, and an
    exchange creator does both. A participant pushes mutations in upload-only or
    exchange; a download-only participant of a send-only share only reads, so the
    lighter keyless-P2P acknowledgement is correct.
    """
    if session.is_host:
        return True
    return session.engine_direction in ("upload-only", "bidirectional")


def build_launch_profile(session: TemporaryShareSession) -> EngineLaunchProfile:
    """Return the isolated environment and passphrase for *session*.

    ``HSYNC_STATE_DIR`` relocates the device identity, pinned peers, sync state,
    trash and logs; ``HSYNC_LOCKS_DIR`` keeps the instance lock inside the same
    ephemeral state. An open share carries no passphrase at all.
    """
    env = {
        "HSYNC_STATE_DIR": str(session.state_dir),
        "HSYNC_LOCKS_DIR": str(session.state_dir / "locks"),
    }
    return EngineLaunchProfile(
        env=env,
        p2p_passphrase=session.plan.password or None,
    )
