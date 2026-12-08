# SDK: changing the game

Everything starts from `./restreet sdk`. The loop for every change:

```sh
./restreet sdk new KIND NAME      # a working example
# edit ~/.local/share/restreet/mods/NAME
./restreet sdk check NAME         # errors in words, seconds
./restreet sdk shot NAME --out /tmp/out --team TEAM --stadium STADIUM    # one to three minutes, no window
# look at /tmp/out/sheet.png
./restreet play
```

## What to use

| I want to | Use | Template |
|---|---|---|
| add a team, players, numbers, stats, flag | `content.json` players, teams | `new team` |
| add one player to a team | same | `new player` |
| a whole new body | `"model"`, a GLB rigged to the game's skeleton | `new model`, `sdk rig` |
| a new shirt on a human player | `"shirt"`, a picture | `new shirt` |
| a new stadium | `stadiums`, a GLB scene | `new stadium` |
| repaint menus, kits, pitches, faces | `textures/` | `new texture` |
| change a number in a game table (rules, stats, prices) | `tables` | `new rules` |
| change a value the running game uses | `memory` | `new memory` |
| replace a whole file of the disc | `files/` | by hand |
| change menus (buttons, rows, screens) | `tools/apt/edits/` | below |
| change what the game's code does | `game/code-edits.json` | below |
| new engine features, graphics, input, pages | `engine/` | below |

Characters: `./restreet sdk rig rig.glb` writes the game's skeleton (56 joints, T pose, metres, facing +z, the character's left at +x) with a
stick figure to delete. Model over it in any 3D program, weight to its joints (up to four per vertex), export a GLB with one texture. The game
moves your vertices about its own joints, so keep them where they are; what bends and what stays rigid is your weighting.

Finding things: `sdk list players|teams|stadiums|tables|files|textures [WORD]`, `sdk show TABLE`, `sdk find TEXT`, `sdk schema`.

## content.json

`./restreet sdk schema` prints its JSON Schema. `like` names what a new player, team or stadium starts as a copy of; what is not named stays the same.
A team has exactly five players and the fourth keeps goal. Details of every field: [installing-mods.md](installing-mods.md).

```json
{"players": {"ada": {"like": "BECKHAM", "last_name": "ADA", "number": 10, "position": "forward", "height": 70,
                     "stats": {"pace": 88, "shooting": 90, "skill": 92, "defence": 40, "strength": 60}}},
 "teams": {"coders": {"like": "Brazil", "name": "CODERS", "rating": 85, "players": ["ada", "RONALDO", "FERDINAND", "DIDA", "VIEIRA"], "flag": "flag.png"}}}
```

## Models and stadiums without a 3D program

`tools/glb.py` writes both. A character is boxes, each following a bone of the game's skeleton or a pair (top, bottom) shared by height; a scene
is quads and boxes with pictures:

```python
import sys; sys.path.insert(0, "tools"); import glb, rig
from PIL import Image
c = glb.Character()                                                                                      # pixels of 1/16 m
c.box("head", (-4, 28, -4), (8, 8, 8), uv=(0, 0)).box(("chest", "pelvis"), (-4, 17.5, -2), (8, 10.5, 4), uv=(16, 16))
c.box(("thigh.L", "shin.L"), (0, 0, -2), (4, 17.5, 4), uv=(16, 48))    # a leg: top on the hip, sole on the shin
c.save("body.glb", Image.open("body.png"), rig.load())                  # rig.by_name(rig.load())["neck"].glb: where a joint is
s = glb.Scene().material("floor", Image.open("floor.png"))
s.quad("floor", (-20, 0, 12), (20, 0, 12), (20, 0, -12), (-20, 0, -12), repeat=(20, 12))                # metres
s.save("stadium.glb")
```

Limits: a body is at most 14 bones and 30 weightings; a stadium about 10,000 quads, one texture per material; picture sides become powers of two up to 1024
(the game's venues use one 1024x512 ground and mostly 64 to 256 pictures), in 256 colours, and pixel art of 32 or less is enlarged to 64 without blur.
The ball's walls, light and cameras of a stadium are those of the venue it is `like`; `"files": {"wall.dat": "...", "lit.dat": "..."}` replaces them.
A complete example is the Minecraft mod (a repository of its own): it fits Minecraft's boxes onto the skeleton and makes everything from
Mojang's jar on the player's computer. `sdk new model` is a smaller one.

### Moving parts

A stadium can have parts that travel along a path, the way the game's venues have cars and scooters. They use the moving zones of the
venue the stadium is `like`: Westway 3, New York 5, Roma 3, Barra 2, Cameroon 2, Mexico 2, Rio 1, Berlin and Marseille none.
Model each one where it is at the first point of its path, as a GLB node named `mover:NAME` (`glb.Scene().mover("van")` returns a part
to draw into), and give its path:

```json
"stadiums": {"paris": {"like": "westway", "model": "models/stadium.glb",
  "movers": {"van": {"path": [[-29.5, 0, 3.4], [-24.6, 0, 3.4]], "speed": 0.9, "wait": [6, 9]}}}}
```

Points are metres in the GLB's axes, `speed` metres per second, `wait` seconds at each point (one number or one per point). Parts slide
without turning. Seen in game on Westway: a part is drawn moved along its path, a three-point path works, see-through pictures work on a
moving part. Keep paths behind the walls: players and the ball do not collide with moving parts.

## Pictures

`sdk list textures WORD` names the pictures of the disc (key, size, where from). `sdk picture MOD KEY` puts one into the mod at twice the size. Repaint it and
keep the size. Pictures put together while playing (kits) appear in `./restreet play --dump-textures`. Some menu pictures are uploaded in pieces and cannot be
replaced this way; change the menu file instead (as `tools/title_art.py` does).

## Memory

```json
{"memory": [{"address": "0x4c1234", "bytes": 4, "value": 1.5, "why": "ball bounce"}]}
```

Written every frame, so it wins over the game. A value with a fraction is stored as a 32-bit float. Data only: code is compiled ahead, so addresses in the
program (0x100000 to 0x47b000) are refused. To find an address: use save states (F5) before and after a change and
compare them, or read the program with a MIPS disassembler.

## Menus

The game's menus are EA's Flash-like APT movies inside `DATA/APTANIMS/FE.VIV`. `tools/apt/make_fe_override_layer.py` gives a screen to an edit script
and puts it back. Edits are small Python files in `tools/apt/edits/` with one function `edit(movie, screen)`; `menu_prompts.py` (a new button prompt) and
`options_list_autosave.py` (bytecode) are examples, and `tools/apt/movie.py` says what a movie offers: its frames, placed clips, code and strings. Rules:
branch offsets are raw bytes, so add code at the end of an action or keep sizes equal; about 2 KB of room is left in FE.VIV.
Add the script to `LAYERS` in `tools/restreet_play.py`. A prompt the engine should answer: see `front_screen` in `game/hooks.inc` and `menu_prompt` in
`engine/host/window.cpp`.

## Code

The game's program becomes C++ in `build/generated/unit_XXXX.cpp`, one label per guest address (`L_002E1EAC:`). `game/code-edits.json` changes it: a file,
two labels, and replacements that must match exactly once between them; helper functions go into `game/hooks.inc`. `./restreet build` applies them and compiles
only what changed. Guest memory is `ld32(address)` / `st32(address, value)`, registers are `c.r[n]`. Memory the game never uses for your own state: from
0x8f000 (see `hooks.inc` for what is taken).

Example (the list of teams has as many entries as the mods need):

```json
{"unit": "unit_0078.cpp", "why": "...", "after": "L_002E1EAC:", "before": "L_002E1F40:",
 "edits": [["set32(c.r[2], 0u + 23u);", "set32(c.r[2], code_imm(0x002E1EB4u));"]]}
```

Make new behaviour do nothing by default, and prove that: the same run before and after must give the same pictures.

## Engine

`engine/host/` is the window: input, menu pages (`quickmenu.cpp`), controllers. `engine/runtime/src/gs/gpu/` draws (`gs.wgsl` is the shader).
`engine/runtime/src/iop/` is the second processor (sound, controllers, cards). Switches are `PS2_*` environment variables, documented where they are read.
A run from a script: `build/game/ps2run ELF --disc LAYER --frames N --press FRAME:BUTTON:LENGTH --frames-dir DIR` (players 2 to 4: `p3.cross`).
Runs are deterministic: the same inputs give the same pictures and the same state checks (`h` lines of a recording).

## Sharing

`./restreet sdk pack MOD` makes a zip and refuses game files. Better: a Git repository with `mod.json` at the top, so that
`./restreet mod-add URL` installs it. If it needs files of somebody else, add a `setup.py` that fetches or makes them on the player's computer from the official
source, checks a hash, and asks for consent. `mod-add` never runs it; it tells the player how.
