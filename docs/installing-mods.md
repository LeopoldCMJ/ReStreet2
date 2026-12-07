# Installing mods, and every field of content.json

Making mods: [sdk.md](sdk.md).

ReStreet reads mods from folders, so the disc files are never changed.


To switch a mod off without removing it, pause (F1, or Select + Start), choose Mods, and turn it off; it counts from the next start.

## Install, disable, check

- Put the unpacked folder of a mod in `~/.local/share/restreet/mods/`. Mods are read each time the launcher starts.
- To disable one, add `.off` to its folder name. `--no-mods` starts the game without any.
- To see what is wrong with the installed mods, or with one you are making:

```sh
./restreet mods
```

The game does not start while a mod has an error; it starts with warnings. The launcher prints the same messages.

## What a mod contains

```
mods/my-mod/
  mod.json
  files/      replaced game files, in the same folders as on the disc   (optional)
  textures/   replaced pictures and textures_index.tsv                  (optional)
  content.json  new players and teams, changed game tables              (optional)
```

`mod.json`:

```json
{"name": "My mod", "version": "1.0", "priority": 50}
```

When two mods change the same thing, the higher `priority` wins (then the later folder name). The check lists such overlaps.

## Players, teams, tables

`content.json` adds to the game without replacing its files, so several mods can do it at once:

```json
{"players": {"steve": {"like": "BECKHAM", "last_name": "STEVE", "number": 4, "position": "midfielder", "height": 72,
                       "stats": {"pace": 80, "shooting": 80, "skill": 80, "defence": 80, "strength": 80}}},
 "teams": {"minecraft": {"like": "Brazil", "name": "MINECRAFT", "rating": 84,
                         "players": ["steve", "RONALDO", "DIDA", 33, "DAVID BECKHAM"]}},
 "tables": {"xdbrulesets": {"4": {"f1": 120}}}}
```

- `like` is the player or team it starts as a copy of: looks, clothes and everything not named. Players are named by last name,
  first and last name, or id; a team by its English name or id.
- A team has exactly five players; the fourth keeps goal. They may be new players or the game's own.
- Positions: goalkeeper, defender, midfielder, forward. Stats go from 0 to 99, height is in inches.
- `"stadiums": {"blocks": {"like": "westway", "name": "OVERWORLD", "country": "MINECRAFT", "model": "models/stadium.glb"}}` adds a stadium to
  the game's (`"replaces"` instead of `"like"` takes that venue's place); up to 32. The model is a GLB in metres, y up, with UVs and one texture per material (cut-out where the texture is see-through; sides up to 1024, 256 colours), vertex
  colours as light; the pitch is x -16.83 to 16.83 and z -9.35 to 9.35, goals 5.16 wide and 1.37 high at both x ends. About 10,000 quads work.
  Walls the ball bounces off, light and cameras stay the venue's; `"files": {"lit.dat": "light.txt"}` replaces its text files.
- `tables` changes existing rows of any game table. `./restreet sdk show xdbrulesets` prints a table;
  most columns are still unnamed (`f1`...). `look_columns` (xdbplayer) and `stat_columns` (xdbplayerstat) of a player,
  and `columns` (xdbteams) of a team do the same for what they add.
- A new team shows after Street Ballers in Select Team. `"flag": "flag.png"` gives it its own flag in menus and match; otherwise it
  has the flag of the team it is like.
- `"shirt": "shirt.png"` (player) is a picture laid out like the one `./restreet sdk new shirt NAME` writes. Change it, do not share the original.
- `"model": "models/steve.glb"` (player) replaces the whole body by a block model: a GLB with one texture and one skin, each block on one
  of the bones `head`, `chest`, `upper_arm.L`/`.R`, `thigh.L`/`.R`, standing with arms down, facing +z, left arm at +x, in metres with
  blocks of 1/16 m like Minecraft's. It keeps its proportions and stays straight-limbed; `height` scales the player (72 leaves a two-block-high character about 80 inches tall, 62 about 69). Up to 30 weightings and 14 bones.
- Ids are given out in order of priority, so a save made with one set of mods may name other players with another.

## Pictures

1. Start the launcher with `--dump-textures` and visit what you want to change. Pictures are written to
   `~/.local/share/restreet/texture-dump/` with `textures_index.tsv`. `./restreet sdk list textures` does the same for the pictures
   on the disc, without playing. Do not share either: they are the game's own art.
2. Copy `textures_index.tsv` and the pictures you change into `textures/`. The index may list pictures you do not include.
3. Edit. Keep the size, or make it exactly 2, 4 or 8 times larger. Keep the index's width and height: they are the original's.
4. Save as 8-bit, non-interlaced PNG, at most 64 MiB. File names may change if the index row does too, but keep the
   ending `-a.png` when the dump has it: such a picture holds the console's transparency, where 128 is opaque.

Kits are put together at match load, so a recorded kit can be replaced but may have another key with other teams.
Text the game draws itself cannot be replaced by a picture.

## Game files

Put a changed file at its disc path, such as `files/DATA/STADIUM/BRAZIL.BIG`. Upper or lower case does not matter.
It may not be larger than the original, and `FE.VIV` and `FE.BH` cannot be replaced whole because the launcher edits them.

Share only your own work. A changed copy of a whole game file still contains the original's data.
