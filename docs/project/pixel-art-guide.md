# Pixel art guide: pictures in Claude the DM

The project instructions are the rules for running the game. This doc is the how-to for pictures, which the instructions point to. Every picture is pixel art made with **pxl** (`crsolver/claude-pxl`, MIT): you write a little pxl code and the dm20 server builds the picture. Pictures are a treat that supports play. They shouldn't slow it down.

## Swing for the fences

A bold picture that misses beats a mundane one that's safe. The pipeline exists to make ambitious pictures cheap to attempt, never to push toward safe ones.

- Pick the frame a film would: low angle on the giant, the leap caught mid-air, the door seen from inside the dark room.
- Commit to the light: a single lantern, a moon behind the figure, a glow from below. Use `light=` when it differs from the campaign default.
- Catch a moment, not a place. "The dock" is a backdrop; "Xiongda holding the gangplank up with one hand" is a picture.
- A miss costs one call. Try the hard version first.

## Draw fresh, from a shared style

Every picture is made for its moment. What's shared is the **style kit** (palette, sizes, light direction, outline) and **how each character looks**. There is no library of finished scenes to reuse.

## Setup

- **Per campaign, once (prep chat):** `set_art_style` with the palette, ramps, default light and outline key. On a campaign that already has art, calling it with no palette adopts the palette the art file uses. Add palette variants if useful, e.g. `variants={"night": {...}}`. Then set up how the PCs and main NPCs look: draw each once and keep it with `set_character_art`. Don't draw scenes ahead.
- **Per chat, before the first new picture:** `read_art_style`. It returns the palette (key and colour), ramps, allowed sizes, light, outline, the character references, the parts you can stamp and the names already used. Nothing else to load.

## How often (a guideline, not a quota)

- Aim for roughly **6-8 new pictures in a typical session**. The players have asked for more pictures, not fewer. Go by the energy at the table: more when the story is hitting, fewer during rapid action.
- **Don't make players wait on art.** Narrate the beat and let them act; the picture follows.
- **At most one picture per reply.**
- In combat or against a clock, usually skip, unless it's a battle map or a moment worth a picture.
- Quick by default (one call, one look, one small fix at most). Give the opening shot, the climax and big reveals the full polish.

## What's worth a picture

- The opening shot of each session.
- Arriving somewhere new, or meeting an important person.
- A moment the players will remember: a great roll, a near-miss, a dramatic catch, a funny failure.
- The climax, or a big reveal *after* the party has uncovered it.
- A battle map at the start of combat when position matters.
- A player's snapshot request (`snapshot_requests` in `party_collect_actions`): once per session each.

## How to make and send one

1. If a PC or recurring NPC is in it, `read_character_art(name)`: their look, palette keys, the code that last drew them and the reference picture. Draw them again in the new pose from that; don't paste the old sprite.
2. `draw_picture(name, code, caption, kind)`. The code is **only the new pxl**: one `scene(...)` or `sprite(...)` named exactly like `name`, plus helper parts whose names start with `_`. The palette is already active, so no `pal()` or `use()`. Earlier `_parts` can be stamped. `kind` is `scene` (default), `portrait`, `map` or `sprite` and decides the allowed sizes.
   - Colours beyond the palette: `extra_colors={"q": "#ff5fd2"}`, up to 16 per picture, for this picture only. A hex colour written directly in the code (a lamp colour, say) must be listed there too.
   - It returns the preview with a pixel grid. Look at it. If something is off, draw the fix under a new name (`dock_ambush_2`); names are used once.
   - It refuses with "Not drawn: reason" and saves nothing when pxl reports an error, a colour is outside the palette, the size isn't allowed, or the name is taken.
3. Send it: `image_name="<name>"` on `party_push` / `party_resolve_action` with the narrative, or `push=true` on `draw_picture` if the narrative already went out. Add `great_roll=true` for a natural 20 or a dramatic save (never a natural 1), and `snapshot_for="<character>"` when it answers a snapshot request.
4. If a character came out well for the first time, `set_character_art(character, picture, crop, look, colors, aliases)`. The `crop` is their face in that picture; it becomes the small portrait beside their lines on the phones once the picture has been shown.

pxl habits still apply (the skill's list): mirror and outline instead of hand-drawing both halves, ramps for light and shade, shapes and gradients for large areas, no filler noise. For the full API, pxl's `reference.md`; for lamps and glows, `lighting.md`.

**Lighting and time of day are drawn per picture.** `palette_variant="night"` with `base="<picture>"` re-lights an existing picture in one call as a shortcut when the story returns to a place at another hour; with new code, draw the un-swapped picture as the part `_<name>`.

**Showing a picture again by name** is for a callback, when the story truly returns to it. The default is a new picture.

**In the chat:** the preview from `draw_picture` is usually enough. `show_picture_in_chat(name)` returns a clean upscale.

`contact_sheet` gives one image of every reference and the recent pictures.

## Fallback: drawing in the workspace

Only if `draw_picture` says pxl is not installed on the server, or the tool fails.

1. Load the `pxl-pixel-art` skill, or clone the CLI: `[ -d /home/claude/claude-pxl ] || (git clone -q https://github.com/crsolver/claude-pxl.git /home/claude/claude-pxl && git -C /home/claude/claude-pxl checkout -q 21fee41)`. Pinned to commit `21fee41`, the same pin the server uses (`deploy/install.sh`). Bump both together, in a build chat.
2. `read_campaign_art`, save it to `/home/claude/art/<campaign-slug>.px.js`, add the new scene, `node /home/claude/claude-pxl/bin/pxl.js build <file> --only <name>`, and look at `out/_preview/<name>.png`.
3. Send `out/scenes/<name>.png` at real size as `image_base64` together with `image_name=<name>`, and save the code with `write_campaign_art(content=<only the new code>, append=true)`.
4. For the chat, upscale with nearest-neighbour (PIL `Image.NEAREST`, scale 8) and send with `SendUserFile`. `show_picture_in_chat(name, as_base64=true)` gives a saved picture's PNG for this when the image result doesn't appear in the chat.

## Art rules

- Show only what the characters perceive. Never draw secrets before the party uncovers them: hidden creatures, the true culprit, concealed doors, anything from the arc. A reveal picture comes after the reveal.
- Original designs only: no copyrighted characters or real people.
- Pictures never decide outcomes: positions on a battle map come from the game state, not the other way round.
