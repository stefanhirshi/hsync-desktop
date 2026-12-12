# HSYNC Desktop — Decisions

Ecosystem ADRs are SSOT in `hsync-common`
([decisions index](../../hsync-common/llm-wiki/decisions.md) →
`hsync-common/docs/internal/adr/`). This page maps the ADRs that govern the GUI to the
**desktop code**, plus desktop-only rules.

## ADR → desktop code

| ADR | Desktop implementation |
| --- | ---------------------- |
| [0004 desktop-subprocess-contract](../../hsync-common/docs/internal/adr/0004-desktop-subprocess-contract.md) | the whole `engine/` package: CLI args (`cli_args.build_hsync_args`), `--events-json-fd` JSON-Lines stream → Qt signals (`hsync_desktop/engine/process.py::HsyncEngine._handle_event`), stdin commands (`hsync_desktop/engine/process.py::HsyncEngine._send_command`) |
| [0005 protocol-versioning](../../hsync-common/docs/internal/adr/0005-protocol-versioning.md) | `is_binary_version_compatible` (`hsync_desktop/engine/cli.py::is_binary_version_compatible`) + `BinaryVersionProbe` (`hsync_desktop/engine/cli.py::BinaryVersionProbe`) gate the UI on the binary's protocol/app version (resolved asynchronously, cached in QSettings) |
| [0001 server-vs-p2p-modes](../../hsync-common/docs/internal/adr/0001-server-vs-p2p-modes.md) | p2p block in the settings dialog + `p2p`/`server` subcommand selection and master flags in `settings/cli_args.py` |
| [0041 serving-side-status-pass-events](../../hsync-common/docs/internal/adr/0041-serving-side-status-pass-events.md) | `comparison_start`/`comparison_end` events routed to `status_pass_started`/`status_pass_ended` signals (`hsync_desktop/engine/process.py::HsyncEngine`) → `EventsMixin._on_status_pass_started`/`_on_status_pass_ended`, distinct from the preview pair that confirms a sync ([ui.md](modules/ui.md)) |
| [0042 per-device-serving-status](../../hsync-common/docs/internal/adr/0042-per-device-serving-status.md) | `device_status` → `EventsMixin._on_device_status` + `EventsMixin._serving_sync_state` (worst device, never a union), per-file `holders`/`devices` → `FileTransferModel._row_status` ([ui.md](modules/ui.md)) |
| [0043 preview-confirmation-contract](../../hsync-common/docs/internal/adr/0043-preview-confirmation-contract.md) | `preview_skipped`/`preview_warning` → `PreviewStats.skipped_deletes`/`guard_deletes`; the dialog renders the plan, the estimates come from `get_bandwidth_limits` ([ui.md](modules/ui.md)) |
| [0061 applied-sync-plan-events](../../hsync-common/docs/internal/adr/0061-applied-sync-plan-events.md) | `sync_plan_started`/`sync_plan_ended` signals (`hsync_desktop/engine/process.py::HsyncEngine`) → `EventsMixin._on_sync_plan_started`/`_on_sync_plan_ended`; a plan row is applied at once by `EventsMixin._on_file_status` and never feeds the summary, so an applied cycle lists its queue before the first byte ([ui.md](modules/ui.md)) |
| [0056 sync-trash-causal-restore](../../hsync-common/docs/internal/adr/0056-sync-trash-causal-restore.md) | `Sync → Trash…` → `hsync_desktop/main_window/actions.py::ActionsMixin._show_trash_dialog` → `hsync_desktop/trash_dialog.py::TrashDialog`, over `hsync_desktop/engine/cli.py::list_trash`/`::restore_from_trash`/`::empty_trash` (the client's `hsync trash` commands; the GUI never reads the store itself) ([ui.md](modules/ui.md)) |
| [0050 one-fact-per-event](../../hsync-common/docs/internal/adr/0050-one-fact-per-event.md) | `activity` → `activity_changed` (`hsync_desktop/engine/process.py::HsyncEngine._on_activity_event`) → `EventsMixin._on_activity`, an axis of its own next to the link state ([ui.md](modules/ui.md)) |
| [0046 one-log-line-grammar](../../hsync-common/docs/internal/adr/0046-one-log-line-grammar.md) | the panel writes one shape for both producers: `_append_desktop_log` (`hsync_desktop/main_window/ui.py::UiBuildMixin._append_desktop_log`) renders `hsync_common.logger.format_log_line`, `hsync_desktop/log_style.py::_fallback_runs` locates the level with `LOG_LINE_RE`, `hsync_desktop/engine/process.py::HsyncEngine._on_stdout` harvests client errors with it ([ui.md](modules/ui.md)) |

§8 capabilities gating (`--capabilities-json` → `parse_capabilities` →
disable unsupported controls) is realized in
`engine.get_binary_capabilities` (`hsync_desktop/engine/cli.py::get_binary_capabilities`) + `SettingsDialog`
([settings.md](modules/settings.md)).
| [0048 desktop-update-check](../../hsync-common/docs/internal/adr/0048-desktop-update-check.md) | `updates.py` resolves the newest tag from the pinned `releases/latest` redirect (never a download or an install); opt-in via `updates/check_enabled`, entered through `ActionsMixin.schedule_startup_update_check` (immediate, or deferred to the first `MainWindow.showEvent` for a `--minimized` tray start) / `_check_for_updates`, on `AsyncProbe`; `updates.record_check(..., automatic=…)` keeps the manual answer out of the scheduling key `updates/last_auto_check` and `ActionsMixin._offer_cached_update` reminds from the cached release without a request ([ui.md](modules/ui.md)) |
| [0058 exclusion-reporting](../../hsync-common/docs/internal/adr/0058-exclusion-reporting.md) | rule provenance in the matcher (`hsync_common/ignore.py::IgnoreMatcher.explain`) → the report walk (`hsync_desktop/file_panel/exclusions.py::scan_exclusions`), the greyed `EXCLUDED` rows (`FileTransferTable.set_show_excluded`/`::set_excluded_entries`, `ui/show_excluded_items`) and the editor preview (`IgnoreMatcher(..., ignore_text=…)`); the row action writes one anchored rule through `settings/ignore_rules.py::update_rules`, gated by `FileTransferTable._ignore_action_state` ([ui.md](modules/ui.md)) |
| [0062 role-transition-drain](../../hsync-common/docs/internal/adr/0062-role-transition-drain.md) | `EventsMixin._begin_comparison(kind)` tracks the producer; comparison ids and group generations gate each burst and an obsolete end is ignored; `_show_preview_summary` revalidates `_comparison_seq` after the modal ([ui.md](modules/ui.md)) |

## Desktop-only rules

- **Sync-state reset is a client operation the GUI only requests**: the
  per-folder state DB is client-owned and guarded by the per-directory
  `InstanceLock`, so the Settings button
  (`hsync_desktop/settings/dialog.py::SettingsDialog._on_reset_state`) never touches it — it
  confirms, sets `reset_state_folder` and closes; `StartMixin._reset_sync_state`
  runs `hsync state reset --folder … --json`
  (`hsync_desktop/engine/cli.py::reset_sync_state`). Gated on
  `supports_subcommand(doc, "state")` and disabled while the sync runs. Rationale
  (and the rejected alternative of deleting the DB from the GUI): the GUI cannot
  see a CLI/service sync on the same folder, so a file-level delete would reset
  state a live process keeps writing.
- **Subprocess contract is the only API**: never import `hsync_client.*`. All
  coupling is through CLI flags + the event stream + stdin commands. New
  capabilities land in the client (and `hsync-common` vocabulary) first; the
  desktop only *consumes* them.
- **Secrets in the OS credential store**: the API/p2p keys live in the platform
  store (Secret Service / Keychain / Credential Manager) through `keyring`;
  `QSettings` keeps only a `keyring::<key>` reference, so a copied profile or
  machine backup carries no usable secret. A legacy value is migrated only after
  the store has read the new entry back, and the machine-keyed Fernet encryption
  stays as the fallback for a host without a store
  (`hsync_desktop/crypto.py::store_secret`).
- **Secrets never on argv**: API/p2p keys are held by the OS credential store at
  rest (`crypto.py`) and reach the client without touching the command line — through
  inherited pipe FDs on POSIX (`--api-key-fd`/`--p2p-key-fd`) and through the
  process environment on Windows
  (`HSYNC_API_KEY` / `HSYNC_P2P_KEY` / `HSYNC_P2P_PASSPHRASE`). Windows cannot
  carry the pipe FDs across `QProcess` + the PyInstaller one-file bootloader
  (`CreateProcess` copies handles but not the C runtime fd table), so the
  transport is chosen by `hsync_desktop/engine/process.py::_IS_WINDOWS` in
  `hsync_desktop/engine/process.py::HsyncEngine.start`. The settings file is
  permission-restricted (`hsync_desktop/settings/cli_args.py::secure_config_file`).
- **Events channel follows the same split**: JSON-Lines events travel on the
  events pipe (`--events-json-fd`) on POSIX and on the child's stderr
  (`--events-json-fd 2` with `SeparateChannels`) on Windows, read by
  `hsync_desktop/engine/process.py::HsyncEngine._on_events_channel_stderr`; stdout
  stays the diagnostic log feed.
- **UI thread discipline**: only signals mutate widgets; long scans run in
  `QObject` workers (`hsync_desktop/file_panel/workers.py::DirectoryScanWorker`). Size signals
  carry an arbitrary-size Python `int` (`Signal(object)`): a share exceeds the
  2 GiB ceiling of a 32-bit `int` signal, and the old `Signal(int)` overflowed
  on large folders. Workers always emit `finished` exactly once (their `run`
  catches unexpected errors, logs them, and finishes in a bare `try/finally`),
  and the panel never destroys a still-running `QThread`: stopping parks it in
  `FilePanel._detached_threads` (`hsync_desktop/file_panel/panel.py::FilePanel._join_thread`)
  until it ends (`hsync_desktop/main_window/lifecycle.py::LifecycleMixin._shutdown` calls
  `FilePanel.stop_background_work` so a live scan cannot outlive the window).
- **Setup wizard is a Settings subset**: the four-mode wizard
  (`wizard/`, [wizard.md](modules/wizard.md)) writes only the keys it owns and
  never redefines CLI/env contracts; advanced options stay in the Settings
  dialog. Its server/rendezvous-server reachability probes and endpoint grammar
  are shared with Settings (`engine/probes.py`, `engine/endpoints.py`), and its
  trust model is TOFU + pin (policy `ask`), never `strict`/`accept-new`.
- **Host fonts, not a bundled typeface**: the GUI follows the desktop's
  configured UI/monospace fonts and text scale
  (`hsync_desktop/fonts.py::apply_system_fonts`; GNOME `gsettings`, KDE `kdeglobals`,
  `QFontDatabase` fallback). No font is bundled: a package is built once and
  host fonts vary, and proprietary system fonts cannot be redistributed. The
  Linux `QT_QPA_PLATFORMTHEME=generic` harden stays (the GTK3 theme aborts
  against the bundled GLib); the host `gsettings` probe drops `LD_LIBRARY_PATH`
  and the other bundled-library overrides (`hsync_desktop/host_env.py::host_env`)
  so it loads the host GLib. The global
  **Font size** preference (`appearance/font_scale`,
  `standard` default / `compact`) scales the resolved UI and monospace bases
  once, so every derived font follows; the file table has no separate size knob.
- **No placeholder role indicator**: the p2p role icon/text stay hidden until
  the election has decided the role (`_role_known`); a dashed "unknown" glyph
  read as an unfinished state. The primary icon is theme-aware
  (`currentColor` + the system accent).
- **i18n completeness**: every user string must exist in all locales
  (`hsync_desktop/locales/{en,it,de,es,fr,pt,zh,ru,nl,pl,ja}.py`); look up via `i18n.tr`.
- **Help → Documentation opens the docs index**: `docs_links.DOCS_INDEX` is the
  end-user documentation landing page (`docs/README.md`), while
  `docs_links.CONNECTION_MODES` (`docs/choose-connection.md`) is the mode chooser the
  wizard's mode step and its "Not sure?" dialog link to. Keeping the two
  constants distinct stops the Help entry from landing on a guide page; guarded
  by `tests/test_docs_links.py::test_docs_index_is_the_documentation_landing_page`.
- **One in-app help link per context, leading to this repository's docs**: each
  Settings tab carries a single link above its first group
  (`docs_links.SETTINGS_TAB_GUIDES`) to its own guide (`docs/settings-<tab>.md`),
  and those guides are the one place where the fields are documented
  (`docs/configuration.md` is their hub). A per-group link repeated one
  destination; the previous targets (`hsync-server`/`hsync-rendezvous`
  `getting-started.md`) were component *installation* guides, which say nothing
  about the field in front of the user. F1 opens the current tab's guide through
  a dialog-scoped action, while the main window keeps F1 on `DOCS_INDEX`. The
  pages stay English-only (workspace language policy) while the link labels and
  the per-field tooltips (`tip.*`, one per field) are localized, so the help next
  to a field is already in the user's language. The link is a `QLabel#helpLink`
  with a leading `help-about` glyph, never an icon-only control (link purpose,
  WCAG 2.4.4), and it keeps its natural one-line height (`QSizePolicy.Maximum`),
  so a tall dialog layout cannot turn it into an empty gap. Guarded by
  `tests/test_docs_links.py::test_the_settings_guides_are_pages_of_this_repository`
  and `tests/test_settings_dialog_ui.py::TestTheHelpShortcut`.
- **User docs keep one role per page**: `docs/concepts.md` only defines the GUI
  vocabulary and links to the client docs for depth; `docs/troubleshooting.md`
  owns the symptoms (the run-time warnings stay in `docs/warnings.md`); `docs/faq.md`
  answers in two or three lines and links to the page owning the procedure.
  Settings and procedures are never restated in a second page.
- **Deletion protection is described as a skipped cycle**: the guard skips only
  the unconfirmed deletions of that cycle and the sync keeps running, so
  `notif.sync_paused_title`/`notif.sync_paused_msg` say "deletions skipped" (never
  "paused" or "guard"); guarded by
  `tests/test_locales.py::test_sync_paused_warning_describes_the_skipped_cycle`.
- **Capability-gated, not version-sniffing**: prefer the capabilities doc over
  parsing `--help`/version strings to decide which controls to show (§8).
- **Non-blocking startup probes**: the bundled binary's version is resolved
  asynchronously (`BinaryVersionProbe`, `hsync_desktop/engine/cli.py::BinaryVersionProbe`) and both probes are
  cached in `QSettings` keyed by the binary `(path, size, mtime_ns)`; a probe
  must never block the GUI startup path.
- **Every blocking probe runs off the UI thread**: the client fingerprint
  subprocesses and the server `/health` calls are slow by nature (seconds to the
  configured timeout), so they run on `hsync_desktop/engine/async_probe.py::AsyncProbe` and the
  UI shows a busy state (`common.checking`). Run on the UI thread they freeze the
  window until the timeout, and the desktop environment reports the app as
  unresponsive.
- **Raspberry Pi GUI is arm64-only**: the `rpi` build target ships the
  arm64 (64-bit) binary only. PySide6 publishes no armv7 Linux wheels, so the Qt
  desktop cannot be built for 32-bit armhf; the target documents this instead of
  failing. Cross-builds run in an emulated arm64 container from
  `packaging/rpi/Dockerfile.builder` via `compile.sh --target rpi`. The builder
  pins its build inputs: the privileged `qemu-user-static` binfmt image is
  pulled by digest and Rust is installed from a SHA256-verified,
  version-pinned `rustup-init`. Its base is the official multi-arch
  `python:3.12-bookworm` image (prebuilt CPython), so the arm64 build does not
  compile CPython under qemu-user.
- **Debian packaging** (`compile.sh`, targets `deb`/`deb-all`): a `--onedir`
  freeze staged as a `.deb` reusing the shared packaging machinery
  (`packaging/deb/`, `_semver_to_debian`, `_finalize_deb_stage`,
  `packaging/deb/deb-depends.sh::_inject_shlib_depends`). It installs the GUI
  under `/usr/lib/hsync-desktop`
  with a `.desktop` launcher and hicolor icons, and **bundles the `hsync`
  client** (`_add_data_args`, `_require_bundled_client`), so it declares no
  `hsync-client` dependency. `deb-all` cross-builds amd64 + arm64 in Docker
  (armhf unsupported, as for `rpi`) and compiles the per-arch client inside the
  same container (same glibc).
- **Container builds install the `build` group explicitly** (`rpi`/`deb-all`):
  `poetry install --only main,build`. Under Poetry 2.x (2.3.2, pinned in the
  builder image) a co-present `--with` is ignored inside `--only`, so the
  previous `--only main --with build` silently installed no PyInstaller (exit
  code 0, `pyinstaller` absent on PATH) and the cross-build targets aborted;
  guarded by `tests/test_compile_script.py`.
- **The Windows build needs the ICU library shipped with Windows**: the PySide6
  6.12 win_amd64 wheel ships no ICU DLL, and its `Qt6Core.dll` imports the
  unversioned `icuuc.dll` (the Windows SDK ICU), while PyInstaller 6.22's
  `PyInstaller/utils/hooks/qt/__init__.py` (`QtLibraryInfo.collect_extra_binaries`
  hook) only globs the versioned `icu??.dll` names — so nothing is bundled either way.
  The artifact runs on Windows 10 (1809 or later) / 11 on x64 only, and the
  installer enforces that floor and the absence of an Arm64 build
  (`packaging/windows/hsync-desktop.iss`: `MinVersion`, `ArchitecturesAllowed`);
  Wine/CrossOver fails at load time
  (`Library icuuc.dll … not found`) and is documented as unsupported. Bundling
  `icu*.dll` from `C:\Windows\System32` was rejected: no license to redistribute
  Microsoft binaries, and the ABI must stay the Windows SDK ICU Qt links against.

- **Snap packaging** (`snap/snapcraft.yaml`): classic confinement on `core24`,
  amd64 + arm64, wrapping the prebuilt PyInstaller onefile (the client is bundled
  by the existing build). Classic is required because the app syncs user-chosen
  paths, writes hidden config/autostart entries, reads desktop theming config and
  spawns an engine that binds ports; strict would need `personal-files` and would
  still be limited. The release workflow pins Linux builds to Ubuntu 24.04 and
  asserts the GLIBC floor is ≤ 2.39 (core24's glibc); the onefile must never be
  built on a newer runner. Snaps are published to the store `edge` only after the
  one-time classic review and attached to the GitHub release; `autostart.py`
  uses `snap run` inside a snap.

> New cross-repo decisions: add the ADR in `hsync-common` first, then map it here.

- **Rendezvous trust is selected as a policy (ADR-0035)**: the "Trust rendezvous on
  first use" toggle is replaced by a `p2p_rendezvous_trust` combo
  (`ask`/`accept-new`/`strict`/`none`), forwarded as `HSYNC_RENDEZVOUS_SERVER_TRUST`
  (default `ask`). The pin lives in the client's known-hosts store, not a GUI
  env var: the GUI resolves policy `ask` in its start pre-flight
  (`hsync_desktop/main_window/trust.py::TrustMixin._ensure_trust`) by writing `hsync trust rendezvous-server add`, and both
  trust stores are editable through the "Manage trusted keys" dialog
  (`trusted_keys.py`). The GUI cannot answer the client's terminal prompt, so it
  always sends an explicit policy; the client's SSH-style prompt is terminal-only
  and fails closed without a tty.

- **Rendezvous transport is a selector (`--rendezvous-transport auto|quic|tcp`)**: a
  `p2p_rendezvous_transport` combo (settings dialog + wizard connection page) is
  stored under `p2p/rendezvous_transport` and emitted by
  `hsync_desktop/settings/cli_args.py::_append_p2p_args` as the client's `--rendezvous-transport`
  flag (default `auto`, the shared `hsync_common.constants.RDV_TRANSPORT_DEFAULT`).
  It rides the argument vector, not the env block, because `--rendezvous-transport`
  is a `p2p` subcommand flag (unlike the endpoint/trust settings, which are
  documented env equivalents); the vocabulary is the shared `RDV_TRANSPORTS`, so a
  hand-edited settings value falls back to `auto` instead of being forwarded.

- **The client/desktop version pairing is gated at build time**: `compile.sh`
  `_add_data_args` runs the bundled `hsync-client` binary with `--version` and
  refuses a major/minor drift from `hsync_common.constants::HSYNC_VERSION`, while
  a drift confined to the patch number is tolerated with a warning (the desktop
  ships the engine). The rule lives in `packaging/client-version.sh`
  (`_parse_client_version` / `_client_version_relation`), shared with the
  `deb-all`/`rpm-all` container scripts so every bundling path enforces it; the
  app's runtime check (`hsync_desktop/engine/cli.py::is_binary_version_compatible`) is
  deliberately looser and only warns. A binary that cannot run on the host
  (cross-arch `rpi`) is reported as unverifiable and skipped. Guarded by
  `tests/test_compile_script.py`.

- **Every package is self-contained (client bundled)**: the `deb`/`rpm` targets
  now bundle the `hsync` engine like `native`/`dmg`/`appimage`, so the packages
  no longer declare `Depends:`/`Requires: hsync-client` and need no extra
  package. Host `deb`/`rpm` bundle `CLIENT_BINARY` (verified against
  `HSYNC_VERSION`); `deb-all`/`rpm-all` compile the per-arch client **inside the
  same Docker container** as the GUI (same arch and distro → same glibc; the
  client's `rpi` arm64 binary would not run on Rocky's older glibc), verify it
  against `HSYNC_VERSION` with the same shared gate and stage it
  at `hsync_desktop/bin/hsync` (keeping the platform suffix, i.e. `hsync.exe` on
  Windows, so `find_hsync_binary` finds it). Every client-bundling target
  (`native`, `rpi`, `deb`, `rpm`, `appimage`, `dmg`) calls
  `_require_bundled_client`, which fails the build if no client was staged.
  `find_hsync_binary` (`hsync_desktop/engine/cli.py::find_hsync_binary`) resolves the bundled
  binary against the **package root** (`hsync_desktop/bin`), so it stays correct
  from the `engine/` subpackage and in a frozen onefile/onedir bundle. The `.deb`
  `Depends:` is computed from the payload
  (`packaging/deb/deb-depends.sh::_compute_runtime_depends`: external DT_NEEDED
  → packages via `ldconfig`/`dpkg -S`) instead of a hand-maintained list, which
  had drifted (declared
  bundled libraries, missed `libxcb1`/`libdrm2`/`libwayland-*`); the `.rpm`
  `Requires` carries the RHEL names of that same external set. Guarded by
  `tests/test_compile_script.py`.
- **Per-arch Linux builder base**: PySide6 6.12 ships its aarch64 wheel as
  `manylinux_2_39` (x86_64 as `manylinux_2_34`), so the Debian 12 / RHEL 9 bases
  cannot host the arm64 build. `deb-all` builds amd64 on `python:3.12-bookworm`
  (glibc 2.36) and arm64 on `python:3.12-trixie` (glibc 2.41); `rpm-all` builds
  x86_64 on `rockylinux:9` (glibc 2.34, hence `el9`) and aarch64 on
  `almalinux:10` (glibc 2.39, hence `el10`). The aarch64 packages therefore
  require glibc ≥ 2.39 while the amd64 ones keep their older-distro reach.
- **Settings options are plain form rows; the page keeps one bounded column**:
  every option is a `QFormLayout` row (`hsync_desktop/widgets/forms.py::add_row`): caption in
  the label column, control in the field column, label alignment and field growth
  left to the Qt style hints, so the dialog follows the host OS instead of
  copying one desktop's chrome. The previous right-aligned `switch_row`
  container could leave a short caption hundreds of pixels from its switch, and
  the GNOME-style card ("switch on the row's trailing edge") was rejected as
  DE-specific for a Linux/Windows/macOS app. `hsync_desktop/settings/tab_layout.py::_CenteredColumn`
  caps and centres the content, so a wider window grows the margins, not the
  form. The cap is hard (the same measure in every tab, locale and font size) and
  the rows adapt instead — captions wrap, single actions span both columns, a
  button pair stacks — because a cap that yields to the widest label makes one
  tab stretch while the others stay centred, and which tab that is depends on the
  locale and the system font. The measure does follow an *action button* wider
  than it (`tab_builders.fit_column_width`): a button neither wraps nor elides,
  and Windows' larger system metrics make that reachable at the default font.
  Captions carry no trailing colon (the label column separates them; only
  key/value rows such as the detail panel or the status bar keep one), matching
  the WD OS5 web UI and the modern desktop convention. Switches are kept although
  a checkbox matches a Save/Cancel dialog better (NN/g: a toggle switch should
  take immediate effect); revisit if the dialog ever applies settings instantly.
- **Stop is non-blocking and immediately visible**: the former `HsyncEngine.stop`
  blocked the Qt main thread in `waitForFinished(5000)` (plus `kill()` and 3 s),
  so clicking Stop gave no
  feedback until the child had already exited and the user could think nothing was
  happening. The engine now exposes `request_stop`
  (`hsync_desktop/engine/process.py::HsyncEngine.request_stop`: `SIGTERM` at once, `kill()` after
  a 5 s grace, `stop_timeout` if the child never reports `finished`) for the user
  action, and keeps the blocking `stop_and_wait`
  (`hsync_desktop/engine/process.py::HsyncEngine.stop_and_wait`) for the callers that need the
  process gone before continuing (app quit, retry after an auth error, setup
  wizard). The window shows a `Stopping…` badge, disables Start/Stop/Check-changes
  (tray too) and raises a progress toast at once
  (`hsync_desktop/main_window/start.py::StartMixin._on_stop`,
  `hsync_desktop/main_window/start.py::StartMixin._enter_stopping_ui`), settled by
  `process_finished` or, on the engine's `stop_timeout`, by
  `hsync_desktop/main_window/start.py::StartMixin._on_stop_timeout` with the `notif.stop_timeout`
  warning. Guarded by `tests/test_engine_process.py` and `tests/test_main_window.py`.
- **A warning with a host remedy deep-links to the page that carries the
  commands**: the persistent-warning banner used one link
  (`hsync_desktop/docs_links.py::TROUBLESHOOTING` → `docs/troubleshooting.md`)
  for every engine warning, but the desktop symptom guide never documented the
  file-watcher/inotify limit, whose per-platform commands live in the client
  guide. The target is now chosen per engine source by
  `hsync_desktop/main_window/ui.py::_REMEDY_GUIDE_BY_SOURCE` (a remedy is still
  required, so a cause with nothing to do keeps the generic page):
  `hsync_desktop/docs_links.py::WATCHER_LIMITS` points at
  `hsync-client/docs/troubleshooting.md#the-file-watcher-degrades-to-polling-inotify-limits`,
  and `hsync_desktop/docs_links.py::UPNP_PORT_MAPPING` at the
  `upnp_refused` section of the desktop guide, which tells a refusing router
  from a host firewall dropping the traffic and gives the remedy for each. All
  targets share the `notif.open_guide` label, so no locale key was added.
  Rejected: one link for all warnings (leaves the actionable case on a page
  without the steps) and a new label per target (locale churn for no extra
  clarity). Guarded by `tests/test_docs_links.py` (which also resolves the
  desktop anchor against the page headings) and `tests/test_main_window.py`.
- **Preview and sync are one mechanism with two intents**: *Compare* is
  not an offline comparison — the client cannot plan against an inventory
  without a session — so the action runs the same `--dry-run` as Start and a
  confirmation applies with the same `SYNC` on the already-running process
  (`hsync_desktop/main_window/start.py::StartMixin._begin_start`,
  `hsync_desktop/main_window/actions.py::ActionsMixin._show_preview_summary`). Only
  `_preview_intent` differs: a `start` run keeps *Cancel*/*Synchronize* and the
  empty-plan `SYNC`, a `preview` run offers *Close*/*Sync now* (Close default),
  never applies an empty plan and never sends `SYNC` from that branch. The wait
  is a visible state (`StartMixin._enter_preparing_plan_ui`: progress toast +
  `notif.preparing_plan` marker) instead of a silent one. Restarting the engine
  on accept was rejected: it would re-handshake and could produce a plan
  different from the one the user confirmed. An unattended start never opens the
  dialog (`ActionsMixin._apply_plan_without_dialog`): it applies a plan that deletes
  nothing and otherwise stops with `notif.plan_needs_confirmation`. Whether a
  dry-run is unattended is `_dry_run_unattended`, recorded per dry-run, not the
  run's `_start_is_automatic`: `_retry_after_auth_fix` clears it after the
  credential prompt, so a retried plan is confirmed like a manual one. The apply
  is reported through `_report_result` (toast + OS notification once the window
  is out of focus) and the waiting-plan warning uses the `sync` notification
  category. The action adds no new icon: it reuses the action-bar `view-refresh`
  button. Guarded by `tests/test_preview_summary_dialog.py`,
  `tests/test_main_window.py` and `tests/test_system_tray.py`.
- **One comparison entry point, available in both run states**: the desktop used
  to expose two actions for the same question — *Compare* (stopped only,
  it starts the dry-run) and *Check for changes* (`F5`, running only, it writes
  `PREVIEW` on stdin) — with complementary availability. Under a continuous p2p or
  watch run the engine is almost always started, so the entry a user looks for was
  greyed out most of the time. Both are now one action
  (`hsync_desktop/main_window/start.py::StartMixin._on_preview_changes`) that
  dispatches on `HsyncEngine.is_running`; `StartMixin._can_preview_changes` no
  longer reads the run state, and the menu action owns `F5` plus `Ctrl+Shift+P`.
  The model is the comparison-first one the analog tools use (FreeFileSync/GoodSync
  *Compare*, `rsync --dry-run`), where "what would happen" is the entry point and
  applying it is the second step; the continuous-sync tools (Syncthing) solve the
  same need by keeping the pending set always visible instead. The status bar is the
  second entry point: a `pending`/`pending_other` state makes the sync-state label
  clickable (`EventsMixin._render_sync_state` + `LifecycleMixin.eventFilter`).
  Rejected: keeping the two actions with cross-referencing tooltips (the confusion
  survives), and a preview that compares without an engine (the client cannot plan
  against an inventory without a session). The discrete wording of the merged
  action lives in `UiBuildMixin._update_preview_changes_tooltip`, which pushes one
  string to the menu, the icon-only button and
  `hsync_desktop/system_tray.py::SystemTray.set_preview_changes_tooltip`. Guarded
  by `tests/test_main_window.py` and `tests/test_system_tray.py`.
- **Log viewer font**: the log panel takes a single point off the desktop
  monospace with a 9 pt floor capped at the base
  (`hsync_desktop/fonts.py::log_monospace_font`, via
  `_point_smaller_monospace`'s `cap_floor_at_base`). One point is the step both
  the GNOME and Windows type scales allow for dense secondary text, so Windows'
  Consolas fixed font keeps its size while an 11 pt GNOME base becomes 10 pt; the
  9 pt floor is the smallest size both scales document as readable, and the cap
  keeps the log from outgrowing the monospace under `compact` (base 8 pt). A
  pixel-sized base stays at the OS size. Rejected: a platform-specific rule (the
  same one-point step fits both), a deeper cut with a 7 pt floor (below the
  readable minimum) and a user-facing log-size setting (an extra knob). Guarded
  by `tests/test_fonts.py`.
- **Platform differences that affect sync**: two desktop-side gaps fixed.
  1. The persisted subfolder filter (`sync/filter_path`) was resolved to an
     absolute path before becoming `--subdir`, but the engine treats `--subdir`
     as a **bucket-relative prefix** (`hsync_client/sync.py::_in_subdir_rel`), so
     the filter matched nothing. `_relative_subdir`
     (`hsync_desktop/settings/cli_args.py::_relative_subdir`) now normalises the
     separators, drops `.`/empty components, and **raises** for a non-empty value
     that cannot be bucket-relative (fail closed: an invalid filter must not widen
     the run to the whole bucket); both `_append_filter_args` and
     `build_selection_args` use it, and the Settings dialog blocks an invalid value
     on save. The **light** rule is deliberate: the engine only string-prefixes the
     value (never derives a path from it), and the wire validator would drop
     legitimate local names (`aux`, `a:b`) and re-diverge from the one-shot path.
  2. The whole-system-tree warning only covered the POSIX list. `protected_system_roots`
     /`_is_protected_system_dir` (`hsync_desktop/settings/validators.py`) add macOS
     (`/System`, `/Library`, `/Applications`) and Windows roots from the
     environment (`SystemRoot`/`windir`, `ProgramFiles`, `ProgramFiles(x86)`,
     `ProgramData`), matching a root exactly on Linux and a root or a directory
     inside it, case-insensitively, on Windows/macOS. Still a warning, never a
     block. Guarded by
     `tests/test_cli_args_advanced.py::TestSubdirFilter` and
     `tests/test_wizard_validation.py::TestSystemDirectoryProtection`.
  The cross-platform wire rules — filename validation, case-collision convergence,
  long-path handling, timestamp precision, permission mapping and symlink
  replication — are documented in `docs/platform-limitations.md` and enforced by
  `hsync-common`/`hsync-client`; the Windows-ACL writability check uses `os.access`.
- **One surface for the connection choice**: the two ways of reaching the other
  devices — directly or through a server — are one exclusive decision, so they share
  the **Connection** tab (`ui/settings_dialog.ui` `tabConnection`, layout
  `hsync_desktop/settings/tab_layout.py::reorganize_connection_tab`): a radio pair at the
  top (`mode_direct` / `mode_server`), each with its one-sentence subtitle, and
  below it the selected mode's boxes; the other mode is hidden, its values kept.
  Rationale: an exclusive choice belongs on radio buttons, not on a checkbox whose
  alternative lives in another tab — `docs/choose-connection.md` states the rule (a
  setup uses one or the other) — the page then stays as tall as one mode instead of
  the two, and every field the choice governs stays on the page that makes the
  choice. `SettingsDialog._apply_connection_mode` composes the page's enable axes
  (the selected mode, `_connection_active`, `_unsupported_widgets`), and a field
  validates on its own edit, so a stale value in the hidden half is stored as it is
  and checked when that mode is selected. Persisted as `p2p/enabled`: the key
  already is the mode, so nothing needed to move.

- **Preferences apply as they are made; nothing confirms a form**: the Settings
  window has no OK/Apply/Cancel pair. Every control commits on its own trigger
  (`hsync_desktop/settings/instant_apply.py::SettingsApplier`, one table built by
  `hsync_desktop/settings/dialog.py::SettingsDialog._build_apply_table`), a text field after a
  typing pause (`SettingsApplier.flush` on close catches the last one) and a secret
  only on `editingFinished`, because `hsync_desktop/crypto.py::store_secret` is a
  credential-store write. Rationale: with a form nobody confirms, a change that
  reveals more options (the General tab's *Show advanced options*) closed the
  window before the user could set them — the reported complaint — and a value
  that cannot be applied must say so **next to its field**, not in a modal that
  blocks the rest of the page. Rejected: keeping Apply as a "commit and stay"
  button (a second, ambiguous state for the same form), and reverting a rejected
  value automatically (it deletes what the user is still typing). The window
  therefore closes through its title bar or Esc
  (`SettingsDialog.done`), and `MainWindow` follows each commit live through
  `SettingsDialog.settings_applied` → `StartMixin._on_settings_applied`. Guarded by
  `tests/test_settings_instant_apply.py`, `tests/test_settings_share_check.py` and
  `tests/test_settings_dialog_ui.py::TestNoApplyCancelPair`.

  lost" toast never fires on the transition that made the link silent.
  `EventsMixin._start_link_loss_confirm` arms one shot of
  `hsync_desktop/main_window/events.py::LINK_LOSS_CONFIRM_MS` (three missed presence
  heartbeats, below the master's own liveness hold) and
  `EventsMixin._on_link_loss_confirmed` announces only on expiry, so a client retry or a
  Wi-Fi handover inside the window says nothing; `connected` and a user stop
  (`StartMixin._mark_user_stopped`) cancel it, and a repeated negative status never
  re-arms it. Rationale: positive states are cheap to claim, negative ones are not —
  WebRTC ICE separates the transient `disconnected` from the confirmed `failed` (consent
  expired, RFC 7675), Kubernetes reports `NotReady` only after its grace period of missed
  leases, and Prometheus `for:` keeps an alert `pending` before it fires. A *serving*
  master is stronger still: no peer between cycles is its design
  (`EventsMixin._link_is_resting`), so its `waiting` is never announced and never turns the
  bar offline, before or after the first link; it shows `conn.state.waiting_device` and
  keeps the last computed file-set state, the way Syncthing shows a disconnected device
  with "Last Seen" instead of a notification. Rejected: announcing `waiting` immediately
  and relying on `_link_lost_notified` — the latch de-duplicates one outage but cannot
  tell a resting master from a lost link, so a scheduled sync toasted once per cycle.

- **Sign the macOS bundle last, and keep `--version` usable on Windows.**
  1. PyInstaller signs the `.app` it assembles, but `build_dmg` then merges
     `packaging/macos/Info.plist`, which invalidates the seal — Gatekeeper would
     report the shipped app as *damaged* and the documented right-click → Open
     workaround cannot clear that state. `_macos_sign_app`
     (`compile.sh::_macos_sign_app`) therefore signs the nested engine and the
     bundle (`codesign --force --deep --sign`, ad hoc by default,
     `compile.sh::MACOS_SIGN_IDENTITY` for a Developer ID) as the **last** step
     and verifies the result; `tests/test_macos_bundle.py` guards the ordering and
     the release workflow re-verifies the `.app` inside the produced `.dmg`.
     Notarization stays out of scope (no Apple credentials).
  2. The Windows build is a GUI-subsystem executable, so `print` output from
     `--version`/`--help` reaches nothing and the documented verification step
     silently did nothing. `main.py::_report_early` keeps the plain stream whenever
     one exists (scripting and redirection unchanged), attaches to the parent
     console and reopens `CONOUT$` on Windows (`main.py::_attach_console_stream`,
     gated by `main.py::_stdout_is_usable`) when started from a terminal, and falls
     back to a `QMessageBox` otherwise — the path a `--windowed` macOS `.app` (whose
     `sys.stdout` is `None`) depends on. A subfolder filter saved by an older
     version is rejected on start through
     `hsync_desktop/main_window/start.py::StartMixin._build_run_args`, which warns
     with `settings.invalid_filter_path` instead of raising out of the callback.
  Guarded by `tests/test_main.py`.

- **A sync notification is a burst, not a file**: `file_transferred` fires once per
  file, so the per-download notification it used to raise was a firehose on a first
  copy of a share. `hsync_desktop/notification_batch.py::SyncNotificationBatch`
  coalesces the activity and
  `hsync_desktop/notifications.py::NotificationManager.flush` emits it once: a lone
  download is named, a larger batch is counted, and a batch that moved nothing is
  dropped — the periodic resync runs idle too, so a notification per `sync_complete`
  was a heartbeat every `hsync_common/defaults.py::RESYNC_DEFAULT` telling nothing.
  Rationale: it is the industry pattern for a sync agent (Syncthing announces folder
  completion and never a file, Dropbox/Drive raise one toast per batch and keep the
  detail in their activity list), and a notification is an interruption only news
  deserves. The engine's counters — not the event stream — are the authoritative
  total (a delete or a rename moves no bytes and raises no event), so the batch keeps
  both: names for the single-file wording, and the *deficit* between the cumulative
  reported downloads and the events seen for the number, computed as a running
  difference so a cycle closing after a mid-burst summary cannot count the same files
  twice.
  `SYNC_NOTIFY_MIN_INTERVAL_S` spaces two summaries, because without it a slow trickle
  is still one toast per file, just a few seconds apart. The feed is connected in
  `hsync_desktop/main_window/window.py::MainWindow.attach_notifier`, called once the
  tray exists: the old connection lived in `_connect_signals` behind
  `if self._notifier`, and `main()` builds the window before the notifier, so it never
  ran in the real app. Rejected: a leading-edge toast for a burst's first file (two
  toasts for one burst, and the first announced the wrong count), and batching inside
  `hsync-client` (a new event in the protocol SSOT for information the front-end
  already has). Guarded by `tests/test_notifications.py` and
  `tests/test_main_window.py`.

- **A pause is the user's silence, and the tray is where it belongs**:
  `hsync_desktop/system_tray.py::SystemTray` offers 30 minutes / 1 hour plus a *Resume*
  entry,
  `hsync_desktop/notifications.py::NotificationManager.pause_for` drops the buffered
  batch instead of deferring it (a "12 changes synced" half an hour late is noise) and
  silences errors too — the request is silence, not a filter. The problems badge, the
  log panel and the in-app toasts keep every fact, and
  `SystemTray.show_notifications_paused` retires *Resume* on its own timer so the menu
  can never offer a no-op. Rationale: the master switch belongs to Settings, but
  muting a sync agent for an hour is a momentary intent, and every mainstream client
  exposes exactly that (Dropbox's *Pause notifications*). Rejected: honoring the pause
  by clearing the notifications preference — a temporary silence must not rewrite a
  choice the user made. Guarded by `tests/test_system_tray.py`.

- **A warning is worded here, from the engine's vocabulary — never echoed**: the
  client is English-only, so a `warning_occurred` `message` is a diagnostic sentence.
  The toast, the OS notification and the problems badge render the condition from the
  published `source`/`reason` pair (`hsync_common/protocol/events.py::WarningSource` /
  `::WarningReason`, required and validated on the wire) plus the facts the sentence
  interpolates (`needed`/`limit`, `path`, `count`, `port`, `url`, `fingerprint`,
  `peer_cid`), through `hsync_desktop/warnings.py::warning_text` and
  `hsync_desktop/warnings.py::remedy_text`. Before this, `_on_engine_warning` composed
  `f"{message}\n{remedy}"`: the title and the remedy were translated while the body
  stayed English, so an Italian user read both languages in one toast. The cause also
  had to stop doubling as a presentation flag — `reason="transient"` named three
  different conditions and drove the auto-hide — hence the explicit `transient`
  boolean, one enum member per cause (`inotify_watches` split into
  `_exceeded`/`_near`), and the same treatment for the engine's own literals
  (`notif.engine_*`) and for a link failure (`ui.py::UiBuildMixin._engine_error_text`,
  which reuses `conn.reason.*`). Rejected: translating the client with gettext
  (hundreds of CLI/`hsync-common` strings, and the log is diagnostic English by
  design), and dropping the sentence entirely (the user would lose *what* happened).
  An unknown pair still falls back to the client's sentence, which
  `tests/test_warning_catalogue.py` keeps from happening by pinning the vocabulary
  against the desktop catalogue and the localised placeholder sets.

- **A remedy names only the action, never the condition printed above it**: the toast
  prints the two texts one under the other (`f"{text}\n{remedy}"`). The
  `(source, reason)` pair is what decides *whether* a cause has a remedy:
  `remedy_text` matches `clock`/`clock_unanchored` and `clock`/`clock_mismatch`,
  never the whole `clock` source, because a clock step (`clock_skew`) re-anchors
  the timestamps by itself and prescribing an SNTP server there would contradict
  the sentence it sits under. The clock remedies offer a *search server* or an
  SNTP source on the serving device as the alternative anchor, the same
  vocabulary as every other surface (`tests/test_locales.py` pins it). Guarded by
  `tests/test_warnings.py` and `tests/test_main_window.py`.

- **A `C`/`POSIX` process locale is no language choice**: the interface language `auto`
  (`hsync_desktop/i18n.py::AUTO_LANGUAGE`) used to treat any locale variable as the
  process being "told its locale", `C.UTF-8` included, so a launcher that exports it as
  a placeholder (OS autostart, an IDE, a container, a snap) opened in English while the
  same user got Italian from a terminal. `hsync_desktop/i18n.py::_is_neutral_locale`
  now excludes `C`/`POSIX`/empty from `hsync_desktop/i18n.py::_process_names_a_language`,
  so the machine-wide locale files are consulted. Rejected: keeping `C` as an explicit
  request for English (a user who wants English picks it in Settings, which pins it),
  and propagating the session locale into the autostart entry (it cannot cover an IDE
  or a container). `appearance/language` has a single writer,
  `hsync_desktop/i18n.py::set_language`, so no other appearance commit can store it.
  Guarded by `tests/test_i18n.py::TestSystemWideLocaleFallback` and
  `tests/test_settings_dialog.py::TestLanguageAutoDefault`; the suite keeps the app's
  store in a sandbox by replacing the `QSettings` name held by every `hsync_desktop`
  module (`tests/conftest.py::_install_settings_sandbox`, also for the modules a test
  imports mid-run, via `tests/conftest.py::_SandboxingFinder`), because the native
  backend that `QSettings(org, app)` resolves to on macOS and Windows ignores `setPath`
  (guarded by `tests/test_i18n.py::TestSettingsSandbox`).


## Temporary sharing decisions

- **Fixed-host roles**: the creator is the only eligible coordinator for its run
  (`--temporary-host`, `P2P_ELIGIBLE_MASTER_CID`); joiners use
  `--temporary-creator-cid` + `--never-master` and never promote another device.
  The creator's direction is the shared contract; the invite carries it and the
  host enforces it at the data plane (`hsync-client/hsync_client/temporary.py`).
- **Automatic trust, ephemeral state**: the joiner pins the invite's
  `(CID, bucket, fingerprint)` through the public `trust peer add` subcommand and
  runs `--p2p-trust strict`; there is no TOFU or trust dialog. Each session owns
  an isolated `HSYNC_STATE_DIR`; the launch profile never reads QSettings.
- **User folders are not disposable**: senders share folders in place; receivers
  choose a folder (default `Downloads/HSYNC <date time>`); End removes only
  temporary state/marker and an app-owned selected-files snapshot. File
  selection is limited to send-only roles and copies a snapshot; Exchange uses
  two local replicas.
- **No temporary mutations beyond additions/content edits**: delete, trash,
  rename and permission-only changes are disabled in every temporary mode,
  including Exchange; there is no temporary trash to delete at End.
- **No artificial session lifetime**: a temporary session lasts until the user
  ends it. An opt-in, local “end after a successful sync” switch uses the same
  verified completion evidence; it is never encoded in the invite.
- **Wizard, not a form**: create and join are step-by-step wizards using the
  Setup-wizard direction cards and Settings toggle/reveal controls; the invite
  code is five digits and labels do not advertise a digit count.
- **Local-only end, user data preserved**: stopping is local; no remote wipe.
  End removes temporary state/marker and an app-owned selected-files snapshot only,
  after the client/worker exit is verified. User folders and files remain; Cancel
  or End is the only choice. Unverified stops/orphans keep the data and marker.
- **No preview/apply**: temporary sharing starts continuous P2P immediately; the
  chosen folder or snapshot is user-selected, and the app disclaimer replaces the
  persistent preflight dialogs.
- **Completion evidence**: a prompt requires a complete serving pass, a current
  roster, zero known per-device backlog, non-empty content and a connected remote
  CID not already prompted; identical roster refreshes do not re-arm, a new CID
  does, and self-only/unknown states never prompt.
- **No share name in the UI**: the generated name is bucket/group and invite
  detail only; the main window/banner show the generic localized label, and the
  exact path appears only in operational dialogs.
