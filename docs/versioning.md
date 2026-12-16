# Versions, tags and releases

Every part of ReStreet has its own number, all kept in one file, `versions.json` at the top of the repository.
`./restreet version` shows them (`--json`: `components`, `formats`, `protocol`, docs/json-protocol.md); `tools/release.py` changes them.

```json
{"schema": 1,
 "components": {"runtime": "0.1.0", "launcher": "0.1.0", "engine": "0.1.0", "game": "0.1.0", "sdk": "0.1.0"},
 "formats": {"mod": 2, "launcher_protocol": 1, "online_protocol": 3, "save_state": 12}}
```

`schema` is the layout of the file itself.

## Components

Semantic versions (MAJOR.MINOR.PATCH, semver.org 2.0; pre-releases like `0.2.0-beta.1`).

| Component | What it covers |
|---|---|
| `runtime` | a ReStreet release as players install it: the `restreet` command, engine, game integration and SDK together. Its tag is `vX.Y.Z` |
| `launcher` | the app in `launcher/`; released on its own (`launcher-vX.Y.Z`) and may run an older or newer runtime |
| `engine` | `engine/`: recompiler, runtime, renderers, window |
| `game` | `game/` and the translation tools: code edits, hooks, what makes this game run |
| `sdk` | the mod tools (`restreet sdk`, `tools/sdk*.py`, converters). Every runtime release ships exactly one SDK |

- **patch** (0.1.0 → 0.1.1): fixes. Saves, mods and online games keep working with the previous patch.
- **minor** (0.1.1 → 0.2.0): new features. While the major number is 0, a minor release may also change behaviour mods rely on; say so in the release notes.
- **major** (0.x → 1.0.0): reserved for the first stable release, then for breaking changes.

A component changes when its own files changed since its last release; `runtime` changes with every runtime release, since it names the set.
Release candidates are pre-releases of the next number (`0.2.0-rc.1`), never of the current one.

## Formats

Whole numbers, raised by one only when a contract between two programs changes, never for a release on its own:

| Format | Raise it when | Kept in |
|---|---|---|
| `mod` | `mod.json` or `content.json` change so that older tools misread new mods | `tools/mod_content.py` `SDK_VERSION` |
| `launcher_protocol` | a JSON-lines change the launcher cannot ignore (fields are only ever added; docs/json-protocol.md) | `versions.json` |
| `online_protocol` | what two players' computers say to each other changes | `tools/restreet_online.py` `PROTOCOL` |
| `save_state` | the quick-save layout changes | `engine/runtime/src/system.cpp` `kStateVersion` |

### Quick saves (`save_state`)

A quick save from format 12 on records what it was made with, right after its version: the `engine` and `game` versions, the id of
the mod set and a label naming the mods. `tools/restreet_play.py` hands the engine these in `PS2_STATE_IDENTITY`
(`engine=0.1.0;game=0.1.0;mods=<id>;label=<names>`, label last); the mod-set id is the sha256 of the enabled packs' folders, versions
and content, pictures under `textures/` left out, or `none` (`tools/snapshot_identity.py`).

| Loading a quick save | |
|---|---|
| format 4 to 11 | loads as before: it records nothing to check |
| 12, other `game` | refused: "this quick save was made with game integration X, this is Y" |
| 12, other mod set | refused: "this quick save was made with other mods: A 1.0 (now: B 2.0)" |
| 12, other `engine` only | loads; the log notes it (the format is the contract) |
| a run without `PS2_STATE_IDENTITY` | loads; nothing is compared (a field one side does not know is never compared) |

A refused load changes nothing: the game goes on, the quick menu shows the reason (also in the log). Until format 11 a state made
without a multitap was written as 10, which older engines could still read; every state is written as 12 now, with the pads of
players 3 and 4. `engine/tests/state_identity.cpp` (`ps2stateidtest`) checks all of this.

The constants stay where the code needs them (the engine's at compile time); `tests/test_versions.py` fails when one disagrees
with `versions.json`, so change both in the same commit.

## Tags and builds

| Tag | Meaning |
|---|---|
| `vX.Y.Z` | a runtime release; `versions.json` `runtime` is X.Y.Z at that commit |
| `vX.Y.Z-beta.N` | a pre-release of it |
| `launcher-vX.Y.Z` | a launcher release; `launcher` is X.Y.Z |
| `main@<commit>` | a development build: exactly that commit of `main`, no tag. `restreet version` reports `git describe` (`v0.1.0-12-gabc1234`) |

Release CI runs `python3 tools/release.py check-tag "$TAG"` first and stops when the tag and `versions.json` disagree.

## Making a release

```sh
python3 tools/release.py show                       # what versions.json says
python3 tools/release.py bump runtime 0.2.0         # also bump engine, game, sdk if they changed
python3 tools/release.py bump launcher 0.2.0        # versions.json, package.json, Cargo.toml, tauri.conf.json, Cargo.lock
python3 tools/release.py check                      # the launcher's files agree with versions.json
python3 tools/release.py check-tag v0.2.0
```

`bump` refuses a lower version unless `--force` is given, and refuses anything that is not a strict version (`0.2`, `v0.2.0`).
It changes only the number in each file. Commit, then tag (the owner pushes tags).

Version comparisons and ranges (`>=0.1.0 <0.3.0`, `=1.2.3`, `*`) use `tools/semver.py`, and `launcher/src-tauri/src/semver.rs`
in the launcher; `tests/data/semver_vectors.json` holds the cases both must agree on. A pre-release only matches a range that names a
pre-release of the same version. Older mods with versions like `0.1` are read leniently (`semver.legacy`) and stay loadable.
