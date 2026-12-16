#!/usr/bin/env python3
"""Create the player's save card once, by running the game's own first-run flow unattended.

FS2 shows save prompts only on an empty memory card. With a card that holds an autosave
profile it boots title -> main menu with no prompts (2026-12-01). This tool:
  - does nothing if CARD already exists;
  - otherwise runs the game headless on a temporary card with scripted input:
      title -> Save Type: Autosave -> format Yes -> Yes -> initial save -> main menu,
      then Options -> Options -> Audio / Video -> Widescreen On -> Accept -> Done (saves),
    checks that the game wrote the card, and moves it to CARD atomically.

The Done step needs an Options list without the "save changes?" popup, i.e. a disc or override
layer that includes tools/apt/edits/options_list_autosave.py (`--disc`).

  restreet_first_run.py --card ~/.local/share/restreet/card.ps2 --exe PS2RUN --elf SLES_537.97 --disc DISC
      [--patches FILE] [--no-widescreen] [--timeout 600]

Prints one JSON line. Exit 0 when CARD exists afterwards.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Frames observed on the PAL50 boot (2026-11-29 .. 12-01). The main menu appears at ~7000 after the
# initial save; the Options route then runs 1950 frames later than from a plain boot.
FIRST_RUN = ["4200:start:30", "4600:left:10", "4900:cross:10", "5300:down:10", "5500:cross:10",
             "6000:down:10", "6200:cross:10"]
WIDESCREEN_ON_AND_SAVE = ["7150:down:10", "7210:down:10", "7270:down:10", "7330:down:10", "7450:cross:20",
                          "7650:cross:20", "7850:down:10", "7950:cross:20",           # -> Audio / Video
                          "8250:down:10", "8400:down:10", "8550:down:10", "8700:down:10", "8850:down:10",
                          "9000:right:10", "9150:cross:20",                           # Widescreen On, Accept
                          "9400:start:20"]                                            # Done -> save
CARD_USE = re.compile(r"card use so far: (\d+) page reads, (\d+) page writes")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--card", required=True)
    ap.add_argument("--exe", required=True)
    ap.add_argument("--elf", required=True)
    ap.add_argument("--disc", required=True)
    ap.add_argument("--patches")
    ap.add_argument("--cwd", help="working directory for the runtime (default: the executable's directory)")
    ap.add_argument("--env", action="append", default=[], help="KEY=VALUE runtime setting (repeatable)")
    ap.add_argument("--live-cache", help="directory for code the runtime compiles on the fly (ee-live, vu-live); "
                    "default: a temporary one. Reuse the game's normal cache to make the first run faster")
    ap.add_argument("--no-widescreen", action="store_true")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--progress", action="store_true", help="stream preparation frame counts before the JSON result")
    ap.add_argument("--keep-work", help="keep the temporary run directory here (diagnostics)")
    a = ap.parse_args(argv)
    card = Path(a.card).expanduser().resolve()
    if card.exists():
        print(json.dumps({"ok": True, "action": "none", "card": str(card)}))
        return 0
    presses = FIRST_RUN + ([] if a.no_widescreen else WIDESCREEN_ON_AND_SAVE)
    frames = int(presses[-1].split(":")[0]) + 900
    work = Path(tempfile.mkdtemp(prefix="restreet-first-run-"))
    try:
        for d in ("home", "xdg", "game"):
            (work / d).mkdir()
        argv_ = [a.exe, a.elf, "--disc", a.disc, "--game-dir", str(work / "game"), "--memcard", str(work / "card.ps2"),
                 "--frames", str(frames)]
        if a.patches:
            argv_ += ["--patches", a.patches]
        for p in presses:
            argv_ += ["--press", p]
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PS2_", "FS2_"))}
        for kv in a.env:
            k, _, v = kv.partition("=")
            env[k] = v
        env.update(HOME=str(work / "home"), XDG_CONFIG_HOME=str(work / "xdg"), XDG_CACHE_HOME=str(work / "xdg"))
        live = Path(a.live_cache).expanduser() if a.live_cache else work
        for name, var in (("ee-live", "PS2_EE_LIVE"), ("vu-live", "PS2_VU_LIVE")):
            (live / name).mkdir(parents=True, exist_ok=True)
            env[var] = str(live / name)  # without these the runtime stops at the first code it has not compiled
        if os.environ.get("FS2_RUNNER_PRIVATE_DISPLAY"):
            env["FS2_RUNNER_PRIVATE_DISPLAY"] = os.environ["FS2_RUNNER_PRIVATE_DISPLAY"]
        t0 = time.monotonic()
        if a.progress: env["PS2_PREPARE_PROGRESS"] = "1"
        with open(work / "game.log", "wb") as log:
            try:
                rc = subprocess.run(argv_, cwd=a.cwd or str(Path(a.exe).resolve().parent), env=env, stdout=None if a.progress else log,
                                    stderr=log, timeout=a.timeout).returncode
            except subprocess.TimeoutExpired:
                rc = "timeout"
        text = (work / "game.log").read_text(errors="replace")
        uses = CARD_USE.findall(text)
        writes = int(uses[-1][1]) if uses else 0
        made = (work / "card.ps2").exists() and (work / "card.ps2").stat().st_size > 0
        # The first-run flow alone writes 2,862 pages; saving options after it brings it to 5,324.
        need = 2000 if a.no_widescreen else 4000
        ok = rc == 0 and made and writes >= need
        result = {"ok": ok, "action": "created" if ok else "failed", "card": str(card), "game_exit": rc,
                  "card_page_writes": writes, "wall_s": round(time.monotonic() - t0, 1)}
        if ok:
            card.parent.mkdir(parents=True, exist_ok=True)
            tmp = card.with_suffix(card.suffix + ".tmp")
            shutil.copyfile(work / "card.ps2", tmp)
            os.replace(tmp, card)
        print(json.dumps(result))
        return 0 if ok else 1
    finally:
        if a.keep_work:
            shutil.copytree(work, a.keep_work, dirs_exist_ok=True)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
