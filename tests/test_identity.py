from __future__ import annotations

import re
from pathlib import Path

import pytest

from deckmate import identity

pytestmark = pytest.mark.usefixtures("real_state_root")


def test_app_id_is_filesystem_and_launchd_safe() -> None:
    assert re.fullmatch(r"[A-Za-z0-9._-]+", identity.APP_ID)


def test_state_root_is_under_the_support_dir() -> None:
    assert identity.STATE_ROOT == identity.SUPPORT_DIR / "state"
    assert "/tmp" not in str(identity.STATE_ROOT)


def test_hook_fallback_root_matches_identity() -> None:
    script = (
        Path(__file__).resolve().parents[1] / "hooks" / "deckmate-claude-hooks.sh"
    ).read_text()
    from_home = identity.STATE_ROOT.relative_to(Path.home())

    assert f'root="${{DECK_STATE_DIR:-$HOME/{from_home}}}"' in script, (
        "the hook's fallback state root drifted from identity.STATE_ROOT"
    )


def test_the_user_characters_folder_sits_beside_the_tracker_socket() -> None:
    assert identity.LEASE_SOCKET_PATH.parent / "characters" == identity.USER_CHARACTERS_DIR
