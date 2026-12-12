# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Configuration defaults for HSYNC Desktop.

Centralizes all default values used throughout the application
to avoid hardcoding and ensure consistency.
"""

from __future__ import annotations

from hsync_common import defaults
from hsync_common.constants import (
    DELTA_MIN_FILE_SIZE,
    DELTA_MIN_FILE_SIZE_P2P,
    RDV_TRANSPORT_DEFAULT,
)
from hsync_common.disk import BYTES_PER_MB

# QSettings organization and application name
# These are used by QSettings to store application settings
SETTINGS_ORG = "HSYNC"
SETTINGS_APP = "HSYNCDesktop"

# User-facing name: the QApplication name, the Windows logon-item value
# (autostart.py) and the early-CLI dialog title (main.py).
APP_DISPLAY_NAME = "HSYNC Desktop"

# Start hidden in the tray. Shared contract between the OS autostart entry
# (autostart.py writes it) and the startup gate (main.py recognizes it).
MINIMIZED_FLAG = "--minimized"

# Default sync settings
DEFAULT_BUCKET = "my-bucket"
DEFAULT_GROUP = "my-group"

# Connection defaults
DEFAULT_INSECURE = False
DEFAULT_CA_CERT = ""
# Server TLS trust policy (ADR-0036): chain (default) | ask | accept-new |
# strict | none. Passed to hsync-client via --server-trust.
DEFAULT_SERVER_TRUST = "auto"
DEFAULT_HTTP_TIMEOUT = defaults.HTTP_TIMEOUT_DEFAULT
# The settings dialog offers a higher floor than the client's accepted minimum
# (``HSYNC_HTTP_TIMEOUT_MIN``), so a UI-entered probe is never sub-5 seconds.
GUI_HTTP_TIMEOUT_MIN = 5

# Sync defaults
DEFAULT_CONTINUOUS = True
# Deletion policy (shared vocabulary with the client): ``propagate`` applies
# deletions in both directions, ``keep`` never deletes on this device (an
# additive backup target).
DELETION_POLICIES = defaults.DELETION_POLICIES
DEFAULT_DELETION_POLICY = defaults.DELETION_POLICY_DEFAULT
DEFAULT_SYNC_DIRECTION = defaults.SYNC_DIRECTION_DEFAULT
# The periodic full check is the engine's safety net against watcher events that
# were silently missed, so the GUI starts from the same value the CLI uses
# (``hsync_common.defaults.RESYNC_DEFAULT``); 0 in the spin box truly disables it.
DEFAULT_RESYNC_INTERVAL = defaults.RESYNC_DEFAULT
# The client rejects a periodic check below this interval (0 = disabled).
MIN_RESYNC_INTERVAL = defaults.RESYNC_MIN
DEFAULT_RETRY_DELAY = defaults.RECONNECT_DELAY_DEFAULT
DEFAULT_STABILITY_DELAY = defaults.STABILITY_DELAY_DEFAULT
# Upper bound on one upload's stability wait; the same value the client uses
# (``hsync_common.defaults``) so the GUI and the CLI behave identically.
DEFAULT_MAX_WAIT = defaults.MAX_WAIT_TIMEOUT_DEFAULT
DEFAULT_FILTER_PATH = ""
DEFAULT_NO_COMPRESSION = False  # Default for migrating the legacy sync/no_compression setting
DEFAULT_COMPRESSION_ENABLED = True
DEFAULT_DRY_RUN = False
DEFAULT_AUTO_SYNC = False
# Apply the plan without the confirmation dialog when it deletes nothing. The
# first plan of an installation is always shown (``ui/plan_confirmation_seen``),
# so the default never hides what the dialog reports, and a plan that deletes
# always asks.
DEFAULT_AUTO_APPLY = True
# Whether an applied deletion keeps its bytes in the local trash (ADR-0056). The
# dialog has one switch for this and one window below it, so ``0`` never has to
# mean "off" here: ``--trash-retention 0`` keeps entries until the size budget
# evicts them, and off is ``--no-trash``.
DEFAULT_TRASH_ENABLED = True
# Days a deletion stays restorable in the device-local trash (ADR-0056): the
# shared default keeps the GUI's promise and the client's window identical.
DEFAULT_TRASH_RETENTION_DAYS = defaults.TRASH_RETENTION_DAYS_DEFAULT
# Upper bound the spin box offers; the same value the client validates against.
TRASH_RETENTION_DAYS_MAX = defaults.TRASH_RETENTION_DAYS_MAX
# Byte budget of the trash store, edited in whole GB; 0 = derive it from the
# filesystem that hosts the store (the client's own rule, ADR-0056).
DEFAULT_TRASH_MAX_SIZE_GB = defaults.TRASH_MAX_SIZE_MB_DEFAULT // 1024
# GUI-only guardrail: a spin box needs a ceiling, and a terabyte is far beyond
# any share this app is pointed at. The CLI accepts anything up to 1 PiB.
GUI_TRASH_MAX_SIZE_GB_MAX = 1024
# The release update check is opt-in: an installation that never asked about
# updates makes no request outside the servers the operator configured
# (ADR-0048).
DEFAULT_UPDATE_CHECK = False
DEFAULT_MIN_FREE_DISK_SPACE = defaults.MIN_FREE_DISK_SPACE_DEFAULT // BYTES_PER_MB  # MB
# Absolute cap on a single inbound file (--max-inbound-size); the same shared
# default the client uses. 0 = disabled.
DEFAULT_MAX_INBOUND_SIZE = defaults.MAX_INBOUND_SIZE_MB_DEFAULT  # MB
DEFAULT_IGNORE_PATTERNS = ""

# Accepted ranges shared with the CLI (``hsync_common.defaults``): the spin boxes
# and the emitted flags clamp to them, so the GUI never emits a value the CLI
# rejects. GUI_MAX_WAIT_MIN and GUI_RETRY_DELAY_MIN are intentionally taller than
# the CLI minimum: a stale or hand-edited settings file must not park a transfer
# slot (max wait) or hammer a peer (retry delay) below a useful granularity.
RETRY_DELAY_MIN = defaults.RECONNECT_DELAY_MIN
RETRY_DELAY_MAX = defaults.RECONNECT_DELAY_MAX
STABILITY_DELAY_MAX = defaults.STABILITY_DELAY_MAX
MAX_WAIT_MIN = defaults.MAX_WAIT_TIMEOUT_MIN
MAX_WAIT_MAX = defaults.MAX_WAIT_TIMEOUT_MAX
RESYNC_MAX = defaults.RESYNC_MAX
# Free-space reserve: the GUI edits whole MB (spin box) while the shared SSOT is
# bytes and the emitted CLI flag is a size string ("500MB", see cli_args.py).
MIN_FREE_DISK_SPACE_MB_MIN = defaults.MIN_FREE_DISK_SPACE_MIN // BYTES_PER_MB
MIN_FREE_DISK_SPACE_MB_MAX = defaults.MIN_FREE_DISK_SPACE_MAX // BYTES_PER_MB
MAX_INBOUND_SIZE_MB_MIN = defaults.MAX_INBOUND_SIZE_MB_MIN
MAX_INBOUND_SIZE_MB_MAX = defaults.MAX_INBOUND_SIZE_MB_MAX
GUI_MAX_WAIT_MIN = 60
GUI_RETRY_DELAY_MIN = 5

# Advanced tab — engine tuning values from the shared defaults
# (``hsync_common.defaults``). Values matching the client default are omitted
# from the CLI so the engine keeps its own default/auto behaviour.
DEFAULT_MASS_DELETE_GUARD = defaults.MASS_DELETE_GUARD_DEFAULT
DEFAULT_MASS_DELETE_THRESHOLD = defaults.MASS_DELETE_THRESHOLD_DEFAULT  # deletions per cycle
DEFAULT_MASS_DELETE_PERCENT = defaults.MASS_DELETE_PERCENT_DEFAULT  # percent of local files
DEFAULT_AUTOTUNE = True
DEFAULT_MAX_CONCURRENT_TRANSFERS = 0  # 0 = omit (client default, autotuned)
DEFAULT_DELTA_ENABLED = True
# The client's delta floors are byte constants; the dialog works in KB.
DEFAULT_DELTA_MIN_FILE_SIZE_KB = DELTA_MIN_FILE_SIZE // 1024
DEFAULT_DELTA_MIN_FILE_SIZE_P2P_KB = DELTA_MIN_FILE_SIZE_P2P // 1024

# p2p defaults
# p2p is the default mode on a fresh install (no stored p2p/enabled yet).
DEFAULT_P2P_ENABLED = True
DEFAULT_P2P_KEY = ""
DEFAULT_P2P_PORT = 0  # 0 = auto-assign
DEFAULT_RENDEZVOUS_TIMEOUT = 10
DEFAULT_PREFER_MASTER = False
DEFAULT_NEVER_MASTER = False
# P2P master trust policy (ADR-0040): ask (default) | accept-new | strict.
# Passed to hsync-client via --p2p-trust; chain/none never pin, so they are not
# selectable here.
DEFAULT_P2P_TRUST = "auto"
# Optional rendezvous host for cross-network rendezvous (bare hostname; empty =
# mDNS-only). Passed to hsync-client via HSYNC_RENDEZVOUS_SERVER_ENDPOINTS.
DEFAULT_P2P_RENDEZVOUS = ""
# Rendezvous TLS trust policy (ADR-0035): ask | accept-new | strict | none.
# Passed via HSYNC_RENDEZVOUS_TRUST.
DEFAULT_P2P_RENDEZVOUS_TRUST = "auto"


def normalize_trust_value(value: str) -> str:
    """Normalize a stored trust policy to the values the desktop menu offers.

    The legacy ``chain``/``accept-new`` policies are no longer in the GUI; an
    install that still stores one is treated as ``auto`` (prefer a CA chain,
    otherwise pin the first sighting). ``ask``/``strict``/``none`` round-trip
    unchanged.
    """
    return "auto" if value in {"chain", "accept-new"} else value


# Rendezvous transport selector: auto (race QUIC/UDP and TLS/TCP, QUIC
# preferred) | quic | tcp. Passed via --rendezvous-transport. The default is the
# shared ``hsync_common.constants.RDV_TRANSPORT_DEFAULT`` (SSOT).
DEFAULT_P2P_RENDEZVOUS_TRANSPORT = RDV_TRANSPORT_DEFAULT
# Map the master TCP port with UPnP when a rendezvous is used. Passed via
# HSYNC_MAP_DATA_PORT; the client treats it as on only with a discovery server by
# default.
DEFAULT_P2P_UPNP_ENABLED = True
# Exclude the local network: discover peers only through the configured
# discovery server(s), not mDNS. Passed via --no-mdns; only meaningful with a
# discovery server configured (the toggle is disabled otherwise).
DEFAULT_P2P_NO_MDNS = False
# Comma-separated SNTP servers (ADR-0023) passed to hsync-client via the
# HSYNC_NTP_HOSTS environment variable. Empty = client defaults
# (pool.ntp.org, time.cloudflare.com, time.google.com); entries may carry a
# port override (host:port).
DEFAULT_NTP_HOSTS = ""
# Peer-mesh roles in p2p mode, one default per capability (the --no-<role>
# flags when off); the read/source caps are env-only (HSYNC_P2P_PEER_READ_CAP,
# HSYNC_P2P_PEER_SOURCES_MAX).
DEFAULT_P2P_SERVE_BLOCKS = defaults.P2P_SERVE_BLOCKS_DEFAULT
DEFAULT_P2P_FETCH_FROM_PEERS = defaults.P2P_FETCH_FROM_PEERS_DEFAULT
DEFAULT_P2P_PUBLISH_INVENTORY = defaults.P2P_PUBLISH_INVENTORY_DEFAULT
DEFAULT_P2P_PEER_READ_CAP = defaults.P2P_PEER_READ_CAP_DEFAULT
DEFAULT_P2P_PEER_SOURCES_MAX = defaults.P2P_PEER_SOURCES_MAX_DEFAULT

# Bandwidth limits: the client enforces the same [min, max] bounds on
# --limit-upload/--limit-download (``hsync_common.defaults``), so the GUI caps
# its fields and clamps stored values to the same range.
BANDWIDTH_MIN_BPS = defaults.BANDWIDTH_MIN_BPS
BANDWIDTH_MAX_BPS = defaults.BANDWIDTH_MAX_BPS
BANDWIDTH_MAX_MBPS = BANDWIDTH_MAX_BPS / (1024 * 1024)

# Output defaults
DEFAULT_VERBOSE = False
DEFAULT_QUIET = False
DEFAULT_LOGFILE = ""
DEFAULT_SHOW_LOG_PANEL = False

# Appearance defaults
DEFAULT_NOTIFICATIONS = True
# Per-event notification categories (all enabled by default).
NOTIFICATION_CATEGORIES = ("errors", "warnings", "connection", "sync", "peers")
DEFAULT_TOOLTIPS = True
# Global font size: follow the desktop ("standard") or reduce every
# application font by one point ("compact").
FONT_SCALE_STANDARD = "standard"
FONT_SCALE_COMPACT = "compact"
DEFAULT_FONT_SCALE = FONT_SCALE_STANDARD
# Start the GUI at OS login, minimized to the tray (desktop-only; writes an OS
# autostart entry on save, no client CLI flag).
DEFAULT_START_AT_LOGIN = False

# File panel
FILE_BATCH_SIZE = 50
CONSISTENCY_CHECK_INTERVAL_MS = 5000

# How often the status bar re-renders "last sync 3 min ago". Relative wording
# goes stale on its own, and a bar that says "just now" an hour later is wrong;
# the tide only needs to follow the minute hand.
SYNC_STAMP_REFRESH_MS = 30_000
