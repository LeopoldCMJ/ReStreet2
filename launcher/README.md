# ReStreet launcher (macOS, Linux, Windows)

A small app over the `restreet` command, for Apple Silicon Macs, 64-bit Linux PCs and 64-bit Windows PCs: a player with their own SLES-53797 disc image can get to a match without opening a terminal.

After the automatic system check, browse for an ISO or paste its path, choose optional mods and press **Start**.
The app calls `setup` once for both verification and installation. It launches the game on success and shows progress while
creating the save card and preparing code. If a mod needs attention after extraction, fix or disable it or choose **Start without mods**.
The last choice applies to one session. Scripts supplied by mods are never run automatically.

```
launcher/
  restreet-tag.txt          the restreet release the app carries (the one place it is pinned)
  package.json              Tauri CLI and Playwright Core (development only)
  ui/                       index.html, style.css, app.js: plain files, no bundler, window.__TAURI__
  src-tauri/
    tauri.conf.json, Cargo.toml, build.rs, capabilities/default.json, icons/ (placeholders)
    src/lib.rs              app setup, command list, stop children on quit
    src/commands.rs         what the page calls (system_check, run_setup, play, add_mod, ...)
    src/protocol.rs         runs restreet, parses its JSON lines, log files, ring buffer, cancel (+ unit tests)
    src/platform/mod.rs     the Host trait: the only interface to the operating system
    src/platform/macos.rs   bundle paths, data folder, xcode-select, Finder, Console, sysctl
    src/platform/linux.rs   ~/.local/share/restreet, RESTREET_TOOLCHAIN=own, xdg-open, AppImage variables
    src/platform/windows.rs %LOCALAPPDATA%\ReStreetData, Explorer, Notepad, taskkill (setup downloads the compiler)
    src/platform/unix.rs    what macOS and Linux share: process groups
    src/settings.rs         <data>/launcher.json: chosen disc, setup done, restreet tag built with
    src/update.rs           GitHub Releases check and version order (+ unit tests)
  scripts/
    fetch_python.sh         python-build-standalone (aarch64-apple-darwin, install_only) + numpy, Pillow, cmake, ninja
    fetch_sdl2.sh           SDL2.framework from the official SDL release .dmg (headers, CMake config, library)
    stage_restreet.sh [TAG] git archive of the pinned restreet tag into resources/restreet
    make_dmg.sh             all of the above, tauri build, resources into the app, ad-hoc signature, DMG
    make_linux.sh           Python + restreet, tauri build: AppImage and .deb (resources in /usr/lib/ReStreet)
    make_windows.sh         Python + restreet, tauri build: per-user NSIS setup .exe (resources beside ReStreet.exe)
  docs/open-anyway.md       the guide in the DMG for Gatekeeper's "Open Anyway" (screenshots: docs/images/)
```

## How it talks to `restreet`

`<python> <restreet source>/restreet <cmd> ... --json`, with `RESTREET_DATA=~/Library/Application Support/ReStreet`,
`PYTHONUNBUFFERED=1`, a PATH starting with the bundled Python's `bin/` (cmake, ninja), and SDL2 variables
(`SDL2_DIR`, `CMAKE_FRAMEWORK_PATH`, `CMAKE_PREFIX_PATH`, `DYLD_FRAMEWORK_PATH`, `RESTREET_SDL2`). One JSON object per
stdout line: `stage`, `progress`, `log`, `error`, `result`, `done`. Unknown events and fields are ignored; lines that
are not JSON objects (and stderr) become log lines. The child runs in its own process group, so Quit stops cmake,
ninja and the rest too; setup is resumable, so Pause then Resume simply runs `setup` again. Once extraction finishes, the ISO can be moved.

Every run is written to `<data>/logs/launcher-<time>-<cmd>.log` (the last 40 are kept); the last 2000 lines across runs
stay in memory for Copy diagnostics.

| Launcher command | `restreet` call | Fields read |
|---|---|---|
| `system_check` | `doctor --json` | `result.items[].{id, ok, label, fix}`; `fix == "xcode-select"` shows an Install button |
| `install_compiler` | none: `xcode-select --install`, then polls `xcode-select -p` + clang | |
| `check_disc` | `check-disc ISO --json` | `progress.{done, total}`, `error.{code, text}`, `done.ok` |
| `run_setup` | `setup ISO --json` | `stage.{name, index, count, skipped?, label?}`, `progress.{done, total}`, `log.text`, `error`, `done.ok` |
| `run_build` | `build --json` | same as setup |
| `play` | `play --json` | exit code / `error.code == "game_failed"`; crash log = `result.game_log`, else `result.log`, else a `.log` path in a line, else the launcher's log |
| `list_mods` | `mods --json` | `result.mods[].{folder, name, path, enabled, errors[]}` |
| `add_mod` | `mod-add SOURCE --json` | `done.ok`, `error.text`, `log.text` |
| `known_mods` | none: reads `game/mods.json` of the bundled source | |
| `toggle_mod` | `mod-switch FOLDER on\|off --json` | `done.ok`, `error.text` |
| `copy_diagnostics` | uses the cached `version --json` | the whole `result` (`version`, `commit`, `python`, `platform`, `machine`) |
| `rebuild_needed` | `.restreet-tag` in the bundle, else `version --json` `version` (or `tag`) | |

## Run it while developing

Needs Rust, Node 18 or newer, the Tauri build dependencies for your platform and the Python dependencies listed in the main README (or bundled resources).

```sh
cd launcher
npm install                          # the Tauri CLI only
npx tauri dev
```

Without the bundled resources, the launcher uses this checkout (`launcher/..`, or `RESTREET_SOURCE=/path/to/ReStreet2`)
and the first Python found among `RESTREET_PYTHON`, `launcher/resources/python`, `<source>/.venv`, Homebrew,
`/usr/bin/python3`. `RESTREET_DATA=/tmp/rs-test npx tauri dev` keeps a test data folder apart from the real one.
To try the bundled Python and SDL2 from `tauri dev`: `sh scripts/fetch_python.sh && sh scripts/fetch_sdl2.sh`.

Unit tests (protocol parser, version order, settings): `cd src-tauri && cargo test`.
From `launcher/`, `npm run check-ui` checks syntax. `npm test` exercises onboarding with a mock Tauri bridge and Chrome (or set `CHROME_BIN` to a Chromium executable).

## Package the current code

The packaging scripts archive a Git commit. Set `RESTREET_TAG=HEAD` to include the latest committed setup and runtime changes.
For uncommitted changes use `npx tauri dev`. Release builds use the version in `restreet-tag.txt` unless overridden.

The test workflow builds the Linux AppImage and Windows installer on each push. Its manual run also builds the Apple Silicon DMG.
Find the packages under **Artifacts** on that run as `ReStreet-linux`, `ReStreet-windows-setup` and `ReStreet-macos`.

## Build the DMG

On an Apple Silicon Mac with Rust (`rustup target add aarch64-apple-darwin`) and Node:

```sh
cd launcher
sh scripts/make_dmg.sh                       # resources, tauri build, ad-hoc sign, dist/ReStreet-<version>-arm64.dmg
RESTREET_TAG=HEAD sh scripts/make_dmg.sh     # bundle the current commit instead of the pinned tag (testing)
```

To release: tag the repository (`vX.Y.Z`), write that tag in `restreet-tag.txt`, set the launcher's version
with `python3 tools/release.py bump launcher X.Y.Z` (all its files at once, docs/versioning.md), build, and attach the `.dmg` to the GitHub release: the
launcher's update check looks for a `.dmg` asset on `releases/latest` and compares its tag with its own version.
Replace the placeholder icons with `npx tauri icon artwork.png` and add the screenshots of `docs/images/README.md`.

## Linux and Windows

| | Linux | Windows |
|---|---|---|
| Data folder | `~/.local/share/restreet` (the same as `./restreet` in a terminal) | `%LOCALAPPDATA%\ReStreetData` (`%LOCALAPPDATA%\ReStreet` holds the installed app) |
| Bundled | Python with numpy, Pillow, cmake, ninja; restreet | the same (cmake.exe and ninja.exe from the wheels' own `data/bin`) |
| Compiler, SDL2, wgpu-native | downloaded by setup into the data folder (`RESTREET_TOOLCHAIN=own`, `tools/toolchain.py`): Zig's clang++ (LLD, libc++, C library headers), libSDL2 of the pysdl2-dll wheel with the SDL release's headers; nothing from the distribution | downloaded by setup into the data folder (llvm-mingw, SDL2, wgpu-native: `tools/toolchain.py`) |
| Show log / my files | file manager over D-Bus (`FileManager1.ShowItems`), else `xdg-open` | Explorer `/select`, Notepad |
| Stop | process group: SIGTERM, then SIGKILL | `taskkill /T /F` on the tree; children get no console window |

Build on each system (`npm install` first; Linux also needs Tauri's packages, see `scripts/make_linux.sh`):

```sh
sh scripts/make_linux.sh       # dist/ReStreet_<version>_amd64.AppImage and .deb
sh scripts/make_windows.sh     # in Git Bash: dist/ReStreet_<version>_x64-setup.exe
```

`RESTREET_LAUNCHER_SELF_CHECK=report.json ./ReStreet` runs without clicks: it writes what the app finds (machine,
bundled Python and restreet, the `version` and `doctor` results) and quits. CI (`.github/workflows/test.yml`,
`launcher-linux`, `launcher-windows`) builds both packages, installs the Windows one silently and runs this check.
The update check picks this system's file from the release: `.dmg`, `.AppImage` (else `.deb`) for the same processor,
`-setup.exe` (else `.msi`).

## Which goal each part covers

The launcher covers these tasks.

| Goal | Where |
|---|---|
| 1. From download to a match without a terminal | `scripts/make_dmg.sh` (Python, numpy, Pillow, cmake, ninja, SDL2 and the restreet release inside the app), `docs/open-anyway.md` |
| 2. System check, each requirement ready or missing | `system_check` (`doctor --json` + Apple Silicon + compiler), check screen |
| 3. Compiler installed from the app | `install_compiler` (`xcode-select --install`, then waits), Install button; no step asks to type a command |
| 4. Choose the disc | `choose_disc` (native picker, `.iso`) or paste a path. `run_setup` verifies the disc and reports `error.text` |
| 5. Setup with stages, progress, quit and resume, log | `run_setup`, `cancel`, `show_log`; setup screen with named stages and a progress bar |
| 6. Play, with a message on a crash | `play`; non-zero exit shows the last lines, Show log, Copy diagnostics |
| 7. Mods: list, on/off, add from folder, .zip or known name | `list_mods`, `toggle_mod` (`mod-switch`), `add_mod`, `known_mods` |
| 8. Updates | `check_update` (GitHub Releases, semver), banner with the download link; `rebuild_needed` + `run_build` after an update |
| 9. Copy diagnostics | `copy_diagnostics`: macOS version, chip, launcher version, restreet version, mods, last 200 log lines (home folder shown as `~`) |
| 10. Apple Silicon only, launcher without game logic, player's files in Application Support | `platform/` (arm64 check, data folder), everything else through `restreet` |
