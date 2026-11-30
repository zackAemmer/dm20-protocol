"""MCP tools for the server-side art pipeline. Registered from main.py."""

from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Annotated, Any, Callable, Optional

from fastmcp.utilities.types import Image
from pydantic import Field

from ..campaign_files import list_pictures, picture_path
from . import library, pipeline, render
from .style import KINDS, LIGHTS, StyleError


def _json_arg(raw: Any, what: str) -> Any:
    """A structured argument given as a JSON string (or already parsed). Raises ValueError."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{what} is not valid JSON ({exc})")
    return raw


def register(
    mcp: Any,
    storage: Any,
    party_ready: Callable[..., Optional[str]],
    send_picture: Callable[..., str],
) -> dict[str, Any]:
    """Register the art tools on `mcp`. Returns them by name.

    `party_ready(snapshot_for)` returns why a picture cannot be sent right now (or None), and
    `send_picture(name, caption, translations, great_roll, snapshot_for)` sends a saved picture to the
    phones and returns the line to report. Both come from main.py.
    """

    def _campaign() -> tuple[Any, Path] | None:
        campaign = storage.get_current_campaign()
        if not campaign:
            return None
        return campaign, storage._split_backend._get_campaign_dir(campaign.name)

    no_campaign = "Error: No campaign loaded. Load a campaign first."

    def _log(campaign_dir: Path, name: str, seconds: float, ok: bool, **extra: Any) -> None:
        try:
            from ..party import timing

            timing.record_draw(campaign_dir, name, seconds, ok, **extra)
        except Exception:  # measuring must never break a drawing
            pass

    @mcp.tool
    def set_art_style(
        palette: Annotated[str | None, Field(description='The campaign palette as a JSON object of one-character keys to colours: {"k": "#1b1630", "g": "#8ccf63"}. Replaces the whole palette. Omit to keep it; on a campaign that already has art and no style kit, omitting it adopts the palette the art file uses.')] = None,
        ramps: Annotated[str | None, Field(description='Light ramps, dark to light, as a JSON list of key strings: ["kGg", "kRr"]. They drive shade() and light().')] = None,
        sizes: Annotated[str | None, Field(description='Allowed sizes per kind, as JSON. A list of [width, height] pairs, or {"grid": 8, "max": [256, 192]}. Kinds: scene, portrait, map, sprite. Kinds you leave out keep their sizes. Default: scene 128x72, 192x108 or 72x128; portrait 48x48 or 64x64; map in multiples of 8 up to 256x192; sprite up to 64x64.')] = None,
        light: Annotated[str | None, Field(description=f"Where light comes from by default: {', '.join(LIGHTS)}.")] = None,
        outline: Annotated[str | None, Field(description='The palette key characters and props are outlined with, e.g. "k". "" for no rule.')] = None,
        variants: Annotated[str | None, Field(description='Palette-swap variants as JSON: {"night": {"g": "G", "w": "b"}} maps each key to the key it becomes. Used by draw_picture(palette_variant=...).')] = None,
    ) -> str:
        """Set up or change the campaign's style kit: the shared palette, picture sizes,
        default light direction and outline rule. It is written as a header at the top
        of the campaign art file, and `draw_picture` checks every drawing against it.

        Do this once per campaign, in prep, before the first `draw_picture`. Only the
        arguments you give change. Pictures already drawn keep their saved PNGs.
        """
        loaded = _campaign()
        if not loaded:
            return no_campaign
        campaign, campaign_dir = loaded
        try:
            changes = {
                "palette": _json_arg(palette, "palette"), "ramps": _json_arg(ramps, "ramps"),
                "sizes": _json_arg(sizes, "sizes"), "light": light, "outline": outline,
                "variants": _json_arg(variants, "variants"),
            }
            style, what = pipeline.set_style(campaign_dir, campaign.name, changes)
        except (StyleError, ValueError, TypeError) as exc:
            return f"Not set: {exc}. Nothing was changed."
        return f"{what}\n\n{style.describe()}"

    @mcp.tool
    def read_art_style() -> str:
        """Read what a new drawing must fit: the campaign's style kit (palette, ramps,
        sizes, light, outline, variants), the character references, the reusable parts
        and the names already used.

        Call it once per chat before the first `draw_picture`. It replaces reading the
        whole art file.
        """
        loaded = _campaign()
        if not loaded:
            return no_campaign
        campaign, campaign_dir = loaded
        try:
            art_path, text, style = pipeline.load_style(campaign_dir, campaign.name)
        except pipeline.NotDrawn as exc:
            return f"Error: {exc}."
        if style is None:
            return (
                f"Campaign '{campaign.name}' has no style kit yet. Call set_art_style once: with no palette "
                "it adopts the palette of the existing art file; for a new campaign give a palette."
            )
        out = [f"# Style kit for '{campaign.name}'", style.describe()]
        refs = library.references(campaign_dir)
        out.append("\n# Character references (read_character_art(name) for the look and the code)")
        out += [
            f"- {name}: picture {entry.get('picture')}"
            + (f"; {entry['look']}" if entry.get("look") else "")
            for name, entry in refs.items()
        ] or ["none yet: after a character is drawn well, keep it with set_character_art"]
        parts, names = [], []
        if render.available() and text.strip():
            try:
                seen = pipeline.inspect_art(art_path, text)
                for asset in seen.get("assets", []) if seen.get("ok") else []:
                    (parts if asset["name"].startswith("_") else names).append(asset["name"])
            except Exception:
                pass
        names = sorted(set(names) | set(list_pictures(campaign_dir)))
        out.append("\n# Parts you can stamp\n" + (", ".join(parts) or "none"))
        out.append("\n# Names already used (a new picture needs a new name)\n" + (", ".join(names) or "none"))
        out.append(
            "\n# How to draw\ndraw_picture(name, code): the code is only the new pxl for this picture. "
            "The palette is already set; do not call pal() or use(). Colours outside the palette go in "
            "extra_colors. Helper parts start with '_'."
            + ("" if render.available() else "\n\nWARNING: pxl is not installed on this server; draw_picture will refuse.")
        )
        return "\n".join(out)

    @mcp.tool
    def draw_picture(
        name: Annotated[str, Field(description="The picture's name, used once: letters, digits, '_' or '-', e.g. 'dock_ambush'. The code must define a scene or sprite with exactly this name.")],
        code: Annotated[str, Field(description="Only the new pxl code for this picture: one scene(...) or sprite(...) named like `name`, plus any helper parts whose names start with '_'. The style palette is already active: do not call pal() or use(). Earlier parts can be stamped.")] = "",
        caption: Annotated[str | None, Field(description="One-line in-world caption. Kept with the picture and shown under it on the phones.")] = None,
        push: Annotated[bool, Field(description="True also sends the picture to the phones now, as this moment's picture (no narrative). Leave false to send it yourself with image_name on party_push / party_resolve_action.")] = False,
        translations: Annotated[str | None, Field(description='The caption in each other language a phone is set to, as JSON: {"zh": "中文说明"}. Only used with push.')] = None,
        kind: Annotated[str, Field(description=f"What it is, which decides the allowed sizes: {', '.join(KINDS)}.")] = "scene",
        extra_colors: Annotated[str | None, Field(description='Colours for this picture only, beyond the palette, as JSON {key: "#rrggbb"} with unused one-character keys: {"q": "#ff5fd2", "Q": "#7a2bd6"}. Up to 16. A hex colour written directly in the code must be listed here too.')] = None,
        light: Annotated[str | None, Field(description=f"Where the light comes from in this picture, when it is not the style default: {', '.join(LIGHTS)}.")] = None,
        palette_variant: Annotated[str | None, Field(description="A palette-swap variant from the style kit, e.g. 'night'. Either give `base` (an existing picture or part to re-light, no code needed), or draw the un-swapped picture as the part '_<name>'.")] = None,
        base: Annotated[str | None, Field(description="With palette_variant: the existing picture or part to re-light.")] = None,
        great_roll: Annotated[bool, Field(description="With push: show it in the great-roll frame (a natural 20, a dramatic save). Never for a natural 1.")] = False,
        snapshot_for: Annotated[str | None, Field(description="With push: the player (character name) whose snapshot request this picture answers (see `snapshot_requests` from party_collect_actions).")] = None,
    ):
        """Draw a new picture on the server in one call. You write only the new pxl code;
        the server builds it with the campaign's style kit and earlier parts, checks it,
        and on success saves the code to the art file and the PNG to the picture library.

        Returns a preview (with a pixel grid, for checking) and the picture's real size.
        After that the picture is shown by name: `image_name="<name>"` on `party_push` /
        `party_resolve_action`, or `push=true` here. It refuses, changing nothing, when:
        pxl reports an error (its message is returned), a colour is outside the palette
        and not in `extra_colors`, the size is not allowed for the `kind`, or the name
        is already used. Fix and call again; one small fix is usually enough.

        Never draw a secret the party has not uncovered: the tool cannot check that.
        """
        loaded = _campaign()
        if not loaded:
            return no_campaign
        campaign, campaign_dir = loaded
        started = time.monotonic()
        caption_translations = None
        if push:
            blocked = party_ready(snapshot_for)
            if blocked:
                return f"Not drawn: push=true but {blocked} Nothing was changed."
        elif great_roll or snapshot_for:
            return "Not drawn: great_roll and snapshot_for are only used with push=true. Nothing was changed."
        if translations:
            try:
                caption_translations = _json_arg(translations, "translations")
                if not isinstance(caption_translations, dict) or not all(
                    isinstance(v, str) for v in caption_translations.values()
                ):
                    raise ValueError('translations must be a JSON object of language to caption, e.g. {"zh": "..."}')
            except ValueError as exc:
                return f"Not drawn: {exc}. Nothing was changed."
        try:
            drawn = pipeline.draw(
                campaign_dir, campaign.name, name, code, kind=kind, extra_colors=extra_colors,
                light=light, palette_variant=palette_variant, base=base,
            )
        except pipeline.NotDrawn as exc:
            _log(campaign_dir, name, round(time.monotonic() - started, 2), False, stage=exc.stage, error=str(exc)[:200])
            return f"Not drawn: {exc}. Nothing was changed."
        if caption or caption_translations:
            library.record_picture(
                campaign_dir, name, caption=(caption or "").strip() or None, captions=caption_translations
            )
        _log(
            campaign_dir, name, drawn.seconds, True, width=drawn.width, height=drawn.height,
            bytes=drawn.png_bytes, picture_kind=drawn.kind,
        )
        lines = [
            f"Drawn and saved: '{name}' ({drawn.kind}, {drawn.width}x{drawn.height}, {drawn.png_bytes} bytes, "
            f"built in {drawn.seconds:g} s). Light from {drawn.light}.",
            *drawn.notes,
        ]
        if push:
            lines.append(send_picture(name, caption, caption_translations, great_roll, snapshot_for))
        else:
            lines.append(f'Send it with image_name="{name}" on party_push or party_resolve_action.')
        lines.append(
            f"Below: the preview at {drawn.preview_scale}x with a pixel grid (checking only). If something is "
            "off, draw the fix under a new name; if a character came out well, keep it with set_character_art."
        )
        return ["\n".join(lines), Image(data=drawn.preview, format="png")]

    @mcp.tool
    def show_picture_in_chat(
        name: Annotated[str, Field(description="Name of a saved picture.")],
        scale: Annotated[int, Field(description="Whole-number upscale (nearest neighbour).", ge=1, le=16)] = 8,
        as_base64: Annotated[bool, Field(description="True returns the picture at 1x as base64 text instead of an image, for a workspace to upscale and show with SendUserFile when the image result does not appear in the chat.")] = False,
    ):
        """Return a saved picture upscaled with crisp pixels, so the chat copy needs no
        workspace work. The result is an image; no pixel grid."""
        loaded = _campaign()
        if not loaded:
            return no_campaign
        _, campaign_dir = loaded
        try:
            path = picture_path(campaign_dir, name)
        except ValueError as exc:
            return f"Error: {exc}."
        if as_base64:
            data = path.read_bytes()
            return f"'{name}' at 1x, PNG, base64:\n{base64.b64encode(data).decode('ascii')}"
        try:
            data, used = library.upscale_png(path, scale)
        except (OSError, ValueError) as exc:
            return f"Error: could not read picture '{name}' ({exc})."
        width, height = library.image_size(path)
        return [f"'{name}' at {used}x ({width * used}x{height * used}).", Image(data=data, format="png")]

    @mcp.tool
    def set_character_art(
        character: Annotated[str, Field(description="The character's name, as used in the story (a PC or a recurring NPC).")],
        picture: Annotated[str | None, Field(description="The saved picture that draws them well. Required the first time.")] = None,
        crop: Annotated[str | None, Field(description="Their face in that picture as JSON [x, y, width, height] in real pixels (a square works best). It becomes the small portrait beside their lines on the phones. Omit to use the whole picture.")] = None,
        look: Annotated[str | None, Field(description="How to draw them every time, in a sentence or two: build and proportions (heights in pixels help), key features, what they carry.")] = None,
        colors: Annotated[str | None, Field(description='Which palette keys they are made of, as JSON: {"skin": "s", "robe": "b", "staff": "g"}.')] = None,
        aliases: Annotated[str | None, Field(description='Other names their lines are written under, as a JSON list, so the portrait also shows there: the name in each other language you narrate in, and short forms. ["莫队长", "Mo"]')] = None,
        show_portrait: Annotated[bool | None, Field(description="Whether phones show the portrait beside their lines. Default: once their reference picture has been shown to the players. Set true for a player character; keep false for someone the party has not met.")] = None,
    ) -> str:
        """Keep how a character looks, so every later picture draws them the same way in
        a new pose. Do it the first time a character is drawn well; later calls change
        only what you give. This is a reference to draw from, not a picture to reuse.
        """
        loaded = _campaign()
        if not loaded:
            return no_campaign
        campaign, campaign_dir = loaded
        character = (character or "").strip()
        if not character or len(character) > 60:
            return "Not saved: give the character's name (up to 60 characters)."
        _, existing = library.find_reference(campaign_dir, character)
        key = next((k for k in library.references(campaign_dir) if k.lower() == character.lower()), character)
        entry = dict(existing) if existing and key.lower() == character.lower() else {}
        try:
            if picture:
                picture_path(campaign_dir, picture)
                if picture != entry.get("picture"):
                    entry.pop("crop", None)
                entry["picture"] = picture
            if not entry.get("picture"):
                return f"Not saved: name the picture that shows {character} (saved pictures: {', '.join(list_pictures(campaign_dir)) or 'none'})."
            if crop is not None:
                box = _json_arg(crop, "crop")
                if box:
                    width, height = library.image_size(picture_path(campaign_dir, entry["picture"]))
                    entry["crop"] = library.check_crop(box, width, height)
                else:
                    entry.pop("crop", None)
            if colors is not None:
                slots = _json_arg(colors, "colors") or {}
                _, _, style = pipeline.load_style(campaign_dir, campaign.name)
                if not isinstance(slots, dict) or not all(isinstance(v, str) for v in slots.values()):
                    raise ValueError('colors must be a JSON object like {"robe": "b"}')
                if style:
                    unknown = [v for v in slots.values() if any(ch not in style.palette for ch in v)]
                    if unknown:
                        raise ValueError(f"colors uses key(s) not in the palette: {', '.join(unknown)}")
                entry["colors"] = slots
        except (ValueError, pipeline.NotDrawn) as exc:
            return f"Not saved: {exc}. Nothing was changed."
        if aliases is not None:
            try:
                names = _json_arg(aliases, "aliases") or []
            except ValueError as exc:
                return f"Not saved: {exc}. Nothing was changed."
            if not isinstance(names, list) or not all(isinstance(n, str) and 0 < len(n.strip()) <= 60 for n in names):
                return 'Not saved: aliases must be a JSON list of names, e.g. ["莫队长", "Mo"]. Nothing was changed.'
            entry["aliases"] = [n.strip() for n in names]
        if look is not None:
            entry["look"] = look.strip()
        if show_portrait is not None:
            entry["show_portrait"] = show_portrait
        entry["updated"] = library.now_iso()
        library.save_reference(campaign_dir, key, entry)
        on_phones = library.portrait_allowed(entry, library.pictures(campaign_dir))
        return (
            f"Saved the reference for {key}: picture '{entry['picture']}'"
            + (f", face at {entry['crop']}" if entry.get("crop") else ", whole picture as the portrait")
            + ". Phones "
            + ("show the portrait beside their lines." if on_phones else "do not show the portrait yet (the picture has not been shown to the players).")
        )

    @mcp.tool
    def read_character_art(
        name: Annotated[str, Field(description="The character's name (or a unique part of it).")],
    ):
        """Read a character's reference before drawing them again: their look, their
        palette keys, the code they were last drawn with, and the reference picture.
        Draw them fresh in the new pose from this; do not paste the old picture.
        """
        loaded = _campaign()
        if not loaded:
            return no_campaign
        campaign, campaign_dir = loaded
        key, entry = library.find_reference(campaign_dir, name)
        if not entry:
            known = ", ".join(library.references(campaign_dir)) or "none"
            return f"No reference for '{name}'. References: {known}."
        out = [f"# {key}", f"Reference picture: {entry.get('picture')}"]
        if entry.get("look"):
            out.append(f"Look: {entry['look']}")
        try:
            art_path, text, style = pipeline.load_style(campaign_dir, campaign.name)
        except pipeline.NotDrawn:
            text, style = "", None
        if entry.get("colors"):
            out.append("Colours: " + ", ".join(
                f"{slot} = {keys}" + (f" ({' '.join(style.palette.get(ch, '?') for ch in keys)})" if style else "")
                for slot, keys in entry["colors"].items()
            ))
        if entry.get("crop"):
            out.append(f"Face at {entry['crop']} in the picture.")
        block = library.picture_block(text, entry.get("picture", ""))
        if block:
            out.append("\nThe code that drew it:\n" + block)
        try:
            data, used = library.upscale_png(picture_path(campaign_dir, entry["picture"]), 4)
        except (OSError, ValueError, KeyError) as exc:
            return "\n".join(out) + f"\n\n(The reference picture could not be read: {exc})"
        out.append(f"\nBelow: the reference picture at {used}x.")
        return ["\n".join(out), Image(data=data, format="png")]

    @mcp.tool
    def contact_sheet(
        recent: Annotated[int, Field(description="How many of the most recent pictures to include after the references.", ge=0, le=24)] = 12,
    ):
        """One image of every character reference and the most recent pictures, to glance
        at before drawing something new, so the new picture belongs with the others."""
        loaded = _campaign()
        if not loaded:
            return no_campaign
        _, campaign_dir = loaded
        tiles: list[tuple[str, Path, Optional[list[int]]]] = []
        legend = []
        for character, entry in library.references(campaign_dir).items():
            try:
                tiles.append((character, picture_path(campaign_dir, entry.get("picture", "")), entry.get("crop")))
                legend.append(f"{character} (reference, from {entry.get('picture')})")
            except ValueError:
                continue
        for picture in library.recent_pictures(campaign_dir, recent):
            tiles.append((picture, picture_path(campaign_dir, picture), None))
            legend.append(picture)
        if not tiles:
            return "No references or pictures yet."
        return [
            "Contact sheet, left to right, top to bottom: " + "; ".join(legend) + ".",
            Image(data=library.contact_sheet(tiles), format="png"),
        ]

    return {
        "set_art_style": set_art_style,
        "read_art_style": read_art_style,
        "draw_picture": draw_picture,
        "show_picture_in_chat": show_picture_in_chat,
        "set_character_art": set_character_art,
        "read_character_art": read_character_art,
        "contact_sheet": contact_sheet,
    }
