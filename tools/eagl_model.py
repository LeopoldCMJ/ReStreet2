#!/usr/bin/env python3
"""Build player models in the game's format (EAGL objects in DATA/MODELS.BIG) from skinned polygons.

A piece is an ELF object split in NAME.ord (.data) and NAME.orl (symbols, relocations). This keeps a piece of the game as the frame
(material, states, names: one Skin0 material and texture) and replaces what it draws:
  batch data (VIF): position V4-16 at 4, uv V4-16 at 0x3c, normal V3-32 at 0x74, up to 56 vertices;
    position = (u16 - 0x8000) / 0x4000 * the largest |coordinate| of the bounding box on that axis, 4th lane = 7 * matrix number;
    uv 0x1000 = 1.0, then the two output places * 3; normal / (512 * largest coordinate);
  batch header: output count, vertex count, bones, matrices, then the outputs (* 3) where a new strip starts (at most 12);
  matrices: up to four weights, each a float whose low bits hold 4 * the place in the bone list. Bones are record numbers of skel0000.
Evidence and bone numbers: docs/experiments/mod-content.md.
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field

MAX_OUT, MAX_STRIPS, MAX_BONES, MAX_MATRICES = 56, 13, 14, 30


@dataclass
class Vertex:
    pos: tuple
    normal: tuple
    uv: tuple
    weights: tuple  # ((bone, weight), ...)


@dataclass
class Mesh:
    strips: list = field(default_factory=list)  # each a list of Vertex (3 or more, strip order)
    # The game lights a player with its normals after the skin matrices, which carry the player's height / 72 and are not
    # renormalised: 72 / height here keeps the light of a short or tall player the same as at 72.
    normal_scale: float = 1.0

    def quad(self, a, b, c, d):
        """A four-cornered face, corners in order around it."""
        self.strips.append([a, b, d, c])


class Piece:
    def __init__(self, ord_: bytes, orl: bytes):
        self.elf = ord_ + orl
        shoff, = struct.unpack_from("<I", self.elf, 32)
        count, names = struct.unpack_from("<HH", self.elf, 48)
        heads = [list(struct.unpack_from("<10I", self.elf, shoff + 40 * i)) for i in range(count)]
        text = heads[names][4]
        name = lambda h: self.elf[text + h[0]:self.elf.index(b"\0", text + h[0])].decode()
        self.heads, self.names = heads, [name(h) for h in heads]
        body = lambda n: self.elf[heads[self.names.index(n)][4]:][:heads[self.names.index(n)][5]]
        self.data = bytearray(body(".data"))
        strings, symbols = body(".strtab"), body(".symtab")
        self.symbols = []
        for at in range(0, len(symbols), 16):
            n, value, size, info, other, section = struct.unpack_from("<IIIBBH", symbols, at)
            self.symbols.append((strings[n:strings.index(b"\0", n)].decode("latin-1"), value, info, section))
        relocs = body(".rel.data")
        self.relocs = dict(struct.unpack_from("<II", relocs, at) for at in range(0, len(relocs), 8))
        data_index = self.names.index(".data")
        self.local = next(i for i, s in enumerate(self.symbols) if s[2] & 15 == 3 and s[3] == data_index) << 8 | 2

    def word(self, at: int) -> int:
        return struct.unpack_from("<I", self.data, at)[0]

    def put(self, at: int, value: int) -> None:
        struct.pack_into("<I", self.data, at, value)

    def pointer(self, at: int, target: int) -> None:
        self.put(at, target)
        self.relocs[at] = self.local

    def append(self, blob: bytes) -> int:
        self.data += bytes(-len(self.data) % 16)
        at = len(self.data)
        self.data += blob + bytes(-len(blob) % 16)
        return at

    def files(self) -> tuple[bytes, bytes]:
        """(.ord, .orl) with the sections in their original order after .data."""
        heads = [list(h) for h in self.heads]
        data_at = self.names.index(".data")
        start = heads[data_at][4]
        out = bytearray(self.elf[:start]) + self.data
        out += bytes(-len(out) % 16)
        heads[data_at][5] = len(self.data)
        relocs = b"".join(struct.pack("<II", at, info) for at, info in sorted(self.relocs.items()))
        table = heads[self.names.index(".symtab")]
        symbols = bytearray(self.elf[table[4]:table[4] + table[5]])
        for i, s in enumerate(self.symbols):
            struct.pack_into("<I", symbols, 16 * i + 4, s[1])
        split = len(out)
        for i in sorted((i for i in range(len(heads)) if i != data_at and heads[i][5] and heads[i][1]), key=lambda i: heads[i][4]):
            blob = relocs if self.names[i] == ".rel.data" else bytes(symbols) if self.names[i] == ".symtab" else self.elf[heads[i][4]:heads[i][4] + heads[i][5]]
            # The section header table sits between sections in the original; here it goes last.
            out += bytes(-len(out) % max(1, heads[i][8]))
            heads[i][4], heads[i][5] = len(out), len(blob)
            out += blob
        out += bytes(-len(out) % 4)
        struct.pack_into("<I", out, 32, len(out))
        out += b"".join(struct.pack("<10I", *h) for h in heads)
        return bytes(out[:split]), bytes(out[split:])


def _batches(mesh: Mesh):
    batch, used = [], 0
    for strip in mesh.strips:
        if not 3 <= len(strip) <= MAX_OUT:
            raise ValueError(f"a strip has {len(strip)} vertices; 3 to {MAX_OUT} are possible")
        if batch and (used + len(strip) > MAX_OUT or len(batch) == MAX_STRIPS):
            yield batch
            batch, used = [], 0
        batch.append(strip)
        used += len(strip)
    if batch:
        yield batch


def weight_word(weight: float, place: int) -> int:
    w, = struct.unpack("<I", struct.pack("<f", weight))
    return (w & ~63) | place * 4


def rebuild(piece: Piece, mesh: Mesh, *, metrics=None) -> tuple[bytes, bytes]:
    """The piece with its drawing replaced by the mesh. The piece must have one material (hair and split pieces do)."""
    anim = next(i for i, s in enumerate(piece.symbols) if "EAGLAnimationBuffer" in s[0])
    sites = [at for at, info in piece.relocs.items() if info >> 8 == anim]
    if len(sites) != 1:
        raise ValueError("the frame piece must have exactly one material")
    if not mesh.strips:
        raise ValueError("the model has no faces")
    setup = sites[0]
    vertices = [v for s in mesh.strips for v in s]
    bones = sorted({b for v in vertices for b, w in v.weights if w > 0})
    if len(bones) > MAX_BONES:
        raise ValueError(f"the model uses {len(bones)} bones; {MAX_BONES} are possible")
    low = [min(v.pos[k] for v in vertices) for k in range(3)]
    high = [max(v.pos[k] for v in vertices) for k in range(3)]
    size = [max(abs(a), abs(b), 1e-3) for a, b in zip(low, high)]
    key = lambda v: tuple(sorted(((b, round(w, 3)) for b, w in v.weights if w > 0), key=lambda x: -x[1]))[:4]
    matrices: dict[tuple, int] = {}
    for v in vertices:
        matrices.setdefault(key(v), len(matrices))
    if len(matrices) > MAX_MATRICES:
        raise ValueError(f"the model uses {len(matrices)} different weightings; {MAX_MATRICES} are possible")
    if metrics is not None:
        metrics.update(bones=len(bones), weightings=len(matrices))

    table = b""
    for combo in matrices:
        total = sum(w for _, w in combo)
        row = [weight_word(w / total, bones.index(b)) for b, w in combo]
        table += struct.pack("<4I", *(row + [0] * (4 - len(row))))
    refs = []
    for n, batch in enumerate(_batches(mesh)):
        verts = [v for s in batch for v in s]
        k = len(verts)
        position = b"".join(struct.pack("<4H", *(min(65535, max(0, round(v.pos[a] / size[a] * 0x4000) + 0x8000)) for a in range(3)),
                                        7 * matrices[key(v)]) for v in verts)
        uv = b"".join(struct.pack("<4h", *(max(-32768, min(32767, round(c * 4096))) for c in v.uv), 3 * i, 3 * i) for i, v in enumerate(verts))
        normal = b""
        for v in verts:
            length = math.sqrt(sum(c * c for c in v.normal)) or 1.0
            normal += struct.pack("<3f", *(c * mesh.normal_scale / length / (512 * size[a]) for a, c in enumerate(v.normal)))
        data = struct.pack("<6I", 0x30000000, *([0x3F800000] * 4), 0x05000001) + struct.pack("<I", 0x6D00C004 | k << 16) + position
        data += struct.pack("<II", 0x05000000, 0x6D00803C | k << 16) + uv
        data += struct.pack("<III", 0x20000000, 0x40404040, 0x7800C074 | k << 16) + normal
        starts, at = [], 0
        for s in batch[:-1]:
            at += len(s)
            starts.append(at * 3)
        starts += [0] * (MAX_STRIPS - 1 - len(starts))
        head = struct.pack("<4I", 0x20000000, 0, 0, 0x6C01C000)
        if n == 0:
            head = struct.pack("<4I", 0x10000000, 0x20000000, 0, 0x6C004004 | len(matrices) << 16) + table + struct.pack("<I", 0x6C01C000)
        head += struct.pack("<4I", k, k, len(bones), len(matrices))
        for g in range(3):
            head += struct.pack("<I4B", 0x6E01C001 + g, *starts[4 * g:4 * g + 4])
        head += struct.pack("<I", 0x17000000)
        for blob in (data, head):
            blob += bytes(-len(blob) % 16)
            refs.append((piece.append(blob), len(blob) // 16))
    chain = piece.append(b"".join(struct.pack("<4I", 0x30000000 | qwc, 0, 0, 0) for _, qwc in refs) + struct.pack("<4I", 0x60000000, 0, 0, 0))
    for i, (at, _) in enumerate(refs):
        piece.pointer(chain + 16 * i + 4, at)
    old = [at for at in range(0, chain, 16) if piece.word(at) == 0x50000000 and piece.relocs.get(at + 4) == piece.local]
    if len(old) != 1:
        raise ValueError("the frame piece must have exactly one drawing list")
    piece.pointer(old[0] + 4, chain)
    # bone list and the size of the matrix upload that follows it
    bone_list = piece.append(struct.pack(f"<{len(bones)}I", *bones))
    if piece.word(setup - 4) >> 24 != 0x0B or piece.word(setup + 32) & 0xFF00FFFF != 0x6C004027:
        raise ValueError("the frame piece is laid out differently")
    piece.put(setup + 4, len(bones))
    piece.pointer(setup + 8, bone_list)
    piece.put(setup + 32, 0x6C004027 | 4 * len(bones) << 16)
    # bounding box, centre and the scales the game builds its matrices with
    box = next(s for s in piece.symbols if s[0].startswith("__BBOX:::"))[1]
    was = struct.unpack_from("<6f", piece.data, box)
    was_size = [max(abs(was[a]), abs(was[a + 3])) for a in range(3)]
    same = lambda at, values: all(abs(x - y) <= 1e-4 * max(1, abs(y)) for x, y in zip(struct.unpack_from(f"<{len(values)}f", piece.data, at), values))
    centre = [(a + b) / 2 for a, b in zip(low, high)]
    radius = math.dist(low, high) / 2
    found = [0, 0]
    for at in range(0, chain - 32, 4):
        if same(at, (*was[:3], 1.0, *was[3:6], 1.0)):
            struct.pack_into("<8f", piece.data, at, *low, 1.0, *high, 1.0)
            if at + 48 <= chain and same(at + 32, [(was[a] + was[a + 3]) / 2 for a in range(3)]):
                struct.pack_into("<4f", piece.data, at + 32, *centre, radius)
            found[0] += 1
        elif same(at, (*(4 * x for x in was_size), 1.0, *(2 * x for x in was_size))):
            struct.pack_into("<8f", piece.data, at, *(4 * x for x in size), 1.0, *(2 * x for x in size), 0.0)
            found[1] += 1
    if not found[0] or found[1] != 1:
        raise ValueError(f"the frame piece's bounds were not found ({found})")
    struct.pack_into("<6f", piece.data, box, *low, *high)
    return piece.files()
