#!/usr/bin/env python3
"""Extract every EA BIG archive under an extracted disc directory into a per-entry tree.

Output layout: <out>/<archive stem>/<entry path>, plus <entry path>.dec for RefPack
(0x10 0xFB) entries, and <out>/manifest.json with sizes and SHA-256 digests.
Copyrighted payloads: keep both directories outside version control.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from refpack import decode  # noqa: E402

SIGNATURES = (b"BIGF", b"BIG4", b"BIG3")
REFPACK_MAGIC = b"\x10\xfb"
GIB = 1 << 30
DEFAULT_DISC = Path.home() / ".cache" / "fs2-disc"
DEFAULT_OUT = Path.home() / ".cache" / "fs2-assets"
_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')


class BigError(ValueError):
    pass


def parse_index(blob: bytes, file_size: int):
    """Parse a BIGF/BIG4/BIG3 header and index. blob must hold at least index_end bytes.

    Real disc archives store the total-size field little-endian (checked against the
    BIG4 files on the disc); the entry count and index-end fields are big-endian, as are
    each entry's offset and size (24 bits in BIG3, otherwise 32). Names are
    NUL-terminated and not trusted as paths.
    """
    if len(blob) < 16 or blob[:4] not in SIGNATURES:
        raise BigError("missing BIGF/BIG4/BIG3 signature")
    header = {
        "format": blob[:4].decode("ascii"),
        "declared_size_le": struct.unpack("<I", blob[4:8])[0],
        "entry_count": struct.unpack(">I", blob[8:12])[0],
        "index_end": struct.unpack(">I", blob[12:16])[0],
    }
    index_end = header["index_end"]
    if not 16 <= index_end <= min(file_size, len(blob)):
        raise BigError(f"index_end {index_end} outside header/file bounds")
    entries, pos = [], 16
    width = 3 if blob[:4] == b"BIG3" else 4
    for i in range(header["entry_count"]):
        if pos + 2 * width > index_end:
            raise BigError(f"index truncated at entry {i}")
        offset = int.from_bytes(blob[pos:pos + width], "big")
        size = int.from_bytes(blob[pos + width:pos + 2 * width], "big")
        end = blob.find(b"\0", pos + 2 * width, index_end)
        if end < 0:
            raise BigError(f"unterminated name at entry {i}")
        name = blob[pos + 2 * width:end].decode("latin-1")
        entries.append({"index": i, "name": name, "offset": offset, "size": size})
        pos = end + 1
    return header, entries


def safe_relpath(name: str, index: int) -> str:
    """Turn an archive entry name into a relative POSIX path that cannot escape its folder."""
    parts = [p for p in re.split(r"[\\/]+", name) if p not in ("", ".")]
    parts = ["_" if p == ".." else _BAD_CHARS.sub("_", p).strip() or "_" for p in parts]
    return "/".join(parts) if parts else f"entry_{index:04d}"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_archive(path: Path, disc: Path, out_root: Path) -> dict:
    """Extract one archive; return its manifest record. Entry-level problems are recorded, not raised."""
    file_size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(16)
        if len(head) < 16 or head[:4] not in SIGNATURES:
            raise BigError(f"{path}: missing BIGF/BIG4 signature")
        count = struct.unpack(">I", head[8:12])[0]
        index_end = struct.unpack(">I", head[12:16])[0]
        f.seek(0)
        blob = f.read(min(index_end, file_size))
    header, entries = parse_index(blob, file_size)

    stem = path.stem
    base = out_root / stem
    base.mkdir(parents=True, exist_ok=True)
    used, records = set(), []
    rel_archive = path.relative_to(disc).as_posix()
    with open(path, "rb") as f:
        for ent in entries:
            rel = safe_relpath(ent["name"], ent["index"])
            if rel in used:
                rel = f"{rel}__{ent['index']}"
            used.add(rel)
            rec = {"name": ent["name"], "path": f"{stem}/{rel}", "offset": ent["offset"],
                   "size": ent["size"], "compressed": False, "decompressed_size": None,
                   "decompressed_sha256": None, "error": None}
            if ent["offset"] + ent["size"] > file_size:
                rec["error"] = "entry extends past end of archive"
                records.append(rec)
                continue
            f.seek(ent["offset"])
            data = f.read(ent["size"])
            rec["sha256"] = _sha256(data)
            target = base / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            if data[:2] == REFPACK_MAGIC:
                rec["compressed"] = True
                try:
                    plain = decode(data)
                except ValueError as exc:
                    rec["error"] = f"refpack: {exc}"
                else:
                    dec_rel = f"{rel}.dec"
                    if dec_rel in used:
                        dec_rel = f"{rel}.dec__{ent['index']}"
                    used.add(dec_rel)
                    (base / dec_rel).write_bytes(plain)
                    rec["decompressed_size"] = len(plain)
                    rec["decompressed_sha256"] = _sha256(plain)
                    rec["decompressed_path"] = f"{stem}/{dec_rel}"
            records.append(rec)

    return {"archive": rel_archive, "output": stem, "format": header["format"],
            "file_size": file_size, "declared_size_le": header["declared_size_le"],
            "index_end": index_end, "entry_count": count, "entries": records}


def find_archives(disc: Path):
    return sorted(p for p in disc.rglob("*") if p.is_file() and p.suffix.upper() == ".BIG")


def run(disc: Path, out: Path, min_free_gb: float, log=print) -> dict:
    if not disc.is_dir():
        raise SystemExit(f"disc directory not found: {disc}")
    archives = find_archives(disc)
    if not archives:
        raise SystemExit(f"no *.BIG files under {disc}")
    stems = [a.stem for a in archives]
    dups = sorted({s for s in stems if stems.count(s) > 1})
    if dups:
        raise SystemExit(f"archive stems collide in output tree: {dups}")
    out.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(out).free
    if free < min_free_gb * GIB:
        raise SystemExit(f"only {free / GIB:.1f} GiB free under {out}; need {min_free_gb} GiB")
    started = time.time()
    results = []
    for a in archives:
        t0 = time.time()
        try:
            rec = extract_archive(a, disc, out)
        except BigError as exc:
            results.append({"archive": a.relative_to(disc).as_posix(), "error": str(exc), "entries": []})
            log(f"{a.relative_to(disc).as_posix()}: NOT A BIG ARCHIVE: {exc}")
            continue
        results.append(rec)
        n_c = sum(1 for e in rec["entries"] if e["compressed"])
        log(f"{rec['archive']}: {len(rec['entries'])} entries, {n_c} refpack, {time.time() - t0:.1f}s")
    manifest = {"disc": str(disc), "archives": results}
    tmp = out / "manifest.json.tmp"
    tmp.write_text(json.dumps(manifest, indent=2) + "\n")
    os.replace(tmp, out / "manifest.json")
    manifest["elapsed_s"] = round(time.time() - started, 1)
    return manifest


def summarize(manifest: dict) -> str:
    ents = [e for a in manifest["archives"] for e in a["entries"]]
    comp = [e for e in ents if e["compressed"]]
    errs = [e for e in ents if e["error"]]
    total = sum(e["size"] for e in ents)
    dec_total = sum(e["decompressed_size"] or 0 for e in comp)
    bad_archives = [a for a in manifest["archives"] if a.get("error")]
    lines = [f"archives: {len(manifest['archives'])} (unparsed: {len(bad_archives)})",
             f"entries: {len(ents)}",
             f"refpack (compressed): {len(comp)}",
             f"raw entry bytes: {total}",
             f"decompressed bytes: {dec_total}",
             f"errors: {len(errs)}"]
    for e in errs[:5]:
        lines.append(f"  {e['path']}: {e['error']}")
    if "elapsed_s" in manifest:
        lines.append(f"elapsed: {manifest['elapsed_s']} s")
    return "\n".join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("disc", nargs="?", type=Path, default=DEFAULT_DISC)
    p.add_argument("out", nargs="?", type=Path, default=DEFAULT_OUT)
    p.add_argument("--min-free-gb", type=float, default=8.0,
                   help="abort before writing if the output filesystem has less free space")
    a = p.parse_args(argv)
    manifest = run(a.disc.expanduser(), a.out.expanduser(), a.min_free_gb,
                   log=lambda m: print(m, file=sys.stderr))
    print(summarize(manifest))
    print(f"manifest: {a.out.expanduser() / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
