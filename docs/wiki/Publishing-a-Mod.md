# Publishing a Mod

Any public GitHub repository can publish a mod. The launcher reads the release manifest before downloading the pack.

## 1. Prepare `mod.json`

```json
{
  "id": "example.city",
  "name": "City",
  "priority": 50,
  "version": "1.1.0",
  "sdk": 2,
  "requires": {"engine": ">=0.1.0 <0.2.0", "sdk": ">=0.1.0 <0.2.0"},
  "built_with": {"sdk": "0.1.0"}
}
```

- `id`: lowercase, starts with a letter or digit, at most 63 characters from `a-z 0-9 . _ -`. Avoid Windows device names, trailing dots and the suffix `.off`.
- `version`: three-part SemVer. `sdk` is the mod format (1 or 2).
- `requires`: ranges for the engine and SDK your mod was tested with. Widen them only after testing.
- Optional `dependencies` and `conflicts`: maps from other mod IDs to version ranges.

List what to ship in `distribution.json` (`ready` and/or `source` lists). Review the origin of every file, including embedded textures. Keep disc extractions out.

## 2. Pack

Commit your source, then:

```sh
./restreet sdk pack MOD --release --out dist/city.zip --dry-run   # preview files and digest
./restreet sdk pack MOD --release --out dist/city.zip
(cd dist && sha256sum --check city.zip.sha256)
```

It writes the ZIP, a checksum file and `restreet-mod.json`. It defaults to your repository's HEAD and the tag `v<mod version>` (`--commit` and `--tag` override). Use a separate output folder per release. A text-only `--source --release` works without a disc and installs disabled.

## 3. Release

Upload the ZIP and **restreet-mod.json** as assets of the same GitHub release. Both files must agree on ID, version, format, ranges, dependencies and conflicts. Publish a new tag for any changed archive. Set `manual_setup` to true if the pack ships `setup.py`; it installs disabled and the steps belong in the release notes.

## 4. Check in CI

A reusable workflow checks your repository against a pinned ReStreet release without a disc:

```yaml
jobs:
  check:
    uses: antpln/ReStreet2/.github/workflows/check-mod.yml@v0.1.0
    with:
      runtime: v0.1.0
      source_package: true
```

Use the same ReStreet tag or commit for the workflow and `runtime`. Disc-dependent conversion and gameplay checks stay local.

## Versioning your mod

- Use SemVer. Publish a new tag for every change to the archive.
- Update your `requires` ranges after testing against each new ReStreet release. While ReStreet is 0.x, a minor release can break mods, so ranges like `>=0.1.0 <0.2.0` are normal.
- Changing a mod's ID changes how saves refer to it; keep IDs stable.

## Catalog

Discovery works for any repository without a catalog entry. The Beta 1 catalog is [game/mods.json](https://github.com/antpln/ReStreet2/blob/main/game/mods.json); an entry with a pinned tag and SHA-256 enables `./restreet mod-add NAME`. To be listed, open a pull request that adds an entry (see https://github.com/antpln/ReStreet2/blob/main/docs/mod-releases.md for the format). Mods themselves do not go in the main repository.

Full guide: https://github.com/antpln/ReStreet2/blob/main/docs/sdk/0.1.0.md and https://github.com/antpln/ReStreet2/blob/main/docs/mod-releases.md.
