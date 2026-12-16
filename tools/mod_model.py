#!/usr/bin/env python3
"""Turn a GLB character rigged to the game's skeleton into a player's model and texture.

The character is weighted to joints named as in `rig.NAMES` (`./restreet sdk rig OUT.glb` writes that skeleton to model on), in its
bind pose (a T pose), in metres, facing +z with its left at +x. Up to four joints per vertex; one texture. Each joint must sit where the
game's bone does (within BIND_TOLERANCE): the game moves the vertices about its own bones. How a character is shaped and weighted is
the mod's choice; the game's limits are those of eagl_model (14 bones, 30 different weightings per model).
"""
from __future__ import annotations

import io
import json
import struct
from pathlib import Path

import numpy as np

import eagl_model
import rig
import ssh_pack

BIND_TOLERANCE = 0.02  # metres
MIN_WEIGHT = 0.01


def _node_matrices(g) -> list:
    """World matrix (4x4, column vectors) of every node of a glTF document."""
    def local(n):
        if "matrix" in n:
            return np.array(n["matrix"], float).reshape(4, 4).T
        x, y, z, w = n.get("rotation", (0, 0, 0, 1))
        r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                      [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                      [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
        m = np.eye(4)
        m[:3, :3] = r * np.array(n.get("scale", (1, 1, 1)), float)
        m[:3, 3] = n.get("translation", (0, 0, 0))
        return m
    nodes = g.get("nodes", [])
    parent = {c: i for i, n in enumerate(nodes) for c in n.get("children", [])}
    world: dict[int, np.ndarray] = {}

    def get(i):
        if i not in world:
            world[i] = (get(parent[i]) if i in parent else np.eye(4)) @ local(nodes[i])
        return world[i]
    return [get(i) for i in range(len(nodes))]


def read_glb(path: Path):
    """([(positions, normals, uvs, joints, weights, triangles)], texture as a PIL image, {joint name: bind position in metres}).
    joints are names, four per vertex."""
    from PIL import Image
    raw = path.read_bytes()
    if raw[:4] != b"glTF":
        raise ValueError(f"{path.name} is not a GLB model")
    n, = struct.unpack_from("<I", raw, 12)
    g, blob = json.loads(raw[20:20 + n]), raw[28 + n:]

    def view(i):
        v = g["bufferViews"][i]
        return blob[v.get("byteOffset", 0):v.get("byteOffset", 0) + v["byteLength"]]

    def array(i):
        a = g["accessors"][i]
        kind = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[a["componentType"]]
        width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}[a["type"]]
        size = np.dtype(kind).itemsize
        stride = g["bufferViews"][a["bufferView"]].get("byteStride", size * width)
        out = np.ndarray((a["count"], width), kind, view(a["bufferView"]), a.get("byteOffset", 0), (stride, size))
        if a.get("normalized") and kind != "<f4":
            out = out / float(np.iinfo(np.dtype(kind)).max)
        return out

    if len(g.get("skins", [])) != 1:
        raise ValueError(f"{path.name} needs exactly one skin (an armature of the game's bones: ./restreet sdk rig)")
    skin = g["skins"][0]
    names = [g["nodes"][i].get("name", "") for i in skin["joints"]]
    if "inverseBindMatrices" in skin:
        binds = [np.linalg.inv(m.reshape(4, 4).T)[:3, 3] for m in array(skin["inverseBindMatrices"])]
    else:
        world = _node_matrices(g)
        binds = [world[i][:3, 3] for i in skin["joints"]]
    bind = dict(zip(names, (tuple(map(float, b)) for b in binds)))
    parts, texture = [], None
    for mesh in g["meshes"]:
        for p in mesh["primitives"]:
            at = p["attributes"]
            if p.get("mode", 4) != 4 or not {"POSITION", "NORMAL", "TEXCOORD_0", "JOINTS_0", "WEIGHTS_0"} <= set(at) or "indices" not in p:
                raise ValueError(f"{path.name}: {mesh.get('name')} needs indexed triangles with normals, one UV set and joint weights")
            joints = [[names[j] for j in row] for row in array(at["JOINTS_0"])]
            parts.append((array(at["POSITION"]), array(at["NORMAL"]), array(at["TEXCOORD_0"]), joints, array(at["WEIGHTS_0"]),
                          array(p["indices"]).reshape(-1, 3)))
            if "material" not in p:
                raise ValueError(f"{path.name}: {mesh.get('name')} has no material (one texture for the whole character)")
            material = g["materials"][p["material"]]["pbrMetallicRoughness"]["baseColorTexture"]["index"]
            if texture not in (None, material):
                raise ValueError(f"{path.name} uses more than one texture")
            texture = material
    if texture is None:
        raise ValueError(f"{path.name} has no faces")
    image = g["images"][g["textures"][texture]["source"]]
    return parts, Image.open(io.BytesIO(view(image["bufferView"]))).convert("RGBA"), bind


def faces(triangles) -> list[list[int]]:
    """Pairs of triangles that share an edge become quads (strip order), others stay triangles."""
    rows = [list(map(int, t)) for t in triangles]
    # Keep the original first-match order. Venue strips pass just two triangles.
    def edges(t):
        a, b, c = t
        return [tuple(sorted(pair)) for pair in ((a, b), (a, c), (b, c))]
    index = {}
    if len(rows) > 2:
        for i, t in enumerate(rows):
            for edge in edges(t):
                index.setdefault(edge, []).append(i)
    used, out = set(), []
    for i, a in enumerate(rows):
        if i in used:
            continue
        candidates = sorted({j for e in edges(a) for j in index[e] if j > i and j not in used}) if index else range(i + 1, len(rows))
        for j in candidates:
            b = rows[j]
            shared = [k for k in a if k in b]
            if len(shared) == 2 and len(set(a)) == len(set(b)) == 3:
                out.append([next(k for k in a if k not in shared), *shared, next(k for k in b if k not in shared)])
                used.add(j)
                break
        else:
            out.append(a)
    return out


def used_joints(parts) -> set:
    return {j for _, _, _, joints, weights, _ in parts for js, ws in zip(joints, weights) for j, w in zip(js, ws) if w >= MIN_WEIGHT}


def check_bind(bind: dict, bones, used) -> None:
    """Every joint a vertex follows is a bone of the game, where the game has it (other joints of the armature are left out)."""
    game = rig.by_name(bones)
    for name in sorted(used):
        at = bind.get(name)
        if name not in game or at is None:
            raise ValueError(f"joint {name!r} is not a bone of the game; names: ./restreet sdk rig OUT.glb")
        want = game[name].glb
        if max(abs(a - b) for a, b in zip(at, want)) > BIND_TOLERANCE:
            raise ValueError(f"joint {name} is at {tuple(round(c, 3) for c in at)} m; the game's is at {tuple(round(c, 3) for c in want)} m "
                             "(model on the skeleton of ./restreet sdk rig, without moving its joints)")


def to_mesh(parts, bones) -> eagl_model.Mesh:
    """The model in the game's units and axes, each vertex with its game bones and weights."""
    records = {b.name: b.record for b in bones}
    mesh = eagl_model.Mesh()
    for pos, nrm, uvs, joints, weights, tris in parts:
        rows = []
        for (x, y, z), (nx, ny, nz), uv, js, ws in zip(pos, nrm, uvs, joints, weights):
            pairs: dict[int, float] = {}
            for j, w in zip(js, map(float, ws)):
                if w >= MIN_WEIGHT:
                    if j not in records:
                        raise ValueError(f"joint {j!r} is not a bone of the game; names: ./restreet sdk rig OUT.glb")
                    pairs[records[j]] = pairs.get(records[j], 0.0) + w
            total = sum(pairs.values())
            if not total:
                raise ValueError("a vertex has no joint weight")
            weights_ = tuple((b, w / total) for b, w in sorted(pairs.items(), key=lambda bw: -bw[1]))
            at = (-float(x) * rig.METRE, float(y) * rig.METRE, float(z) * rig.METRE)
            rows.append(eagl_model.Vertex(at, (-float(nx), float(ny), float(nz)), (float(uv[0]), float(uv[1])), weights_))
        for f in faces(tris):
            mesh.strips.append([rows[i] for i in f])
    return mesh


# The first SDK shipped an 18-joint block rig. Its vertices were authored
# with the arms down, and each primitive follows one of six rigid joints.
BLOCK_RIG = {"root", "hips", "spine", "chest", "neck", "head"} | {
    f"{bone}.{side}" for side in ("L", "R") for bone in ("upper_arm", "forearm", "hand", "thigh", "shin", "foot")
}


def block_mesh(parts) -> eagl_model.Mesh:
    """Convert the original SDK's rigid blocks to the game's T pose."""
    blocks = []
    for pos, nrm, uvs, joints, weights, tris in parts:
        names = {j for js, ws in zip(joints, weights) for j, w in zip(js, ws) if w >= MIN_WEIGHT}
        if len(names) != 1:
            raise ValueError("each legacy block must follow a single joint")
        blocks.append((names.pop(), pos, nrm, uvs, tris))
    # Bone records and attachment points in the game's units. Keep the
    # leg tops on the pelvis and the soles on the shins when the knees bend.
    PELVIS, CHEST, HEAD = 1, 4, 6
    SHOULDER, SHIN = {"R": 29, "L": 17}, {"R": 48, "L": 42}
    HIP_Y, NECK_Y = 43.25, 60.0
    SHOULDER_X, SHOULDER_Y = 7.61, 62.62
    ys = lambda prefix, pick: [pick(p[1][:, 1]) for p in blocks if p[0].startswith(prefix)]
    if not ys("thigh", np.max) or not ys("head", np.min) or not ys("chest", np.max):
        raise ValueError("the model needs blocks on head, chest and thigh bones")
    hip = float(max(ys("thigh", np.max)))
    neck = float(max(ys("chest", np.max)))
    if not 0 < hip < neck:
        raise ValueError("legacy blocks need hips above the feet and below the neck")
    scale = min(NECK_Y / neck, HIP_Y / hip)  # uniform scale in game units per metre
    mesh = eagl_model.Mesh()
    for joint, pos, nrm, uvs, tris in blocks:
        side = joint[-1] if joint[-2:] in (".L", ".R") else ""
        top = float(pos[:, 1].max())
        rows = []
        for (x, y, z), (nx, ny, nz), uv in zip(pos, nrm, uvs):
            x, y, z, nx, ny, nz = map(float, (x, y, z, nx, ny, nz))
            if joint == "head":
                at, normal, weights = (-x * scale, y * scale, z * scale), (-nx, ny, nz), ((HEAD, 1.0),)
            elif joint == "chest":
                t = (y - hip) / (neck - hip)
                at, normal = (-x * scale, y * scale, z * scale), (-nx, ny, nz)
                weights = ((PELVIS if t < 0.25 else CHEST, 1.0),)
            elif joint in ("thigh.L", "thigh.R"):
                at, normal = (-x * scale, y * scale, z * scale), (-nx, ny, nz)
                up = min(max(y / top, 0.0), 1.0) if top > 0 else 1.0
                weights = tuple((bone, w) for bone, w in ((PELVIS, up), (SHIN[side], 1.0 - up)) if w > 0)
            elif joint in ("upper_arm.L", "upper_arm.R"):
                sign = 1.0 if side == "R" else -1.0
                along = SHOULDER_X + SHOULDER_Y - y * scale
                at = (sign * along, SHOULDER_Y - sign * x * scale - SHOULDER_X, z * scale)
                normal, weights = (-sign * ny, -sign * nx, nz), ((SHOULDER[side], 1.0),)
            else:
                raise ValueError(f"no place for a block on bone {joint!r}. Use head, chest, upper_arm.L/R or thigh.L/R")
            rows.append(eagl_model.Vertex(at, normal, (float(uv[0]), float(uv[1])), weights))
        for f in faces(tris):
            strip = [rows[i] for i in f]
            mesh.strips.append(strip)
    return mesh


def texture_into(ssh: bytes, name: bytes, image, resample=0) -> bytes:
    """An 8-bit, 256-colour image of an SHPS file replaced at its size (resample: PIL filter, nearest pixels by default)."""
    out = bytearray(ssh)
    for i in range(struct.unpack_from("<I", ssh, 8)[0]):
        if ssh[16 + 8 * i:20 + 8 * i] != name:
            continue
        at, = struct.unpack_from("<I", ssh, 20 + 8 * i)
        w, h = struct.unpack_from("<HH", ssh, at + 4)
        pal_at = at + int.from_bytes(ssh[at + 1:at + 4], "little")
        if ssh[at] != 2 or w % 2 or ssh[pal_at] != 0x21 or struct.unpack_from("<H", ssh, pal_at + 4)[0] != 256:
            raise ValueError("the frame texture is not a plain 8-bit image with 256 colours")
        out[at + 16:at + 16 + w * h], out[pal_at + 16:pal_at + 1040] = ssh_pack.indexed(image, (w, h), resample)
        return bytes(out)
    raise ValueError(f"no image {name!r}")


FRAME_STAR, FRAME_PIECE, FRAME_TOP = "star0002", "star0002-split", "tops0370"


def package(glb: Path, number: int, member, bones, height: float = 72, *, metrics=None) -> dict[str, bytes]:
    """The members of MODELS.BIG that make the model a shirt: topsNNNN.big and .ssh. `member(name)` reads an unpacked member;
    `bones` is the game's skeleton (rig.from_layer); `height` the player's, in inches, which the light is kept right for."""
    import disc_layer
    import refpack
    parts, texture, bind = read_glb(glb)
    if bind.keys() == BLOCK_RIG:
        mesh = block_mesh(parts)
    else:
        check_bind(bind, bones, used_joints(parts))
        mesh = to_mesh(parts, bones)
    if metrics is not None:
        metrics.update(triangles=sum(len(part[-1]) for part in parts), texture=list(texture.size))
    mesh.normal_scale = 72 / height
    star = member(f"{FRAME_STAR}.big")
    files = {n: star[o:o + s] for n, o, s in disc_layer.big_index(star)}
    data, rest = eagl_model.rebuild(eagl_model.Piece(files[f"{FRAME_PIECE}.ord"], files[f"{FRAME_PIECE}.orl"]), mesh, metrics=metrics)
    # The frame draws hair; as a shirt its texture is the shirt's.
    for old, new in ((b"UV\0hair\0", b"UV\0tops\0"), (b"SHAPENAME=hair,1", b"SHAPENAME=tops,1")):
        if data.count(old) + rest.count(old) != 1:
            raise ValueError("the frame piece is laid out differently")
        data, rest = data.replace(old, new), rest.replace(old, new)
    name = f"tops{number:04d}"
    big = disc_layer.big_pack({f"{name}.ord": data, f"{name}.orl": rest, f"{name}_morph.o": files[f"{FRAME_PIECE}_morph.o"]}, 128)
    return {f"{name}.big": refpack.encode(big), f"{name}.ssh": refpack.encode(texture_into(member(f"{FRAME_TOP}.ssh"), b"detl", texture))}
