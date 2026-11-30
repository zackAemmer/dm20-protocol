"""Level-up with the player's choices, Expertise, Jack of All Trades, spell slots from the
SRD tables, and class resource counters (Focus Points, Bardic Inspiration).

Uses trimmed 2024 SRD API data for Bard and Monk (tests/fixtures/srd_2024/, CC-BY-4.0).
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from dm20_protocol import main
from dm20_protocol.level_up_engine import LevelUpEngine, LevelUpError
from dm20_protocol.models import AbilityScore, Character, CharacterClass, Feature, Race
from dm20_protocol.party.moment import plan_updates, sheet_summary
from dm20_protocol.progression import skill_bonus, spell_slots_at
from dm20_protocol.rulebooks.models import SpellDefinition
from dm20_protocol.rulebooks.sources.srd import SRDSource
from dm20_protocol.storage import DnDStorage

FIXTURES = Path(__file__).parent / "fixtures" / "srd_2024"


def _fn(tool):
    return getattr(tool, "fn", tool)


def _class_def(name: str):
    source = SRDSource(version="2024", cache_dir=Path("/nonexistent"))
    data = json.loads((FIXTURES / f"{name}.json").read_text())
    levels = json.loads((FIXTURES / f"{name}_levels.json").read_text())
    return source._map_class(data, levels)


SPELLS = {
    "detect-magic": SpellDefinition(
        index="detect-magic", name="Detect Magic", source="srd-2024", level=1, school="Divination",
        casting_time="Action", range="Self", duration="Concentration, up to 10 minutes",
        components=["V", "S"], ritual=True, concentration=True,
        desc=["You sense the presence of magical effects within 30 feet of yourself."],
        classes=["bard", "cleric", "druid"],
    ),
    "fireball": SpellDefinition(
        index="fireball", name="Fireball", source="srd-2024", level=3, school="Evocation",
        casting_time="Action", range="150 feet", duration="Instantaneous",
        components=["V", "S", "M"], desc=["A bright streak flashes..."], classes=["sorcerer", "wizard"],
    ),
    "magic-missile": SpellDefinition(
        index="magic-missile", name="Magic Missile", source="srd-2024", level=1, school="Evocation",
        casting_time="Action", range="120 feet", duration="Instantaneous",
        components=["V", "S"], desc=["Three glowing darts..."], classes=["sorcerer", "wizard"],
    ),
}


class Rulebooks:
    """Just enough of RulebookManager for the level-up engine and the tools."""

    def __init__(self):
        self.classes = {"bard": _class_def("bard"), "monk": _class_def("monk")}
        self.sources = {"srd-2024": object()}

    def get_class(self, index):
        return self.classes.get(index)

    def get_spell(self, index):
        return SPELLS.get(index)


def _bard(level: int = 1) -> Character:
    bard = _class_def("bard")
    char = Character(
        name="Xiaoxiannv",
        player_name="P2",
        classes=[CharacterClass(name="Bard", level=level, hit_dice=f"{level}d8")],
        race=Race(name="Human"),
        abilities={
            "strength": AbilityScore(score=8), "dexterity": AbilityScore(score=14),
            "constitution": AbilityScore(score=12), "intelligence": AbilityScore(score=12),
            "wisdom": AbilityScore(score=10), "charisma": AbilityScore(score=16),
        },
        hit_points_max=9, hit_points_current=9,
        skill_proficiencies=["Perception", "Persuasion", "Deception"],
        spell_slots=spell_slots_at(bard, level) or {},
        features=[Feature(name="Bardic Inspiration", source="Bard 1"), Feature(name="Spellcasting", source="Bard 1")],
    )
    return char


def _monk(level: int = 1) -> Character:
    return Character(
        name="Xiongda",
        player_name="P1",
        classes=[CharacterClass(name="Monk", level=level, hit_dice=f"{level}d8")],
        race=Race(name="Goliath"),
        abilities={
            "strength": AbilityScore(score=14), "dexterity": AbilityScore(score=16),
            "constitution": AbilityScore(score=14), "intelligence": AbilityScore(score=8),
            "wisdom": AbilityScore(score=14), "charisma": AbilityScore(score=10),
        },
        hit_points_max=10, hit_points_current=10,
        skill_proficiencies=["Athletics", "Insight"],
    )


# --- Rulebook data -----------------------------------------------------------

def test_srd_mapper_builds_slot_table():
    bard = _class_def("bard")
    assert bard.spellcasting.spell_slots[1] == [2]
    assert bard.spellcasting.spell_slots[2] == [3]
    assert bard.spellcasting.spell_slots[3] == [4, 2]
    assert spell_slots_at(bard, 2) == {1: 3}
    assert _class_def("monk").spellcasting is None


# --- Skills ------------------------------------------------------------------

def test_expertise_doubles_and_jack_of_all_trades_adds_half():
    char = _bard(2)
    char.skill_expertise = ["Persuasion"]
    char.features.append(Feature(name="Jack of All Trades", source="Bard 2"))
    assert skill_bonus(char, "Persuasion") == 3 + 4   # CHA +3, expertise 2 x +2
    assert skill_bonus(char, "Deception") == 3 + 2    # proficient
    assert skill_bonus(char, "Stealth") == 2 + 1      # DEX +2, half of +2
    summary = sheet_summary(char)
    assert summary["skills"]["Persuasion"] == "+7"
    assert summary["skills"]["Stealth"] == "+3"
    assert summary["expertise_skills"] == ["Persuasion"]
    assert summary["jack_of_all_trades"] is True


# --- Level-up flow -------------------------------------------------------------

def test_preview_lists_choices_and_changes_nothing():
    char = _bard(1)
    before = char.model_dump()
    preview = LevelUpEngine(Rulebooks()).preview(char)
    assert preview.new_level == 2
    assert preview.expertise_count == 2
    assert preview.expertise_options == ["Deception", "Perception", "Persuasion"]
    assert preview.spell_slots == {1: 3}
    assert preview.new_spells == 1
    assert "Expertise in 2 proficient skills" in preview.text()
    assert char.model_dump() == before


def test_missing_required_choice_refuses_and_changes_nothing():
    char = _bard(1)
    before = char.model_dump()
    with pytest.raises(LevelUpError, match="Expertise in 2"):
        LevelUpEngine(Rulebooks()).level_up(char, require_choices=True)
    assert char.model_dump() == before


def test_bard_level_2_with_choices():
    char = _bard(1)
    result = LevelUpEngine(Rulebooks()).level_up(
        char, expertise=["persuasion", "Perception"], new_spells=["Detect Magic"], require_choices=True,
    )
    assert char.classes[0].level == 2
    assert char.spell_slots == {1: 3}
    assert char.skill_expertise == ["Persuasion", "Perception"]
    assert [s.name for s in char.spells_known] == ["Detect Magic"]
    assert char.spells_known[0].prepared and char.spells_known[0].level == 1
    assert any(f.name == "Jack of All Trades" for f in char.features)
    inspiration = next(f for f in char.features if f.name == "Bardic Inspiration")
    assert (inspiration.uses_max, inspiration.recharge) == (3, "long")
    assert result.expertise_added == ["Persuasion", "Perception"]
    assert skill_bonus(char, "Perception") == 0 + 4
    assert skill_bonus(char, "Stealth") == 2 + 1


@pytest.mark.parametrize("kwargs, message", [
    ({"expertise": ["Stealth", "Persuasion"]}, "isn't proficient in Stealth"),
    ({"expertise": ["Persuasion"]}, "exactly 2"),
    ({"expertise": ["Persuasion", "Perception"], "new_spells": ["Fireball"]}, "level 3 spell"),
    ({"expertise": ["Persuasion", "Perception"], "new_spells": ["Magic Missile"]}, "isn't on the Bard spell list"),
    ({"expertise": ["Persuasion", "Perception"], "new_spells": ["Wish"]}, "not found"),
    ({"expertise": ["Persuasion", "Perception"], "asi_choices": {"charisma": 2}}, "no Ability Score Improvement"),
    ({"expertise": ["Persuasion", "Perception"], "subclass": "lore"}, "subclass at level 3"),
])
def test_invalid_choices_refuse_and_change_nothing(kwargs, message):
    char = _bard(1)
    before = char.model_dump()
    with pytest.raises(LevelUpError, match=message):
        LevelUpEngine(Rulebooks()).level_up(char, **kwargs)
    assert char.model_dump() == before


def test_too_many_spells_refused_but_swap_allowed():
    char = _bard(2)
    char.spells_known = []
    engine = LevelUpEngine(Rulebooks())
    # Level 3 bard: one new prepared spell (5 -> 6); two is too many
    SPELLS["healing-word"] = SPELLS["detect-magic"].model_copy(update={"index": "healing-word", "name": "Healing Word"})
    try:
        with pytest.raises(LevelUpError, match="learns 1 new spell"):
            engine.level_up(char, subclass="College of Lore", new_spells=["Detect Magic", "Healing Word"])
        result = engine.level_up(char, subclass="lore", new_spells=["Detect Magic"])
        assert char.classes[0].subclass == "College of Lore"
        assert result.spells_added == ["Detect Magic"]
        assert char.spell_slots == {1: 4, 2: 2}
    finally:
        SPELLS.pop("healing-word")


def test_choices_later_levels_up_with_notes():
    char = _bard(1)
    result = LevelUpEngine(Rulebooks()).level_up(char, require_choices=False)
    assert char.classes[0].level == 2
    assert "grants Expertise in 2 skills" in result.summary
    assert "can still learn 1 spell" in result.summary


def test_monk_focus_points_grow_and_keep_spent_uses():
    char = _monk(1)
    engine = LevelUpEngine(Rulebooks())
    engine.level_up(char)
    focus = next(f for f in char.features if f.name == "Focus Points")
    assert (focus.uses_max, focus.recharge, focus.uses_used) == (2, "short", 0)
    focus.uses_used = 1
    engine.level_up(char, subclass="Warrior of the Open Hand")
    assert (focus.uses_max, focus.uses_used, focus.uses_remaining) == (3, 1, 2)


def test_bardic_inspiration_becomes_short_rest_at_level_5():
    char = _bard(4)
    engine = LevelUpEngine(Rulebooks())
    engine.level_up(char)
    inspiration = next(f for f in char.features if f.name == "Bardic Inspiration")
    assert inspiration.recharge == "short"


# --- Tools -----------------------------------------------------------------------

@pytest.fixture
def store(tmp_path):
    storage = DnDStorage(data_dir=str(tmp_path / "data"))
    storage.create_campaign("Test", "desc")
    char = _bard(1)
    storage.add_character(char)
    storage.add_character(_monk(2))
    storage._rulebook_manager = Rulebooks()
    with patch.object(main, "storage", storage):
        yield storage


def test_tool_preview_then_level_up(store):
    preview = _fn(main.level_up_character)("Xiaoxiannv", preview=True)
    assert "Nothing has changed yet" in preview and "Expertise in 2" in preview
    refused = _fn(main.level_up_character)("Xiaoxiannv")
    assert refused.startswith("❌ Not levelled up") and "Expertise" in refused
    assert store.get_character("Xiaoxiannv").classes[0].level == 1
    done = _fn(main.level_up_character)(
        "Xiaoxiannv", expertise='["Persuasion", "Perception"]', new_spells='["Detect Magic"]',
    )
    assert done.startswith("✅"), done
    char = store.get_character("Xiaoxiannv")
    assert char.spell_slots == {1: 3} and char.skill_expertise == ["Persuasion", "Perception"]


def test_sync_class_progression_fixes_existing_character(store):
    monk = store.get_character("Xiongda")
    assert not any(f.name == "Focus Points" for f in monk.features)
    out = _fn(main.sync_class_progression)("Xiongda")
    assert out.startswith("✅") and "Focus Points: 2, short rest" in out
    again = _fn(main.sync_class_progression)("Xiongda")
    assert again.startswith("ℹ️")


def test_update_character_expertise(store):
    out = _fn(main.update_character)("Xiaoxiannv", add_skill_expertise='["Stealth"]')
    assert out.startswith("❌ Not updated") and "isn't proficient" in out
    out = _fn(main.update_character)("Xiaoxiannv", add_skill_expertise='["persuasion"]')
    assert "Expertise added: Persuasion" in out
    assert store.get_character("Xiaoxiannv").skill_expertise == ["Persuasion"]
    out = _fn(main.update_character)("Xiaoxiannv", remove_skill_expertise='["Persuasion"]')
    assert "Expertise removed" in out and store.get_character("Xiaoxiannv").skill_expertise == []


def test_moment_updates_spend_focus_points(store):
    _fn(main.sync_class_progression)("Xiongda")
    apply, error = plan_updates(store, {"characters": [{"name": "Xiongda", "use_features": {"Focus Points": 3}}]})
    assert apply is None and "only 2/2 Focus Points left" in error
    apply, error = plan_updates(store, {"characters": [{"name": "Xiongda", "use_features": {"focus points": 1}}]})
    assert error is None
    assert "Focus Points 1/2" in apply()[0]
    assert sheet_summary(store.get_character("Xiongda"))["resources"]["Focus Points"] == "1/2"
