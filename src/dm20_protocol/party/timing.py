"""How long a moment takes on the DM's side.

A moment starts when the DM collects the players' actions and ends when the narrative
is sent. Each one is appended to ``<campaign>/party/timing.jsonl`` with its duration
and the number of tool calls it took, so slow turns can be measured instead of guessed.

The time before the collect (the DM reading the chat message) and after the send
(writing the chat reply) is not visible to the server and is not counted.
"""

from __future__ import annotations

import json
import logging
import statistics
import threading
import time
from pathlib import Path
from typing import Any, Optional

from fastmcp.server.middleware import Middleware, MiddlewareContext

logger = logging.getLogger("dm20-protocol")

_lock = threading.Lock()
_started: Optional[float] = None
_calls = 0


class ToolCallCounter(Middleware):
    """Counts tool calls so a moment's record can say how many it took."""

    async def on_call_tool(self, context: MiddlewareContext, call_next: Any) -> Any:
        count_call()
        return await call_next(context)


def count_call() -> None:
    global _calls
    with _lock:
        _calls += 1


def start_moment() -> None:
    """Called by the collect tools. The collect call itself is the first call of the moment."""
    global _started, _calls
    with _lock:
        _started = time.monotonic()
        _calls = 1


def finish_moment(campaign_dir: Path, kind: str, narrative_chars: int = 0, has_image: bool = False) -> str:
    """Called when a public narrative goes out. Returns a short note for the tool result."""
    global _started, _calls
    with _lock:
        if _started is None:
            return ""
        seconds = round(time.monotonic() - _started, 1)
        calls = max(_calls, 2)  # at least the collect and this send
        _started = None
        _calls = 0
    record = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "seconds": seconds,
        "tool_calls": calls,
        "kind": kind,
        "narrative_chars": narrative_chars,
        "image": has_image,
    }
    try:
        path = Path(campaign_dir) / "party" / "timing.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
    except OSError as exc:  # timing must never break a send
        logger.warning("Could not write timing log: %s", exc)
    return f"\nMoment: {seconds:g} s from collect to send, {calls} tool calls."


def record_draw(campaign_dir: Path, name: str, seconds: float, ok: bool, **extra: Any) -> None:
    """Log one draw_picture call: how long the build took, its size, or why it failed."""
    record = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": "draw", "name": name, "seconds": seconds, "ok": ok}
    record.update({k: v for k, v in extra.items() if v is not None})
    try:
        path = Path(campaign_dir) / "party" / "timing.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with _lock, path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
    except OSError as exc:
        logger.warning("Could not write timing log: %s", exc)


def _draw_summary(draws: list[dict], last: int) -> list[str]:
    if not draws:
        return ["", "Pictures drawn on the server: none yet."]
    recent = draws[-last:]
    good = [d for d in recent if d.get("ok")]
    failed = [d for d in recent if not d.get("ok")]
    lines = ["", f"Pictures drawn on the server: {len(draws)} calls in total; the last {len(recent)}:"]
    if good:
        seconds = [d["seconds"] for d in good]
        lines.append(
            f"- built: {len(good)}, median {statistics.median(seconds):g} s, slowest {max(seconds):g} s, "
            f"largest {max(d.get('bytes', 0) for d in good)} bytes"
        )
    if failed:
        stages: dict[str, int] = {}
        for d in failed:
            stages[d.get("stage", "?")] = stages.get(d.get("stage", "?"), 0) + 1
        lines.append(
            f"- refused or failed: {len(failed)} (" + ", ".join(f"{k} {v}" for k, v in sorted(stages.items())) + ")"
        )
    lines += [
        f"{d['at']}  {d['seconds']:>6g} s  {d['name']}  "
        + (f"{d.get('width')}x{d.get('height')} {d.get('bytes')} bytes" if d.get("ok") else f"FAILED ({d.get('stage', '?')}): {d.get('error', '')}")
        for d in recent
    ]
    return lines


def summary(campaign_dir: Path, last: int = 20) -> str:
    """A readable summary of the most recent moments and of the pictures drawn."""
    path = Path(campaign_dir) / "party" / "timing.jsonl"
    if not path.exists():
        return "No moments timed yet."
    records, draws = [], []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        (draws if record.get("kind") == "draw" else records).append(record)
    if not records:
        return "\n".join(["No moments timed yet."] + _draw_summary(draws, last))
    recent = records[-last:]
    seconds = [r["seconds"] for r in recent]
    calls = [r["tool_calls"] for r in recent]
    lines = [
        f"Moments timed: {len(records)} in total; the last {len(recent)}:",
        f"- collect to send: median {statistics.median(seconds):g} s, slowest {max(seconds):g} s, fastest {min(seconds):g} s",
        f"- tool calls per moment: median {statistics.median(calls):g}, most {max(calls)}",
        f"- with a picture: {sum(1 for r in recent if r.get('image'))}",
        "Not counted: the time before the collect and the time writing the chat reply.",
        "",
    ]
    lines += [
        f"{r['at']}  {r['seconds']:>6g} s  {r['tool_calls']:>2} calls  {r['narrative_chars']:>5} chars"
        + ("  +picture" if r.get("image") else "")
        for r in recent
    ]
    lines += _draw_summary(draws, last)
    return "\n".join(lines)
