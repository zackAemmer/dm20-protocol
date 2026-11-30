"""What the campaign keeps about its pictures, beside the art source and the PNGs:

- ``art/pictures.json``: one entry per picture (kind, size, caption, when it was drawn,
  when the players first saw it).
- ``art/references.json``: how each character looks, pointing at the picture that drew
  them well.

Plus the image work done with Pillow: nearest-neighbour upscale, the portrait crop and
the contact sheet.
"""

from __future__ import annotations

import io
import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from ..campaign_files import ART_DIRNAME, list_pictures, pictures_dir

PICTURES_FILE = "pictures.json"
REFERENCES_FILE = "references.json"
BLOCK_MARK = "// ==== picture: "
_lock = threading.Lock()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _write(path: Path, data: dict[str, Any]) -> None:
    write_bytes_atomic(path, (json.dumps(data, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))


# --- picture index ---------------------------------------------------------------------

def pictures(campaign_dir: Path) -> dict[str, dict[str, Any]]:
    return _read(Path(campaign_dir) / ART_DIRNAME / PICTURES_FILE)


def record_picture(campaign_dir: Path, name: str, **fields: Any) -> None:
    """Add or update a picture's entry. None values are left out."""
    path = Path(campaign_dir) / ART_DIRNAME / PICTURES_FILE
    with _lock:
        data = _read(path)
        entry = data.get(name, {})
        entry.update({k: v for k, v in fields.items() if v is not None})
        data[name] = entry
        _write(path, data)


def mark_shown(campaign_dir: Path, name: str, caption: Optional[str] = None) -> None:
    """Note that the players have seen this picture (the first time only)."""
    path = Path(campaign_dir) / ART_DIRNAME / PICTURES_FILE
    with _lock:
        data = _read(path)
        entry = data.get(name, {})
        changed = False
        if not entry.get("shown_at"):
            entry["shown_at"] = now_iso()
            changed = True
        if caption and not entry.get("caption"):
            entry["caption"] = caption
            changed = True
        if changed:
            data[name] = entry
            _write(path, data)


def recent_pictures(campaign_dir: Path, limit: int) -> list[str]:
    """Saved picture names, newest first (by when they were drawn, else by file time)."""
    index = pictures(campaign_dir)
    folder = pictures_dir(campaign_dir)

    def when(name: str) -> str:
        at = index.get(name, {}).get("at")
        if at:
            return at
        try:
            stamp = (folder / f"{name}.png").stat().st_mtime
        except OSError:
            stamp = 0
        return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    return sorted(list_pictures(campaign_dir), key=when, reverse=True)[:limit]


# --- character references --------------------------------------------------------------

def references(campaign_dir: Path) -> dict[str, dict[str, Any]]:
    return _read(Path(campaign_dir) / ART_DIRNAME / REFERENCES_FILE)


def save_reference(campaign_dir: Path, character: str, entry: dict[str, Any]) -> None:
    path = Path(campaign_dir) / ART_DIRNAME / REFERENCES_FILE
    with _lock:
        data = _read(path)
        data[character] = entry
        _write(path, data)


def find_reference(campaign_dir: Path, name: str) -> tuple[Optional[str], Optional[dict[str, Any]]]:
    """Look a reference up by name: exact, then case-insensitive, then a unique part."""
    refs = references(campaign_dir)
    if name in refs:
        return name, refs[name]
    low = name.strip().lower()
    for key in refs:
        if key.lower() == low:
            return key, refs[key]
    partial = [key for key in refs if low and low in key.lower()]
    if len(partial) == 1:
        return partial[0], refs[partial[0]]
    return None, None


def portrait_allowed(entry: dict[str, Any], index: dict[str, dict[str, Any]]) -> bool:
    """A portrait reaches the phones once its picture has been shown, unless set by hand."""
    choice = entry.get("show_portrait")
    if choice is not None:
        return bool(choice)
    return bool(index.get(entry.get("picture", ""), {}).get("shown_at"))


# --- the art source's picture blocks -----------------------------------------------------

def picture_block(art_text: str, name: str) -> Optional[str]:
    """The code draw_picture saved for one picture (None for older, unmarked code)."""
    pattern = re.compile(rf"^{re.escape(BLOCK_MARK)}{re.escape(name)} ====.*$", re.MULTILINE)
    found = pattern.search(art_text)
    if not found:
        return None
    following = art_text.find("\n" + BLOCK_MARK, found.end())
    return art_text[found.start(): following if following >= 0 else len(art_text)].strip("\n")


# --- images ----------------------------------------------------------------------------

def _open(path: Path):
    from PIL import Image

    with Image.open(path) as img:
        return img.convert("RGBA")


def _png(img) -> bytes:
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def image_size(path: Path) -> tuple[int, int]:
    from PIL import Image

    with Image.open(path) as img:
        return img.size


def upscale_png(path: Path, scale: int, max_side: int = 2048) -> tuple[bytes, int]:
    """Nearest-neighbour upscale. The scale is lowered if the result would pass max_side."""
    from PIL import Image

    img = _open(path)
    scale = max(1, min(scale, max_side // max(img.size)))
    if scale > 1:
        img = img.resize((img.width * scale, img.height * scale), Image.NEAREST)
    return _png(img), scale


def check_crop(crop: Any, width: int, height: int) -> list[int]:
    if (
        not isinstance(crop, list) or len(crop) != 4
        or not all(isinstance(n, int) and not isinstance(n, bool) for n in crop)
    ):
        raise ValueError("crop must be [x, y, width, height] in the picture's own pixels")
    x, y, w, h = crop
    if w < 8 or h < 8 or x < 0 or y < 0 or x + w > width or y + h > height:
        raise ValueError(f"crop {crop} does not fit inside the {width}x{height} picture (and must be at least 8x8)")
    return crop


def portrait_png(path: Path, crop: Optional[list[int]]) -> bytes:
    """The face of a reference picture at 1x: the crop box, or the whole picture."""
    img = _open(path)
    if crop:
        x, y, w, h = crop
        img = img.crop((x, y, x + w, y + h))
    return _png(img)


def contact_sheet(tiles: list[tuple[str, Path, Optional[list[int]]]], cell: int = 144) -> bytes:
    """One image of labelled thumbnails. Each tile is (label, png path, crop or None)."""
    from PIL import Image, ImageDraw

    columns = min(4, max(1, len(tiles)))
    rows = -(-len(tiles) // columns)
    pad, label_h = 8, 14
    sheet = Image.new("RGBA", (columns * (cell + pad) + pad, rows * (cell + label_h + pad) + pad), "#1d1a24")
    draw = ImageDraw.Draw(sheet)
    for i, (label, path, crop) in enumerate(tiles):
        left = pad + (i % columns) * (cell + pad)
        top = pad + (i // columns) * (cell + label_h + pad)
        try:
            img = _open(path)
            if crop:
                x, y, w, h = crop
                img = img.crop((x, y, x + w, y + h))
            scale = max(1, min(cell // img.width, cell // img.height))
            if scale > 1:
                img = img.resize((img.width * scale, img.height * scale), Image.NEAREST)
            elif img.width > cell or img.height > cell:
                img.thumbnail((cell, cell), Image.NEAREST)
            sheet.alpha_composite(img, (left + (cell - img.width) // 2, top + (cell - img.height) // 2))
        except (OSError, ValueError):
            draw.rectangle([left, top, left + cell - 1, top + cell - 1], outline="#804040")
        draw.text((left, top + cell + 1), label[:24], fill="#e8e0d0")
    return _png(sheet)
