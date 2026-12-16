# ReStreet 2

Play FIFA Street 2 (PlayStation 2, 2006) natively on Linux, Windows and macOS from your own disc, with up to four players, 60 Hz, higher resolution, picture effects, and mods
that add teams, players, stadiums and art.

**You need your own copy of the game.** This repository holds no game code, art, sound or data. The setup reads your disc image, turns the game's program into
C++ on your computer, and compiles it with the engine in this repository. See [LEGAL.md](LEGAL.md).

## Start with the launcher

Open the Linux AppImage, install the Windows x64 setup file, or drag the Apple Silicon Mac app from the DMG into Applications.
On macOS, follow the [first launch guide](launcher/docs/open-anyway.md) and click **Install** if Apple’s Command Line Tools are missing.

1. Choose **Browse** or paste the path to an ISO of your own six-language PAL disc (SLES-53797).
2. Optionally add a mod from a folder, ZIP or the list. Switch off any packs you don’t want.
3. Click **Start**. ReStreet checks the ISO, downloads the build tools it needs and builds the game locally. The game opens automatically.

The first run can take several minutes. During setup, **Pause** saves completed steps. Reopen the launcher and choose **Resume & play**.
Once setup finishes, use **Play**. If a pack fails validation, **Start without mods** skips all packs for one session and keeps your choices.

See [launcher builds and tests](launcher/README.md) for running the app from a checkout or building packages.

## Start from a terminal

1. Make an `.iso` of your own PAL disc (SLES-53797, the six-language one). No other release works yet.
2. Install what the build needs: clang, cmake, ninja, curl, unzip, SDL2 (development files), Python 3.11+ with numpy and Pillow.
   - Arch: `clang cmake ninja curl unzip sdl2-compat python-numpy python-pillow`
   - Debian / Ubuntu: `clang cmake ninja-build curl unzip libsdl2-dev python3-numpy python3-pil`
3. Run:

```sh
./restreet doctor               # says what is missing, and settings that slow the game here
./restreet setup YOUR_GAME.iso  # once; about 10 minutes, 5 GB
./restreet play
```

Your disc, save card, mods and logs live in `~/.local/share/restreet` (macOS: `~/Library/Application Support/ReStreet`, where an older
`~/.local/share/restreet` is moved once; `RESTREET_DATA` picks another folder). Programs such as a launcher use `./restreet ... --json`
([docs/json-protocol.md](docs/json-protocol.md)).

A graphics chip with Vulkan (Metal on a Mac) is required; AVX2 is used where the processor has it. It is tuned for laptops with integrated graphics; it has been tried on one machine
(Intel Core Ultra 7 155H, Arc), so reports from others are welcome.

**macOS.** Tried on an Apple M2 (macOS 26): setup, build, tests and a whole match with `./restreet sdk shot` (Metal), and play with a Switch Pro controller; not yet tried: online, long sessions, Intel Macs.
`xcode-select --install`, then `brew install cmake ninja sdl2 pkg-config python`. Homebrew's Python refuses `pip install` outside a virtual environment, so in this folder:
`python3 -m venv .venv && . .venv/bin/activate && pip install numpy pillow` (activate it again in each new terminal), then the same three commands.
The whole game, engine and translated game code, compiles for 64-bit ARM; Apple Silicon uses the plain C++ paths where Intel processors use SSE and AVX2,
so it may be slower than its CPU suggests. Reports from a Mac are welcome. The CI's macOS job (run by hand) builds the engine and runs its tests on Apple Silicon.

**Windows (tried on one PC: Windows 11, Intel, x86_64).** Install Python 3.11+ and Git for Windows, then in PowerShell:
`py -m pip install --user cmake ninja numpy pillow`, then `python restreet setup YOUR_GAME.iso` and `python restreet play`. Setup downloads the compiler
([llvm-mingw](https://github.com/mstorsjo/llvm-mingw)), SDL2 and wgpu-native into `engine/third_party` and checks each against a pinned SHA-256
(`tools/toolchain.py`). Your files live in `%LOCALAPPDATA%\ReStreetData`. Online play and `./restreet tune` are untried on Windows.

`./restreet bench` measures a match with both renderers (classic and GPU; **Options > Graphics > Renderer** picks one). On Intel laptops
with the xe driver, a GPU power profile of `power_saving` keeps the graphics clock low; `./restreet doctor` says so and gives the command.

For an integrated GPU, start at **2×** with the **GPU** renderer. HD texture packs work independently of the resolution.
To test 3× with an installed pack and **Upscaled detail** off, run

```sh
./restreet bench --renderers gpu --scale 3 --env PS2_GPU_HW_FINE=5 \
  --textures "$HOME/.local/share/restreet/layers/modded/textures"
```

Omit `--textures` for the base game. Compare **present p99 ms** across runs to see how evenly the renderer hands frames to
the driver. A 60 FPS frame takes 16.7 ms. These timings do not measure display refresh or controller latency.

## In the game

- Controllers: Pick Sides and Options show a **Controllers** prompt. Every controller is named and every player takes one; four can play.
- Graphics: **Options > Graphics** has resolution, picture, full screen, effects and screen shape. **Screen: Auto** (the default) follows the game's own **Options > Audio/Video > Widescreen**: 16:9 fills a wide screen while it is on (the first start turns it on), 4:3 while it is off. Select + Start (or F1) pauses with the same pages and quick saves.
- Keyboard: the keys are in `~/.local/share/restreet/keys.ini`, changeable in the pause menu.
- Start: the EA BIG logo and the intro film are skipped, so the game opens at its title about a minute sooner; `./restreet play --intro` plays them.
- Saves and loading: while the game uses the memory card, and while it shows its loading card before a match, it runs at full speed: a "Save Game" screen takes about 1.5 s instead of 7, a match load about half as long (the game itself is the same; `PS2_CARD_FAST=0` and `PS2_LOAD_FAST=0` turn them off).
- F10 (or **Options > Graphics > Frame rate**) shows frames a second, resolution and renderer in a corner, and online the round trip and input delay; it stays on across starts.

## Online

In the pause menu, **Online**: host a lobby and share its code, or join with a friend's code; the host starts, and the lobby stays
together from match to match. No server: the code is the host's address, and the launcher asks the host's router to open the port
(UPnP). Two to four computers, up to four players; the same disc and game mods are needed. See [docs/online.md](docs/online.md).

## Mods

```sh
./restreet mod-add minecraft                              # a known mod, a Git address, or a folder
./restreet mods                                           # check
./restreet sdk new model my-team                          # make one: docs/sdk.md
```

## Where things are

| | |
|---|---|
| `restreet` | the command: setup, build, play, mods, sdk |
| `engine/` | the PS2 runtime, recompiler and window (modified MIT code, [ORIGIN.md](engine/ORIGIN.md)) |
| `game/` | what is particular to this game: code changes, hooks |
| `tools/` | disc, menu, mod and SDK tools |
| `docs/` | [SDK](docs/sdk.md), [mods](docs/installing-mods.md), [how it works](docs/how-it-works.md), [online](docs/online.md), [JSON lines](docs/json-protocol.md) |
| `CONTRIBUTING.md` | how to change things, and the rules (for people and coding agents) |

Known gaps: online play between real computers is untested, other discs and systems, career mode beyond short tests, long sessions on hot laptops. See the issues.
