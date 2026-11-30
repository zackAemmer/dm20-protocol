"""Snapshot requests: once per session, each player may ask from their phone for a
picture of the moment ("draw this moment").

Kept in ``<campaign>/party/snapshots.json`` by session number, so a request survives a
server restart and the allowance returns with the next session. A request is `pending`
until the DM sends its picture (``snapshot_for`` on a party tool), then `drawn`. Either
way it is spent for the session.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

MAX_NOTE = 200


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class SnapshotStore:
    def __init__(self, campaign_dir: Path) -> None:
        self._path = Path(campaign_dir) / "party" / "snapshots.json"
        self._lock = threading.Lock()

    def _read(self) -> dict[str, dict[str, dict[str, Any]]]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._path)

    def state(self, session: str, player_id: str) -> str:
        """'available', 'pending' (asked, not drawn yet) or 'drawn'."""
        with self._lock:
            entry = self._read().get(session, {}).get(player_id)
        return entry.get("status", "pending") if entry else "available"

    def request(self, session: str, player_id: str, note: str = "") -> Optional[dict[str, Any]]:
        """Spend the player's snapshot for this session. None if it is already spent."""
        with self._lock:
            data = self._read()
            asked = data.setdefault(session, {})
            if player_id in asked:
                return None
            asked[player_id] = {"at": _now_iso(), "note": (note or "").strip()[:MAX_NOTE], "status": "pending"}
            self._write(data)
            return dict(asked[player_id])

    def pending(self, session: str) -> list[dict[str, Any]]:
        """Requests the DM has not drawn yet, oldest first: [{player_id, at, note}]."""
        with self._lock:
            asked = self._read().get(session, {})
        waiting = [{"player_id": pid, **entry} for pid, entry in asked.items() if entry.get("status") == "pending"]
        return sorted(waiting, key=lambda e: e.get("at", ""))

    def mark_drawn(self, session: str, player_id: str) -> bool:
        """Note that the player's picture went out. False if they had no pending request."""
        with self._lock:
            data = self._read()
            entry = data.get(session, {}).get(player_id)
            if not entry or entry.get("status") != "pending":
                return False
            entry["status"] = "drawn"
            entry["drawn_at"] = _now_iso()
            self._write(data)
            return True
