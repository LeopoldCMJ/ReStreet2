#!/usr/bin/env python3
"""How smoothly a match plays on this computer, with each renderer: ./restreet bench [--scale 3] [--renderers classic,gpu].

Each renderer plays the same match from a new save card (the presses of tests: start, then into a street match), boots at full speed
until the match, then plays MEASURE frames at the normal pace in the game window, and the frame times give: mean frames per second,
the 1 % low (the mean of the slowest 1 % of frames), the lowest, the 95th and 99th percentile frame time, the longest frame, and how many
frames took longer than 33 ms (below 30 frames per second), and the GPU's clock while it worked (the median of four readings a second, from /sys; a
laptop's power profile shows here). The player's own card and mods are not touched or used.
The present percentiles measure the gaps between successful WebGPU present calls returning, not physical scanout.
Use --textures DIR to include an existing texture override directory without loading other mods. Results also go to
RESTREET_HOME/bench/<time>.json, and what moved since the last bench at the same scale is printed under the table (after a driver or power
setting change, for example). A run takes about two minutes per renderer.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import restreet_play  # noqa: E402

# From a new card to a street match (the frames of tools/agent routes; the first frame of the match is about 8,300).
PRESSES = [(4200, "start", 30), (4600, "cross", 30), (5000, "cross", 30), (5400, "cross", 30), (5900, "cross", 20),
           (6360, "cross", 20), (6860, "cross", 20), (7360, "cross", 20), (7900, "right", 90), (8150, "square", 10)]
MATCH = 8600  # measuring starts here (the match runs; its camera has settled)


def frame_stats(frames_ms: list[float]) -> dict:
    """The figures of a run from its frame times in milliseconds."""
    if not frames_ms:
        return {}
    s = sorted(frames_ms)
    n = len(s)
    slowest = s[-max(1, n // 100):]
    total = sum(frames_ms)
    pct = lambda p: s[min(n - 1, int(p * n))]
    return {"frames": n, "mean_fps": round(n * 1000.0 / total, 2), "low1_fps": round(1000.0 / (sum(slowest) / len(slowest)), 2),
            "min_fps": round(1000.0 / s[-1], 2), "median_ms": round(statistics.median(s), 2), "p95_ms": round(pct(0.95), 2),
            "p99_ms": round(pct(0.99), 2), "max_ms": round(s[-1], 2), "stdev_ms": round(statistics.pstdev(s), 2),
            "over_33ms": sum(1 for v in s if v > 33.4)}


def read_frame_log(path: Path, first: int) -> list[float]:
    """PS2_FRAME_LOG: 'frame wall_ms ...' per guest frame; the frames from `first` on."""
    out = []
    for line in path.read_text().splitlines()[1:]:
        f = line.split()
        if len(f) >= 2 and f[0].isdigit() and int(f[0]) >= first:
            out.append(float(f[1]))
    return out


def present_stats(path: Path, first: int) -> dict:
    """Surface handoffs. Some backends and older builds have no present log."""
    if not path.is_file():
        return {}
    intervals = read_frame_log(path, first)
    return {"present": frame_stats(intervals)} if intervals else {}


def gpu_clock_file(root: Path = Path("/")) -> Path | None:
    """The file that holds the GPU's current clock in MHz: the render tile of an xe GPU, else an i915 GPU; None elsewhere."""
    root = Path(root)
    for pattern in ("sys/class/drm/card*/device/tile0/gt0/freq0/act_freq", "sys/class/drm/card*/gt_act_freq_mhz"):
        found = sorted(root.glob(pattern))
        if found:
            return found[0]
    return None


def clock_summary(samples: list[int]) -> dict:
    """The GPU clock while it worked: 0 is a GPU asleep between frames and is left out."""
    busy = sorted(v for v in samples if v > 0)
    if not busy:
        return {}
    return {"gpu_mhz_median": round(statistics.median(busy)), "gpu_mhz_p10": busy[int(0.1 * len(busy))], "gpu_busy_samples": len(busy)}


class ClockSampler:
    """Reads the GPU clock four times a second while the measured frames run (from the frame log's frame `first` on)."""

    def __init__(self, log: Path, first: int):
        self.file, self.log, self.first, self.samples = gpu_clock_file(), log, first, []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _measuring(self) -> bool:
        try:
            with self.log.open("rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 200))
                last = f.read().decode(errors="replace").strip().splitlines()[-1].split()
            return bool(last) and last[0].isdigit() and int(last[0]) >= self.first
        except (OSError, IndexError):
            return False

    def _run(self):
        while not self._stop.wait(0.25):
            if self._measuring():
                try:
                    self.samples.append(int(self.file.read_text().strip()))
                except (OSError, ValueError):
                    pass

    def __enter__(self):
        if self.file:
            self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join()


def previous_run(folder: Path, scale: int, textures: bool = False) -> dict | None:
    """The newest saved bench at this scale (RESTREET_HOME/bench/<time>.json), read before this run's is saved."""
    for path in sorted(Path(folder).glob("*.json"), reverse=True):
        try:
            run = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if run.get("scale") == scale and run.get("textures", False) == textures:
            return run
    return None


def compare(now: dict, before: dict | None) -> list[str]:
    """One line per renderer measured both times: what moved since the last run (after a driver or power setting change, say)."""
    if not before:
        return []
    out = []
    for name, r in now.items():
        old = before.get("results", {}).get(name, {})
        parts = []
        for key, label, digits in (("mean_fps", "mean fps", 1), ("low1_fps", "1% low", 1), ("gpu_mhz_median", "GPU MHz", 0)):
            if key in r and key in old:
                a, b = old[key], r[key]
                fmt = (lambda v: f"{v:.0f}") if digits == 0 else (lambda v: f"{v:.1f}")
                parts.append(f"{label} {fmt(a)} -> {fmt(b)} ({'+' if b >= a else '-'}{fmt(abs(b - a))})")
        if parts:
            out.append(f"{name}: " + ", ".join(parts))
    return out


def table(results: dict) -> str:
    keys = ["mean_fps", "low1_fps", "min_fps", "median_ms", "p95_ms", "p99_ms", "max_ms", "over_33ms", "gpu_mhz_median"]
    head = ["renderer", "mean fps", "1% low", "lowest", "median ms", "p95 ms", "p99 ms", "longest ms", ">33 ms", "GPU MHz"]
    rows = [head] + [[name] + [str(r.get(k, "-")) for k in keys] for name, r in results.items()]
    if any("present" in r for r in results.values()):
        head.extend(["present p95 ms", "present p99 ms"])
        for row, result in zip(rows[1:], results.values()):
            row.extend(str(result.get("present", {}).get(k, "-")) for k in ("p95_ms", "p99_ms"))
    width = [max(len(row[i]) for row in rows) for i in range(len(head))]
    return "\n".join("  ".join(c.rjust(width[i]) if i else c.ljust(width[i]) for i, c in enumerate(row)) for row in rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("--exe", "--elf", "--disc", "--cwd"):
        ap.add_argument(name, required=True)
    import paths
    ap.add_argument("--data-dir", default=str(paths.HOME))
    ap.add_argument("--scale", type=int, default=3, help="inner resolution (1 to 4, default 3: about 1080 lines)")
    ap.add_argument("--textures", type=Path, help="directory with textures_index.tsv, e.g. the installed layers/modded/textures")
    ap.add_argument("--renderers", default="classic,gpu")
    ap.add_argument("--measure", type=int, default=3000, help="frames measured (default 3000: 50 seconds)")
    ap.add_argument("--env", action="append", default=[], metavar="K=V", help="extra runtime settings for both renderers (PS2_NO_LIMIT=1: no speed limit, to measure throughput)")
    a = ap.parse_args(argv)
    data = Path(a.data_dir).expanduser()
    if a.textures and not (a.textures.expanduser() / "textures_index.tsv").is_file():
        ap.error("--textures needs a directory containing textures_index.tsv")
    results = {}
    for renderer in a.renderers.split(","):
        with tempfile.TemporaryDirectory(prefix="restreet-bench-") as tmp:
            log = Path(tmp) / "frames.log"
            present = Path(tmp) / "present.log"
            # The runner reads the picture look beside the temporary card. Keep the saved
            # look without changing the scripted input or the player's own keys.ini.
            if (data / "keys.ini").is_file():
                for line in (data / "keys.ini").read_text(errors="replace").splitlines():
                    if line.partition("=")[0].strip() == "look":
                        (Path(tmp) / "keys.ini").write_text(line + "\n")
                        break
            args = ["--exe", a.exe, "--elf", a.elf, "--disc", a.disc, "--cwd", a.cwd, "--data-dir", str(data), "--no-mods",
                    "--renderer", renderer, "--no-warm-up", "--card", str(Path(tmp) / "card.ps2"), "--frames", str(MATCH + a.measure),
                    "--env", f"PS2_PRESENT_TIMES={present}", "--env", f"PS2_SCALE={a.scale}", "--env", f"PS2_FRAME_LOG={log}", "--env", f"PS2_FAST_BOOT={MATCH - 200}"] + [x for kv in a.env for x in ("--env", kv)]
            if a.textures:
                args += ["--env", f"PS2_TEX_OVERRIDE_DIR={a.textures.expanduser().resolve()}"]
            for f, button, length in PRESSES:
                args += ["--press", f"{f}:{button}:{length}"]
            print(f"[bench] {renderer} at {a.scale}x: booting to a match, then {a.measure} frames...", flush=True)
            with ClockSampler(log, MATCH) as clock:
                code = restreet_play.main(args)
            frames = read_frame_log(log, MATCH + 1) if log.exists() else []
            if os.environ.get("RESTREET_BENCH_FRAMES") and log.exists():  # keep the per-frame log (frame wall_ms cpu_ms wait_window_ms ...) for a look at slow frames
                dest = Path(os.environ["RESTREET_BENCH_FRAMES"].replace("{renderer}", renderer)).expanduser()
                shutil.copyfile(log, dest)
                if present.exists():
                    shutil.copyfile(present, str(dest) + ".present")
            results[renderer] = {**frame_stats(frames), **clock_summary(clock.samples), **present_stats(present, MATCH + 1)} if frames else {"error": f"no frames (exit {code})"}
    print(table(results))
    import speed_hints
    found = speed_hints.hints()
    if found: print(speed_hints.report())
    if changes := compare(results, previous_run(data / "bench", a.scale, bool(a.textures))):
        print("Since the last bench at this scale:\n  " + "\n  ".join(changes))
    out = data / "bench" / time.strftime("%Y%m%d-%H%M%S.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"scale": a.scale, "measure": a.measure, "textures": bool(a.textures), "results": results, "speed_hints": [h.what for h in found]}, indent=1))
    print(f"[bench] saved {out}")
    return 0 if all("error" not in r for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
