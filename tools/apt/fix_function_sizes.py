#!/usr/bin/env python3
"""Set the exact byte `size` of an APT function that had instructions appended to its body.

The community converter writes `size` verbatim and the decompiler does not check it, so a wrong value
only shows in game (the VM continues at the wrong byte). Appended pushdata/pushstring instructions are
4-byte aligned by absolute file offset, so their size depends on where the body sits. This encodes the
XML once, finds the function's definefunction2/definefunction record in the .apt (by its name pointer),
takes the body start, adds the original size and lays out the appended instructions with real padding.

  fix_function_sizes.py FILE.xml --append NAME=ORIG_SIZE:N_APPENDED [...]   (rewrites FILE.xml in place)
"""
import argparse
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from paths import APTCONVERT as TOOL  # noqa: E402
ONE = {"newadd", "getmember", "setmember", "getvariable", "pushzero", "pushone", "geturl2", "noarg", "pushtrue",
       "pushfalse", "pop", "definelocal", "newequals", "logicalnot", "dup", "trace"}
TWO = {"pushconstant", "pushvalue", "pushbyte", "getnamedmember", "callnamedfuncpop", "callnamedmethodpop"}
ALIGNED = {"pushdata": 8, "pushstring": 4}   # opcode, pad to 4, then this many bytes


def instructions(body_xml):
    return re.findall(r"<(pushdata)>.*?</pushdata>|<(\w+)[ />]", body_xml, re.S)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("xml"); ap.add_argument("--append", action="append", required=True)
    a = ap.parse_args(argv)
    path = Path(a.xml); stem = path.stem
    text = path.read_text()
    with tempfile.TemporaryDirectory() as td:
        shutil.copy(path, Path(td) / path.name)
        subprocess.run([str(TOOL), path.name], cwd=td, capture_output=True, timeout=60, check=True)
        apt = (Path(td) / f"{stem}.apt").read_bytes()
    out = {}
    for spec in a.append:
        name, _, rest = spec.partition("=")
        orig, n = (int(x) for x in rest.split(":"))
        name_off = apt.find(name.encode() + b"\0")
        assert name_off > 0, name
        body_start = None
        for op in (0x8E, 0x9B):  # definefunction2, definefunction
            for m in re.finditer(re.escape(struct.pack("<I", name_off)), apt):
                rec = m.start()
                # opcode at rec-k where k is 1..4 (padding to 4 before the name pointer)
                if any(apt[rec - k] == op and all(b == 0 for b in apt[rec - k + 1:rec]) for k in range(1, 5)):
                    body_start = rec + (28 if op == 0x8E else 24)  # name, argc, flags, args, size, then 8 marker bytes (0x98765432, 0x12345678)
        assert body_start, f"record for {name} not found"
        fm = re.search(r'(<definefunction2? name="' + re.escape(name) + r'"[^>]*size=")(\d+)("[^>]*>)(.*?)(</definefunction2?>)', text, re.S)
        ins = instructions(fm.group(4))[-n:]
        pos = body_start + orig
        for i in ins:
            tag = i[0] or i[1]
            if tag in ALIGNED:
                pos += 1
                pos = (pos + 3) // 4 * 4 + ALIGNED[tag]
            elif tag in ONE:
                pos += 1
            elif tag in TWO:
                pos += 2
            else:
                raise SystemExit(f"unknown appended instruction {tag}")
        size = pos - body_start
        text = text[:fm.start(2)] + str(size) + text[fm.end(2):]
        out[name] = size
    path.write_text(text)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
