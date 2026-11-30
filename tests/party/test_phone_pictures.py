"""Phone features around pictures: the Album, portraits beside a character's lines,
the great-roll frame and the once-per-session snapshot request."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image as PILImage
from starlette.testclient import TestClient

from dm20_protocol import campaign_files, main
from dm20_protocol.art import library
from dm20_protocol.party.snapshots import SnapshotStore


def _fn(tool):
    return getattr(tool, "fn", tool)


def _png(width=16, height=16, colour="#4c8a44") -> bytes:
    out = io.BytesIO()
    PILImage.new("RGBA", (width, height), colour).save(out, format="PNG")
    return out.getvalue()


def _save_picture(server, name, width=64, height=64):
    library.write_bytes_atomic(campaign_files.pictures_dir(server.campaign_dir) / f"{name}.png", _png(width, height))


def _call(tool, server, **kwargs):
    with patch("dm20_protocol.party.server.get_server_instance", return_value=server), \
         patch.object(main, "_party_tts_speak"), \
         patch.object(main, "_resolve_party_player_id", lambda name: {"Thorin": "thorin", "Elara": "elara"}.get(name)), \
         patch.object(main, "_party_sheets", lambda server: []), \
         patch.object(main, "_party_languages", lambda server: {}):
        return _fn(tool)(**kwargs)


def _session(server, number):
    server.storage = SimpleNamespace(
        get_game_state=lambda: SimpleNamespace(current_session=number),
        get_character=server.storage.get_character,
    )


# ----- album -----

def test_album_lists_shown_pictures_newest_first_in_the_players_language(e2e_server, e2e_tokens):
    client = TestClient(e2e_server.app)
    for name in ("dock", "gate", "villain_prep"):
        _save_picture(e2e_server, name)
    assert client.get("/album?token=wrong").status_code == 401
    assert client.get(f"/album?token={e2e_tokens['thorin']}").json() == {"pictures": [], "snapshot": "available"}

    _call(main.party_push, e2e_server, narrative="The dock.", image_name="dock", image_caption="The dock at dusk",
          translations=json.dumps({"zh": {"narrative": "码头。", "image_caption": "黄昏的码头"}}))
    _call(main.party_push, e2e_server, narrative="No picture here.")
    _call(main.party_push, e2e_server, narrative="A natural 20!", image_name="gate", image_caption="The gate gives way",
          great_roll=True)

    album = client.get(f"/album?token={e2e_tokens['thorin']}").json()["pictures"]
    assert [p["caption"] for p in album] == ["The gate gives way", "The dock at dusk"]     # newest first
    assert album[0]["frame"] == "great" and "frame" not in album[1]
    assert all(p["file"].startswith("img_") and p["timestamp"] for p in album)             # never the prep picture
    assert client.get(f"/img/{album[0]['file']}?token={e2e_tokens['thorin']}").status_code == 200

    e2e_server.language_prefs.set("elara", "zh")
    zh = client.get(f"/album?token={e2e_tokens['elara']}").json()["pictures"]
    assert [p["caption"] for p in zh] == ["The gate gives way", "黄昏的码头"]
    assert client.get(f"/album?token={e2e_tokens['OBSERVER']}").json()["snapshot"] == "none"


# ----- portraits -----

def test_portrait_appears_only_after_the_picture_was_shown(e2e_server, e2e_tokens):
    client = TestClient(e2e_server.app)
    token = e2e_tokens["thorin"]
    _save_picture(e2e_server, "mo_at_the_door", 128, 72)
    library.save_reference(e2e_server.campaign_dir, "Captain Mo", {
        "picture": "mo_at_the_door", "crop": [40, 8, 32, 32], "aliases": ["莫队长"],
    })
    assert client.get("/portraits?token=bad").status_code == 401
    assert client.get(f"/portraits?token={token}").json() == {"portraits": {}}     # not met yet: no name leaks

    _call(main.party_push, e2e_server, narrative="**Captain Mo**: \"Zi hour. Back door.\"", image_name="mo_at_the_door")
    portraits = client.get(f"/portraits?token={token}").json()["portraits"]
    assert set(portraits) == {"captain mo", "莫队长"} and portraits["captain mo"]["id"] == portraits["莫队长"]["id"]

    portrait_id = portraits["captain mo"]["id"]
    assert client.get(f"/portrait/{portrait_id}.png?token=bad").status_code == 401
    picture = client.get(f"/portrait/{portrait_id}.png?token={token}")
    assert picture.status_code == 200 and picture.headers["content-type"] == "image/png"
    assert PILImage.open(io.BytesIO(picture.content)).size == (32, 32)              # the face crop, at 1x
    assert client.get(f"/portrait/000000000000.png?token={token}").status_code == 404
    assert client.get(f"/portrait/..%2Fsecret?token={token}").status_code == 404

    # Hidden by hand (a disguise, say): gone again.
    library.save_reference(e2e_server.campaign_dir, "Captain Mo", {"picture": "mo_at_the_door", "show_portrait": False})
    assert client.get(f"/portraits?token={token}").json() == {"portraits": {}}
    assert client.get(f"/portrait/{portrait_id}.png?token={token}").status_code == 404


# ----- snapshot -----

def test_snapshot_is_once_per_session_and_reaches_the_dm(e2e_server, e2e_tokens):
    client = TestClient(e2e_server.app)
    _session(e2e_server, 4)
    thorin = {"Authorization": f"Bearer {e2e_tokens['thorin']}"}
    assert client.post("/snapshot", json={}).status_code == 401
    assert client.post("/snapshot", json={}, headers={"Authorization": f"Bearer {e2e_tokens['OBSERVER']}"}).status_code == 403

    assert client.post("/snapshot", json={"note": "the leap!"}, headers=thorin).json() == {"success": True, "snapshot": "pending"}
    again = client.post("/snapshot", json={}, headers=thorin)
    assert again.status_code == 409 and again.json()["snapshot"] == "pending"
    assert client.get(f"/album?token={e2e_tokens['thorin']}").json()["snapshot"] == "pending"
    assert client.get(f"/album?token={e2e_tokens['elara']}").json()["snapshot"] == "available"

    collected = json.loads(_call(main.party_collect_actions, e2e_server))
    assert [(r["player"], r["note"]) for r in collected["snapshot_requests"]] == [("Thorin", "the leap!")]

    # Not answered by a picture sent for someone else, or with no picture.
    _save_picture(e2e_server, "leap")
    wrong = _call(main.party_push, e2e_server, narrative="x", image_name="leap", snapshot_for="Elara")
    assert wrong.startswith("Not sent") and "no snapshot request waiting (waiting: Thorin)" in wrong
    assert "needs a picture" in _call(main.party_push, e2e_server, narrative="x", snapshot_for="Thorin")
    assert json.loads(_call(main.party_collect_actions, e2e_server))["snapshot_requests"]      # still waiting

    out = _call(main.party_push, e2e_server, narrative="Thorin leaps.", image_name="leap", snapshot_for="Thorin")
    assert "Pushed" in out
    assert e2e_server.response_queue.get_all()[-1]["image"]["snapshot_of"] == "Thorin"
    assert "snapshot_requests" not in json.loads(_call(main.party_collect_actions, e2e_server))
    assert client.get(f"/album?token={e2e_tokens['thorin']}").json()["snapshot"] == "drawn"
    assert client.post("/snapshot", json={}, headers=thorin).status_code == 409                # spent

    _session(e2e_server, 5)                                                                     # next session
    assert client.get(f"/album?token={e2e_tokens['thorin']}").json()["snapshot"] == "available"


def test_snapshot_store_survives_a_restart(tmp_path):
    store = SnapshotStore(tmp_path)
    assert store.state("session-1", "a") == "available"
    assert store.request("session-1", "a", "x" * 500)["note"] == "x" * 200
    assert store.request("session-1", "a") is None
    again = SnapshotStore(tmp_path)
    assert again.state("session-1", "a") == "pending" and [r["player_id"] for r in again.pending("session-1")] == ["a"]
    assert again.mark_drawn("session-1", "a") and not again.mark_drawn("session-1", "a")
    assert again.pending("session-1") == [] and again.state("session-2", "a") == "available"


# ----- the page -----

def test_phone_page_has_the_album_tab_and_every_new_string_is_translated():
    from pathlib import Path
    static = Path(main.__file__).parent / "party" / "static"
    html, app, i18n = ((static / n).read_text(encoding="utf-8") for n in ("index.html", "app.js", "i18n.js"))
    assert 'data-tab="album"' in html and 'id="snapshot-btn"' in html
    for text in ("Album", "Great roll!", "Snapshot for {name}", "Draw this moment", "Snapshot asked", "Snapshot used",
                 "No pictures yet. They gather here as the story goes.",
                 "Ask the DM to draw this moment? You get one snapshot per session."):
        assert f"'{text}'" in i18n, text
    assert "scene--great" in app and "/portrait/" in app and "'/snapshot'" in app
