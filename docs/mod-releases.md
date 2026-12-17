# Publishing and choosing a mod release

[SDK 0.1.0 release guide](sdk/0.1.0.md) covers exact runtime checks, compatibility reports, packaging and author CI.

Any public GitHub repository can publish a mod. The launcher reads the release manifest before downloading the pack. In **Mods**, open **Choose a GitHub mod release**, enter `owner/repository` or the GitHub URL and select **Find releases**. Prereleases require explicit opt-in. The selector offers compatible versions, including older ones. Other versions appear with reasons. **Versions** on an installed pack opens the same picker for that pack.

To target a different runtime, use the [runtime preview](runtime-releases.md) and check **Compatible versions** beside the affected pack. Choosing another version of one mod leaves the other pins alone. Activation checks the complete enabled selection. If a pack needs a dependency, install and enable that dependency first.

## Author checklist

1. Give the pack a stable lowercase ID. Start with a letter or digit and use at most 63 characters from `a-z`, `0-9`, dot, underscore and hyphen. Avoid Windows device names, trailing dots and the reserved suffix `.off`.
2. Include the following fields in the pack's `mod.json`. Both software ranges follow the [version rules](versioning.md). The integer `sdk` selects the mod format. Optional `built_with.sdk` records the SDK used by the author.
3. Create a ZIP containing the pack at its root or inside one top-level folder. Include only redistributable assets. Test it against a local disc. Compute SHA-256 over the final ZIP bytes.
4. Publish the ZIP and **restreet-mod.json** as two assets of the same GitHub release. Replace the illustrative commit and checksum below. Publish a new tag for any changed archive.

Example `mod.json`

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

Example `restreet-mod.json`

```json
{
  "schema": 1,
  "id": "example.city",
  "version": "1.1.0",
  "tag": "v1.1.0",
  "commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "sdk": 2,
  "requires": {"engine": ">=0.1.0 <0.2.0", "sdk": ">=0.1.0 <0.2.0"},
  "asset": "city.zip",
  "sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "manual_setup": false
}
```

The two files must agree on ID, version, format, ranges and any `dependencies` and `conflicts`. The latter two are optional maps from other mod IDs to SemVer ranges, for example `"dependencies": {"example.base": ">=1.0.0 <2.0.0"}`. The launcher never runs mod setup scripts. Set `manual_setup` to true for packs with `setup.py`. They install disabled. Document the manual steps in the release notes.

## Compatibility and pins

| Result | Evidence |
|---|---|
| Verified | The catalog records a test of this repository, tag and archive digest on this exact runtime commit. |
| Compatible | The declared engine and SDK ranges and mod format match. |
| Locally validated | A legacy pack passed conversion against the local disc. Until checked it is marked legacy. |
| Incompatible | A declaration or conversion check failed. The reason is shown. |

Enabled packs also need distinct IDs, satisfied dependencies and no declared conflicts. Two packs that change the same file, table cell,
memory or stadium place are refused unless the later one lists the other in `overrides` or `dependencies` ([sdk.md, How mods stay apart](sdk.md#how-mods-stay-apart)). Legacy local packs may keep short versions such as `0.1`. If an installed pack contains edits, the launcher refuses replacement. Keep those files as a separate local copy before changing versions.

For a checkout, use the following commands with the selected runtime's source and data folder. The first call returns metadata and warnings. Review the exact version, requirements, manual steps and digest before passing the chosen values to the second call.

```sh
./restreet mod-releases list owner/repository --json
./restreet mod-releases install owner/repository TAG SHA256 --json
```

Add `prereleases` after the repository in a list call to include them. Managed versions use the stable ID as folder name. The receipt is `.restreet-release.json`. The lockfile stores the repository, tag, archive digest and a separate hash of installed content. Importing a lockfile reports missing and mismatched versions and applies switches. It does not download replacements.

## Curated entries

Each runtime includes a snapshot of the [curated catalog](https://github.com/antpln/ReStreet2-Mods) in [game/mods.json](../game/mods.json). Updating the catalog leaves installed versions unchanged. A repository URL opens discovery. Only a pinned object supports `./restreet mod-add NAME`. A curated entry uses the following form, with real values substituted before committing it.

```json
{
  "city": {
    "repo": "owner/repository",
    "tag": "v1.1.0",
    "sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "verified_commits": []
  }
}
```

Add a full runtime commit to `verified_commits` only after a successful test of that archive on that runtime. Discovery works without a catalog entry. Use `python3 -B -m unittest tests.test_mod_releases` to exercise the protocol against a local GitHub fixture.
