# The `restreet` command's JSON lines (for the launcher)

`./restreet COMMAND ... --json` prints one JSON object per line on stdout and nothing else (child output, such as cmake's,
ninja's and eerecomp's, becomes `log` lines). stderr may still carry text; it is not part of the protocol. Tests:
`tests/test_json_protocol.py`.

Commands: `doctor`, `setup ISO`, `build`, `mods`, `mod-add SOURCE`, `mod-switch FOLDER on|off`, `check-disc ISO`, `version`, `play [options]`.

## Events

```json
{"event": "stage", "name": "translate", "index": 4, "count": 5}
{"event": "progress", "done": 120, "total": 400}
{"event": "log", "level": "info", "text": "..."}
{"event": "error", "code": "wrong_disc", "text": "..."}
{"event": "result", ...}
{"event": "done", "ok": true}
```

- `stage`: a named step; `index` counts from 1 to `count`. `"skipped": true` is added when the step was done by an earlier run.
- `progress`: of the current stage (or of the whole command when it has no stages); `total` may change from one line to the next
  (each ninja run has its own).
- `log`: `level` is `info`, `warning` or `error`. Lines of a child process that are not shown (cmake's configuration, eerecomp) come
  as `error` lines when it fails.
- `error`: at most one per run, just before `done`. `code` is one of the codes below; `text` is for people.
- `result`: what the command found or made, at most one per run, before `done` (a command that fails early has none).
- `done`: always the last line, exactly once. `ok` is false when there was an error. The exit code is 0 when `ok` is true
  (`play`: the game's exit code).

Error codes: `missing_requirements`, `no_file` (the ISO is not there), `wrong_disc`, `not_set_up`, `not_found` (a mod source or mod),
`mod_exists`, `mod_error`, `download_failed`, `game_failed`, `failed` (a child process or anything unexpected; the text says what), `cancelled`
(stopped by SIGTERM or Ctrl-C), `usage`.

## Results

`doctor`: `ok` false also sends `missing_requirements`. `fix` is `"xcode-select"` (the Command Line Tools: the compiler on macOS),
`"bundled"` (on macOS, something the launcher ships) or null. `hints` (speed settings, Linux only for now) has `what`, `why`, `fix` (a command, in words).

```json
{"event": "result", "ok": false, "items": [{"id": "python", "ok": true, "label": "Python 3.11 or newer", "fix": "bundled"},
  {"id": "compiler", "ok": false, "label": "clang++: compiler (also used while playing)", "fix": "xcode-select"}, ...], "hints": []}
```

Item ids: `python`, `compiler`, `cmake`, `ninja`, `curl`, `unzip`, `numpy`, `pillow`, `sdl2`, `platform`.

`version`: `commit` is null outside a Git checkout; `version` is `git describe --tags --always --dirty`, else the `VERSION` file, else `"dev"`.

```json
{"event": "result", "version": "v1.0.0", "commit": "b08b9bd6155efe9c5d7757090172f61b0428b20e", "python": "3.12.8", "platform": "darwin", "machine": "arm64"}
```

`check-disc ISO`: `progress` lines (bytes hashed, every 2 %), then the result, or `wrong_disc` / `no_file`.

```json
{"event": "result", "disc": "SLES-53797", "name": "PAL (En,Fr,De,Es,It,Nl)", "sha256": "955bdf0f...", "size": 4423680000}
```

`setup ISO`: stages `check_disc`, `extract`, `fetch_wgpu`, `translate`, `compile` (count 5). The disc check and the extraction are
skipped once the disc is taken, the download once wgpu-native is there; translation is skipped (a `log` says so) when nothing changed,
and the compile only compiles what changed. A stopped run can be started again: the disc and wgpu-native are made in a folder beside
the final one and renamed when complete, and the translation's stamp is written last. Ends with the result of `build`.

`build`: stages `translate`, `compile` (count 2), then

```json
{"event": "result", "exe": "/.../build/game/ps2run"}
```

`mods`: every folder of DATA/mods. `enabled` is false for a folder ending in `.off` or a mod turned off in the game's Mods page
(DATA/mods.list, rows `on<TAB>folder<TAB>title`). `errors` and `warnings` are those of that mod; the top-level ones concern no single mod.
`checked_with_disc` is false before setup (then the game files a mod replaces are not checked). An error in an enabled mod
sends `mod_error` after the result (the game does not start with it).

```json
{"event": "result", "mods": [{"folder": "minecraft", "name": "Minecraft", "version": "1.0", "path": "/.../mods/minecraft",
  "enabled": true, "ok": true, "errors": [], "warnings": []}], "errors": [], "warnings": [], "checked_with_disc": true}
```

`mod-add SOURCE`: a folder, a `.zip` (its top, or its one folder, holds `mod.json`), a name of `game/mods.json`, or a Git address.
Errors: `not_found`, `mod_exists`, `mod_error` (a zip without `mod.json`), `download_failed` (git could not fetch it). `setup_script` is the mod's own
`setup.py`, which the player is asked to read and run (a `log` line says how), or null.

```json
{"event": "result", "folder": "minecraft", "path": "/.../mods/minecraft", "setup_script": null}
```

`mod-switch FOLDER on|off`: writes DATA/mods.list (counts from the next start); turning on a `NAME.off` folder renames it to NAME.

```json
{"event": "result", "folder": "minecraft", "enabled": false}
```

`play [options]`: what `tools/restreet_play.py` and the game print comes as `log` lines (stderr as `warning`) and goes to
DATA/logs/last-play.log; `game_log` is the game's own log of this run (DATA/logs/ps2run_DATE_TIME.log) or null. A non-zero exit
also sends `game_failed`, and `./restreet play` exits with the game's code.

```json
{"event": "result", "exit_code": 0, "log": "/.../logs/last-play.log", "game_log": "/.../logs/ps2run_2026-12-06_10-00-00.log"}
```

## The data folder

`RESTREET_DATA` (else `RESTREET_HOME`, else `~/Library/Application Support/ReStreet` on macOS, `~/.local/share/restreet` elsewhere)
holds the disc, card, mods, logs. On macOS `~/.local/share/restreet` is moved to the new place once, when the new one does not exist.
With `RESTREET_DATA` set nothing is written in the source folder (it may be inside a read-only app): the build goes to DATA/build
(`RESTREET_BUILD` overrides it), wgpu-native to DATA/third_party/wgpu-native (`RESTREET_WGPU`; `fetch_wgpu.sh` takes `WGPU_DIR`,
the CMake build `PS2_WGPU_DIR`), a wgpu-native zip saved by hand is looked for in DATA/downloads, and Python writes no `__pycache__`.
