#!/usr/bin/env python3
"""Edit the game's tables (DATA/DATABASE/DB.BIG): players, teams, ratings, venues, rules.

  game_db.py show TABLE [--id N] [--layer DIR]      print rows (column=value)
  game_db.py export [TABLE...] --out DIR            CSV per table
"""
from __future__ import annotations

import argparse
import bisect
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import refpack, xdb_codec, xdb_team_index  # noqa: E402
import disc_layer  # noqa: E402

BIG, BH = "DATA/DATABASE/DB.BIG", "DATA/DATABASE/DB.BH"


class GameDB:
    def __init__(self, layer: disc_layer.Layer):
        self.layer = layer
        big = layer.read(BIG)
        self.members = {n.rsplit("/", 1)[-1][:-4].lower(): (n, big[o:o + s]) for n, o, s in disc_layer.big_index(big)}
        self.tables, self.touched = {}, set()

    def names(self) -> list[str]:
        return sorted(self.members)

    def table(self, name: str):
        name = name.lower()
        if name not in self.tables:
            if name not in self.members:
                raise ValueError(f"no such table: {name}")
            self.tables[name] = xdb_codec.parse(refpack.decode(self.members[name][1]), name)
        return self.tables[name]

    def columns(self, name: str) -> dict[str, tuple[int, str]]:
        return {c[0]: (i, c[1]) for i, c in enumerate(self.table(name).fields())}

    def find(self, name: str, key: int) -> list[int] | None:
        """The row whose first column is key."""
        return next((r for r in self.table(name).rows if r[0] == key), None)

    def get(self, name: str, row: list[int], column: str):
        i, kind = self.columns(name)[column]
        return self.table(name).string_at(row[i]) if kind == "str" else row[i]

    def set(self, name: str, row: list[int], column: str, value) -> None:
        cols = self.columns(name)
        if column not in cols:
            raise ValueError(f"{name} has no column {column!r}; it has {', '.join(cols)}")
        i, kind = cols[column]
        if kind == "str":
            if not isinstance(value, str):
                raise ValueError(f"{name}.{column} must be text")
            row[i] = self.string(name, value)
        else:
            if type(value) is not int or not 0 <= value <= 0xFFFF:
                raise ValueError(f"{name}.{column}: {value!r} is not a whole number from 0 to 65535")
            row[i] = value
        self.touched.add(name.lower())

    def string(self, name: str, text: str) -> int:
        t = self.table(name)
        try:
            raw = text.encode("latin-1") + b"\0"
        except UnicodeEncodeError:
            raise ValueError(f"{text!r} has characters the game's fonts do not have") from None
        at = 0 if t.pool.startswith(raw) else t.pool.find(b"\0" + raw) + 1
        if at == 0 and not t.pool.startswith(raw):
            pool = t.pool
            while pool.endswith(b"\0\0"):  # padding
                pool = pool[:-1]
            at = len(pool)
            t.pool = pool + raw
        if at > 0xFFFE:
            raise ValueError(f"{name}: the string pool is full")
        return at

    def add(self, name: str, like: int, key: int) -> list[int]:
        """A copy of the row with key `like` under a new key. The game searches tables that are in key order by halves, so they stay so."""
        if self.find(name, key):
            raise ValueError(f"{name} already has {key}")
        src = self.find(name, like)
        if src is None:
            raise ValueError(f"{name} has no row {like} to copy")
        t = self.table(name)
        if t.mid and name.lower() not in ("xdbteams", "xdbvenues"):
            raise ValueError(f"{name} has an index this tool cannot rebuild; change existing rows only")
        row = [key] + list(src[1:])
        keys = [r[0] for r in t.rows]
        t.rows.insert(bisect.bisect(keys, key) if keys == sorted(keys) else len(keys), row)
        self.touched.add(name.lower())
        return row

    def image(self, name: str) -> bytes:
        t = self.table(name)
        t.pool += bytes(-len(t.pool) % 4)
        if name == "xdbvenues":  # its index: a hash per name
            keys = dict.fromkeys(t.string_at(r[2]) for r in t.rows)
            side = struct.pack(f"<{len(keys)}I", *map(xdb_team_index.country_hash, keys))
            grown = len(side) - len(t.mid)
            header = bytearray(t.header)
            b, c = struct.unpack_from("<II", header, 12)
            struct.pack_into("<II", header, 12, b + grown, c + grown)
            t.header, t.mid = bytes(header), side
        return xdb_team_index.encode_teams(t) if name == "xdbteams" else xdb_codec.build(t)

    def save(self) -> None:
        """Put the changed tables into the layer."""
        if not self.touched:
            return
        new = {}
        for name in sorted(self.touched):
            image = self.image(name)
            new[self.members[name][0]] = (refpack.encode(image), len(image))
        big, bh = disc_layer.big_replace(self.layer.read(BIG), self.layer.read(BH), new)
        self.layer.replace(BIG, big)
        self.layer.replace(BH, bh)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for cmd in ("show", "export"):
        p = sub.add_parser(cmd)
        import paths
        p.add_argument("--layer", type=Path, default=paths.HOME / "layers" / "play")
        if cmd == "show":
            p.add_argument("table"); p.add_argument("--id", type=int)
        else:
            p.add_argument("table", nargs="*"); p.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    db = GameDB(disc_layer.Layer(a.layer.expanduser()))
    if a.cmd == "show":
        for row in db.table(a.table).rows:
            if a.id is None or row[0] == a.id:
                print(" ".join(f"{c}={db.get(a.table, row, c)}" for c in db.columns(a.table)))
    else:
        a.out.mkdir(parents=True, exist_ok=True)
        for name in a.table or sorted(db.members):
            xdb_codec.write_csv(db.table(name), str(a.out / f"{name}.csv"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
