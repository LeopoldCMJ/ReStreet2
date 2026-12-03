#!/usr/bin/env python3
"""Verify and rebuild the per-team country-key hash index in xdbteams."""

import argparse
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xdb_codec  # noqa: E402


def country_hash(value):
    """Return the table's 32-bit DJB2-add hash for a Latin-1 country key."""
    if not isinstance(value, str) or not value:
        raise ValueError("country key must be a non-empty string")
    try:
        raw = value.encode("latin-1")
    except UnicodeEncodeError as exc:
        raise ValueError("country key is not Latin-1") from exc
    result = 5381
    for byte in raw:
        result = (result * 33 + byte) & 0xFFFFFFFF
    return result


def _validate_table(table):
    if table.name != "xdbteams":
        raise ValueError("expected xdbteams table, got %r" % table.name)
    if table.nf != 18 or len(table.header) != 32:
        raise ValueError("unexpected xdbteams schema/header layout")
    if any(len(row) != 18 for row in table.rows):
        raise ValueError("xdbteams row does not have 18 fields")
    nf, nr, a, b, c, _zero, _w6 = struct.unpack_from("<7I", table.header)
    row_end = len(table.header) + nr * nf * 2
    if nf != 18 or nr != table.nr or a != row_end or b != a:
        raise ValueError("unsupported xdbteams header or side-section layout")
    if len(table.mid) != nr * 4:
        raise ValueError("xdbteams side section is not exactly one u32 per team")
    if c != a + len(table.mid):
        raise ValueError("xdbteams side-section end offset is inconsistent")
    if not isinstance(table.pool, bytes):
        raise ValueError("xdbteams string pool must be bytes")
    for index, row in enumerate(table.rows):
        # Column 1 is the country-key string offset; 65535 is not a valid key.
        off = row[1]
        if off == 0xFFFF:
            raise ValueError("team row %d has no country key" % index)
        key = table.string_at(off)
        if key is None or not key:
            raise ValueError("team row %d country-key offset is unresolved" % index)


def verify_teams(table):
    """Return true iff the table has a valid layout and every stored hash matches."""
    _validate_table(table)
    if len(table.rows) != table.nr:
        raise ValueError("cannot verify edited rows against the original index")
    for i, row in enumerate(table.rows):
        expected = country_hash(table.string_at(row[1]))
        actual = struct.unpack_from("<I", table.mid, i * 4)[0]
        if actual != expected:
            return False
    return True


def encode_teams(table):
    """Build an image with hashes regenerated for the table's current rows.

    The input must retain the original xdbteams structural layout. Existing side
    hashes are intentionally not required to match, allowing callers to edit a
    country key or append a row before rebuilding. No team/player data is inferred.
    """
    _validate_table(table)
    side = b"".join(struct.pack("<I", country_hash(table.string_at(row[1])))
                    for row in table.rows)
    # The side section is [a,c); b equals a in this table. Recompute all bounds
    # from the current row count and regenerated side bytes rather than relying
    # on xdb_codec.build(), which preserves the original opaque middle section.
    header = bytearray(table.header)
    a = len(header) + len(table.rows) * table.nf * 2
    # xdbteams has an empty first side range [a,b), followed by its hash
    # index [b,c); preserve that section boundary while changing its length.
    b = a
    c = b + len(side)
    struct.pack_into("<5I", header, 0, table.nf, len(table.rows), a, b, c)
    body = b"".join(struct.pack("<18H", *row) for row in table.rows)
    image = bytes(header) + body + side + table.pool
    parsed = xdb_codec.parse(image, "xdbteams")
    _validate_table(parsed)
    if not verify_teams(parsed):
        raise ValueError("rebuilt xdbteams index did not verify")
    return image


def _load(path):
    table = xdb_codec.load(path, "xdbteams")
    _validate_table(table)
    return table


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify", help="verify every stored team hash")
    verify.add_argument("input")
    rebuild = sub.add_parser("rebuild", help="rebuild hashes and write RefPack output")
    rebuild.add_argument("input")
    rebuild.add_argument("output")
    args = parser.parse_args(argv)
    try:
        table = _load(args.input)
        if args.command == "verify":
            good = verify_teams(table)
            print(json.dumps({"table": "xdbteams", "records": len(table.rows),
                              "index": "match" if good else "mismatch"}, sort_keys=True))
            return 0 if good else 1
        image = encode_teams(table)
        packed = xdb_codec.wrap_refpack(image)
        with open(args.output, "wb") as stream:
            stream.write(packed)
        print(json.dumps({"table": "xdbteams", "records": len(table.rows),
                          "output_bytes": len(packed), "index": "match"}, sort_keys=True))
        return 0
    except (OSError, ValueError, struct.error) as exc:
        print("xdb_team_index: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
