"""Drawing a picture on the server: check it against the style kit, build it with pxl in
a temporary copy of the art file, and only then save the code and the PNG.

Nothing here changes campaign files until the drawing has passed every check and built.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ..campaign_files import (
    ART_DIRNAME, ART_SUFFIX, MAX_ART_BYTES, MAX_PICTURE_BYTES, _PICTURE_NAME_RE, _art_path, _write_atomic,
    pictures_dir,
)
from . import library, render
from .style import KINDS, LIGHTS, Style, StyleError, check_size, parse_extra_colors, render_header, split_header, stray_colors

MAX_CODE_BYTES = 60_000


class NotDrawn(Exception):
    """The drawing was refused or failed. Nothing was changed. `stage` says where."""

    def __init__(self, message: str, stage: str = "check") -> None:
        super().__init__(message)
        self.stage = stage


@dataclass
class Drawn:
    name: str
    kind: str
    width: int
    height: int
    png_bytes: int
    preview: bytes
    preview_scale: int
    seconds: float
    light: str
    animated: bool = False
    notes: list[str] = field(default_factory=list)


def load_style(campaign_dir: Path, campaign_name: str) -> tuple[Path, str, Optional[Style]]:
    """(art file path, its text, its style or None). The text is '' when there is no file."""
    path = _art_path(campaign_dir, campaign_name, None)
    if not path.exists():
        return path, "", None
    text = path.read_text(encoding="utf-8")
    try:
        style, _ = split_header(text)
    except StyleError as exc:
        raise NotDrawn(str(exc))
    return path, text, style


def _job_dir(art_path: Path, text: str, parent: Path, label: str) -> Path:
    """A folder holding `text` as the art file, with its sibling art files for include()."""
    folder = parent / label
    folder.mkdir()
    for sibling in art_path.parent.glob(f"*{ART_SUFFIX}"):
        if sibling.name != art_path.name:
            shutil.copy2(sibling, folder / sibling.name)
    (folder / art_path.name).write_text(text, encoding="utf-8")
    return folder


def _locate(message: str, file_name: str, code_line: int) -> str:
    """Rewrite 'file.px.js:LINE:COL' so the line is counted within the new code."""
    def swap(match: re.Match) -> str:
        line = int(match.group(1))
        col = f", column {match.group(2)}" if match.group(2) else ""
        if line >= code_line:
            return f"your code line {line - code_line + 1}{col}"
        return f"art file line {line}{col}"

    return re.sub(rf"{re.escape(file_name)}:(\d+)(?::(\d+))?", swap, message)


def inspect_art(art_path: Path, text: str) -> dict[str, Any]:
    """The palette, ramps and assets of an art file, as pxl sees them."""
    with tempfile.TemporaryDirectory(prefix="dm20-art-") as tmp:
        folder = _job_dir(art_path, text, Path(tmp), "art")
        return render.run_driver({"mode": "inspect", "file": str(folder / art_path.name)}, folder)


def draw(
    campaign_dir: Path,
    campaign_name: str,
    name: str,
    code: str = "",
    kind: str = "scene",
    extra_colors: Any = None,
    light: Optional[str] = None,
    palette_variant: Optional[str] = None,
    base: Optional[str] = None,
) -> Drawn:
    """Check, build and save one picture. Raises NotDrawn; then nothing has changed."""
    started = time.monotonic()
    code = (code or "").strip("\n")
    if not _PICTURE_NAME_RE.match(name or "") or name.startswith("_"):
        raise NotDrawn(f"'{name}' is not a usable picture name: letters, digits, '_' or '-', starting with a letter or digit")
    if kind not in KINDS:
        raise NotDrawn(f"kind must be one of: {', '.join(KINDS)}")
    if light is not None and light not in LIGHTS:
        raise NotDrawn(f"light must be one of: {', '.join(LIGHTS)}")
    if len(code.encode("utf-8")) > MAX_CODE_BYTES:
        raise NotDrawn(f"the code is over {MAX_CODE_BYTES} bytes; draw large areas with shapes, not big grids")

    art_path, text, style = load_style(campaign_dir, campaign_name)
    if style is None:
        raise NotDrawn(
            "this campaign has no style kit yet. Call set_art_style once (palette, ramps, light), then draw"
        )
    if (pictures_dir(campaign_dir) / f"{name}.png").exists():
        raise NotDrawn(f"there is already a picture called '{name}'. Show it with image_name, or draw under a new name")

    try:
        extra = parse_extra_colors(extra_colors, style)
    except StyleError as exc:
        raise NotDrawn(str(exc))
    stray = stray_colors(code, style, extra)
    if stray:
        raise NotDrawn(
            f"colour(s) {', '.join(stray)} are not in the campaign palette. Use palette keys, or declare "
            f'them for this picture in extra_colors, e.g. {{"q": "{stray[0]}"}}'
        )

    variant_line = ""
    if palette_variant:
        swap = style.variants.get(palette_variant)
        if not swap:
            known = ", ".join(style.variants) or "none; add one with set_art_style(variants=...)"
            raise NotDrawn(f"no palette variant called '{palette_variant}'. Variants: {known}")
        source = base or f"_{name}"
        variant_line = f'sprite("{name}", {{ base: "{source}", swap: {json.dumps(swap)} }})'
        if not base and not code:
            raise NotDrawn("give code that draws the part '_" + name + "', or base=<an existing picture> to re-light")
    elif base:
        raise NotDrawn("base is only used together with palette_variant")
    if not code and not variant_line:
        raise NotDrawn("code is empty")

    stamp = time.strftime("%Y-%m-%d")
    used_light = light or style.light
    head = [f"{library.BLOCK_MARK}{name} ==== {kind}, {stamp}, light {used_light}"
            + (f", variant {palette_variant}" if palette_variant else ""), "styleReset();"]
    if extra:
        head.append(f"pal({json.dumps(extra)});")
    existing = text.rstrip("\n") + "\n\n"
    marker_line = existing.count("\n") + 1
    code_line = marker_line + len(head)
    block = "\n".join(head + ([code] if code else []) + ([variant_line] if variant_line else [])) + "\n"
    combined = existing + block
    if len(combined.encode("utf-8")) > MAX_ART_BYTES:
        raise NotDrawn(f"the art file would pass {MAX_ART_BYTES} bytes; tidy it with write_campaign_art first")

    with tempfile.TemporaryDirectory(prefix="dm20-art-") as tmp:
        base_dir = _job_dir(art_path, text, Path(tmp), "base")
        work = _job_dir(art_path, combined, Path(tmp), "new")
        try:
            result = render.run_driver(
                {
                    "mode": "draw", "name": name, "out": str(work), "code_line": marker_line,
                    "file": str(work / art_path.name), "base": str(base_dir / art_path.name),
                },
                Path(tmp),
            )
        except render.PxlUnavailable as exc:
            raise NotDrawn(str(exc), stage="unavailable")
        except RuntimeError as exc:
            raise NotDrawn(str(exc), stage="build")

        taken = set(result.get("existing") or [])
        if not result.get("ok"):
            stage, error = result.get("stage", "build"), str(result.get("error", "unknown error"))
            if stage == "art_file":
                raise NotDrawn(
                    "the campaign art file itself does not build: " + _locate(error, art_path.name, 10**9)
                    + ". Fix it with write_campaign_art, then draw again", stage="art_file",
                )
            clash = re.search(r"'([^']+)' is already defined", error)
            if clash or name in taken:
                which = clash.group(1) if clash else name
                raise NotDrawn(
                    f"the name '{which}' is already used in the art file. Names are used once: pick a new one "
                    "(parts too: '_hero_leap', not '_hero')", stage="name",
                )
            if stage == "name":
                raise NotDrawn(
                    f"the code does not define a scene or sprite called '{name}' (the picture's name). "
                    + (f"With palette_variant, draw the part '_{name}' instead" if palette_variant else ""),
                    stage="name",
                )
            raise NotDrawn("pxl: " + _locate(error, art_path.name, code_line), stage="build")

        added = result.get("added") or []
        others = [a["name"] for a in added if a["name"] != name and not a["name"].startswith("_")]
        if others:
            raise NotDrawn(
                f"the code also defines {', '.join(others)}. One picture per call: start helper parts with '_' "
                "(they are kept for later pictures but not exported)"
            )
        for asset in added:
            table = {k: v.lower() for k, v in (asset.get("palette") or {}).items()}
            changed = [k for k, v in style.palette.items() if table.get(k) != v]
            undeclared = [k for k in table if k not in style.palette and extra.get(k) != table[k]]
            if changed or undeclared:
                detail = f"changes {', '.join(changed)}" if changed else f"adds {', '.join(undeclared)}"
                raise NotDrawn(
                    f"the code changes the palette with pal() or use() ({detail}). Leave the palette alone "
                    "and declare new colours in extra_colors"
                )

        width, height = int(result["w"]), int(result["h"])
        size_error = check_size(style, kind, width, height)
        if size_error:
            raise NotDrawn(size_error + ". Sizes come from the style kit (read_art_style); a different kind may fit")
        png = (work / f"{name}.png").read_bytes()
        if len(png) > MAX_PICTURE_BYTES:
            raise NotDrawn(f"the picture is {len(png)} bytes; the limit is {MAX_PICTURE_BYTES}")
        preview = (work / f"{name}_preview.png").read_bytes()

    library.write_bytes_atomic(pictures_dir(campaign_dir) / f"{name}.png", png)
    _write_atomic(art_path, combined)
    library.record_picture(
        campaign_dir, name, kind=kind, width=width, height=height, at=library.now_iso(),
        light=used_light, variant=palette_variant, drawn=True,
    )
    notes = []
    if result.get("animated"):
        notes.append("It is animated in pxl; the saved picture is its first frame.")
    return Drawn(
        name=name, kind=kind, width=width, height=height, png_bytes=len(png), preview=preview,
        preview_scale=int(result.get("preview_scale", 1)), seconds=round(time.monotonic() - started, 2),
        light=used_light, animated=bool(result.get("animated")), notes=notes,
    )


def set_style(campaign_dir: Path, campaign_name: str, changes: dict[str, Any]) -> tuple[Style, str]:
    """Create or update the style header. Returns (style, what happened). Raises StyleError."""
    path = _art_path(campaign_dir, campaign_name, None)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    current, rest = split_header(text)
    adopted = ""
    if current is None:
        palette, ramps = changes.get("palette"), changes.get("ramps")
        if palette is None:
            if not text.strip():
                raise StyleError("this campaign has no art yet, so give a palette, e.g. {\"k\": \"#1b1630\", ...}")
            try:
                seen = inspect_art(path, text)
            except (render.PxlUnavailable, RuntimeError) as exc:
                raise StyleError(f"could not read the palette from the existing art file ({exc}); give a palette")
            if not seen.get("ok"):
                raise StyleError(
                    "the existing art file does not build (" + str(seen.get("error")) + "); give a palette, "
                    "or fix the file with write_campaign_art"
                )
            palette = seen["palette"]
            ramps = seen.get("ramps") if ramps is None else ramps
            adopted = " The palette and ramps were taken from the existing art file."
        current = Style(palette=palette, ramps=ramps or [])
        changes = {k: v for k, v in changes.items() if k not in ("palette", "ramps")}
    data = current.to_json()
    for key, value in changes.items():
        if value is None:
            continue
        if key == "sizes" and isinstance(value, dict):
            value = {**data["sizes"], **value}  # kinds not named keep their sizes
        data[key] = value
    style = Style(**data).validate()
    new_text = render_header(style) + ("\n" + rest if rest.strip() else "")
    if len(new_text.encode("utf-8")) > MAX_ART_BYTES:
        raise StyleError(f"the art file would pass {MAX_ART_BYTES} bytes")
    existed = bool(text.strip())
    _write_atomic(path, new_text)
    verb = "Updated the style kit in" if split_header(text)[0] else ("Added a style kit to" if existed else "Created")
    return style, f"{verb} {ART_DIRNAME}/{path.name}.{adopted}"
