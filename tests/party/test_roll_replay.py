"""Rolls reach phones that were asleep or reconnecting, and combat_action dice reach phones.

Before: roll_dice broadcast only to phones connected at that second, so a locked phone
woken by the narrative's push notification got the narrative (replayed) but never the
dice. combat_action sent no dice at all.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from starlette.testclient import TestClient

from dm20_protocol import main
from dm20_protocol.models import AbilityScore, Character, CharacterClass, Race
from dm20_protocol.party.rolls import RollLog


def test_roll_log_persists_and_filters_by_time(tmp_path):
    log = RollLog(tmp_path)
    first = log.record([{"label": "A", "dice": "1d20", "detail": "[3]", "total": 3}])
    second = log.record([{"label": "B", "dice": "1d6", "detail": "[4]", "total": 4}])
    assert log.record([]) is None
    assert [m["id"] for m in log.since("")] == [first["id"], second["id"]]
    assert [m["id"] for m in log.since(first["timestamp"])] == [second["id"]]
    # Survives a restart, and ids keep counting up
    again = RollLog(tmp_path)
    assert [m["id"] for m in again.since("")] == [first["id"], second["id"]]
    assert again.record([{"label": "C", "dice": "1d4", "detail": "[1]", "total": 1}])["id"] == "roll_0003"


def test_missed_rolls_are_replayed_on_history_request(e2e_server, e2e_tokens):
    # Rolled while no phone was connected
    message = e2e_server.broadcast_rolls([{"label": "Thorin Stealth check", "dice": "1d20+2", "detail": "[15] +2", "total": 17}])
    client = TestClient(e2e_server.app)
    with client.websocket_connect(f"/ws?token={e2e_tokens['elara']}") as ws:
        ws.receive_json()  # connected
        ws.send_json({"type": "history_request", "since": ""})
        got = None
        for _ in range(8):
            msg = ws.receive_json()
            if msg["type"] == "rolls":
                got = msg
                break
    assert got is not None and got["id"] == message["id"]
    assert got["rolls"][0]["label"] == "Thorin Stealth check" and got["rolls"][0]["total"] == 17


def _fighter(name: str) -> Character:
    return Character(
        name=name,
        classes=[CharacterClass(name="Fighter", level=3, hit_dice="3d10")],
        race=Race(name="Human"),
        abilities={a: AbilityScore(score=14) for a in
                   ("strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma")},
        hit_points_max=30, hit_points_current=30, armor_class=5,
    )


def test_combat_action_dice_go_to_phones_without_ac(tmp_path):
    from dm20_protocol.storage import DnDStorage

    storage = DnDStorage(data_dir=str(tmp_path / "data"))
    storage.create_campaign("C", "d")
    storage.add_character(_fighter("Bru"))
    storage.add_character(_fighter("Bandit"))
    sent = []
    server = SimpleNamespace(broadcast_rolls=lambda rolls: sent.append(rolls))
    with patch("dm20_protocol.party.server.get_server_instance", return_value=server), \
         patch.object(main, "storage", storage):
        out = getattr(main.combat_action, "fn", main.combat_action)(attacker="Bru", target="Bandit")
    assert "Attack:" in out
    assert sent, "combat_action sent no dice to the phones"
    attack = sent[0][0]
    assert attack["label"] == "Bru attack on Bandit" and isinstance(attack["total"], int)
    assert all("AC" not in r["detail"] and "DC" not in r["detail"] for r in sent[0])


# ----- dice notation: nothing is dropped silently -----

import pytest


@pytest.mark.parametrize("notation, expected", [
    ("1d20 + 3", 10 + 3),          # spaces used to drop the +3
    ("1d20+5+2", 10 + 7),          # the second modifier used to be dropped
    ("2d6+1d4", 10 + 10 + 10),     # used to read as 2d6+1
    ("2d6+1d4-2", 30 - 2),
    ("d20", 10),
])
def test_dice_expressions_count_every_term(notation, expected):
    with patch("dm20_protocol.main.random.randint", return_value=10):
        out = main._roll_once(notation)
    assert out.endswith(f"= **{expected}**"), out
    assert main._ROLL_LINE.match(out)


@pytest.mark.parametrize("notation", ["1d8+3 slashing", "banana", "1d20++3", "3+1d20x"])
def test_unclear_dice_are_refused(notation):
    assert main._roll_once(notation).startswith("Invalid dice notation")
