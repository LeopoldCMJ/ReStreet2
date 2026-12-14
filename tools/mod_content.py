#!/usr/bin/env python3
"""Teams, players and table edits that packs add to the game (content.json of a pack; docs/modding.md).

{"players": {"steve": {"like": "RONALDO", "last_name": "STEVE", "number": 4, "position": "midfielder",
                       "stats": {"pace": 80, "shooting": 75, "skill": 70, "defence": 60, "strength": 65}, "height": 72,
                       "model": "models/steve.glb"}},
 "teams":   {"minecraft": {"like": "Brazil", "name": "MINECRAFT", "rating": 85, "players": ["steve", ... five], "flag": "flag.png"}},
 "stadiums": {"blocks": {"like": "westway", "name": "OVERWORLD", "country": "MINECRAFT", "model": "models/stadium.glb"}},
 "tables":  {"xdbrulesets": {"4": {"f1": 120}}}}

A new player or team starts as a copy of an existing one (`like`) and changes what it names. `tables` edits existing rows directly.
"""
from __future__ import annotations

import json
from pathlib import Path

import disc_layer
import game_db
import refpack

STATS = {"pace": "rating_7", "shooting": "rating_8", "skill": "rating_9", "defence": "rating_10", "strength": "rating_11"}
POSITIONS = {"goalkeeper": 0, "defender": 1, "midfielder": 2, "forward": 3}
PLAYER_KEYS = {"like", "last_name", "first_name", "number", "position", "stats", "height", "stat_columns", "look_columns", "model", "shirt"}
TEAM_KEYS = {"like", "name", "rating", "players", "columns", "flag"}
STADIUM_KEYS = {"like", "replaces", "name", "country", "model", "files", "columns", "movers"}
PLAYER_IDS = range(616, 800)  # free on the disc, below the game's own placeholder ids
TEAM_IDS = range(320, 500)  # from 500 the game means teams created by the player; up to 310 there are pictures by team id
VENUE_IDS = range(101, 133)  # from 999: pitches the player creates
VENUE_ROWS = (0x135BB8, 0x2A220000)  # how many venue rows the game looks at
VENUE_MAP = 0x8F010  # the runtime's list of added venues: how many, then {id, the venue whose place in the engine it takes}
MAX_TEAMS = 40
# Pictures named by team id: archive, member, names, shape taken from
FLAGS = (("DATA/APTANIMS/FEART.BIG", "teamflag.ssh", ("teamflag_",)), ("DATA/HUD/INGAME.BIG", "hudflags.ssh", ("hudflag_",)),
         ("DATA/HUD/INGAME.BIG", "pmflags.ssh", ("teamflag_",)), ("DATA/HUD/INGAME.BIG", "pgflags.ssh", ("team_r_", "team_")))
MODELS = "DATA/MODELS.BIG"
MODEL_IDS = range(4100, 9999)  # shirt numbers no table uses
PLAIN_LOOK = 40  # a player whose clothes are drawn in their own colours
# xdbplayer: models and textures of the three shirts (a model replaces the whole body), and the parts that are then left out
SHIRTS = {"f3": "f4", "f7": "f8", "f10": "f11"}
SHIRT_COLOURS = {"f5": 17, "f6": 17, "f9": 17, "f12": 17}
LEFT_OUT = ("f18", "f19", "f20", "f21", "f22", "f23", "f24", "f25", "f29", "f30", "f37", "f38", "f41", "f42")
SHIRT_MODEL = 370  # the shape custom shirts have; its picture covers the whole shirt
# Where the executable says how many teams the list has (tools/runtime/code-immediates.json makes the runtime read these words).
TEAM_LIST = {0x2E1EB4: 0x24020000, 0x2E1EB8: 0x26C40004, 0x2E1F1C: 0x2A440000}


def read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as e:
        raise ValueError(f"content.json is not valid JSON: {e}") from e
    if not isinstance(data, dict) or set(data) - {"players", "teams", "stadiums", "tables", "memory"}:
        raise ValueError("content.json may have only players, teams, stadiums, tables and memory")
    for name, part in data.items():
        if name == "memory":
            if not isinstance(part, list) or any(not isinstance(v, dict) for v in part):
                raise ValueError("content.json: memory holds a list of {address, bytes, value}")
            continue
        if not isinstance(part, dict) or any(not isinstance(v, dict) for v in part.values()):
            raise ValueError("content.json: players, teams, stadiums and tables each hold {name: {...}}")
    return data


CODE = (0x100000, 0x47B000)  # the game's program: compiled ahead, so changing it in memory does nothing


def memory_lines(entries: list) -> list[str]:
    """Lines for the engine's --patches: each value is written every frame."""
    out = []
    for n, m in enumerate(entries, 1):
        where = f"memory entry {n}"
        known(where, m, {"address", "bytes", "value", "why"})
        try:
            at = int(m["address"], 0) if isinstance(m.get("address"), str) else m["address"]
        except (KeyError, ValueError):
            raise ValueError(f"{where}: address is a number such as \"0x4c1234\"") from None
        size = m.get("bytes", 4)
        if size not in (1, 2, 4):
            raise ValueError(f"{where}: bytes is 1, 2 or 4")
        whole(f"{where} address", at, 0x80000, 0x1FFFFFC)
        if CODE[0] <= at < CODE[1]:
            raise ValueError(f"{where}: {at:#x} is program code; change game/code-edits.json instead (docs/sdk.md, Code)")
        if at % size:
            raise ValueError(f"{where}: {at:#x} is not a multiple of {size}")
        value = m.get("value")
        if isinstance(value, float):
            import struct
            value = struct.unpack("<I", struct.pack("<f", value))[0]
        out.append(f"1 {at:x} {size} {whole(f'{where} value', value, 0, (1 << 8 * size) - 1):x}")
    return out


def safe_name(name: str) -> bool:
    return bool(name) and "\\" not in name and not name.startswith("/") and all(x not in ("", ".", "..") for x in name.split("/"))


def whole(where: str, value, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{where}: {value!r} is not a whole number from {low} to {high}")
    return value


def known(where: str, entry: dict, keys: set[str]) -> None:
    if set(entry) - keys:
        raise ValueError(f"{where}: unknown {', '.join(sorted(set(entry) - keys))}; possible: {', '.join(sorted(keys))}")


class Content:
    """Applies packs' content.json to the tables, lowest priority first; a later pack may name an earlier one's players."""

    def __init__(self, layer):
        self.layer, self.db = layer, game_db.GameDB(layer)
        self.bones = None  # the game's skeleton, read when a model needs it
        self.players: dict[str, int] = {}
        self.teams: dict[str, int] = {}
        self.models: dict[str, bytes] = {}
        self.flags: dict[int, object] = {}
        self.shirts: dict[Path, dict[str, int]] = {}
        self.stadiums: dict[str, int] = {}
        self.venue_bases = None
        self.warnings: list[str] = []
        self.venues: dict[int, int] = {}
        self.memory: list[str] = []
        self.folder = Path()

    def existing_player(self, where: str, like) -> int:
        if like in self.players:
            return self.players[like]
        db, stat = self.db, "xdbplayerstat"
        hits = [r[0] for r in db.table(stat).rows if like in (r[0], db.get(stat, r, "last_name"),
                f"{db.get(stat, r, 'first_name')} {db.get(stat, r, 'last_name')}")
                and db.find("xdbplayer", r[0]) and r[0] < 800]  # from 800: placeholders
        if len(hits) != 1:
            raise ValueError(f"{where}: {like!r} names {len(hits)} players; use a last name, \"FIRST LAST\" or an id"
                             + (f" ({', '.join(map(str, hits))})" if hits else ""))
        return hits[0]

    def existing_team(self, where: str, like) -> int:
        if like in self.teams:
            return self.teams[like]
        plain = lambda s: "".join(c for c in str(s).lower() if c.isalnum()).removeprefix("kcountry")
        hits = [r[0] for r in self.db.table("xdbteams").rows if like == r[0] or plain(like) == plain(self.db.get("xdbteams", r, "country_key"))]
        if len(hits) != 1:
            raise ValueError(f"{where}: no team {like!r}")
        return hits[0]

    def free(self, table: str, ids: range) -> int:
        used = {r[0] for r in self.db.table(table).rows}
        try:
            return next(i for i in ids if i not in used)
        except StopIteration:
            raise ValueError(f"{table}: no room for more than {len(ids)} additions") from None

    def add_player(self, pack: str, name: str, p: dict) -> None:
        where, db = f"player {name}", self.db
        # Older mixed packs supplied outfit and face overrides together. Keep the
        # player's inherited appearance when those assets cannot be imported.
        if {"top", "bottom"} <= p.keys() and all(isinstance(p[k], dict) and "model" in p[k] for k in ("top", "bottom")):
            legacy = {"top", "bottom", "face", "hair", "skin"} & p.keys()
            self.warnings.append(f"{pack}: {where} uses the base player's appearance for unsupported fields {', '.join(sorted(legacy))}")
            p = {k: v for k, v in p.items() if k not in legacy}
        known(where, p, PLAYER_KEYS)
        if name in self.players:
            raise ValueError(f"{where}: another pack already adds it")
        like = self.existing_player(where, p.get("like"))
        key = self.free("xdbplayerstat", PLAYER_IDS)
        row, look = db.add("xdbplayerstat", like, key), db.add("xdbplayer", like, key)
        put = lambda column, value: db.set("xdbplayerstat", row, column, value)
        for column in ("last_name", "first_name"):
            text = p.get(column, p.get("last_name", name.upper()))
            if not isinstance(text, str) or not 0 < len(text) <= 20:
                raise ValueError(f"{where}: {column} must be 1 to 20 letters")
            put(column, text)
        put("team_key", 999)
        if "number" in p:
            put("jersey_number", whole(f"{where} number", p["number"], 1, 99))
        if "position" in p:
            if p["position"] not in POSITIONS:
                raise ValueError(f"{where}: position is one of {', '.join(POSITIONS)}")
            put("position_class", POSITIONS[p["position"]])
        stats = p.get("stats", {})
        known(f"{where} stats", stats, set(STATS))
        for stat, value in stats.items():
            put(STATS[stat], whole(f"{where} {stat}", value, 0, 99))
        if "model" in p:
            self.add_model(where, key, look, p["model"])
        if "shirt" in p:
            if "model" in p:
                raise ValueError(f"{where}: a player has a model or a shirt, not both")
            self.add_shirt(where, look, p["shirt"])
        if "height" in p:
            db.set("xdbplayer", look, "f62", whole(f"{where} height (inches)", p["height"], 48, 120))
        for column, value in p.get("stat_columns", {}).items():
            put(column, value)
        for column, value in p.get("look_columns", {}).items():
            db.set("xdbplayer", look, column, value)
        self.players[name] = key

    def model_member(self, name: str) -> bytes:
        if not hasattr(self, "index"):
            self.big = self.layer.read(MODELS)
            self.index = {n: (o, s) for n, o, s in disc_layer.big_index(self.big)}
        at, size = self.index[name]
        data = self.big[at:at + size]
        return refpack.decode(data) if data[:2] == b"\x10\xfb" else data

    def pack_file(self, where: str, name) -> Path:
        if not isinstance(name, str) or not safe_name(name):
            raise ValueError(f"{where}: {name!r} must be a path inside the pack")
        path = self.folder / name
        if path.is_symlink() or not path.resolve().is_relative_to(self.folder.resolve()):
            raise ValueError(f"{where}: symlink is not allowed")
        if not path.is_file():
            raise ValueError(f"{where}: no file {name}")
        return path

    def add_flags(self) -> None:
        from PIL import Image
        import ssh_decode
        import ssh_pack
        changed: dict[str, dict] = {}
        for archive, member, prefixes in FLAGS:
            big = self.layer.read(archive)
            at, size = {n: (o, s) for n, o, s in disc_layer.big_index(big)}[member]
            stored = big[at:at + size]
            packed = stored[:2] == b"\x10\xfb"
            ssh = refpack.decode(stored) if packed else stored
            names, entries = ssh_pack.names(ssh), ssh_decode.images(ssh)
            new = {}
            for prefix in prefixes:
                w, h, pixels = ssh_decode.decode_indexed8(ssh, entries[names.index(f"{prefix}0")])
                shape = Image.frombytes("RGBA", (w, h), pixels).getchannel("A")  # rounded or frayed like the game's flags
                for key, flag in self.flags.items():
                    if isinstance(flag, int):  # the flag of the team it is like
                        flag = f"{prefix}{flag}" if f"{prefix}{flag}" in names else f"{prefix}0"
                        picture = Image.frombytes("RGBA", (w, h), ssh_decode.decode_indexed8(ssh, entries[names.index(flag)])[2])
                    else:
                        picture = flag.resize((w, h), Image.LANCZOS)
                        picture.putalpha(shape)
                    new[f"{prefix}{key}"] = picture
            ssh = ssh_pack.add(ssh, new)
            changed.setdefault(archive, {})[member] = refpack.encode(ssh) if packed else ssh
        for archive, members in changed.items():
            self.layer.replace(archive, disc_layer.big_add(self.layer.read(archive), members), may_move=True)

    def shirt_number(self) -> int:
        return next(n for n in MODEL_IDS if f"tops{n:04d}.ssh" not in self.models)

    def add_shirt(self, where: str, look: list[int], name) -> None:
        path = self.pack_file(f"{where} shirt", name)
        from PIL import Image
        import mod_model
        try:
            picture = Image.open(path).convert("RGBA")
        except (OSError, ValueError) as e:
            raise ValueError(f"{where} shirt: {name} is not a picture ({e})") from e
        if name not in (known := self.shirts.setdefault(self.folder, {})):
            known[name] = number = self.shirt_number()
            frame = self.model_member(f"tops{SHIRT_MODEL:04d}.ssh")
            self.models[f"tops{number:04d}.ssh"] = refpack.encode(mod_model.texture_into(frame, b"detl", picture, Image.LANCZOS))
        for model, texture in SHIRTS.items():
            self.db.set("xdbplayer", look, model, SHIRT_MODEL)
            self.db.set("xdbplayer", look, texture, known[name])
        for column, value in SHIRT_COLOURS.items():
            self.db.set("xdbplayer", look, column, value)

    def add_model(self, where: str, key: int, look: list[int], name) -> None:
        """The player's whole body becomes one model, drawn as the shirt."""
        path = self.pack_file(f"{where} model", name)
        import mod_model
        number = self.shirt_number()
        try:
            if self.bones is None:
                import rig
                self.bones = rig.from_layer(self.layer)
            self.models.update(mod_model.package(path, number, self.model_member, self.bones))
        except (ValueError, KeyError, IndexError, TypeError, OSError) as e:
            raise ValueError(f"{where}: {name}: {e}") from e
        look[1:] = self.db.find("xdbplayer", PLAIN_LOOK)[1:]
        for column in LEFT_OUT:
            self.db.set("xdbplayer", look, column, 0)
        for model, texture in SHIRTS.items():
            self.db.set("xdbplayer", look, model, number)
            self.db.set("xdbplayer", look, texture, number)
        for column, value in {**SHIRT_COLOURS, "f1": 0, "f2": 0}.items():
            self.db.set("xdbplayer", look, column, value)

    def add_team(self, pack: str, name: str, t: dict) -> None:
        where, db = f"team {name}", self.db
        known(where, t, TEAM_KEYS)
        if name in self.teams:
            raise ValueError(f"{where}: another pack already adds it")
        if len(db.table("xdbteams").rows) >= MAX_TEAMS:
            raise ValueError(f"{where}: more than {MAX_TEAMS} teams")
        players = t.get("players")
        if not isinstance(players, list) or len(players) != 5:
            raise ValueError(f"{where}: players must list five players")
        keys = [self.existing_player(where, p) for p in players]
        key = self.free("xdbteams", TEAM_IDS)
        like = self.existing_team(where, t.get("like"))
        row = db.add("xdbteams", like, key)
        self.flags[key] = self.flags.get(like, like)
        put = lambda column, value: db.set("xdbteams", row, column, value)
        text = t.get("name", name.upper())
        if not isinstance(text, str) or not 0 < len(text) <= 20:
            raise ValueError(f"{where}: name must be 1 to 20 letters")
        put("country_key", text)
        put("team_index", len(db.table("xdbteams").rows) - 1)
        if "rating" in t:
            put("f4", whole(f"{where} rating", t["rating"], 1, 99))
        for i, k in enumerate(keys):
            put(f"player_{i + 1}", k)
            if k in self.players.values():
                db.set("xdbplayerstat", db.find("xdbplayerstat", k), "team_key", key)
        if "flag" in t:
            path = self.pack_file(f"{where} flag", t["flag"])
            from PIL import Image
            try:
                self.flags[key] = Image.open(path).convert("RGBA")
            except (OSError, ValueError) as e:
                raise ValueError(f"{where} flag: {t['flag']} is not a picture ({e})") from e
        for column, value in t.get("columns", {}).items():
            put(column, value)
        self.teams[name] = key

    def add_stadium(self, pack: str, name: str, t: dict) -> None:
        """A venue with its own archive: the scene (GLB) and name, and the light, walls and cameras of the venue it is like. It is added
        to the game's venues (like) or takes one's place (replaces)."""
        where, db = f"stadium {name}", self.db
        known(where, t, STADIUM_KEYS)
        if name in self.stadiums:
            raise ValueError(f"{where}: another pack already adds it")
        if ("like" in t) == ("replaces" in t):
            raise ValueError(f"{where}: give either like (adds a stadium) or replaces")
        table = db.table("xdbvenues")
        file_of = lambda r: db.get("xdbvenues", r, "file").removeprefix("stadium/").removesuffix(".big")
        # A replacement changes the file column. Keep the original template for
        # subsequent additions and the live row for higher-priority replacements.
        if self.venue_bases is None:
            self.venue_bases = {file_of(r): (r.copy(), r) for r in table.rows if r[15] and r[1] < 100 and not file_of(r).startswith("custom")}
        kind = "like" if "like" in t else "replaces"
        if t[kind] not in self.venue_bases:
            raise ValueError(f"{where}: {kind} must be one of {', '.join(sorted(self.venue_bases))}")
        template, target = self.venue_bases[t[kind]]
        row = template if kind == "like" else target
        base = f"DATA/STADIUM/{t[kind].upper()}"
        big, bh = self.layer.read(f"{base}.BIG"), self.layer.read(f"{base}.BH")
        (member, at, size), = disc_layer.big_index(big)
        files = t.get("files", {})
        if not isinstance(files, dict):
            raise ValueError(f"{where}: files holds {{name in the archive: path in the pack}}")
        extra = {n: self.pack_file(f"{where} files", p).read_bytes() for n, p in files.items()}
        path = self.pack_file(f"{where} model", t.get("model"))
        import stadium_model
        try:
            scene = stadium_model.package(refpack.decode(big[at:at + size]), path, extra, *([t["movers"]] if "movers" in t else []))
        except (ValueError, KeyError, IndexError, TypeError, OSError) as e:
            raise ValueError(f"{where}: {t.get('model')}: {e}") from e
        number = len(self.stadiums) + 1
        new_big, new_bh = disc_layer.big_replace(big, bh, {member: (refpack.encode(scene), len(scene))})
        self.layer.add(f"DATA/STADIUM/CUSTOM{number}.BIG", new_big)
        self.layer.add(f"DATA/STADIUM/CUSTOM{number}.BH", new_bh)
        if kind == "like":
            if len(self.venues) == len(VENUE_IDS):
                raise ValueError(f"{where}: no more than {len(VENUE_IDS)} stadiums can be added")
            venue = VENUE_IDS[len(self.venues)]
            self.venues[venue] = row[1]
            row = [max(r[0] for r in table.rows) + 1, venue, *row[2:]]
            # the game takes the first rows, as many as are visible
            table.rows.insert(max(i for i, r in enumerate(table.rows) if r[15]) + 1, row)
            db.set("xdbvenues", row, "name_key", f"kRTS_VENUE_MOD_{number}")
            db.set("xdbvenues", row, "price", 0)
            db.set("xdbvenues", row, "f14", 0)
        put = lambda column, value: db.set("xdbvenues", row, column, value)
        for column, text in (("city_key", t.get("name", name.upper())), ("country_key", t.get("country", pack.upper()))):
            if not isinstance(text, str) or not 0 < len(text) <= 24:
                raise ValueError(f"{where}: name and country must be 1 to 24 letters")
            put(column, text)
        put("file", f"stadium/custom{number}.big")
        for column, value in t.get("columns", {}).items():
            put(column, value)
        self.stadiums[name] = number

    def apply(self, pack: str, data: dict, folder: Path = Path()) -> None:
        self.folder = folder
        for name, p in data.get("players", {}).items():
            self.add_player(pack, name, p)
        for name, t in data.get("teams", {}).items():
            self.add_team(pack, name, t)
        for name, t in data.get("stadiums", {}).items():
            self.add_stadium(pack, name, t)
        self.memory += memory_lines(data.get("memory", []))
        for table, rows in data.get("tables", {}).items():
            for key, edits in rows.items():
                row = self.db.find(table, int(key)) if key.isdigit() else None
                if row is None or not isinstance(edits, dict):
                    raise ValueError(f"{table}: no row {key}")
                for column, value in edits.items():
                    self.db.set(table, row, column, value)

    def finish(self, only_stadium: str | None = None) -> list[str]:
        """Store the tables in the layer; returns executable edits ("place address bytes value", the runtime's --patches format)."""
        # SDK shots redirect the whole table only after every pack has resolved its base.
        if only_stadium:
            if only_stadium not in self.stadiums:
                raise ValueError(f"{only_stadium} is not a stadium of these mods ({', '.join(self.stadiums)})")
            for row in self.db.table("xdbvenues").rows:
                self.db.set("xdbvenues", row, "file", f"stadium/custom{self.stadiums[only_stadium]}.big")
        self.db.save()
        if self.flags and all(archive in self.layer.rows for archive, _, _ in FLAGS):
            self.add_flags()
        if self.models:
            self.layer.replace(MODELS, disc_layer.big_add(self.big, self.models), may_move=True)
        n = len(self.db.table("xdbteams").rows)
        teams = [f"0 {at:x} 4 {word + n:x}" for at, word in TEAM_LIST.items()] if self.teams else []
        if self.venues:
            rows = len(self.db.table("xdbvenues").rows)
            words = [len(self.venues), *(w for pair in self.venues.items() for w in pair)]
            teams.append(f"0 {VENUE_ROWS[0]:x} 4 {VENUE_ROWS[1] + rows:x}")
            teams += [f"1 {VENUE_MAP + 4 * i:x} 4 {w:x}" for i, w in enumerate(words)]
        return teams + self.layer.patches() + self.memory


def main(argv=None):
    """Write the picture custom shirts start from (the game's own art: do not share it)."""
    import argparse
    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument("out", type=Path, help="PNG to write")
    import paths
    ap.add_argument("--layer", type=Path, default=paths.HOME / "layers" / "play")
    a = ap.parse_args(argv)
    from PIL import Image
    import ssh_decode
    ssh = Content(disc_layer.Layer(a.layer.expanduser())).model_member(f"tops{SHIRT_MODEL:04d}.ssh")
    w, h, pixels = ssh_decode.decode_indexed8(ssh, next(e for e in ssh_decode.images(ssh) if e["name"] == "detl"))
    Image.frombytes("RGBA", (w, h), pixels).save(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
