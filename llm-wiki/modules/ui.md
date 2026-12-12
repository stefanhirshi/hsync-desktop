# HSYNC Desktop — UI (window, panels, presentation)

Qt widgets that render engine state. All UI mutation stays on the main thread,
driven by `HsyncEngine` signals (see [engine.md](engine.md)).

## Temporary share surface

`main_window/temporary_share.py::TemporaryShareMixin` adds a **Sync → Temporary sharing**
submenu (Start / Join / End), the persistent
`temporary_share/banner.py::TemporaryShareBanner` below the action bar, the
session state machine, completion prompt, auto-end option and the recovery offer. While a session
is active `_apply_temporary_lock` disables Start/Stop/Preview, scoped
Send/Receive, trash/settings and the share selector; `_begin_start` and
`_open_settings` refuse as a second line of defence, and Stop routes to the typed
end dialog. Drop import is switched to copy-only with symlink/special-entry
rejection via `file_panel/panel.py::FilePanel.set_temporary_drop`.

## main_window/ — MainWindow

`MainWindow` is assembled from responsibility mixins (all sharing `self`):
`window.py` (`MainWindow`, `__init__`, `_connect_signals`), `ui.py`
(UI construction), `events.py` (engine-signal slots), `trust.py`
(trust/pinning + pre-flight), `start.py` (start/stop/compare/pre-flight checks),
`actions.py` (menu actions) and `lifecycle.py` (tray/quit/close/eventFilter).
The mixins suppress `attr-defined` in mypy because they operate on the composed
window's attributes.

| Symbol | Location | Role |
| ------ | -------- | ---- |
| `MainWindow` | `hsync_desktop/main_window/window.py::MainWindow` | top-level window; owns engine + tray; single open `SettingsDialog` (`_settings_dialog`, re-raised on re-open) |
| `_load_ui` | `hsync_desktop/main_window/ui.py::UiBuildMixin._load_ui` | build/compose the central UI |
| `_create_menu_bar` | `hsync_desktop/main_window/ui.py::UiBuildMixin._create_menu_bar` | menus + actions (start/stop/compare/scoped runs/trash/file ops/help) |
| `_connect_signals` | `hsync_desktop/main_window/window.py::MainWindow._connect_signals` | bind every engine `Signal` to a slot |
| `_apply_translations` | `hsync_desktop/main_window/ui.py::UiBuildMixin._apply_translations` | re-translate on language change |
| `_update_peers_label_title` | `hsync_desktop/main_window/ui.py::UiBuildMixin._update_peers_label_title` | status-bar presence title: **Devices** in Direct mode, **Connected users** in Server mode |
| `_update_menu_state` | `hsync_desktop/main_window/ui.py::UiBuildMixin._update_menu_state` | enable/disable actions by run state; a stop in flight (`_stop_requested`) keeps Start/Stop disabled, and the comparison action (menu, action-bar button, tray) comes from `StartMixin._can_preview_changes`, which does not depend on the run state |
| `_on_preview_changes` / `_begin_start` | `hsync_desktop/main_window/start.py::StartMixin._on_preview_changes` / `hsync_desktop/main_window/start.py::StartMixin._begin_start` | the single comparison entry point: stopped → `_begin_start(preview=True)` (Start's gates and dry-run), running → `StartMixin._compare_running_engine`; `_begin_start` records `_preview_intent` (`"start"` \| `"preview"`) so the two entry points cannot drift |
| `_enter_preparing_plan_ui` / `_exit_preparing_plan_ui` | `hsync_desktop/main_window/start.py::StartMixin._enter_preparing_plan_ui` / `hsync_desktop/main_window/start.py::StartMixin._exit_preparing_plan_ui` | the **Preparing the plan…** state: progress toast + log marker, ended by the plan, a failed comparison, a stop or a teardown |
| `_apply_plan_without_dialog` | `hsync_desktop/main_window/actions.py::ActionsMixin._apply_plan_without_dialog` | applies a plan the dialog did not confirm: one with no deletions is applied, a deletable one stops with `_report_plan_needs_confirmation` (the caller routes a deletable plan here only for an unattended run) |
| `_report_plan_needs_confirmation` | `hsync_desktop/main_window/start.py::StartMixin._report_plan_needs_confirmation` | warns (log + notification) that an automatic plan with deletions waits for a manual Preview/Start |
| `_stop_preview_run` | `hsync_desktop/main_window/actions.py::ActionsMixin._stop_preview_run` | Close/Cancel of a dry-run plan: `stop_and_wait` + the stopped UI, never a `SYNC` |
| `_on_stop` / `_confirm_stop_running` / `_enter_stopping_ui` | `hsync_desktop/main_window/start.py::StartMixin._on_stop` / `hsync_desktop/main_window/start.py::StartMixin._confirm_stop_running` / `hsync_desktop/main_window/start.py::StartMixin._enter_stopping_ui` | user Stop: a confirmation while the engine runs (declining changes nothing, `hsync_desktop/widgets/dialogs.py::confirm`), then the non-blocking `HsyncEngine.request_stop` plus the immediate `Stopping…` state (badge, disabled actions, progress toast, log marker). Every caller (button, menu, tray) funnels here |
| `_on_stop_timeout` | `hsync_desktop/main_window/start.py::StartMixin._on_stop_timeout` | `HsyncEngine.stop_timeout`: leave `Stopping…`, restore the stopped UI and warn (`notif.stop_timeout`) |
| `_fit_table_width` | `hsync_desktop/main_window/window.py::MainWindow._fit_table_width` | one-shot startup growth so the file table stays readable (see *Columns*) |
| `_check_auto_sync` | `hsync_desktop/main_window/start.py::StartMixin._check_auto_sync` | queued at startup only when `hsync_desktop/settings/cli_args.py::is_auto_sync_enabled` (`sync/auto_sync`) is on |
| `_on_auto_start` | `hsync_desktop/main_window/start.py::StartMixin._on_auto_start` | runs `_on_start` with `_start_is_automatic` set, so failures and prompts avoid modals on a tray-only window |
| `_quit` | `hsync_desktop/main_window/lifecycle.py::LifecycleMixin._quit` | tray "Quit": confirm while a sync runs, then `_shutdown` |
| `_shutdown` | `hsync_desktop/main_window/lifecycle.py::LifecycleMixin._shutdown` | prompt-free close (stop engine, save geometry, hide tray, quit); shared by the SIGINT handler |

Engine→slot wiring (in `_connect_signals`, `hsync_desktop/main_window/window.py::MainWindow._connect_signals`): `log_received→_append_log`,
`event_error→_on_engine_event_error` (`hsync_desktop/main_window/ui.py::UiBuildMixin._on_engine_event_error`, which logs it as the desktop's own `[EVENT ERROR]` line),
`status_changed→_on_status`, `activity_changed→_on_activity`,
`peers_changed`/`master_changed`, `file_transferred→_on_file_transferred`,
`transfer_failed→_on_transfer_failed`, `transfer_deferred→_on_transfer_deferred`,
`warning_cleared→_on_engine_warning_cleared`,
`sync_paused→_on_sync_paused`,
`file_progress`/`file_renamed`, `folder_size_changed→_on_folder_size`,
`file_panel.share_size_changed→_on_share_size_changed`,
`pairing_needed→_on_pairing_needed` / `fingerprint_changed→_on_fingerprint_changed`,
and `comparison_start`/`comparison_end` (producer `preview` or `serving`) routed
to `_on_preview_started`/`_on_preview_ended` or
`_on_status_pass_started`/`_on_status_pass_ended`.

Rows carry `comparison_id` (or `plan_id` for an applied cycle), so the window
attributes each verdict to its producer and generation instead of inferring it
from the current mode. `EventsMixin._row_belongs_to_active_scope` rejects a row
whose scoped id does not match the active comparison/queue. A serving pass that
starts during a preview does not own the comparison state and its differing
`comparison_id` rows are discarded; a preview that starts during a pass abandons
that pass buffer (`_abandon_comparison`) and then owns the state. A
failed/cancelled preview, or a non-complete serving pass, abandons its partial
rows without `mark_verified`/`stamp_last_check`/`record_cycle_outcome` and
without clearing the stale banner (`file.stale_cancelled` names a pass whose
scope changed mid-run). A scope change (new authority instance, new
generation or membership) invalidates the last verified rows immediately.
The plan dialog sets `self._plan_dialog_open` around `exec()` and the automatic
previews (`_on_connected_refresh`, `_on_sync_completed`,
`_on_files_added_on_disk`) are suppressed while it is open; after the modal the
plan is applied only if `_comparison_seq` is unchanged (`ActionsMixin._show_preview_summary`).
The client's role-transition barrier (ADR 0062) remains the transport-level
backstop.

`error_occurred` is always routed to `_on_engine_error` (`hsync_desktop/main_window/ui.py::UiBuildMixin._on_engine_error`),
which stores the message, mirrors it into the log panel and raises an in-app
error toast through `_notify_error` (an OS notification is sent too, only when a
notifier exists and the window is out of focus). A link failure is the one cause
whose wording already exists: `reason="connection"` carries a
`ConnectionErrorCode`, and `hsync_desktop/main_window/ui.py::UiBuildMixin._engine_error_text`
maps it to the badge's `conn.reason.*` text instead of showing the client's
English exception. Its non-fatal counterpart is
`warning_occurred → _on_engine_warning` (`hsync_desktop/main_window/ui.py::UiBuildMixin._on_engine_warning`):
the same pipeline (log panel + banner + OS notification when unfocused) with
`kind="warning"` and the dedicated `warnings` notification category, never the
error path — the run continues.

**The engine's own sentence never reaches the UI.** `hsync_client` is
English-only, so the structured event's `message` is a diagnostic line: it goes
to the log panel and the wording the user reads is built by the desktop from the
published vocabulary — `source` (`hsync_common/protocol/events.py::WarningSource`)
plus `reason` (`hsync_common/protocol/events.py::WarningReason`) — with the facts
the sentence interpolates (`needed`/`limit`, `path`, `count`, `port`, `url`,
`fingerprint`, `peer_cid`). `hsync_desktop/warnings.py::warning_text` renders the
condition and `hsync_desktop/warnings.py::remedy_text` the advice for the causes
the user can act on (a host kernel limit the user must raise, a router port to
forward); the toast, the OS notification and the badge all use those two, so no
surface ever mixes languages. The two are printed one under the other
(`f"{text}\n{remedy}"` in
`hsync_desktop/main_window/ui.py::UiBuildMixin._on_engine_warning`), so a remedy
names only the action and never restates the condition it sits under, and a cause
that needs no action has none (`clock`/`clock_skew`: the run re-anchored its own
timestamps). An unknown pair
falls back to the client's sentence, a gap `tests/test_warning_catalogue.py`
keeps closed (it also pins the placeholder sets across the locales). A persistent
warning exposes the guide link inside the toast (`notif.open_guide`): a system
notification is not clickable, so the remedy has to stay visible in the window.
The target is the page that carries the remedy's steps, selected per source by
`hsync_desktop/main_window/ui.py::_REMEDY_GUIDE_BY_SOURCE` — the client's limits
section (`hsync_desktop/docs_links.py::WATCHER_LIMITS`) for a degraded watcher,
the port-mapping section (`hsync_desktop/docs_links.py::UPNP_PORT_MAPPING`) for a
refused UPnP mapping — and `hsync_desktop/docs_links.py::TROUBLESHOOTING` for
every other persistent warning, including the ones whose remedy points at a
setting.
The event's explicit `transient` flag instead selects
the `notice` kind: same warning tone, auto-hidden, never a system notification and
never a remedy, because a self-healing condition (dropped events, an unreadable
file recovered by the next scan) is not actionable. The same `notice` rendering
applies to a **quiet notice**: a `(source, reason)` pair whose condition is a
*fact about the path in use* rather than a problem — `p2p_quic`/`direct_unavailable`
(the devices are reached through the data relay) and `upnp`/`upnp_no_gateway` (no
gateway to open a port on: a hotspot, a guest network) — is published with
`transient=true`, so a permanent network characteristic (two peers behind
carrier-grade NAT, a hotspot without IGD) can never park in the badge. A router
that *refused* the mapping (`upnp`/`upnp_refused`) stays a persistent warning
whose remedy is a manual port forward.
The client already deduplicates that stream per `(source, message)` window, and a
warning arriving after an operator stop is logged but not notified. A
*persistent* warning is a state: it is recorded in the problems registry (see
*Problems badge*) and the client retracts it with `warning_cleared` when the
condition heals, so no surface ever reports a problem that is gone.

**"In front" means the app owns the focused window, dialogs included.** The
notification policy (`hsync_desktop/notifications.py::NotificationManager.notify`)
suppresses the OS notification while the app is in front, because the in-app
toast already carries the message; `hsync_desktop/foreground.py::app_in_foreground`
is the single definition, shared with
`hsync_desktop/main_window/actions.py::ActionsMixin._is_window_foreground` (which
decides dialog vs notification for an important result). A modal dialog holds the
focus while it is open, so testing only `window.isActiveWindow()` made the app
look backgrounded and pushed a duplicate notification for something already on
screen; the check walks the `QObject` parent chain instead of
`isAncestorOf` (which reports `False` for a top-level dialog), and a minimised
window is never "in front".

Clicking a notification brings the app forward: `QSystemTrayIcon.messageClicked`
is forwarded as `hsync_desktop/system_tray.py::SystemTray.notification_clicked`
and handled by `hsync_desktop/main_window/lifecycle.py::LifecycleMixin._on_notification_clicked`,
which restores a minimised window, shows a hidden one and raises/activates it.
The same `_bring_to_front` backs the tray Show/Hide entry, so both entries behave
identically. Notification-click reporting depends on the platform: Windows
balloons and macOS notification centre forward it, while some Linux
notification daemons handle the click themselves and never tell the app.

### Sync activity is coalesced

A running sync reports one `file_transferred` event per file, so announcing each
one would be a firehose on a first copy. `hsync_desktop/main_window/events.py::EventsMixin._on_file_transferred`
therefore only *buffers* a download (`NotificationManager.file_downloaded`), and
`hsync_desktop/main_window/window.py::MainWindow.attach_notifier` feeds the engine's
`sync_completed` payload into the same batch (`NotificationManager.cycle_finished`):
a deletion or a rename moves no bytes and raises no per-file event, so the counters
are the only way they reach the notification.

`hsync_desktop/notification_batch.py::SyncNotificationBatch` keeps that policy as a
pure state machine (no Qt, no clock of its own): `SYNC_NOTIFY_QUIET_S` is the trailing
window that ends a burst, `SYNC_NOTIFY_MAX_HOLD_S` a hard ceiling so a stream that
never goes quiet still reports, and the batch counts two things — the files the event
stream named, and the work only the counters could account for (`add_unnamed`). The
second is the *deficit* between the engine's cumulative `downloaded` and the events
seen, plus `deleted`/`renamed`; computing it as a running difference keeps the merge
idempotent, so a cycle closing after a mid-stream summary cannot count the same files
twice. `NotificationManager.flush` emits the batch: a single download is named,
anything larger is counted through `notif.sync_summary`, a batch that moved nothing is
dropped (the periodic resync runs idle too, and a heartbeat is not news), and
`SYNC_NOTIFY_MIN_INTERVAL_S` spaces two summaries so a slow trickle merges instead of
stacking. Errors keep their immediate path and never enter a batch.

`attach_notifier` is the single wiring point, called from `hsync_desktop/main.py::main`
once the tray exists: a notifier built inside the window constructor is replaced
later, and every connection made against it would point at nothing.

### Pausing notifications

`hsync_desktop/system_tray.py::SystemTray` carries a **Notifications** submenu
(`pause_notifications_requested` / `resume_notifications_requested`) offering a
30-minute and a 1-hour pause; `SystemTray.show_notifications_paused` reveals the
*Resume* entry and retires it with its own timer, so the menu never offers a no-op.
`hsync_desktop/main_window/lifecycle.py::LifecycleMixin._on_pause_notifications`
forwards the request to `NotificationManager.pause_for`, which drops the buffered batch
and silences `NotificationManager.notify` — errors included, because a pause is the
user asking for silence. In-app toasts, the problems badge and the log panel are
unaffected, so nothing is actually hidden.

### Menu bar layout

The bar reads **File · Sync · Settings · Help** (File is created first in
`UiBuildMixin._create_menu_bar` so the order is conventional). **Quit** closes
File, never a run menu; **Send now / Receive now** (selection-scoped one-shot
runs) live in Sync with Start/Compare/Stop, not in File; **Setup wizard** is a
Help entry (onboarding is re-runnable, like a Welcome page) instead of a
top-level command.

Inside Sync the order follows the kind of command: the run controls, then the
selection-scoped runs, then **Trash…**, the recovery surface, which closes the
menu instead of sitting among the commands that start work. The sync direction
has **no menu entry**: it is configured only in Settings → Sync
(`hsync_desktop/settings/tab_builders.py::build_sync_tab`, applied by
`hsync_desktop/main_window/start.py::StartMixin._apply_settings_changes` through
`ShareStore.snapshot_active`), and its `settings.sync_direction.*` labels are the
only direction wording: the direction icon tooltip, the share header tooltip and
the preview context line read them too.
**New share…** is the first File entry: a share is a persisted configuration
profile, not a run, and the entry calls
`hsync_desktop/main_window/shares.py::SharesMixin._on_new_share` — the same slot
as the share dropdown, so the two cannot drift. Help keeps About last.
`tests/test_main_window.py::TestMenuConventions` locks all of it.

### System tray menu

`SystemTray` (`hsync_desktop/system_tray.py::SystemTray`) owns the status icon and
the one menu, ordered the way desktop sync agents order it: the **state line**
(`_act_status`, disabled, text from `hsync_desktop/system_tray.py::SystemTray._status_text`
so it follows the link), Show/Minimize, **Open synced folder**
(`tray.open_folder` → `open_folder_requested` →
`hsync_desktop/main_window/actions.py::ActionsMixin._open_share_folder`, enabled only
while the folder exists by `hsync_desktop/main_window/ui.py::UiBuildMixin._update_menu_state`),
the run controls (Start, Stop, Compare), the **Notifications** pause submenu
(*Pausing notifications*), Settings, Setup wizard, About
(`menu.help.about` → `about_requested` → `ActionsMixin._show_about`) and Quit.
Signals are connected in `hsync_desktop/main.py`; every label is a `tray.*`
key except About, which reuses the menu-bar string, and
`SystemTray._apply_translations` re-applies them on a language change.

### Problems badge

`hsync_desktop/problems.py::ProblemRegistry` holds the conditions that still hold, and
`hsync_desktop/main_window/ui.py::UiBuildMixin._refresh_problems_badge` renders them on the
status-bar `QToolButton` (`ui/main_window.ui::problemsBadge`): hidden while the
registry is empty, otherwise a count coloured by the worst kind, a tooltip that
names every entry and a menu whose actions select the log line that reported one
(`UiBuildMixin._reveal_log_line`), plus `problems.dismiss_all`
(`UiBuildMixin._dismiss_problems`). It is wired to the registry's `changed`
signal, so every record/resolve repaints it, and `_apply_translations` re-renders
it on a language change.

The menu is also the one place a problem can be **acted on**:
`UiBuildMixin._confirm_empty_folder_deletion` appears when the
`deletion_guard_outgoing` entry stands, asks once (default and Esc keep the
files), and on confirmation sends
`hsync_desktop/engine/process.py::HsyncEngine.allow_empty_folder_deletion` — the
single fact the emptied-folder guard cannot derive from disk (ADR-0015). A second
incident asks again, because the client consumes the confirmation in the pass it
unblocks.

A problem is keyed by identity, so a repeat updates the entry instead of stacking
it: a failure by bucket-relative path, a warning by the subsystem that reported
it (`source`). A repeat never stacks a second entry.

A **deferral is not a problem**: `EventsMixin._on_transfer_deferred` closes the
row as waiting (`FileTransferTable.mark_deferred`, `TransferStatus.DEFERRED`,
`detail.deferred`) and logs a `WARNING` line, without touching the registry and
without a system notification — the client already parked the path for a
scheduled retry, so the user has nothing to act on. Only a streak that spends its
retry budget escalates, and it arrives through `_on_transfer_failed`.

Each problem carries its own lifetime —
`EventsMixin._on_transfer_failed` records a failure and `_on_file_transferred`
resolves it for the same path, `EventsMixin._on_sync_completed` drops them all
when the engine's `failed` counter is zero (the authoritative end-of-cycle
verdict), `_on_sync_paused` records the deletion guard for the cycle that
tripped it (`deletion_guard`, or `deletion_guard_outgoing` for the offline-detected
removals, the side the badge can act on), `_on_no_master_warning` records the missing primary,
`_on_master_conflict` records a prefer-master contest (retracted on the
`takeover` that settles it), `_on_duplicate_identity` records a cloned device
identity (nothing heals it but the user, so it stays until the run ends), and
`UiBuildMixin._on_engine_warning`/`_on_engine_warning_cleared` record and retract
a subsystem condition. A run boundary
(`ActionsMixin._prepare_engine_run`, `EventsMixin._on_process_finished`) clears
the registry: the state described that run.

An entry renders in two places: the menu label is the identity
(`UiBuildMixin._problem_label`: the path plus the error for a failure, the
condition for a warning) and the tooltip adds the detail
(`UiBuildMixin._problem_line`), which is where the localized remedy
(`hsync_desktop/warnings.py::remedy_text`) fits without turning the menu into paragraphs. A
problem carrying a `help_url` also puts `problems.open_guide` in the menu
(`hsync_desktop/docs_links.py::open_docs_link`), so the advice outlives the toast.

Every toast auto-hides (`UiBuildMixin._show_info_banner`: 20 s for
`error`/`warning`, 15 s otherwise), because a toast is a notification and the
state lives in the badge; `_clear_run_toast` keeps the finished run's outcome on
screen until its own timer and clears it when a new run starts. The banner caps
its width and re-fits its label to the height the wrapped text needs at that
width (`UiBuildMixin._position_info_banner`), so a warning plus its remedy is
shown in full instead of clipped at the label's natural-width hint. The
per-file failure notification to the OS is sent once per burst
(`_on_transfer_failed` checks the registry was empty), not once per file.
File-action menu slots: open/open-with/copy-to/rename/trash/
properties (`hsync_desktop/main_window/ui.py::UiBuildMixin._create_menu_bar`).
The trash slot is refused while the share keeps deletions
(`hsync_desktop/settings/cli_args.py::get_deletion_policy`):
`hsync_desktop/main_window/actions.py::ActionsMixin._refresh_file_actions` greys
the File-menu action out, the row menu disables its entry with the
`ctx.trash_inert` tooltip, and `hsync_desktop/file_panel/transfer_table.py::FileTransferTable._trash_many`
refuses with the same message, because the client would remove only the local
copy (the peers keep the file and the next cycle downloads it back).

**Startup run** (`sync/auto_sync`, the Sync-tab *Auto-sync on startup* switch) is
opt-in: the wizard draft starts from `hsync_desktop/config.py::DEFAULT_AUTO_SYNC`
(`hsync_desktop/wizard/model.py::WizardDraft.auto_sync`) and Settings writes the same key, so
`MainWindow.__init__` queues `_check_auto_sync` only when
`hsync_desktop/settings/cli_args.py::is_auto_sync_enabled` is true. The automatic run follows
the manual path (disclaimer → pre-flight gates), except for the file-deletion
confirmation: `hsync_desktop/main_window/start.py::StartMixin._check_deletion_risk` is called
with `interactive=False`, which reports the risk instead of prompting, and
`hsync_desktop/main_window/start.py::StartMixin._report_deletion_risk_needed` surfaces
`notif.deletion_risk_manual` through `_notify_warning` (in-app toast + OS
notification when out of focus) and drops the run. A confirmation nobody was
asked to answer therefore never starts a destructive sync — and a tray-only
`--minimized` launch never raises a modal on a hidden window. The one exception
is an explicit acknowledgement: `deletion_risk.is_acknowledged` (key
`ui/deletion_risk_ack`) covers one folder and one posture, and a covered
configuration lets the automatic run through to the dry-run preview — which
cannot delete anything — while `ActionsMixin._apply_plan_without_dialog` still refuses
to apply a plan that deletes. The same rule
applies to the one-time disclaimer: `hsync_desktop/main_window/start.py::StartMixin._show_disclaimer`
takes `interactive=False`, returns without a dialog and
`StartMixin._report_disclaimer_needed` surfaces `notif.disclaimer_manual`. The
user reviews the settings and presses Start, which prompts interactively as
before.
The confirmation *after* the run is covered by the same rule:
`ActionsMixin._apply_plan_without_dialog` never opens the dialog and stops with
`notif.plan_needs_confirmation` when the plan it computed deletes files (see
*Compare — intent, preparing state, automatic runs*).

### Search (file-list query)

The magnifier/`Ctrl+F` box searches the **current folder's subtree**: a non-empty
query turns the browser's row source into `FileTransferTable._search_items` — every
file under `_current_path` whose **relative path** (file and folder names) contains
the case-folded query, named by that relative path — instead of the level listing.
`current_path/display_name` still resolves, and `FileTransferModel._filtered`
applies `_text_filter` to whatever rows the source produced, which is also how the
query narrows the pending list. `set_text_filter` invalidates the cache and
refreshes, so clearing the field (or closing it) returns to the normal listing;
opening another folder keeps the query and searches there.

A result lives in a subfolder and may not exist locally yet, so double-clicking it
emits `reveal_requested`; `FilePanel._on_reveal_requested` clears the query (or the
pending list), reopens the folder and re-selects the row. The control is collapsible
(`FilePanel._btn_search` + `_search`): closing it clears the query (no invisible
filter); `Ctrl+F`/`Cmd+F` (`StandardKey.Find`, `_focus_search`) opens it and `Esc`
closes it. Empty state: `file.filter_no_match` (with the query) comes first, then
*comparing* / *not compared yet* / *nothing pending*. Keys: `file.filter_placeholder`,
`tip.file_filter` (real chord from `QKeySequence…toString(NativeText)`),
`file.filter_no_match`. Guarded by `tests/test_file_panel.py::TestSearchFilter`.

### Pending scope (share-wide list)

`FileTransferTable.set_pending_scope` swaps the row source: with the scope on,
`refresh_view` builds `_pending_items()` — one row per **file** with
`row_is_change(...)` anywhere in `_transfers`, named by its bucket-relative path
(a folder row would only repeat its children) — and empties `_current_path`, so
`_get_transfer_at_row`'s `current_path/display_name` math resolves exactly like a
folder entry. Columns, filters and actions are the browser's; the name filter
composes, and `pending_count()` is recomputed on every refresh so the button label
cannot disagree with the list it controls (same predicate).

`row_is_change` (`hsync_desktop/file_panel/transfer_table.py::row_is_change`) is the
single definition of pending work: a file row counts when its status is not in
`models.py::RESTING_STATUSES` (`LOCAL`, `SYNCED`, `COMPLETED`, `DELETED`), which is
what "nothing pending" means. `LOCAL` is *unclassified*, not "up to date", so the
empty state says `file.filter_not_compared` before the first comparison
(`FileTransferTable.share_has_classified_rows`).

`navigate_to`/`restore_view` leave the scope first (and still refresh the rows when
the folder path does not move, so the pending rows cannot survive the exit); a
double-click emits `reveal_requested(filepath)` and
`FilePanel._on_reveal_requested` reopens the folder — the share root included —
and re-selects the row. `set_pending_scope` remembers the folder and the selected
display names, so leaving restores both; `FilePanel._on_pending_scope_changed` swaps
the breadcrumb for `file.pending_breadcrumb`, disables back/forward/up and keeps the
button in step when a navigation leaves the list. Empty state: query →
*comparing* (`FilePanel.set_comparing`, driven by
`events.py::EventsMixin._set_comparison_in_flight`) → `file.filter_not_compared` →
`file.pending_empty`. Keys: `file.pending_toggle`, `file.pending_breadcrumb`,
`file.pending_empty`, `tip.pending_toggle`. The button carries a funnel icon
(`hsync_desktop/resources/icons/view-filter.svg`, `icons.py::_FALLBACK_MAP` key
`view-filter`) beside its label, so it reads as a filter. Guarded by
`tests/test_file_panel.py::TestPendingScope`.

**Empty state label**: `hsync_desktop/file_panel/panel.py::FilePanel._sync_filter_state`
owns the single centred message over the rows (`_empty_state_label`, muted
`PlaceholderText` colour, transparent to the mouse) and picks the reason in this
order: a query that matches nothing (`file.filter_no_match`) → a running
comparison (`file.filter_comparing`) → nothing classified yet
(`file.filter_not_compared`) → an empty pending scope (`file.pending_empty`) →
`file.empty_folder` when the folder simply holds nothing. It is shown only with a
share loaded and no row-emitting scan in flight
(`hsync_desktop/file_panel/panel.py::FilePanel._overlay_scan_active`), so a
loading panel never claims to be empty. Guarded by
`tests/test_file_panel.py::TestEmptyFolderState`.

`_on_auto_start` hands the origin over as `MainWindow._pending_start_automatic`
instead of setting `_start_is_automatic` for the duration of the call, because
`_on_start` defers the run by half a second: the flag has to be live when the
deferred continuation and a startup failure are handled, and a manual Start
clears it again.

P2P presence is rendered by `_on_group_presence` from the master's
`GroupPresence` snapshot, stored as `hsync_desktop/group_roster.py::GroupRosterView`
(a thin view that wraps `hsync_common/models/presence.py::GroupPresence` and
derives the counts/device map from it; server mode keeps its two integers). The summary and
tooltip count devices by state, self included. When the link drops the label
reads `–` and the tooltip keeps the last known rows under
`roster.stale_tip`; before any snapshot it reads `roster.unavailable_tip`, so a
stale N/M is never presented as current. The local observer's `self_cid` (carried in the engine event envelope,
not the wire snapshot) marks its own row as *this device*, and the snapshot's
`authority_cid` marks the serving device as *serving*. Labels come from the
roster, are disambiguated with a short CID on collision, sanitized to plain text
(`EventsMixin._clean_label`), and bounded to `ROSTER_DISPLAY_CAP` rows (self and
serving always kept) with a `roster.more` tail. A device reads *up to date* only
from a completed pass with zero pending backlog, never from inventory size.
Server mode keeps `_on_peers` and counts **share accounts** with a live
WebSocket (admins excluded), so its title is "Connected users"
(`label.users`) — two devices on the same account count once.

**Keyboard shortcuts** live only on the menu-bar actions (a context menu cannot
be reached from the keyboard, so it never displays them): `Return`/`Ctrl+O` open,
`F2` rename, `Delete` trash, `Alt+Return` properties, `Ctrl+Shift+C` copy path,
`Ctrl+Alt+C` copy to, `F5` compare, `Ctrl+Shift+S` start, `Ctrl+Shift+P` preview
changes, `QKeySequence.StandardKey.Preferences` settings and `.Quit` quit (Cmd
instead of Ctrl on macOS), `F1` documentation; the log menu shows
`StandardKey.SelectAll` / `.Copy` and lets the view handle them.

Help menu (`hsync_desktop/main_window/ui.py::UiBuildMixin._create_menu_bar`): external links
first (Documentation, Project on GitHub), then a separator, the update check
and **About** last, the conventional position. **About** opens the tabbed
`hsync_desktop/about_dialog.py::AboutDialog` (information, credits and the bundled
`LICENSE`) through `hsync_desktop/main_window/actions.py::ActionsMixin._show_about`; its label is the short
`menu.help.about` text ("About" / "Informazioni"), without the app name. The two external
targets come from `docs_links.py` (`DOCS_INDEX`, `GITHUB_REPO`) and open through
`docs_links.open_docs_link`, which only allows the project HTTPS pages.
`DOCS_INDEX` is the documentation landing page (`docs/README.md`), distinct from
`CONNECTION_MODES` (`docs/choose-connection.md`) that the wizard's mode step links to, so
**Help → Documentation** always starts from the docs index.

### Release update check (ADR-0048)

`hsync_desktop/main_window/actions.py::ActionsMixin.schedule_startup_update_check`
is the single entry point from `hsync_desktop/main.py::main`: a normal launch checks
immediately, while a `--minimized` launch (the OS autostart entry) sets
`_startup_update_check_pending` and defers to the first
`hsync_desktop/main_window/window.py::MainWindow.showEvent`, so a modal never opens
over a background start and the check is not skipped for the whole session.

`hsync_desktop/main_window/actions.py::ActionsMixin.maybe_check_updates_on_startup`
asks `hsync_desktop/updates.py::should_check` (opt-in **and** one request per
`updates.CHECK_INTERVAL_SECONDS`) and probes on `AsyncProbe`; inside the interval it
renders `hsync_desktop/updates.py::cached_latest_version` instead of issuing a request
(`ActionsMixin._offer_cached_update`), so enabling the option right after a manual
check still answers. `ActionsMixin._on_update_checked` records the answer through
`hsync_desktop/updates.py::record_check`; its `automatic` flag decides whether that
answer also spends the interval (`updates/last_auto_check` vs the answer-only
`updates/last_check`), so a Help-menu click never postpones the startup check. The
manual action (`ActionsMixin._check_for_updates`) always answers — newer release,
up to date, or failure.

**Contextual documentation links**: one per context, never one per field or per
group. Each Settings tab carries a single link above its first group
(`hsync_desktop/settings/tab_layout.py::_tab_help_row`), pointing at its own guide
(`hsync_desktop/docs_links.py::SETTINGS_TAB_GUIDES`, ordered like
`hsync_desktop/settings/tab_indices.py`) and labelled `help.settings_*`. The same
help key is a dialog-scoped action (`QKeySequence.StandardKey.HelpContents`, F1):
`hsync_desktop/settings/dialog.py::SettingsDialog._open_tab_guide` opens the
current tab's page, while **Help → Documentation** keeps F1 on the main window (a
window-scoped shortcut, so the two never collide). The wizard's mode step and its
"Not sure?" dialog link to the desktop choose-connection guide
(`help.connection_modes`). They are
`QLabel#helpLink` anchors built by `hsync_desktop/widgets/links.py::help_link`,
keyboard accessible (`LinksAccessibleByKeyboard`), always underlined (WCAG 1.4.1)
and with the URL in the tooltip. Every guide link — the tab rows and the dialog
footers alike — paints the same leading `help-about` glyph in the left inset the
label reserves (`hsync_desktop/widgets/links.py::_HelpLinkLabel.set_leading_icon`,
drawn with `hsync_desktop/icons.py::icon`), so the affordance is identical and never
text-only. The label's vertical size policy is `Maximum`: it keeps the height
`sizeHint` reports at the real width, so a tall layout never hands it the spare
space (a 40 px "one-line" link read as an empty gap). The
Settings dialog re-applies the translated text in
`hsync_desktop/settings/tab_translations.py::apply_translations`.

The dialogs that own a procedure carry the same single link, above their button
box (`hsync_desktop/widgets/links.py::insert_help_link_above`), each to the page
that documents that window: `docs_links.RESET_SYNC_STATE`, `IGNORE_RULES`,
`SECRETS` (the API-key and shared-password prompts), `GROUP_KEY`, `TRUST_STORE`,
`BANDWIDTH_LIMITS`, `COMPARE_PREVIEW`, `SHARES`, and the wizard's connection step
(`SETTINGS_CONNECTION_GUIDE`). They are pinned by
`tests/test_context_help_links.py`. The toast's guide link is the
same widget retargeted at runtime (`hsync_desktop/widgets/links.py::set_help_link_url`): a
persistent engine warning points it at `hsync_desktop/docs_links.py::WATCHER_LIMITS` (the client
guide's file-watcher/inotify section, where the copy-paste host commands are) when
`hsync_desktop/warnings.py::remedy_text` produced a remedy, otherwise at
`hsync_desktop/docs_links.py::TROUBLESHOOTING` (the desktop symptom guide, which links the client
section for the watcher case). Both targets share the `notif.open_guide` label.
Link colours are themed
through `QPalette.Link`/`LinkVisited` in `themes.py`. The labels are
`hsync_desktop/widgets/links.py::_HelpLinkLabel`, whose `sizeHint` reports the wrapped height
at the width the label really has: a word-wrapped rich-text `QLabel` otherwise
claims the height of its document's ideal (very narrow) width — three lines for
one line of text — and the form row keeps that dead space.

### Startup disclaimer

`hsync_desktop/main_window/start.py::StartMixin._show_disclaimer` gates the first start of a
sync. `hsync_desktop/main_window/start.py::StartMixin._build_disclaimer_dialog` offers two
explicit actions with the app icons: **I understand**
(`disclaimer.acknowledge`, default) and **Not now** (`disclaimer.not_now`,
escape button). Closing the window or pressing Esc defers and never
acknowledges, so only the acknowledge button starts the sync. The "don't show
again" checkbox stores `ui/disclaimer_version` =
`hsync_desktop/main_window/start.py::DISCLAIMER_VERSION`; the previous bare boolean
(`ui/disclaimer_accepted`) counts as version 1 through
`hsync_desktop/main_window/start.py::_accepted_disclaimer_version`, so a later wording change
prompts again.

### Pre-flight gates

Before a run starts, `_continue_start_after_disclaimer`
(`hsync_desktop/main_window/start.py::StartMixin._continue_start_after_disclaimer`) chains the
gates in this order: `_check_deletion_risk`, `_check_keyless_p2p`,
`_check_disk_space`, then `_ensure_trust` (`hsync_desktop/main_window/trust.py::TrustMixin._ensure_trust`);
the scoped
Send/Receive path (`main_window/actions.py`) reuses the same checks. The
deletion-risk confirmation (`notif.deletion_risk`) guards the only posture that
can remove a local file, **Receive only** (`sync/direction` = `download-only`;
the client's `_check_deletion_risk` applies the same rule, and a bidirectional
run uploads the local-only files instead), so `_check_deletion_risk`
(`hsync_desktop/main_window/start.py::StartMixin._check_deletion_risk`) returns early for every
other direction and when **Simulation Mode** (`sync/dry_run`) is on or when the
deletion policy is `keep` (`hsync_desktop/settings/cli_args.py::get_deletion_policy`): none of
them can remove a local file, and an automatic startup run must not be dropped
for a risk that cannot materialise. `deletion_risk.folder_has_user_content`
skips the entries the engine ignores (`is_hidden_file` / `is_hidden_dir` /
`.hsynckeep`, the same walk as the client), and `deletion_risk.is_acknowledged`
ends the gate for a folder and posture the user confirmed with the dialog's
checkbox (value
`<DELETION_RISK_NOTICE_VERSION>|download-only|<sha256(folder+posture)[:16]>`).
`SettingsDialog._on_reset_deletion_risk`, under *Advanced → Maintenance*,
removes the key. Simulation Mode makes
every run a preview-only one-shot: `build_hsync_args` emits `--once -n`, so the
client shows the preview and exits instead of parking in the dry-run "wait for a
`SYNC` command" state, where `SYNC` would flip it to a real sync
(`hsync-client` `preview.py`, function `_run_stdin_wait`). For the same reason
`_show_preview_summary` (`main_window/actions.py`) never sends `SYNC` under
simulation: it logs and toasts `preview.simulation_no_changes` and lets the
one-shot process finish.

### Simulation Mode indicator

While `sync/dry_run` is on the window says so everywhere, because the mode is a
setting the user would otherwise have to remember. `_refresh_simulation_state`
(`hsync_desktop/main_window/ui.py::UiBuildMixin._refresh_simulation_state`) is the single refresh point, called from `_apply_translations`
(so a language change re-reads it), from `MainWindow.__init__` and from
`_apply_settings_changes` (`hsync_desktop/main_window/start.py::StartMixin._apply_settings_changes`, the shared post-settings/wizard
hook). It drives:
* `QLabel#simulationBadge` in the bottom bar (`ui/main_window.ui`, `simulation.badge`,
  themed by `QLabel#simulationBadge` in `themes.py`), with the `simulation.tip` tooltip;
* the window title suffix (`simulation.window_title_suffix`) via
  `hsync_desktop/main_window/ui.py::UiBuildMixin._update_window_title`, also used by
  `_on_bucket_detected`;
* the tray tooltip note (`hsync_desktop/system_tray.py::SystemTray.set_simulation`) and the Start
  button hint (`tip.start_simulation`).

The run itself opens with a boundary marker (`_mark_new_run`,
`hsync_desktop/main_window/ui.py::UiBuildMixin._mark_new_run`, called by `_prepare_engine_run`
in `main_window/actions.py`): `simulation.log_start` in Simulation Mode,
`sync.log_start` otherwise. The marker is appended without wiping the panel,
which keeps the previous runs. The preview dialog swaps *Synchronize* for *Close*
(`hsync_desktop/preview_summary_dialog.py::PreviewSummaryDialog`, `simulation=True`), so no
control ever promises an application that cannot happen.

### Preview confirmation — `hsync_desktop/preview_summary_dialog.py::PreviewSummaryDialog`

The dialog is the point where a plan is accepted, so it states the outcome first
and the destructive part in the open:

* **Title**: `preview_summary.title_plan` for a `"start"` intent, and
  `preview_summary.title` for `"preview"` or Simulation Mode — the window title
  must not call a plan that a real sync is waiting on a preview.
* **Summary line** (`lblSummary`): `summary_changes` ("Changes: N") plus the
  transfer volume, from `PreviewStats.action_count` / `transfer_size`.
* **Context line** (`lblContext`, hidden when empty): the scoped path for a
  Send/Receive (`context_scope`), the direction when it is not bidirectional
  (`hsync_desktop/settings/cli_args.py::get_sync_direction` + the
  `settings.sync_direction.*` labels), the Simulation notice, and
  `skipped_deletions` when the policy dropped planned deletions.
* **Warning line** (`lblWarning`, hidden when empty, red with a ``glyph`` for a
  non-colour cue): `warning_guard` (`warning_guard_remote` for `guard_side ==
  "remote"`) when the client reported a plan the mass-deletion guard will pause,
  otherwise the deletion wording: `warning_delete_recoverable` (with the window)
  for the removals on this device, `warning_delete` when there is no trash, and
  `warning_delete_remote` for the copies removed on the other devices — a remote
  removal is never restorable from this device's trash.
* **Details** (`treeDetails`, hidden when the plan is empty): one group per
  non-empty category, destructive first (Deletions, Renames, Downloads,
  Uploads). Rows are paths with their size, renames as `src → dst`, transfers
  largest-first from `PreviewStats.largest`; `more_items` reports what the bounded
  lists do not name (`DETAIL_CAP` deletions/renames, `LARGEST_CAP` transfers).
  Counts and totals are always exact.
* **Estimate**: `estimate` ("≈ {time} at {rate}/s") is computed per direction
  from `hsync_desktop/settings/cli_args.py::get_bandwidth_limits`; with no limit there is no
  number, and the value is approximate by construction (delta transfer can move
  fewer bytes than the plan's sizes).
* **Footnote** (`lblFootnote`): `preview_summary.synced` when some files are
  already aligned.
* **Buttons**: *Cancel* is the default of a real run (applying a plan is never
  the default), *Synchronize* accepts, Simulation Mode keeps *Close* only and a
  plan with no work shows *OK*. With `intent="preview"` (the **Compare**
  action) the pair becomes *Close* (default) + *Sync now*: the run exists to show
  the plan, so applying it is the explicit second click.

The three action-bar buttons carry the same label as their menu entry
(`menu.sync.start` / `menu.sync.stop` / `menu.sync.preview`) next to the icon, and
`_apply_translations` re-labels them on a language change. Stop is also reachable
with `Ctrl+F2` (the desktop-tools "stop the running job" chord; Esc is deliberately
left unbound on the main window).

### Compare — intent, preparing state, automatic runs

`_preview_intent` (set by `StartMixin._begin_start`, `main_window/window.py`) is
the only difference between *Start* and *Compare*: both run the same
gates (`_show_disclaimer`, `_check_deletion_risk`, `_check_keyless_p2p`,
`_check_disk_space`, `_ensure_trust`) and the same dry-run
(`StartMixin._start_preview_run`), and the apply mechanism stays one `SYNC` on the
already-running process (`ActionsMixin._show_preview_summary`).

| Case | `"start"` | `"preview"` |
| ---- | --------- | ----------- |
| empty plan | sends `SYNC` (keeps the dry-run phase armed) | `_stop_preview_run`, reports `preview.no_actions`, never `SYNC` |
| plan accepted | `HsyncEngine.sync()`, run keeps going | `HsyncEngine.sync()`, then the run **stops** after that cycle |
| plan declined | `_stop_preview_run` | `_stop_preview_run` |
| comparison failed (`_comparison_errored`) | `_stop_preview_run`, no report | `_stop_preview_run`, no report |
| Simulation Mode | preview only, never `SYNC` | preview only, never `SYNC` |

An **errored** dry-run is not an empty plan: no file status arrived, so reporting
`preview.no_actions` claimed an answer that never came (and read as a green
"everything is in sync"), while the `SYNC` that promotes the dry-run failed again
with the same cause. `_show_preview_summary` returns before the stats are read,
leaving the engine's own error (`share_missing`, `connection`, …) as the one the
window shows.

**A preview run is one-shot.** Accepting a `"preview"` plan sets
`_preview_run_to_stop` (`hsync_desktop/main_window/actions.py::ActionsMixin._show_preview_summary`)
and `_on_sync_completed` (`hsync_desktop/main_window/events.py`) ends the run with
`_stop_preview_run` once that cycle reports, instead of leaving a daemon the user
never started: "Compare" asks a question, and the window returns to the
stopped state (with the applied-item count reported). An explicit *Start* keeps
the documented continuous behaviour, and an empty plan stops the run too.

The intent is read only while `_is_dry_run_preview` is set, so the `PREVIEW` a
running session answers keeps the sync semantics of the run that started it.

The action lives in the Sync menu, the action bar (the `view-refresh` button) and
the tray: **one** entry, `menu.sync.preview` / `tray.preview_changes`, answering in
both engine states (`StartMixin._on_preview_changes` dispatches on
`HsyncEngine.is_running`). Both menus show its tooltip
(`QMenu.setToolTipsVisible(True)`; Qt hides tooltips in menus by default) and the
menu action owns `F5` plus `Ctrl+Shift+P`, so the plan is reachable from the
keyboard whether the app is stopped or syncing. `UiBuildMixin._update_preview_changes_tooltip`
renders the one sentence the state produces (`tip.preview_changes` while stopped,
`tip.compare_waiting` while running without a link, `sync.state.checking`
during a comparison) and appends `tip.compare_last` when a comparison has
already answered, so a stopped app still shows when the folder was last compared.

`_enter_preparing_plan_ui` covers the interval between the dry-run start and its
plan with a `progress` toast plus `--- notif.preparing_plan ---`; the toast is
kept alive by `EventsMixin._on_status` on `connected` (the previous progress
toast is otherwise hidden there) and removed by `_exit_preparing_plan_ui` from the
plan, a comparison error (`UiBuildMixin._on_engine_error`), a stop
(`_enter_stopping_ui`) and `_reset_ui_stopped`.

An unattended run (`_dry_run_unattended`, set by `_start_preview_run` from
`_start_is_automatic`, see `_on_auto_start`) never shows the dialog:
`ActionsMixin._apply_plan_without_dialog` applies the plan when
`PreviewStats.to_delete == 0` — reported through `_report_result`, so the apply
also reaches the OS while the window is in the tray — and otherwise stops and
calls `_report_plan_needs_confirmation` (category `sync`: a user who muted
connection problems still learns that nothing was applied). The *Apply changes
that delete nothing* setting (`hsync_desktop/settings/cli_args.py::is_auto_apply_enabled`,
`sync/auto_apply`, on by default) extends the same rule to an interactive Start: a
plan that deletes nothing is applied without the dialog, while a deletable plan
and an explicit Preview always open it. It also requires
`hsync_desktop/settings/cli_args.py::has_seen_plan_confirmation`
(`ui/plan_confirmation_seen`), which `_show_preview_summary` sets with
`hsync_desktop/settings/cli_args.py::mark_plan_confirmation_seen` right before it
opens the dialog: the first plan of an installation is always reviewed, so the
default-on setting cannot hide what the dialog reports. The settings-level
deletion gate
(`_check_deletion_risk(interactive=False)`) already refused the
destructive configurations, so this branch only covers deletions the plan itself
introduces. `to_delete` already counts the deletions the mass-deletion guard will
pause (the client emits the rows and only adds `preview_warning`), so
`guard_deletes` is not part of the condition.

`_dry_run_unattended` is per-dry-run on purpose: `_retry_after_auth_fix` clears it
after the credential prompt (the user is present again, so the retried plan is
confirmed like a manual one) and re-enters `_enter_preparing_plan_ui`, which the
restarted dry-run needs to avoid a silent wait.

### Trash

**Sync → Trash…** (`hsync_desktop/main_window/ui.py::UiBuildMixin._act_trash` →
`hsync_desktop/main_window/actions.py::ActionsMixin._show_trash_dialog`) opens
`hsync_desktop/trash_dialog.py::TrashDialog`, the recovery surface for the
deletions this device applied (ADR-0056). The dialog owns no store: listing,
restore (one entry or all of them) and empty go through
`hsync_desktop/engine/cli.py::list_trash` / `::restore_from_trash` /
`::restore_all_from_trash` / `::empty_trash`, i.e.
`hsync trash list|restore|restore --all|empty`, and the dialog only renders
the outcome. Every one of them is a subprocess, so the dialog runs each call on
its own `hsync_desktop/engine/async_probe.py::AsyncCall`: emptying or listing a
large store never blocks the window, the status line shows `app.loading`, and the
action buttons stay disabled until the answer lands. None of those commands takes
the folder lock, so the view opens during a run; a restored file is a plain local
write that the next cycle
propagates (delete-vs-recreate, ADR-0003). The header summarizes **this share**
(the count of the listed rows, `trash.summary`), not the whole device store: a
store-wide figure counted every share and never matched the list.

The **Trash…** menu item itself carries the count when the trash is not empty
(`menu.sync.trash_count`, e.g. *Trash (3)…*): `_menu_sync.aboutToShow` runs
`hsync_desktop/main_window/actions.py::ActionsMixin._refresh_trash_menu_label`,
which lists the active folder's trash through `list_trash` on an
`hsync_desktop/engine/async_probe.py::AsyncCall` (off the UI thread, 5 s cap) and
sets the label from `ActionsMixin._on_trash_count`; an empty trash, a failure or
no active folder keeps the plain `menu.sync.trash`.

The collaborators are injected (`load`/`restore`/`empty`/`restore_all`),
which is what lets `tests/test_trash_dialog.py` drive the dialog without a
subprocess; without `restore_all` the bulk button is not built. The client's own
refusal text is shown verbatim (destination exists, `download-only` folder,
corrupt copy) instead of being re-worded here; a successful empty is worded from
the counts — `hsync_desktop/engine/cli.py::empty_trash` runs
`hsync trash empty --json` and the dialog formats `trash.empty_done` — never from
the client's English stdout. A row whose listing says
`payload_present: false` (the record outlived its bytes) is marked with
`trash.not_restorable` and keeps **Restore** disabled, so the dialog never offers
a command that can only refuse. **Restore all** is one `hsync trash restore --all`
call for the whole list (one subprocess, not one per row) and is enabled while at
least one row still has its copy; the status line splits the counts
(`trash.restore_all_done` / `trash.restore_all_partial` /
`trash.restore_all_none`), and the rows that did not come back are exactly the
ones still listed after the reload. The per-row **Move to
trash** action in the file table is the *system* trash and stays a separate,
unrelated path until the store gains a "park this file" command.

`hsync_desktop/preview_summary_dialog.py::PreviewSummaryDialog` renders
`PreviewStats` as the confirmation of a plan. The warning label states, in one
sentence, the fact the plan cannot: `preview_summary.warning_guard` when the
mass-deletion guard will pause deletions (or `preview_summary.warning_guard_remote`
when what it holds back is a removal this device would send to the others),
`preview_summary.warning_delete` when a deletion cannot be undone,
`preview_summary.warning_delete_recoverable` (with the window) when the
device-local trash keeps the bytes, and `preview_summary.warning_delete_remote`
for the copies removed on the other devices (the tree marks those rows with
`preview_summary.on_other_devices`) — the window comes
from `hsync_desktop/settings/cli_args.py::trash_retention_days`, which reads the
same `HSYNC_TRASH_*` the engine honours (ADR-0056), so the promise can never
drift from the real retention.

### Engine start failure feedback

`_start_engine` (`hsync_desktop/main_window/start.py::StartMixin._start_engine`) wraps
`HsyncEngine.start`: on failure it records the reason emitted through
`error_occurred` and calls `_report_engine_start_failure`
(`hsync_desktop/main_window/start.py::StartMixin._report_engine_start_failure`), which raises a
critical `QMessageBox` (title `notif.error`, body `notif.engine_start_failed`,
the engine reason as informative text). Both start sites use it —
`_continue_start_after_disclaimer` and `_retry_after_auth_fix` — so a start that
cannot launch (missing/incompatible binary, spawn failure) surfaces the dialog
instead of a silent no-op; the caller resets the UI via `_reset_ui_stopped`.

A fatal exit that happens *after* the engine started (`fatal_exit`) is reported by
`_on_fatal_exit` (`hsync_desktop/main_window/events.py::EventsMixin._on_fatal_exit`) through
`_report_engine_stop_failure`, which reuses the same presentation with the body
`notif.engine_stopped` (exit code included) and skips a run the user stopped, a
scoped Send/Receive, and any failure the client already reported through
`error_occurred`. Both helpers delegate to `_report_engine_failure`, so the modal
vs banner + tray policy stays in one place.

### Remote endpoint icon (`_update_path_display`)

`hsync_desktop/main_window/start.py::StartMixin._update_path_display` picks the remote icon from
`QSettings`: server mode (`p2p/enabled` false) → `network-cloud`; direct mode →
always `network-p2p` (the rendezvous does not change the icon). The remote label
carries the other side's identity: in p2p the group name — the CLI default
(`hsync_desktop/config.py::DEFAULT_GROUP`) when the setting is unset, the translated
`No group` label (`label.remote_p2p_no_group`) when the user cleared it — the client's
ungrouped partition — and in server mode the hostname, or `label.remote_server` when
none is configured. The bottom-bar group twin (`ui/main_window.ui` `groupLabel`,
default text `–`) stays **hidden in both modes**: in p2p the group is already the
header remote label, and Server mode has no p2p group, so its `–` placeholder is
never shown. The role
indicator is p2p-only: `_apply_role_visibility`
(`hsync_desktop/main_window/ui.py::UiBuildMixin._apply_role_visibility`) shows it in direct mode
once the election has decided the role (`_role_known`) and hides it entirely in
Server mode and before the election — no placeholder glyph. `_retranslate_role`
renders the primary icon with the theme accent
(`themed_icon("role-master", <Highlight>)`; the SVG uses `currentColor`) and the
secondary icon in the theme text colour; the **Nodo primario/secondario** text
appears only when connected and the role is known
(`hsync_desktop/main_window/events.py::EventsMixin._on_master` + `_on_status`), and the state
resets per engine process (`_prepare_engine_run`).

### Endpoint connectivity badge

The endpoint icon carries a small status dot/glyph, composited onto the base icon
(`hsync_desktop/main_window/ui.py::UiBuildMixin._render_connection_badge`, DPR-aware) so the
header layout is unchanged and the badge survives `_update_path_display` rebuilds. It is
**hidden when healthy** (the bottom status bar already says "Connected") and shows amber
while establishing, red on a loss/problem, grey when the run is stopped. A warning state —
`problem`, `lost` or `stopped` — **replaces** the mode icon with the badge alone
(`hsync_desktop/main_window/ui.py::UiBuildMixin._compose_status_badge`, `replace_base`), so
the p2p/server mode is never visible underneath it; the in-progress amber dot only overlays a
small corner annotation (`hsync_desktop/main_window/ui.py::_STATUS_OVERLAY_DOT_RATIO`) that
leaves the mode icon readable.

`hsync_desktop/main_window/ui.py::UiBuildMixin._derived_connection_badge` is the single
derivation (first match wins): a finished/stopped run is neutral — checked **before**
`_ever_connected`, which `_on_process_finished` resets before the finish-time
`disconnected`; a never-started app is healthy (keeps the endpoint's own tooltip);
`connected` is healthy even with a p2p warning (the `problemsBadge` owns those); a
transport code/`_link_down`/p2p warning is a problem; a serving master with no peer is
`conn.state.waiting_device`
(`hsync_desktop/main_window/events.py::EventsMixin._link_is_resting` — `_p2p_status` reports
connected only with a live peer, so a master is at rest both before and after its first
link); `connecting` or `waiting` before the first link is amber; `waiting`/`disconnected`
after a link is `lost` **only once the confirmation window expired**
(`hsync_desktop/main_window/events.py::EventsMixin._on_link_loss_confirmed`); while it is
pending (`EventsMixin._start_link_loss_confirm` set `_link_loss_pending`), the badge keeps
the searching state because the client is already retrying.

Reasons come from the client's stable code on a connection `error` (`conn.reason.*`,
`hsync_common/protocol/events.py::ConnectionErrorCode`) with precedence over the p2p
problems already in `ProblemRegistry` (`network` → `conn.p2p.offline` first, because a
host with no network explains every other symptom; then `master` →
`conn.p2p.no_master`, `rendezvous` `rendezvous_unreachable`/`rendezvous_token_required`/`rendezvous_untrusted`, `relay`,
and the one-shot `no_peers` override). The tooltip states the localized reason, the
active **discovery channel** (`EventsMixin._on_rendezvous_changed` stores the client's
`plan`, rendered as `conn.discovery.*` with the server list) plus the log/menu hint;
clicking the icon/host opens the
`lifecycle.py::LifecycleMixin.eventFilter` menu (*Show log*, and *Server settings* in Server
Mode). It re-renders from `_set_status_label` (the seam that also covers the finish-time
`disconnected`), `_on_engine_error`, `_problems.changed` and `_update_path_display`.

### Share name next to the folder icon

The active share (bucket) is the user-facing identity, so it labels the local
folder in the action bar — next to the folder icon — as a clickable link
(`hsync_desktop/main_window/start.py::StartMixin._update_path_display`; the name comes from
`hsync_desktop/main_window/start.py::StartMixin._share_display_name`: detected bucket →
`sync/bucket` → folder name). Clicking the name opens the shares menu, or the
configure affordance when there is none
(`hsync_desktop/main_window/shares.py::SharesMixin._on_share_name_clicked`); the
sibling folder icon opens the active share's folder
(`hsync_desktop/main_window/shares.py::SharesMixin._open_active_folder`); the full local path is the
label's tooltip. That tooltip is **intentionally exempt** from the "Show tooltips"
preference (`appearance/tooltips`), which only governs the settings fields. The
window title stays the bare app name (`hsync_desktop/main_window/events.py::EventsMixin._on_bucket_detected`).
The share name is seeded from `sync/bucket` and updated on the client's `bucket`
event (signal `hsync_desktop/engine/process.py::HsyncEngine.bucket_detected`).
Both the name and its tooltip are rendered from the active share's record, so
`_apply_settings_changes` must adopt the flat keys into it first
(`hsync_desktop/shares/store.py::ShareStore.sync_from_flat`) **before** calling
`_update_path_display`; the reverse order leaves the header showing the values
from before the edit (the Settings dialog only writes the flat keys). That
adoption cannot carry a folder another share owns: the store keeps the record's
folder and returns the claiming share, which the window reports on one log line
(`[SHARE] …`) rather than a dialog — switching shares therefore never raises the
folder warning.

### Trust refusal dialogs (SSH-style, no terminal)

`MainWindow` answers the client's trust refusals with dialogs instead of a
terminal (the client keeps retrying on the mDNS path, so the handlers dedupe):

- `_on_pairing_needed` / `_on_fingerprint_changed` (`hsync_desktop/main_window/trust.py::TrustMixin._on_pairing_needed` / `hsync_desktop/main_window/trust.py::TrustMixin._on_fingerprint_changed`)
  build their box through `_trust_prompt` (`hsync_desktop/main_window/trust.py::TrustMixin._trust_prompt`),
  the single warning-box construction (translated title/body, reject as default,
  returns the clicked button *role*), then
  route by `scope`: `master` → `add_peer_pin`/`remove_peer_pin`; `rendezvous`/`server`
  → the helpers returned by `_host_trust_actions` (`hsync_desktop/main_window/trust.py::TrustMixin._host_trust_actions`) (`add_rendezvous_trust`/
  `remove_rendezvous_trust` or `add_server_trust`/`remove_server_trust`). Dedupe is
  `_trust_prompted` `dict[(scope, identity)] → last fingerprint` (`hsync_desktop/main_window/window.py::MainWindow`) via
  `_should_prompt_trust` (`hsync_desktop/main_window/trust.py::TrustMixin._should_prompt_trust`), cleared on start/stop (`hsync_desktop/main_window/window.py::MainWindow`): a
  repeated refusal for the same fingerprint reuses no dialog, a changed one
  re-prompts. A dismissed or ignored dialog never touches the stored pin (the
  host branch acts only on the explicit Trust/Forget buttons).
- `_maybe_offer_restart` (`hsync_desktop/main_window/trust.py::TrustMixin._maybe_offer_restart`) offers to restart a stopped sync after a
  rendezvous/server pin change (those failures are fatal; mDNS refusals are not).
- `_ensure_trust` (`hsync_desktop/main_window/trust.py::TrustMixin._ensure_trust`) is the start
  pre-flight for both hosts: `_pending_trust_checks` collects the
  `_TrustCheck` (`hsync_desktop/main_window/trust.py::_TrustCheck`) entries that still need an
  operator decision (mode/policy/URL apply and the known-hosts store does not yet
  hold `host:port`), then `_run_next_trust_check` probes them one at a time on
  `hsync_desktop/engine/async_probe.py::AsyncProbe` and `_on_trust_probe_done`
  (`hsync_desktop/main_window/trust.py::TrustMixin._on_trust_probe_done`) confirms and pins.
  The run starts only from the `on_ready` continuation, so a refused host
  abandons it — except for an **unreachable search servers**: `_TrustCheck.kind`
  distinguishes the two, and a rendezvous whose fingerprint cannot be read only
  warns (log + the client's own `rendezvous`/`rendezvous_unreachable` banner) and
  continues on the local network (ADR-0045), because that source is optional. The probe never
  runs on the UI thread, and a progress toast (`common.checking`) covers the
  wait. Pins are written to the shared known-hosts stores (no GUI-only
  fingerprint settings).

## trusted_keys.py — TrustedKeysDialog

`TrustedKeysDialog` (`hsync_desktop/trusted_keys.py::TrustedKeysDialog`) lists and edits all three stores via
the `engine` subprocess helpers (never the store files directly): three tabs
(rendezvouss / servers / devices), each a `QTableWidget` + Add/Remove/Refresh. The
`initial_tab` keyword (`rendezvouss` default, or `servers`) selects the opening
tab; the settings dialog passes the tab matching the panel that launched it.
Tabs are filtered by the active mode
(`hsync_desktop/trusted_keys.py::TrustedKeysDialog._apply_mode_tab_visibility`, reading
`p2p/enabled`): p2p shows **Search servers** + **Devices** and hides the server
store; Server mode shows only **Server HSYNC** and hides the p2p stores. When
`initial_tab` is hidden, the dialog falls back to the first visible page. The
server tab is labelled **Server HSYNC** (`trusted_keys.tabs_servers`). The
rendezvous/server tabs share `_HostAddDialog` and `_build_host_tab` (host:port
stores); *Add* supports "read from server" or manual entry. *Read from server*
(`hsync_desktop/trusted_keys.py::_HostAddDialog._read_from_node`) runs the fingerprint probe on
`hsync_desktop/engine/async_probe.py::AsyncProbe` and labels the button `common.checking`
meanwhile. Device *Add* pre-fills
the bucket from `sync/bucket`. The tab/column labels are localized in every
locale (`trusted_keys.tabs_peers` = Devices, `trusted_keys.peer` = Device,
`trusted_keys.fingerprint` = the locale's term for the certificate fingerprint).

The rendezvous/server tabs show host, fingerprint, **source** and **added** date.
The raw client `source` (`cli` / `tofu` / `prompt` / `flag`, from
`hsync-client/hsync_client/known_hosts.py::TRUST_SOURCES`) is humanized by
`hsync_desktop/trusted_keys.py::_source_label` (`trusted_keys.source_cli` …), and the
`first_seen` column is labelled **Added on** (`trusted_keys.first_seen`), not the
SSH jargon "first seen". The devices tab shows device, fingerprint and the
**Added on** date: the client's peer pin store (`hsync-client/hsync_client/pinning.py::PinStore`)
records `{fingerprint, first_seen}` per `(cid, bucket)`, exposed by
`hsync trust peer list --json`.

The devices tab shows
`trusted_keys.capability_missing` when the binary lacks the `trust` subcommand
(`supports_peer_trust`).

## file_panel/ — live transfer view

| Symbol | Location | Role |
| ------ | -------- | ---- |
| `FilePanel` | `hsync_desktop/file_panel/panel.py::FilePanel` | container: table + detail pane + overlay |
| `FileTransferTable` | `hsync_desktop/file_panel/transfer_table.py::FileTransferTable` | `QTableView` showing per-file rows (status/progress/size) |
| `FileTransferModel` | `hsync_desktop/file_panel/transfer_table.py::FileTransferModel` | `QAbstractTableModel` holding the visible rows and rendering each cell on demand |
| `FileDetailPanel` | `hsync_desktop/file_panel/detail_panel.py::FileDetailPanel` | metadata pane for the selected row (path, name, size, modified, status, device coverage, last synced, and for a folder an **Contents** count). For a **folder** (`show_transfer(transfer, folder=…)`) it shows the folder aggregate from `hsync_desktop/file_panel/transfer_table.py::FileTransferTable.folder_summary` — on-disk `size_bytes` sum, newest child mtime, max device coverage, most recent child sync, the aggregated folder status and the item count via `hsync_desktop/file_panel/utils.py::folder_count_text` (the Elements row is hidden for a file) — instead of the directory row's `LOCAL` placeholder, so a synced folder is not reported as "Local" and the size needs no extra filesystem walk (the flat transfer map already holds every scanned file) |
| `ProgressBarDelegate` | `hsync_desktop/file_panel/delegates.py::ProgressBarDelegate` | progress-bar cell rendering |
| `LoadingOverlay` | `hsync_desktop/file_panel/overlay.py::LoadingOverlay` | busy overlay shared by the folder scan and the drag & drop import (the import mode is cancellable) |
| `_confirm_dialog` | `hsync_desktop/file_panel/dialogs.py::_confirm_dialog` | reusable confirm prompt |
| `scan_exclusions` | `hsync_desktop/file_panel/exclusions.py::scan_exclusions` | walk that reports what the ignore rules skip, grouped by rule (skips excluded subtrees) |
| `ExclusionsDialog` | `hsync_desktop/file_panel/exclusions_dialog.py::ExclusionsDialog` | the "What is excluded" report: rule groups with their **total file bytes** in the compact, user-resizable and persisted **Size** column, only the rule pattern bold (`_RuleLabelDelegate` over `rule_label_parts`), groups collapsed on open and expanded by a live filter, path filter, edit-rules button |
| `DirectoryScanWorker` | `hsync_desktop/file_panel/workers.py::DirectoryScanWorker` | off-thread local tree scan |
| `ImportWorker` | `hsync_desktop/file_panel/workers.py::ImportWorker` | off-thread copy/move of the dropped sources, reporting per-item and per-file progress |
| `count_tree` / `copy_tree` | `hsync_desktop/file_panel/import_ops.py::count_tree` / `hsync_desktop/file_panel/import_ops.py::copy_tree` | bounded metadata count and per-file copy behind the import progress |
| `_classify_file` / `format_mtime` | `hsync_desktop/file_panel/utils.py::_classify_file` / `hsync_desktop/file_panel/utils.py::format_mtime` | type/icon + mtime formatting |

The detail pane is a splitter child (`ui/file_panel.ui` `detailPanel`) with a 220 px
floor and a 420 px ceiling, so the user can both shrink and widen it.
`FileDetailPanel.refresh_fonts` (`hsync_desktop/file_panel/detail_panel.py::FileDetailPanel.refresh_fonts`)
re-applies the bold **Proprietà/Properties** title after
`hsync_desktop/fonts.py::reset_widget_fonts` clears every widget font (the reset
otherwise dropped the bold declared in the `.ui`, which only a stylesheet rule
would restore on the reset's re-polish).

The table is a **model/view pair** (`hsync_desktop/file_panel/transfer_table.py::FileTransferModel`
+ `FileTransferTable`): the view computes one `(display_name, transfer,
folder_data)` row per visible folder/file and hands the list to `FileTransferModel.set_rows`;
cells are produced through `QAbstractTableModel.data` roles (Display, Decoration,
Foreground, Font, ToolTip, UserRole for the progress bar), so no per-cell
`QTableWidgetItem` is retained and the rows are virtualized. Column-header sorting
is model-side (`FileTransferModel.sort`): it stays off until the user sorts, and a
refresh re-applies the recorded sort, preserving the user's order across rebuilds.
The sort key is the column's **value, not its display text**
(`hsync_desktop/file_panel/transfer_table.py::FileTransferModel._sort_key`): a formatted string
would sort lexicographically ("9.5MB" > "10.0MB", the localized date string is not
chronological) and the progress column has no display text at all (the bar is
drawn from `UserRole`), so a text sort there was a no-op. Progress, Size, Modified,
ETA and Speed use numeric/epoch keys (a folder's Size key is its on-disk byte sum,
what the cell shows; the item count is in the tooltip); Name, Type, Status and
Direction keep the display string.
`FileTransferTable` keeps the navigation, context-menu, column-visibility/width
and selection logic and exposes `_model` (and `model().display_name(row)`) to
callers that need a row's transfer or display name.

**A folder's Size cell reads bytes**, like a file row (the industry norm: Windows
Explorer, Finder and Dolphin treat "Size" as bytes; only Nautilus puts the item
count there). `FileTransferModel._display_value` (`COL_SIZE`) uses the `size_bytes`
aggregate — the sum of the children's on-disk `size` — while `total_size` stays the
progress denominator (a compressed/in-flight child's `total_bytes` is the wire
size). A folder with no known file children shows "—". The count is not lost:
`FileTransferModel._tooltip` shows it on the Size cell and prepends it to the
Name/Status ops tooltip through `hsync_desktop/file_panel/utils.py::folder_count_text`
(singular at one), and the detail pane shows it in its **Contents** row.

The panel lists exactly what the engine synchronises: the local scan, the
consistency pass and the status-bar size share
`hsync_desktop/file_panel/filter.py::is_synced_entry`, built on the engine's
`hsync_common.ignore.IgnoreMatcher` (so `.hsyncignore`, the built-in default
patterns, internal names and `*.part` artifacts are excluded) plus an explicit
`.hsynckeep` exclusion — the sentinel is synced by the engine but stays internal
to the UI, and the client's folder-size totals exclude it too. `.hsyncignore` is
re-read when its `(mtime_ns, size)` changes (`hsync_desktop/file_panel/filter.py::ignore_file_stamp`).
The **extra patterns** of *Settings → Sync* are part of that matcher, read through
`hsync_desktop/settings/ignore_rules.py::extra_ignore_patterns` — the same reader
`hsync_desktop/settings/cli_args.py::build_hsync_args` turns into
`--ignore-pattern` — and `FilePanel._refresh_matcher` rebuilds the matcher when
either input changes (`IgnoreMatcher.set_extra_patterns`). Reading them in one
place is what keeps the list from showing a file as synchronisable that the
engine drops.

Dot-prefixed names are only a **view** option: `ui/show_hidden_files`
(`FileTransferTable._SHOW_HIDDEN_SETTINGS_KEY`) hides an item when its own name
at the current level starts with `.`, toggled from the header context menu next
to the column toggles (`FileTransferTable.set_show_hidden`). It changes neither
`_transfers` nor the scanned size; a non-dot folder whose children are all
view-hidden stays listed, with counts from its visible children only. The
default is off (hidden).

**Excluded entries are a second view option, and they never join the sync.**
`ui/show_excluded_items` (`FileTransferTable._SHOW_EXCLUDED_SETTINGS_KEY`,
`::FileTransferTable.set_show_excluded`) lists the entries the ignore rules skip,
greyed and marked `detail.excluded`, with the rule on hover
(`FileTransferModel._tooltip` → `hsync_desktop/file_panel/exclusions.py::rule_label`).
They are built by the panel (`FilePanel._refresh_excluded_rows` →
`hsync_desktop/file_panel/exclusions.py::scan_exclusions`, the engine's matcher)
and handed to `::FileTransferTable.set_excluded_entries`; they live in
`FileTransferTable._excluded`, **never in `_transfers`**, so aggregation, the
pending list, the status snapshot and every transfer action keep describing the
synchronised set only. `FileTransferModel.flags` drops `ItemIsSelectable` on them
(nothing can act on an excluded row), `::FileTransferTable._merge_excluded_items`
adds them after the real rows so a folder's size/count/status is untouched, and a
dot-prefixed excluded row still follows the hidden-names toggle. Each row carries
its `ExclusionReason` (`FileTransfer.exclusion`), so the tooltip names the rule
and its `.hsyncignore` line.

**Direction-blocked transfers are a third view option, and they are not pending
work.** A one-way sync (`upload-only`/`download-only`) never applies a transfer
the other side holds: the client reports it as `to_download_blocked` /
`to_upload_blocked` (`hsync-client/hsync_client/master_status.py::_blocked_state`),
and `update_file_status` routes it to a second diagnostic map,
`FileTransferTable._blocked` (never `_transfers`), behind the
`ui/show_not_applied_items` view option. The set lives for one comparison: a
successful pass replaces it (`::FileTransferTable.retain_blocked`, from
`hsync_desktop/main_window/events.py::EventsMixin._flush_verdicts`), and the
consistency pass drops any claim the disk contradicts
(`::FileTransferTable.reconcile_blocked_with_disk`: an upload-blocked file gone
from disk, a download-blocked file that appeared, whose surviving local paths
also stop the scan from re-adding them as "new local" rows)
(`FileTransferTable._SHOW_NOT_APPLIED_SETTINGS_KEY`,
`::FileTransferTable.set_show_not_applied`, default off). The rows are greyed with
`detail.blocked_download` / `detail.blocked_upload`, non-selectable, merged after
the real rows by `::FileTransferTable._merge_blocked_items` (a folder's size/count
/status is untouched), and counted apart: the summary reports them via
`PreviewStats.blocked_download`/`blocked_upload` ("N not applied"), never in the
"to sync" counts.

**The report is the same walk, grouped.** **What is excluded…** in the header menu
opens `hsync_desktop/file_panel/exclusions_dialog.py::ExclusionsDialog` for the
current folder: one top-level item per rule (`rule_label`, split by
`hsync_desktop/file_panel/exclusions.py::rule_label_parts` so
`_RuleLabelDelegate` bolds only the pattern), one child per entry, a path filter,
and a bounded-thread walk (`hsync_desktop/file_panel/workers.py::ExclusionScanWorker`,
cancelled and joined on close). The group's **Size** cell is the rule's total file
bytes (`ExclusionGroup.file_bytes`; a directory is reported, not measured, so a
directories-only group shows `—`) and the entry count stays in the label. Groups
start **collapsed**; a live filter expands the groups with hits. The Size column is
compact and user-resizable, and its width is remembered between sessions
(`_SIZE_COL_WIDTH_KEY` in `QSettings`; `stretchLastSection` is off so it never fills
the view). Its **Edit ignore rules…** button re-walks after
the editor saves, and the panel passes `edit_blocked_tip` (`tip.disabled_during_sync`)
while a sync runs, so the report stays readable but cannot become a second way to
edit rules mid-run. The `.hsyncignore` editor opens the same dialog over the
editor's *unsaved* text (`IgnoreMatcher(..., ignore_text=…)`, `editable=False`
there), which is what makes a pattern testable before it is saved.

**The row action writes the rule.** `FileTransferTable.ignore_rule_toggle_requested`
(carried by `FileTransferTable._build_file_context_menu`, one entry whose label
flips to `ctx.include` on an excluded row) is handled by
`hsync_desktop/file_panel/panel.py::FilePanel._on_ignore_rule_toggle`: it builds
`literal_pattern` / `negated_pattern` per selected row
(`hsync_common/ignore.py::literal_pattern`), confirms the exact lines
(`FilePanel._confirm_ignore_edit`), writes them in **one** atomic batch
(`hsync_desktop/settings/ignore_rules.py::update_rules`, which toggles instead of
appending and keeps the file mode), then `FilePanel._refresh_matcher` plus
`load_local_files(restore_view=…)` so the row moves between the synchronised and
excluded sets at once. Gating lives in
`hsync_desktop/file_panel/transfer_table.py::FileTransferTable._ignore_action_state`:
disabled while `_sync_active` (the flag behind Send/Receive — a rule changed
mid-run would leave the computed plan describing rules that no longer exist),
for a busy row, for an `extra` reason (that layer outranks the ignore file) and
for an `internal` one (never synced); the panel re-checks `sync_active` before
writing. A name that cannot be written as one line disables the entry with
`tip.ctx_ignore_name`. The action exists **only** in the row menu, not in the
File menu: the File menu holds operations *on the file* (open, rename, trash,
copy), while this edits the folder's policy, which the app otherwise keeps in
*Sync*/*Settings* — and every extra surface would be another gating path to keep
aligned, for an action with no conventional shortcut.

Renaming a row (`hsync_desktop/file_panel/transfer_table.py::FileTransferTable.rename_file`)
keeps its modification date: the new row inherits the previous row's mtime when
the filesystem read returns nothing (the rename event may arrive before the local
rename lands — `hsync_desktop/main_window/events.py::EventsMixin._on_file_renamed` reads the
destination, falling back to the source).

`FileTransferTable.set_connected` (`hsync_desktop/file_panel/transfer_table.py::FileTransferTable.set_connected`,
driven from `hsync_desktop/main_window/events.py::EventsMixin._on_status`) greys **Local** rows
(`TransferStatus.LOCAL` → `STATUS_COLORS`) only while a connection is active.
When the link is disconnected/connecting/waiting the rows keep the default text
colour, because "Local" is the resting state rather than a comparison result;
real transfer states keep their own colours.

A folder row with no aggregated children (an empty directory) shows the folder's
own status instead of defaulting to *Local*. Every verdict lands on the
trailing-slash key through
`hsync_desktop/main_window/events.py::EventsMixin._on_directory_status`: a directory the engine
created from a remote event (`_on_directory_created`) and an empty directory the
comparison classified (`dir_status` — its `.hsynckeep` sentinel never becomes a
file row) both resolve there. The status itself is mapped
from the folder's own transfer by `_STATUS_PRIORITY` / `_FOLDER_STATUS_KEYS` in
`file_panel/transfer_table.py`. A folder that does have children still takes the
highest-priority child status.

**Verdicts land at the end of a comparison, not per event.** A `comparison_start`
opens a buffer keyed by its `comparison_id`
(`hsync_desktop/main_window/events.py::EventsMixin._pending_verdicts`); the
per-file, per-directory and per-rename verdicts are collected there (the last
one per path wins) and `_flush_verdicts` applies them once, from
`EventsMixin._end_comparison`. Plan counters are still recorded immediately,
because they populate the summary dialog rather than a row. Two consequences:
a folder row keeps its last settled state and Modified time while the
classification is still computing (nothing flips until the comparison settles),
and the tree is rebuilt once per comparison instead of once per verdict. A directory
verdict stores no timestamp: its mtime is read at flush time, against the settled
tree. A verdict that arrives outside a comparison (a live `dir_status`, a stalled
row refresh) is applied at once, and a process that dies mid-comparison drops its
buffer.

**Busy feedback is delayed and shared.** An indicator appears only after
`hsync_desktop/busy.py::BUSY_DELAY_MS` (2 s), so a fast task never flashes
something; below the threshold nothing is shown at all. Three surfaces use the
same single-cell braille glyph (`SPINNER_FRAMES`) so the layout can never jump:

- **comparison** — the sync-state label swaps its trailing ellipsis for the glyph
  (`busy_text`), driven by `hsync_desktop/main_window/events.py::EventsMixin._render_sync_state`.
  It is keyed on `_comparison_in_flight`, **not** on the `checking` state: that
  state is also the resting "waiting for a file-set answer" (a link that just came
  up, an inventory not published yet), which is not work happening now. For the
  same reason `_end_comparison` re-renders after clearing the flag — a pass that
  classified nothing leaves `checking` and must not keep the glyph spinning;
- **folder scan** — `hsync_desktop/file_panel/overlay.py::LoadingOverlay` reveals
  the overlay (determinate, `current/total`) after the same delay and cancels the
  pending reveal in `hide_loading`; a scan shorter than the threshold shows
  nothing;
- **plan preparation** — the `kind="progress"` toast stays immediate (it
  acknowledges the click) and keeps its indeterminate bar, which already is the
  busy language; no glyph is added there.

The glyph never widens a label (it replaces the ellipsis, or is prefixed when the
text has none), the accessible name stays the plain text so a screen reader is
not read a glyph changing eight times a second, and `start()` is idempotent
because the busy label is re-rendered on every state change.

A **"Synced" row is a claim about the remote copy**, so it is asserted only while a
link exists: `hsync_desktop/file_panel/transfer_table.py::FileTransferModel._row_status` swaps
the label for `detail.synced_stale` (and `_foreground` uses the same muted grey as
*Local*) whenever `FileTransferTable.set_connected(False)` has cleared the link.
The timestamp of the last full comparison (`FileTransferTable.mark_verified`,
stamped from `_on_preview_ended` and `_on_sync_completed`) feeds the tooltip, so
an offline row reads "last checked at HH:MM". It is deliberately *not* turned into
*Local*: that label means the remote side was never compared (a different, and
misleading, statement).

A scoped **Send now** / **Receive now** reloads the local tree before starting
its one-shot (the preview and the confirmed run both call
`_prepare_engine_run`). `FilePanel.load_local_files(..., restore_view=...)`
forwards the folder and row captured before the reload to
`FileTransferTable.restore_view`, so the user stays in the same folder with the
acted-on row selected instead of jumping to the root. The row is applied as a
sticky selection (`_apply_sticky_selection`) across the asynchronous scan's
refreshes and is cleared on user navigation, a new click, or a panel clear
(`hsync_desktop/main_window/actions.py::ActionsMixin._selection_display_name` maps a nested
target to the first path segment below the current folder).

The reload **keeps the per-file classifications**:
`hsync_desktop/file_panel/transfer_table.py::FileTransferTable.clear_transfers` drops every row
and the scan that follows re-emits plain `LOCAL` placeholders
(`TransferStatus.LOCAL` means "exists here, status unknown"), so
`FilePanel.load_local_files` captures
`hsync_desktop/file_panel/transfer_table.py::FileTransferTable.status_snapshot` — copies of the
rows that carry a classification — and hands it to
`FileTransferTable.add_transfers_batch(..., known=...)`, which merges it back:
`status`, device coverage and client attribution survive, while `size`/`mtime`
come from the fresh scan. A classification that lands *while* the scan runs wins
as well (`hsync_desktop/file_panel/transfer_table.py::FileTransferTable._classified_row`
consults the live row first), so the race between the
scan's batches and the engine's per-file events cannot grey a row the engine
already classified. The snapshot is dropped at the end of the rebuild
(`FilePanel._on_scan_finished`) and whenever the folder changes: the keys are
relative paths, so another base starts clean.

The row context menu (`hsync_desktop/file_panel/transfer_table.py::FileTransferTable._show_file_context_menu`)
offers `Open` — a **folder** navigates into it inside the panel (same as a
double-click) while a **file** opens with the system default app — followed by
`Open containing folder` (reveals the entry in the OS file manager:
`FileTransferTable._ctx_open_containing`), then **Send now** / **Receive now** —
one-shot upload-only / download-only of the selected subtree (`signals
FileTransferTable.send_selection_requested` / `receive_selection_requested` →
`hsync_desktop/main_window/actions.py::ActionsMixin._sync_selection`, scoped through
`hsync_desktop/settings/cli_args.py::build_selection_args`) — Open With / Copy To / Rename /
Trash / Properties. Send/Receive first run a scoped dry-run preview whose summary
dialog confirms the actions; on accept the real one-shot starts from
`MainWindow._start_selection_run` (the pending selection is carried by
`MainWindow._pending_selection_sync`, consumed by `MainWindow._show_preview_summary`).
The entries are disabled while a sync is running
(`FileTransferTable.set_sync_active`); the File menu hosts the same two actions
(`hsync_desktop/main_window/actions.py::ActionsMixin._menu_file_send` / `_menu_file_receive`),
enabled only with a selection and a stopped engine.

**Several rows can be selected** (`QAbstractItemView::ExtendedSelection`: Ctrl
click toggles one row, Shift click extends a range). The selection is the source
of truth for the menu, published by
`hsync_desktop/file_panel/transfer_table.py::FileTransferTable.selected_rows_changed`
and read through `FileTransferTable.selected_transfers` (aggregated folder rows
are synthesized exactly as for a single row). Right-clicking a row that is inside
the selection acts on the whole selection; right-clicking outside it acts on that
row alone, the standard desktop behaviour.

| Action | With more than one row selected |
| ------ | ------------------------------- |
| Trash, Copy To…, Copy Path / Relative Path | applies to the whole selection |
| Send now / Receive now | only when every entry resolves to the same `--subdir` (`selection_subdir`, the shared scope rule); differently-scoped folders disable it with `tip.send_receive_same_folder` |
| Open, Open With…, Open Containing Folder, Rename, Properties | disabled (inherently single-target) |

`FileTransferTable._trash_many` asks one confirmation for the batch (the count,
not one prompt per item) and parks the whole selection through one
`hsync_desktop/engine/cli.py::trash_add` — the client's `hsync trash add` over
several paths, so the bytes land in the same device-local store the sync engine
uses for its own deletions (ADR-0056) with origin `user`; a folder is parked file
by file and then removed, a symlink only removed. The call is a subprocess and
runs on an `hsync_desktop/engine/async_probe.py::AsyncCall`: the window stays
responsive while a selection of hundreds of files is parked, and only one batch
runs at a time. The removal stays a normal deletion: the watcher records the
marker, the peers converge, and **Sync → Trash…** can restore it. One code path
for every platform: the client does the moving (no `gio`, no AppleScript, no
Win32 call), and each path travels as its own argv element, so a name with
spaces, quotes or non-ASCII characters needs no escaping anywhere. The `--json`
report names the paths that moved and the reason for each refusal, so exactly
those rows leave the table and one warning reports the rest.
`_copy_to_many` picks one destination, asks one confirmation and one overwrite
question for the whole batch, then copies every entry. A partial failure never
stops the rest: the summary reports how many succeeded. `_remove_files` drops
several rows at once (immediately for a user batch), so the tree is not rebuilt
once per entry.

A deletion is shown with a short **grace period** (`_DELETE_DISPLAY_GRACE_MS`):
`mark_deleted` schedules the DELETED marker instead of applying it at once, so a
rename that arrives a moment later can cancel it — the watcher/sync may report a
move as a `deleted` followed by the correlated `rename` — and
`FileTransferTable.rename_file` cancels the pending marker for either path, so a
renamed row never flashes "deleted" before reappearing under its new name. A
returning file (`add_transfer`/`add_transfers_batch`) and `clear_transfers` cancel
it too; a genuine delete commits the marker after the grace and removes the row
after `_DELETED_MARKER_MS` (total time to removal unchanged at ~3 s). Both the
marker commit (`FileTransferTable._commit_deleted`) and the row removal
(`FileTransferTable._remove_files(..., deferred=True)`) rebuild through the
debounce, so a mass deletion coalesces instead of rebuilding the whole table once
per row.

Destructive acts (`Rename` / `Trash`) add a **per-row** gate on top:
`FileTransferTable._entry_is_busy` returns True while the engine owns the path —
planned (`TO_*`), in-flight (`DOWNLOADING`/`UPLOADING`),
`QUEUED`/`TRANSFERRING` or `DELETED` rows — or, for a folder, while any row
below it is busy (`_subtree_is_busy`, a prefix scan over the flat transfer
map, because a folder's aggregate status can look resting while a child
transfers). `Copy to…` is additionally gated by `_copy_enabled` — the source
must be materialized on disk (an incoming download commits at the end and a
DELETED row is gone) and a folder must not be busy below it (the copy would
sweep the engine's `.part` staging files), while a busy *file* row stays
copyable — so the menu never offers an action that would race the transfer or
fail on a missing file. The same helpers drive the window File menu at selection
time (`hsync_desktop/main_window/actions.py::ActionsMixin._refresh_file_actions`,
fed by `selected_rows_changed`) and are re-checked
inside `_ctx_rename` / `_ctx_trash` / `_ctx_copy_to`, whose enabled state can
lag a transfer that only just started; Open / Copy path / Properties stay
available because they are read-only. The rename submission is guarded too
(`_apply_rename`, called by `_ctx_rename` after the dialog): a free-form new
name is re-checked against the row map (`_rename_collides_with_engine`) because
the *selected* row may be resting while the typed *destination* is a
planned/in-flight transfer — renaming over it would clobber the file the engine
is writing. The new key keeps the parent prefix and the folder's trailing `/`
(a nested `sub/dir/` becomes `sub/newdir/`, never a joined `subnewdir/`).

The menu is built by `FileTransferTable._build_file_context_menu` (split from the
`exec` so its order is asserted in tests) and groups the entries by kind: open ▸
send/receive ▸ copy ▸ rename ▸ destructive ▸ properties (last, the conventional
position). The **copy group** holds `Copy to…` (`_ctx_copy_to`, a file copy) and
the two clipboard commands `Copy path` / `Copy relative path`
(`FileTransferTable.copy_path`): the first puts the absolute path, the second the
path inside the shared folder, both through `os.path.normpath` because the wire
keys use `/` and a folder key ends with `/` (a host would otherwise get mixed
separators and a trailing one). The same two commands are in the **File** menu
(`hsync_desktop/main_window/actions.py::ActionsMixin._menu_file_copy_path` /
`_menu_file_copy_path_relative`), which is the keyboard-reachable surface, with
`Ctrl+Shift+C` on the absolute form (the conventional "copy as path" chord) and
no shortcut on the relative one; `Copy to…` moved to `Ctrl+Alt+C` to free it.

The table re-localizes its **column headers** on a live language change
(`hsync_desktop/file_panel/transfer_table.py::FileTransferTable.retranslate`, called through
`hsync_desktop/file_panel/panel.py::FilePanel.retranslate_columns` from
`hsync_desktop/main_window/ui.py::UiBuildMixin._apply_translations`). The same path (and
`refresh_fonts`, the restored layout and `_toggle_column` when a hidden column is
shown again) runs
`hsync_desktop/file_panel/transfer_table.py::FileTransferTable._ensure_readable_headers`: a
section narrower than its own header hint is widened, because the header is
centred and would otherwise clip the label on both sides.

**Names are shown verbatim**: `FileTableModel.display_name` returns the raw
`(name, transfer, folder)` key, so the identity normalisation in
`_strip_prefix_components` (POSIX separators, NFC — a *key* concern) never
changes what the column renders. Nothing rewrites a name: a path outside the
portable policy is refused by the server (`HSYNC-1007`,
`hsync-common/hsync_common/path_validation.py::is_valid_filename`) and left out of
the client's run with a `names` warning; only a rename that changes the
capitalisation follows a case-insensitive target's spelling.
`tests/test_file_panel.py::TestNameFidelity` pins the display contract.

**Columns**: the default order is `hsync_desktop/file_panel/utils.py::_COLUMN_KEYS` — Name,
Size, Type, Modified, Progress, Status, Time left, Speed. The row icon is a
**decoration of the Name cell** (`FileTableModel.data` `DecorationRole`, no icon
column) and carries the file type plus, when the row has one, the operation glyph
(↑ upload, ↓ download, ✕ deleted, ⇄ rename — bold, in the status colour). It is
composed by `FileTransferModel._row_icon` into a
`_TABLE_ICON_PX + _OP_GLYPH_PX` pixmap with the type icon first, so every file
icon stays aligned at the column's left edge; the composition is cached by
type/glyph/colour/font and cleared on a theme change. The Status column names the
operation in words too, so the glyph is a visual cue, not the only source.
**Type**, **Time left** and **Speed** are optional and start hidden
(`FileTransferTable._DEFAULT_HIDDEN`): the icon conveys the type, and both live
metrics (`file.eta`; `file.speed`, `speed_bps`) matter only while a transfer runs
— Time left also needs samples before it can say anything. **Progress** stays
visible because it is the per-file activity column.
Visibility is toggled from the header menu
(`FileTransferTable._build_header_menu`, shown by
`_show_header_context_menu`), which lists the columns in the **current visual
order** (`logicalIndex` per visual position, so a drag reorders the menu with the
table) and omits **Name** (the primary column carries the row identity); Name is also
pinned as the first section (`QHeaderView.setFirstSectionMovable`), so a reorder
cannot push the identity column inward. The **data columns are user-resizable**
(`Interactive`, floor `_MIN_COLUMN_WIDTH`, which is also the header's
`setMinimumSectionSize`, so Qt enforces it on a drag), while **Name** is `Fixed`
(not user-draggable) and sized to the leftover width by
`FileTransferTable._stretch_name_column`: it fills the window when there is room
but never drops below `FileTransferTable.name_floor()`. Horizontal scrolling is
per pixel (`FileTransferTable._setup_table`) so the range follows the header: a
widened last column (Speed, shown last by default) stays reachable through the
scrollbar, whereas a per-item range is a handful of coarse steps that a section
resize leaves behind. A double-click on a section handle fits that column to its
content (`FileTransferTable._fit_column_to_contents`).

The whole layout — widths, visual order and hidden sections — is one
`QHeaderView` state blob persisted in
`hsync_desktop/file_panel/transfer_table.py::FileTransferTable._HEADER_STATE_SETTINGS_KEY`
(`FileTransferTable._save_header_state` / `_restore_header_state`), written after
the drag settles (`_STATE_SAVE_DELAY_MS` debounce, flushed by
`FileTransferTable.hideEvent`). **Bump the `_vN` suffix whenever the column set
changes**: `restoreState` does not validate the section count and would apply a
stale blob to the wrong sections. Widths are seeded once from the content on the
first populated refresh (`FileTransferTable._size_columns_to_contents`) when
nothing is stored. Name's window-driven resizes are **not** persisted: it is
resized by `_stretch_name_column` whenever the window or a data column changes,
which is not a layout the user chose, so a plain window resize never marks the
profile as having a saved layout. The blob stores
the sort indicator too, which `FileTransferTable._restore_sort_indicator` clears
after the restore (the table starts in the natural folders-first order until the
user clicks a header). **Reset columns** (`file.reset_columns`,
`FileTransferTable._reset_columns`) removes the blob, restores the default
order/visibility and re-fits the widths; the layout pass Qt runs right after then
persists those defaults again, so the next launch opens on the same default
layout (with the compact Name floor, the profile now having a saved layout). The
active sort is deliberately untouched: it is a transient view choice, never
persisted. Guarded by `tests/test_file_panel.py::TestResetColumns`.

In a narrow window **Name** keeps its readable floor: the column stays at
`FileTransferTable.name_floor()` and the horizontal scrollbar reports the
shortage instead of the file names being crushed.
`FileTransferTable.required_viewport_width` reports the width the visible
sections need with that floor reserved for Name —
`_MIN_NAME_WIDTH` normally, or the roomier `_MIN_NAME_FIRST_RUN` while the
profile has never saved a layout (`FileTransferTable.has_saved_layout`,
captured at construction because the header persists its initial section sizes
on the first layout pass) — and the one-shot
startup fit (`hsync_desktop/main_window/window.py::MainWindow._fit_table_width`, re-scheduled
from `MainWindow.showEvent` and the model's `rowsInserted` through
`MainWindow._schedule_table_fit`) grows the window by that deficit, clamped to
`QScreen.availableGeometry`. The default and minimum window size live in
`ui/main_window.ui` (not in code), so the fit only ever grows the window beyond
them. The fit is consumed only after a valid measurement
(rows present, window visible) and never fights a later manual resize
(`MainWindow._table_width_fitted`). `FileTransfer.speed_bps`
(`hsync_desktop/file_panel/models.py::FileTransfer.speed_bps`) also backs the ETA, so the two
stay consistent. A folder keeps the neutral aggregate status (`folder.status.to_sync`)
because it can mix operations; its tooltip spells out the planned actions
(`folder.ops_item`, e.g. "To upload: 3, To download: 1") while files keep the
precise per-action label (`detail.to_upload`, `detail.to_download`, …).

**A folder is described by its children.** `_aggregate_folder` takes the status of
each child row, and `_get_items_at_current_level` collects the folders that have
rows under them (`nested_dirs`): such a folder's own status is a verdict about the
*directory*, not about its content, so it is skipped and only its children speak
for it. A leaf (empty) folder has no children, so its own `dir_status` verdict is
the only description it has and stays in the aggregate. Without the rule a stale
"To sync" the engine once stored on a folder — a copy makes it empty for a
moment — outvoted every synced file and made every ancestor read "To sync";
`folder_summary` already aggregates file rows only, so the properties pane agrees.

**A transferring folder names its direction.** An aggregate cannot have one
direction of its own, but while its children move it does:
`hsync_desktop/file_panel/transfer_table.py::FileTransferTable._aggregate_folder`
counts the in-flight children per arrow (`sending`/`receiving`, from
`FileTransfer.direction`, falling back to an `UPLOADING`/`DOWNLOADING` status when
the row carries none) and `_folder_status_key` picks the label — `In invio`,
`In ricezione`, or `Invio e ricezione` when both. The Direction column mirrors it
(`↑` / `↓` / `↕`, `_direction_text`), so the folder row never contradicts the
arrow its files already show; it stays empty at rest, like a file row. Only the
in-flight statuses count (`IN_FLIGHT_STATUSES` in `file_panel/models.py`, shared
with the window's link-state guard): a `COMPLETED` row keeps its last arrow and
must not be reported as moving. A queued/transferring child is activity too, so
both statuses take the same priority, so a folder of pending transfers never
reads "Local". The tooltip lists the transfers in progress in addition to the planned
operations, so "3 to upload" is never mistaken for "3 moving".

**Live progress**: a received file does not exist on disk before it completes, so
its row cannot come from the scan. `update_transfer_progress`
(`hsync_desktop/file_panel/transfer_table.py::FileTransferTable.update_transfer_progress`)
creates the row on the first `progress` event (direction taken from the event's
`op`, `size` from the event's total) and the completion handler writes the final
size (`hsync_desktop/file_panel/models.py::FileTransfer`), so a receive shows its percentage
and rate while it happens and its real size afterwards. For a transfer that is
part of an applied cycle the row is already there: the client announces the
cycle's **transfer queue** (`sync_plan_start` … `sync_plan_end`, ADR-0061) and
`EventsMixin._on_file_status` applies each `to_download`/`to_upload` row at once
(no buffering: the queue is not a comparison, and it never feeds the summary
counters), so the table lists the whole plan before the first byte and
`update_transfer_progress` only moves the existing row to "Downloading"/
"Uploading". `EventsMixin._on_sync_plan_ended` mirrors the queued backlog on the
bar via `_pending_from_table`. A live watcher-driven transfer has no plan and
still creates its row at its first `progress` sample. The same events arrive
when this app is the device the others sync from (the p2p master): the client
reports the files it serves (`op=upload`) and the pushes it receives
(`op=download`), so the panel shows activity in both roles — the contract lives
in the client wiki (`hsync-client/llm-wiki/modules/sync-core.md`). A transfer
that gives up is flagged `TransferStatus.ERROR`
(`hsync_desktop/file_panel/transfer_table.py::FileTransferTable.mark_failed`); rows still marked
in flight when the engine stops are reset or dropped
(`hsync_desktop/file_panel/transfer_table.py::FileTransferTable.clear_transient_progress`).
**The bottom bar never claims "no device" while bytes move.** The link label
(`_on_status`, `_on_peers`) is driven by the control channel, and a p2p sync runs
*before* the slave opens its WebSocket: during a transfer the serving side
legitimately reports zero clients; without the guard the bar would replace the
device count with `–` and the file-set state with "no device". While `_transfer_in_flight()` is
true (only the in-flight statuses — a planned `TO_*` row is a comparison, not a
transfer), the bar keeps the last known link state, records what it was told in
`_deferred_link_status` / `_deferred_peers`, and applies it from
`_settle_deferred_link_state` when the last row settles. The connection-lost
notice still fires immediately: hiding the *label* must not hide a disappeared
peer.

A status refresh must never downgrade a live in-flight row:
`update_file_status` ignores a *planned* status (`TO_*` — the master's
`master_status` re-emits every file on each pass) while the row is
`DOWNLOADING`/`UPLOADING`, and any status at all when the update is a preview.
Letting it through flipped the row to `TO_UPLOAD`, which hid the ETA (it needs an
in-flight status, `FileTransfer.speed_bps`) while the progress bar kept
rendering; only a terminal event ends a live in-flight row. A row whose last
sample is older than `hsync_desktop/file_panel/models.py::IN_FLIGHT_STALE_SECONDS` is stale, not
live: it accepts any status, preview included, so the engine's answer can resolve
it when its terminal event was lost.
The rate is the bytes moved over the last `SPEED_WINDOW_SECONDS` of progress
samples (`hsync_desktop/file_panel/models.py::FileTransfer.note_progress`), not
`bytes / (now - start_time)`: the column follows the real stream, drops back to
the sustained rate within a second and hides the per-chunk pacing of the
limiter. A sample pair closer than `_RATE_MIN_INTERVAL` measures nothing — the
client flushes its closing sample as soon as the wire total is reached, so a
burst absorbed by the transport would otherwise be reported at hundreds of MB/s
with an ETA of zero — and the previous measurement stands. An ETA is reported only
while bytes remain: a row whose receiver already holds every byte has no arrival
left to project (`hsync_desktop/file_panel/models.py::FileTransfer.eta_seconds` returns
`None` at `remaining == 0`, never `0s`). `progress_total` keeps
the wire total (delta payload) separate from the on-disk `size`. A **negative**
`total` in a `progress` event means "explicitly unknown" (a peer that cannot map
whose wire bytes cannot be mapped onto the file size): the row stores `-1`,
renders no percentage and no ETA, and the folder aggregate skips it instead of
summing it as a size. A `0` total keeps the older meaning — "use the row's own
size" — which is what a delta literal payload relies on.
A **folder row** is synthetic, so the Time left column reads the aggregate
instead: `_aggregate_folder`
(`hsync_desktop/file_panel/transfer_table.py::FileTransferTable._aggregate_folder`)
derives `eta = remaining wire bytes / summed speed` from its in-flight children,
and `_row_eta`
(`hsync_desktop/file_panel/transfer_table.py::FileTransferModel._row_eta`) picks
it for the row. Without it the column stayed empty on the default folder view
even while the folder's status read "In ricezione"/"In invio".

An in-flight **upload** never reads as finished:
`hsync_desktop/file_panel/models.py::clamp_upload_progress` caps its percentage at
`_UPLOAD_MAX_PROGRESS` (99), for the row
(`hsync_desktop/file_panel/transfer_table.py::FileTransferModel._row_progress`) and for the folder
aggregate (`hsync_desktop/file_panel/transfer_table.py::FileTransferTable._aggregate_folder`).
The client counts the bytes handed to the transport, so a burst absorbed by the
socket/relay buffers reaches the wire total long before the receiver commits the
file; in p2p the row instead follows the receiver's echo (the client's
`file_progress`), so the cap remains only because delivery is not a commit — the
bar closes with the row, on the terminal `transfer` event. A download
is unaffected: its bytes really are on disk. The reverse also holds: a row that
already reached a settled classification (`hsync_desktop/file_panel/transfer_table.py::_SETTLED_STATUSES`
— `SYNCED`, `COMPLETED`, `DELETED`) is **not** restarted by a trailing progress
sample (`FileTransferTable.update_transfer_progress` returns early). The peer
echoes progress asynchronously from the upload commit, so over a relay a tail
sample can arrive after the terminal event; restarting the finished row stranded
it at the upload cap with no further terminal event to close it. Activity rows
and their rate windows are keyed by the event's `transfer_id` (the
`(peer, path, op)` fallback exists only for an untagged direct call or a
delivery-progress echo, which carries no id; a terminal id also closes the
path-keyed echoes of that path, so a retry of the same path keeps an independent
bar.

A row the engine stops reporting on never stays in flight forever. The periodic
consistency pass asks for in-flight rows silent longer than
`hsync_desktop/file_panel/models.py::IN_FLIGHT_STALE_SECONDS`
(`hsync_desktop/file_panel/transfer_table.py::FileTransferTable.stale_in_flight_paths`, fed by
`hsync_desktop/file_panel/models.py::FileTransfer.last_progress_at`) and, **once per stall and
again every `hsync_desktop/file_panel/panel.py::_STALL_REASK_SECONDS` while it lasts**, requests
a status refresh
(`hsync_desktop/file_panel/panel.py::FilePanel._request_status_for_stalled_rows` →
`FilePanel.scan_found_new_files`), so the engine's own answer resolves the row —
a lost terminal event or a wedged transfer cannot leave a frozen bar behind. The
same threshold relaxes `update_file_status`, so the preview answer that refresh
triggers is accepted for a stale row (a live row still ignores it). The
re-check matters when the refresh itself fails (a link that is down): the row is
asked again instead of staying in flight forever. A fresh sample (or a resolved
row) clears the record, so the next stall asks again.

Row changes that arrive in bursts are **coalesced**: the preview/status
(`FileTransferTable.update_file_status`), live-progress, scan-batch and
deleted-marker (`FileTransferTable._commit_deleted`,
`FileTransferTable._remove_files(deferred=True)`) paths schedule a single
debounced rebuild (`FileTransferTable._schedule_refresh`, 100 ms) instead of
rebuilding the whole table per event, and the periodic consistency pass batches
its additions and removals (`FileTransferTable.add_transfers_batch` /
`FileTransferTable.remove_transfers`). Tests that assert rendered cells right
after such a call must flush the debounce with `FileTransferTable.refresh_view()`.

The consistency pass walks with an iterative `os.scandir` and derives each
relative key by slicing the prefix `hsync_desktop/file_panel/utils.py::scandir_child_prefix`
builds, matching `os.scandir`'s own `base`/`name` join (a separator is appended
only when the share path does not already end with one, alt separator included).
The slice is normalized to POSIX `/`, and both it and the scan worker's keys
(`hsync_desktop/file_panel/workers.py::DirectoryScanWorker._scan_with_scandir`)
go through `hsync_desktop/file_panel/utils.py::to_posix_separators`, so the
bucket-relative key rule has one implementation. `hsync_desktop/file_panel/models.py::FileTransfer.path`
and `FileTransfer.filename` are POSIX too: keys never depend on the host
separator, so a Windows scan and the engine/protocol paths compare equal.
It recurses only into real directories and, like `os.walk(onerror=None)`, skips a
nested unreadable or vanished directory instead of aborting the whole pass; an
unreadable share root aborts the pass rather than diffing an empty set. Rows the
engine still owns (`hsync_desktop/file_panel/transfer_table.py::_BUSY_STATUSES`)
are left alone: a planned or in-flight transfer is not on disk yet, so reconciling
it as vanished would misreport the plan — and, on a large plan, mark thousands of
pending rows deleted at once.

**Clickable links**: the share name, every breadcrumb segment and the
detail-panel file path use the default text colour with
`text-decoration: underline` instead of the palette link colour, so they read as
normal text; the hand cursor and the `linkActivated` handlers still mark them as
clickable. In the breadcrumb a parent segment navigates to its folder, while the
current segment — the folder the list already shows — re-scans it instead of
performing a dead navigation (`hsync_desktop/file_panel/panel.py::FilePanel._on_breadcrumb_clicked`),
so a click never navigates to the folder already displayed; the root icon stays
inert when the list already shows the root.

**Path-bar menu**: the breadcrumb label and the root icon carry a context menu
(`Qt.ContextMenuPolicy.CustomContextMenu`) whose entries act on the segment under
the pointer: *open in file manager* (`ctx.open_folder`), *open containing folder*
(`ctx.open_containing`, disabled at the share root) and *copy path*
(`ctx.copy_path`). The target is the share root from the root icon and while the
share-wide pending list replaces the path bar
(`hsync_desktop/file_panel/transfer_table.py::FileTransferTable.pending_scope_active`),
because "Whole share" is what that label says. This is the only folder-level
action left in an empty folder,
where the row menu (`hsync_desktop/file_panel/transfer_table.py::FileTransferTable._build_file_context_menu`)
has no row to anchor on; `hsync_desktop/main_window/ui.py` mirrors the first entry
in the File menu (`_act_file_open_folder`, enabled by
`hsync_desktop/main_window/actions.py::ActionsMixin._refresh_file_actions` from
the loaded share, not from the selection) for keyboard access.
`hsync_desktop/file_panel/panel.py::FilePanel._breadcrumb_segments` is the single
source of the segment list: `_update_breadcrumb` renders its HTML and
`hsync_desktop/file_panel/panel.py::FilePanel._breadcrumb_index_at` measures the
same labels to find which one was clicked (``QLabel`` exposes no hit test of its
own, so the label must stay left-aligned and frameless for the measurement to
match the pixels). `hsync_desktop/file_panel/panel.py::FilePanel._hand_over_to_file_manager`
is the one place that calls `QDesktopServices.openUrl` for a *folder*, and it
reports a refusal: `openUrl` signals a missing handler by returning `False`
instead of raising. Absolute paths come from
`hsync_desktop/file_panel/transfer_table.py::FileTransferTable.absolute_dir`, the
join every row action already uses. Guarded by
`tests/test_main_window.py::TestBreadcrumbMenu`.

**Breadcrumb notation**: segments are joined by
`hsync_desktop/file_panel/panel.py::_breadcrumb_separator` — `" / "` (GNOME Files, and every
textual path on macOS) or `" > "` on Windows (Explorer) — and the breadcrumb
never starts with a separator: the root icon is the first segment, so a leading
`/` would read as an absolute path. The navigation buttons and the root icon
render at `hsync_desktop/file_panel/panel.py::_NAV_ICON_PX` (20 px, a downscale of the bundled 24×24
SVGs); the root icon keeps a `hsync_desktop/file_panel/panel.py::_NAV_ICON_BOX_PX` (24 px) click target,
the WCAG 2.2 minimum. `hsync_desktop/file_panel/panel.py::FilePanel._refresh_breadcrumb_icon` is the only
place that re-renders that icon, including after a theme change.

### Drag & drop import

Dropping OS files onto the table (`hsync_desktop/file_panel/transfer_table.py::FileTransferTable.dropEvent`)
emits `files_dropped(sources, target_rel, action)`; the destination is the folder
row under the cursor, else the folder being browsed
(`hsync_desktop/file_panel/import_ops.py::target_rel_dir`). `hsync_desktop/file_panel/panel.py::FilePanel._on_files_dropped`
validates the sources (`hsync_desktop/file_panel/import_ops.py::validate_sources`), confirms a
move, resolves each name conflict (`Replace` / `Keep both` / `Skip`, with
apply-to-all) and hands a list of `hsync_desktop/file_panel/import_ops.py::ImportItem` to
`FilePanel._start_import`, which runs them in `hsync_desktop/file_panel/workers.py::ImportWorker`
and refuses further drops meanwhile (`FileTransferTable.set_drop_enabled`).

**The import is visible while it runs.** `ImportWorker` reports a
`hsync_desktop/file_panel/import_ops.py::CopyProgress` per item and per file
(`hsync_desktop/file_panel/import_ops.py::copy_tree` for a directory, so a dropped folder — a
single item — still moves the bar), and the panel renders it in the shared
`hsync_desktop/file_panel/overlay.py::LoadingOverlay` through `FilePanel._sync_loading_overlay`.
That helper is the single owner of the overlay: the scan and the import both use
it, so visibility is derived from `_importing`/`_overlay_scan_active` instead of
paired show/hide calls — a scan ending mid-import must not hide the import's
indicator, and the import wins when both are active. The bar is **determinate only
when the totals are known**: a directory is counted first with
`hsync_desktop/file_panel/import_ops.py::count_tree`, bounded by
`hsync_desktop/file_panel/import_ops.py::COUNT_BUDGET_S`; an incomplete count (budget spent or
cancelled) reports `files_total`/`bytes_total` as `None` and the overlay stays
indeterminate with its file and byte counters, rather than promising a percentage
it cannot keep. A move stays indeterminate: `shutil.move` is a rename while both
sides share a filesystem, and it reports nothing either way.

The overlay's Cancel button emits `LoadingOverlay.cancel_requested` →
`FilePanel._cancel_import` → `ImportWorker.cancel`, which stops at the next item or
file boundary. An item cut short mid-tree is neither imported nor failed, and
`ImportWorker.finished(imported, failed, errors, cancelled)` reports the batch as
cancelled, so the panel shows `dnd.import_cancelled` instead of a success.

Models for the panel live in `file_panel/models.py` — see
[data-models.md](../data-models.md).

### Scoped Send/Receive outcome

A user-invoked *Send now* / *Receive now* is tracked as a one-shot with its own
lifecycle so its result is surfaced exactly once:

- State: `MainWindow._selection_sync_active`, `_selection_sync_phase`
  (`"preview"` | `"confirm"` | `"run"`) and `_pending_selection_sync`
  (`(subdir, direction)`) — `hsync_desktop/main_window/window.py::MainWindow`.
  `_begin_selection_sync` arms them and shows a persistent progress toast
  (`_show_info_banner(..., auto_hide_ms=0, kind="progress")`); `_finish_selection_sync`
  (`hsync_desktop/main_window/actions.py::ActionsMixin._finish_selection_sync`) clears them and is
  **idempotent**, so a later engine event never re-surfaces the same result.
- Outcome: `hsync_desktop/main_window/events.py::_scoped_outcome` derives it from the counters
  on `sync_complete` (the engine's `SyncCycleResult`): `done` when any of
  `downloaded`/`uploaded`/`deleted`/`renamed` is non-zero, `already_synced` when
  the cycle applied nothing, `failed` on failures. Counting `file_transferred`
  events was wrong for renames and deletes, which move no bytes.
- **A transient "alone so far" never ends a scoped op.** `comparison_end(reason=
  "no_device")` (`EventsMixin._on_comparison_end`) also describes the moment a
  device has just elected itself, before discovery answers, so it finalizes the
  op only when the run is already over (`not engine.is_running`). A running
  scoped run is one-shot (`--once`) and reports its own verdict. Finalizing on
  the transient state produced a fake "no device found", delivered the real
  result down the non-scoped path, and — because `_reset_ui_stopped` disables the
  toolbar while the engine kept running — left Start and Stop both unclickable
  until the app was restarted. `no_peers` (the one-shot abort before exit) still
  finalizes immediately.
- **A send says who really receives the file.** An upload-only cycle can be a
  no-op for peers that are themselves upload-only (they ignore remote-origin
  events), so the engine adds `send_accepted`/`send_ignored` to `sync_complete`.
  `_on_sync_completed` forwards them and `_surface_selection_outcome` replaces
  the plain `sync.sel_sent_fmt` with `sync.sel_sent_report_fmt`
  ("Inviato: N · ricevuto su X dispositivi · Y in sola invio non lo ricevono")
  when `ignored > 0`, for an upload only. A receive never uses that wording.
  Verified contract: `hsync-client/llm-wiki/modules/p2p-mode.md`.
- Progress toast: the phase text is `sync.sel_search` (p2p) / `sync.sel_server`
  (server); `_on_peers` (`hsync_desktop/main_window/events.py::EventsMixin._on_peers`) adds the
  other-device count (`sync.sel_peers_fmt`) while the op is active. The scoped-op texts
  carry **no direction** — `sync.sel_peers_fmt`, `sync.sel_no_devices_msg` and
  `sync.sel_already_synced` are shared by Send and Receive, because the action label
  already names it and a direction word in a shared message is wrong for the other
  half of the cases. Only the applied-count report splits (`sync.sel_sent_fmt` /
  `sync.sel_received_fmt`, chosen from `direction`). Guarded by
  `tests/test_locales.py::TestTerminologyConsistency.test_the_scoped_sync_messages_name_no_direction`
  and `tests/test_selection_sync_flow.py::TestDirectionNeutralResults`.
- Outcome: `_surface_selection_outcome` (`hsync_desktop/main_window/actions.py::ActionsMixin._surface_selection_outcome`)
  routes an *important* result (no devices, server unreachable, failed) through
  `_important_selection_outcome` — a modal dialog when the window is in the
  foreground, otherwise a warning notification (`_notify_warning`, which also
  raises the in-app warning toast) — and a *non-critical* result through
  `_report_result` (a green `success` toast for a sent/received count, a
  plain `info` toast for *already up to date* / *nothing to do* / an automatic
  plan that was applied, plus an info notification suppressed while the window
  is focused, so exactly one surface shows).
- Wiring (in `_connect_signals`): `error_occurred → _on_engine_error`
  (`hsync_desktop/main_window/ui.py::UiBuildMixin._on_engine_error`, `reason="connection"` in
  server mode → *server unreachable*; a launch failure is skipped and reported by
  `_start_engine`), `no_peers_warning → _on_no_peers`,
  `comparison_end → _on_comparison_end`,
  `sync_completed → _on_sync_completed` (and, through
  `hsync_desktop/main_window/window.py::MainWindow.attach_notifier`,
  `→ NotificationManager.cycle_finished`), `process_finished → _on_process_finished`
  and `stop_timeout → _on_stop_timeout` finalize. `_on_file_transferred` counts real
  transfers during the `run` phase.
- `reason="share_missing"` (the client's `BucketMissingError`) goes to
  `hsync_desktop/main_window/ui.py::UiBuildMixin._report_missing_share`: a
  `share_missing` problem plus a notification in the user's terms
  (`notif.share_missing_title` / `notif.share_missing_msg`, the share name, never
  the word *bucket*), pointing at Settings where the share can be created. The
  warning clears on the first cycle that completes
  (`hsync_desktop/main_window/events.py::EventsMixin._on_sync_completed`).
- A lost connection raises the `notif.connection_lost` notification from
  `_start_link_loss_confirm`/`_on_link_loss_confirmed`
  (`hsync_desktop/main_window/events.py::EventsMixin`), never on the transition itself: a
  first non-connected link status (`waiting` in server mode and p2p, `disconnected` when the
  process ends) after a link existed only arms the one-shot `_link_loss_timer`
  (`hsync_desktop/main_window/events.py::LINK_LOSS_CONFIRM_MS`, three missed presence
  heartbeats) and the toast fires when it expires, so a retry or a heartbeat gap inside the
  window announces nothing. `connected` cancels the window, a user stop cancels it too
  (`StartMixin._mark_user_stopped`), and one window per outage — a repeated negative
  status never re-arms it — keeps the announcement bounded. `_ever_connected`
  (`hsync_desktop/main_window/window.py::MainWindow`) is set on the first `connected` and reset
  per engine process, so a one-shot that never linked does not claim a lost
  connection; `_link_lost_notified` (`hsync_desktop/main_window/window.py::MainWindow`),
  re-armed on every `connected`, keeps one drop from raising the toast twice
  (`waiting` then the terminal `disconnected`). A serving master is not a loss at all
  (`EventsMixin._link_is_resting`): having no peer is its resting state, so it stays silent
  and keeps the file-set state it last computed. The engine's own `connecting`
  (pre-start, credential retry) is not a link loss and never notifies.
- Stopping is visible at once: `_on_stop` (`hsync_desktop/main_window/start.py::StartMixin._on_stop`)
  marks the run user-stopped and calls `HsyncEngine.request_stop` (non-blocking, so
  the window never freezes), and `_enter_stopping_ui`
  (`hsync_desktop/main_window/start.py::StartMixin._enter_stopping_ui`) sets `_stop_requested`, the
  `Stopping…` badge (`_set_status_label`, `hsync_desktop/main_window/events.py::EventsMixin._set_status_label`),
  disables Start/Stop/Check-changes (tray too, `hsync_desktop/system_tray.py::SystemTray.set_stopping`)
  and shows a `progress` toast plus a log marker. `_on_process_finished`
  (`hsync_desktop/main_window/events.py::EventsMixin._on_process_finished`) clears `_stop_requested`
  and restores the stopped state; if the engine never confirms the exit,
  `stop_timeout → _on_stop_timeout` restores it with the `notif.stop_timeout` warning.

### Transient feedback (overlay toast)

`MainWindow._info_banner` is an **overlay child of `centralWidget()`**, never in
`rootLayout` (`hsync_desktop/main_window/ui.py::UiBuildMixin._create_info_banner`), so
showing/hiding it cannot reflow the splitter. `_show_info_banner(message,
auto_hide_ms, kind, title, help_url)` places it bottom-right above the bottom bar
(`_position_info_banner`, kept anchored on `resizeEvent`) and maps `kind`
(`progress`, `info`, `success`, `warning`, `error`) to a severity colour through a
dynamic `severity` QSS property; `error`/`warning`/`success` also prefix a
severity glyph and the given title, so the severity is recognisable without
relying on colour. `help_url` reveals the `_info_banner_link` affordance — a
`hsync_desktop/widgets/links.py::help_link` retargeted through
`hsync_desktop/widgets/links.py::set_help_link_url`, the only way to offer a click during a
toast, since the banner is an overlay whose text cannot be selected. That link is
built with an explicit `color=#FFFFFF` (`help_link(..., color=...)` → an inline
anchor style plus underline): a rich-text anchor ignores the label's QSS `color`,
so without it the link fell back to the theme's blue, which does not contrast
against the orange/red fills, and the underline keeps it a link without relying on
hue (WCAG 1.4.1). Persistence:
`error`/`warning` stay until dismissed (`✕`) and
survive both the engine process finishing and a new run, `success` survives the
process finishing, `progress`/`info` auto-hide (`_clear_run_toast` with
`_SURVIVES_FINISH`/`_PERSISTENT_ACROSS_RUNS`). Errors and warnings are surfaced
in-app regardless of the notifications preference:

- `_notify_error` (`hsync_desktop/main_window/ui.py::UiBuildMixin._notify_error`) and
  `_notify_warning` (`hsync_desktop/main_window/ui.py::UiBuildMixin._notify_warning`) always show
  the in-app toast and, when the window is out of focus, the OS notification.
- Per-file transfer failures are consolidated into a single error toast at the end
  of a non-scoped run (`_on_transfer_failed` increments `_transfer_failure_count`,
  `_on_process_finished` aggregates).
- `info`/`progress` keep the plain message; the normal `connected` path hides the
  `progress` toast.

One instance `QTimer` (`_info_timer`) owns the auto-hide, so a newer message is
never hidden by an older timeout.

### Desktop log lines

Every line in the panel — the engine's and the window's own — follows the
grammar of ADR 0046: `<timestamp> - [<pid>] [<correlation field>] LEVEL: message`,
UTC with milliseconds, levels from `hsync_common.logger.LEVEL_STYLES`. Client
lines arrive verbatim (`[<pid>] [<client_id>]`). Desktop-originated events use
`_append_desktop_log(level, message)`
(`hsync_desktop/main_window/ui.py::UiBuildMixin._append_desktop_log`), which renders the same
shape through `hsync_common.logger.format_log_line` with `desktop` in the
correlation slot (no client session exists, so the app's own pid is rendered and
`[desktop]` replaces the CID): `<timestamp> - [<pid>] [desktop] LEVEL: message`.
Nothing writes to the panel with a hand-built prefix — the phase markers
(`--- … ---`: run start, comparison started/ended, stopping, preparing a plan,
selection sync, process finished) are `INFO` lines through the same helper, and
the engine's malformed-event diagnostic is an `ERROR` one (`event_error` →
`hsync_desktop/main_window/ui.py::UiBuildMixin._on_engine_event_error`).

The panel **keeps its lines across runs**: `_mark_new_run`
(`hsync_desktop/main_window/ui.py::UiBuildMixin._mark_new_run`) appends the run boundary
(`sync.log_start`, or `simulation.log_start` in Simulation Mode) instead of
clearing the document, and `_scroll_log_to_end`
(`hsync_desktop/main_window/ui.py::UiBuildMixin._scroll_log_to_end`) jumps the view to it one
event-loop turn later (the scroll range is final only after Qt lays the new block
out). Only the context-menu **Clear Log** empties the panel.

A **toolbar** above the view (Chromium-style, built in
`hsync_desktop/main_window/ui.py::UiBuildMixin._build_log_panel`) filters the
panel on two axes: a **search box** (`_log_search`, `setClearButtonEnabled` for
its clear button) and a **levels menu** (`_log_levels_button` +
`_log_level_actions`): four grouped, checkable entries — *verbose* (DEBUG), *info*
(INFO+SUCCESS), *warning* (WARNING), *error* (ERROR+CRITICAL) — plus a *Default
levels* reset (= every level but DEBUG), per `_LOG_LEVEL_GROUPS` /
`_LOG_DEFAULT_LEVELS`. The enabled set (`_log_levels`) is persisted as
`ui/log_levels`; the search text is not. Both are applied at render time in
`UiBuildMixin._filter_log_lines` over `UiBuildMixin._log_records` (a record starts
at a `LEVEL:` line and carries its continuation lines, so a multi-line message is
kept or dropped whole); a change re-renders the active share's buffer
(`UiBuildMixin._render_active_log`). The toolbar's clear button
(`UiBuildMixin._clear_log`, also the context menu's **Clear Log**) empties the
view and the active share's buffer.

Both producers show the timestamp in the same gray: the engine's lines carry the
client's `<dim>` SGR, and for the SGR-free desktop lines
`hsync_desktop/log_style.py::_fallback_runs` dims the `timestamp` group of `LOG_LINE_RE` with
the `dim` palette entry, so the two never read as two panels.

Events surfaced to the user (Send/Receive busy, nothing to sync, connection
results) additionally raise a toast, so their outcome is visible without the log
panel. Master role changes (`_on_master_conflict`,
`hsync_desktop/main_window/events.py::EventsMixin._on_master_conflict`) are informational: a
takeover by a peer that prefers the primary role is logged only (the role
indicator updates), while a genuine two-prefer_master conflict raises a warning.

### Sync state (link status ≠ file-set state)

The status dot answers "is a device reachable"; it never says whether the file
sets match. A second muted label sits in the bottom bar (built in
`hsync_desktop/main_window/ui.py::UiBuildMixin._load_ui`, right of the share size) and is
rendered by `hsync_desktop/main_window/events.py::EventsMixin._render_sync_state` from the
state remembered in `EventsMixin._set_sync_state`:

| State | When | Key |
| --- | --- | --- |
| `idle` | no engine run, or the link was never up | `sync.state.idle` |
| `offline` | the link dropped after a real connection; per-file statuses keep their last known value. A serving master between peers is **not** offline: it keeps the last computed state (`EventsMixin._link_is_resting`) | `sync.state.offline` |
| `checking` | on `connected` and on every comparison start `comparison_start` or `comparison_start` | `sync.state.checking` |
| `waiting_inventory` | `comparison_end` with `reason="awaiting_inventory"` (a device is connected but has not published its inventory) | `sync.state.waiting_inventory` |
| `no_devices` | `no_peers` (one-shot abort) or p2p with `total <= 1` | `sync.state.no_devices` |
| `in_sync` | a comparison end (`comparison_end` or `comparison_end`) with nothing pending | `sync.state.in_sync` |
| `pending` | a comparison end with downloads/uploads (a serving pass reports the **worst device's** backlog) | `sync.state.pending` (`{download}`/`{upload}`) |
| `pending_other` | a preview end with only deletes/renames (a serving pass never reports them) | `sync.state.pending_other` (`{count}`) |

The counts come from two sources, one per side of the comparison.

* Requester side: `PreviewStats` (`preview_summary_dialog.py`), filled by
  `EventsMixin._on_file_status` / `_on_file_rename_status` during the preview
  (counts, sizes, the bounded plan rows and the engine-reported policy/guard
  facts); `_sync_state_after_preview` turns its counters into the state.
* Serving side: `EventsMixin._device_stats`, filled by
  `EventsMixin._on_device_status` from the `device_status` rows of the pass (a
  row tagged with a superseded `comparison_id` is dropped);
  `EventsMixin._serving_sync_state` reports the **worst device** (largest
  `pending_here + pending_there`) and its own counts. The state is never a set
  union: a file only one device holds is `in_sync` for that device and pending
  for the others, so `in_sync` here means every device is converged (ADR 0042).
* The roster scopes the verdict: `EventsMixin._pass_from_superseded_stint`
  refuses to verify a pass whose `authority_instance`/generation differs from the
  current roster, discards its rows and marks the panel stale, and
  `EventsMixin._derive_roster_bar` re-derives the bar from the
  current roster (a device still `pending` reads `waiting_inventory`) so a device
  admitted after the last pass keeps the group out of `in_sync`. A new
  generation/stint or connected-membership change clears the previous rows and
  marks the panel stale (`file.stale_authority` / `file.stale_membership`, with a
  `file.stale_suffix` carrying the last verified timestamp); a membership change
  does not abort a user preview, and a pass whose generation was replaced while
  it ran is not certified (`_pass_from_superseded_stint`).

The busy glyph of that label tracks work in progress on either axis:
`EventsMixin._begin_comparison` starts it for a comparison this window asked
for, and `EventsMixin._on_activity` (`hsync_desktop/main_window/events.py::EventsMixin._on_activity`)
starts it while the engine reports `activity=syncing`. The phase is a fact of its
own (ADR 0050): it never touches the link label, so a cycle running on a live
link keeps reading "Connected" while the bar animates, and a repeated value is
dropped instead of re-rendered. `connected`/`disconnected` stay the only link
values the label renders, and a `disconnected` engine clears the phase, because
work reported by a process that exited cannot stay on screen.

`EventsMixin._begin_comparison` resets both, so repeated comparisons never
inflate the counts nor keep a device that has left. The label is **live during a
transfer**: `EventsMixin._note_transfer_progress` (called from
`EventsMixin._on_file_transferred`) retires one plan item per completed
download/upload and settles to `in_sync`/`pending_other` when nothing is left,
so the counts follow the transfer instead of staying at the plan for its whole
duration. A transfer
observed while the label still reads `checking` — a comparison that left no
verdict (the peer publishes its inventory through the serving pass) — re-derives
the counts from the plan rows the table shows
(`EventsMixin._pending_from_table`), because a file actually moving proves the
peer is reconciled. The label is re-rendered on a
language change from `_apply_translations`; its tooltip
(`EventsMixin._sync_state_tooltip`) starts from `tip.sync_state` and lists every
device as `cccccccc  ↓ pending_here · ↑ pending_there` (resolved through
`EventsMixin._roster_names`, worst device first and capped by
`ROSTER_DISPLAY_CAP`), plus the published/expected inventory counts the serving
`comparison_end` reports while the waiting state lasts. Per-file rows carry the same
coverage: `file_status` carries `holders`/`devices`, and
`hsync_desktop/file_panel/transfer_table.py::FileTransferModel._row_status` renders
`Synced · 2/3` when some device still lacks the content.

**When the last sync was**: `hsync_desktop/sync_stamp.py` owns the value every
surface reports — `SyncStamp` (last **successful** cycle, last **attempt** with the
engine's `failed`/`conflicts` counters, last answered comparison), `to_display`
(short relative phrase + absolute tooltip carrying `tip.last_sync_ok` /
`tip.last_sync_warn`), `format_relative`/`format_absolute`, and
`save_stamp`/`load_stamp` (`QSettings`, per share path). `EventsMixin._record_cycle_outcome`
stamps a cycle from `sync_complete`'s counters (`EventsMixin._on_sync_completed`,
i.e. the `sync_complete` that `hsync-client/hsync_client/sync.py::_finalize_cycle`
emits) and from a serving master's `EventsMixin._on_status_pass_ended`: any `failed`
transfer makes it a failed attempt and leaves the success moment alone, while
conflicts alone keep the success and add the `⚠` to the bar. A preview/simulation
reaches neither, so it cannot claim a sync that did not happen.
`EventsMixin._stamp_last_check` keeps the comparison moment apart because checking
is not transferring.
`UiBuildMixin._render_sync_stamp` writes the three consumers in one pass: the
`_last_sync_label` beside `_sync_state_label` (hidden until there is something to
say, re-rendered by `_sync_stamp_timer` every
`hsync_desktop/config.py::SYNC_STAMP_REFRESH_MS`), the details-card rows for the
two absolute moments, and `hsync_desktop/system_tray.py::SystemTray.set_last_sync`.
The per-file "last synced" is the engine's `synced_at`, buffered with the verdict
(`EventsMixin._buffer_verdict`) and written by
`FileTransferTable.update_file_status`; the front-end never dates a row itself
(ADR-0060).

Per-file statuses are a **last known value**, not a live-only signal: dropping
the link sets the summary to `offline` but never rewrites rows to "Local". Only a
new preview/classification (or a fresh scan after an engine restart) changes
them, so a synced file does not look unsynced just because the peer went away.

An engine error whose `reason` is `connection` is the same situation seen from
the comparison side: `hsync_desktop/main_window/ui.py::UiBuildMixin._on_engine_error` sets
`hsync_desktop/main_window/events.py::EventsMixin._link_down` and moves the summary to the
`offline` state (`idle` when nothing was ever linked), and
`hsync_desktop/main_window/events.py::EventsMixin._begin_comparison` refuses to claim `checking`
while it is set. The client retries a comparison whose link dropped on its own,
so without this the state oscillated "Checking…" under a "Disconnected" badge;
the flag clears on the next `connected` status. A non-connection error leaves the
state alone.

Every per-file status burst is bracketed by exactly one marker pair, and both
pairs share one window (`EventsMixin._begin_comparison` … `EventsMixin._end_comparison`),
so the window never infers the end of a burst and the manual check stays disabled
for exactly one comparison:

* `comparison_start`/`comparison_end` — the preview **this window** requested through
  `hsync_desktop/engine/process.py::HsyncEngine.preview`. Only its end may confirm a pending
  sync: `EventsMixin._on_preview_ended` credits `_pending_initial_reconcile` (only
  when no engine error hit the comparison) and opens
  `ActionsMixin._show_preview_summary` (skipped on failure: the error already
  surfaced, and a plan that was never computed is not offered).
* `comparison_start`/`comparison_end` — the classification pass a **serving
  device** runs on its own share (whenever the client re-classifies the share it
  serves; see the client wiki).
  `EventsMixin._on_status_pass_ended` renders the rows, the per-device state and
  stops there: the device that serves the share has nothing to pull, so there is
  no summary and no `SYNC`.

Keeping the pairs distinct is what protects the confirmation one-shot: a
background pass can never consume the preview the window is waiting for.

**Compare / preview** (`hsync_desktop/main_window/start.py::StartMixin._on_preview_changes`)
is one entry point with two answers, the model the comparison-first tools use
(FreeFileSync/GoodSync *Compare*, `rsync --dry-run`):

* **engine stopped** → `StartMixin._begin_start(preview=True)`: the dry-run whose
  plan the summary offers as "Sync now";
* **engine running** →
  `hsync_desktop/main_window/start.py::StartMixin._compare_running_engine`, which
  writes `PREVIEW` on the client's stdin and leaves the rest to the role: a
  secondary node answers with the preview cycle (the summary then offers the
  sync), a primary node with its classification pass. `_awaiting_preview_for_sync`
  is therefore armed only for the requester side.

Availability is one predicate,
`StartMixin._can_preview_changes` (a folder is set, no stop in flight, no
comparison in flight, no scoped op — deliberately **not** the run state),
consumed by `UiBuildMixin._update_menu_state` for the menu action, the action-bar
button and `SystemTray.set_preview_changes_enabled`, so the three can never
disagree.

The running-side guards keep the click honest:

* a comparison already running returns at once — `EventsMixin._begin_comparison`
  disables the action and `EventsMixin._end_comparison` re-enables it, and both
  marker pairs (`preview_*`, `status_pass_*`) share that window, so a click never
  queues a second full re-hash;
* no link yet: nothing is written, and the window toasts `tip.compare_waiting`
  instead. A `PREVIEW` there could only fail, and a failed preview still emits
  `comparison_end`, which would read as "everything in sync";
* Simulation Mode toasts `simulation.tip`: the whole run is already a preview.

`EventsMixin._stamp_last_check` records the comparison moment in
`SyncStamp.last_check_at` only when no engine error
hit the comparison (`UiBuildMixin._on_engine_error` sets `_comparison_errored`), and
`UiBuildMixin._update_preview_changes_tooltip` renders it through
`tip.compare_last`; the same helper explains the waiting and "Checking…"
states, and pushes one string to the menu action, the icon-only button and the
tray (`SystemTray.set_preview_changes_tooltip`).
`ActionsMixin._show_preview_summary` reports `compare.no_devices` instead of
`preview.no_actions` when `_sync_state` is `no_devices`, so a lone device never
looks in sync.

The action bar button is **icon-only** (`hsync_desktop/main_window/ui.py::UiBuildMixin._load_ui`
clears its text) and uses the bundled `view-refresh` icon (a magnifier reads as
"search"), so the tooltip is the control's only text; it names the same action as
the menu and the tray (`menu.sync.preview`), which is also the log marker the click
writes (`StartMixin._compare_running_engine`).

The status bar is the second entry point: `EventsMixin._render_sync_state` puts a
pointing cursor and `tip.sync_state_click` on the sync-state label while it reports
`pending`/`pending_other`, and `LifecycleMixin.eventFilter` routes that click to
`StartMixin._on_preview_changes`. Any other state keeps the label inert, so the
bar never starts a run by accident.

The p2p **post-initial-sync catch-up** (`EventsMixin._on_connected_refresh`) is
credited only when the preview answers: it arms
`EventsMixin._pending_initial_reconcile` and
`EventsMixin._on_preview_ended` sets `_initial_reconcile_done`. A command the
client never consumed (or a failed preview) therefore cannot burn the one-shot.

The **initial dry-run** launch (`main_window/start.py` → `_on_start` with
`force_dry_run`) ends with a `SYNC` from
`ActionsMixin._show_preview_summary`. That command is written to the client's
stdin, which only the **slave** role reads, while a freshly started node serves
as master first and runs its own dry-run preview before it yields: the phase is
therefore re-armed (`_awaiting_preview_for_sync`) and the `SYNC` is retried on the
next preview, until a live link clears `_is_dry_run_preview` in
`EventsMixin._on_status`. `_dry_run_preview_reported` keeps the "nothing to sync"
toast to a single message.

### Share size

The status bar (right side, before Peers) shows a muted `QLabel`, rendered by
`hsync_desktop/main_window/ui.py::UiBuildMixin._render_share_size` from the single key
`label.share_size_fmt` ("Shared: X / Y"; `Condivisi: X / Y` in Italian). **X** is
the local size and **Y** the whole-share size; when the total is unknown the
label reads "X / —", and it is a bare `—` before the first value arrives.
**Local** reuses the existing `DirectoryScanWorker` scan: it already `stat`s
every file, so the total is an integer sum with no extra I/O
(`hsync_desktop/file_panel/workers.py::DirectoryScanWorker.size_progress` →
`hsync_desktop/file_panel/panel.py::FilePanel.share_size_changed` →
`hsync_desktop/main_window/ui.py::UiBuildMixin._on_share_size_changed`). All three legs carry
the total as an arbitrary-size Python `int` (`Signal(object)`), so a share
above 2 GiB crosses the Qt marshalling intact. Scan teardown parks (never destroys) a still-running thread
(`FilePanel._join_thread`) and the worker always emits `finished` exactly once.
**Total** is the
`folder_size` event's sync-set union (see the client wiki): the remote/master
listing sizes plus local-only pending uploads, so it is the whole share, not
local + remote; scoped runs skip it. While stopped the total is `—` and the scan
value is kept; `_on_process_finished` clears the total and `_prepare_engine_run`
clears it for the new session.

The client emits `folder_size` once per cycle, *before* that cycle's transfers,
so the value it leaves behind describes the folder as of the cycle start.
`FilePanel.refresh_share_size` (`hsync_desktop/file_panel/panel.py::FilePanel.refresh_share_size`)
therefore re-runs the walk in size-only mode
(`hsync_desktop/file_panel/workers.py::DirectoryScanWorker` with `emit_rows=False`: one pass, no counting
pass, no `files_found`/`progress`) when a cycle completes
(`hsync_desktop/main_window/events.py::EventsMixin._on_sync_completed`) and when the process
ends (`hsync_desktop/main_window/events.py::EventsMixin._on_process_finished`), without
reloading the file table. It is skipped while a full scan is already running.
Sizes use `hsync_common.format.format_bytes`.

## updates.py — Release update check (ADR-0048)

`updates.py` answers one question — is a newer release published? — and never
downloads or runs anything. `fetch_latest_version`
(`hsync_desktop/updates.py::fetch_latest_version`) issues a `HEAD` to the pinned
`releases/latest` redirect (`docs_links.LATEST_RELEASE`, guarded by
`docs_links.is_allowed_docs_url`) and reads the tag from the final URL, so no
GitHub API and no token are involved. **Only stable releases are considered**, and
structurally so: the release workflow marks a tag containing `-` as a
prerelease and never as `latest` (`make_latest` / `prerelease` in
`release.yml`), and `releases/latest` resolves to the newest non-prerelease, so
no alpha/beta/rc can reach the dialog. There is no channel selector, and adding
one would mean consulting the releases *index* and filtering it, which
`release_assets.py` deliberately avoids.

`parse_version` (`hsync_desktop/updates.py::parse_version`) returns the dotted
core, normalised from the tag; `is_newer`
(`hsync_desktop/updates.py::is_newer`) applies full SemVer §11 precedence over
the prerelease identifiers: a final release outranks its own prereleases
(`1.1.0 > 1.1.0-beta.1`) and `beta.2 > beta.1`, while build metadata is ignored.
That ordering is what lets a machine running a prerelease be offered the final
release it is waiting for; comparing cores alone made them equal and silently
withheld it. Unparseable input is never reported as an update.

State lives in `QSettings`: `updates/check_enabled` (opt-in, default
`config.DEFAULT_UPDATE_CHECK` = off), `updates/last_check` (when an answer
arrived), `updates/last_auto_check` (when the automatic path spent its slot),
`updates/latest_version` and `updates/dismissed_version`. `should_check`
(`hsync_desktop/updates.py::should_check`) gates the startup path on the flag and a 24 h
interval measured on `updates/last_auto_check` only; `record_check`
(`hsync_desktop/updates.py::record_check`) writes the answer time even when the
request failed, so an offline machine retries tomorrow rather than on every
launch, and spends the interval only with `automatic=True`.

The UI wiring is `ActionsMixin` (`main_window/actions.py::
ActionsMixin.schedule_startup_update_check` → `::ActionsMixin.maybe_check_updates_on_startup`,
and `hsync_desktop/main_window/actions.py::ActionsMixin._check_for_updates`): the first is called
from `hsync_desktop/main.py::main`, immediately for a normal launch and on the first
`MainWindow.showEvent` when autostart launched the app into the tray;
`ActionsMixin._offer_cached_update` covers the launches between two requests, and
the second is the Help-menu `menu.help.updates` action. Both run the blocking
call on `AsyncProbe` (`hsync_desktop/engine/async_probe.py::AsyncProbe`) and render it in
`_on_update_checked`: a failure is reported only for the manual path, a newer
release opens `_offer_update` (Download → the artifact of **this** installation,
`hsync_desktop/release_assets.py::package_url`; the dismissed version is stored per release), an
up-to-date result opens `_show_up_to_date`. Both manual dialogs carry the "check at
startup" switch, and the same preference is also editable in **Settings →
General → Window & Startup** (`hsync_desktop/settings/tab_builders.py::build_general_tab`
builds `update_check`, `hsync_desktop/settings/dialog.py::SettingsDialog.load`/`save`
read and write it). There is one stored value (`updates/check_enabled`), reached
through `updates.is_enabled`/`updates.set_enabled` from both surfaces, so the
Help dialog and the Settings tab cannot diverge on either the value or its
location; its tooltip states that prereleases are never offered and that nothing
is downloaded.

`release_assets.py` answers "which published file is mine?"
(`hsync_desktop/release_assets.py::install_channel`): the snap (`SNAP`) and AppImage (`APPIMAGE`)
markers are checked first, then the platform (`win32`, `darwin`) and the Linux
family from `/etc/os-release` (`ID`/`ID_LIKE` → `.deb` for the Debian family, `.rpm`
for the RPM one). `package_asset` maps that channel plus `platform.machine()` to the
**fixed-name alias** every release publishes (RELEASES.md §5.8), and `package_url`
builds `…/releases/download/v<version>/<alias>` — never the releases *index*, which
renders only its first ten assets behind a "Show all N assets" toggle and hides the
packages the operator is looking for. A channel with no single answer (a snap, which
refreshes itself; an architecture with no build; an unknown distribution) falls back
to the release's **tag** page, whose asset list is complete. ADR-0048 is unchanged:
the button only opens the operator's browser, the app still never downloads or
installs anything.

## splash_screen.py — Welcome splash

`SplashScreen` (`hsync_desktop/splash_screen.py::SplashScreen`) loads `ui/splash_screen.ui`.
It is a fixed 420×330 frameless window whose vertical order is: the horizontal
brand logo (`hsync_desktop/branding.py::LOGO_PATH`, the same wordmark as the README top
banner, drawn `hsync_desktop/branding.py::LOGO_WIDTH` px wide) above the app name
(`app.name`, bold at the default label size), the version line (`about.version`,
`lblVersion`) — the app version (`__version__`) and the engine version on one
line, the latter resolved off the UI thread by
`hsync_desktop/engine/cli.py::BinaryVersionProbe` and shown as an em dash when
undeterminable (`hsync_desktop/about_text.py::version_text`) — the tagline
(`app.tagline`), then the copyright (`about.copyright`) and author (`about.author`)
with space above.

The brand block itself is **shared with the About window**
(`hsync_desktop/brand_panel.py`): `bind_brand_labels`
(`hsync_desktop/brand_panel.py::bind_brand_labels`) resolves the six labels by
their `.ui` object name, `apply_brand_translations`
(`hsync_desktop/brand_panel.py::apply_brand_translations`) fills them,
`set_brand_logo` (`hsync_desktop/brand_panel.py::set_brand_logo`) paints the
wordmark, and `EngineVersionProbeMixin`
(`hsync_desktop/brand_panel.py::EngineVersionProbeMixin`) runs the probe and
writes the em-dash fallback. One implementation, so the two surfaces cannot drift
on a string or on the version line; each keeps its own layout.

As the startup welcome it is a short, click-dismissible overlay
(`hsync_desktop/main.py::SPLASH_MS`, 1500 ms): it is shown **only on the first launch**
(`hsync_desktop/main.py::_should_show_splash`: `ui/splash_shown` absent and
`path/local` empty, so an upgraded install with a configured folder never sees it
again) and **never delays** the main window — `hsync_desktop/main.py::main` calls
`activate_window()` first, then shows the overlay, and connects its `finished` to
the setup-wizard hook. On later launches the window is revealed immediately with
no overlay. A click anywhere, or Esc, dismisses it and emits `finished`; the
Help → About window is a separate dialog (next section), not this widget.

**Frame.** Being frameless, the window draws a 1 px border from the theme's
`QWidget#SplashScreen` rule (`hsync_desktop/themes.py::_COMMON_QSS`, colours `window_bg` /
`window_border`), so it follows light/dark like the rest of the app. A plain
`QWidget` ignores its stylesheet background/border unless `WA_StyledBackground`
is set, so `SplashScreen.__init__` opts into it; `ui/splash_screen.ui`
deliberately carries no stylesheet.
`tests/test_splash_screen.py::TestSplashFrame` guards both halves.

## about_dialog.py — About window

`AboutDialog` (`hsync_desktop/about_dialog.py::AboutDialog`) loads
`ui/about_dialog.ui`: the brand header (logo, app name, `about.version`, tagline)
above a `QTabWidget` with three tabs and a Close button (`action.close`). That
header is the block shared with the splash
(`hsync_desktop/brand_panel.py::bind_brand_labels` /
`hsync_desktop/brand_panel.py::apply_brand_translations` /
`hsync_desktop/brand_panel.py::EngineVersionProbeMixin`), so both surfaces resolve
the same six labels, the same translations and the same engine-version line.
**Information** shows the copyright, the author and the *Project on GitHub* /
*Documentation* buttons (`hsync_desktop/docs_links.py::open_docs_link`).
**Credits** renders one titled group per
`hsync_desktop/credits.py::CREDIT_SECTIONS` entry — display names and handles are
proper nouns and never translated, only the section titles come from the locales —
plus *Full list on GitHub* (`hsync_desktop/docs_links.py::CONTRIBUTORS`).
**License** shows the bundled `LICENSE` (`hsync_desktop/about_dialog.py::license_text`,
resolved from `_MEIPASS` in the frozen build and from the repo root in the source
tree) in a read-only `small_monospace_font` view, with `license.unavailable` when
the file is missing. `initial_tab` selects the tab shown on open (Information by
default). The credits are the runtime twin of the published `CONTRIBUTORS.md`:
`tests/test_credits.py` fails when the two list different people. A person's
platform speciality is prose in the Markdown only and never splits the credits
into extra sections.

## Presentation helpers


| Concern | Code | Notes |
| ------- | ---- | ----- |
| Theme | `themes.py` | `detect_system_theme` (`hsync_desktop/themes.py::detect_system_theme`), palettes `_build_light_palette`/`_build_dark_palette` (`hsync_desktop/themes.py::_build_light_palette`/`hsync_desktop/themes.py::_build_dark_palette`), `apply_theme` (`hsync_desktop/themes.py::apply_theme`). KDE/GTK INI reads (`kdeglobals`, `settings.ini`) go through `kde.py` (`hsync_desktop/kde.py::read_ini`, `hsync_desktop/kde.py::config_home`) |
| Confirmations | `widgets/dialogs.py` | `confirm` (`hsync_desktop/widgets/dialogs.py::confirm`) / `build_confirm_box` (`hsync_desktop/widgets/dialogs.py::build_confirm_box`) — one localized Yes/No box (safe `No` default, optional app icons) used by every hand-built confirmation in the main window and the Settings dialog; `build_destructive_confirm_box` (`hsync_desktop/widgets/dialogs.py::build_destructive_confirm_box`) repeats the verb on the accept button (+ `edit-delete`), keeps the localized Cancel as the default answer and takes the opt-out checkbox |
| Name prompt | `widgets/name_dialog.py` | `ask_name` (`hsync_desktop/widgets/name_dialog.py::ask_name`) — the one single-field prompt (rename/new/duplicate share, file rename): `NAME_DIALOG_MIN_WIDTH` floor so a long title is never clipped, verb label from locale keys, `style_ok_cancel_button_box` icons, optional `(start, length)` pre-selection |
| Form rows | `widgets/forms.py` | `add_row` (`hsync_desktop/widgets/forms.py::add_row`) — the labelled `QFormLayout` row shared by the Settings dialog and the setup wizard: caption in the label column, control in the field column, `setBuddy` for focus/mnemonics, alignment left to the platform style hints |
| Fonts | `fonts.py` | `resolve_system_fonts` (`hsync_desktop/fonts.py::resolve_system_fonts`), `apply_system_fonts` (`hsync_desktop/fonts.py::apply_system_fonts`), `ui_font` (`hsync_desktop/fonts.py::ui_font`), `monospace_font` (`hsync_desktop/fonts.py::monospace_font`), `table_font` (`hsync_desktop/fonts.py::table_font`), `small_monospace_font` (`hsync_desktop/fonts.py::small_monospace_font`), `log_monospace_font` (`hsync_desktop/fonts.py::log_monospace_font`) — desktop UI/monospace fonts + text scaling |
| Icons | `icons.py` | themed SVG load `_load_themed_svg` (`hsync_desktop/icons.py::_load_themed_svg`), `icon` (`hsync_desktop/icons.py::icon`)/`themed_icon` (`hsync_desktop/icons.py::themed_icon`), cache `clear_icon_cache` (`hsync_desktop/icons.py::clear_icon_cache`) |
| Tray | `hsync_desktop/system_tray.py::SystemTray` | tray icon/menu, including the **Notifications** pause submenu (`pause_notifications_requested`, `show_notifications_paused`); `_make_icon` (`hsync_desktop/system_tray.py::_make_icon`) |
| Notifications | `hsync_desktop/notifications.py::NotificationManager` + `hsync_desktop/notification_batch.py::SyncNotificationBatch` | OS notifications gated by the notifications pref, the tray being visible and the tray pause; suppressed while the main window is in the foreground (`is_foreground` callback wired in `main.py`); sync activity leaves as one notification per burst (*Sync activity is coalesced*) |
| Single instance | `hsync_desktop/single_instance.py::SingleInstance` | reject a 2nd launch |
| UI loading | `hsync_desktop/ui/loader.py::UiLoader`, `load_ui_widget` (`hsync_desktop/ui/loader.py::load_ui_widget`) | load `.ui` resources |
| Interface language | `i18n.py` | `tr` (`hsync_desktop/i18n.py::tr`), `init_language` (`hsync_desktop/i18n.py::init_language`), `set_language` (`hsync_desktop/i18n.py::set_language`), `_detect_system_language` (`hsync_desktop/i18n.py::_detect_system_language`), `_install_qt_translator` (`hsync_desktop/i18n.py::_install_qt_translator`) — see *Interface language* below |

### Interface language

`hsync_desktop/main.py::main` calls `hsync_desktop/i18n.py::init_language` before any widget exists. The stored
preference is `appearance/language`: `hsync_desktop/i18n.py::AUTO_LANGUAGE` (the default, and
what an absent or unknown value falls back to) follows the system, any other
supported code pins the language, and `hsync_desktop/i18n.py::set_language` stores the
preference as given so `auto` stays dynamic on later launches.

`hsync_desktop/i18n.py::_detect_system_language` resolves the system language in this order:

1. `QLocale.system()` — resolves the desktop locale even when the C library
   reports `("C", "UTF-8")` (glibc with `LANG=it` or `it_IT@euro`), and reads the
   OS locale directly on Windows/macOS.
2. Python's `locale.getlocale()`.
3. `hsync_desktop/i18n.py::_system_wide_locale` — only when the process names **no
   language** (`hsync_desktop/i18n.py::_process_names_a_language`: the effective
   locale — first non-empty of `hsync_desktop/i18n.py::_LOCALE_PRECEDENCE` — is unset
   or neutral, i.e. a stripped or `C` environment: `sudo`, a service, a container,
   OS autostart, an IDE, a snap). It reads `hsync_desktop/i18n.py::_SYSTEM_LOCALE_FILES` (`/etc/locale.conf`,
   `/etc/default/locale`) with the glibc precedence `LC_ALL` > `LC_MESSAGES` >
   `LANG`.
4. English.

A process locale that names a real language always wins over step 3.
`hsync_desktop/i18n.py::_is_neutral_locale` treats `C`, `C.UTF-8`, `POSIX` and the
empty string as *no language*: launchers export `C.UTF-8` as a placeholder, and
honouring it as a request for English made the same user get a different
language from a terminal and from autostart ([decisions.md](../decisions.md)).
`hsync_desktop/i18n.py::_language_from_locale` maps a POSIX locale name
(`it`, `it_IT`, `it_IT.UTF-8`, `it_IT@euro`) to its supported base code.

`hsync_desktop/i18n.py::set_language` is the **only** writer of
`appearance/language`; `hsync_desktop/settings/dialog.py::SettingsDialog._persist_appearance`
calls it only when the combo changed, so no other appearance commit can store the
preference. `hsync_desktop/i18n.py::language_diagnostics` exposes the stored value, the
resolved language and the locale variables for diagnostics.

The dictionaries above only cover the app's own strings: Qt draws the standard
dialog buttons (`OK`/`Cancel`/`Close`/`Yes`/`No`) from its own `qtbase_<locale>.qm`
catalogues, which the app never sees. `hsync_desktop/i18n.py::_install_qt_translator`
therefore installs a `QTranslator` whenever the language changes (and at
`init_language`), resolving the catalogue directory through
`hsync_desktop/i18n.py::_qt_translations_dir` — `QLibraryInfo` first (a frozen
build points inside its bundle; PyInstaller's Qt hooks collect
`PySide6/Qt/translations`), then the PySide6 package dir, then
`/usr/share/qt6/translations`. English installs none. The module keeps the
translator referenced, since Qt does not own it. A dialog already on screen keeps
the labels it was built with; the app's own dialogs are created on demand.

### Host fonts

The GUI follows the desktop's configured fonts instead of Qt's generic default.
`main.py` forces `QT_QPA_PLATFORMTHEME=generic` on Linux (the GTK3 theme plugin
crashes against the bundled GLib/schemas), so `fonts.py` reads the settings
directly: GNOME/Ubuntu via `gsettings` (`font-name`, `monospace-font-name`,
`text-scaling-factor`) and KDE via `~/.config/kdeglobals` (`[General] font`,
`fixed`), then `apply_system_fonts` sets the UI font on the `QApplication` and
caches the monospace font for the log viewer and license dialog. A configured
family that is not installed is kept (Qt/fontconfig substitutes it, as in a
native app) so the configured size is preserved; only a failed probe or an
unknown desktop falls back to `QFontDatabase.systemFont`. The `gsettings`
subprocess runs with the bundled-library overrides removed
(`hsync_desktop/host_env.py::host_env`) so the host binary does not load the
bundled GLib. No fonts
are bundled. Both dense sizes derive from the same cached monospace font
(`hsync_desktop/fonts.py::_point_smaller_monospace`): the license dialog uses
`small_monospace_font` (`hsync_desktop/fonts.py::small_monospace_font`, one point
smaller, floor 8 pt) and the log viewer uses `log_monospace_font`
(`hsync_desktop/fonts.py::log_monospace_font`, one point smaller, floor 9 pt capped
at the base via `cap_floor_at_base`) because its lines are long. The single-point
step and the 9 pt floor match the GNOME and Windows type scales, so Windows'
Consolas fixed font keeps its size while an 11 pt GNOME base becomes 10 pt, and
the log never outgrows the monospace (e.g. under `compact`, where the base drops
to 8 pt). A pixel-sized base is left at the OS size on every platform. `appearance/font_scale` (`standard`
default / `compact`) scales the resolved UI and monospace bases in
`hsync_desktop/fonts.py::resolve_system_fonts` (`compact` = one point smaller, floor 8 pt), so
every derived font follows. The file table uses `table_font`
(`hsync_desktop/fonts.py::table_font`), the cached UI font with no extra delta: desktop size
with `standard`, one point smaller with `compact` (UI labels `Standard` /
`Slightly reduced`, `locales/en.py` keys `settings.font_size_standard` /
`settings.font_size_compact`). `table_row_height`
(`hsync_desktop/fonts.py::table_row_height`, WCAG 2.2 target size) is applied in
`hsync_desktop/file_panel/transfer_table.py::FileTransferTable.refresh_fonts`, which
`hsync_desktop/main_window/start.py::StartMixin._apply_settings_changes` calls when the preference changes.
A live scale change re-resolves the whole window:
`hsync_desktop/main_window/start.py::StartMixin._apply_settings_changes` applies the new
application font and then calls `hsync_desktop/fonts.py::reset_widget_fonts`, which clears the
font of every widget in the tree. That step is mandatory because the stylesheet
resolves each widget's font at polish time and Qt then treats it as explicitly
set, so `QApplication.setFont` alone leaves the status bar and the share/mode
labels at the previous size (only the widgets that receive an explicit
`setFont` — file table, log view, menus — followed). Clearing alone would also
drop the font the stylesheet declares, so the reset re-polishes each widget
right after: that restores `QGroupBox { font-weight: bold }` on the Settings
section titles and the widget-level stylesheet fonts. Those explicit fonts are
re-applied right after the reset.
The fonts are set programmatically
(`hsync_desktop/main_window/ui.py::UiBuildMixin._load_ui`, `hsync_desktop/about_dialog.py::AboutDialog`);
the QSS pins no `font-family`/`font-size` (`hsync_desktop/themes.py::_COMMON_QSS`) but
does frame the log box via `QPlainTextEdit#logView` (the selector must match the
object name in `ui/main_window.ui`; `tests/test_themes.py::TestObjectNameSelectors`
guards it). The same QSS carries the one `QToolTip` rule, whose `max-width` caps
every tooltip's width. The wrapping itself is done at display time by
`hsync_desktop/widgets/tooltips.py::TooltipWrapFilter` (installed on the app in
`hsync_desktop/main.py`): Qt word-wraps only rich text (`QTipLabel::updateSize`
→ `Qt::mightBeRichText`), so a plain-text tip would stay on one line and the cap
would merely clip it. The filter rewrites the tip as escaped rich text just
before it is shown — for a widget, a `QMenu` action and an item-view cell
(`ToolTipRole`) — leaving `QWidget.toolTip()`/`QAction.toolTip()` plain (the
contract the "show tooltips" preference and the tests rely on). It preserves
Qt's own gating (a menu action's tip shows only when `QMenu.toolTipsVisible` is
set) and forwards the menu-action / view-cell rect so the tip still hides when
the pointer leaves the item.
`tests/test_themes.py::TestCommonQSS` guards the cap; `tests/test_tooltips.py`
guards the wrapping.

### Log panel colors

`build_hsync_args` (`settings/cli_args.py`) launches the engine with
`--color=always` (the client's `--color` contract, `hsync_common.runtime.ColorMode`),
so the raw stdout feed carries the SGR sequences loguru builds from
`hsync_common.logger.LEVEL_STYLES` and `hsync_common.labels.LABEL_STYLES`.
`hsync_desktop/ansi.py::parse_sgr` splits each line into `hsync_desktop/ansi.py::AnsiRun`s (foreground index,
bold, dim) and `hsync_desktop/log_style.py::styled_runs` turns them into `QTextCharFormat`s via
`LOG_COLORS` (`log_style.py`, per theme). Lines without SGR — the Desktop's own
`[<pid>] [desktop] LEVEL:` lines, plain logs — fall back to the same two shared
mappings, matched by `hsync_common.logger.LOG_LINE_RE` (the level, at its grammar
position) and `hsync_desktop/log_style.py::_LABEL_RE` (labels longest-first so
`[REMOTE DOWNLOAD]` never collapses into `[DOWNLOAD]`).

`hsync_desktop/main_window/ui.py::UiBuildMixin._append_log` inserts the runs with a `QTextCursor` (never
`appendPlainText` for styled lines), so the escape sequences are stripped from
`toPlainText()` (copy, tests, `maximumBlockCount` unchanged). Colors are baked
into the formats, so `_rerender_log` (`hsync_desktop/main_window/ui.py::UiBuildMixin._rerender_log`) re-renders the document when the
theme changes, called from `_apply_settings_changes` and
`_on_system_color_scheme_changed`; the re-render works from the plain text and
therefore re-applies the level/label fallback colors.

The panel is bounded on both axes. `hsync_desktop/engine/process.py::HsyncEngine._on_stdout`
emits **one** `log_received` per stdout read (the lines joined by `\n`), and
`hsync_desktop/main_window/ui.py::UiBuildMixin._append_log` splits the payload back and inserts
the whole batch inside a single `beginEditBlock()`/`endEditBlock()`
(`hsync_desktop/main_window/ui.py::UiBuildMixin._insert_log_lines`): the layout, the block
eviction and the scrollbar settle once for the whole burst instead of once per
line. The line count is capped by
`hsync_desktop/main_window/ui.py::_LOG_MAX_BLOCKS` (`QPlainTextEdit.maximumBlockCount`, the
oldest block evicted; the `.ui` declares no cap, so the code is the single source
of truth) and a single line by `hsync_desktop/main_window/ui.py::_LOG_LINE_MAX_CHARS`
(`hsync_desktop/main_window/ui.py::_insert_log_line`, applied after `styled_runs` so an SGR
sequence is never cut in half, marked with `…`).

Dialog buttons use the **bundled (app-theme)** icons: `icon(name)` always prefers
the bundled SVG (recoloured per light/dark) over the system theme, falling back
to the system theme only when no bundled icon exists. The application icon
`hsync-desktop` is bundled in `resources/icons/` and applied in
`hsync_desktop/main.py::_configure_app` together with `setDesktopFileName("hsync-desktop")`, so
the running window's WM_CLASS/app_id matches `hsync-desktop.desktop` and the
taskbar shows the app icon. The app-icon SVG keeps `<svg` at the very top of the
file (no long leading comment): gdk-pixbuf/GNOME only recognizes an SVG when the
root element is within the first bytes, otherwise the icon renders blank. The
dialog accept button's icon is not the only one: the shared builders in
`hsync_desktop/widgets/dialogs.py` set the app icons **at build time** —
`build_confirm_box`/`confirm`/`build_optout_confirm_box` → `dialog-ok` /
`dialog-cancel`, `build_warning_box` → `dialog-ok` — so a Yes/No or Ok choice
never depends on the platform style. An app-wide policy
(`hsync_desktop/icons.py::install_dialog_button_icons`, installed in
`main.py::_configure_app`) is the backstop for a bare `QMessageBox`/
`QDialogButtonBox` built elsewhere: it gives a button the app icon only when none
is set — `Ok`/`Yes`/`Apply`/`AcceptRole` → `dialog-ok`,
`No`/`Cancel`/`Close`/`RejectRole` → `dialog-cancel`, `Save` → `document-save`,
`Discard`/`DestructiveRole` → `edit-delete`, `Retry` → `view-refresh`. An explicit
icon always wins, so a box that must not keep a style-provided glyph sets its own
at build. Where the icon **follows the action**
(`hsync_desktop/icons.py::style_ok_cancel_button_box`), an **Apply** caller passes
`accept_icon_key="dialog-ok"` (the confirm check — the translations sub-dialog
does), while a **Save** caller keeps the default `document-save`
(the floppy, which means *write to disk* — the name prompt, the bandwidth dialog,
the `TrustedKeysDialog` add dialogs and the `.hsyncignore` editor), always paired
with `dialog-cancel` and the translated `settings.cancel` label. The
`TrustedKeysDialog` **Close** button uses `window-close` with the `action.close`
label (translated in every locale).

> Strings shown here must be looked up via `i18n.tr` and exist in all locales
> (see [settings.md](settings.md)).

> **Ampersands.** `QGroupBox`, `QAbstractButton` and the tab bar read `&` as a
> mnemonic marker and underline the character after it, so prose such as
> "Share & Path" or "Save & Retry" renders as "Share_Path" / "Save_Retry"
> unless the sink escapes it. Those sinks must receive
> `hsync_desktop/widgets/text.py::escape_mnemonics` output; menus keep
> the single `&`, which there *is* the Alt shortcut. A `QLabel` without a buddy,
> the combo-box items, window titles and message boxes already show the
> ampersand and take the raw string. `tests/test_mnemonic_escaping.py` scans
> every locale for a leftover single `&` in the Settings and credential dialogs.

## Status bar levels

Level 1 (`bottomBarLayout`) keeps the connection dot/label, the file-set state
(`_sync_state_label`, clickable → Compare), the Simulation and Deletions badges,
the ⚠ problems badge and the **Details ▾** button; a stretch separates the two
answers from the right-hand group. Everything else is reparented into
`UiBuildMixin._build_details_card`'s popover (a `QMenu` holding one
`QWidgetAction` with a `QFormLayout`): role icon/label, group, share size,
peers/users and the session totals, plus a **Bandwidth** action wired to
`ActionsMixin._show_bandwidth_dialog`. The renderers were not touched — the same
widget instances keep updating — and `_refresh_details_card` (`aboutToShow`)
mirrors the app's own visibility with `QFormLayout.setRowVisible`, so the role
row appears only after the election and the group row only when a group exists.
Keys: `details.button`, `tip.details_button`; the bandwidth action reuses
`bandwidth.title`. Guarded by `tests/test_main_window.py::TestStatusBarLevels`.

## Safety badges in the bottom bar

Two independent indicators sit next to the status label of
`ui/main_window.ui` (both hidden by default, both refreshed by
`hsync_desktop/main_window/ui.py::UiBuildMixin` on build, on language change and after the
settings are applied):

- `simulationBadge` — `hsync_desktop/main_window/ui.py::UiBuildMixin._refresh_simulation_state`, driven by
  `hsync_desktop/settings/cli_args.py::is_simulation_mode` (window title suffix and tray
  tooltip change with it).
- `deletionBadge` — `hsync_desktop/main_window/ui.py::UiBuildMixin._refresh_deletion_badge`, driven by
  `hsync_desktop/settings/cli_args.py::get_deletion_policy`: visible only while the deletion
  policy is `keep`, so a device that silently never deletes always says so.
  `get_deletion_policy` is the single read of `sync/deletion_policy`, also used
  by   `hsync_desktop/settings/cli_args.py::build_hsync_args`, so the badge cannot disagree
  with the flag the engine receives.

## Header share selector (named shares)

The window can hold several saved **shares** (see
[settings.md](settings.md#named-shares-multi-share--the-store-and-its-projection)).
`hsync_desktop/main_window/shares.py::SharesMixin` owns the selector:

- The selector is **one control**: `_shares_button` (a `QToolButton` with
  `InstantPopup`) carries the share **name plus a `" ▾"` text glyph**, so there is a
  single hit area for the menu and the chevron matches the **Details** button's
  (`_btn_details`, same text glyph — not a native arrow). `_update_path_display`
  renders the elided name into whichever widget applies: the button when a share
  exists, the `_path_label` only as the unconfigured placeholder. The tooltip carries
  folder + bucket + direction + target
  (`hsync_desktop/main_window/shares.py::SharesMixin._active_header_tooltip`), and
  `themes.py` still hides the style's own menu indicator
  (`QToolButton#sharesButton::menu-indicator`) so only one chevron is painted. The
  **folder icon opens the folder** (`SharesMixin._open_active_folder`);
  unconfigured, the placeholder label opens Settings/wizard
  (`SharesMixin._on_share_name_clicked` via `LifecycleMixin.eventFilter`).
- The menu (`_rebuild_shares_menu`, rebuilt on `aboutToShow`) lists the shares sorted
  by name with the mode icon (`network-p2p` / `network-cloud`) and a check on the
  active one, then **New share…**, **Open folder**, **Manage shares…**.
- **Switch** (`_switch_to_share`): confirm while a sync is running, `stop_and_wait`,
  `snapshot_active`, `apply`, then `_reset_for_share_switch` (clears the run-scoped
  state, `_file_panel.clear()`, swaps the log buffer, `_apply_settings_changes`);
  the app **stays stopped** (no auto-start).
- **Per-share logs**: `hsync_desktop/main_window/ui.py::UiBuildMixin._buffer_log_lines` keeps a bounded raw
  buffer per share (`_log_buffers`); `hsync_desktop/main_window/ui.py::UiBuildMixin._set_log_share`
  renders the active one on switch.
- **Management** (`hsync_desktop/shares/dialog.py::SharesDialog`) delegates every mutation back
  to `SharesMixin` (`_create_share` / `_duplicate_share` / `_rename_share` /
  `_delete_share`), which owns the store, the engine and the switch flow; the dialog
  is a thin view. `_create_share` and `_duplicate_share` refuse a folder another share
  already uses (`shares.error.folder_duplicate`); that rule and its other enforcers
  are listed in `settings.md` (see *Named shares*).
- **Selection == current row**: `hsync_desktop/shares/dialog.py::SharesDialog._refresh`
  rebuilds the list from `hsync_desktop/shares/store.py::ShareStore.shares_sorted` and makes
  the active share the **current** item (`setCurrentItem`); every action reads
  `hsync_desktop/shares/dialog.py::SharesDialog._current_item`, which prefers the selected
  rows. `setCurrentItem` is what keeps actions on the highlighted share: `setSelected`
  alone leaves `currentItem` unset, and Qt makes row 0 current as soon as the list
  takes focus.
- **After a delete**: `hsync_desktop/shares/dialog.py::SharesDialog._neighbour_id` is the row
  that takes the deleted row's place (next, else previous);
  `hsync_desktop/main_window/shares.py::SharesMixin._delete_share` passes it as
  `next_active` to `hsync_desktop/shares/store.py::ShareStore.delete` and the dialog
  re-selects it. The last share is not deletable (`shares.error.last`), so the window
  always has one.
- **Boxes raised from a dialog** (`SharesMixin._warn`, the stop-for-switch `confirm`,
  `hsync_desktop/main_window/start.py::StartMixin._reset_sync_state`) are parented through
  `hsync_desktop/widgets/dialogs.py::dialog_parent` — the active modal window. Parented to
  the main window they were stacked **behind** the manager dialog.

Nothing is configured yet → no share exists → the selector is hidden and the header
keeps the "configure" affordance (see `StartMixin._update_path_display`).
