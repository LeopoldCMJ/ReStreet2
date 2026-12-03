#!/usr/bin/env python3
"""Decode and re-encode EA "xdb*.adf" tables (FIFA Street 2, DB/ directory).

Layout of the decompressed table image (all little endian), derived from the
files themselves (see docs/experiments/asset-formats.md, "xdb table decoding"):

  u32 nfields, u32 nrecords, u32 a, u32 b, u32 c, u32 0, u32 w6   (28 bytes)
  2 bits per column, in whole words (the 7th word above is the first of them)
  nrecords * nfields u16 values   (row-major), zeros up to a multiple of 4; they end at offset a
  [a, c)  opaque side sections (index/hash data, preserved verbatim)
  [c, end) string pool: NUL separated, Latin-1; string columns hold byte
           offsets into it.

Raw ``.adf`` files on disc are RefPack (0x10FB) streams of this image.
Stdlib only.
"""

import argparse
import csv
import glob
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import refpack  # noqa: E402

BASE_HDR = 28

# name, type ('u16' or 'str'), confidence. Unlisted fields are f<N>, u16.
SCHEMAS = {
    "xdbplayerstat": [
        ("player_id", "u16", "high"), ("last_name", "str", "high"),
        ("first_name", "str", "high"), ("team_key", "u16", "high"),
        ("jersey_number", "u16", "medium"), ("f5", "u16", "low"),
        ("position_class", "u16", "low"), ("rating_7", "u16", "medium"),
        ("rating_8", "u16", "medium"), ("rating_9", "u16", "medium"),
        ("rating_10", "u16", "medium"), ("rating_11", "u16", "medium"),
    ],
    "xdbteams": [
        ("team_key", "u16", "high"), ("country_key", "str", "high"),
        ("f2", "u16", "low"), ("f3", "u16", "low"), ("f4", "u16", "low"),
        ("f5", "u16", "low"),
        ("player_1", "u16", "high"), ("player_2", "u16", "high"),
        ("player_3", "u16", "high"), ("player_4", "u16", "high"),
        ("player_5", "u16", "high"),
    ],
    "xdbcountries": [
        ("country_id", "u16", "high"), ("name_key", "str", "high"),
        ("city_key", "str", "high"), ("abbrev", "str", "high"),
    ],
    "xdbvenues": [
        ("row_id", "u16", "high"), ("venue_id", "u16", "high"), ("name_key", "str", "high"), ("f3", "u16", "low"),
        ("city_key", "str", "high"), ("country_key", "str", "high"), ("abbrev", "str", "high"), ("file", "str", "high"),
        ("f8", "u16", "low"), ("f9", "u16", "low"), ("f10", "u16", "low"), ("f11", "u16", "low"), ("f12", "u16", "low"),
        ("f13", "u16", "low"), ("f14", "u16", "low"), ("visible", "u16", "high"), ("bio_key", "str", "high"),
        ("price", "u16", "medium"), ("f18", "u16", "low"),
    ],
    "xdbplayer": [("player_id", "u16", "high")],
}
# xdbteams column 17 is the dense team index 0..nrecords-1.
EXTRA_NAMES = {("xdbteams", 17): ("team_index", "high")}


class Table:
    def __init__(self, header, nf, nr, rows, mid, pool, name=""):
        self.header = header      # bytes: 28 base + extra
        self.nf, self.nr = nf, nr
        self.rows = rows          # list of lists of u16
        self.mid = mid            # bytes [a, c)
        self.pool = pool          # bytes [c, end)
        self.name = name

    @property
    def stride(self):
        return self.nf * 2

    def fields(self):
        """List of (name, type, confidence) for every column."""
        sch = SCHEMAS.get(self.name, [])
        out = []
        for i in range(self.nf):
            if i < len(sch):
                out.append(sch[i])
            elif (self.name, i) in EXTRA_NAMES:
                n, c = EXTRA_NAMES[(self.name, i)]
                out.append((n, "u16", c))
            else:
                out.append(("f%d" % i, "u16", "unknown"))
        return out

    def string_at(self, off):
        if off >= len(self.pool):
            return None
        end = self.pool.find(b"\0", off)
        if end < 0:
            return None
        return self.pool[off:end].decode("latin-1")


def table_name(path):
    n = os.path.basename(path).lower()
    for suf in (".dec", ".adf"):
        if n.endswith(suf):
            n = n[:-len(suf)]
    return n


def to_image(data):
    """Return the decompressed image (RefPack-unwrap when the magic matches)."""
    if data[:2] == b"\x10\xfb":
        return refpack.decode(data)
    return data


def parse(image, name=""):
    if len(image) < BASE_HDR:
        raise ValueError("image shorter than header")
    nf, nr, a, b, c, _z, _w6 = struct.unpack_from("<7I", image, 0)
    # 24 bytes, then two bits per column in whole words; after the rows, zeros up to a multiple of 4.
    hdr = 24 + (nf + 15) // 16 * 4
    if nf == 0 or a != (hdr + nr * nf * 2 + 3) // 4 * 4 or not (a <= b <= c <= len(image)):
        raise ValueError("inconsistent header: nf=%d nr=%d a=%d b=%d c=%d" % (nf, nr, a, b, c))
    rows = [list(struct.unpack_from("<%dH" % nf, image, hdr + r * nf * 2)) for r in range(nr)]
    return Table(image[:hdr], nf, nr, rows, image[a:c], image[c:], name)


def build(t):
    """Serialise a Table (updating counts and section offsets)."""
    nr = len(t.rows)
    h = bytearray(t.header)
    nf, _, a, b, c = struct.unpack_from("<5I", h, 0)
    body = b"".join(struct.pack("<%dH" % t.nf, *r) for r in t.rows)
    body += bytes(-len(body) % 4)  # the game does not find the sections after misaligned rows
    end = len(h) + len(body)
    struct.pack_into("<5I", h, 0, nf, nr, end, end + b - a, end + c - a)
    return bytes(h) + body + t.mid + t.pool


def wrap_refpack(image):
    """Valid literal-only RefPack stream (not the original compressor's bytes)."""
    out = bytearray(b"\x10\xfb" + len(image).to_bytes(3, "big"))
    pos = 0
    while len(image) - pos >= 4:
        n = min(112, (len(image) - pos) // 4 * 4)
        out.append(0xE0 + ((n - 4) >> 2))
        out += image[pos:pos + n]
        pos += n
    rem = len(image) - pos
    out.append(0xFC | rem)
    out += image[pos:]
    return bytes(out)


def load(path, name=None):
    with open(path, "rb") as f:
        data = f.read()
    return parse(to_image(data), name or table_name(path))


# ---- CSV ---------------------------------------------------------------

def csv_header(t):
    cols = []
    for n, ty, _ in t.fields():
        cols.append(n)
        if ty == "str":
            cols.append(n + "@off")
    return cols


def to_csv_rows(t):
    for r in t.rows:
        out = []
        for v, (_n, ty, _c) in zip(r, t.fields()):
            if ty == "str":
                s = t.string_at(v)
                out += ["" if s is None else s, v]
            else:
                out.append(v)
        yield out


def write_csv(t, path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(csv_header(t))
        w.writerows(to_csv_rows(t))


def apply_csv(t, path):
    """Replace t.rows (and extend t.pool for new strings) from a CSV file."""
    pool = bytearray(t.pool)
    index = {}
    pos = 0
    for s in bytes(pool).split(b"\0"):
        index.setdefault(s, pos)
        pos += len(s) + 1
    fields = t.fields()
    with open(path, newline="", encoding="utf-8") as f:
        rd = csv.reader(f)
        head = next(rd)
        if head != csv_header(t):
            raise ValueError("CSV header %r does not match table %r" % (head, csv_header(t)))
        rows = []
        for lineno, rec in enumerate(rd, 2):
            if not rec:
                continue
            if len(rec) != len(head):
                raise ValueError("line %d: %d cells, expected %d" % (lineno, len(rec), len(head)))
            i, row = 0, []
            for _n, ty, _c in fields:
                if ty == "str":
                    text, off = rec[i], rec[i + 1].strip()
                    i += 2
                    cur = int(off) if off else None
                    if cur is not None and t.string_at(cur) == text:
                        v = cur
                    elif text == "" and cur is not None:
                        v = cur  # sentinel / unresolved pointer kept verbatim
                    else:
                        raw = text.encode("latin-1")
                        if raw not in index:
                            index[raw] = len(pool)
                            pool += raw + b"\0"
                        v = index[raw]
                else:
                    v = int(rec[i], 0)
                    i += 1
                if not 0 <= v <= 0xFFFF:
                    raise ValueError("line %d: value %d out of u16 range" % (lineno, v))
                row.append(v)
            rows.append(row)
    if len(rows) != t.nr and t.mid:
        print("warning: %s has side sections (%d bytes) that are not regenerated "
              "when the record count changes" % (t.name, len(t.mid)), file=sys.stderr)
    t.rows, t.pool = rows, bytes(pool)
    return t


# ---- survey / sanity ---------------------------------------------------

def survey(directory):
    results, tables = [], {}
    for p in sorted(glob.glob(os.path.join(directory, "xdb*.adf"))):
        with open(p, "rb") as f:
            raw = f.read()
        img = to_image(raw)
        t = parse(img, table_name(p))
        tables[t.name] = t
        results.append({
            "table": t.name, "compressed": raw[:2] == b"\x10\xfb", "fields": t.nf,
            "records": t.nr, "extra_header": len(t.header) - BASE_HDR,
            "side_bytes": len(t.mid), "pool_bytes": len(t.pool),
            "strings": t.pool.count(b"\0"), "roundtrip": build(t) == img,
        })
    checks = sanity(tables)
    return results, checks


def sanity(tables):
    out = []
    ps, tm = tables.get("xdbplayerstat"), tables.get("xdbteams")
    if ps:
        names = [(ps.string_at(r[1]), ps.string_at(r[2])) for r in ps.rows]
        ok = sum(1 for a, b in names if a and b and all(c.isprintable() for c in a + b))
        out.append("playerstat names resolvable+printable: %d/%d" % (ok, ps.nr))
    if ps and tm:
        keys = {r[0] for r in tm.rows}
        inr = sum(r[3] in keys for r in ps.rows)
        out.append("playerstat team_key in xdbteams: %d/%d (rest: %s)" % (
            inr, ps.nr, sorted({r[3] for r in ps.rows if r[3] not in keys})))
        ids = {r[0] for r in ps.rows}
        refs = [x for r in tm.rows for x in r[6:11]]
        out.append("xdbteams player_1..5 present in playerstat: %d/%d" % (
            sum(x in ids for x in refs), len(refs)))
        out.append("xdbteams team_index (col17) == 0..n-1: %s" % (
            [r[17] for r in tm.rows] == list(range(tm.nr))))
    pl = tables.get("xdbplayer")
    if pl and ps:
        ids = {r[0] for r in ps.rows}
        out.append("xdbplayer ids found in playerstat: %d/%d" % (
            sum(r[0] in ids for r in pl.rows), pl.nr))
    return out


# ---- CLI ---------------------------------------------------------------

def cmd_dump(args):
    t = load(args.adf, args.table)
    print("%s: %d fields x %d records, header %d bytes (extra %d), side %d bytes, "
          "pool %d bytes (%d strings)" % (
              t.name, t.nf, t.nr, len(t.header), len(t.header) - BASE_HDR, len(t.mid),
              len(t.pool), t.pool.count(b"\0")))
    fl = t.fields()
    print("fields: " + ", ".join("%d:%s/%s/%s" % (i, n, ty, c) for i, (n, ty, c) in enumerate(fl)))
    if args.csv:
        write_csv(t, args.csv)
        print("wrote", args.csv)
        return 0
    for i, (r, cells) in enumerate(zip(t.rows, to_csv_rows(t))):
        if args.limit is not None and i >= args.limit:
            break
        print("%d: %s" % (i, " ".join("%s=%s" % (n, c) for n, c in zip(csv_header(t), cells))))
    return 0


def cmd_encode(args):
    t = load(args.template, args.table)
    apply_csv(t, args.csv)
    image = build(t)
    if args.refpack:
        image = wrap_refpack(image)
    with open(args.out, "wb") as f:
        f.write(image)
    print("wrote %s (%d bytes, %d records)" % (args.out, len(image), len(t.rows)))
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--survey" in argv:
        ap = argparse.ArgumentParser()
        ap.add_argument("--survey", required=True)
        a = ap.parse_args(argv)
        res, checks = survey(a.survey)
        print("%-22s %6s %7s %5s %6s %7s %5s %s" % (
            "table", "fields", "records", "xhdr", "side", "pool", "strs", "roundtrip"))
        for r in res:
            print("%-22s %6d %7d %5d %6d %7d %5d %s" % (
                r["table"], r["fields"], r["records"], r["extra_header"], r["side_bytes"],
                r["pool_bytes"], r["strings"], "ok" if r["roundtrip"] else "FAIL"))
        for c in checks:
            print(c)
        bad = [r["table"] for r in res if not r["roundtrip"]]
        print("%d tables, %d round-trip failures" % (len(res), len(bad)))
        return 1 if bad or not res else 0
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dump")
    d.add_argument("adf")
    d.add_argument("--csv")
    d.add_argument("--limit", type=int)
    d.add_argument("--table", help="schema name override (default: file stem)")
    e = sub.add_parser("encode")
    e.add_argument("csv")
    e.add_argument("template")
    e.add_argument("out")
    e.add_argument("--refpack", action="store_true", help="wrap output in literal-only RefPack")
    e.add_argument("--table")
    a = ap.parse_args(argv)
    return cmd_dump(a) if a.cmd == "dump" else cmd_encode(a)


if __name__ == "__main__":
    sys.exit(main())
