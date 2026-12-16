#!/usr/bin/env python3
"""Compile the game's on-the-fly code before the player's first match, so that the match does not stop for it.

Plays one unattended match start without a window (title -> Play Now -> kick-off) with the player's layer, a *copy*
of the save card and the player's live-code caches (and graphics driver shader cache). Repeats it, at most --passes
times, if live compilation was still pending at exit. Older runners repeat when a pass compiled new code.

  restreet_warm_up.py --exe PS2RUN --elf ELF --disc LAYER --card card.ps2 --live-cache DIR --cwd ROOT [--patches F]

Prints one JSON line. Writes DIR/warm-up.json when it succeeded; `needed()` compares it with the executable.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROUTE = ["5500:start:30", "6100:cross:20", "6800:cross:20", "7500:cross:20", "8200:cross:20", "8900:cross:20"]
FRAMES = 11900          # the match is running from about 10,000
SCALE = "2"             # the launcher's default resolution, so its graphics programs are made too
NEW_CODE = re.compile(r"^\[(?:ee|vu)-live [^\]]*\] (?:switched in|\d+ new vector programs compiled)", re.M)


def new_code(log_text: str) -> int:
    """Number of times a run switched in code it had to compile."""
    return len(NEW_CODE.findall(log_text))


def needs_another_pass(log_text: str) -> bool:
    # A late job may still be queued even when nothing switched in this pass.
    if "[prepare] cache incomplete" in log_text: return True
    if "[prepare] cache complete" in log_text: return False
    return new_code(log_text) > 0


def stamp(exe: str | Path) -> str:
    with Path(exe).open("rb") as f:
        h = hashlib.file_digest(f, "sha256")
    h.update(json.dumps([ROUTE, FRAMES, SCALE, os.environ.get("PS2_LIVE_AVX2", "")]).encode())
    return h.hexdigest()


def needed(exe: str | Path, live: Path) -> bool:
    try:
        record = json.loads((live / "warm-up.json").read_text())
        ext = {"win32": ".dll", "darwin": ".dylib"}.get(sys.platform, ".so")
        libraries = all(any(p.is_file() for p in (live / d).glob("*" + ext)) for d in ("ee-live", "vu-live"))
        return not (libraries and record["stamp"] == stamp(exe))
    except (OSError, ValueError, KeyError, TypeError):
        return True


def run_pass(a, work: Path, live: Path):
    for d in ("home", "xdg", "game"):
        (work / d).mkdir(parents=True)
    shutil.copyfile(a.card, work / "card.ps2")
    cmd = [a.exe, a.elf, "--disc", a.disc, "--game-dir", str(work / "game"), "--memcard", str(work / "card.ps2"),
           "--frames", str(a.frames)]
    if a.patches:
        cmd += ["--patches", a.patches]
    for p in ROUTE:
        cmd += ["--press", p]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PS2_", "FS2_"))}
    env.update(kv.split("=", 1) for kv in a.env)
    env["PS2_SCALE"] = SCALE
    env["PS2_PREPARE_CACHE"] = "1"
    # The driver's shader cache is the player's own; nothing else of theirs is touched.
    shaders = env.get("MESA_SHADER_CACHE_DIR") or env.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    env.update(HOME=str(work / "home"), XDG_CONFIG_HOME=str(work / "xdg"), XDG_CACHE_HOME=str(work / "xdg"),
               MESA_SHADER_CACHE_DIR=shaders)
    for name, var in (("ee-live", "PS2_EE_LIVE"), ("vu-live", "PS2_VU_LIVE")):
        (live / name).mkdir(parents=True, exist_ok=True)
        env[var] = str(live / name)
    if os.environ.get("FS2_RUNNER_PRIVATE_DISPLAY"):
        env["FS2_RUNNER_PRIVATE_DISPLAY"] = os.environ["FS2_RUNNER_PRIVATE_DISPLAY"]
    if a.progress: env["PS2_PREPARE_PROGRESS"] = "1"
    with open(work / "game.log", "wb") as out:
        try:
            rc = subprocess.run(cmd, cwd=a.cwd, env=env, stdout=None if a.progress else out, stderr=out,
                                timeout=a.timeout).returncode
        except subprocess.TimeoutExpired:
            rc = "timeout"
    return rc, (work / "game.log").read_text(errors="replace")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("exe", "elf", "disc", "card", "live-cache", "cwd"):
        ap.add_argument("--" + name, required=True)
    ap.add_argument("--patches")
    ap.add_argument("--env", action="append", default=[], help="KEY=VALUE runtime setting (repeatable)")
    ap.add_argument("--frames", type=int, default=FRAMES)
    ap.add_argument("--passes", type=int, default=2)
    ap.add_argument("--timeout", type=int, default=600, help="seconds per pass")
    ap.add_argument("--progress", action="store_true", help="stream preparation frame counts before the JSON result")
    ap.add_argument("--keep-work", help="keep the run directories here (diagnostics)")
    a = ap.parse_args(argv)
    live = Path(a.live_cache).expanduser().resolve()
    passes, t0 = [], time.monotonic()
    for i in range(a.passes):
        if a.progress and i: print(f"[pass] {i + 1}", flush=True)
        work = Path(tempfile.mkdtemp(prefix="restreet-warm-up-"))
        try:
            rc, log_text = run_pass(a, work, live)
        finally:
            if a.keep_work:
                shutil.copytree(work, Path(a.keep_work) / f"pass{i}", dirs_exist_ok=True)
            shutil.rmtree(work, ignore_errors=True)
        passes.append({"game_exit": rc, "compiled": new_code(log_text)})
        if rc != 0 or not needs_another_pass(log_text):
            break
    ok = all(p["game_exit"] == 0 for p in passes)
    if ok:
        tmp = live / "warm-up.json.tmp"
        tmp.write_text(json.dumps({"stamp": stamp(a.exe), "passes": passes}))
        os.replace(tmp, live / "warm-up.json")
    print(json.dumps({"ok": ok, "passes": passes, "wall_s": round(time.monotonic() - t0, 1)}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
