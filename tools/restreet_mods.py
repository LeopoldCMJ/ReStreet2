#!/usr/bin/env python3
"""Merge validated loose-file mod packs into a ReStreet disc override layer.

Each mods/NAME contains mod.json (name, version, integer priority), files/ (game
paths relative to that root), and optionally textures/ (relative override names).
The output is a copy-on-write manifest layer: base files remain referenced in
place; only mod bytes are copied (pictures: linked where possible) into the new layer.
Names starting with a dot and folders ending in .off are skipped. Guide: docs/modding.md.

  restreet_mods.py MODS --check            say what is wrong with the packs, and what to do about it
  restreet_mods.py MODS --out LAYER        build the merged layer (the launcher does this)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import sys
import tempfile
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import disc_layer, mod_content  # noqa: E402


INDEX = "textures_index.tsv"
OS_FILES = {"thumbs.db", "desktop.ini"}  # left behind by file managers, like names that start with a dot
ARCHIVES = {".zip", ".7z", ".rar", ".gz", ".xz", ".tar"}
EXAMPLES = {"name": "My pack", "version": "1.0"}
TEXTURE_SIZES = {1 << n for n in range(11)}
MAX_PNG_BYTES = 64 << 20  # gpu.cpp: decode_png_rgba_ps2
MAX_PICTURE_PIXELS = (28 - 4) << 20  # gpu.cpp: kDecodedOverrideWords - kTextWords
MAX_REL_BYTES = 700  # gpu.cpp reads 1023 bytes; the pack's folder name comes in front


def safe_rel(value: str) -> bool:
    if not value or "\\" in value or value.startswith("/") or any(ord(c) < 32 or ord(c) == 127 for c in value):
        return False
    p = PurePosixPath(value)
    return all(x not in ("", ".", "..") for x in value.split("/")) and not re.match(r"^[A-Za-z]:", value)


def files_below(tree: Path, problem) -> dict[str, Path]:
    result = {}
    if tree.is_symlink() or (tree.exists() and not tree.is_dir()):
        problem(f"{tree.name} must be a real folder, not a file or symlink")
        return result
    for parent, dirs, names in os.walk(tree, followlinks=False):
        here = Path(parent)
        for name in sorted(dirs):
            if (here / name).is_symlink():
                problem(f"{(here / name).relative_to(tree.parent)}: symlink is not allowed; copy the folder itself into the pack")
        for name in sorted(names):
            q = here / name
            rel = q.relative_to(tree).as_posix()
            if name.startswith(".") or name.casefold() in OS_FILES:
                continue
            if q.is_symlink():
                problem(f"{tree.name}/{rel}: symlink is not allowed; copy the file itself into the pack")
            elif not q.is_file():
                problem(f"{tree.name}/{rel}: not a regular file")
            elif not safe_rel(rel):
                problem(f"{tree.name}/{rel!r}: unsafe file name (no backslashes or control characters)")
            else:
                result[rel] = q
    return result


def picture_problem(path: Path, width: int, height: int) -> str | None:
    """Why the runtime would ignore this picture (decode_png_rgba_ps2 and resolve_tex_override in gpu.cpp), or None."""
    with open(path, "rb") as f:
        head = f.read(33)
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - 12))
        tail = f.read(12)
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR" or len(head) < 33:
        return "is not a PNG picture; export it as PNG (renaming another format is not enough)"
    if tail[4:8] != b"IEND":
        return "is cut short; export or copy it again"
    if size > MAX_PNG_BYTES:
        return f"is {size >> 20} MiB; the limit is {MAX_PNG_BYTES >> 20} MiB"
    w, h, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", head[16:29])
    if depth != 8 or colour not in (0, 2, 3, 4, 6):
        return f"has {depth} bits per channel; export it as 8-bit PNG"
    if interlace:
        return "is interlaced; export it without interlacing"
    if (w, h) not in [(width * k, height * k) for k in (1, 2, 4, 8)]:
        return f"is {w}x{h}; the texture is {width}x{height}, so use that size or exactly 2, 4 or 8 times it"
    if w * h > MAX_PICTURE_PIXELS:
        return f"is {w}x{h}, too large for the texture memory; use a smaller scale"
    return None


def texture_rows(textures: dict[str, Path], problem, warn) -> dict[int, tuple[int, int, str, Path]]:
    """Rows of textures/textures_index.tsv (the format PS2_TEX_DUMP writes): key -> width, height, path, file."""
    rows = {}
    pictures = {r for r in textures if r.lower().endswith(".png")}
    if not textures:
        return rows
    index = textures.get(INDEX)
    if index is None:
        problem(f"textures/ needs {INDEX}; copy it from the texture dump the pictures came from")
        return rows
    try:
        lines = index.read_text(encoding="utf-8-sig").splitlines()
    except UnicodeError:
        problem(f"textures/{INDEX}: not UTF-8 text")
        return rows
    missing = 0
    for n, line in enumerate(lines, 1):
        if not line.strip() or line.startswith("#"):
            continue
        fields = line.split("\t")
        where = f"textures/{INDEX} line {n}"
        try:
            key, width, height, rel = int(fields[0], 16), int(fields[1]), int(fields[2]), fields[5]
        except (ValueError, IndexError):
            problem(f"{where} is malformed: it needs six fields separated by tabs (key, width, height, time, size, picture)")
            continue
        if not safe_rel(rel):
            problem(f"{where}: unsafe picture path {rel!r}; use a path inside textures/ with forward slashes")
            continue
        if not 1 < key < 1 << 64:
            problem(f"{where}: {fields[0]} is not a texture key")
            continue
        if width not in TEXTURE_SIZES or height not in TEXTURE_SIZES:
            problem(f"{where}: {width}x{height} is not a texture size; keep the size from the dump, not the new picture's")
            continue
        if rel not in textures:
            missing += 1  # the dump's whole index is fine; only the pictures the pack has are used
            continue
        pictures.discard(rel)
        if key in rows and rows[key][2] != rel:
            problem(f"{where}: texture {key:016x} already has the picture {rows[key][2]}; keep one")
            continue
        if len(rel.encode()) > MAX_REL_BYTES:
            problem(f"{where}: the picture path is too long")
            continue
        why = picture_problem(textures[rel], width, height)
        if why:
            problem(f"textures/{rel} {why}")
            continue
        rows[key] = (width, height, rel, textures[rel])
    if missing:
        warn(f"textures/{INDEX} lists {missing} picture(s) the pack does not have; those textures stay as they are")
    if pictures:
        some = ", ".join(sorted(pictures)[:3])
        warn(f"{len(pictures)} picture(s) are not listed in {INDEX} and will not be used ({some}{', ...' if len(pictures) > 3 else ''})")
    return rows


def switches(mods: Path, listing: Path) -> set[str]:
    """Folders of the mods that are switched off in the game's Mods page; the list (on, folder, title) is written again for it."""
    off = set()
    if listing.is_file():
        for line in listing.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split("\t")
            if len(parts) == 3 and parts[0] == "0":
                off.add(parts[1])
    rows = []
    for d in sorted(p for p in mods.iterdir() if (p / "mod.json").is_file() and not p.name.startswith(".") and not p.name.casefold().endswith(".off")):
        try:
            title = str(json.loads((d / "mod.json").read_text(encoding="utf-8-sig")).get("name", d.name))
        except (OSError, ValueError, AttributeError):
            title = d.name
        rows.append(f"{0 if d.name in off else 1}\t{d.name}\t" + title.replace("\t", " ").replace("\n", " "))
    listing.write_text("".join(r + "\n" for r in rows), encoding="utf-8")
    return off


def load_packs(mods: Path, rows: dict | None, base: Path | None, skip=frozenset()) -> tuple[list[dict], list[str], list[str]]:
    """Read every pack of a folder (or the one pack the folder is); returns packs, errors and warnings, none of them fatal here."""
    packs, errors, warnings = [], [], []
    if not mods.is_dir():
        return packs, [f"mods folder does not exist: {mods}"], warnings
    entries = [mods] if (mods / "mod.json").exists() else sorted(mods.iterdir(), key=lambda p: p.name)
    for directory in entries:
        label = directory.resolve().name
        problem = lambda text, label=label: errors.append(f"{label}: {text}")
        warn = lambda text, label=label: warnings.append(f"{label}: {text}")
        if label.startswith(".") or label.casefold().endswith(".off") or directory.name.casefold() in OS_FILES or label in skip:
            continue
        if directory.is_symlink():
            problem("symlink is not allowed; copy the pack folder itself")
            continue
        if not directory.is_dir():
            warn("ignored: a pack is a folder" + ("; unpack this archive first" if directory.suffix.lower() in ARCHIVES else ""))
            continue
        before = len(errors)
        manifest = directory / "mod.json"
        meta = {}
        if manifest.is_symlink() or not manifest.is_file():
            inner = [d.name for d in directory.iterdir() if (d / "mod.json").is_file()]
            problem(f"missing mod.json; it is in the folder {inner[0]!r} inside, move that folder up" if inner else "missing mod.json")
        else:
            try:
                meta = json.loads(manifest.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError, json.JSONDecodeError) as e:
                problem(f"mod.json is not valid JSON: {e}")
            else:
                if not isinstance(meta, dict):
                    problem("mod.json must be one {...} object")
                    meta = {}
                for field in ("name", "version"):
                    if not isinstance(meta.get(field), str) or not meta[field].strip():
                        problem(f'mod.json: {field} must be a non-empty string, such as "{field}": "{EXAMPLES[field]}"')
                if type(meta.get("priority")) is not int:
                    problem('mod.json: priority must be an integer without quotes, such as "priority": 50')
        game = files_below(directory / "files", problem)
        textures = files_below(directory / "textures", problem)
        content = None
        if (directory / "content.json").is_symlink():
            problem("content.json: symlink is not allowed")
        elif (directory / "content.json").is_file():
            try:
                content = mod_content.read(directory / "content.json")
            except ValueError as e:
                problem(str(e))
        if not game and not textures and content is None and len(errors) == before:
            problem("pack contains no files; game files go in files/, pictures in textures/, teams and players in content.json")
        seen = {}
        for rel, src in game.items():
            key = rel.casefold()
            if key in seen:
                problem(f"files/{rel} and files/{seen[key]} are the same game file; keep one")
            seen[key] = rel
            if rows is None:
                continue
            if key not in rows:
                problem(f"files/{rel}: game path is absent from base layer manifest; use the same folders and name as on the disc")
                continue
            fields = rows[key][1]
            if Path(fields[5]).is_relative_to(base):
                problem(f"files/{rel} is already edited by the launcher and cannot be replaced whole")
            # The game's own tables hold each file's sector and size, so a file keeps both.
            elif src.stat().st_size > int(fields[3]):
                problem(f"files/{rel} is {src.stat().st_size} bytes, the original's {fields[3]} is the limit")
            elif os.path.isfile(fields[5]):
                with open(src, "rb") as new, open(fields[5], "rb") as old:
                    if new.read(4) != old.read(4):
                        warn(f"files/{rel} does not start like the original; check that it is the same kind of file")
        pictures = texture_rows(textures, problem, warn)
        if textures and not pictures and len(errors) == before:
            problem(f"no picture of textures/ is listed in {INDEX}")
        packs.append({"dir": directory, "folder": label, "name": meta.get("name"), "version": meta.get("version"),
                      "priority": meta.get("priority"), "files": game, "rows": pictures, "content": content, "ok": len(errors) == before})
    good = [p for p in packs if p["ok"]]
    # Equal priority resolves by pack directory name: stable and reproducible.
    good.sort(key=lambda p: (p["priority"], p["folder"]))
    for i, low in enumerate(good):
        for high in good[i + 1:]:
            files = {r.casefold() for r in low["files"]} & {r.casefold() for r in high["files"]}
            keys = low["rows"].keys() & high["rows"].keys()
            if files or keys:
                warnings.append(f"{high['folder']} replaces {len(files)} file(s) and {len(keys)} texture(s) of {low['folder']} (priority "
                                f"{high['priority']} against {low['priority']})")
    return good, errors, warnings


def apply_content(base: Path, packs: list[dict], *, only_stadium=None, warnings=None) -> tuple[disc_layer.Layer | None, list[str], list[str]]:
    """The layer with every pack's teams, players and table edits; its executable edits; what is wrong."""
    if not any(p["content"] for p in packs):
        return None, [], []
    layer, errors = disc_layer.Layer(base), []
    content = mod_content.Content(layer)
    for p in packs:
        if p["content"]:
            try:
                content.apply(p["folder"], p["content"], p["dir"])
            except ValueError as e:
                errors.append(f"{p['folder']}: content.json: {e}")
    if errors:
        return None, [], errors
    try:
        patches = content.finish(only_stadium)
        if warnings is not None:
            warnings.extend(content.warnings)
    except ValueError as e:
        return None, [], [f"content.json: {e}"]
    for p in packs:
        clash = {r.upper() for r in p["files"]} & set(layer.changed)
        if clash:
            errors.append(f"{p['folder']}: files/{sorted(clash)[0]} is edited by a pack's content.json and cannot be replaced whole")
    return layer, patches, errors


def base_rows(base: Path) -> tuple[list[str], dict]:
    manifest_path = base / "disc_manifest.tsv"
    if not manifest_path.is_file():
        raise ValueError(f"base layer has no disc_manifest.tsv: {base}; start the game once first")
    lines = manifest_path.read_text(encoding="utf-8").splitlines()
    rows = {}
    for i, line in enumerate(lines):
        fields = line.split("\t")
        if fields[0] == "FILE":
            if len(fields) != 6:
                raise ValueError(f"invalid FILE row {i + 1} in base manifest")
            rows[fields[4].casefold()] = (i, fields)
    return lines, rows


def check(mods: Path, base: Path | None, *, skip=frozenset()) -> dict:
    """Everything wrong with the packs, without building anything."""
    rows = None
    if base:
        base = base.expanduser().resolve()
        rows = base_rows(base)[1]
    packs, errors, warnings = load_packs(mods.expanduser(), rows, base, skip)
    if base:
        errors += apply_content(base, packs, warnings=warnings)[2]
    return {"packs": [{"folder": p["folder"], "name": p["name"], "version": p["version"], "files": len(p["files"]),
                       "textures": len(p["rows"]),
                       "players": len((p["content"] or {}).get("players", {})), "teams": len((p["content"] or {}).get("teams", {})), "stadiums": len((p["content"] or {}).get("stadiums", {}))} for p in packs], "errors": errors, "warnings": warnings}


class PackErrors(ValueError):
    def __init__(self, errors):
        super().__init__("\n".join(errors))
        self.errors = errors


def build(base: Path, mods: Path, output: Path, skip=frozenset(), *, only_stadium=None) -> dict:
    base = base.resolve(); output = output.expanduser().absolute()
    if output.resolve() == base:
        raise ValueError("output must not be the base layer")
    lines, rows = base_rows(base)
    packs, errors, warnings = load_packs(mods, rows, base, skip)
    if not errors:
        layer, patches, errors = apply_content(base, packs, only_stadium=only_stadium or os.environ.get("RESTREET_ONLY_STADIUM"), warnings=warnings)
    if errors:
        raise PackErrors(errors)
    winners = {}
    texture_winners = {}
    for pack in packs:  # lowest priority first
        for rel, src in pack["files"].items():
            winners[rel.casefold()] = src
        for key, row in pack["rows"].items():
            texture_winners[key] = (pack["folder"], row)

    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.stage-", dir=output.parent))
    try:
        (stage / "textures").mkdir()
        if layer:
            layer.write(stage, output)
            lines = (stage / "disc_manifest.tsv").read_text(encoding="utf-8").splitlines()
        elif (base / "disc_meta.bin").is_file():
            shutil.copyfile(base / "disc_meta.bin", stage / "disc_meta.bin")
        if patches:
            (stage / "layer.patches").write_text("\n".join(patches) + "\n", encoding="ascii")
        for key, src in winners.items():
            idx, base_fields = rows[key]
            target_rel = base_fields[4]
            dest = stage / "files" / PurePosixPath(target_rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
            with open(dest, "r+b") as f:
                f.truncate(int(base_fields[3]))  # zero padding up to the original size
            fields = list(base_fields); fields[5] = str(output / "files" / PurePosixPath(target_rel))
            lines[idx] = "\t".join(fields)
        index = ["# key_hex\twidth\theight\tmtime_ns\tsize_bytes\trel_path"]
        for key, (pack_dir, (width, height, rel, src)) in sorted(texture_winners.items()):
            dest = stage / "textures" / pack_dir / PurePosixPath(rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(src, dest)  # a whole-game pack has thousands of pictures and is merged on every start
            except OSError:
                shutil.copyfile(src, dest)
            # A zero time makes the runtime treat the file as changed, so it is used.
            index.append(f"{key:016x}\t{width}\t{height}\t0\t{dest.stat().st_size}\t{pack_dir}/{rel}")
        if texture_winners:
            (stage / "textures" / INDEX).write_text("\n".join(index) + "\n", encoding="utf-8")
        (stage / "disc_manifest.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        report = {"packs": [{"name": p["name"], "version": p["version"], "priority": p["priority"]} for p in packs],
                  "game_overrides": len(winners), "texture_overrides": len(texture_winners), "warnings": warnings}
        (stage / "mod-layer.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        if output.exists():
            if output.is_symlink() or not output.is_dir():
                raise ValueError(f"output exists and is not a directory: {output}")
            old = output.with_name(output.name + ".old")
            if old.exists():
                shutil.rmtree(old)
            os.replace(output, old)
            try:
                os.replace(stage, output)
            except BaseException:
                os.replace(old, output)
                raise
            shutil.rmtree(old)
        else:
            os.replace(stage, output)
        return report
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mods", type=Path, help="folder containing NAME/mod.json packs (with --check, one pack also works)")
    ap.add_argument("--base-layer", type=Path, help="existing layer directory (default: the launcher's)")
    ap.add_argument("--out", type=Path, help="merged output layer directory")
    ap.add_argument("--check", action="store_true", help="only report what is wrong with the packs, in words")
    args = ap.parse_args(argv)
    if args.base_layer is None:
        import paths  # the data folder, read only when needed: importing it may move the old one
        args.base_layer = paths.HOME / "layers" / "play"
    if bool(args.out) == args.check:
        ap.error("give either --out or --check")
    try:
        if args.check:
            r = check(args.mods, args.base_layer)
            for p in r["packs"]:
                print(f"ok       {p['folder']}: {p['name']} {p['version']}, {p['files']} file(s), {p['textures']} texture(s), "
                      f"{p['players']} player(s), {p['teams']} team(s), {p['stadiums']} stadium(s)")
            for text in r["warnings"]:
                print(f"warning  {text}")
            for text in r["errors"]:
                print(f"error    {text}")
            print(f"{len(r['packs'])} pack(s) ok, {len(r['errors'])} error(s), {len(r['warnings'])} warning(s)")
            return 1 if r["errors"] else 0
        print(json.dumps(build(args.base_layer.expanduser(), args.mods, args.out), sort_keys=True))
        return 0
    except (OSError, ValueError) as e:
        print(f"restreet_mods: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
