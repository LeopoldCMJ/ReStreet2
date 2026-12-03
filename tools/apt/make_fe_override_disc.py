#!/usr/bin/env python3
"""Build a folder disc whose FE.VIV carries APT screens rebuilt by the community converter.

Test tool for "does the game accept rebuilt APT files". Rebuilt screen packages are
appended to the end of FE.VIV (64-byte aligned) and the BIG index is repointed to them.
The grown FE.VIV is relocated into the largest unused region inside the disc; the
disc_manifest.tsv FILE line and the ISO9660 directory record in disc_meta.bin are patched. Every other file is a hard link to the original folder,
which must come from `ps2_disc_toolkit extract`.

  make_fe_override_disc.py ORIG_DIR OUT_DIR [--screens all-lossless | none | NAME.big ...] [--edit-xml NAME=SCRIPT]

Prints one JSON line: rebuilt screens, skipped screens, new FE.VIV size/sector, hashes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import refpack  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from paths import APTCONVERT as TOOL  # noqa: E402
SECTOR = 2048
# Screens whose apt->xml->apt->xml round trip is not identical (tools/apt/roundtrip_apt.py, 2026-12-01).
KNOWN_LOSSY = {"f_CP_i_0100", "f_LOADING_i_0004", "f_LOADING_i_0011", "f_LOADING_i_0014", "f_OPTIONS_i_0600",
               "f_RTS_i_EventSelect", "f_INGAME_i_JuggleScores"}


def read_big(b: bytes):
    count = struct.unpack(">I", b[8:12])[0]
    q, rows = 16, []
    for _ in range(count):
        off, size = struct.unpack(">II", b[q:q + 8])
        end = b.index(b"\0", q + 8)
        rows.append({"name": b[q + 8:end].decode(), "off": off, "size": size, "entry": q})
        q = end + 1
    return rows


def pack_big(template: bytes, members: list[tuple[str, bytes]]) -> bytes:
    """Repack an inner BIGF keeping the template's header layout and member order."""
    rows = read_big(template)
    assert [r["name"] for r in rows] == [n for n, _ in members]
    head = rows[0]["off"] if rows else 16
    out = bytearray(template[:head])
    for (name, data), r in zip(members, rows):
        while len(out) % 128:  # original packages align every member to 128 bytes (PS2 DMA)
            out.append(0)
        struct.pack_into(">II", out, r["entry"], len(out), len(data))
        out += data
    total = len(out)
    if template[4:8] == struct.pack("<I", len(template)):
        out[4:8] = struct.pack("<I", total)
    elif template[4:8] == struct.pack(">I", len(template)):
        out[4:8] = struct.pack(">I", total)
    return bytes(out)


def convert(path: Path, cwd: Path):
    subprocess.run([str(TOOL), path.name], cwd=cwd, capture_output=True, timeout=120, check=False)


def rebuild_screen(packed: bytes, stem: str, edit: str | None, work: Path, art=None) -> bytes:
    """`art`: a function (ssh bytes, stem) -> ssh bytes of the same length. Without `edit` the movie itself then stays as it is."""
    inner = refpack.decode(packed) if packed[:2] == b"\x10\xfb" else packed
    rows = read_big(inner)
    members = [(r["name"], inner[r["off"]:r["off"] + r["size"]]) for r in rows]
    if art:
        members = [(n, art(d, stem) if n == f"{stem}.ssh" else d) for n, d in members]
        if not edit:
            return refpack.encode(pack_big(inner, members))
    m = dict(members)
    a, b = work / "a", work / "b"
    a.mkdir(); b.mkdir()
    (a / f"{stem}.apt").write_bytes(m[f"{stem}.apt"])
    (a / f"{stem}.const").write_bytes(m[f"{stem}.const"])
    convert(a / f"{stem}.apt", a)
    xml = a / f"{stem}.xml"
    if not xml.exists():
        raise RuntimeError(f"{stem}: decompile failed")
    shutil.copy(xml, b)
    if edit:
        subprocess.run([sys.executable, edit, str(b / f"{stem}.xml")], check=True)
    convert(b / f"{stem}.xml", b)
    new = [(n, (b / n).read_bytes() if n in (f"{stem}.apt", f"{stem}.const") else d) for n, d in members]
    big = pack_big(inner, new)
    return refpack.encode(big)


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


# The game finds FE.VIV through its own table in SLES_537.97 .data (sector at 0x47cd60, size at 0x47cd64), not
# through the ISO directory, and finds screens through FE.BH: VivF header, then per member big-endian
# (offset, stored size, unpacked size, name hash), then FE.VIV's total size (big-endian) at the end.
FE_TABLE_SIZE_ADDR = 0x47CD64


def in_place(a, orig, out, manifest, fe_line, local, start, size, fe, rows, rebuilt, skipped):
    nxt = min(int(l.split("\t")[2]) for l in manifest
              if l.startswith("FILE") and int(l.split("\t")[2]) > start)
    room = (nxt - start) * SECTOR
    if len(fe) > room:
        raise SystemExit(f"FE.VIV grows to {len(fe)} bytes; only {room} fit before the next file at sector {nxt}")
    bh_rel = local[:-4] + ".BH"
    bh = bytearray((orig / bh_rel).read_bytes())
    count = struct.unpack(">I", bh[8:12])[0]
    orig_fe = (orig / local).read_bytes()
    orig_rows = {r["name"]: r for r in read_big(orig_fe)}
    new_rows = {r["name"]: r for r in read_big(bytes(fe))}
    for name in rebuilt:
        o, n = orig_rows[name], new_rows[name]
        i = next(k for k in range(count) if struct.unpack_from(">I", bh, 16 + 16 * k)[0] == o["off"])
        packed = bytes(fe[n["off"]:n["off"] + n["size"]])
        unpacked = len(refpack.decode(packed)) if packed[:2] == b"\x10\xfb" else len(packed)
        struct.pack_into(">III", bh, 16 + 16 * i, n["off"], n["size"], unpacked)
    tail = bytes(bh).rfind(struct.pack(">I", size))
    assert tail >= 16 + 16 * count
    struct.pack_into(">I", bh, tail, len(fe))
    shutil.copytree(orig, out, copy_function=os.link)
    for rel in (local, bh_rel, "disc_manifest.tsv", "disc_meta.bin"):
        (out / rel).unlink()
    (out / local).write_bytes(fe)
    (out / bh_rel).write_bytes(bh)
    meta = bytearray((orig / "disc_meta.bin").read_bytes())
    rec = meta.find(b"FE.VIV;1") - 33
    assert struct.unpack_from("<I", meta, rec + 2)[0] == start and struct.unpack_from("<I", meta, rec + 10)[0] == size
    struct.pack_into("<I", meta, rec + 10, len(fe)); struct.pack_into(">I", meta, rec + 14, len(fe))
    (out / "disc_meta.bin").write_bytes(meta)
    lines = list(manifest)
    p = lines[fe_line].split("\t"); p[3] = str(len(fe)); lines[fe_line] = "\t".join(p)
    (out / "disc_manifest.tsv").write_text("\n".join(lines) + "\n")
    (out / "fe-table.patches").write_text(f"0 {FE_TABLE_SIZE_ADDR:x} 4 {len(fe):x}\n")  # no-op when the size is unchanged
    print(json.dumps({"mode": "in-place", "rebuilt": rebuilt, "skipped": skipped, "fe_viv_bytes": len(fe),
                      "room_bytes": room, "fe_viv_sector": start,
                      "hashes": {rel: sha(out / rel) for rel in (local, bh_rel, "disc_manifest.tsv", "disc_meta.bin",
                                                                 "fe-table.patches")}}))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("orig"); ap.add_argument("out")
    ap.add_argument("--screens", nargs="+", default=["all-lossless"])
    ap.add_argument("--in-place", action="store_true",
                    help="keep FE.VIV at its sector: append rebuilt screens into the free sectors before the next file, "
                         "update FE.BH (the index the game uses) and write OUT/fe-table.patches for the game's size field")
    ap.add_argument("--donor", nargs="+", help="with --in-place: write rebuilt screens into this screen's slot instead of appending "
                    "(FE.VIV keeps its size and sector; the donor screen becomes unusable, so pick one off the tested route)")
    ap.add_argument("--edit-xml", action="append", default=[], help="STEM=script.py run on that screen's XML before rebuild")
    a = ap.parse_args(argv)
    orig, out = Path(a.orig).resolve(), Path(a.out).resolve()
    if out.exists():
        raise SystemExit(f"output exists: {out}")
    edits = dict(e.split("=", 1) for e in a.edit_xml)
    manifest = (orig / "disc_manifest.tsv").read_text().splitlines()
    fe_line = next(i for i, l in enumerate(manifest) if l.startswith("FILE") and l.split("\t")[4] == "DATA/APTANIMS/FE.VIV")
    _, layer, start, size, iso_path, local = manifest[fe_line].split("\t")
    start, size = int(start), int(size)
    fe = bytearray((orig / local).read_bytes())
    assert len(fe) == size
    rows = read_big(bytes(fe))
    names = [r["name"] for r in rows]
    if a.screens == ["none"]:
        targets = []  # control: relocation and metadata patching only
    elif a.screens == ["all-lossless"]:
        targets = [n for n in names if n.startswith("f_") and n[:-4] not in KNOWN_LOSSY and "_i_" in n]
    else:
        targets = a.screens
    rebuilt, skipped = [], []
    donor = None
    if a.donor:
        if not a.in_place:
            raise SystemExit("--donor needs --in-place")
        donor = sorted([[d["off"], d["off"] + d["size"]] for d in rows if d["name"] in a.donor],
                       key=lambda x: x[0] - x[1])  # free slots, largest first: [next free byte, end]
        if len(donor) != len(a.donor):
            raise SystemExit("unknown donor screen")
    with tempfile.TemporaryDirectory() as td:
        for n in targets:
            r = next(x for x in rows if x["name"] == n)
            stem = n[:-4]
            work = Path(td, stem); work.mkdir()
            try:
                packed = rebuild_screen(bytes(fe[r["off"]:r["off"] + r["size"]]), stem, edits.get(stem), work)
            except (RuntimeError, KeyError, AssertionError) as e:
                skipped.append(f"{n}: {e}")
                continue
            if donor is not None:
                slot = next((d for d in donor if (d[0] + 63) // 64 * 64 + len(packed) <= d[1]), None)
                if slot is None:
                    skipped.append(f"{n}: does not fit in donor slots")
                    continue
                at = (slot[0] + 63) // 64 * 64
                fe[at:at + len(packed)] = packed
                slot[0] = at + len(packed)
                struct.pack_into(">II", fe, r["entry"], at, len(packed))
                rebuilt.append(n)
                continue
            while len(fe) % 64:
                fe.append(0)
            struct.pack_into(">II", fe, r["entry"], len(fe), len(packed))
            fe += packed
            rebuilt.append(n)
    if fe[4:8] == struct.pack("<I", size):
        fe[4:8] = struct.pack("<I", len(fe))
    if a.in_place:
        return in_place(a, orig, out, manifest, fe_line, local, start, size, fe, rows, rebuilt, skipped)
    # Hard-link the original folder, then replace the three changed files with real copies.
    shutil.copytree(orig, out, copy_function=os.link)
    for rel in (local, "disc_manifest.tsv", "disc_meta.bin"):
        (out / rel).unlink()
    (out / local).write_bytes(fe)
    total = next(int(l.split("\t")[1]) for l in manifest if l.startswith("TOTAL_SECTORS"))
    # Place the grown FE.VIV in the largest unused region inside the disc. Appending past the end failed:
    # the disc then exceeds single-layer DVD capacity (2,295,104 sectors) and the game stalls at boot.
    used = []
    for l in manifest:
        p = l.split("\t")
        if p[0] == "FILE" and l is not manifest[fe_line]:
            used.append((int(p[2]), int(p[2]) + (int(p[3]) + SECTOR - 1) // SECTOR))
        elif p[0] == "META":
            used.append((int(p[1]), int(p[1]) + int(p[2])))
    used.sort()
    need = (len(fe) + SECTOR - 1) // SECTOR
    best = None
    for (s0, e0), (s1, _) in zip(used, used[1:] + [(total, total)]):
        if s1 - e0 >= need + 32 and (best is None or s1 - e0 > best[1]):
            best = (e0 + 16, s1 - e0)
    if best is None:
        raise SystemExit("no free region inside the disc is large enough for FE.VIV")
    new_start, new_total = best[0], total
    meta = bytearray((orig / "disc_meta.bin").read_bytes())
    # ISO9660 directory record: extent LE/BE at +2/+6, size LE/BE at +10/+14, name at +33.
    pos = meta.find(b"FE.VIV;1")
    rec = pos - 33
    assert pos > 0 and struct.unpack_from("<I", meta, rec + 2)[0] == start and struct.unpack_from("<I", meta, rec + 10)[0] == size
    struct.pack_into("<I", meta, rec + 2, new_start); struct.pack_into(">I", meta, rec + 6, new_start)
    struct.pack_into("<I", meta, rec + 10, len(fe)); struct.pack_into(">I", meta, rec + 14, len(fe))
    # PVD (sector 16) is at meta offset given by the META line for sector 16; volume space size at +80 LE / +84 BE.
    pvd = next(int(l.split("\t")[3]) for l in manifest if l.startswith("META") and l.split("\t")[1] == "16")
    assert meta[pvd + 1:pvd + 6] == b"CD001" and struct.unpack_from("<I", meta, pvd + 80)[0] == total
    (out / "disc_meta.bin").write_bytes(meta)
    lines = []
    for l in manifest:
        if l.startswith("TOTAL_SECTORS"):
            p = l.split("\t"); p[1] = str(new_total); l = "\t".join(p)
        lines.append(l)
    lines[fe_line] = "\t".join(["FILE", layer, str(new_start), str(len(fe)), iso_path, local])
    (out / "disc_manifest.tsv").write_text("\n".join(lines) + "\n")
    print(json.dumps({"rebuilt": len(rebuilt), "skipped": skipped, "fe_viv_bytes": len(fe), "fe_viv_sector": new_start,
                      "total_sectors": new_total, "fe_viv_sha256": sha(out / local),
                      "manifest_sha256": sha(out / "disc_manifest.tsv"), "screens": rebuilt}))


if __name__ == "__main__":
    main()
