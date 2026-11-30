"""Roll log: the public dice the DM rolled, kept so phones that missed them can catch up.

`roll_dice` and `combat_action` used to broadcast rolls only to phones connected at that
second. A phone that was locked, in the background or reconnecting never saw them, while
the narrative that followed was replayed from the response queue. The log keeps every
public roll (hidden rolls never reach it) in `{campaign}/party/rolls.jsonl`, with an id
and a UTC timestamp in the same format as the response queue, so history replay can send
them and the phone can drop duplicates.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("dm20-protocol")

MAX_IN_MEMORY = 500


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class RollLog:
    def __init__(self, campaign_dir: Path) -> None:
        party_dir = Path(campaign_dir) / "party"
        party_dir.mkdir(parents=True, exist_ok=True)
        self._path = party_dir / "rolls.jsonl"
        self._lock = threading.Lock()
        self._entries: list[dict[str, Any]] = []
        self._counter = 0
        self._restore()

    def _restore(self) -> None:
        if not self._path.exists():
            return
        try:
            for line in self._path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                self._entries.append(entry)
                try:
                    self._counter = max(self._counter, int(str(entry.get("id", "")).split("_")[1]))
                except (IndexError, ValueError):
                    pass
            self._entries = self._entries[-MAX_IN_MEMORY:]
        except OSError as exc:
            logger.error(f"Failed to read roll log: {exc}")

    def record(self, rolls: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
        """Store one batch of rolls; return the message to broadcast (None if empty)."""
        if not rolls:
            return None
        with self._lock:
            self._counter += 1
            entry = {
                "type": "rolls",
                "id": f"roll_{self._counter:04d}",
                "timestamp": _now_iso(),
                "rolls": rolls,
            }
            self._entries.append(entry)
            del self._entries[:-MAX_IN_MEMORY]
            try:
                with open(self._path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry) + "\n")
            except OSError as exc:
                logger.error(f"Failed to write roll log: {exc}")
        return dict(entry)

    def since(self, timestamp: Optional[str]) -> list[dict[str, Any]]:
        """Roll messages after `timestamp` (all kept ones when it is empty)."""
        with self._lock:
            entries = list(self._entries)
        if not timestamp:
            return [dict(e) for e in entries]
        return [dict(e) for e in entries if e.get("timestamp", "") > timestamp]
