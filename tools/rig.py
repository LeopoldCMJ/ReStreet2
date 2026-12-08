"""The game's player skeleton, for mods that bring their own rigged characters.

The skeleton is `models/skel0000.ord` in DATA/INITSTAZ.BIG: 56 bones, each a record with its parent, a rotation and a translation.
The game skins every player piece to these bones by record number, in their bind pose (a T pose).

Game units are inches, y up, the player faces +z and its right hand is at +x. A GLB (glTF) is in metres, y up, facing +z, with the
character's left at +x: so x changes sign, and the names below say whose left (the character's).

  ./restreet sdk rig OUT.glb    writes the skeleton as a GLB armature (with a stick figure) to model and weight a character on
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass

METRE = 39.37  # game units (inches) per metre
RECORD = 112

_SIDE = {16: "clavicle", 17: "upper_arm", 18: "upper_arm_twist", 19: "forearm", 20: "forearm_twist", 21: "hand",
         22: "finger_a", 23: "finger_a.1", 24: "finger_b", 25: "finger_b.1", 26: "finger_c", 27: "finger_c.1"}
_LEG = {40: "thigh", 41: "thigh_twist", 42: "shin", 43: "foot", 44: "toe", 45: "thigh_back"}
NAMES = {0: "root", 1: "pelvis", 2: "spine", 3: "spine.1", 4: "chest", 5: "neck", 6: "head",
         **{r: f"head.{r - 6}" for r in range(7, 16)},  # face and hair bones
         **{r: f"{n}.L" for r, n in _SIDE.items()}, **{r + 12: f"{n}.R" for r, n in _SIDE.items()},
         **{r: f"{n}.L" for r, n in _LEG.items()}, **{r + 6: f"{n}.R" for r, n in _LEG.items()},
         52: "pelvis.1", 53: "hip_back.L", 54: "hip_back.R", 55: "root.1"}
RECORDS = {n: r for r, n in NAMES.items()}


@dataclass
class Bone:
    record: int
    name: str
    parent: int  # record, -1 for the root
    game: tuple  # bind position in game units and axes

    @property
    def glb(self) -> tuple:
        """Bind position in a GLB's metres and axes."""
        x, y, z = self.game
        return (-x / METRE, y / METRE, z / METRE)


def _matrix(q, t):
    """Row-vector local matrix: the transposed rotation of quaternion q, translation t in the fourth row."""
    x, y, z, w = q
    r = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    return [[r[0][0], r[1][0], r[2][0], 0.0], [r[0][1], r[1][1], r[2][1], 0.0], [r[0][2], r[1][2], r[2][2], 0.0], [*t, 1.0]]


def _mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def parse(blob: bytes) -> list[Bone]:
    """Bones of a skel0000.ord member, by record number."""
    if blob[:4] != b"\x7fELF":
        raise ValueError("the skeleton is not an ELF member")
    counts = [n for n in range(1, 257) if 0x40 + n * 16 + 16 + n * RECORD == len(blob)]
    if len(counts) != 1:
        raise ValueError("the skeleton is laid out differently")
    count = counts[0]
    start = 0x40 + count * 16 + 16
    bones, worlds = [], []
    for i in range(count):
        at = start + i * RECORD
        parent, = struct.unpack_from("<i", blob, at + 12)
        q, t = struct.unpack_from("<4f", blob, at + 16), struct.unpack_from("<3f", blob, at + 32)
        if not -1 <= parent < i:
            raise ValueError(f"bone {i} has parent {parent}")
        local = _matrix(q, t)
        worlds.append(local if parent < 0 else _mul(local, worlds[parent]))
        bones.append(Bone(i, NAMES.get(i, f"bone.{i}"), parent, tuple(worlds[i][3][:3])))
    return bones


def from_layer(layer) -> list[Bone]:
    """The skeleton of the game on a disc layer (disc_layer.Layer)."""
    import disc_layer, refpack
    outer = layer.read("DATA/INITSTAZ.BIG")
    (_, at, size), = disc_layer.big_index(outer)
    inner = outer[at:at + size]
    inner = refpack.decode(inner) if inner[:2] == b"\x10\xfb" else inner
    members = {n: (o, s) for n, o, s in disc_layer.big_index(inner)}
    o, s = members["models/skel0000.ord"]
    return parse(inner[o:o + s])


def load() -> list[Bone]:
    """The skeleton of the game set up for ReStreet 2 on this computer."""
    import disc_layer, paths
    play = paths.HOME / "layers" / "play"
    if not (play / "disc_manifest.tsv").is_file():
        raise SystemExit("Run ./restreet setup GAME.iso first (the skeleton comes from your disc).")
    return from_layer(disc_layer.Layer(play))


def by_name(bones: list[Bone]) -> dict[str, Bone]:
    return {b.name: b for b in bones}


# Stick figure of the template: (from, to) bone pairs, each drawn as a thin box that follows the first.
STICKS = [("pelvis", "spine"), ("spine", "chest"), ("chest", "neck"), ("neck", "head"), ("head", "head.2"),
          *[(f"{a}.{s}", f"{b}.{s}") for s in "LR" for a, b in (("clavicle", "upper_arm"), ("upper_arm", "forearm"), ("forearm", "hand"),
                                                                     ("thigh", "shin"), ("shin", "foot"), ("foot", "toe"))],
          *[("pelvis", f"thigh.{s}") for s in "LR"]]


def template(path, bones: list[Bone]) -> None:
    """A GLB with the skeleton as an armature (joint names from NAMES, bind positions in metres) and a stick figure skinned to it.
    Model a character over it, weight it to these joints (up to four per vertex) and delete the stick figure."""
    import glb
    buf, named = glb._Buffer(), by_name(bones)
    nodes = []
    for b in bones:
        own = b.glb
        up = bones[b.parent].glb if b.parent >= 0 else (0.0, 0.0, 0.0)
        nodes.append({"name": b.name, "translation": [o - u for o, u in zip(own, up)]})
    for b in bones:
        kids = [c.record for c in bones if c.parent == b.record]
        if kids: nodes[b.record]["children"] = kids
    pos, nor, joints, tri = [], [], [], []
    for a, z in STICKS:
        (p, q), j, half = (named[a].glb, named[z].glb), named[a].record, 0.01
        axis = [qq - pp for pp, qq in zip(p, q)]
        length = math.sqrt(sum(c * c for c in axis)) or 1.0
        side = (0.0, 0.0, 1.0) if abs(axis[2]) < 0.9 * length else (1.0, 0.0, 0.0)
        u = [axis[1] * side[2] - axis[2] * side[1], axis[2] * side[0] - axis[0] * side[2], axis[0] * side[1] - axis[1] * side[0]]
        n = math.sqrt(sum(c * c for c in u)) or 1.0
        u = [c / n * half for c in u]
        v = [(axis[1] * u[2] - axis[2] * u[1]) / length, (axis[2] * u[0] - axis[0] * u[2]) / length, (axis[0] * u[1] - axis[1] * u[0]) / length]
        base = len(pos)
        for end in (p, q):
            for su, sv in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
                pos.append(tuple(e + su * uu + sv * vv for e, uu, vv in zip(end, u, v))); nor.append((0.0, 1.0, 0.0)); joints.append((j, 0, 0, 0))
        for k in range(4):
            a0, a1, b0, b1 = base + k, base + (k + 1) % 4, base + 4 + k, base + 4 + (k + 1) % 4
            tri += [(a0, b0, b1), (a0, b1, a1)]
    inverse = [(1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -b.glb[0], -b.glb[1], -b.glb[2], 1) for b in bones]  # column-major
    mesh = {"name": "stick figure (delete)", "primitives": [{"attributes": {
        "POSITION": buf.array(pos, "f", 5126, "VEC3", True), "NORMAL": buf.array(nor, "f", 5126, "VEC3"),
        "JOINTS_0": buf.array(joints, "B", 5121, "VEC4"), "WEIGHTS_0": buf.array([(1.0, 0.0, 0.0, 0.0)] * len(pos), "f", 5126, "VEC4")},
        "indices": buf.array([(i,) for t in tri for i in t], "H", 5123, "SCALAR")}]}
    nodes.append({"name": "stick figure (delete)", "mesh": 0, "skin": 0})
    glb._write(path, {"scene": 0, "scenes": [{"nodes": [0, len(nodes) - 1]}], "nodes": nodes, "meshes": [mesh],
                      "skins": [{"name": "restreet", "joints": [b.record for b in bones], "skeleton": 0,
                                 "inverseBindMatrices": buf.array(inverse, "f", 5126, "MAT4")}]}, buf)
