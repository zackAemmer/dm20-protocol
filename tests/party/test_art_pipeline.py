"""Server-side art: draw_picture and the style kit, character references, the contact
sheet, the chat upscale, and the draw log.

Tests marked `needs_pxl` build with the real pxl (crsolver/claude-pxl at the pinned
commit). They are skipped when pxl or Node >= 22.18 is not on this machine: clone it to
~/claude-pxl or point DM20_PXL_DIR at a checkout. The other tests use a stand-in for
the pxl driver, so the save / refuse / push logic is always covered.
"""

from __future__ import annotations

import io
import json
from unittest.mock import patch

import pytest
from PIL import Image as PILImage

from dm20_protocol import campaign_files, main
from dm20_protocol.art import library, pipeline, render, style as style_kit
from dm20_protocol.party import timing

from .test_session_flow import _call, _campaign_dir, _server, store  # noqa: F401  (fixture)

needs_pxl = pytest.mark.skipif(not render.available(), reason="pxl or Node is not installed here")

PALETTE = {"k": "#1b1630", "g": "#8ccf63", "G": "#4c8a44", "w": "#fff6e0", "b": "#3a5fa8", "s": "#e8b796"}
MEADOW = 'scene("meadow", { w: 128, h: 72, bg: "w" }, rect(0, 50, 128, 22, "G"), circ(100, 16, 8, "g"))'


def _style(store, **extra):
    out = _call(main.set_art_style, None, store, palette=json.dumps(PALETTE), ramps='["kGg"]', **extra)
    assert out.startswith("Created"), out
    return out


def _text(result):
    return result if isinstance(result, str) else result[0]


def _art(store):
    return _call(main.read_campaign_art, None, store)


def _png_bytes(width, height, colour="#4c8a44"):
    out = io.BytesIO()
    PILImage.new("RGBA", (width, height), colour).save(out, format="PNG")
    return out.getvalue()


def _fake_driver(width=128, height=72, error=None, stage="build", added=None, existing=()):
    """A stand-in for render.run_driver that 'builds' a flat PNG of the given size."""
    def run(job, workdir):
        if job["mode"] == "inspect":
            return {"ok": True, "palette": dict(PALETTE), "ramps": ["kGg"], "assets": [], "groups": []}
        if error:
            return {"ok": False, "stage": stage, "error": error, "existing": list(existing)}
        from pathlib import Path
        Path(job["out"], job["name"] + ".png").write_bytes(_png_bytes(width, height))
        Path(job["out"], job["name"] + "_preview.png").write_bytes(_png_bytes(width * 2, height * 2))
        return {
            "ok": True, "w": width, "h": height, "kind": "scene", "animated": False, "preview_scale": 2,
            "existing": list(existing),
            "added": added if added is not None else [{"name": job["name"], "kind": "scene", "palette": dict(PALETTE)}],
        }
    return run


# ----- style kit -----

def test_style_header_round_trips_and_keeps_existing_art(store):
    _call(main.write_campaign_art, None, store, content='// old art\nsprite("_dot", "33")\n')
    with patch.object(render, "run_driver", _fake_driver()):
        out = _call(main.set_art_style, None, store, light="top-right")
    assert out.startswith("Added a style kit") and "taken from the existing art file" in out
    text = _art(store)
    assert text.startswith(style_kit.HEADER_START) and '// old art\nsprite("_dot", "33")' in text
    parsed, rest = style_kit.split_header(text)
    assert parsed.palette == PALETTE and parsed.light == "top-right" and rest.startswith("// old art")

    out = _call(main.set_art_style, None, store, outline="k", variants='{"night": {"w": "b", "g": "G"}}',
                sizes='{"portrait": [[32, 32]]}')
    assert out.startswith("Updated the style kit")
    parsed, _ = style_kit.split_header(_art(store))
    assert parsed.outline == "k" and parsed.variants == {"night": {"w": "b", "g": "G"}}
    assert parsed.sizes["portrait"] == [[32, 32]] and parsed.sizes["scene"][0] == [128, 72]
    assert parsed.light == "top-right" and _art(store).count(style_kit.HEADER_END) == 1


@pytest.mark.parametrize("kwargs, reason", [
    ({"palette": '{"kk": "#000000"}'}, "not a usable key"),
    ({"palette": '{"k": "black"}'}, "not a colour"),
    ({"palette": "{oops"}, "not valid JSON"),
    ({"palette": json.dumps(PALETTE), "ramps": '["kz"]'}, "not in the palette"),
    ({"palette": json.dumps(PALETTE), "light": "sideways"}, "light must be one of"),
    ({"palette": json.dumps(PALETTE), "sizes": '{"poster": [[10, 10]]}'}, "unknown kind"),
    ({"palette": json.dumps(PALETTE), "variants": '{"night": {"w": "Z"}}'}, "not in the palette"),
    ({}, "give a palette"),
])
def test_bad_style_is_refused_and_writes_nothing(store, kwargs, reason):
    out = _call(main.set_art_style, None, store, **kwargs)
    assert out.startswith("Not set") and reason in out
    assert _art(store).startswith("No art file")


def test_draw_needs_a_style_kit_first(store):
    out = _call(main.draw_picture, None, store, name="meadow", code=MEADOW)
    assert out.startswith("Not drawn") and "set_art_style" in out


# ----- draw_picture with a stand-in driver: the save / refuse logic -----

def test_good_build_saves_code_png_index_and_log(store):
    _style(store)
    before = _art(store)
    with patch.object(render, "run_driver", _fake_driver()):
        result = _call(main.draw_picture, None, store, name="meadow", code=MEADOW, caption="The long meadow")
    text, image = result
    assert text.startswith("Drawn and saved: 'meadow' (scene, 128x72") and 'image_name="meadow"' in text
    assert image.to_image_content().mimeType == "image/png"
    campaign_dir = _campaign_dir(store)
    assert campaign_files.list_pictures(campaign_dir) == ["meadow"]
    after = _art(store)
    assert after.startswith(before.rstrip("\n")) and after.rstrip().endswith(MEADOW)
    assert "// ==== picture: meadow ==== scene," in after and "styleReset();" in after.split("picture: meadow")[1]
    entry = library.pictures(campaign_dir)["meadow"]
    assert entry["caption"] == "The long meadow" and entry["width"] == 128 and "shown_at" not in entry
    assert library.picture_block(after, "meadow").endswith(MEADOW)
    log = timing.summary(campaign_dir)
    assert "Pictures drawn on the server: 1 calls" in log and "meadow  128x72" in log


def test_pxl_error_is_returned_and_changes_nothing(store):
    _style(store)
    before = _art(store)
    error = "the-fairest-man.px.js:%d:7: rect: argument 5 (c) must be a color key" % (before.count("\n") + 4)
    with patch.object(render, "run_driver", _fake_driver(error=error)):
        out = _call(main.draw_picture, None, store, name="meadow", code=MEADOW)
    assert out.startswith("Not drawn: pxl: your code line 1, column 7: rect: argument 5")
    assert out.endswith("Nothing was changed.")
    campaign_dir = _campaign_dir(store)
    assert _art(store) == before and campaign_files.list_pictures(campaign_dir) == []
    assert library.pictures(campaign_dir) == {}
    assert "FAILED (build)" in timing.summary(campaign_dir)


def test_colour_outside_the_palette_is_refused_and_extra_colours_allow_it(store):
    _style(store)
    code = 'scene("glow", { w: 128, h: 72, bg: "k" }, circ(64, 36, 20, "#ff5fd2"), rect(0, 60, 128, 12, "q"))'
    with patch.object(render, "run_driver", _fake_driver()):
        out = _call(main.draw_picture, None, store, name="glow", code=code)
        assert out.startswith("Not drawn: colour(s) #ff5fd2 are not in the campaign palette") and "extra_colors" in out
        assert campaign_files.list_pictures(_campaign_dir(store)) == []

        clash = _call(main.draw_picture, None, store, name="glow", code=code, extra_colors='{"k": "#ff5fd2"}')
        assert clash.startswith("Not drawn") and "already in the style palette" in clash
        assert _call(main.draw_picture, None, store, name="glow", code=code, extra_colors='{"q": "pink"}').startswith("Not drawn")

        extras = {"q": "#ff5fd2", "Q": "#7a2bd6"}
        added = [{"name": "glow", "kind": "scene", "palette": {**PALETTE, **extras}}]
    with patch.object(render, "run_driver", _fake_driver(added=added)):
        result = _call(main.draw_picture, None, store, name="glow", code=code, extra_colors=json.dumps(extras))
    assert _text(result).startswith("Drawn and saved: 'glow'")
    assert 'pal({"q": "#ff5fd2", "Q": "#7a2bd6"});' in _art(store)


def test_code_that_changes_the_palette_is_refused(store):
    _style(store)
    changed = [{"name": "meadow", "kind": "scene", "palette": {**PALETTE, "g": "#00ff00"}}]
    with patch.object(render, "run_driver", _fake_driver(added=changed)):
        out = _call(main.draw_picture, None, store, name="meadow", code='pal({g: 11})\n' + MEADOW)
    assert out.startswith("Not drawn: the code changes the palette") and "changes g" in out
    added = [{"name": "meadow", "kind": "scene", "palette": {**PALETTE, "z": "#123456"}}]
    with patch.object(render, "run_driver", _fake_driver(added=added)):
        out = _call(main.draw_picture, None, store, name="meadow", code=MEADOW)
    assert "adds z" in out and campaign_files.list_pictures(_campaign_dir(store)) == []


def test_size_outside_the_allowed_set_is_refused(store):
    _style(store)
    with patch.object(render, "run_driver", _fake_driver(width=100, height=60)):
        out = _call(main.draw_picture, None, store, name="meadow", code=MEADOW)
        assert out.startswith("Not drawn: a scene must be 128x72 or 192x108 or 72x128; this one is 100x60")
        out = _call(main.draw_picture, None, store, name="meadow", code=MEADOW, kind="map")
        assert "multiple of 8" in out
    with patch.object(render, "run_driver", _fake_driver(width=96, height=64)):
        assert _text(_call(main.draw_picture, None, store, name="map1", code=MEADOW, kind="map")).startswith("Drawn")
    assert _call(main.draw_picture, None, store, name="x", code=MEADOW, kind="poster").startswith("Not drawn: kind must be")


def test_name_already_used_is_refused(store):
    _style(store)
    with patch.object(render, "run_driver", _fake_driver()):
        assert _text(_call(main.draw_picture, None, store, name="meadow", code=MEADOW)).startswith("Drawn")
        before = _art(store)
        again = _call(main.draw_picture, None, store, name="meadow", code=MEADOW)
    assert again.startswith("Not drawn: there is already a picture called 'meadow'") and _art(store) == before
    taken = "x.px.js:9:1: '_tree' is already defined at x.px.js:3:1"
    with patch.object(render, "run_driver", _fake_driver(error=taken, stage="code")):
        out = _call(main.draw_picture, None, store, name="meadow2", code=MEADOW)
    assert out.startswith("Not drawn: the name '_tree' is already used in the art file")
    for bad in ("_part", "../x", "", "a b"):
        assert _call(main.draw_picture, None, store, name=bad, code=MEADOW).startswith("Not drawn")


def test_second_exported_asset_and_missing_pxl_are_refused(store):
    _style(store)
    two = [{"name": "meadow", "kind": "scene", "palette": dict(PALETTE)},
           {"name": "tree", "kind": "sprite", "palette": dict(PALETTE)},
           {"name": "_leaf", "kind": "sprite", "palette": dict(PALETTE)}]
    with patch.object(render, "run_driver", _fake_driver(added=two)):
        out = _call(main.draw_picture, None, store, name="meadow", code=MEADOW)
    assert out.startswith("Not drawn: the code also defines tree.") and "_leaf" not in out
    with patch.object(render, "find_pxl", lambda: None):
        out = _call(main.draw_picture, None, store, name="meadow", code=MEADOW)
    assert out.startswith("Not drawn: pxl is not installed on this server") and "fallback" in out


# ----- push by name -----

def test_push_sends_the_drawn_picture_by_name_with_its_caption(store):
    _style(store)
    server = _server(store)
    with patch.object(render, "run_driver", _fake_driver()):
        result = _call(main.draw_picture, server, store, name="meadow", code=MEADOW, caption="The long meadow",
                       push=True, translations='{"zh": "长长的草地"}', great_roll=True)
    assert "Sent to the phones (response_id:" in _text(result) and "great-roll frame" in _text(result)
    record = server.response_queue.get_all()[-1]
    assert record["narrative"] == "" and record["image"]["caption"] == "The long meadow"
    assert record["image"]["frame"] == "great" and (record["image"]["width"], record["image"]["height"]) == (128, 72)
    assert record["translations"] == {"zh": {"image_caption": "长长的草地"}}
    campaign_dir = _campaign_dir(store)
    assert library.pictures(campaign_dir)["meadow"]["shown_at"]

    # Later, the same picture by name alone: the kept caption and its translation come along.
    out = _call(main.party_push, server, store, narrative="Back at the meadow.", image_name="meadow")
    assert "Pushed" in out
    record = server.response_queue.get_all()[-1]
    assert record["image"]["caption"] == "The long meadow" and "frame" not in record["image"]
    assert record["translations"]["zh"]["image_caption"] == "长长的草地"


def test_push_without_party_mode_draws_nothing(store):
    _style(store)
    with patch.object(render, "run_driver", _fake_driver()):
        out = _call(main.draw_picture, None, store, name="meadow", code=MEADOW, push=True)
    assert out.startswith("Not drawn: push=true but Party Mode is not running.")
    assert campaign_files.list_pictures(_campaign_dir(store)) == []


def test_great_roll_needs_a_picture(store):
    server = _server(store)
    out = _call(main.party_push, server, store, narrative="A natural 20!", great_roll=True)
    assert out.startswith("Not sent") and "great_roll needs a picture" in out


# ----- references, contact sheet, chat copy -----

def test_character_reference_and_portrait_rules(store):
    _style(store)
    server = _server(store)
    campaign_dir = _campaign_dir(store)
    with patch.object(render, "run_driver", _fake_driver()):
        _call(main.draw_picture, server, store, name="xiongda_gate", code=MEADOW.replace("meadow", "xiongda_gate"))
    out = _call(main.set_character_art, None, store, character="Xiongda", picture="xiongda_gate",
                crop="[40, 8, 32, 32]", look="Cloud giant: a head taller than the gate.", colors='{"skin": "s", "robe": "bk"}')
    assert out.startswith("Saved the reference for Xiongda") and "do not show the portrait yet" in out
    assert _call(main.set_character_art, None, store, character="Xiongda", crop="[120, 8, 32, 32]").startswith("Not saved")
    assert _call(main.set_character_art, None, store, character="Xiongda", colors='{"robe": "Z"}').startswith("Not saved")
    assert _call(main.set_character_art, None, store, character="Nobody").startswith("Not saved")
    assert _call(main.set_character_art, None, store, character="Nobody", picture="nope").startswith("Not saved")

    text, image = _call(main.read_character_art, None, store, name="xiong")
    assert "Cloud giant" in text and "robe = bk (#3a5fa8 #1b1630)" in text and "Face at [40, 8, 32, 32]" in text
    assert 'scene("xiongda_gate"' in text
    assert PILImage.open(io.BytesIO(image.data)).size == (128 * 4, 72 * 4)
    assert _call(main.read_character_art, None, store, name="Mo").startswith("No reference for 'Mo'")

    entry = library.references(campaign_dir)["Xiongda"]
    assert not library.portrait_allowed(entry, library.pictures(campaign_dir))
    _call(main.party_push, server, store, narrative="He arrives.", image_name="xiongda_gate")
    assert library.portrait_allowed(entry, library.pictures(campaign_dir))          # shown now
    _call(main.set_character_art, None, store, character="xiongda", show_portrait=False)
    entry = library.references(campaign_dir)["Xiongda"]                              # same entry, any case
    assert not library.portrait_allowed(entry, library.pictures(campaign_dir)) and entry["look"].startswith("Cloud")
    assert PILImage.open(io.BytesIO(library.portrait_png(campaign_dir / "art" / "png" / "xiongda_gate.png", entry["crop"]))).size == (32, 32)

    assert "- Xiongda: picture xiongda_gate; Cloud giant" in _call(main.read_art_style, None, store)
    sheet_text, sheet = _call(main.contact_sheet, None, store)
    assert sheet_text.startswith("Contact sheet") and "Xiongda (reference, from xiongda_gate)" in sheet_text
    assert PILImage.open(io.BytesIO(sheet.data)).width > 144


def test_show_picture_in_chat_upscales_with_crisp_pixels(store):
    campaign_dir = _campaign_dir(store)
    library.write_bytes_atomic(campaign_files.pictures_dir(campaign_dir) / "tiny.png", _png_bytes(4, 2, "#ff0000"))
    text, image = _call(main.show_picture_in_chat, None, store, name="tiny", scale=8)
    big = PILImage.open(io.BytesIO(image.data))
    assert big.size == (32, 16) and big.convert("RGB").getpixel((31, 15)) == (255, 0, 0) and "8x" in text
    as_text = _call(main.show_picture_in_chat, None, store, name="tiny", as_base64=True)
    assert "base64" in as_text and as_text.splitlines()[1].startswith("iVBOR")
    assert _call(main.show_picture_in_chat, None, store, name="nope").startswith("Error")
    assert _call(main.contact_sheet, None, store)[0].startswith("Contact sheet")


def test_read_art_style_lists_what_a_drawing_must_fit(store):
    assert "no style kit yet" in _call(main.read_art_style, None, store)
    _style(store, variants='{"night": {"w": "b"}}')
    with patch.object(render, "available", lambda: False):
        out = _call(main.read_art_style, None, store)
    assert "k #1b1630" in out and "scene 128x72 or 192x108 or 72x128" in out and "night (w->b)" in out
    assert "Light comes from: top-left" in out and "pxl is not installed" in out


# ----- the real pxl -----

@needs_pxl
def test_real_pxl_draws_checks_and_reuses_parts(store):
    _style(store, variants='{"night": {"w": "b", "g": "G"}}')
    campaign_dir = _campaign_dir(store)
    code = 'sprite("_tree", { outline: "k" }, "gg\\nGG\\n.k")\n' + MEADOW.replace("circ(", 'stamp("_tree", 20, 44), circ(')
    text, image = _call(main.draw_picture, None, store, name="meadow", code=code)
    assert text.startswith("Drawn and saved: 'meadow' (scene, 128x72")
    assert PILImage.open(campaign_files.picture_path(campaign_dir, "meadow")).size == (128, 72)
    assert PILImage.open(io.BytesIO(image.data)).width >= 128 * 4

    # A later picture stamps the earlier part; the art file is what pxl would build again.
    hill = 'scene("hill", { w: 128, h: 72, bg: "b" }, stamp("_tree", 60, 30), rect(0, 60, 128, 12, "G"))'
    assert _text(_call(main.draw_picture, None, store, name="hill", code=hill)).startswith("Drawn and saved")
    seen = pipeline.inspect_art(*pipeline.load_style(campaign_dir, store.get_current_campaign().name)[:2])
    assert [a["name"] for a in seen["assets"]] == ["_tree", "meadow", "hill"] and seen["palette"] == PALETTE

    before = _call(main.read_campaign_art, None, store)
    broken = _call(main.draw_picture, None, store, name="oops", code='scene("oops", { w: 128, h: 72 }, rect(0, 0, 9, 9, "Z"))')
    assert broken.startswith("Not drawn: pxl:") and "unknown color key 'Z'" in broken and "your code line 1" in broken
    syntax = _call(main.draw_picture, None, store, name="oops", code='scene("oops", { w: 128, h: 72 }, rect(0, 0')
    assert syntax.startswith("Not drawn: pxl:")
    clash = _call(main.draw_picture, None, store, name="hill2", code='sprite("_tree", "gg")\n' + hill.replace('"hill"', '"hill2"'))
    assert clash.startswith("Not drawn: the name '_tree' is already used")
    palette = _call(main.draw_picture, None, store, name="oops", code='pal({ g: "k" })\n' + hill.replace('"hill"', '"oops"'))
    assert palette.startswith("Not drawn: the code changes the palette")
    wrong = _call(main.draw_picture, None, store, name="oops", code=hill.replace('"hill"', '"other"'))
    assert wrong.startswith("Not drawn: the code does not define a scene or sprite called 'oops'")
    size = _call(main.draw_picture, None, store, name="oops", code=hill.replace('"hill"', '"oops"').replace("w: 128", "w: 120"))
    assert size.startswith("Not drawn: a scene must be")
    assert _call(main.read_campaign_art, None, store) == before
    assert campaign_files.list_pictures(campaign_dir) == ["hill", "meadow"]

    # Extra colours are for one picture only: the next one starts from the style palette again.
    glow = 'scene("glow", { w: 128, h: 72, bg: "k" }, circ(64, 36, 20, "q"), px(1, 1, "#7a2bd6"))'
    assert _text(_call(main.draw_picture, None, store, name="glow", code=glow,
                       extra_colors='{"q": "#ff5fd2", "Q": "#7a2bd6"}')).startswith("Drawn and saved")
    assert PILImage.open(campaign_files.picture_path(campaign_dir, "glow")).convert("RGB").getpixel((64, 36)) == (255, 95, 210)
    stale = _call(main.draw_picture, None, store, name="glow2", code=glow.replace('"glow"', '"glow2"').replace(', px(1, 1, "#7a2bd6")', ""))
    assert stale.startswith("Not drawn: pxl:") and "unknown color key 'q'" in stale

    # Palette variant: re-light an existing picture with no new code.
    night = _text(_call(main.draw_picture, None, store, name="meadow_night", palette_variant="night", base="meadow"))
    assert night.startswith("Drawn and saved: 'meadow_night'")
    assert PILImage.open(campaign_files.picture_path(campaign_dir, "meadow_night")).convert("RGB").getpixel((0, 0)) == (58, 95, 168)
    assert "no palette variant called 'dusk'" in _call(main.draw_picture, None, store, name="x", palette_variant="dusk", base="meadow")
    assert "Parts you can stamp\n_tree" in _call(main.read_art_style, None, store)


@needs_pxl
def test_real_pxl_code_cannot_reach_outside_its_folder(store, tmp_path):
    _style(store)
    secret = tmp_path / "secret.txt"
    secret.write_text("arc")
    escape = (
        'const fs = this.constructor.constructor("return process")().binding("fs");\n'
        f'scene("x", {{ w: 128, h: 72 }}, text(0, 0, String(fs.readFileUtf8("{secret}")), "k"))'
    )
    out = _call(main.draw_picture, None, store, name="x", code=escape)
    assert out.startswith("Not drawn") and campaign_files.list_pictures(_campaign_dir(store)) == []
    loop = _call(main.draw_picture, None, store, name="x", code='while (true) {}')
    assert loop.startswith("Not drawn") and "longer than" in loop


@needs_pxl
def test_real_pxl_adopts_the_palette_of_an_existing_art_file(store):
    old = 'pal({ k: "#1b1630", r: "#e2585e" })\nramps("kr")\nscene("old", { w: 16, h: 16, bg: "k" }, px(1, 1, "r"))\n'
    _call(main.write_campaign_art, None, store, content=old)
    out = _call(main.set_art_style, None, store)
    assert out.startswith("Added a style kit") and "r #e2585e" in out and "Ramps (dark to light): kr" in out
    new = 'scene("new", { w: 128, h: 72, bg: "k" }, stamp("old", 4, 4), rect(30, 30, 9, 9, "r"))'
    assert _text(_call(main.draw_picture, None, store, name="new", code=new)).startswith("Drawn and saved")
    clash = _call(main.draw_picture, None, store, name="old", code=new.replace('"new"', '"old"'))
    assert clash.startswith("Not drawn: the name 'old' is already used")
