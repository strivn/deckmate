from __future__ import annotations

from pathlib import Path

APP_ID = "strivn.deckmate"

SUPPORT_DIR = Path.home() / "Library" / "Application Support" / APP_ID

STATE_ROOT = SUPPORT_DIR / "state"

SESSIONS_DIR = STATE_ROOT / "sessions"

LAUNCHD_LABEL = f"com.{APP_ID}"

# The lease socket is under ~/Library, not /tmp: its path is a security boundary.
TRACKER_LAUNCHD_LABEL = f"com.{APP_ID}.tracker"
LEASE_SOCKET_PATH = SUPPORT_DIR / "tracker.sock"

# The dock finds this folder beside the tracker socket, so the two share a parent.
USER_CHARACTERS_DIR = SUPPORT_DIR / "characters"

HOME_LAYOUT_PATH = SUPPORT_DIR / "home.json"

DOCK_LAUNCHD_LABEL = f"com.{APP_ID}.dock"

LOG_DIR = Path.home() / "Library" / "Logs" / APP_ID
LOG_PATH = LOG_DIR / "deck.log"
TRACKER_LOG_PATH = LOG_DIR / "tracker.log"
DOCK_LOG_PATH = LOG_DIR / "dock.log"

LEGACY_TMP_PATHS: tuple[Path, ...] = (
    Path(f"/tmp/{APP_ID}"),
    Path(f"/tmp/{APP_ID}.log"),
    Path(f"/tmp/{APP_ID}.tracker.log"),
    Path(f"/tmp/{APP_ID}.dock.log"),
)
