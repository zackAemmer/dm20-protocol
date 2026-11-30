"""The campaign's style kit: one palette, the allowed picture sizes, the default light
direction and the outline rule. It lives as a header at the top of the art file, so the
file still builds with plain pxl in a workspace.

The header is generated (never edited by hand) and has two halves: a JSON comment that
dm20 reads, and the pxl statements that set the palette. Every picture block that
``draw_picture`` appends starts with ``styleReset()``, so each picture is drawn on
exactly the style palette plus its own extra colours.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional

HEADER_START = "/* dm20-style"
HEADER_END = "/* dm20-style-end */"
RESERVED_KEYS = set(". _#")
KINDS = ("scene", "portrait", "map", "sprite")
LIGHTS = (
    "top-left", "top", "top-right", "left", "right", "bottom-left", "bottom",
    "bottom-right", "front", "back",
)
MAX_EXTRA_COLORS = 16

DEFAULT_SIZES: dict[str, Any] = {
    "scene": [[128, 72], [192, 108], [72, 128]],
    "portrait": [[48, 48], [64, 64]],
    "map": {"grid": 8, "max": [256, 192]},
    "sprite": {"max": [64, 64]},
}

_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")


class StyleError(ValueError):
    """A style kit or a drawing that breaks it. The message is fit to show the DM."""


def norm_hex(value: str) -> str:
    """'#ABC' / '#aabbcc' / '#aabbccff' -> '#aabbcc' (lower case, opaque alpha dropped)."""
    v = value.strip().lower()
    if re.fullmatch(r"#[0-9a-f]{3}", v):
        v = "#" + "".join(ch * 2 for ch in v[1:])
    if re.fullmatch(r"#[0-9a-f]{8}", v) and v.endswith("ff"):
        v = v[:7]
    return v


def _check_palette(palette: Any, what: str = "palette") -> dict[str, str]:
    if not isinstance(palette, dict) or not palette:
        raise StyleError(f'{what} must be a JSON object of one-character keys to colours, e.g. {{"k": "#1b1630"}}')
    out: dict[str, str] = {}
    for key, value in palette.items():
        if not isinstance(key, str) or len(key) != 1 or key in RESERVED_KEYS or key.isspace():
            raise StyleError(f"{what}: '{key}' is not a usable key (one character, not . _ # or a space)")
        if not isinstance(value, str) or not _HEX_RE.match(norm_hex(value)):
            raise StyleError(f"{what}: '{value}' for key '{key}' is not a colour like #1b1630")
        out[key] = norm_hex(value)
    return out


def _check_sizes(sizes: Any) -> dict[str, Any]:
    if not isinstance(sizes, dict):
        raise StyleError("sizes must be a JSON object")
    unknown = set(sizes) - set(KINDS)
    if unknown:
        raise StyleError(f"sizes: unknown kind(s) {sorted(unknown)}; kinds are {', '.join(KINDS)}")
    out = json.loads(json.dumps(DEFAULT_SIZES))
    for kind, value in sizes.items():
        if isinstance(value, list):
            if not value or not all(
                isinstance(s, list) and len(s) == 2 and all(isinstance(n, int) and 1 <= n <= 512 for n in s)
                for s in value
            ):
                raise StyleError(f"sizes.{kind}: give a list of [width, height] pairs (1 to 512)")
            out[kind] = value
        elif isinstance(value, dict):
            extra = set(value) - {"grid", "max"}
            if extra:
                raise StyleError(f"sizes.{kind}: unknown key(s) {sorted(extra)}; use grid and/or max")
            grid = value.get("grid")
            if grid is not None and not (isinstance(grid, int) and 1 <= grid <= 64):
                raise StyleError(f"sizes.{kind}.grid must be a whole number from 1 to 64")
            top = value.get("max")
            if top is not None and not (
                isinstance(top, list) and len(top) == 2 and all(isinstance(n, int) and 1 <= n <= 512 for n in top)
            ):
                raise StyleError(f"sizes.{kind}.max must be [width, height] (1 to 512)")
            if grid is None and top is None:
                raise StyleError(f"sizes.{kind}: give grid and/or max")
            out[kind] = {k: v for k, v in (("grid", grid), ("max", top)) if v is not None}
        else:
            raise StyleError(f"sizes.{kind}: give a list of [width, height] pairs, or {{\"grid\": 8, \"max\": [256, 192]}}")
    return out


@dataclass
class Style:
    palette: dict[str, str]
    ramps: list[str] = field(default_factory=list)
    sizes: dict[str, Any] = field(default_factory=lambda: json.loads(json.dumps(DEFAULT_SIZES)))
    light: str = "top-left"
    outline: str = ""
    variants: dict[str, dict[str, str]] = field(default_factory=dict)

    def validate(self) -> "Style":
        self.palette = _check_palette(self.palette)
        if not isinstance(self.ramps, list) or not all(isinstance(r, str) and len(r) >= 2 for r in self.ramps):
            raise StyleError('ramps must be a list of key strings from dark to light, e.g. ["kGg", "kRr"]')
        for ramp in self.ramps:
            for key in ramp:
                if key not in self.palette:
                    raise StyleError(f"ramp '{ramp}' uses '{key}', which is not in the palette")
        self.sizes = _check_sizes(self.sizes)
        if self.light not in LIGHTS:
            raise StyleError(f"light must be one of: {', '.join(LIGHTS)}")
        if self.outline and self.outline not in self.palette:
            raise StyleError(f"outline '{self.outline}' is not a palette key (use \"\" for no outline rule)")
        if not isinstance(self.variants, dict):
            raise StyleError('variants must be a JSON object, e.g. {"night": {"g": "G"}}')
        for name, swap in self.variants.items():
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,23}", str(name)):
                raise StyleError(f"variant name '{name}': use lower-case letters, digits and _")
            if not isinstance(swap, dict) or not swap:
                raise StyleError(f"variant '{name}' must map palette keys to palette keys")
            for a, b in swap.items():
                if a not in self.palette or b not in self.palette:
                    raise StyleError(f"variant '{name}': '{a}' -> '{b}' uses a key that is not in the palette")
        return self

    def to_json(self) -> dict[str, Any]:
        return {
            "palette": self.palette, "ramps": self.ramps, "sizes": self.sizes,
            "light": self.light, "outline": self.outline, "variants": self.variants,
        }

    def describe(self) -> str:
        sizes = []
        for kind in KINDS:
            rule = self.sizes.get(kind)
            if isinstance(rule, list):
                sizes.append(f"{kind} " + " or ".join(f"{w}x{h}" for w, h in rule))
            elif isinstance(rule, dict):
                bits = []
                if "grid" in rule:
                    bits.append(f"multiples of {rule['grid']}")
                if "max" in rule:
                    bits.append(f"up to {rule['max'][0]}x{rule['max'][1]}")
                sizes.append(f"{kind} " + ", ".join(bits))
        lines = [
            "Palette (key colour): " + "  ".join(f"{k} {v}" for k, v in self.palette.items()),
            "Ramps (dark to light): " + (", ".join(self.ramps) or "none"),
            "Sizes: " + "; ".join(sizes),
            f"Light comes from: {self.light} (override per picture with light=)",
            "Outline: " + (f"key {self.outline}" if self.outline else "no rule"),
        ]
        if self.variants:
            lines.append(
                "Palette variants: "
                + "; ".join(f"{n} ({', '.join(f'{a}->{b}' for a, b in s.items())})" for n, s in self.variants.items())
            )
        return "\n".join(lines)


def render_header(style: Style) -> str:
    """The header text for the top of the art file."""
    meta = json.dumps(style.to_json(), indent=1, ensure_ascii=True)
    return (
        f"{HEADER_START}: this campaign's style kit. Change it with set_art_style, not by hand.\n"
        f"{meta}\n*/\n"
        f"const STYLE_PAL = {json.dumps(style.palette)};\n"
        f"const STYLE_RAMPS = {json.dumps(style.ramps)};\n"
        "function styleReset() { use([]); pal(STYLE_PAL); if (STYLE_RAMPS.length) ramps(...STYLE_RAMPS); }\n"
        "styleReset();\n"
        f"{HEADER_END}\n"
    )


def split_header(text: str) -> tuple[Optional[Style], str]:
    """(style, the rest of the file). Style is None when the file has no header."""
    if not text.lstrip().startswith(HEADER_START):
        return None, text
    end = text.find(HEADER_END)
    if end < 0:
        raise StyleError("the art file's style header has no end marker; write it again with set_art_style")
    head, rest = text[:end], text[end + len(HEADER_END):].lstrip("\n")
    try:
        body = head[head.index("\n") + 1: head.index("\n*/")]
        data = json.loads(body)
        style = Style(**data).validate()
    except (ValueError, TypeError) as exc:
        raise StyleError(f"the art file's style header cannot be read ({exc}); write it again with set_art_style")
    return style, rest


def check_size(style: Style, kind: str, width: int, height: int) -> Optional[str]:
    """None when the size is allowed for this kind, else the reason."""
    rule = style.sizes.get(kind)
    if isinstance(rule, list):
        if [width, height] in rule:
            return None
        allowed = " or ".join(f"{w}x{h}" for w, h in rule)
        return f"a {kind} must be {allowed}; this one is {width}x{height}"
    if isinstance(rule, dict):
        grid, top = rule.get("grid"), rule.get("max")
        if grid and (width % grid or height % grid):
            return f"a {kind} must be a multiple of {grid} px each way; this one is {width}x{height}"
        if top and (width > top[0] or height > top[1]):
            return f"a {kind} can be at most {top[0]}x{top[1]}; this one is {width}x{height}"
    return None


def parse_extra_colors(raw: Any, style: Style) -> dict[str, str]:
    """Validate a picture's extra colours ({key: "#hex"}). Raises StyleError."""
    if raw in (None, "", {}):
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise StyleError(f"extra_colors is not valid JSON ({exc})")
    extra = _check_palette(raw, "extra_colors")
    if len(extra) > MAX_EXTRA_COLORS:
        raise StyleError(f"extra_colors has {len(extra)} colours; the limit per picture is {MAX_EXTRA_COLORS}")
    clash = [k for k in extra if k in style.palette]
    if clash:
        raise StyleError(
            f"extra_colors: key(s) {', '.join(clash)} are already in the style palette. "
            f"Pick unused keys (in use: {''.join(style.palette)})"
        )
    return extra


_HEX_LITERAL = re.compile(r"""["'`](#[0-9a-fA-F]{3,8})["'`]""")


def stray_colors(code: str, style: Style, extra: dict[str, str]) -> list[str]:
    """Hex colours written in the code that are neither in the palette nor declared extra."""
    known = set(style.palette.values()) | set(extra.values())
    found: list[str] = []
    for literal in _HEX_LITERAL.findall(code):
        colour = norm_hex(literal)
        if colour not in known and colour not in found:
            found.append(colour)
    return found
