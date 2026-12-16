# ReStreet 2

ReStreet 2 is a native PC and Mac port of FIFA Street 2, the 2006 PlayStation 2 game. It is built by static recompilation: the game's program is
translated into C++ on your own computer and compiled together with a purpose-built engine, so the game runs as an ordinary desktop application
rather than inside an emulator window.

**You need your own copy of the game.** Nothing from the game is in this repository or in any download we publish. See [LEGAL.md](LEGAL.md).

## Why

- **Preservation.** Old console games are easy to lose. A native port that is built from your own disc keeps this one playable without
  redistributing anything that is not ours to share.
- **Modern systems.** Play on current Windows, Linux and macOS machines, with proper controller support and screens the original never saw.
- **Mods.** Teams, players, stadiums and artwork can be added, shared and mixed, and an SDK is there for people who want to make their own.

## What you can do

- Play locally with up to four players, with a controller each or on the keyboard.
- Render at a higher resolution than the console ever could, with optional picture effects and widescreen.
- Install community mods, switch them on and off, and keep several versions around.
- Make your own mods with the included tools and share them with other players.
- Save and quick-save anywhere, using a virtual memory card that stays on your machine.

## Status

ReStreet 2 is in **public beta**. Local play and mods are supported on Windows, Linux and Apple Silicon Macs. Online play is
**experimental**. Only the original six-language PAL release of the game is supported for now. So far it has been tested on a small number of
machines, so reports from other hardware are very welcome.

## Get started

1. Download the launcher for your system from the [Releases](https://github.com/antpln/ReStreet2/releases) page.
2. Open it and pick the disc image (an ISO) of your own copy of the game.
3. Press Start. The launcher prepares the game once on your computer, then opens it. After that, just press Play.

The full walkthrough, including the one-time macOS security prompt, is on the wiki:
[Getting Started](https://github.com/antpln/ReStreet2/wiki/Getting-Started).

## Learn more

The [wiki](https://github.com/antpln/ReStreet2/wiki) covers everything a player or modder needs:

- [Getting Started](https://github.com/antpln/ReStreet2/wiki/Getting-Started): install, first run, where your files live
- [Installing Mods](https://github.com/antpln/ReStreet2/wiki/Installing-Mods)
- [Making Mods](https://github.com/antpln/ReStreet2/wiki/Making-Mods) and [Publishing a Mod](https://github.com/antpln/ReStreet2/wiki/Publishing-a-Mod)
- [Saves and Quick Saves](https://github.com/antpln/ReStreet2/wiki/Saves-and-Quick-Saves)
- [Versions and Updates](https://github.com/antpln/ReStreet2/wiki/Versions-and-Updates)
- [Compatibility](https://github.com/antpln/ReStreet2/wiki/Compatibility)
- [Troubleshooting](https://github.com/antpln/ReStreet2/wiki/Troubleshooting), including how to report a bug

If you report a problem, please do not attach disc images, extracted game files or save data. They contain the game's own content.

## For developers

The launcher drives a command-line tool, `./restreet`, which you can also use directly from a checkout. The [docs](docs/) folder explains how the
project works, the mod SDK, online play and release handling. To help out, read [CONTRIBUTING.md](CONTRIBUTING.md).

## Legal and licence

This project is not made by, or connected with, EA, FIFA, Sony or Mojang; their names are used only to say what it works with.
It contains no game content and needs no console BIOS. The licence of this repository is in [LICENSE](LICENSE), and the full statement is in
[LEGAL.md](LEGAL.md).
