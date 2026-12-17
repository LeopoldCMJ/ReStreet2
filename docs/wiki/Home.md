# ReStreet 2

ReStreet 2 runs FIFA Street 2 (PlayStation 2, 2006) natively on your computer. It translates the game's program into C++ on your machine, compiles it with the engine in the repository, and plays it with up to four players, 60 Hz, higher resolution, picture effects and mods that add teams, players, stadiums and art.

## You need your own disc

The repository contains no game code, art, sound or data. Setup reads an ISO that **you** made of your own six-language PAL disc (SLES-53797). No other release works yet. Everything derived from the disc stays on your computer. No console BIOS is needed, and nothing in the project breaks copy protection.

Please do not upload disc images, extracted textures, save states, or screenshots of extracted art to issues or pull requests. See [LEGAL.md](https://github.com/antpln/ReStreet2/blob/main/LEGAL.md).

## Beta 1 status

| | Status |
|---|---|
| Windows x64, Linux x64, Apple Silicon macOS | Supported through the launcher |
| Local play (up to four players) | Supported |
| Mods | Supported |
| Online play | **Experimental** |

Tested hardware is still narrow (one Intel laptop for Linux, one Windows 11 PC, one Apple M2). Reports from other machines are welcome. Intel Macs and other discs are not supported.

## Known gaps

Online play between real computers is still lightly tested, as are other disc versions, long career sessions and long sessions on hot laptops. Please report what you find in the issues.

## Pages

- [Getting Started](Getting-Started.md): install, first run, where your files live
- [Versions and Updates](Versions-and-Updates.md): components, channels, update preview, rollback, repair
- [Installing Mods](Installing-Mods.md): add, switch and choose mod versions
- [Making Mods](Making-Mods.md): the SDK
- [Publishing a Mod](Publishing-a-Mod.md): release assets, packing, CI, catalog
- [Saves and Quick Saves](Saves-and-Quick-Saves.md): memory card, quick saves, backups
- [Troubleshooting](Troubleshooting.md): common failures and how to report a bug
- [Compatibility](Compatibility.md): which versions go together

Source and issues: https://github.com/antpln/ReStreet2
