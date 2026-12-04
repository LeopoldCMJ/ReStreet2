#!/usr/bin/env python3
"""Check and time a native VU1 program against captured calls (engine/tests/vu1_replay.cpp).

  vu1_native.py CAPTURE_DIR KEY [--native FILE.cpp] [--repeat N]

CAPTURE_DIR holds call-*.bin and code.bin from a game run with PS2_VU1_DUMP=KEY:EVERY:COUNT:DIR. The program's generated code is made
from code.bin with vurecomp (the same generator the game uses), compiled with the harness and, when given, the native version (a
function native::vu1_KEY). Prints the check of each and their time per call. Nothing of the game goes into the repository: the capture
and the generated code stay in a work folder next to the capture.
"""
import argparse, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FLAGS = ["-std=c++20", "-O2", "-mavx2", "-mbmi", "-mbmi2", "-mlzcnt", "-mpopcnt", "-ffp-contract=off"]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("capture"); ap.add_argument("key"); ap.add_argument("--native"); ap.add_argument("--repeat", type=int, default=50)
    ap.add_argument("--vurecomp", default=str(ROOT / "build/tools/vurecomp"))
    a = ap.parse_args(argv)
    cap, key = Path(a.capture).resolve(), a.key.upper()
    work = cap.parent / (cap.name + "-work"); rec, gen = work / "rec", work / "gen"
    shutil.rmtree(work, ignore_errors=True); rec.mkdir(parents=True); gen.mkdir()
    entry = next(cap.glob("call-*.bin")).read_bytes()[12:16]
    shutil.copy(cap / "code.bin", rec / f"{key}_{int.from_bytes(entry, 'little'):x}.bin")
    subprocess.run([a.vurecomp, str(rec), str(gen)], check=True, stdout=subprocess.DEVNULL)
    native = a.native or str(work / "same.cpp")
    if not a.native:  # without a native version: the generated code under the native name, to check the harness itself
        (work / "same.cpp").write_text('#include "ps2/vu_ops.hpp"\nnamespace gen { void vu1_%s(ps2::Vu0Regs &, std::uint8_t *); }\n'
                                       'namespace native { void vu1_%s(ps2::Vu0Regs &r, std::uint8_t *m) { gen::vu1_%s(r, m); } }\n' % (key, key, key))
    exe = work / "vu1_replay"
    subprocess.run(["clang++", *FLAGS, f"-DVU1_KEY={key}", f"-I{ROOT / 'engine/runtime/include'}", *map(str, sorted(p for p in gen.glob("vu1_*.cpp") if p.name != "vu1_table.cpp")),
                    str(ROOT / "engine/tests/vu1_replay.cpp"), native, "-o", str(exe)], check=True)
    ok = True
    for which in ("generated", "native"):
        r = subprocess.run([str(exe), str(cap), which, str(a.repeat)], capture_output=True, text=True)
        print(r.stdout.strip()); ok = ok and r.returncode == 0
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
