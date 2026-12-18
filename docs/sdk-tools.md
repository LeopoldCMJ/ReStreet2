# Mod development tools

[SDK 0.1.0 release guide](sdk/0.1.0.md) covers exact runtime checks, compatibility reports, packaging and author CI.

Start here when building or checking a mod by hand or with an agent. Run commands from the ReStreet 2 checkout. Use the Python environment that runs ReStreet, with NumPy and Pillow. Run `./restreet setup GAME.iso` once for the game rig, compilation checks and match captures. Reading a bone map, building a stadium, rendering an offline preview and packing text sources work before setup.

## First run

This example uses only generated artwork. Use a fresh work folder to keep experiments out of the installed mods.

```sh
work=$(mktemp -d)
./restreet sdk version
./restreet sdk new model visitors --into "$work"
./restreet sdk new stadium heights --into "$work"
python3 "$work/heights/make.py" --restreet .
./restreet sdk preview "$work/heights/models/stadium.glb" --out "$work/view.png" \
    --eye 10 5 7 --target -6 1 -2 --fov 65
./restreet sdk check "$work" --json
./restreet sdk shot "$work/visitors" "$work/heights" --team visitors --stadium heights --picker \
    --out "$work/run" --renderer gpu --frames 1300 --every 200
```

Open `view.png` while iterating on the mesh. Read `run/result.json`, then inspect `run/sheet.png` and the last picture for the players, venue and gameplay. Run one game at a time. A full boot can take several minutes.

## Contract for scripts and agents

- Keep source art and build tools outside the installed mods while iterating. Give `check` a pack directory or a parent containing just the packs under test. Give `shot` each pack directory separately. Installed folder names also work. With no arguments `check` scans installed packs and `shot` runs the base game.
- Run `./restreet sdk schema > "$work/schema.json"` for the shape of `content.json`. Use `sdk list players`, `sdk list teams`, `sdk list stadiums` and `sdk show TABLE` for actual identifiers. The [field reference](installing-mods.md) covers existing pack formats. New packs declare `"sdk": 2` in `mod.json`. An omitted version means 1.
- Check the exit status first. Capture stdout separately from stderr. Import, preview, version and pack print a JSON object on success. A completed `check --json` returns `packs`, `errors`, `warnings` and `metrics`, including on a validation failure. Setup or argument errors can exit before a report exists. Use `--strict` to fail on warnings too.
- Resolve errors first. Look up `metrics.players[KEY]` for bone, weighting and triangle counts, `metrics.teams[KEY]` for the five player IDs, full squad in table order and `custom_bodies` count, and `metrics.stadiums[KEY]` for actual compiled sizes. Sections can be absent on errors or when there is no corresponding content.
- Recheck the combined packs after checking one in isolation. Priority and folder name determine the merge order. Use the keys in `content.json` for `--team` and `--stadium`. Numeric IDs can change with the pack order.
- Converted assets are reused under the ReStreet data folder in `cache/mods`. The inputs include the model, conversion settings, game templates and converter code. See `metrics.cache.hits` and `misses`. Use `RESTREET_NO_MOD_CACHE=1 ./restreet sdk check "$work" --json` for a fresh conversion.

## Fit a player

Export a skinned humanoid in its upright rest pose with y up, facing +z and the character's left at +x. Use triangles, UV set 0 and base colour materials. Both importers accept GLB and glTF with embedded data or files inside the source folder. Export dense, uncompressed geometry. Bake complex shaders to pictures before export.

```sh
src="$work/visitors/models/body.glb"    # replace with your own rigged file
./restreet sdk import player "$src" --bones > "$work/fit.json"
# Review the inferred map before fitting.
./restreet sdk import player "$src" "$work/visitors/models/fitted.glb" \
    --config "$work/fit.json" --atlas "$work/atlas.png"
```

The second command prints a recommended `height`. In each affected `content.json` player set `"model": "models/fitted.glb"` and copy that integer to `height`. Remove any `shirt` entry. The atlas is embedded in the GLB. The optional PNG is a review copy. Update `distribution.json` if a model path changes.

All configuration fields are optional. A partial mapping overrides inference for the named joints. Use exact source joint and material names.

```json
{
  "real_height": 1.72,
  "rotate_y": 180,
  "atlas_boost": {"Face": 2},
  "bones": {"Hips": "pelvis", "Skull": "head", "LeftArm": "upper_arm.L"}
}
```

- `real_height` is the desired overall height in metres. Otherwise the source mesh height is multiplied by `metres_per_unit` (default 1). The output height accounts for the proportions of the legs and torso. `rotate_y` is in degrees.
- Targets are `pelvis`, `spine`, `chest`, `neck`, `head` and the paired `clavicle`, `upper_arm`, `forearm`, `hand`, `thigh`, `shin`, `foot`, `toe` with `.L` or `.R`. Check the pelvis, head, upper arms and thighs first. Unrecognized joints inherit their parent's class or fall back to the pelvis.
- The fitter aligns limbs to the game skeleton, combines smaller joints and reduces weights to rigid or equal pairs. The limits are 14 used bones, 30 weight combinations and one 256×256 atlas. `atlas_boost` weights the area assigned to each material. Unwrap repeating UVs before fitting. Check the hands, soles and shoulders in motion.
- For manual weighting, use `./restreet sdk rig "$work/rig.glb"` and follow [the rig guide](sdk.md). In Python with `tools` on the module path, use `sdk_player.Character(path, config).report()` and `sdk_player.fit(source, output, config, atlas=png)`.

## Make a stadium

Edit the generated `heights/make.py` for a complete example of baked ground lighting, tiled walls, goal frames and a picker picture. Rebuild with `python3 "$work/heights/make.py" --restreet .`. Keep your changes in the script because it overwrites the generated model and preview. For an existing authored scene, start with the following command and adjust the origin and scale to fit your source.

```sh
./restreet sdk import stadium court.gltf "$work/heights/models/stadium.glb" \
    --center 0 0 0 --scale 1 --rotate-y 0 --max-side 512 --drop Guides
./restreet sdk preview "$work/heights/models/stadium.glb" --out "$work/heights/preview.png"
./restreet sdk check "$work/heights" --json
```

Import reads the default static scene, flattens node transforms, subtracts the source centre, rotates about y in degrees and scales to metres. Repeat `--drop` for exact material names. Use `--mirror-x` to reflect positions and reverse winding on export. Place the floor at y = 0. The pitch spans ±16.83 m along x and ±9.35 m along z. Goals are 5.16 m wide and 1.37 m high. Collision, cameras and player lighting come from the base venue.

### Python API

With `tools` on the module path, import `sdk_stadium`. The generated script sets this up. All positions are in metres.

| Operation | Usage |
|---|---|
| Start a scene | `s = Scene()` compensates for the game's x reflection on export. Use `Scene(mirror_x=False)` for literal GLB coordinates. `load(path)` defaults to literal coordinates. |
| Add geometry | `mat = s.material(name, pil_image)`, then `s.quad(mat, origin, right_vector, up_vector)`, `s.box(mat, low, high)`, `s.poly(mat, points, uv)` for convex polygons or `s.mesh(mat, points, uv, triangles, colours)` for indexed geometry. |
| Mark a pitch | `s.markings(mat, goals=True)` draws the boundaries, halfway stripe and goals. |
| Light a surface | Append `Light(position, rgb, power, reach=30)` to `world.lights` on a `World()`. Register shadow boxes with `world.occluder(low, high)`. Pass `world=world, div=(8, 4)` to a quad for a grid of vertex colours. Use an integer subdivision for a box. |
| Bake a picture | `to_image(bake(world, albedo, origin, right_vector, up_vector))` takes an H×W×3 float array with colours in 0..1. Use the same vectors for the quad. |
| Move a part | Draw on `s.mover("sign")` at its first waypoint. Use `s.path(points)` to convert waypoints for [content.json movers](sdk.md#moving-parts). Imported nodes named `mover:sign` retain the group. Supply the route in the exported GLB's axes. |
| Inspect and save | `s.stats()` estimates usage. `preview(s, eye, target, size=(960, 540), fov=60)` returns a Pillow image in authored coordinates. `s.save(path)` writes a self-contained GLB. The CLI preview uses the saved GLB's axes. |

Offline previews approximate perspective, depth, cutouts and vertex colours. The game also quantizes pictures and applies its own camera settings. Check the converted pack for triangle count, picture count, texture bytes and archive bytes relative to the base venue. Budget warnings are estimates. Reduce texture dimensions or simplify distant geometry first.

## Verify the match

`shot` saves `scenario.json` with absolute `FRAME:BUTTON:LENGTH` inputs in `press` and the first regular capture frame in `start`. The built-in routes set `skip_intro` to true to skip the opening movies. Older scripts without this boolean keep the movies and their original frame numbers. Replay or edit that file for different menu paths. Use a fresh output directory for each run.

```sh
./restreet sdk shot "$work/visitors" "$work/heights" --scenario "$work/run/scenario.json" \
    --out "$work/replay" --stadium heights --picker --frames 1300 --renderer gpu
```

A successful run requires a clean engine exit, the requested frame limit, a final PNG and match mode. A requested stadium must also have its archive read. Inspect `proof` in `result.json` and read `game.log` if a condition fails. Check the **team visually**. The standard script navigates to the requested team in the merged order. A custom scenario supplies its own team inputs, so omit `--team`.

Use `--picker --stadium heights` for the real Friendly menu. With `--picker`, both built-in and replayed routes start at the first venue. The built-in route counts locked slots as it scrolls and verifies the selected ID. Choose a venue unlocked on a fresh card. It captures the lineup and the picker as well as gameplay. Friendly can choose starters by rating. A custom scenario must supply its own venue navigation.

Without `--picker`, `--stadium` forces the requested archive during Play Now. This is useful for a quick visual check or testing a replacement for a locked venue. A forced run alone cannot verify the picker. Keep captures, layers and states local.

## Maintain a generated HD pack

Run `./restreet sdk tidy-textures MOD` to list unused pictures matching the HD generator's naming pattern. Review the list, especially if you also paint pictures by hand. Add `--apply` to move those files into a unique backup directory alongside `textures/`. The JSON report gives its path. Move files back into `textures/` to undo. This command requires matching `sources.json` and `textures_index.tsv` records. A successful HD rebuild backs up obsolete pictures from the previous generation automatically.

## Share a pack

Review every file you have rights to distribute. New templates create `distribution.json`. For an older mod, add explicit relative paths for the modes you want. For example, the stadium can ship as ready art or as a script that regenerates it locally.

```json
{
  "ready": ["mod.json", "content.json", "README.md", "models/stadium.glb", "preview.png"],
  "source": ["mod.json", "content.json", "README.md", "make.py"]
}
```

```sh
./restreet sdk pack "$work/heights" --dry-run
./restreet sdk pack "$work/heights" --out "$work/heights.zip"
./restreet sdk pack "$work/heights" --source --out "$work/heights-source.zip"
```

Inspect the JSON file list and warnings before publishing. Ready mode validates a staged copy containing exactly the listed files. Text-only source mode allows missing generated assets. Include rebuild instructions in the README. Both modes reject hidden files, links and unsafe paths. The packer checks for known unchanged game files and exported images. It cannot determine rights to edited art or embedded textures. Keep disc-derived materials local and document how to regenerate them. Neither pack validation nor installation runs build scripts.
