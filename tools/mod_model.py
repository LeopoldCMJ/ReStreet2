#!/usr/bin/env python3
"""Turn a blocky humanoid GLB (Minecraft-style cubes on named joints) into a player's model and texture.

The game's models stand in a T pose (records of skel0000), face +z with the right hand at +x (left-handed), y up, about 76 units high.
Each cube follows one joint: head, chest, upper_arm.L/R or thigh.L/R. Limbs stay straight, as in Minecraft, and turn at the game's
shoulders and hips. The model keeps its own proportions (its neck comes to NECK_Y, or its hips to the game's if its legs are longer): where its legs are shorter than the game's, the
torso hangs below the hips and covers the rest, so that the feet still stand on the ground.
"""
from __future__ import annotations

import io
import json
import struct
from pathlib import Path

import numpy as np

import eagl_model
import ssh_pack

PELVIS, CHEST, HEAD = 1, 4, 6
SHOULDER = {"R": 29, "L": 17}
HIP = {"R": 46, "L": 40}
HIP_Y, NECK_Y = 43.25, 60.0  # joint of the legs; where the model's neck comes to
SHOULDER_X, SHOULDER_Y = 7.61, 62.62


def read_glb(path: Path):
    """[(joint, positions, normals, uvs, triangles)] and the texture as a PIL image."""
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
        width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
        return np.frombuffer(view(a["bufferView"]), kind, a["count"] * width, a.get("byteOffset", 0)).reshape(a["count"], width)

    if len(g.get("skins", [])) != 1:
        raise ValueError(f"{path.name} needs exactly one skin (bones)")
    joints = [g["nodes"][i].get("name", "") for i in g["skins"][0]["joints"]]
    parts, texture = [], None
    for mesh in g["meshes"]:
        for p in mesh["primitives"]:
            at = p["attributes"]
            if p.get("mode", 4) != 4 or not {"POSITION", "NORMAL", "TEXCOORD_0", "JOINTS_0"} <= set(at):
                raise ValueError(f"{path.name}: {mesh.get('name')} needs triangles with normals, one UV set and bones")
            used = {joints[j[np.argmax(w)]] for j, w in zip(array(at["JOINTS_0"]), array(at["WEIGHTS_0"]))}
            if len(used) != 1:
                raise ValueError(f"{path.name}: {mesh.get('name')} follows {sorted(used)}; each block must follow one bone")
            parts.append((used.pop(), array(at["POSITION"]), array(at["NORMAL"]), array(at["TEXCOORD_0"]), array(p["indices"]).reshape(-1, 3)))
            material = g["materials"][p["material"]]["pbrMetallicRoughness"]["baseColorTexture"]["index"]
            if texture not in (None, material):
                raise ValueError(f"{path.name} uses more than one texture")
            texture = material
    image = g["images"][g["textures"][texture]["source"]]
    return parts, Image.open(io.BytesIO(view(image["bufferView"]))).convert("RGBA")


def faces(triangles) -> list[list[int]]:
    """Pairs of triangles that share an edge become quads (strip order), others stay triangles."""
    left, out = [list(map(int, t)) for t in triangles], []
    while left:
        a = left.pop(0)
        for b in left:
            shared = [i for i in a if i in b]
            if len(shared) == 2:
                first, last = next(i for i in a if i not in shared), next(i for i in b if i not in shared)
                out.append([first, *shared, last])
                left.remove(b)
                break
        else:
            out.append(a)
    return out


def to_mesh(parts) -> eagl_model.Mesh:
    ys = lambda prefix, pick: [pick(p[1][:, 1]) for p in parts if p[0].startswith(prefix)]
    if not ys("thigh", np.max) or not ys("head", np.min) or not ys("chest", np.max):
        raise ValueError("the model needs blocks on head, chest and thigh bones")
    hip = float(max(ys("thigh", np.max)))
    neck = float(max(ys("chest", np.max)))
    scale = min(NECK_Y / neck, HIP_Y / hip)  # game units per metre; nothing is stretched
    waist = hip * scale
    mesh = eagl_model.Mesh()
    for joint, pos, nrm, uvs, tris in parts:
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
            elif joint.startswith("thigh"):
                at, normal, weights = (-x * scale, y * scale, z * scale), (-nx, ny, nz), ((HIP[side], 1.0),)
            elif joint.startswith("upper_arm"):
                sign = 1.0 if side == "R" else -1.0
                along = SHOULDER_X + (SHOULDER_Y - top * scale) + (top - y) * scale
                at = (sign * along, SHOULDER_Y - sign * x * scale - SHOULDER_X, z * scale)
                normal, weights = (-sign * ny, -sign * nx, nz), ((SHOULDER[side], 1.0),)
            else:
                raise ValueError(f"no place for a block on bone {joint!r}; use head, chest, upper_arm.L/R or thigh.L/R")
            rows.append(eagl_model.Vertex(at, normal, (float(uv[0]), float(uv[1])), weights))
        for f in faces(tris):
            strip = [rows[i] for i in f]
            mesh.strips.append(strip)
            if joint.startswith("thigh") and len(strip) == 4 and waist < HIP_Y - 1e-6:
                mesh.strips += hidden_leg(strip, waist)
    return mesh


def hidden_leg(strip, waist):
    """The part of a leg's side between the model's waist and the game's hip joint, in the colour of the leg's upper edge."""
    upper = [v for v in strip if v.pos[1] > waist - 1e-3]
    lower = [v for v in strip if v.pos[1] < 1e-3]
    if len(upper) != 2 or len(lower) != 2:
        return []
    lift = lambda v: eagl_model.Vertex((v.pos[0], HIP_Y, v.pos[2]), v.normal, v.uv, v.weights)
    return [[upper[0], upper[1], lift(upper[0]), lift(upper[1])]]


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


def package(glb: Path, number: int, member) -> dict[str, bytes]:
    """The members of MODELS.BIG that make the model a shirt: topsNNNN.big and .ssh. `member(name)` reads an unpacked member."""
    import disc_layer
    import refpack
    parts, texture = read_glb(glb)
    star = member(f"{FRAME_STAR}.big")
    files = {n: star[o:o + s] for n, o, s in disc_layer.big_index(star)}
    data, rest = eagl_model.rebuild(eagl_model.Piece(files[f"{FRAME_PIECE}.ord"], files[f"{FRAME_PIECE}.orl"]), to_mesh(parts))
    # The frame draws hair; as a shirt its texture is the shirt's.
    for old, new in ((b"UV\0hair\0", b"UV\0tops\0"), (b"SHAPENAME=hair,1", b"SHAPENAME=tops,1")):
        if data.count(old) + rest.count(old) != 1:
            raise ValueError("the frame piece is laid out differently")
        data, rest = data.replace(old, new), rest.replace(old, new)
    name = f"tops{number:04d}"
    big = disc_layer.big_pack({f"{name}.ord": data, f"{name}.orl": rest, f"{name}_morph.o": files[f"{FRAME_PIECE}_morph.o"]}, 128)
    return {f"{name}.big": refpack.encode(big), f"{name}.ssh": refpack.encode(texture_into(member(f"{FRAME_TOP}.ssh"), b"detl", texture))}
