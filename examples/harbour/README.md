# Harbour

An example ReStreet 2 team with five original player records and a generated flag. The team references the player's own local game templates. It contains no extracted game files. You can copy these example files into a separate mod repository, adapt them and redistribute your own version.

## Playing

Install the ready ZIP using the launcher. For a source ZIP, read `setup.py`, install Pillow and run `python3 setup.py` from the extracted folder to create `flag.png`. Then enable the mod. The launcher leaves source releases disabled until setup is complete.

## Checking and releasing

Run these commands from a ReStreet checkout with the SDK version named in `mod.json`. Set `pack` to this folder if you copied it to your own repository.

```sh
pack=examples/harbour
./restreet sdk compatibility "$pack" --json
./restreet sdk check "$pack" --strict --json
./restreet sdk pack "$pack" --release --out dist/harbour.zip
```

Check and ready packaging require a local ReStreet setup. The generator and the included flag should produce identical pixels. A source build needs no disc. Use `--source --release --out dist-source/harbour-source.zip` for that alternative. Each release has its own output folder and GitHub tag. Commit your changes before creating a release so its source SHA refers to the right files.

The sample workflow is for a standalone repository. Replace both example tag references with the published ReStreet tag you support when it is available.
