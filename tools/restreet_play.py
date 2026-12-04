#!/usr/bin/env python3
"""ReStreet launcher: prepare once, then play.

On every start it makes sure, in DATA_DIR (default ~/.local/share/restreet):
  1. layers/  two FE.VIV override layers built from the player's extracted disc
       setup: Options list without Save / Load and save prompts (options_list_autosave.py)
       play:  the same, plus PAL60 applied whenever the main menu loads (main_menu_applies_pal60.py)
     (rebuilt only when the disc manifest or an edit script changes);
  2. card.ps2  the save card, created unattended by tools/restreet_first_run.py on first launch
     (autosave profile, widescreen on), so the game never shows save prompts;
  3. live/    code compiled on the fly, prepared by tools/restreet_warm_up.py on the first launch and after a
     runtime update, so the first match does not stop for it (skip with --no-warm-up);
  4. keys.ini  created by the runtime; on the first launch PS2_SCALE=2 makes 2x the stored default.
     (--dump-textures records the textures of this session in DATA_DIR/texture-dump, without texture packs;
     tools/restreet_remaster.py turns that and the disc into the pack mods/remaster)
  5. mods/NAME/  content packs (tools/restreet_mods.py), merged into layers/modded over the play layer (--no-mods).
Then it starts the game in a window with the play layer, the card and the live-code caches.

  restreet_play.py --exe PS2RUN --elf SLES_537.97 --disc EXTRACTED_DISC --cwd RUNTIME_ROOT [--data-dir DIR]
      [--frames N --press F:BTN:LEN ...]   (bounded test runs)   [--dry-run]

The extracted disc comes from `ps2_disc_toolkit extract` and is only read. Prints JSON progress lines.
"""
from __future__ import annotations

import argparse
import atexit
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import restreet_mods  # noqa: E402
import restreet_online  # noqa: E402
import restreet_lobby  # noqa: E402
import restreet_warm_up  # noqa: E402

TOOLS = Path(__file__).resolve().parent
EDITS = TOOLS / "apt" / "edits"
LAYERS = {
    "setup": [("f_MAIN_i_0300.big", EDITS / "options_list_autosave.py")],
    "play": [("f_MAIN_i_0100.big", EDITS / "main_menu_applies_pal60.py"),
             ("f_MAIN_i_0300.big", EDITS / "options_list.py"),
             ("f_GAME_i_0100.big", EDITS / "menu_prompts.py")],
}
# Settings the current runtime candidate needs (tools/agent/presets.json "reverse").
RUNTIME_ENV = {"PS2_THREADS": "1", "PS2_IOP_BLOCKS": "1", "PS2_NO_VU_THREAD": "1",
               "PS2_VIF1_SCHEDULED_CONTINUATION": "1", "PS2_TRANSLATED_FBRST_RETURN": "1"}
DEFAULT_SCALE = "2"
# Picture effects of the runtime (docs/experiments/graphics.md): bits of PS2_SCENE; "distance" is PS2_TAPS
SCENE_BITS = {"color": 1, "glow": 2, "shadows": 4}
DEFAULT_GRAPHICS = "color,glow"
WINDOW_TITLE = "ReStreet 2"


def graphics_env(choice: str) -> dict:
    names = {n for n in choice.split(",") if n and n != "off"}
    unknown = names - set(SCENE_BITS) - {"distance"}
    if unknown:
        raise ValueError(f"unknown graphics effect: {', '.join(sorted(unknown))}")
    env = {"PS2_SCENE": str(sum(SCENE_BITS[n] for n in names if n in SCENE_BITS))}
    if "distance" in names:
        env["PS2_TAPS"] = "4"
    return env


def player_env(multitap: bool, keyboard_player: bool) -> dict:
    """Up to four players: controller 1 in port 1, controllers 2 to 4 in a multitap in port 2 (docs/experiments/local-player-slot-audit.md)."""
    env = {}
    if multitap:
        env["PS2_MULTITAP"] = "1"
    if keyboard_player:
        env["PS2_KEYBOARD_PLAYER"] = "1"
    return env


def log(**kw):
    print(json.dumps(kw), flush=True)


def stamp(disc: Path, screens) -> str:
    h = hashlib.sha256((disc / "disc_manifest.tsv").read_bytes())
    for name, script in screens:
        h.update(name.encode()); h.update(script.read_bytes())
    for code in [*sorted(EDITS.glob("*.py")), TOOLS / "apt" / "make_fe_override_layer.py", TOOLS / "apt" / "movie.py", TOOLS / "title_art.py"]:  # (edits run one another)
        h.update(code.read_bytes())
    return h.hexdigest()


def ensure_layer(kind: str, disc: Path, data: Path) -> Path:
    screens = LAYERS[kind]
    out = data / "layers" / kind
    want = stamp(disc, screens)
    if (out / "stamp").exists() and (out / "stamp").read_text() == want:
        return out
    tmp = data / "layers" / f".{kind}.new"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(TOOLS / "apt" / "make_fe_override_layer.py"), str(disc), str(tmp)]
    for name, script in screens:
        cmd += ["--screen", f"{name}={script}"]
    if kind == "play":
        cmd.append("--title-art")
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    (tmp / "stamp").write_text(want)
    # The layer's manifest names its own files by absolute path; rewrite them for the final location.
    m = (tmp / "disc_manifest.tsv").read_text().replace(str(tmp), str(out))
    (tmp / "disc_manifest.tsv").write_text(m)
    shutil.rmtree(out, ignore_errors=True)
    os.replace(tmp, out)
    log(step="layer", kind=kind, built=True)
    return out


def default_scale_in_keys(keys: Path) -> bool:
    """Make 2x the stored resolution unless the player already chose one (an uncommented `scale =` line).
    The runtime writes keys.ini with `# scale = 1` commented out and does not store PS2_SCALE."""
    if not keys.exists():
        return False
    lines = keys.read_text().splitlines(keepends=True)
    if any(l.lstrip().startswith("scale") and "=" in l for l in lines):
        return False
    for i, l in enumerate(lines):
        if l.strip().startswith("# scale ="):
            lines[i] = f"scale = {DEFAULT_SCALE}\n"
            keys.write_text("".join(lines))
            return True
    keys.write_text("".join(lines) + f"\nscale = {DEFAULT_SCALE}\n")
    return True


def announce_codes(a, say):
    """Opens the host's port on the router when it can (closed again when the launcher ends) and says the codes to share."""
    public = a.public_ip
    if not a.no_upnp:
        router, found = restreet_lobby.open_port(a.host, say=say)
        if router:
            atexit.register(router.close)
            say(f"The router opened port {a.host} (TCP and UDP) until the game ends")
            if found and not restreet_lobby.reachable_from_internet(found):
                say(f"The router's internet address {found} is shared by your provider: players on the internet cannot reach "
                    "this computer (docs/online.md, Shared addresses)")
            public = public or found
        else:
            say(f"No router answered: open port {a.host} (TCP and UDP) on it yourself for players on the internet")
    if public and restreet_lobby.reachable_from_internet(public):
        say(f"Code for players on the internet: {restreet_lobby.encode(public, a.host)}")
    elif not public:
        say("Internet code unknown: give --public-ip YOUR_ADDRESS")
    say(f"Code for players on this network: {restreet_lobby.encode(restreet_lobby.local_ip(), a.host)}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exe", required=True); ap.add_argument("--elf", required=True)
    ap.add_argument("--disc", required=True, help="extracted disc folder (read only)")
    ap.add_argument("--cwd", required=True, help="runtime root directory")
    ap.add_argument("--data-dir", default="~/.local/share/restreet")
    ap.add_argument("--gpu-lock", default="",
                    help="shared GPU lock, so the game never runs at the same time as a runner job ('' to skip)")
    ap.add_argument("--frames", type=int, help="stop after N frames (tests)")
    ap.add_argument("--press", action="append", default=[], help="scripted input F:BTN:LEN (tests)")
    ap.add_argument("--frames-dir", help="capture frames here (tests; changes window threading)")
    ap.add_argument("--frame-every", type=int, default=0)
    ap.add_argument("--widescreen", action="store_true", help="present the game's widescreen output at 16:9")
    ap.add_argument("--graphics", default=None, metavar="LIST",
                    help="picture effects: any of color,glow,shadows,distance, or off, for this run instead of the choices in the game's Options > Graphics ("
                         "shadows darkens creases and shows little at play distance; distance sharpens far ground and costs the most)")
    ap.add_argument("--no-multitap", action="store_true", help="two players only: no multitap in controller port 2")
    ap.add_argument("--keyboard-player", action="store_true", help="the keyboard is player 1 alone; controllers start at player 2")
    ap.add_argument("--no-mods", action="store_true", help="ignore DATA_DIR/mods")
    ap.add_argument("--dump-textures", action="store_true", help="record this session's textures for restreet_remaster.py")
    ap.add_argument("--no-warm-up", action="store_true", help="do not prepare on-the-fly code before playing")
    ap.add_argument("--host", nargs="?", type=int, const=restreet_online.DEFAULT_PORT, metavar="PORT",
                    help=f"host an online game (TCP and UDP port, default {restreet_online.DEFAULT_PORT}); docs/online.md")
    ap.add_argument("--join", metavar="CODE|ADDRESS[:PORT]", help="join the online game with the host's code (or address)")
    ap.add_argument("--no-upnp", action="store_true", help="online (host): do not ask the router to open the port")
    ap.add_argument("--public-ip", metavar="IP", help="online (host): your internet address, for the code, when the router does not say it")
    ap.add_argument("--computers", type=int, default=2, help="online: computers in the game, the host's included (2 to 4)")
    ap.add_argument("--players", type=int, default=1, help="online: players on this computer (each with a controller)")
    ap.add_argument("--delay", type=int, help="online (host): input delay in frames (default: from the round trip)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    try:
        a.exe = str(Path(a.exe).expanduser().resolve(strict=True))
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as e:
        log(step="runtime", error=str(e)); return 2
    try:
        graphics = graphics_env(a.graphics if a.graphics is not None else DEFAULT_GRAPHICS)
    except ValueError as e:
        log(step="graphics", error=str(e)); return 2
    disc = Path(a.disc).expanduser().resolve()
    data = Path(a.data_dir).expanduser().resolve()
    data.mkdir(parents=True, exist_ok=True)
    for d in ("game", "live/ee-live", "live/vu-live"):
        (data / d).mkdir(parents=True, exist_ok=True)

    lock = None
    if a.gpu_lock and not a.dry_run:
        lock = open(Path(a.gpu_lock).expanduser(), "a+")
        fcntl.flock(lock, fcntl.LOCK_EX)

    setup = ensure_layer("setup", disc, data)
    play = ensure_layer("play", disc, data)
    card = data / "card.ps2"
    if not card.exists():
        log(step="first-run", status="creating save card (about a minute)")
        cmd = [sys.executable, str(TOOLS / "restreet_first_run.py"), "--card", str(card), "--exe", a.exe,
               "--elf", a.elf, "--disc", str(setup), "--patches", str(setup / "fe-table.patches"), "--cwd", a.cwd,
               "--live-cache", str(data / "live")]
        for k, v in RUNTIME_ENV.items():
            cmd += ["--env", f"{k}={v}"]
        if not a.dry_run:
            r = subprocess.run(cmd, capture_output=True, text=True)
            log(step="first-run", result=r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-300:])
            if r.returncode != 0:
                return 2

    if not a.no_warm_up and restreet_warm_up.needed(a.exe, data / "live"):
        log(step="warm-up", status="preparing game code, once after install or update (a few minutes)")
        cmd = [sys.executable, str(TOOLS / "restreet_warm_up.py"), "--exe", a.exe, "--elf", a.elf, "--disc", str(play),
               "--patches", str(play / "fe-table.patches"), "--card", str(card), "--live-cache", str(data / "live"),
               "--cwd", a.cwd]
        for k, v in RUNTIME_ENV.items():
            cmd += ["--env", f"{k}={v}"]
        if not a.dry_run:  # a failed warm-up only means stutter: play anyway
            r = subprocess.run(cmd, capture_output=True, text=True)
            log(step="warm-up", result=r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-300:])

    env = {k: v for k, v in os.environ.items() if not k.startswith(("PS2_", "FS2_"))}
    env.update(RUNTIME_ENV)
    env.update(graphics)
    if a.graphics is None:
        env["PS2_GRAPHICS_FILE"] = str(data / "graphics.ini")
    env["PS2_WINDOW_TITLE"] = WINDOW_TITLE
    env.update(player_env(not a.no_multitap, a.keyboard_player))
    env.update(PS2_EE_LIVE=str(data / "live" / "ee-live"), PS2_VU_LIVE=str(data / "live" / "vu-live"))
    if os.environ.get("FS2_RUNNER_PRIVATE_DISPLAY"):
        env["FS2_RUNNER_PRIVATE_DISPLAY"] = os.environ["FS2_RUNNER_PRIVATE_DISPLAY"]
    keys = data / "keys.ini"
    first_session = not keys.exists()
    if first_session:
        env["PS2_SCALE"] = DEFAULT_SCALE  # keys.ini does not exist yet; it is set there after this session
    elif not a.dry_run and default_scale_in_keys(keys):
        log(step="keys", scale=DEFAULT_SCALE)
    game_layer, mods = play, data / "mods"
    if not a.no_mods and mods.is_dir() and any(mods.iterdir()):
        try:
            off = restreet_mods.switches(mods, data / "mods.list")
            env["PS2_MODS_FILE"] = str(data / "mods.list")
            report = restreet_mods.build(play, mods, data / "layers" / "modded", off)
            game_layer = data / "layers" / "modded"
            if report["texture_overrides"] and not a.dump_textures:
                env["PS2_TEX_OVERRIDE_DIR"] = str(game_layer / "textures")
            log(step="mods", **report)
        except (OSError, ValueError) as e:  # the player should know rather than play without the mod
            log(step="mods", errors=getattr(e, "errors", [str(e)]),
                hint="fix the pack (docs/modding.md), add .off to its folder name, or use --no-mods")
            return 2
    if a.dump_textures:
        (data / "texture-dump").mkdir(exist_ok=True)
        env["PS2_TEX_DUMP"] = str(data / "texture-dump")
    online = None
    if a.host is not None or a.join:
        if a.host is not None and a.join:
            log(step="online", error="--host or --join, not both"); return 2
        if a.join and restreet_lobby.decode(a.join):
            found = restreet_lobby.decode(a.join)
            a.join = f"{found[0]}:{found[1]}"
        if a.dry_run:
            online = {"env": restreet_online.net_env("host" if a.join is None else "join", 0 if a.join is None else 1,
                                                     dict(computers=a.computers, port=a.host or 0, delay=a.delay or 3, token=1, owners="0,1,-,-"), a.join or ""),
                      "card": None, "rtc": 0}
        else:
            game = restreet_online.game_identity(Path(a.elf), game_layer)
            engine = restreet_online.engine_identity(Path(a.exe))
            say = lambda text: log(step="online", status=text)
            try:
                if a.join:
                    online = restreet_online.join_meeting(a.join, a.players, game, engine, say=say)
                else:
                    announce_codes(a, say)
                    online = restreet_online.host_meeting(a.host, a.computers, a.players, game, engine, card, delay=a.delay, say=say)
            except (restreet_online.MeetingError, OSError) as e:
                log(step="online", error=str(e)); return 2
        # The game plays with a copy of the host's card, so every computer starts from the same one; your own card is not changed.
        session = data / "online"
        session.mkdir(exist_ok=True)
        card = session / "card.ps2"
        if online["card"] is not None:
            card.write_bytes(online["card"])
        else:
            card.unlink(missing_ok=True)
        env.update(online["env"])
        env.update({k: v for k, v in os.environ.items() if k.startswith("PS2_NET_TEST_")})
    cmd = [a.exe, a.elf, "--disc", str(game_layer), "--patches", str(play / "fe-table.patches"),
           "--memcard", str(card), "--game-dir", str(data / "game"), "--window"]
    if online:
        cmd += ["--rtc", str(online["rtc"])]
    if (game_layer / "layer.patches").is_file():
        cmd += ["--patches", str(game_layer / "layer.patches")]
    if a.widescreen:
        cmd.append("--widescreen")
    if a.frames:
        cmd += ["--frames", str(a.frames)]
    if a.frames_dir:
        cmd += ["--frames-dir", a.frames_dir]
        if a.frame_every:
            cmd += ["--frame-every", str(a.frame_every)]
    for p in a.press:
        cmd += ["--press", p]
    log(step="play", command=cmd, scale_default=env.get("PS2_SCALE"))
    if a.dry_run:
        return 0
    rc = subprocess.run(cmd, cwd=a.cwd, env=env).returncode
    if first_session and default_scale_in_keys(keys):
        log(step="keys", scale=DEFAULT_SCALE)
    log(step="exit", game_exit=rc)
    return rc


if __name__ == "__main__":
    sys.exit(main())
