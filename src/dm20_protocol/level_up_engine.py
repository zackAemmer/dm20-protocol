"""Level-Up Engine — handle character progression from one level to the next.

Given a Character and a RulebookManager, the engine increments level,
calculates HP increase, adds class features, updates spell slots, handles
ASI choices, and manages subclass selection.
"""

from __future__ import annotations

import random
from typing import Any

from pydantic import BaseModel

from .models import AbilityScore, Character, Feature, Spell
from .progression import (
    canonical_skill,
    expertise_skills,
    proficient_skills,
    spell_counts_at,
    spell_slots_at,
    sync_resources,
)
from .rulebooks.manager import RulebookManager
from .rulebooks.models import ClassDefinition


# Standard ASI levels (most classes)
STANDARD_ASI_LEVELS = {4, 8, 12, 16, 19}

# Fighter gets extra ASI at levels 6 and 14
FIGHTER_EXTRA_ASI_LEVELS = {6, 14}

# Rogue gets extra ASI at level 10
ROGUE_EXTRA_ASI_LEVEL = {10}

# Ability abbreviation → full name
ABILITY_NAMES = {
    "STR": "strength",
    "DEX": "dexterity",
    "CON": "constitution",
    "INT": "intelligence",
    "WIS": "wisdom",
    "CHA": "charisma",
}

ALL_ABILITIES = set(ABILITY_NAMES.values())

# Flat max-HP bonuses gained on every level-up, keyed by normalized trait/feat
# name (the text before any " (" or ":" suffix, lowercased).
# Dwarven Toughness: +1 HP per level (2024 Dwarf). Tough feat: +2 HP per level.
FLAT_HP_PER_LEVEL = {
    "dwarven toughness": 1,
    "tough": 2,
}

# Maximum ability score (without magic items)
MAX_ABILITY_SCORE = 20


class LevelUpError(Exception):
    """Raised when level-up cannot proceed."""


class LevelUpResult(BaseModel):
    """Summary of changes applied during level-up."""

    new_level: int
    hp_gained: int
    features_added: list[str]
    spell_slots_changed: bool
    asi_applied: dict[str, int] | None = None
    subclass_set: str | None = None
    proficiency_bonus_changed: bool
    expertise_added: list[str] = []
    spells_added: list[str] = []
    spells_removed: list[str] = []
    resources_changed: list[str] = []
    feat_taken: str | None = None
    summary: str


class LevelUpPreview(BaseModel):
    """What the next level gives and which choices the player has to make. Changes nothing."""

    character: str
    class_name: str
    new_level: int
    total_level: int
    hp_average: int
    features: list[str]
    proficiency_bonus: int
    spell_slots: dict[int, int] | None = None
    resources: list[str] = []
    # Choices
    needs_subclass: bool = False
    subclass_options: list[str] = []
    needs_asi_or_feat: bool = False
    expertise_count: int = 0
    expertise_options: list[str] = []
    new_cantrips: int | None = None
    new_spells: int | None = None
    max_spell_level: int | None = None

    def text(self) -> str:
        lines = [
            f"{self.character}: {self.class_name} {self.new_level - 1} -> {self.new_level}"
            f" (total level {self.total_level}). Nothing has changed yet.",
            f"- HP: +{self.hp_average} (average; or roll)",
            f"- Features: {', '.join(self.features) or '(none)'}",
            f"- Proficiency bonus: +{self.proficiency_bonus}",
        ]
        if self.spell_slots is not None:
            lines.append("- Spell slots: " + (", ".join(f"L{k}: {v}" for k, v in sorted(self.spell_slots.items())) or "(none)"))
        if self.resources:
            lines.append(f"- Resources: {', '.join(self.resources)}")
        choices = []
        if self.needs_subclass:
            choices.append("subclass (`subclass`): " + (", ".join(self.subclass_options) or "see the rulebook"))
        if self.needs_asi_or_feat:
            choices.append("Ability Score Improvement (`asi_choices`, +2 or +1/+1) or a feat (`feat`)")
        if self.expertise_count:
            choices.append(
                f"Expertise in {self.expertise_count} proficient skills (`expertise`): "
                + (", ".join(self.expertise_options) or "(no proficient skills without Expertise)")
            )
        if self.new_cantrips:
            choices.append(f"{self.new_cantrips} new cantrip(s) (`new_spells`)")
        if self.new_spells:
            choices.append(
                f"{self.new_spells} new spell(s) of level {self.max_spell_level or 1} or lower (`new_spells`)"
            )
        if self.max_spell_level:
            choices.append("optional: swap one known spell (`remove_spells` plus one more in `new_spells`)")
        lines.append("Player choices:" if choices else "No choices to make.")
        lines.extend(f"  - {c}" for c in choices)
        return "\n".join(lines)


def target_class_subclass(target_class) -> str | None:
    return getattr(target_class, "subclass", None) or None


class LevelUpEngine:
    """Handle character level progression using rulebook data."""

    def __init__(self, rulebook_manager: RulebookManager) -> None:
        self.rm = rulebook_manager

    def preview(self, character: Character, *, class_name: str | None = None) -> LevelUpPreview:
        """Describe the next level and the choices it needs, without changing anything."""
        if character.total_level >= 20:
            raise LevelUpError("Character is already at maximum level (20).")
        target_class, class_def, current_level, is_new = self._resolve_target(character, class_name)
        new_level = current_level + 1
        total = character.total_level + 1
        level_info = class_def.class_levels.get(new_level)
        features = list(level_info.features) if level_info else []

        con = character.abilities.get("constitution", AbilityScore(score=10)).mod
        hp = max(class_def.hit_die // 2 + 1 + con, 1) + self._flat_hp_per_level(character)

        single = not character.is_multiclass and not is_new
        slots = spell_slots_at(class_def, new_level) if single else None
        old_c, old_s = spell_counts_at(class_def, current_level) if current_level else (0, 0)
        new_c, new_s = spell_counts_at(class_def, new_level)
        max_spell_level = max(slots) if slots else None

        expertise_count = self._expertise_grant(features)
        options = sorted(proficient_skills(character) - expertise_skills(character))

        # Resources as they will be after the level (Bardic Inspiration depends on CHA, unchanged here)
        probe = character.model_copy(deep=True)
        resources = sync_resources(probe, class_def, new_level)

        return LevelUpPreview(
            character=character.name,
            class_name=class_def.name,
            new_level=new_level,
            total_level=total,
            hp_average=hp,
            features=features,
            proficiency_bonus=2 + (total - 1) // 4,
            spell_slots=slots,
            resources=resources,
            needs_subclass=(new_level == class_def.subclass_level and not target_class_subclass(target_class)),
            subclass_options=list(class_def.subclasses or []),
            needs_asi_or_feat=self._is_asi_level(new_level, class_def.name),
            expertise_count=expertise_count,
            expertise_options=options,
            new_cantrips=None if new_c is None else max(0, new_c - (old_c or 0)),
            new_spells=None if new_s is None else max(0, new_s - (old_s or 0)),
            max_spell_level=max_spell_level,
        )

    def level_up(
        self,
        character: Character,
        *,
        class_name: str | None = None,
        hp_method: str = "average",
        asi_choices: dict[str, int] | None = None,
        feat: str | None = None,
        subclass: str | None = None,
        new_spells: list[str] | None = None,
        remove_spells: list[str] | None = None,
        expertise: list[str] | None = None,
        require_choices: bool = False,
    ) -> LevelUpResult:
        """Level up a character by one level.

        Every input is checked before anything changes: if a choice is invalid (or,
        with require_choices, missing) LevelUpError is raised and the character is
        untouched.

        Args:
            character: The character to level up (modified in-place on success).
            class_name: Which class to level up (required for multiclass).
                        If None, levels up the primary (first) class.
            hp_method: "average" (default, PHB standard) or "roll".
            asi_choices: Ability score improvements, e.g. {"strength": 2}
                         or {"strength": 1, "dexterity": 1}. Total must be 2.
            feat: A feat taken instead of the Ability Score Improvement (added as a feature).
            subclass: Subclass name to set (required at subclass_level).
            new_spells: Spells (and cantrips) learned, by name. Looked up in the rulebook
                        and added to the character's spells, prepared.
            remove_spells: Known spells swapped out at this level.
            expertise: Proficient skills that gain Expertise at an Expertise level.
            require_choices: Refuse when a choice this level needs is missing
                             (subclass, ASI or feat, Expertise).

        Returns:
            LevelUpResult with summary of all changes.

        Raises:
            LevelUpError: If level-up cannot proceed. Nothing has changed then.
        """
        # ---------------- Validate everything first ----------------
        if character.total_level >= 20:
            raise LevelUpError("Character is already at maximum level (20).")
        if hp_method not in ("average", "roll"):
            raise LevelUpError(f"Unknown hp_method: '{hp_method}'. Use 'average' or 'roll'.")

        target_class, class_def, current_level, is_new_class = self._resolve_target(character, class_name)
        new_level = current_level + 1
        level_info = class_def.class_levels.get(new_level)
        level_features = list(level_info.features) if level_info else []

        missing: list[str] = []

        subclass_due = new_level == class_def.subclass_level and not target_class_subclass(target_class)
        if subclass:
            if new_level < class_def.subclass_level:
                raise LevelUpError(
                    f"{class_def.name} chooses a subclass at level {class_def.subclass_level}, "
                    f"not {new_level}; leave out subclass."
                )
            subclass = self._validate_subclass(class_def, subclass)
        elif subclass_due:
            missing.append(
                "subclass (`subclass`): " + (", ".join(class_def.subclasses) or "see the rulebook")
            )

        asi_due = self._is_asi_level(new_level, class_def.name)
        if asi_choices and feat:
            raise LevelUpError("Choose either asi_choices or feat for this level, not both.")
        if (asi_choices or feat) and not asi_due:
            raise LevelUpError(
                f"{class_def.name} level {new_level} has no Ability Score Improvement; "
                "leave out asi_choices and feat."
            )
        normalized_asi = self._normalize_asi(asi_choices) if asi_choices else None
        feat = feat.strip() if feat else None
        if asi_due and not (normalized_asi or feat):
            missing.append("Ability Score Improvement (`asi_choices`) or a feat (`feat`)")

        expertise_due = self._expertise_grant(level_features)
        chosen_expertise = self._validate_expertise(character, expertise or [], expertise_due)
        if expertise_due and not chosen_expertise:
            options = sorted(proficient_skills(character) - expertise_skills(character))
            missing.append(
                f"Expertise in {expertise_due} proficient skills (`expertise`): "
                + (", ".join(options) or "(none available)")
            )

        single_class_after = not character.is_multiclass and not is_new_class
        spells_to_add, spells_to_remove = self._validate_spells(
            character, class_def, current_level, new_level,
            new_spells or [], remove_spells or [], single_class_after,
        )

        if missing and require_choices:
            raise LevelUpError(
                "Not levelled up: this level needs the player's choice of "
                + "; ".join(missing)
                + ". Call level_up_character with preview=true to see everything, or "
                  "choices_later=true to level up now and record the choices afterwards."
            )

        # ---------------- Apply ----------------
        if is_new_class:
            character.classes.append(target_class)
            target_class.level = 1
        else:
            target_class.level = new_level

        old_prof_bonus = character.proficiency_bonus
        changes: list[str] = []

        # 1. Report level change
        if is_new_class:
            changes.append(f"Multiclass: added {target_class.name} (level 1)")
        else:
            changes.append(f"{target_class.name} Level: {current_level} -> {new_level}")

        # 2. Calculate and apply HP increase
        hp_gained = self._calculate_hp_increase(
            class_def.hit_die, character, hp_method
        )
        character.hit_points_max += hp_gained
        character.hit_points_current += hp_gained
        changes.append(f"HP: +{hp_gained} (max now {character.hit_points_max})")

        # 3. Update hit dice
        hit_dice_type = f"d{class_def.hit_die}"
        character.hit_dice_type = hit_dice_type
        total_level = character.total_level
        character.hit_dice_remaining = f"{total_level}{hit_dice_type}"
        target_class.hit_dice = f"{new_level}{hit_dice_type}"

        # 4. Add class features from this level
        features_added = self._add_level_features(character, class_def, new_level)
        if features_added:
            changes.append(f"Features: {', '.join(features_added)}")

        # 5. Subclass
        subclass_set = None
        if subclass:
            target_class.subclass = subclass
            subclass_set = subclass
            changes.append(f"Subclass: {subclass_set}")
        elif subclass_due:
            changes.append(
                f"NOTE: Level {new_level} is the subclass selection level "
                f"for {class_def.name}. Available: {', '.join(class_def.subclasses) or 'check rulebook'}. "
                f"Use update_character to set subclass later."
            )

        # 6. ASI or feat
        asi_applied = None
        if normalized_asi:
            asi_applied = self._apply_asi(character, normalized_asi)
            asi_desc = ", ".join(f"{k.capitalize()} +{v}" for k, v in asi_applied.items())
            changes.append(f"ASI: {asi_desc or 'no change (scores already at 20)'}")
        elif feat:
            self._add_feat(character, feat, class_def.name, new_level)
            changes.append(f"Feat: {feat}")
        elif asi_due:
            changes.append(
                f"NOTE: Level {new_level} grants an Ability Score Improvement. "
                "Use update_character to adjust ability scores, or add_features for a feat."
            )

        # 7. Expertise
        if chosen_expertise:
            for skill in chosen_expertise:
                if skill not in character.skill_expertise:
                    character.skill_expertise.append(skill)
            changes.append(f"Expertise: {', '.join(chosen_expertise)}")
        elif expertise_due:
            changes.append(
                f"NOTE: Level {new_level} grants Expertise in {expertise_due} skills. "
                "Use update_character add_skill_expertise to record them."
            )

        # 8. Spell slots (single-class only; multiclass slots combine caster levels)
        spell_slots_changed = False
        if single_class_after:
            spell_slots_changed = self._update_spell_slots(character, class_def, new_level)
            if spell_slots_changed:
                slots_str = ", ".join(
                    f"L{k}: {v}" for k, v in sorted(character.spell_slots.items())
                )
                changes.append(f"Spell slots: {slots_str}")
        elif spell_slots_at(class_def, new_level):
            changes.append(
                "NOTE: multiclass spell slots combine caster levels; set them with "
                "update_character spell_slots."
            )

        # 9. Spells
        for spell in spells_to_remove:
            character.spells_known.remove(spell)
        for spell in spells_to_add:
            character.spells_known.append(spell)
        if spells_to_remove:
            changes.append(f"Spells removed: {', '.join(s.name for s in spells_to_remove)}")
        if spells_to_add:
            changes.append(f"Spells added: {', '.join(s.name for s in spells_to_add)}")

        # 10. Class resources (after ASI: Bardic Inspiration uses follow CHA)
        resources_changed = sync_resources(character, class_def, new_level)
        if resources_changed:
            changes.append(f"Resources: {'; '.join(resources_changed)}")

        # 11. Proficiency bonus — model_validator only runs on construction,
        # so we must recalculate manually after mutating level in-place.
        character.proficiency_bonus = 2 + (character.total_level - 1) // 4
        new_prof_bonus = character.proficiency_bonus
        prof_changed = new_prof_bonus != old_prof_bonus
        if prof_changed:
            changes.append(
                f"Proficiency bonus: +{old_prof_bonus} -> +{new_prof_bonus}"
            )

        # Spells the player may still pick (reminder only)
        if single_class_after:
            old_c, old_s = spell_counts_at(class_def, current_level) if current_level else (0, 0)
            new_c, new_s = spell_counts_at(class_def, new_level)
            added_c = sum(1 for s in spells_to_add if s.level == 0) - sum(1 for s in spells_to_remove if s.level == 0)
            added_s = sum(1 for s in spells_to_add if s.level > 0) - sum(1 for s in spells_to_remove if s.level > 0)
            left_c = (new_c or 0) - (old_c or 0) - added_c if new_c is not None else 0
            left_s = (new_s or 0) - (old_s or 0) - added_s if new_s is not None else 0
            if left_c > 0 or left_s > 0:
                parts = []
                if left_c > 0:
                    parts.append(f"{left_c} cantrip(s)")
                if left_s > 0:
                    parts.append(f"{left_s} spell(s)")
                changes.append(
                    f"NOTE: the player can still learn {' and '.join(parts)} at this level "
                    "(add_spell, or level up with new_spells next time)."
                )

        # Build summary
        summary = (
            f"{character.name} advanced to {target_class.name} level {new_level}"
            f" (total level {character.total_level})!\n"
            + "\n".join(f"  - {c}" for c in changes)
        )

        return LevelUpResult(
            new_level=new_level,
            hp_gained=hp_gained,
            features_added=features_added,
            spell_slots_changed=spell_slots_changed,
            asi_applied=asi_applied,
            subclass_set=subclass_set,
            proficiency_bonus_changed=prof_changed,
            expertise_added=chosen_expertise,
            spells_added=[s.name for s in spells_to_add],
            spells_removed=[s.name for s in spells_to_remove],
            resources_changed=resources_changed,
            feat_taken=feat if not normalized_asi else None,
            summary=summary,
        )

    # ------------------------------------------------------------------
    # Choice validation (never mutates)
    # ------------------------------------------------------------------

    @staticmethod
    def _expertise_grant(level_features: list[str]) -> int:
        """Skills that gain Expertise at this level: 2 per 'Expertise' feature."""
        return 2 * sum(1 for f in level_features if str(f).strip().lower() == "expertise")

    @staticmethod
    def _validate_expertise(character: Character, chosen: list[str], grant: int) -> list[str]:
        if not chosen:
            return []
        if not grant:
            raise LevelUpError("This level grants no Expertise; leave out expertise.")
        skills: list[str] = []
        proficient = proficient_skills(character)
        already = expertise_skills(character)
        for raw in chosen:
            skill = canonical_skill(raw)
            if not skill:
                raise LevelUpError(f"'{raw}' is not a skill.")
            if skill not in proficient:
                raise LevelUpError(
                    f"{character.name} isn't proficient in {skill}; Expertise needs proficiency. "
                    f"Proficient: {', '.join(sorted(proficient)) or '(none)'}."
                )
            if skill in already or skill in skills:
                raise LevelUpError(f"{skill} already has Expertise (or is listed twice).")
            skills.append(skill)
        if len(skills) != grant:
            raise LevelUpError(f"This level grants Expertise in exactly {grant} skills; got {len(skills)}.")
        return skills

    def _validate_spells(
        self,
        character: Character,
        class_def: ClassDefinition,
        current_level: int,
        new_level: int,
        new_spells: list[str],
        remove_spells: list[str],
        single_class: bool,
    ) -> tuple[list[Spell], list[Spell]]:
        """Look up and check spells; return (to_add, to_remove). Raises on any problem."""
        to_remove: list[Spell] = []
        for name in remove_spells:
            spell = next((s for s in character.spells_known if s.name.lower() == str(name).strip().lower()), None)
            if spell is None:
                raise LevelUpError(f"{character.name} doesn't know '{name}', so it can't be swapped out.")
            to_remove.append(spell)

        if not new_spells:
            return [], to_remove

        slots = spell_slots_at(class_def, new_level) if single_class else None
        max_level = max(slots) if slots else None
        class_index = class_def.name.strip().lower().replace(" ", "-")
        any_list = any(
            str(f.name).lower().startswith("magical secrets") for f in character.features
        ) or any(
            str(f).lower().startswith("magical secrets")
            for f in ((class_def.class_levels.get(new_level).features if class_def.class_levels.get(new_level) else []))
        )

        known = {s.name.lower() for s in character.spells_known} - {s.name.lower() for s in to_remove}
        to_add: list[Spell] = []
        for name in new_spells:
            definition = self._lookup_spell(str(name))
            if definition is None:
                raise LevelUpError(f"Spell '{name}' not found in the loaded rulebooks.")
            if definition.name.lower() in known or any(s.name.lower() == definition.name.lower() for s in to_add):
                raise LevelUpError(f"{character.name} already knows {definition.name}.")
            if max_level is not None and definition.level > max_level:
                raise LevelUpError(
                    f"{definition.name} is a level {definition.level} spell; at {class_def.name} "
                    f"{new_level} the highest slot is level {max_level}."
                )
            classes = [str(c).lower() for c in (definition.classes or [])]
            if classes and class_index not in classes and not any_list:
                raise LevelUpError(
                    f"{definition.name} isn't on the {class_def.name} spell list "
                    f"({', '.join(definition.classes)})."
                )
            to_add.append(self._spell_from_definition(definition))

        if single_class:
            old_c, old_s = spell_counts_at(class_def, current_level) if current_level else (0, 0)
            new_c, new_s = spell_counts_at(class_def, new_level)
            for is_cantrip, old, new, label in ((True, old_c, new_c, "cantrip"), (False, old_s, new_s, "spell")):
                if new is None:
                    continue
                allowed = max(0, new - (old or 0)) + sum(1 for s in to_remove if (s.level == 0) == is_cantrip)
                # 2024 lets a known spell be swapped on level-up even with no new spell
                if not is_cantrip:
                    allowed = max(allowed, sum(1 for s in to_remove if s.level > 0))
                adding = sum(1 for s in to_add if (s.level == 0) == is_cantrip)
                if adding > allowed:
                    raise LevelUpError(
                        f"At {class_def.name} {new_level} {character.name} learns {allowed} new {label}(s), "
                        f"but {adding} were given. To swap one, also list the old one in remove_spells."
                    )
        return to_add, to_remove

    def _lookup_spell(self, name: str):
        slug = name.strip().lower().replace("'", "").replace("’", "").replace(" ", "-").replace("/", "-")
        definition = self.rm.get_spell(slug)
        if definition is None and hasattr(self.rm, "search"):
            try:
                hits = self.rm.search(name, categories=["spell"], limit=5)
            except Exception:  # pragma: no cover - search is best effort
                hits = []
            for hit in hits or []:
                if str(getattr(hit, "name", "")).lower() == name.strip().lower():
                    definition = self.rm.get_spell(getattr(hit, "index", ""))
                    break
        return definition

    @staticmethod
    def _spell_from_definition(definition) -> Spell:
        range_text = str(getattr(definition, "range", "") or "")
        digits = "".join(ch for ch in range_text.split(" ")[0] if ch.isdigit())
        spell_range = int(digits) if digits else (0 if range_text.lower().startswith("self") else 5)
        school = getattr(definition, "school", "")
        school = getattr(school, "value", school)
        return Spell(
            name=definition.name,
            level=definition.level,
            school=str(school),
            casting_time=str(definition.casting_time),
            range=spell_range,
            duration=str(definition.duration),
            components=list(definition.components or []),
            description="\n\n".join(definition.desc or []),
            material_components=getattr(definition, "material", None),
            prepared=True,
        )

    @staticmethod
    def _add_feat(character: Character, feat: str, class_name: str, level: int) -> None:
        if any(f.name.lower() == feat.lower() for f in character.features):
            return
        character.features.append(Feature(
            name=feat, source=f"Feat ({class_name} {level})", level_gained=level,
        ))
        if feat not in character.features_and_traits:
            character.features_and_traits.append(feat)

    # ------------------------------------------------------------------
    # HP Calculation
    # ------------------------------------------------------------------

    @staticmethod
    def _flat_hp_per_level(character: Character) -> int:
        """Sum flat max-HP-per-level bonuses from traits and feats.

        Looks at race traits, structured features and the legacy text list so
        a bonus is found wherever the sheet records it, but counts each bonus
        only once.
        """
        names: list[str] = list(character.race.traits)
        names.extend(f.name for f in character.features)
        names.extend(character.features_and_traits)

        found: set[str] = set()
        for raw in names:
            key = raw.split(" (")[0].split(":")[0].strip().lower()
            if key in FLAT_HP_PER_LEVEL:
                found.add(key)
        return sum(FLAT_HP_PER_LEVEL[k] for k in found)

    @staticmethod
    def _calculate_hp_increase(
        hit_die: int, character: Character, method: str
    ) -> int:
        """Calculate HP gained for one level.

        Average: hit_die // 2 + 1 + CON mod (PHB standard, minimum 1).
        Roll: random 1-hit_die + CON mod (minimum 1).
        Flat per-level bonuses (Dwarven Toughness, Tough) are added on top
        after the minimum-1 floor.
        """
        con_mod = character.abilities.get(
            "constitution", AbilityScore(score=10)
        ).mod
        flat = LevelUpEngine._flat_hp_per_level(character)

        if method == "average":
            avg_roll = hit_die // 2 + 1
            return max(avg_roll + con_mod, 1) + flat
        elif method == "roll":
            roll = random.randint(1, hit_die)
            return max(roll + con_mod, 1) + flat
        else:
            raise LevelUpError(
                f"Unknown hp_method: '{method}'. Use 'average' or 'roll'."
            )

    # ------------------------------------------------------------------
    # Features
    # ------------------------------------------------------------------

    @staticmethod
    def _add_level_features(
        character: Character, class_def: ClassDefinition, level: int
    ) -> list[str]:
        """Add features from ClassDefinition.class_levels for this level."""
        level_info = class_def.class_levels.get(level)
        if not level_info:
            return []

        added: list[str] = []
        for feat_name in level_info.features:
            desc = level_info.feature_details.get(feat_name, "")
            feature = Feature(
                name=feat_name,
                source=f"{class_def.name} {level}",
                description=desc,
                level_gained=level,
            )
            character.features.append(feature)
            if feat_name not in character.features_and_traits:
                character.features_and_traits.append(feat_name)
            added.append(feat_name)

        return added

    # ------------------------------------------------------------------
    # Subclass
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_subclass(class_def: ClassDefinition, subclass: str) -> str:
        """Match a subclass against the class's options ('Lore' finds 'college-of-lore').

        Returns the name as given on an exact match (or when the rulebook lists no
        subclasses), else the matched option as a title ('College of Lore').
        """
        slug = subclass.strip().lower().replace(" ", "-").replace("_", "-").replace("'", "")
        options = list(class_def.subclasses or [])
        if not options:
            return subclass.strip()
        if any(option.lower() == slug for option in options):
            return subclass.strip()
        partial = [o for o in options if f"-{slug}" in f"-{o.lower()}"]
        if len(partial) == 1:
            words = partial[0].split("-")
            return " ".join(w if w in ("of", "the") and i else w.capitalize() for i, w in enumerate(words))
        raise LevelUpError(
            f"Invalid subclass '{subclass}' for {class_def.name}. "
            f"Available in the loaded rulebooks: {', '.join(options)}. For a subclass from "
            "another book, level up with choices_later=true and set it with update_character subclass."
        )

    # ------------------------------------------------------------------
    # ASI
    # ------------------------------------------------------------------

    @staticmethod
    def _is_asi_level(level: int, class_name: str) -> bool:
        """Check if this level grants an ASI."""
        class_lower = class_name.lower()
        asi_levels = set(STANDARD_ASI_LEVELS)

        if class_lower == "fighter":
            asi_levels |= FIGHTER_EXTRA_ASI_LEVELS
        elif class_lower == "rogue":
            asi_levels |= ROGUE_EXTRA_ASI_LEVEL

        return level in asi_levels

    @staticmethod
    def _normalize_asi(choices: dict[str, int]) -> dict[str, int]:
        """Validate Ability Score Improvement choices; return them by full ability name.

        - Total bonus is exactly 2
        - Each individual bonus is 1 or 2
        - Abilities exist
        """
        if not isinstance(choices, dict):
            raise LevelUpError('asi_choices must be an object like {"strength": 2}.')
        normalized: dict[str, int] = {}
        for ability, bonus in choices.items():
            name = ABILITY_NAMES.get(str(ability).upper(), str(ability).lower())
            if name not in ALL_ABILITIES:
                raise LevelUpError(
                    f"Unknown ability: '{ability}'. "
                    f"Valid: {', '.join(sorted(ALL_ABILITIES))}"
                )
            if bonus not in (1, 2):
                raise LevelUpError(
                    f"Each ASI bonus must be 1 or 2 (got {ability}={bonus})"
                )
            normalized[name] = bonus

        total = sum(normalized.values())
        if total != 2:
            raise LevelUpError(
                f"ASI total must be exactly 2 (got {total}). "
                "Use {\"ability\": 2} or {\"ability1\": 1, \"ability2\": 1}."
            )
        return normalized

    @staticmethod
    def _apply_asi(
        character: Character, choices: dict[str, int]
    ) -> dict[str, int]:
        """Apply Ability Score Improvement choices (validated, scores capped at 20)."""
        normalized = LevelUpEngine._normalize_asi(choices)
        applied: dict[str, int] = {}
        for ability, bonus in normalized.items():
            current = character.abilities.get(
                ability, AbilityScore(score=10)
            )
            new_score = min(current.score + bonus, MAX_ABILITY_SCORE)
            actual_bonus = new_score - current.score
            character.abilities[ability] = AbilityScore(score=new_score)
            if actual_bonus > 0:
                applied[ability] = actual_bonus

        return applied

    # ------------------------------------------------------------------
    # Spell Slots
    # ------------------------------------------------------------------

    @staticmethod
    def _update_spell_slots(
        character: Character, class_def: ClassDefinition, level: int
    ) -> bool:
        """Set spell slot maximums for the new level (single-class characters).

        Returns True if spell slots changed.
        """
        new_slots = spell_slots_at(class_def, level)
        if not new_slots:
            return False
        changed = new_slots != character.spell_slots
        if changed:
            character.spell_slots = new_slots
            character.spell_slots_used = {
                lvl: min(character.spell_slots_used.get(lvl, 0), n) for lvl, n in new_slots.items()
            }
        return changed

    # ------------------------------------------------------------------
    # Lookups
    # ------------------------------------------------------------------

    def _resolve_target(
        self, character: Character, class_name: str | None
    ) -> tuple["CharacterClass", ClassDefinition, int, bool]:
        """Find the class to level up without changing the character.

        Returns (target_class, class_def, current_level, is_new_class). For a multiclass
        dip the returned CharacterClass is new and not yet on the character.
        """
        from .models import CharacterClass as _CC

        if class_name is None:
            target = character.classes[0]
            return target, self._get_class_def(target.name), target.level, False

        name_lower = class_name.strip().lower()
        for cls in character.classes:
            if cls.name.lower() == name_lower:
                return cls, self._get_class_def(cls.name), cls.level, False

        class_def = self._get_class_def(class_name)
        new_class = _CC(name=class_def.name, level=1, hit_dice=f"d{class_def.hit_die}")
        return new_class, class_def, 0, True

    def _get_class_def(self, class_name: str) -> ClassDefinition:
        """Look up class definition from rulebook manager."""
        index = class_name.strip().lower().replace(" ", "-").replace("_", "-")
        class_def = self.rm.get_class(index)
        if not class_def:
            raise LevelUpError(
                f"Class '{class_name}' not found in loaded rulebooks. "
                "Make sure a rulebook is loaded: load_rulebook source=\"srd\""
            )
        return class_def
