#!/usr/bin/env python3
"""List and repack EA BIGF/BIG4 archives, replacing entries while preserving layout.

Layout rules observed on the FS2 disc (all BIGF/BIG4 archives checked):
  * header: 4-byte signature, total size (little-endian), entry count and index end
    (big-endian), then entries of (offset, size) big-endian + NUL-terminated name;
  * entries are stored in offset order, each starting on a per-archive power-of-two
    boundary (16..1024); the bytes between entries (and between the index and the
    first entry) are padding, sometimes non-zero, and are copied verbatim.
Repack keeps the header/index bytes, every untouched entry and its padding verbatim.
A replaced entry gets its new size; following offsets shift by the aligned delta.
Entries stay RefPack-compressed when the original was (--compress auto).
"""

import argparse
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import refpack  # noqa: E402
from extract_assets import BigError, parse_index, SIGNATURES, REFPACK_MAGIC  # noqa: E402


def _align_of(offsets):
    for a in (2048, 1024, 512, 256, 128, 64, 32, 16, 8, 4, 2):
        if all(o % a == 0 for o in offsets):
            return a
    return 1


def _up(x, a):
    return (x + a - 1) // a * a


def read_archive(data: bytes):
    if data[:4] not in SIGNATURES:
        raise BigError("missing BIGF/BIG4/BIG3 signature")
    header, entries = parse_index(data[:struct.unpack(">I", data[12:16])[0]], len(data))
    offs = [e["offset"] for e in entries]
    if offs != sorted(offs):
        raise BigError("entries not in offset order")
    for e in entries:
        if e["offset"] + e["size"] > len(data):
            raise BigError(f"entry {e['name']} extends past end of archive")
    return header, entries


def find_entry(entries, name):
    hits = [e for e in entries if e["name"] == name]
    if not hits:
        hits = [e for e in entries if e["name"].lower().replace("\\", "/") == name.lower().replace("\\", "/")]
    if not hits:
        raise KeyError(f"no entry named {name!r}")
    if len(hits) > 1:
        raise KeyError(f"{name!r} is ambiguous ({len(hits)} entries)")
    return hits[0]


def repack(data: bytes, replacements: dict, compress: str = "auto") -> bytes:
    """Return new archive bytes; replacements maps entry name -> new (uncompressed) bytes."""
    # parse_index also reads the preload's 24-bit index. This writer uses 32-bit fields.
    if data[:4] == b"BIG3":
        raise BigError("BIG3 repacking is not supported")
    if compress not in ("auto", "yes", "no"):
        raise ValueError(compress)
    header, entries = read_archive(data)
    index_end = header["index_end"]
    align = _align_of([e["offset"] for e in entries])
    new_payload = {}
    for name, blob in replacements.items():
        ent = find_entry(entries, name)
        was_packed = data[ent["offset"]:ent["offset"] + 2] == REFPACK_MAGIC
        if compress == "yes" or (compress == "auto" and was_packed):
            blob = refpack.encode(blob)
        new_payload[ent["index"]] = blob

    out = bytearray(data[:entries[0]["offset"]] if entries else data)
    new_entries = []
    for i, e in enumerate(entries):
        nxt = entries[i + 1]["offset"] if i + 1 < len(entries) else len(data)
        gap = data[e["offset"] + e["size"]:nxt]
        if i in new_payload:
            body = new_payload[i]
            last = i + 1 == len(entries)
            orig_end = e["offset"] + e["size"]
            if last or len(gap) != _up(orig_end, align) - orig_end:
                pad = len(gap)  # trailing/non-standard padding: keep its length
            else:
                pad = _up(len(out) + len(body), align) - (len(out) + len(body))
            gap = bytes(pad)
        else:
            body = data[e["offset"]:e["offset"] + e["size"]]
        new_entries.append((len(out), len(body)))
        out += body
        out += gap
    # rewrite offsets/sizes in the index
    pos = 16
    for (off, size) in new_entries:
        struct.pack_into(">II", out, pos, off, size)
        pos = out.index(b"\0", pos + 8, index_end) + 1
    if header["declared_size_le"] == len(data):
        struct.pack_into("<I", out, 4, len(out))
    else:
        struct.pack_into("<I", out, 4, (header["declared_size_le"] + len(out) - len(data)) & 0xFFFFFFFF)
    return bytes(out)


def cmd_list(args):
    data = Path(args.big).read_bytes()
    header, entries = read_archive(data)
    print(f"{header['format']} entries={len(entries)} index_end={header['index_end']} "
          f"align={_align_of([e['offset'] for e in entries])} size={len(data)}")
    for e in entries:
        packed = data[e["offset"]:e["offset"] + 2] == REFPACK_MAGIC
        extra = ""
        if packed:
            extra = f" refpack->{int.from_bytes(data[e['offset'] + 2:e['offset'] + 5], 'big')}"
        print(f"{e['index']:5d} {e['offset']:10d} {e['size']:10d} {e['name']}{extra}")
    return 0


def cmd_repack(args):
    data = Path(args.orig).read_bytes()
    repl = {}
    for item in args.replace or []:
        name, sep, path = item.partition("=")
        if not sep:
            raise SystemExit(f"--replace expects inner_path=file, got {item!r}")
        repl[name] = Path(path).read_bytes()
    out = repack(data, repl, args.compress)
    Path(args.out).write_bytes(out)
    print(f"wrote {args.out}: {len(out)} bytes ({len(repl)} replaced, {len(out) - len(data):+d} delta)")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("big")
    p.set_defaults(fn=cmd_list)
    p = sub.add_parser("repack")
    p.add_argument("orig")
    p.add_argument("out")
    p.add_argument("--replace", action="append", metavar="INNER=FILE")
    p.add_argument("--compress", choices=("auto", "yes", "no"), default="auto")
    p.set_defaults(fn=cmd_repack)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
