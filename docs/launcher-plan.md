# ReStreet Launcher v1 (macOS, Tauri): implementation plan

Source: the "ReStreet Launcher v1 (macOS, Tauri): Goals" doc. "The `restreet` command" is the command-line tool; "the launcher" is the app.

## Work in this branch (`mac`)

### Track A: M1 protocol, in the `restreet` command (`restreet`, `tools/`, `tests/`)
- `--json` on `doctor`, `setup ISO`, `build`, `mods`, `mod-add SOURCE`; new `check-disc ISO --json` and `version --json`.
- One JSON object per line on stdout: `stage`, `progress`, `log`, `error` (with a `code`), `done` (with `ok`). Child process output becomes `log` events.
- `doctor --json` reports each requirement as an item (`id`, `ok`, `label`, `fix`), with a `fix` of `xcode-select` for the compiler on macOS.
- `setup` is resumable: each finished stage is skipped on the next run (disc taken, wgpu fetched, translated, compiled).
- `play` exits with the game's code; on a crash it prints the log path.
- `RESTREET_DATA` sets the data folder (disc, card, mods, build). On macOS the default becomes `~/Library/Application Support/ReStreet`; `~/.local/share/restreet` is moved there once. `RESTREET_HOME` keeps working.
- Nothing is written inside the source tree when `RESTREET_DATA` is set (the source can sit in a read-only app bundle).
- Gate: `tests/test_json_protocol.py` runs each command and checks every line against the event format.

### Track B: M2 to M5, the launcher (`launcher/`)
- Tauri 2 app, plain HTML/CSS/JS front end (no bundler), Rust back end.
- `src-tauri/src/platform/` is the only place that knows about macOS: bundle paths, data folder, `xcode-select` check and install, reveal in Finder, chip and OS version.
- `src-tauri/src/protocol.rs` runs the `restreet` command and turns its lines into events for the screens.
- Screens: system check (goal 2, 3), disc choice (4), setup with stages, progress, quit and resume, Show log (5), Play with crash message (6), installed mods with on/off, add from folder or `.zip` or `game/mods.json` (7), Copy diagnostics (9), update offer from GitHub Releases (8).
- Packaging scripts (M3, M5): fetch a standalone Python with numpy, Pillow, cmake and ninja, copy `libSDL2.dylib`, copy the pinned `restreet` release tag into the bundle, ad-hoc sign, build the DMG with the Open Anyway guide.

## Not verified on this Mac yet
- The launcher needs Rust (`rustup`) and the Tauri CLI to compile; neither is installed here.
- Goals 1, 3, 5 (timing), 8 and 10 need a clean Apple Silicon Mac and a real disc image.
