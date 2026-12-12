# Temporary sharing (desktop)

A temporary share is an **ephemeral session**, not a saved profile. One creator
(`host`) owns the only eligible coordinator role; participants join with a
versioned invite. The session state is isolated and removed at End; user-chosen
folders are never deleted by the app.

## Directory model

| Mode | Engine root | Ownership |
| --- | --- | --- |
| Folder in place (sender) | the chosen folder | user-owned; never removed by End |
| Receive/Exchange folder | the chosen folder (created on request) | user-owned; never removed by End |
| Selected files (sender only) | `~/HSYNC Sessions/<date time>/files` | app-owned snapshot; End removes the `<date time>` directory |

Every session also owns `.hsync-desktop-share-<id>` under the user's home (state:
identity, pins, sync DB, locks, trash) and a v2 marker under
`CacheLocation/temporary-shares/<session_id>.json`. The marker carries
`folder_owned`, `owned_root`, `folder_created`, `display_label`,
`selection_mode`, direction, role, creator coordinates and `launch_phase`; it
never contains the password or invite.

`share_name` is always a generated `hsync_<32 hex>` bucket independent of the
folder basename; the UI never shows it.

## Components

| File | Responsibility |
| --- | --- |
| `hsync_desktop/temporary_share/model.py::TemporarySharePlan` | role, direction, password (repr-hidden), optional 5-digit code, selection mode/files, chosen/receive folder, creator coordinates and local `auto_end_after_sync` |
| `hsync_desktop/temporary_share/model.py::TemporaryShareSession` | plan, bucket, engine root, state, marker, creator identity, `folder_owned`, `owned_root`, `display_label`, `folder_created`; `engine_direction` maps a joiner |
| `session.py::create_session_in_place` | validate a user folder and create state + marker; no copy |
| `session.py::create_receive_session` | validate/create the user receive folder and state + marker |
| `session.py::create_file_session` | create `~/HSYNC Sessions/<date time>/files`, write the marker first, snapshot-copy files (`copy2`, case-insensitive suffix, free-space preflight) and roll back on error |
| `session.py::suggested_receive_folder` | `Downloads/HSYNC YYYY-MM-DD HH-MM` with collision suffix |
| `session.py::cleanup_session` / `cleanup_orphan` | remove only state, marker and the app-owned snapshot; user folders are never deleted |
| `session.py::discover_orphans` / `adopt_recovered_session` | v2 recovery; Continue reuses a host folder/state with a fresh invite/password |
| `invite.py::encode_invite/decode_invite` | canonical `hsync-share:v1:` codec; no path, strict CID/fingerprint/name/direction/password |
| `args.py::build_temporary_share_args` | `p2p -p <root> --group <bucket>`, direction mapping, no mesh/delta, `--deletion-policy keep` in every mode |
| `args.py::build_launch_profile` | isolated `HSYNC_STATE_DIR`/locks and the secret; no QSettings |
| `hsync_desktop/temporary_share/dialog.py::FolderSelectionControls` | shared folder/files selector; files only for sending roles; invite/end dialogs remain here |
| `wizard.py::CreateTemporaryShareWizard` / `JoinTemporaryShareWizard` | step-by-step create/join flows with direction `RadioCard`s, Settings `ToggleSwitch` rows, inline password reveal and review |
| `banner.py::TemporaryShareBanner` | generic label, direction, path, participants, Invite/Open folder/End |
| `main_window/temporary_share.py::TemporaryShareMixin` | create/join wizards, start, readiness/invite, completion/auto-end, typed end/quit, recovery, UI lock |

## Engine/profile

`EngineLaunchProfile` starts the client without QSettings: inherited `HSYNC_*`
are removed, only the profile env is inserted, and the passphrase uses the
pipe-fd transport (Windows env). A joiner is pinned through the public
`trust peer add` in the isolated state and runs `--p2p-trust strict`; no TOFU.
The creator publishes an invite only after `temporary_host_ready`, which carries
the live CID and serving fingerprint.

## Direction and mutation policy

| Creator choice | Creator engine | Participant engine | Serving policy |
| --- | --- | --- | --- |
| Send only | `upload-only` | `download-only` | downloads + metadata; no mutations |
| Receive only | `download-only` | `upload-only` | new files/dirs, idempotent same bytes, conflict on different bytes; no downloads |
| Exchange | `bidirectional` | `bidirectional` | additions, directory creation and content modifications only |

All modes keep deletions local (`--deletion-policy keep`, no
`--allow-deletions`). The temporary host denies DELETE, rename, permission-only
changes and tombstone merge in every direction (`hsync-client/hsync_client/temporary.py::temporary_operation_allowed`);
receive-only still stages uploads per submission and publishes with
`hsync-client/hsync_client/utils/fs_ops.py::publish_without_replace` (same bytes idempotent, different
bytes `409 conflict_lost`).

`--sync-direction` selects only the transfer direction; the no-destructive
policy and mDNS-only discovery are properties of the temporary session, not of
the direction. Normal P2P keeps rendezvous and mDNS support.

`file_event_handler.py` suppresses local delete/rename/permission propagation in
a temporary session (editor safe-save hidden-temp renames remain content
modifications). Imports are staged on the destination filesystem
(`<root>/.hsync-import-<id>` or the state `imports/`) and published by rename.

## Lifecycle and cleanup

States: `idle` → `starting` → `running`; unexpected exit → `client_exited`
(Start restarts, End finishes); auth/trust → `blocked` (End only);
`ending`/`cleanup_failed` gate deletion. Stop, End and Quit use the same typed
dialog: Cancel or End; **no delete option for user folders**. End removes
temporary state, marker and only an app-owned selected-files snapshot, then
restores the previous UI/path.

Recovery is offered at launch and never automatic: a kept record blocks
overlapping persistent starts; Delete cleans state/marker/app-owned snapshot only.
A host can Continue with the same folder/state and a new invite.

## Invariants

- One active session per window; Start/Stop/Preview, scoped Send/Receive, trash,
  settings and the share selector are locked; the banner remains the control.
- No user folder or user file is deleted by the app; cleanup only removes
  verified app-owned roots.
- No delete/trash/rename/permission action is available in a temporary session;
  Exchange permits additions/content edits only.
- Paths are shown locally with Open folder; the invite carries no path or name.
- No passphrase in argv, logs, marker, `repr` or message boxes.
