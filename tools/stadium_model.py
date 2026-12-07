#!/usr/bin/env python3
"""Build a stadium in the game's format from a GLB scene, using one of the game's stadiums as the frame.

A stadium archive holds pitch.ord/.orl (an EAGL object with one model per Zone_...), pitch.ssh (textures) and text files: wall.dat
(collision), lit.dat (light), and others. This keeps the frame's zones, names and text files, empties the zones' drawing and draws
the new scene in one of them:
  a zone's drawing is a word list: [0x01000000, program], then per batch: texture, matrix, state and texture parameters, and
  [0x14000004, 0x30000000 | quadwords, data, 0, 0]; a data block is a VIF stream for MVPClipTextureBlend: vertex count at 0, strip
  starts * 3 (12 bytes) at 0x14, positions (floats) at 0x17, uv at 0x5f, RGBA8 colours (0x80 = as the texture) at 0xa7, up to 72 vertices.
Units are inches, +y up; the GLB is in metres and mirrored in x (the game is left-handed). Evidence: docs/experiments/mod-content.md.
"""
from __future__ import annotations

import io
import json
import re
import struct
from pathlib import Path

import numpy as np

import eagl_model
import ssh_pack
from mod_model import faces

INCHES = 39.3701
MAX_VERTICES, MAX_STRIPS = 72, 13
MAX_SIDE = 1024  # the GS's largest texture side; every venue of the game has a 1024x512 ground
MATRIX, FADE = "gpModelViewProjectionMatrix", "__COORD4:::FIFASTBehindCameraAlphaFix"
# program, state, where the batch's fields start (the see-through program has one more parameter before them)
SOLID = ("MVPClipTextureBlend0__EAGLMicroCode", "__EAGL::GeoPrimState:::FIFASTBehindCameraState", 0)
CUT_OUT = ("FifastClipTextureTranslucent1Bit0__EAGLMicroCode", "__EAGL::GeoPrimState:::FIFASTBehindPS2TransCameraStateAlphaTest", 1)


def read_scene(path: Path):
    """[(texture PIL image, [(positions, uvs, colours, triangles)])] in game units."""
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
        if g["bufferViews"][a["bufferView"]].get("byteStride", 0) not in (0, np.dtype(kind).itemsize * width):
            raise ValueError(f"{path.name}: interleaved vertex data is not supported; export without it")
        return np.frombuffer(view(a["bufferView"]), kind, a["count"] * width, a.get("byteOffset", 0)).reshape(a["count"], width)

    images = {}

    def texture(material):
        pbr = g["materials"][material].get("pbrMetallicRoughness", {})
        if "baseColorTexture" in pbr:
            i = g["textures"][pbr["baseColorTexture"]["index"]]["source"]
            if i not in images:
                images[i] = Image.open(io.BytesIO(view(g["images"][i]["bufferView"]))).convert("RGBA")
            return ("image", i), images[i]
        colour = tuple(round(255 * c) for c in pbr.get("baseColorFactor", (1, 1, 1, 1)))
        return ("colour", colour), Image.new("RGBA", (16, 16), colour)

    out = {}
    nodes = [(i, np.eye(4)) for i in g["scenes"][g.get("scene", 0)]["nodes"]]
    while nodes:
        i, parent = nodes.pop()
        node = g["nodes"][i]
        local = np.eye(4)
        if "matrix" in node:
            local = np.array(node["matrix"], float).reshape(4, 4).T
        else:
            x, y, z, w = node.get("rotation", (0, 0, 0, 1))
            local[:3, :3] = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                                      [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                                      [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]) * node.get("scale", (1, 1, 1))
            local[:3, 3] = node.get("translation", (0, 0, 0))
        world = parent @ local
        nodes += [(c, world) for c in node.get("children", [])]
        for p in g["meshes"][node["mesh"]]["primitives"] if "mesh" in node else []:
            at = p["attributes"]
            if p.get("mode", 4) != 4 or not {"POSITION", "TEXCOORD_0"} <= set(at) or "indices" not in p:
                raise ValueError(f"{path.name}: {node.get('name')} needs indexed triangles with UVs")
            pos = array(at["POSITION"]).astype(float) @ world[:3, :3].T + world[:3, 3]
            pos = pos * (-INCHES, INCHES, INCHES)
            colours = np.full((len(pos), 4), 128.0)
            if "COLOR_0" in at:
                c = array(at["COLOR_0"]).astype(float) / {"u1": 255, "u2": 65535}.get(array(at["COLOR_0"]).dtype.str[1:], 1)
                colours[:, :c.shape[1]] = c * 128
            key, image = texture(p["material"])
            out.setdefault(key, (image, []))[1].append((pos, array(at["TEXCOORD_0"]).astype(float), colours, array(p["indices"]).reshape(-1, 3)))
    return [(image, parts) for image, parts in out.values()]


def cut_out(image) -> bool:
    return image.getchannel("A").getextrema()[0] < 128


def batches(parts):
    """Vertex batches [(positions, uvs, colours, strip starts)] of one texture."""
    strips = []
    for pos, uv, colour, tris in parts:
        for f in faces_fast(tris):
            strips.append([(pos[i], uv[i], colour[i]) for i in f])
    now = []
    for s in strips:
        if now and (sum(map(len, now)) + len(s) > MAX_VERTICES or len(now) == MAX_STRIPS):
            yield now
            now = []
        now.append(s)
    if now:
        yield now


def faces_fast(tris):
    """Two triangles that follow each other and share an edge become a quad."""
    out, i, tris = [], 0, [list(map(int, t)) for t in tris]
    while i < len(tris):
        pair = faces(tris[i:i + 2])
        if len(pair) == 1 and i + 1 < len(tris):
            out.append(pair[0])
            i += 2
        else:
            out.append(tris[i])
            i += 1
    return out


def block(batch, shift=0) -> bytes:
    verts = [v for s in batch for v in s]
    k = len(verts)
    starts, at = [], 0
    for s in batch[:-1]:
        at += len(s)
        starts.append(3 * at)
    starts += [0] * (12 - len(starts))
    out = struct.pack("<6I", 0x6C01C000, k, 0, 0, 0, 0x6E01C014 + shift) + bytes(starts[:4]) + struct.pack("<I", 0x6E01C015 + shift) + bytes(starts[4:8])
    out += struct.pack("<I", 0x6E01C016 + shift) + bytes(starts[8:]) + struct.pack("<I", 0x6C00C017 + shift | k << 16)
    out += b"".join(struct.pack("<4f", *v[0], 1.0) for v in verts) + struct.pack("<I", 0x6C00C05F + shift | k << 16)
    out += b"".join(struct.pack("<4f", *v[1], 1.0, 0.0) for v in verts) + struct.pack("<I", 0x6E00C0A7 + shift | k << 16)
    out += b"".join(bytes(min(255, max(0, round(c))) for c in v[2]) for v in verts)
    out += struct.pack("<I", 0x17000000)
    return out + bytes(-len(out) % 16)


def symbol(piece, part: str) -> int:
    hits = [i for i, s in enumerate(piece.symbols) if part in s[0]]
    if not hits:
        raise ValueError(f"the frame stadium does not use {part}")
    return hits[0]


def shape_symbols(piece) -> dict[str, int]:
    """First texture symbol per SHAPENAME without extra states."""
    out = {}
    for i, s in enumerate(piece.symbols):
        m = re.fullmatch(r"__EAGL::TAR:::RUNTIME_ALLOC::UID=\d+;SHAPENAME=(\w+),1;", s[0])
        if m:
            out.setdefault(m[1], i)
    return out


def lists(piece) -> dict[int, int]:
    """Every drawing list: header address -> begin. The header follows the list: its begin, and the header's own address."""
    programs = {i for i, s in enumerate(piece.symbols) if s[0].endswith("__EAGLMicroCode")}
    out = {}
    for at, info in piece.relocs.items():
        if info == piece.local and piece.relocs.get(at + 4) == piece.local and piece.word(at + 4) == at:
            begin = piece.word(at)
            if piece.word(begin) == 0x01000000 and piece.relocs.get(begin + 4, 0) >> 8 in programs:
                out[at] = begin
    return out


def zone_of(piece, header: int) -> str:
    """The zone whose bounding box comes last before the header."""
    boxes = [(s[1], s[0].removeprefix("__BBOX:::")) for s in piece.symbols if s[0].startswith("__BBOX:::") and s[1] <= header]
    return max(boxes)[1]


def compact(piece, found: dict[int, int]) -> set[int]:
    """Drop the lists' words and the geometry only they draw; what is left moves down, with every pointer.
    Returns the headers' new addresses."""
    words = [(begin, head // 16 * 16) for head, begin in found.items()]
    in_words = lambda at: any(a <= at < b for a, b in words)
    # Geometry something else points into stays (Rio's morph zones animate their vertices through a skeleton);
    # its list is still emptied, so it is never drawn.
    pointed = sorted(piece.word(at) for at, info in piece.relocs.items() if info == piece.local and not in_words(at) and at not in found)
    drop = list(words)
    for head, begin in found.items():
        for at in range(begin, head, 4):
            if piece.word(at) >> 16 == 0x3000 and piece.relocs.get(at + 4) == piece.local:
                data = piece.word(at + 4)
                end = data + (piece.word(at) & 0xFFFF) * 16
                if not any(data <= p < end for p in pointed):
                    drop.append((data, end))
    joined = []
    for a, b in sorted((a, b) for a, b in drop if b > a):
        if joined and a <= joined[-1][1]:
            joined[-1][1] = max(b, joined[-1][1])
        else:
            joined.append([a, b])
    moved = lambda at: at - sum(min(at, b) - a for a, b in joined if at > a)
    inside = lambda at: any(a <= at < b for a, b in joined)
    data, last = bytearray(), 0
    for a, b in joined:
        data += piece.data[last:a]
        last = b
    data += piece.data[last:]
    relocs = {}
    for at, info in piece.relocs.items():
        if inside(at):
            continue
        if info == piece.local:
            target = piece.word(at)
            if inside(target) and at not in found:
                raise ValueError(f"the frame's object points into dropped geometry at {at:#x}")
            struct.pack_into("<I", data, moved(at), moved(target))
        relocs[moved(at)] = info
    kept = {moved(h) for h in found}
    piece.symbols = [(n, moved(v) if sec == 1 else v, i, sec) for n, v, i, sec in piece.symbols]
    piece.data, piece.relocs = data, relocs
    return kept


def drawing(piece, items) -> int:
    """Append data blocks and a drawing list; returns the list's address. Items: (kind, texture symbol, batch)."""
    matrix = symbol(piece, MATRIX)
    words, relocs, now = [], {}, None
    put = lambda *values: words.extend(values)

    def sym(i, addend=0):
        relocs[len(words)] = i
        words.append(addend)

    for kind, texture, batch in items:
        program, state, shift = kind
        data = block(batch, shift)
        at = piece.append(data)
        if kind != now:
            put(0x01000000); sym(symbol(piece, program))
        put(0x03000001); sym(texture, 0x40000000)
        put(0x0E000000)
        if kind != now:
            put(0x05000005, 8); sym(matrix); put(0x20000000, 0, 0x01000404, 0x05000000, 0x6C04C001)
        else:
            put(0x05000001, 8); sym(matrix); put(0x6C04C001)
        put(0x07000001, 0x10); sym(symbol(piece, state)); put(0x6C08C005)
        if shift:
            put(0x05000001, 2); sym(symbol(piece, FADE)); put(0x6C01C00D)
        put(0x06010001, 0xE); sym(texture); put(0x6C07C00D + shift)
        put(0x14000004, 0x30000000 | len(data) // 16); sym(None, at); put(0, 0)
        now = kind
    words.append(0)
    start = piece.append(struct.pack(f"<{len(words)}I", *words))
    for i, s in relocs.items():
        piece.relocs[start + 4 * i] = piece.local if s is None else s << 8 | 2
    return start


def set_bounds(piece, box: int, head: int, end: int, low, high) -> None:
    was = struct.unpack_from("<6f", piece.data, box)
    size = [max(abs(a), abs(b), 1e-3) for a, b in zip(low, high)]
    was_size = [max(abs(was[k]), abs(was[k + 3])) for k in range(3)]
    near = lambda at, v: all(abs(x - y) <= 1e-4 * max(1, abs(y)) for x, y in zip(struct.unpack_from(f"<{len(v)}f", piece.data, at), v))
    centre = [(a + b) / 2 for a, b in zip(low, high)]
    radius = float(np.linalg.norm(np.subtract(high, low))) / 2
    for at in range(head, end - 48, 4):
        if near(at, (*was[:3], 1.0, *was[3:], 1.0)):
            struct.pack_into("<12f", piece.data, at, *low, 1.0, *high, 1.0, *centre, radius)
        elif near(at, (*(4 * x for x in was_size), 1.0, *(2 * x for x in was_size))):
            struct.pack_into("<8f", piece.data, at, *(4 * x for x in size), 1.0, *(2 * x for x in size), 0.0)
    struct.pack_into("<6f", piece.data, box, *low, *high)


def rebuild(ord_: bytes, orl: bytes, scene) -> tuple[bytes, bytes, dict]:
    """(pitch.ord, pitch.orl, {shape name: image}) with the scene in place of everything the frame draws."""
    piece = eagl_model.Piece(ord_, orl)
    found = {h: b for h, b in lists(piece).items() if "_collision_" not in zone_of(piece, h)}
    target_zone = next((z for end in ("_b_compile", "_a_compile", "_ground_compile") for z in map(lambda h: zone_of(piece, h), sorted(found))
                        if z.endswith(end)), None)
    if target_zone is None:
        raise ValueError("the frame stadium has no main zone")
    heads = sorted(compact(piece, found))
    shapes = shape_symbols(piece)
    if len(scene) > len(shapes):
        raise ValueError(f"the scene has {len(scene)} textures; {len(shapes)} are possible")
    if not scene:
        raise ValueError("the scene is empty")
    items, images, low, high = [], {}, np.full(3, np.inf), np.full(3, -np.inf)
    for (image, parts), (shape, sym) in zip(scene, sorted(shapes.items())):
        images[shape] = image
        for b in batches(parts):
            items.append((CUT_OUT if cut_out(image) else SOLID, sym, b))
        for pos, *_ in parts:
            low, high = np.minimum(low, pos.min(0)), np.maximum(high, pos.max(0))
    end_of_frame = len(piece.data)
    nothing = ((np.zeros(3), np.zeros(2), np.zeros(4)),) * 3
    items.sort(key=lambda i: i[0][2])  # see-through last
    empty = drawing(piece, [(SOLID, items[0][1], [nothing])])
    full = drawing(piece, items)
    target = next(h for h in heads if zone_of(piece, h) == target_zone)
    for head in heads:
        piece.pointer(head, full if head == target else empty)
    boxes = sorted(s[1] for s in piece.symbols if s[0].startswith("__BBOX:::"))
    box = max(b for b in boxes if b <= target)
    after = min([b for b in boxes if b > target] + [end_of_frame])
    set_bounds(piece, box, target, after, low.tolist(), high.tolist())
    return (*piece.files(), images)


def textures(names, images, size=64) -> bytes:
    """pitch.ssh: the scene's pictures under their shape names and tiny ones for the rest.

    Sides become powers of two from 16 to 1024, as in the game's own venues (each has a 1024x512 ground, a few 512 strips,
    and mostly 64 to 256 pictures); 8-bit pictures of at most 32 are enlarged to `size` without blur."""
    from PIL import Image
    grey = Image.new("RGBA", (16, 16), (128, 128, 128, 255))
    out = {}
    for n in sorted(names):
        im = images.get(n, grey)
        side = [max(16, min(MAX_SIDE, 2 ** round(np.log2(max(1, s))))) for s in im.size]
        if im.size[0] <= 32 and n in images:  # pixel art: enlarged without blur
            side = [max(s, size) for s in side]
        out[n] = im if im.size == tuple(side) else im.resize(side, Image.NEAREST if im.size[0] <= 32 else Image.LANCZOS)
    return ssh_pack.build(out)


def package(archive: bytes, glb: Path, extra: dict[str, bytes]) -> bytes:
    """A stadium archive (stadium.big, unpacked) made from the frame archive, the scene and replaced text files."""
    import disc_layer
    files = {n: archive[o:o + s] for n, o, s in disc_layer.big_index(archive)}
    files["pitch.ord"], files["pitch.orl"], images = rebuild(files["pitch.ord"], files["pitch.orl"], read_scene(glb))
    names = set(re.findall(rb"SHAPENAME=(\w+),", files["pitch.orl"]))
    files["pitch.ssh"] = textures({n.decode() for n in names}, images)
    for n, data in extra.items():
        if n not in files:
            raise ValueError(f"the stadium has no file {n}; it has {', '.join(sorted(files))}")
        files[n] = data
    return disc_layer.big_pack(files, 128)
