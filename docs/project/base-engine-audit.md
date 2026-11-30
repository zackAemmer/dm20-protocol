# Base engine audit (2026-11-15)

Goal: deterministic rules/state engine + Claude as narrator/worldbuilder; local, 2 players typical (up to 4); flexible over time; visuals (SVG maps, generated vistas/portraits).

## Decision: build on dm20-protocol — our fork is zackAemmer/dm20-protocol
https://github.com/zackAemmer/dm20-protocol (forked from teuschb/dm20-protocol on 2026-11-15).

Lineage: Polloinfilzato/dm20-protocol (gone from GitHub) → BNDYH/dm20-protocol (frozen copy at last upstream commit 8200266, 2026-02-24, no LICENSE file) → teuschb/dm20-protocol (8200266 + 29 commits, 46 files, +3669/−408, through 2026-11-10; adds LICENSE.md, MIT) → ours.

### Local setup
- Repo cloned at `~/Desktop/claude/dnd/dm20-protocol` (on `main`, merge commit `034345d` as of 2026-11-26; see change log).
- Campaign data folder: `~/Desktop/claude/dnd/campaigns` (DM20_STORAGE_DIR).
- Test run 2026-11-15 (Linux, Python 3.12.15, voice tests excluded): 4915 passed, 3 skipped, 3 failed — `test_srd_source.py::TestSRDSourceRealAPI::test_real_api_fetch_wizard` (needs live internet) and `test_adventure_parser.py::test_download_caching` / `test_use_cached_data` (broken httpx mocks in the adventure-download tests, not the rules engine).

### teuschb changes over BNDYH (reviewed 2026-11-15)
Party-mode UI fixes and hardening (whisper validation, push-endpoint SSRF guard, secret tokens/presence, live sheet updates), Web Push notifications (new dependency pywebpush; only talks to browser-vendor push services, endpoints allowlisted and validated), limited-use feature tracking + partial short-rest recovery, milestone leveling, SRD 2024 mapper fixes, rulebook loading/manifest fixes, campaign map served at /map, rewritten DM persona (removes fudge-roll guidance; "dice are never invented"). New code is covered by new tests. No new subprocess/eval/exec calls or unexpected outbound hosts found.

### Determinism audit (teuschb code)
- Combat resolution is in code: `combat/pipeline.py` `resolve_attack` / `resolve_save_spell` compute hit vs effective AC, damage modifiers, concentration DC, return structured results.
- Spell slots enforced in code (tool refuses with "no level N spell slots remaining").
- Non-combat checks: Claude picks DC and calls `roll_dice` (prompt-enforced by persona).
- Dice use unseeded `random.randint` in several modules: fair but not replayable. To fix: one seeded RNG + roll log.
- "Claudmaster" autonomous mode has an LLM Arbiter for creative-action adjudication; not used when Claude calls the MCP tools directly (Claude Desktop/Code).
- ~63k lines Python, 169 test files; README: macOS + Claude Desktop tested.

### Why dm20 over rpg-mcp
rpg-mcp has the stricter engine (LLM proposes, engine validates), spatial combat, original author maintaining it — but only ~29 spells in code and SRD 2014 classes/species/237 items; 2014 rules only; minimal player UI; TypeScript. dm20 loads full SRD 2014/2024, Open5e, 5etools or custom JSON; has Party Mode (phones), level-up engine, NPC/location/quest tracking, DM persona; Python.

### Planned additions
Seeded dice + roll log; ~~image tool for portraits/vistas~~ (done for Party Mode, see below); richer maps on /map.

## Change log

### 2026-11-26 — DM instructions for the cloud setup
- The project instructions in claude.ai now hold the full DM rules for the cloud server (copy: `docs/DM_PROJECT_INSTRUCTIONS.md`). They open by telling play, prep and build chats apart, so only play chats start the server and Party Mode.
- Changes from the first cloud draft: hold a failed d20 roll and ask when a player has an after-roll boost (Bardic Inspiration, Lucky); chat narration all Chinese first, then all English; questions to a player go in the narrative, in both languages; prefer `combat_action`; `use_spell_slot`, `short_rest` / `long_rest`; `load_rulebook source=srd version=2024` at start; pictures via `read_campaign_art` / `write_campaign_art`, sent to phones and the chat; ignore old local tools if a chat is linked to the Mac.
- The old `claude/dm-playbook.md` (Mac setup) is deleted. Its picture how-to moved to `claude/pixel-art-guide.md`; everything else is in the instructions.
- Project docs are copied into the fork at `docs/project/` as a record.

### 2026-11-26 — `party-ui` and `cloud` merged into `main`
- Local `main` on the Mac: fast-forwarded to `party-ui` (`d375f44`), then merged `origin/cloud` (`7e88cfc`) with no conflicts → merge commit `034345d`. `main` is 11 commits ahead of GitHub.
- Full suite after the merge (fastmcp 2.14.7, websockets 15.0.1): 4945 passed, 3 skipped; voice tests and the three known network/mock failures excluded.
- `cloud` brings the `websockets` dependency, which resolves the Party Mode live-feed problem found on 2026-11-16 (below).
- **Not pushed yet:** the Mac-side shell has no GitHub sign-in, and push access from Claude's workspace was not granted. Zack to run `git push origin main party-ui` in the repo.
- After pushing: the cloud instance updates from its configured branch at boot (`COPS_REPO_BRANCH`, set in the hosting platform). Point it at `main` if `main` is now the deploy branch.
- Local Claude Desktop play: restart Claude Desktop so the engine reloads (new image/link tools, websockets). If it isn't launched with `uv run`, run `uv sync` in the repo first (fastmcp was upgraded).

### 2026-11-16 — Party Mode UI restyle (branch `party-ui`; merged to main 2026-11-26)
Commits: `ea3689a` (server: image channel + linked actions), `d375f44` (player UI restyle).
- **Images:** `party_push` and `party_resolve_action` take `image_path` (absolute or relative to the campaign folder) or `image_base64`, plus `image_caption`. The file is copied to `<campaign>/party/images/img_<hex>.<ext>` and served token-gated at `/img/<name>`; only generated names are served. Pixel art can be sent at 1x; the phone scales it crisply.
- **Actions in the feed:** every player's action now shows in everyone's feed (whispers only to the sender) and is replayed on reconnect. `POST /action` accepts `linked_to` (another player's action id) for coordinated moves; `party_pop_action` includes the linked action, and tells the player's phone the DM is reading it.
- **UI:** three tabs (Story, Sheet, Bag) with HP/AC/Heroic Inspiration/slots/conditions pinned on top; real character sheet with tap-for-description; quest items first in Bag; parchment narration with scene/NPC/check styling; Sending → Sent → DM is reading → Answered states, Try again, Edit and resend, quick prompts, "Go with this" linking. Fixed: saving-throw proficiencies stored as `DEX`/`CHA` never showed as proficient.
- `sw.js` caches no app files (asset URLs carry a content hash), so it needed no version bump; it is used for push notifications and stays.
- Tests: `pytest tests -k party` 398 passed, 1 skipped (11 new in `tests/party/test_party_images_and_links.py`).
- **Found:** live updates (WebSocket) didn't work on the Mac: the project's environment had no WebSocket library (`websockets` or `wsproto`), so uvicorn refused `/ws` and phones got no live feed. Resolved by the `websockets` dependency from `cloud` (merged 2026-11-26).

### 2026-11-27 — Phone cleanup (branch `phone-cleanup`)
- Removed the per-message read-aloud button, the `speak` WebSocket message, the Edge TTS narrator (`party/narration.py`, the `edge-tts` base dependency; it stays in the optional `voice` extra) and the "Go with this" action linking (UI, `linked_to` validation, queue field, `linked_action` in `party_pop_action`).
- Voice input: the browser ends a recognition session on its own after a pause or time limit, which cut long messages off. The mic now restarts listening unless the player tapped stop, and keeps words that were not final yet. Guard: three restarts that end within 1.5 s stop it.
- DM instructions: at most one picture per reply, no DM notes in the chat, and a "Winding down" section that offers to close the quest, session or phase while leaving threads open.
- Tests: `pytest tests/party` 265 passed (read-aloud and link tests removed).

### 2026-11-27 — Fewer calls per moment (branch `phone-cleanup`)
Goal: a normal moment is three tool calls (collect, roll, send) instead of eight to twelve.
- `party_collect_actions` returns `sheets`: a compact sheet per player character (HP, AC, modifiers, save and skill bonuses with proficiency, spell slots, conditions, notes). Code: `party/moment.py`.
- `roll_dice` takes `rolls`, a list of labelled rolls made in one call (max 20). Advantage and disadvantage on the same roll now cancel to a straight roll.
- `party_resolve_action` and `party_push` take `updates`: character changes (hp, hp_change, temp_hp, conditions, spell slots, inspiration, notes), one event and game state fields. All of it is validated first; if anything is invalid nothing is saved and nothing is sent.
- Tests: `tests/party/test_moment.py` (15 new). The 51 failures in `tests/test_voice`, `test_adventure_parser.py` and `test_ddb_fetcher.py` are the same on `main` in the cloud workspace.

### 2026-11-27 — Session flow (branch `phone-cleanup`, merged to main)
- **Dice on phones:** `roll_dice` sends every roll to the Party Mode feed as it is made; `hidden` keeps one off.
- **`session_start` / `session_end`:** one call each replaces about ten at the start (load, rulebook, arc, last note, state, sheets, quests, pictures, Party Mode) and eight at the end (note, event, quests, state, farewell, backup, stop). `session_start()` with no campaign is the resume call; `session_end(stop_party=false)` is the mid-session save.
- **Art:** `write_campaign_art(append=true)` adds new code without resending the file. `save_campaign_picture` keeps a rendered PNG in `art/png/<name>.png` (backed up); `image_name` on the party tools shows it again with no image data, and saves it when sent with `image_base64`.
- **Timing:** `party/timing.jsonl` per campaign and the `party_timing` tool.
- **Lookups:** a unique short name finds a character or NPC (`Clementine`, `Rafe`); deleting stays exact. `updates` takes `add_items` / `remove_items`.
- **Monsters:** `get_monster_info` now returns the whole stat block (it returned only AC, HP, speed and ability scores): a save bonus for every ability, skills, resistances, senses, traits, actions, reactions.
- Tests: `tests/party` 301 passed (`test_session_flow.py`, 21 new). End-to-end check in the workspace: a real Party Mode server with a WebSocket client received the roll, the sheet change and the narrative with a picture sent by name.

### 2026-11-30 — Level-up flow, Expertise, class counters (branch `level-up-flow`)
Fixes the four problems found in The Shell Game session (Xiaoxiannv to Bard 2, Xiongda's Focus Points).
- **Spell slots:** the SRD source never filled the class slot table, so `level_up_character` and `create_character` never set slots. `_map_class` now builds it from the per-level `spell_slots_level_N` data (2014 and 2024). Bard 1→2 now gives 3 first-level slots. Multiclass slots are left alone with a note (they combine caster levels).
- **Expertise and Jack of All Trades:** new `Character.skill_expertise`. One rule in `progression.py` (`skill_bonus`): proficiency, x2 with Expertise, half (rounded down) on other skills with Jack of All Trades. Used by `get_character` (new "Skill Bonuses" line), the DM sheet in `party_collect_actions` (`expertise_skills`, `jack_of_all_trades`), and the phone sheet (Expertise mark). `update_character` takes `add_skill_expertise` / `remove_skill_expertise` and refuses a skill the character isn't proficient in.
- **Class counters:** `progression.sync_resources` creates or resizes Focus Points (2024) / Ki (2014), Sorcery Points, Rage and Bardic Inspiration (CHA uses; short rest from level 5) from the class level. Spent uses stay spent. Runs at creation and every level-up; `sync_class_progression` does it once for an existing character. Moment `updates` take `use_features` (`{"Focus Points": 1}`), and the DM sheet shows `resources`.
- **Level-up with the player's picks:** `level_up_character(preview=true)` lists what the level gives and the choices (subclass, ASI or feat, Expertise, new cantrips/spells, highest spell level). The real call takes `subclass`, `asi_choices` or `feat`, `expertise`, `new_spells`, `remove_spells`. Spells are looked up in the rulebook and added (class list, slot level and count checked; Magical Secrets lifts the class-list check). Everything is validated before anything changes; a missing required choice refuses unless `choices_later=true`. Subclass names match loosely ("Lore" → College of Lore); one from another book is set with `update_character subclass`.
- DM instructions: new "Leveling up" section; `use_features` in Persist; cautions updated.
- Tests: `tests/test_level_up_flow.py` (20 new, trimmed 2024 SRD Bard/Monk data in `tests/fixtures/srd_2024/`). Full suite: 5027 passed, 3 skipped, 6 failed — the known network/mock failures in `test_adventure_parser.py` and `test_ddb_fetcher.py` (voice tests excluded).
- To fix the current characters after deploy: `sync_class_progression` for Xiongda (Focus Points) and Xiaoxiannv; `update_character add_skill_expertise` with Xiaoxiannv's two Expertise skills.

### 2026-11-30 — Dice on phones, dice notation (branch `level-up-flow`)
- **Rolls missing on phones:** rolls were broadcast only to phones connected at that second. A locked phone woken by the narrative's notification got the narrative (it is replayed) but never the dice. New `party/rolls.py` keeps every public roll in `party/rolls.jsonl` (id, UTC timestamp); a history request replays rolls after the phone's last-seen time, and the phone shows each batch once. Hidden rolls are never logged. Roll timestamps now use the same UTC format as narratives (they were server-local and unzoned).
- **`combat_action` dice** now go to the phones too (attack total, damage, save total; never AC or DC). Note: it only works when attacker and target are both campaign characters, so monsters still go through `roll_dice`; the DM instructions now say so.
- **Dice notation dropped terms silently:** `1d20 + 3` (with spaces) rolled a bare d20, `1d20+5+2` lost the +2, and `2d6+1d4` was read as 2d6+1. The parser now counts every term and refuses anything that isn't dice and numbers joined by + or -.
- Tests: `tests/party/test_roll_replay.py` (12 new). Full suite: 5030 passed, 3 skipped, same 6 known network/mock failures.

### 2026-11-30 — Campaign memory (branch `memory-fixes`)
Found after The Shell Game session 4: the DM had forgotten that Captain Mo agreed in session 2 to meet at the Wei back door at Zi, and that Lady Wei carries the bowls out herself.
- **Causes:** `session_start` sent only the last session's note; the adventure log is one file for every campaign (`events/adventure_log.json`), and the move to the cloud copied only the campaign folders, so the session 1-3 events stayed on the Mac; there was no tool to add a promise to an NPC's record; `get_sessions` showed 100 characters per note.
- **Story so far:** `session_start` now returns every session note in full (newest first within ~24,000 characters, older ones shortened to their opening), the campaign's importance 4-5 events (up to 40), and each NPC's attitude, location and notes.
- **Events per campaign:** events carry `campaign`, stamped on `add_event`; reads return only the loaded campaign's events. Untagged older events are claimed by the campaign whose characters, NPCs or locations they mention; the rest are still shown everywhere. `import_events` adds events from another copy of the log, keeping ids, times and session numbers.
- **NPC records:** new `update_npc` (`add_note` appends; also attitude, location, relationships). `session_end` takes `npc_notes`.
- `get_sessions(session_number=N)` or `full=true` returns whole notes.
- DM instructions: record promises with `update_npc` when made; read the whole story so far at session start; `npc_notes` and open threads with who/where/when at session end.
- Tests: `tests/party/test_campaign_memory.py` (8 new). Full suite: same 6 known network/mock failures only.

### 2026-11-30 — Art pipeline (branch `claude/art-pipeline-build-a38gnu`)
Brief: `art-pipeline` build brief of 2026-11-30. Goal: a new picture is one call, drawn fresh, consistent, and more fun on the phones.
- **Server-side drawing:** `draw_picture(name, code, caption, push, translations, kind, extra_colors, light, palette_variant, base, great_roll, snapshot_for)`. The code is built with pxl in a temporary copy of the art file; on success the code is appended to the art file (as a marked block), the PNG is saved to `art/png/<name>.png` and the preview is returned as an image. On any failure nothing changes. Builds took about 0.25 s in the workspace.
- **pxl on the server:** pxl has no dependencies and no native code (pure TypeScript run by Node's type stripping, its own PNG encoder), so nothing to compile on ARM. `deploy/install.sh` installs Node 22.23.5 from the official tarball (checksum pinned, arm64 and x64) to `/opt/dm20/node` and pxl at `21fee41` to `/opt/dm20/pxl`, then builds pxl's example as proof. If that step fails the server still starts and `draw_picture` refuses with a pointer to the workspace fallback. **Not yet run on the instance itself**: the first boot after merging to `main` runs it; look for "pixel-art tools ready" in the boot log.
- **Sandbox:** art code is JavaScript. The driver runs under Node's permission model (reads pxl and the job folder, writes only the job folder, no child processes), with a 20 s limit and a memory cap. Tested with an escape attempt and an endless loop.
- **Style kit:** a generated header at the top of the art file (`set_art_style`): palette, ramps, sizes per kind, default light, outline key, palette variants. Checked: colours (hex literals in the code and any `pal()` / `use()` change), size for the kind, name used once, one exported asset per call. `extra_colors` allows up to 16 colours per picture, scoped to that picture (each block starts with `styleReset()`). **Declared but not checked:** light direction and the outline rule; they are returned with the style for the DM to follow.
- **Character references:** `set_character_art` / `read_character_art` (`art/references.json`): the picture that drew them well, a face crop, look, palette keys, aliases. `read_art_style` and `session_start` list them. `contact_sheet` shows references and recent pictures.
- **Chat copy:** MCP tools return images as image content (`fastmcp.utilities.types.Image`), which Claude sees. Whether claude.ai shows a tool-result image inline to the person in the chat could not be checked from the build workspace: to verify in the first play chat. `show_picture_in_chat(name, as_base64=true)` is the one-step fallback.
- **Phones:** Album tab, portraits beside a character's lines, great-roll frame, once-per-session snapshot (see `docs/PARTY_MODE.md`). The album is built from what was actually sent, and portraits appear only after their picture was shown, so prepared pictures and unmet NPCs stay secret.
- **Measurement:** every `draw_picture` call is logged in `party/timing.jsonl` (`kind: "draw"`: seconds, size, bytes, or the stage and reason of a failure) and summarised by `party_timing`.
- DM instructions (Pictures, session start, collect) and the pixel-art guide rewritten for the new flow; the workspace path is kept as the fallback.
- Tests: `tests/party/test_art_pipeline.py` (26; 3 need pxl and are skipped without it) and `tests/party/test_phone_pictures.py` (5). `tests/party`: 352 passed with pxl present. Checked end to end in the workspace: a real Party Mode server, three pictures drawn with real pxl, viewed in Chromium at 390 px (feed portraits, great-roll frame, album, snapshot).
- To do after deploy, in a prep chat: `set_art_style` for The Shell Game (no palette: it adopts the art file's), then `set_character_art` for Xiongda and Xiaoxiannv.

## Alternatives considered
- rpg-mcp (Mnehmos) — MIT, TypeScript; one-line npx install in Claude Desktop (`mnehmos.rpg.mcp@1.0.3`).
- LoreKit (matluz1) — Apache-2.0, Python; clean rules-as-data design; no D&D 5e pack; GM agent via Claude Code.
- Foundry VTT + MCP Bridge (adambdooley) — best visuals; needs Foundry license + Pro/Max.
- Hosted: Friends & Fables (5e rules, up to 6 players, maps, images; subscription).
