#!/usr/bin/env python3
"""Make mods for ReStreet 2. Guide: docs/sdk.md.

  ./restreet sdk new KIND NAME          a working mod to change: team, player, model, stadium, shirt, texture, rules, memory
                                        (written to ~/.local/share/restreet/mods/NAME; --into DIR for elsewhere)
  ./restreet sdk check [MOD]            what is wrong, in words; nothing is started
  ./restreet sdk shot MOD --out DIR     plays a match without a window and writes pictures of it (--team NAME, --stadium NAME, --frames N)
  ./restreet sdk list players|teams|stadiums|tables|files|textures [WORD]
  ./restreet sdk show TABLE [ID]        rows of a game table as JSON
  ./restreet sdk find TEXT              where a name or number is in the tables
  ./restreet sdk picture MOD KEY        puts a picture of the game (KEY from `list textures`) into the mod, to repaint
  ./restreet sdk get FILE OUT           a file from your disc (do not share it)
  ./restreet sdk pack MOD               a zip to share, after a check for game files
  ./restreet sdk schema                 JSON Schema of content.json
  ./restreet sdk rig OUT.glb            the game's skeleton as a GLB armature, to model and weight a character on
"""
from __future__ import annotations

import argparse, hashlib, json, math, os, random, shutil, subprocess, sys, tempfile, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paths  # noqa: E402

KINDS = ("team", "player", "model", "stadium", "shirt", "texture", "rules", "memory")
MODS = paths.HOME / "mods"
PLAY = paths.HOME / "layers" / "play"


def play_layer() -> Path:
    import restreet_play
    if not (paths.DISC / "disc_manifest.tsv").is_file(): sys.exit("Run ./restreet setup GAME.iso first.")
    return restreet_play.ensure_layer("play", paths.DISC, paths.HOME)


def database():
    import disc_layer, game_db
    return game_db.GameDB(disc_layer.Layer(play_layer()))


# --- new ---

def flag_picture(seed):
    from PIL import Image, ImageDraw
    rng = random.Random(seed); colours = [tuple(rng.randrange(30, 240) for _ in range(3)) for _ in range(3)]
    im = Image.new("RGB", (256, 256), colours[0]); d = ImageDraw.Draw(im)
    d.rectangle((0, 86, 256, 170), fill=colours[1]); d.ellipse((88, 88, 168, 168), fill=colours[2])
    return im


def block_player(path):
    """An original block figure: change the boxes, or paint body.png."""
    import glb
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (64, 64), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    skin, shirt, short, boot = (222, 170, 130), (30, 110, 200), (245, 245, 245), (40, 40, 44)
    d.rectangle((0, 0, 31, 15), fill=skin); d.rectangle((0, 0, 31, 9), fill=(70, 45, 30)); d.rectangle((8, 10, 15, 15), fill=skin)
    d.rectangle((9, 12, 10, 12), fill=(20, 20, 30)); d.rectangle((13, 12, 14, 12), fill=(20, 20, 30))
    d.rectangle((16, 16, 39, 31), fill=shirt); d.rectangle((24, 22, 26, 28), fill=(255, 255, 255))
    for x, y in ((40, 16), (32, 48)): d.rectangle((x, y, x + 15, y + 15), fill=skin); d.rectangle((x, y, x + 15, y + 8), fill=shirt)
    for x, y in ((0, 16), (16, 48)): d.rectangle((x, y, x + 15, y + 15), fill=skin); d.rectangle((x, y + 4, x + 15, y + 9), fill=short); d.rectangle((x, y + 13, x + 15, y + 15), fill=boot)
    # Boxes put where the game's bones are (in 1/16 m), each following the bones it should: a limb from its top joint to its far end, so
    # it points where the game's arm or leg points and the feet stay on the ground.
    import rig
    bones = rig.load(); at = lambda name: tuple(16 * c for c in rig.by_name(bones)[name].glb)
    hip, shoulder, neck = at("thigh.L")[1], at("upper_arm.L")[1], at("neck")[1]
    c = glb.Character()
    c.box("head", (-4, neck, -4), (8, 8, 8), (0, 0)).box(("chest", "pelvis"), (-4, hip, -2), (8, neck - hip, 4), (16, 16), unfold=(8, 12, 4))
    for side, sign, uv in (("L", 1, (32, 48)), ("R", -1, (40, 16))):
        # an arm modelled hanging (top at the shoulder), rolled out into the T pose
        x = at(f"upper_arm.{side}")[0]
        c.box((f"upper_arm.{side}", f"hand.{side}"), (x - 2, shoulder - 12, -2), (4, 12, 4), uv, roll=sign * math.pi / 2, pivot=(x, shoulder, 0),
              move=(sign * 2, 0, 0))
        c.box((f"thigh.{side}", f"shin.{side}"), (at(f"thigh.{side}")[0] - 2, 0, -2), (4, hip, 4), (16, 48) if side == "L" else (0, 16), unfold=(4, 12, 4))
    c.save(path, im, bones)


def yard(path):
    """An original stadium: a floor with lines, walls, stands, goals."""
    import glb
    from PIL import Image, ImageDraw
    rng = random.Random(1)
    def grain(base, spread, size=64):
        im = Image.new("RGBA", (size, size))
        im.putdata([tuple(max(0, min(255, c + k)) for c in base) + (255,) for k in (rng.randrange(-spread, spread + 1) for _ in range(size * size))])
        return im
    s, X, Z = glb.Scene(), 16.83, 9.35
    brick = grain((150, 84, 62), 14); d = ImageDraw.Draw(brick)
    for row in range(8):
        d.line((0, row * 8, 63, row * 8), fill=(96, 88, 80, 255))
        for k in range(4): d.line((k * 16 + (row % 2) * 8, row * 8, k * 16 + (row % 2) * 8, row * 8 + 7), fill=(96, 88, 80, 255))
    s.material("floor", grain((88, 92, 100), 9)).material("line", Image.new("RGBA", (16, 16), (236, 236, 230, 255))).material("brick", brick)
    s.material("step", grain((128, 124, 118), 8)).material("post", Image.new("RGBA", (16, 16), (225, 225, 228, 255)))
    for i in range(-5, 5):  # several pieces, so that the light of near and far can differ
        for k in range(-3, 3):
            x0, x1, z0, z1 = i * 4.0, i * 4.0 + 4, k * 4.0, k * 4.0 + 4
            s.quad("floor", (x0, 0, z1), (x1, 0, z1), (x1, 0, z0), (x0, 0, z0), (3, 3), .95)
    def stripe(x0, z0, x1, z1): s.quad("line", (x0, .01, z1), (x1, .01, z1), (x1, .01, z0), (x0, .01, z0))
    stripe(-.06, -Z, .06, Z); stripe(-X, -Z, X, -Z + .12); stripe(-X, Z - .12, X, Z); stripe(-X, -Z, -X + .12, Z); stripe(X - .12, -Z, X, Z)
    for side in (-1, 1):
        s.box("brick", (-22, 0, min(side * 10.2, side * 10.8)), (22, 2.6, max(side * 10.2, side * 10.8)), 1.5)
        s.box("brick", (min(side * 20.2, side * 20.8), 0, -10.8), (max(side * 20.2, side * 20.8), 2.6, 10.8), 1.5)
        for n in range(4): s.box("step", (-22, 0, min(side * (11 + n * 1.4), side * (12.4 + n * 1.4))), (22, 2.8 + n * .7, max(side * (11 + n * 1.4), side * (12.4 + n * 1.4))), 2)
        gx = side * X
        for z in (-2.58, 2.58): s.box("post", (gx - .05, 0, z - .05), (gx + .05, 1.37, z + .05))
        s.box("post", (gx - .05, 1.32, -2.63), (gx + .05, 1.42, 2.63))
    s.save(path)


def new(kind, name, into):
    if not name.replace("-", "").replace("_", "").isalnum(): sys.exit("The name may have letters, digits, - and _.")
    at = (into or MODS) / name
    if at.exists(): sys.exit(f"{at} exists already.")
    at.mkdir(parents=True)
    title = name.replace("-", " ").replace("_", " ").title()
    content = {}
    player = lambda like, last, number, position: {"like": like, "last_name": last, "number": number, "position": position, "height": 72,
                                                   "stats": {"pace": 75, "shooting": 75, "skill": 75, "defence": 75, "strength": 75}}
    key = name.lower().replace("-", "_")
    if kind in ("team", "model"):
        content["players"] = {f"{key}_{i}": player(like, f"PLAYER {i}", n, pos) for i, (like, n, pos) in enumerate(
            (("BECKHAM", 7, "midfielder"), ("RONALDO", 9, "forward"), ("FERDINAND", 5, "defender"), ("DIDA", 1, "goalkeeper"), ("VIEIRA", 8, "midfielder")), 1)}
        content["teams"] = {key: {"like": "Brazil", "name": title.upper()[:20], "rating": 80, "players": list(content["players"]), "flag": "flag.png"}}
        flag_picture(name).save(at / "flag.png")
        if kind == "model":
            (at / "models").mkdir(); block_player(at / "models/body.glb")
            for p in content["players"].values(): p["model"] = "models/body.glb"; p["height"] = 64
    elif kind == "player":
        content["players"] = {key: player("BECKHAM", title.upper()[:20], 10, "forward")}
        content["teams"] = {f"{key}_team": {"like": "England", "name": title.upper()[:16] + " XI", "rating": 80, "players": [key, "RONALDO", "FERDINAND", "DIDA", "VIEIRA"]}}
    elif kind == "stadium":
        (at / "models").mkdir(); yard(at / "models/stadium.glb")
        content["stadiums"] = {key: {"like": "westway", "name": title.upper()[:24], "country": "RESTREET", "model": "models/stadium.glb"}}
    elif kind == "shirt":
        subprocess.run([sys.executable, str(Path(__file__).with_name("mod_content.py")), str(at / "shirt.png"), "--layer", str(play_layer())], check=True)
        content["players"] = {key: {**player("BECKHAM", title.upper()[:20], 10, "forward"), "shirt": "shirt.png"}}
        content["teams"] = {f"{key}_team": {"like": "England", "name": title.upper()[:16] + " XI", "rating": 80, "players": [key, "RONALDO", "FERDINAND", "DIDA", "VIEIRA"]}}
        print("shirt.png is the game's own art to paint over: share it only after it has become your own picture.")
    elif kind == "texture":
        content["tables"] = {}
        print(f"Next: ./restreet sdk list textures WORD, then ./restreet sdk picture {name} KEY (docs/sdk.md, Pictures).")
    elif kind == "rules":
        content["tables"] = {"xdbrulesets": {"1": {}}}
        print("Columns: ./restreet sdk show xdbrulesets")
    elif kind == "memory":
        content["memory"] = []
        print('Entries: {"address": "0x4c1234", "bytes": 4, "value": 1.5, "why": "..."} (docs/sdk.md, Memory)')
    (at / "mod.json").write_text(json.dumps({"name": title, "version": "0.1", "priority": 50}, indent=2) + "\n")
    if content: (at / "content.json").write_text(json.dumps(content, indent=2) + "\n")
    (at / "README.md").write_text(f"# {title}\n\nA mod for ReStreet 2.\n")
    print(at)


# --- look ---

def list_(what, word):
    word = (word or "").lower()
    if what == "textures":
        tsv = paths.HOME / "texture-catalog" / "catalog.tsv"
        if not tsv.is_file():
            subprocess.run([sys.executable, str(Path(__file__).with_name("texture_catalog.py")), str(paths.DISC / "layer0"), str(tsv.parent)], check=True, stdout=sys.stderr)
        for line in tsv.read_text().splitlines():
            if word in line.lower(): print(line)
        return
    if what == "files":
        for line in (play_layer() / "disc_manifest.tsv").read_text().splitlines():
            f = line.split("\t")
            if f[0] == "FILE" and word in f[4].lower(): print(f"{int(f[3]):>10}  {f[4]}")
        return
    db = database()
    if what == "players":
        for r in db.table("xdbplayerstat").rows:
            if r[0] < 800 and db.find("xdbplayer", r[0]):
                g = lambda c: db.get("xdbplayerstat", r, c)
                line = f"{r[0]:>4}  {g('first_name')} {g('last_name')}  number {g('jersey_number')}  pace {g('rating_7')} shooting {g('rating_8')} skill {g('rating_9')} defence {g('rating_10')} strength {g('rating_11')}"
                if word in line.lower(): print(line)
    elif what == "teams":
        for r in db.table("xdbteams").rows:
            line = f"{r[0]:>4}  {db.get('xdbteams', r, 'country_key')}"
            if word in line.lower(): print(line)
    elif what == "stadiums":
        for r in db.table("xdbvenues").rows:
            f = db.get("xdbvenues", r, "file")
            if r[15] and r[1] < 100 and word in f: print(f.removeprefix("stadium/").removesuffix(".big"))
    elif what == "tables":
        for n in db.names(): print(n)


def rows_of(db, table):
    cols = db.columns(table)
    for r in db.table(table).rows: yield {c: db.get(table, r, c) for c in cols}


def show(table, key):
    db = database()
    for row in rows_of(db, table):
        first = next(iter(row.values()))
        if key is None or str(first) == key: print(json.dumps(row))


def find(text):
    db = database()
    for table in db.names():
        try:
            for row in rows_of(db, table):
                hits = {c: v for c, v in row.items() if str(v).lower() == text.lower() or (not text.isdigit() and len(text) > 2 and text.lower() in str(v).lower())}
                if hits: print(table, next(iter(row.values())), hits)
        except (ValueError, KeyError, IndexError): continue


def get(name, out):
    import disc_layer
    Path(out).write_bytes(disc_layer.Layer(play_layer()).read(name.upper()))
    print(out)


def picture(mod, key):
    """The catalog's line and picture, twice as large, ready to repaint."""
    from PIL import Image
    index = paths.HOME / "texture-catalog" / "textures_index.tsv"
    if not index.is_file(): list_("textures", "\0")
    line = next((l for l in index.read_text().splitlines() if l.startswith(key.lower())), None)
    if line is None: sys.exit(f"no picture {key}; see ./restreet sdk list textures")
    k, w, h, _, _, rel = line.split("\t")
    to = mod_folder(mod) / "textures"; to.mkdir(exist_ok=True)
    im = Image.open(index.parent / rel); name = f"{k}-2x{'-a' if rel.endswith('-a.png') else ''}.png"
    im.resize((im.width * 2, im.height * 2), Image.LANCZOS).save(to / name)
    tsv = to / "textures_index.tsv"
    rows = tsv.read_text().splitlines() if tsv.is_file() else ["# key_hex\twidth\theight\tmtime_ns\tsize_bytes\trel_path"]
    tsv.write_text("\n".join([r for r in rows if not r.startswith(k)] + [f"{k}\t{w}\t{h}\t0\t0\t{name}"]) + "\n")
    print(f"{to / name}  ({w}x{h} in the game). It is the game's art until you have repainted it.")


# --- check, pack ---

def mod_folder(mod):
    p = Path(mod)
    return (p if p.is_dir() else MODS / mod).resolve()


def check(mod):
    target = mod_folder(mod) if mod else MODS
    if not target.is_dir(): sys.exit(f"no folder {target}")
    return subprocess.run([sys.executable, str(Path(__file__).with_name("restreet_mods.py")), str(target), "--check", "--base-layer", str(play_layer())]).returncode


def pack(mod):
    """A zip, unless a file of the mod is a file of the game."""
    folder = mod_folder(mod)
    if check(folder): return 1
    own = {}
    for p in folder.rglob("*"):
        if p.is_file() and not any(x.startswith(".") or x == "__pycache__" for x in p.relative_to(folder).parts): own[p.relative_to(folder)] = p
    sizes = {p.stat().st_size for p in own.values()}
    game = {hashlib.sha256(p.read_bytes()).hexdigest(): p for p in (paths.DISC / "layer0").rglob("*") if p.is_file() and p.stat().st_size in sizes}
    catalog = paths.HOME / "texture-catalog"
    from PIL import Image
    pictures = {hashlib.sha256(Image.open(p).convert("RGBA").tobytes()).hexdigest() for p in catalog.glob("*.png")} if catalog.is_dir() else set()
    bad = []
    for rel, p in own.items():
        if hashlib.sha256(p.read_bytes()).hexdigest() in game: bad.append(f"{rel}: a file of the game")
        if p.suffix.lower() == ".png" and hashlib.sha256(Image.open(p).convert("RGBA").tobytes()).hexdigest() in pictures: bad.append(f"{rel}: an unchanged picture of the game")
        if p.suffix.lower() in (".big", ".viv", ".ssh", ".ord", ".orl", ".bh"): bad.append(f"{rel}: a game archive or model; share what makes it instead")
    if bad:
        print("Not packed:\n  " + "\n  ".join(bad)); return 1
    out = Path(f"{folder.name}.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, p in sorted(own.items()): z.write(p, f"{folder.name}/{rel}")
    print(out)
    return 0


# --- shot ---

def shot(mods, out, team, stadium, frames, every, keep, renderer="classic", extra_env=()):
    """Merge the mods, start the game without a window, press through to a match, write PNG pictures (renderer gpu: the card path)."""
    import restreet_mods, restreet_play
    from PIL import Image
    base, out = play_layer(), Path(out).resolve()
    if not paths.EXE.is_file(): sys.exit("Run ./restreet setup GAME.iso first.")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=paths.HOME) as tmp:
        tmp = Path(tmp); (tmp / "mods").mkdir()
        for m in mods: shutil.copytree(mod_folder(m), tmp / "mods" / mod_folder(m).name)
        have = [n for m in (tmp / "mods").iterdir() if (m / "content.json").is_file() for n in json.loads((m / "content.json").read_text()).get("stadiums", {})]
        if stadium and stadium not in have: sys.exit(f"{stadium} is not a stadium of these mods ({', '.join(have)})")
        added = [n for m in sorted((tmp / "mods").iterdir()) for n in (json.loads((m / "content.json").read_text()).get("teams", {}) if (m / "content.json").is_file() else {})]
        report = restreet_mods.build(base, tmp / "mods", tmp / "layer", only_stadium=stadium) if mods else {}
        for warning in report.get("warnings", []):
            print(f"warning  {warning}", file=sys.stderr)
        layer = tmp / "layer" if mods else base
        presses, f = ["4200:start:30", "4600:cross:30", "5000:cross:30", "5400:cross:30", "5900:cross:20"], 6300
        if team:
            if team not in added: sys.exit(f"{team} is not a team of these mods ({', '.join(added)})")
            for _ in range(2 + len(added) - added.index(team)):  # the list starts at Brazil, the third; added teams are the last ones
                presses.append(f"{f}:left:8"); f += 40
        f += 60; presses.append(f"{f}:cross:20")
        presses += [f"{f + 500}:cross:20", f"{f + 1000}:cross:20"]
        start = f + 1300
        (tmp / "game").mkdir(); (tmp / "frames").mkdir()
        cmd = [str(paths.EXE), str(next(paths.DISC.rglob("SLES_537.97"))), "--disc", str(layer), "--patches", str(base / "fe-table.patches"), "--memcard", str(tmp / "card.ps2"),
               "--game-dir", str(tmp / "game"), "--no-record", "--frames", str(start + frames), "--frames-dir", str(tmp / "frames"), "--frame-every", "1000000"]
        if (layer / "layer.patches").is_file(): cmd += ["--patches", str(layer / "layer.patches")]
        for p in presses: cmd += ["--press", p]
        shots = [f - 80, *range(start, start + frames, every)]
        for s in shots: cmd += ["--frame-at", str(s)]
        for d in ("ee-live", "vu-live"): (paths.HOME / "live" / d).mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PS2_", "FS2_"))}
        env.update(restreet_play.RUNTIME_ENV, PS2_SCALE="2", PS2_SCENE="3", PS2_EE_LIVE=str(paths.HOME / "live/ee-live"), PS2_VU_LIVE=str(paths.HOME / "live/vu-live"))
        if renderer == "gpu": env.update(restreet_play.GPU_RENDERER_ENV)
        if report.get("texture_overrides"): env["PS2_TEX_OVERRIDE_DIR"] = str(layer / "textures")
        env.update(kv.split("=", 1) for kv in extra_env)  # --env NAME=VALUE: measuring switches of the engine
        with (out / "game.log").open("w") as log: code = subprocess.run(cmd, env=env, cwd=paths.EXE.parent, stdout=log, stderr=log, timeout=900).returncode
        made = []
        for p in sorted((tmp / "frames").glob("*.ppm")):
            Image.open(p).save(out / (p.stem + ".png")); made.append(p.stem + ".png")
        sheet = [Image.open(out / m).resize((480, 360)) for m in made[:12]]
        if sheet:
            im = Image.new("RGB", (480 * min(4, len(sheet)), 360 * ((len(sheet) + 3) // 4)))
            for i, s in enumerate(sheet): im.paste(s, (i % 4 * 480, i // 4 * 360))
            im.save(out / "sheet.png")
        if keep: shutil.copytree(tmp / "layer", out / "layer", dirs_exist_ok=True)
    print(json.dumps({"exit": code, "pictures": made, "sheet": str(out / "sheet.png"), "log": str(out / "game.log"), "teams": added}))
    return 0 if code == 0 and made else 1


def schema():
    text = {"type": "string", "minLength": 1, "maxLength": 20}; free = {"type": "object", "additionalProperties": {"type": ["integer", "string", "number"]}}
    who = {"type": ["string", "integer"], "description": "last name, FIRST LAST, or id; a player of a mod by its key"}
    stat = {"type": "integer", "minimum": 0, "maximum": 99}
    print(json.dumps({"$schema": "https://json-schema.org/draft/2020-12/schema", "title": "ReStreet 2 content.json", "type": "object", "additionalProperties": False, "properties": {
        "players": {"type": "object", "additionalProperties": {"type": "object", "required": ["like"], "additionalProperties": False, "properties": {
            "like": who, "last_name": text, "first_name": text, "number": {"type": "integer", "minimum": 1, "maximum": 99}, "height": {"type": "integer", "minimum": 48, "maximum": 120},
            "position": {"enum": ["goalkeeper", "defender", "midfielder", "forward"]}, "model": {"type": "string"}, "shirt": {"type": "string"},
            "stats": {"type": "object", "additionalProperties": False, "properties": {s: stat for s in ("pace", "shooting", "skill", "defence", "strength")}},
            "stat_columns": free, "look_columns": free}}},
        "teams": {"type": "object", "additionalProperties": {"type": "object", "required": ["like", "players"], "additionalProperties": False, "properties": {
            "like": who, "name": text, "rating": stat, "players": {"type": "array", "minItems": 5, "maxItems": 5, "items": who, "description": "the fourth keeps goal"},
            "flag": {"type": "string"}, "columns": free}}},
        "stadiums": {"type": "object", "additionalProperties": {"type": "object", "required": ["model"], "additionalProperties": False, "properties": {
            "like": {"type": "string"}, "replaces": {"type": "string"}, "name": {"type": "string", "maxLength": 24}, "country": {"type": "string", "maxLength": 24},
            "model": {"type": "string"}, "files": {"type": "object", "additionalProperties": {"type": "string"}}, "columns": free,
            "movers": {"type": "object", "description": "scene parts that travel: GLB nodes named mover:NAME, modelled at the first point; at most the frame's moving zones (Westway 3)",
                       "additionalProperties": {"type": "object", "required": ["path", "speed"], "additionalProperties": False, "properties": {
                "path": {"type": "array", "minItems": 2, "items": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}, "description": "points in metres, the GLB's axes"},
                "speed": {"type": "number", "exclusiveMinimum": 0, "description": "metres per second"},
                "wait": {"type": ["number", "array"], "items": {"type": "number", "minimum": 0}, "description": "seconds at each point"}}}}}}},
        "tables": {"type": "object", "additionalProperties": {"type": "object", "additionalProperties": free}},
        "memory": {"type": "array", "items": {"type": "object", "required": ["address", "value"], "additionalProperties": False, "properties": {
            "address": {"type": ["string", "integer"]}, "bytes": {"enum": [1, 2, 4]}, "value": {"type": "number"}, "why": {"type": "string"}}}}}}, indent=1))


def main(argv=None):
    if not (argv or sys.argv[1:]): print(__doc__); return 0
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("new"); p.add_argument("kind", choices=KINDS); p.add_argument("name"); p.add_argument("--into", type=Path)
    p = sub.add_parser("check"); p.add_argument("mod", nargs="?")
    p = sub.add_parser("shot"); p.add_argument("mods", nargs="*"); p.add_argument("--out", required=True); p.add_argument("--team"); p.add_argument("--stadium")
    p.add_argument("--frames", type=int, default=600); p.add_argument("--every", type=int, default=100); p.add_argument("--keep-layer", action="store_true")
    p.add_argument("--renderer", choices=("classic", "gpu"), default="classic")
    p.add_argument("--env", action="append", default=[], metavar="NAME=VALUE", help="an engine switch for this run (repeatable)")
    p = sub.add_parser("list"); p.add_argument("what", choices=("players", "teams", "stadiums", "tables", "files", "textures")); p.add_argument("word", nargs="?")
    p = sub.add_parser("show"); p.add_argument("table"); p.add_argument("id", nargs="?")
    p = sub.add_parser("find"); p.add_argument("text")
    p = sub.add_parser("get"); p.add_argument("file"); p.add_argument("out")
    p = sub.add_parser("picture"); p.add_argument("mod"); p.add_argument("key")
    p = sub.add_parser("pack"); p.add_argument("mod")
    sub.add_parser("schema")
    p = sub.add_parser("rig"); p.add_argument("out", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "rig":
        import rig
        rig.template(a.out, rig.load()); print(a.out); return 0
    if a.cmd == "new": return new(a.kind, a.name, a.into)
    if a.cmd == "check": return check(a.mod)
    if a.cmd == "shot": return shot(a.mods, a.out, a.team, a.stadium, a.frames, a.every, a.keep_layer, a.renderer, a.env)
    if a.cmd == "list": return list_(a.what, a.word)
    if a.cmd == "show": return show(a.table, a.id)
    if a.cmd == "find": return find(a.text)
    if a.cmd == "get": return get(a.file, a.out)
    if a.cmd == "picture": return picture(a.mod, a.key)
    if a.cmd == "pack": return pack(a.mod)
    return schema()


if __name__ == "__main__":
    sys.exit(main())
