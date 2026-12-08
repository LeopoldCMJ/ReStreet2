"""A made-up 56-bone skeleton laid out like the game's (same parents and names), for tests without a game disc."""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import rig  # noqa: E402

PARENTS = [-1, 0, 1, 2, 3, 4, 5, 6, 6, 8, 6, 6, 6, 6, 6, 6, 4, 16, 17, 18, 19, 20, 21, 22, 21, 24, 21, 26, 4, 28, 29, 30, 31, 32, 33, 34, 33,
           36, 33, 38, 1, 40, 41, 42, 43, 40, 1, 46, 47, 48, 49, 46, 1, 1, 1, 0]
# game units and axes (the game's right at +x); bones not listed sit on their parent
AT = {"pelvis": (0, 46, 0), "spine": (0, 50, 0), "chest": (0, 60, 0), "neck": (0, 66, 0), "head": (0, 69, 0),
      **{f"{n}.{s}": (k * x, y, z) for s, k in (("L", -1), ("R", 1)) for n, (x, y, z) in {
          "clavicle": (2, 63, 0), "upper_arm": (8, 63, 0), "forearm": (19, 63, 0), "hand": (30, 63, 0),
          "thigh": (4, 43, 0), "shin": (4, 24, 0), "foot": (4, 5, 0), "toe": (4, 1, 6)}.items()}}


def world() -> list:
    out = []
    for r, p in enumerate(PARENTS):
        out.append(AT.get(rig.NAMES[r], out[p] if p >= 0 else (0, 0, 0)))
    return out


def blob() -> bytes:
    """A skel0000.ord-like member: identity rotations, local translations."""
    n, pos = len(PARENTS), world()
    data = bytearray(b"\x7fELF\x01\x01" + bytes(0x40 - 6))
    for i in range(n): data += struct.pack("<4I", i, 0, 0, 0)
    data += struct.pack("<4I", 0x023014C5, 0, n, 0)
    for i, p in enumerate(PARENTS):
        local = [a - b for a, b in zip(pos[i], pos[p] if p >= 0 else (0, 0, 0))]
        data += struct.pack("<3fi4f3fI", 1, 1, 1, p, 0, 0, 0, 1, *local, i) + bytes(64)
    return bytes(data)


def bones():
    return rig.parse(blob())
