"""Rules that come from a character's class and level, worked out in one place.

- Skill bonuses with proficiency, Expertise (double proficiency) and Jack of All Trades
  (half proficiency, rounded down, on skills the character isn't proficient in).
- Spell slots and spell counts for a class level, from the loaded rulebook.
- Class resources with a use counter (Focus Points, Ki, Sorcery Points, Rage,
  Bardic Inspiration), sized from the class level and kept on the sheet as features.

Used by the level-up engine, the DM's sheet summary (party/moment.py), get_character and
the sync_class_progression tool, so every place shows the same numbers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .models import Character, Feature

SKILL_ABILITY: dict[str, str] = {
    "Acrobatics": "dexterity", "Animal Handling": "wisdom", "Arcana": "intelligence",
    "Athletics": "strength", "Deception": "charisma", "History": "intelligence",
    "Insight": "wisdom", "Intimidation": "charisma", "Investigation": "intelligence",
    "Medicine": "wisdom", "Nature": "intelligence", "Perception": "wisdom",
    "Performance": "charisma", "Persuasion": "charisma", "Religion": "intelligence",
    "Sleight of Hand": "dexterity", "Stealth": "dexterity", "Survival": "wisdom",
}

_SKILL_BY_KEY = {s.lower().replace(" ", "").replace("_", "").replace("-", ""): s for s in SKILL_ABILITY}


def canonical_skill(name: Any) -> Optional[str]:
    """'perception', 'Sleight_of_hand', 'Skill: Stealth' -> canonical name; None if not a skill."""
    key = str(name or "").lower()
    if ":" in key:
        key = key.split(":", 1)[1]
    key = key.replace(" ", "").replace("_", "").replace("-", "")
    return _SKILL_BY_KEY.get(key)


def _has_feature(character: Character, name: str) -> bool:
    wanted = name.lower()
    names = [f.name for f in character.features] + list(character.features_and_traits)
    return any(str(n).lower().split(" (")[0].strip() == wanted for n in names)


def has_jack_of_all_trades(character: Character) -> bool:
    return _has_feature(character, "jack of all trades")


def proficient_skills(character: Character) -> set[str]:
    return {s for s in (canonical_skill(x) for x in character.skill_proficiencies) if s}


def expertise_skills(character: Character) -> set[str]:
    return {s for s in (canonical_skill(x) for x in character.skill_expertise) if s}


def skill_bonus(character: Character, skill: str) -> int:
    """Ability modifier plus proficiency: x2 with Expertise, half (rounded down) with
    Jack of All Trades on a skill the character isn't proficient in."""
    skill = canonical_skill(skill) or skill
    ability = character.abilities.get(SKILL_ABILITY.get(skill, ""), None)
    mod = ability.mod if ability else 0
    prof = character.proficiency_bonus
    if skill in proficient_skills(character):
        return mod + (2 * prof if skill in expertise_skills(character) else prof)
    if has_jack_of_all_trades(character):
        return mod + prof // 2
    return mod


def skill_bonuses(character: Character) -> dict[str, int]:
    return {skill: skill_bonus(character, skill) for skill in SKILL_ABILITY}


# ---------------------------------------------------------------------------
# Spellcasting by class level
# ---------------------------------------------------------------------------

def _level_spellcasting(class_def, level: int) -> dict:
    """The per-level spellcasting block the SRD gives (2014 and 2024), or {}."""
    info = (getattr(class_def, "class_levels", None) or {}).get(level)
    specific = getattr(info, "class_specific", None)
    if not isinstance(specific, dict):
        return {}
    block = specific.get("spellcasting")
    return block if isinstance(block, dict) else {}


def spell_slots_at(class_def, level: int) -> Optional[dict[int, int]]:
    """Max spell slots for a single-class character at `level`, or None if the
    rulebook has no slot table for this class (not a caster)."""
    sc = getattr(class_def, "spellcasting", None)
    table = getattr(sc, "spell_slots", None) if sc else None
    if isinstance(table, dict) and table:
        row = table.get(level) or []
        return {i + 1: int(n) for i, n in enumerate(row) if int(n) > 0}
    block = _level_spellcasting(class_def, level)
    if any(k.startswith("spell_slots_level_") for k in block):
        return {
            n: int(block.get(f"spell_slots_level_{n}", 0))
            for n in range(1, 10)
            if int(block.get(f"spell_slots_level_{n}", 0) or 0) > 0
        }
    return None


def spell_counts_at(class_def, level: int) -> tuple[Optional[int], Optional[int]]:
    """(cantrips known, spells known or prepared) at `level`; None where the rulebook
    gives no number."""
    block = _level_spellcasting(class_def, level)
    cantrips = block.get("cantrips_known")
    spells = block.get("spells_known", block.get("prepared_spells"))
    return (
        int(cantrips) if isinstance(cantrips, (int, float)) else None,
        int(spells) if isinstance(spells, (int, float)) else None,
    )


# ---------------------------------------------------------------------------
# Class resources
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Resource:
    name: str
    uses_max: int
    recharge: str  # "short" or "long"
    short_rest_regain: Optional[int] = None
    description: str = ""


def class_resources(character: Character, class_def, class_level: int) -> list[Resource]:
    """Counters a class has at `class_level` (only those with at least one use)."""
    info = (getattr(class_def, "class_levels", None) or {}).get(class_level)
    specific = getattr(info, "class_specific", None)
    specific = specific if isinstance(specific, dict) else {}
    cls = str(getattr(class_def, "name", "")).lower()
    out: list[Resource] = []

    def number(key: str) -> int:
        value = specific.get(key)
        return int(value) if isinstance(value, (int, float)) else 0

    if cls == "monk":
        if number("focus_points"):
            out.append(Resource("Focus Points", number("focus_points"), "short",
                                description="Spend on Flurry of Blows, Patient Defense, Step of the Wind and other Monk features. All come back on a short or long rest."))
        elif number("ki_points"):
            out.append(Resource("Ki Points", number("ki_points"), "short",
                                description="Spend on Flurry of Blows, Patient Defense, Step of the Wind and other Monk features. All come back on a short or long rest."))
    elif cls == "sorcerer" and number("sorcery_points"):
        out.append(Resource("Sorcery Points", number("sorcery_points"), "long",
                            description="Spend on Metamagic or to create spell slots. All come back on a long rest."))
    elif cls == "barbarian" and number("rage_count"):
        uses = number("rage_count")
        if uses < 99:  # 2014 level 20: unlimited
            out.append(Resource("Rage", uses, "long", short_rest_regain=1,
                                description="Enter a Rage as a bonus action. One use back on a short rest, all on a long rest."))
    elif cls == "bard":
        cha = character.abilities.get("charisma")
        uses = max(1, cha.mod if cha else 0)
        font = class_level >= 5
        out.append(Resource("Bardic Inspiration", uses, "short" if font else "long",
                            description="Give an ally a Bardic Inspiration die. "
                                        + ("All uses come back on a short or long rest (Font of Inspiration)."
                                           if font else "All uses come back on a long rest.")))
    return out


def sync_resources(character: Character, class_def, class_level: int) -> list[str]:
    """Create or resize the class's resource counters. Spent uses stay spent;
    a bigger maximum adds the difference as fresh uses. Returns change notes."""
    notes: list[str] = []
    for res in class_resources(character, class_def, class_level):
        existing = next((f for f in character.features if f.name.lower() == res.name.lower()), None)
        if existing is None:
            character.features.append(Feature(
                name=res.name, source=f"{class_def.name} {class_level}", description=res.description,
                level_gained=class_level, uses_max=res.uses_max, recharge=res.recharge,
                short_rest_regain=res.short_rest_regain,
            ))
            notes.append(f"{res.name}: {res.uses_max}, {res.recharge} rest")
            continue
        changed = (existing.uses_max != res.uses_max or existing.recharge != res.recharge
                   or existing.short_rest_regain != res.short_rest_regain)
        if not changed:
            continue
        old = existing.uses_label() or "no limit"
        existing.uses_max = res.uses_max
        existing.recharge = res.recharge
        existing.short_rest_regain = res.short_rest_regain
        existing.uses_used = min(existing.uses_used, res.uses_max)
        if res.description and not existing.description:
            existing.description = res.description
        notes.append(f"{res.name}: {old} -> {existing.uses_label()}")
    return notes
