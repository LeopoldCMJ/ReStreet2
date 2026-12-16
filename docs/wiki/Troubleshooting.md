# Troubleshooting

Run commands from your checkout, or from the launcher's bundled copy. Add `--json` for machine-readable output.

| Problem | Try |
|---|---|
| Something is missing or slow | `./restreet doctor` lists missing tools and settings that slow the game |
| Is my ISO supported? | `./restreet check-disc YOUR_GAME.iso` (only SLES-53797 works) |
| Not sure what state the install is in | `./restreet status` shows what it was built from and what a change needs (a build, a new disc, nothing) |
| Game will not start after an update or a failed build | `./restreet repair` rebuilds what is broken; never touches your card, saves or mods. In the launcher: **Repair active version** |
| A mod breaks the game | `./restreet mods` shows errors. Start without it: `./restreet play --no-mods`, or **Start without mods** in the launcher; or `./restreet mod-switch FOLDER off` |
| Update went wrong | **Roll back** in **Versions** (restores the previous working runtime) |
| Setup interrupted | Reopen the launcher and choose **Resume & play**, or run `./restreet setup YOUR_GAME.iso` again; finished steps are kept |
| Slow on integrated graphics | Use 2x with the GPU renderer; `./restreet bench` compares renderers. On Intel xe laptops, `doctor` warns about the `power_saving` GPU profile |
| Quick save refused | See [[Saves and Quick Saves]] |
| macOS blocks the app | See [[Getting Started]] (Open Anyway) |

## Logs

Logs are in the `logs` folder of the [data folder](Getting-Started#where-your-data-lives): `launcher-<time>-<command>.log` (last 40 kept) and `last-play.log` for the game. In the launcher, **Show log** opens the log of a failed run.

## Reporting a bug

Open an issue at https://github.com/antpln/ReStreet2/issues with:

- In the launcher, **Copy diagnostics** (OS, chip, launcher and restreet versions, mods, last log lines).
- `./restreet version` and `./restreet status`.
- Your configuration: `./restreet lock export report.lock.json` writes the exact runtime and mods of your install. Attach it so others can reproduce your setup (`lock import` turns the same mods on, and tells which are missing).
- What you did, what you saw, which hardware.

Do not attach disc images, extracted textures, save states, or screenshots of extracted art ([LEGAL.md](https://github.com/antpln/ReStreet2/blob/main/LEGAL.md)). Ordinary screenshots of play are fine.
