"""The DM's memory across sessions.

Found after The Shell Game session 4: the DM had forgotten that Captain Mo agreed in
session 2 to meet at the Wei back door at Zi. Causes: session_start sent only the last
session's note; the adventure log is one file for every campaign, and the session 1-3
events had stayed on the Mac when the campaigns moved to the cloud; there was no tool to
add a promise to an NPC's record.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from dm20_protocol import main
from dm20_protocol.models import (
    NPC, AbilityScore, AdventureEvent, Character, CharacterClass, EventType, Race,
)
from dm20_protocol.storage import DnDStorage


def _fn(tool):
    return getattr(tool, "fn", tool)


def _pc(name: str) -> Character:
    return Character(
        name=name, classes=[CharacterClass(name="Monk", level=2, hit_dice="2d8")], race=Race(name="Goliath"),
        abilities={a: AbilityScore(score=12) for a in
                   ("strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma")},
    )


@pytest.fixture
def store(tmp_path):
    storage = DnDStorage(data_dir=str(tmp_path / "data"))
    storage.create_campaign("Puddleford", "one-shot")
    storage.add_character(_pc("Tansy"))
    storage.add_event(AdventureEvent(event_type=EventType.QUEST, title="Fluffington rescued", description="x"))
    storage.create_campaign("The Shell Game", "main")
    storage.add_character(_pc("Xiongda"))
    storage.add_npc(NPC(name="Captain Mo Tiezhi", attitude="neutral"))
    with patch.object(main, "storage", storage):
        yield storage


def test_events_belong_to_their_campaign(store):
    store.add_event(AdventureEvent(event_type=EventType.SOCIAL, title="Mo agrees", description="Zi at the back door"))
    assert [e.title for e in store.get_events()] == ["Mo agrees"]
    store.load_campaign("Puddleford")
    assert [e.title for e in store.get_events()] == ["Fluffington rescued"]
    assert store.search_events("Zi") == []


def test_untagged_old_events_are_claimed_by_the_campaign_they_mention(store):
    old = AdventureEvent(event_type=EventType.SOCIAL, title="Old", description="d", characters_involved=["Xiongda"])
    other = AdventureEvent(event_type=EventType.SOCIAL, title="Wickmoor", description="d", characters_involved=["X"])
    store._events.extend([old, other])  # as loaded from a log written before tagging
    titles = {e.title for e in store.get_events()}
    assert "Old" in titles and old.campaign == "The Shell Game"
    # An untagged event that names nobody here is still shown (nothing is lost)
    assert "Wickmoor" in titles and other.campaign is None


def test_import_events_keeps_time_and_session_and_skips_duplicates(store):
    payload = json.dumps([
        {"id": "wAbozhnu", "event_type": "social", "title": "Truce with Mo",
         "description": "Mo will wait at the Wei back door at the hour of Zi.",
         "timestamp": "2026-11-20T23:54:23", "session_number": 2, "importance": 4,
         "characters_involved": ["Xiaoxiannv", "Xiongda"], "campaign": "ignored"},
    ])
    out = _fn(main.import_events)(events=payload)
    assert out.startswith("✅ Imported 1")
    event = store.search_events("hour of Zi")[0]
    assert event.session_number == 2 and event.timestamp.year == 2026 and event.campaign == "The Shell Game"
    assert "1 already present" in _fn(main.import_events)(events=payload)
    assert _fn(main.import_events)(events='[{"title": "no type"}]').startswith("❌ Not imported")


def test_update_npc_keeps_promises(store):
    out = _fn(main.update_npc)("Mo", add_note="Session 2: waits at the Wei back door at Zi.")
    assert out.startswith("✅ Updated Captain Mo Tiezhi")
    _fn(main.update_npc)("Mo", add_note="Session 4: wants paper or a witness.", attitude="friendly")
    npc = store.get_npc("Captain Mo Tiezhi")
    assert npc.notes.splitlines() == ["Session 2: waits at the Wei back door at Zi.", "Session 4: wants paper or a witness."]
    assert npc.attitude == "friendly"
    assert _fn(main.update_npc)("Nobody", add_note="x").startswith("❌ Not updated")
    assert _fn(main.update_npc)("Mo", relationships="[1]").startswith("❌ Not updated")


def test_session_start_shows_every_session_key_events_and_the_cast(store):
    for n, text in ((1, "The job at the tea house."), (2, "Truce: Mo waits at the back door at Zi."), (3, "The pot eats first.")):
        _fn(main.add_session_note)(session_number=n, summary=text, title=f"S{n}")
    store.add_event(AdventureEvent(event_type=EventType.SOCIAL, title="Truce with Mo",
                                   description="Mo waits at Zi.", importance=4, session_number=2))
    store.add_event(AdventureEvent(event_type=EventType.SOCIAL, title="Small talk", description="x", importance=2))
    _fn(main.update_npc)("Mo", add_note="Session 2: waits at the Wei back door at Zi.")
    story = main._story_so_far()
    for text in ("The job at the tea house.", "Mo waits at the back door at Zi.", "The pot eats first."):
        assert text in story
    assert "S2 Truce with Mo" in story and "Small talk" not in story
    assert "Captain Mo Tiezhi (neutral): Session 2: waits at the Wei back door at Zi." in story


def test_story_shortens_oldest_notes_when_too_long(store):
    with patch.object(main, "STORY_CHAR_BUDGET", 300):
        _fn(main.add_session_note)(session_number=1, summary="old " * 300)
        _fn(main.add_session_note)(session_number=2, summary="new " * 50)
        story = main._story_so_far()
    assert story.count("new") == 50 and "Shortened: sessions 1" in story


def test_get_sessions_full_text(store):
    _fn(main.add_session_note)(session_number=1, summary="word " * 80, title="Long")
    assert _fn(main.get_sessions)(session_number=1).count("word") == 80
    assert _fn(main.get_sessions)(full=True).count("word") == 80
    assert _fn(main.get_sessions)().count("word") < 80
    assert _fn(main.get_sessions)(session_number=9).startswith("No note for session 9")


def test_session_end_records_npc_promises(store):
    with patch("dm20_protocol.party.server.get_server_instance", return_value=None), \
         patch.object(main, "backup_campaigns", lambda message="": "Backup complete.", create=True):
        bad = _fn(main.session_end)(session_number=4, summary="s", npc_notes='{"Nobody": "x"}', stop_party=False)
        assert bad.startswith("Not saved") and store.get_sessions() == []
        _fn(main.session_end)(session_number=4, summary="s", stop_party=False,
                              npc_notes='{"Mo": "Wants paper or a witness before acting."}')
    assert "Session 4: Wants paper or a witness before acting." in store.get_npc("Captain Mo Tiezhi").notes
