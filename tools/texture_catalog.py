#!/usr/bin/env python3
"""List the disc's textures with the keys the runtime gives them, so a texture pack can cover screens nobody visited.

  texture_catalog.py DISC_DIR OUT [--match DUMP_DIR] [--no-player-textures]

Walks every file under DISC_DIR (archives in archives, RefPack), decodes SHPS images and writes OUT/textures_index.tsv and
PNGs in the layout of PS2_TEX_DUMP (input of make_hd_pack.py), plus OUT/catalog.tsv (key, size, source). Keys follow gpu.cpp:
bytes_id() of the indices, combined by clut_tex_key() with the palette. Images with a palette below 256 entries get the key
without palette, which the runtime tries second, unless two of them share their indices. Output is copyrighted: keep it outside Git.

Tiled 4-bit images (stadium walls, goals and props: 221 more textures) are read as the GS reads them (gs_swizzle.py).
Also emits player face/hair variants with the game's palette alpha conversion.
Composed/quantized shirts, skin and shoes still need a runtime dump.
FS2_CATALOG_PLAYER_TEXTURES=0 disables the derived variants for comparison.
"""
import argparse, collections, json, os, re, struct, sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gs_swizzle, refpack, ssh_decode  # noqa: E402
from extract_assets import SIGNATURES, parse_index  # noqa: E402

U = np.uint64
M = (1 << 64) - 1


def mix64(a, b):
    with np.errstate(over="ignore"):
        z = a ^ (b + U(0x9E3779B97F4A7C15) + (a << U(6)) + (a >> U(2)))
        z = (z ^ (z >> U(30))) * U(0xBF58476D1CE4E5B9)
        z = (z ^ (z >> U(27))) * U(0x94D049BB133111EB)
        return z ^ (z >> U(31))


def base_keys(rows):
    """bytes_id() of each row of a (count, bytes) uint8 array; trailing bytes are padded with zeros."""
    n, whole = rows.shape[1], rows.shape[1] & ~7
    tail = np.zeros((len(rows), 8), np.uint8)
    tail[:, :n - whole] = rows[:, whole:]
    tail = tail.view("<u8")[:, 0]
    rows = rows[:, :whole]
    words = rows.reshape(len(rows), -1, 8).copy().view("<u8")[:, :, 0]
    h = mix64(np.full(len(rows), 0xB17E5, U), np.full(len(rows), n, U))
    for k in range(words.shape[1]):
        h = mix64(h, words[:, k])
    return mix64(h, tail) | U(1)


def swap(i):  # the palette's storage order (CSM1)
    return i ^ 24 if (i & 24) in (8, 16) else i


def combined_key(base, palette, count=256):
    h = 0xCBF29CE484222325
    entries = struct.unpack(f"<{count}I", palette)
    for k in range(count):
        h = ((h ^ entries[swap(k) if count == 256 else k]) * 0x100000001B3) & M
    return int(mix64(np.array([base], U), np.array([h], U))[0])


def walk(blob, name, depth=0):
    """Yield (name, SHPS bytes) for every package in blob."""
    try:
        if blob[:2] == b"\x10\xfb":
            blob = refpack.decode(blob)
    except Exception:
        return
    if blob[:4] == b"SHPS":
        yield name, blob
    elif blob[:4] in SIGNATURES and depth < 4:
        try:
            _, entries = parse_index(blob, len(blob))
        except Exception:
            return
        for e in entries:
            if e["offset"] < 0 or e["offset"] + e["size"] > len(blob):
                continue
            yield from walk(blob[e["offset"]:e["offset"] + e["size"]], f"{name}/{e['name']}", depth + 1)


def stored(blob, e):
    """Pixel bytes and palette of a 4-bit (1) or untiled 32-bit (5) image. A tiled 4-bit image (flag 0x2000) is in GS memory order and is
    read as the GS reads it (gs_swizzle.unswizzle4), so its texels come in the order the runtime keys them."""
    start, size = e["offset"] + 16, e["width"] * e["height"] // 2 if e["code"] == 1 else e["width"] * e["height"] * 4
    if e["section_size"] < 16 + size or e["width"] & 1:
        raise ValueError("unexpected pixel section size")
    pixels, palette = blob[start:start + size], b""
    if e["code"] == 1 and e["flags"] & 0x2000:
        pixels = gs_swizzle.unswizzle4(pixels, e["width"], e["height"])
    if e["code"] == 1:
        pos = e["offset"] + e["section_size"]
        if pos + 80 > len(blob) or blob[pos] != 0x21:
            raise ValueError("missing palette section")
        palette = blob[pos + 16:pos + 80]
    return pixels, palette


def player_variant(t):
    """Unchanged PAL8 indices, alpha >> 1 in every stored CLUT entry.

    SLES_537.97: head slots use 0x22c008 -> 0x230710 (already PAL8:
    copy), then 0x22bf88 halves palette alpha, including unused entries.
    These are the direct star face/hair paths, not the composited kit paths.
    Prefix the provenance so the remaster's raw model-part filter keeps them.
    """
    if not (re.fullmatch(r"DATA/MODELS\.BIG/star\d{4}\.ssh#(?:face|hair)", t["name"])
            or re.fullmatch(r"DATA/PRELOADZ\.BIG/preload\.big/extr0000\.ssh#extr", t["name"])):
        return None
    if t["code"] != 2 or len(t["palette"]) != 1024:
        return None
    palette = bytearray(t["palette"])
    palette[3::4] = bytes(a >> 1 for a in palette[3::4])
    return dict(t, palette=bytes(palette), name="PLAYER/" + t["name"] + "@alpha-half")


def catalog(disc, *, player_textures=True):
    found, skipped, seen = [], collections.Counter(), set()
    for path in sorted(p for p in Path(disc).rglob("*") if p.is_file()):
        with path.open("rb") as f:
            head = f.read(4)
        if head != b"SHPS" and head not in SIGNATURES and head[:2] != b"\x10\xfb":
            continue
        for name, blob in walk(path.read_bytes(), str(path.relative_to(disc))):
            try:
                entries = ssh_decode.images(blob)
            except ValueError:
                skipped["directory"] += 1
                continue
            for e in entries:
                w, h = e["width"], e["height"]
                plain = not e["flags"] & 0x2000
                if e["code"] not in (1, 2, 0x0E) and not (plain and e["code"] == 5):
                    skipped[f"type {e['code']:#x}"] += 1
                elif not w or not h or w > 1024 or h > 1024 or w * h < 64:
                    skipped["size"] += 1
                else:
                    try:
                        indices, palette = stored(blob, e) if e["code"] in (1, 5) else ssh_decode.indexed8(blob, e)[2:]
                    except ValueError as err:
                        skipped[str(err)] += 1
                        continue
                    ident = (w, h, bytes(indices), palette)
                    if ident in seen:
                        skipped["duplicate"] += 1
                        continue
                    seen.add(ident)
                    found.append(dict(w=w, h=h, indices=bytes(indices), palette=palette, name=f"{name}#{e['name']}", code=e["code"]))
    if player_textures:
        for t in list(found):
            variant = player_variant(t)
            if variant is not None:
                ident = (variant["w"], variant["h"], variant["indices"], variant["palette"])
                if ident not in seen:
                    seen.add(ident)
                    found.append(variant)
    groups = collections.defaultdict(list)
    for t in found:
        groups[len(t["indices"])].append(t)
    for n, ts in groups.items():
        for t, k in zip(ts, base_keys(np.frombuffer(b"".join(t["indices"] for t in ts), np.uint8).reshape(-1, n))):
            t["base"] = int(k)
    shared = collections.Counter((t["base"]) for t in found)
    for t in found:
        t["key"] = t["base"] if t["code"] == 5 else combined_key(t["base"], t["palette"], 16) if t["code"] == 1 else combined_key(t["base"], t["palette"]) if len(t["palette"]) == 1024 else t["base"] if shared[t["base"]] == 1 else None
    return found, skipped


def rgba(t):
    if t["code"] == 5:
        return np.frombuffer(t["indices"], np.uint8).reshape(t["h"], t["w"], 4)
    if t["code"] == 1:
        b = np.frombuffer(t["indices"], np.uint8)
        return np.frombuffer(t["palette"], np.uint8).reshape(16, 4)[np.stack((b & 15, b >> 4), 1).reshape(t["h"], t["w"])]
    pal = np.zeros((256, 4), np.uint8)
    stored = np.frombuffer(t["palette"], np.uint8).reshape(-1, 4)
    for k in range(256):
        if swap(k) < len(stored):
            pal[k] = stored[swap(k)]
    return pal[np.frombuffer(t["indices"], np.uint8)].reshape(t["h"], t["w"], 4)


def main():
    from PIL import Image
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("disc", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--match", type=Path, help="dump directory: report how many of its keys the catalog has")
    ap.add_argument("--skip", default="", help="regular expression: leave out textures whose source matches")
    ap.add_argument("--no-player-textures", action="store_true", default=os.environ.get("FS2_CATALOG_PLAYER_TEXTURES") == "0",
                    help="disable derived player palette variants (also FS2_CATALOG_PLAYER_TEXTURES=0)")
    a = ap.parse_args()
    found, skipped = catalog(a.disc, player_textures=not a.no_player_textures)
    if a.skip:
        found = [t for t in found if not re.search(a.skip, t["name"])]
    a.out.mkdir(parents=True, exist_ok=True)
    keys = {}
    with (a.out / "textures_index.tsv").open("w") as index, (a.out / "catalog.tsv").open("w") as cat:
        index.write("# key_hex\twidth\theight\tmtime_ns\tsize_bytes\trel_path\n")
        for t in found:
            if t["key"] is None or t["key"] in keys:
                skipped["shared indices" if t["key"] is None else "shared key"] += 1
                continue
            keys[t["key"]] = t
            px = rgba(t).copy()
            # a picture of another size sits in a power-of-two texture; the rest repeats the edge, as in the dump
            pw, ph = (max(8, 1 << (n - 1).bit_length()) for n in (t["w"], t["h"]))
            px = np.pad(px, ((0, ph - t["h"]), (0, pw - t["w"]), (0, 0)), mode="edge")
            t["w"], t["h"] = pw, ph
            over = int(px[..., 3].max()) > 128  # brighter than opaque: keep the console's alpha, as the dump does
            if not over:
                px[..., 3] = np.where(px[..., 3] >= 128, 255, px[..., 3].astype(int) * 2)
            name = f"{t['key']:016x}{'-a' if over else ''}.png"
            Image.fromarray(px, "RGBA").save(a.out / name)
            st = (a.out / name).stat()
            index.write(f"{t['key']:016x}\t{t['w']}\t{t['h']}\t{st.st_mtime_ns}\t{st.st_size}\t{name}\n")
            cat.write(f"{t['key']:016x}\t{t['w']}x{t['h']}\t{t['code']:#x}\t{len(t['palette']) // 4}\t{t['name']}\n")
    result = dict(textures=len(keys), skipped=dict(skipped))
    if a.match:
        rows = [l.split("\t") for l in (a.match / "textures_index.tsv").read_text().splitlines() if not l.startswith("#")]
        result["match"] = dict(dump=len(rows), found=sum(int(r[0], 16) in keys for r in rows))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
