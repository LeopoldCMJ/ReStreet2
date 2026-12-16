"""Small GLB writer for mods: blocky characters and scenes, without a 3D program.

Character: Character().box("head", origin=(-4, 24, -4), size=(8, 8, 8), uv=(0, 0)) ... .save("player.glb", image, rig.load())
  Sizes are in pixels of 1/16 metre (Character(scale) changes that), y up, facing +z, the character's left at +x, feet at y 0. `uv` is the top
  left corner of the box's unfolded picture (the usual layout: top and bottom above, then right side, front, left side, back).
  A box follows one bone of the game's skeleton (names: rig.NAMES), or a pair (top, bottom): its vertices are shared between the two by height,
  so a block leg can hang from the pelvis and keep its sole on the shin. The result is a GLB rigged to the game's skeleton, in its T pose: put
  the boxes where the game's bones are (rig.Bone.glb, in metres) or turn them there (`lean`, `roll`, `move`).

Scene: s = Scene(); s.material("floor", image); s.quad("floor", p0, p1, p2, p3, repeat=(4, 4)); s.box("wall", (x0, y0, z0), (x1, y1, z1)); s.save("stadium.glb")
  In metres. Pitch: x -16.83 to 16.83, z -9.35 to 9.35; goals at both x ends, 5.16 wide, 1.37 high.
"""
from __future__ import annotations

import io, json, math, struct



def png(image) -> bytes:
    b = io.BytesIO(); image.convert("RGBA").save(b, "PNG"); return b.getvalue()


class _Buffer:
    def __init__(self): self.blob, self.views, self.accessors = bytearray(), [], []

    def view(self, data: bytes) -> int:
        while len(self.blob) % 4: self.blob.append(0)
        self.views.append({"buffer": 0, "byteOffset": len(self.blob), "byteLength": len(data)}); self.blob += data
        return len(self.views) - 1

    def array(self, rows, fmt, component, kind, limits=False) -> int:
        a = {"bufferView": self.view(b"".join(struct.pack("<" + fmt * len(r), *r) for r in rows)), "componentType": component, "count": len(rows), "type": kind}
        if limits: a["min"], a["max"] = [float(min(c)) for c in zip(*rows)], [float(max(c)) for c in zip(*rows)]
        self.accessors.append(a)
        return len(self.accessors) - 1


def _write(path, doc, buf):
    doc.update(asset={"version": "2.0"}, bufferViews=buf.views, accessors=buf.accessors, buffers=[{"byteLength": len(buf.blob)}])
    text = json.dumps(doc, separators=(",", ":")).encode(); text += b" " * (-len(text) % 4)
    while len(buf.blob) % 4: buf.blob.append(0)
    with open(path, "wb") as f:
        f.write(b"glTF" + struct.pack("<III", 2, 28 + len(text) + len(buf.blob), len(text)) + b"JSON" + text + struct.pack("<I", len(buf.blob)) + b"BIN\0" + bytes(buf.blob))


class Character:
    def __init__(self, scale=1 / 16): self.boxes, self.scale = [], scale

    def box(self, bone, origin, size, uv, inflate=0.0, mirror=False, unfold=None, lean=0.0, pivot=(0, 0, 0), roll=0.0, move=(0, 0, 0)):
        """`bone`: a bone name, or (top, bottom) names. `unfold`: the (width, height, depth) the picture is laid out for, when it is not the
        box's own size. `lean`: turned forward about the x axis through `pivot`, in radians; then `roll` about the z axis through `pivot`
        (positive turns +y towards -x); then moved by `move`. All in the box's units, multiplied by `self.scale` at the end."""
        import rig
        for b in ((bone,) if isinstance(bone, str) else bone):
            if b not in rig.RECORDS: raise ValueError(f"{b}: not a bone of the game (rig.NAMES)")
        if not isinstance(bone, str) and len(bone) != 2: raise ValueError("a box follows one bone or (top, bottom)")
        self.boxes.append((bone, origin, size, uv, inflate, mirror, unfold or size, lean, pivot, roll, move)); return self

    def save(self, path, image, bones):
        """`bones`: the game's skeleton (rig.load() or rig.from_layer(layer)), for the joints' bind positions."""
        import rig
        named = rig.by_name(bones)
        used = sorted({b for box in self.boxes for b in ((box[0],) if isinstance(box[0], str) else box[0])}, key=lambda n: rig.RECORDS[n])
        tw, th = image.size; buf, meshes = _Buffer(), []
        for n, (bone, o, s, (u, v), grow, mirror, (w, h, d), lean, pivot, roll, move) in enumerate(self.boxes):
            x0, y0, z0 = (c - grow for c in o); x1, y1, z1 = (c + k + grow for c, k in zip(o, s))
            # (corners seen from outside: top left, top right, bottom right, bottom left), normal, picture rectangle
            faces = [(((x0, y1, z1), (x1, y1, z1), (x1, y0, z1), (x0, y0, z1)), (0, 0, 1), (u + d, v + d, w, h)),
                     (((x1, y1, z0), (x0, y1, z0), (x0, y0, z0), (x1, y0, z0)), (0, 0, -1), (u + d + w + d, v + d, w, h)),
                     (((x0, y1, z0), (x0, y1, z1), (x0, y0, z1), (x0, y0, z0)), (-1, 0, 0), (u, v + d, d, h)),
                     (((x1, y1, z1), (x1, y1, z0), (x1, y0, z0), (x1, y0, z1)), (1, 0, 0), (u + d + w, v + d, d, h)),
                     (((x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1)), (0, 1, 0), (u + d, v, w, d)),
                     (((x0, y0, z1), (x1, y0, z1), (x1, y0, z0), (x0, y0, z0)), (0, -1, 0), (u + d + w, v, w, d))]
            if mirror:  # the picture is drawn for the other side: the left and right sides change places, every side is turned over
                faces[2], faces[3] = (*faces[2][:2], faces[3][2]), (*faces[3][:2], faces[2][2])
            pos, nor, tex, tri, joints, weights = [], [], [], [], [], []
            cl, sl, cr, sr = math.cos(lean), math.sin(lean), math.cos(roll), math.sin(roll)

            def place(p, offset=True):
                x, y, z = (p[k] - pivot[k] for k in range(3)) if offset else p
                y, z = y * cl + z * sl, z * cl - y * sl
                x, y = x * cr - y * sr, x * sr + y * cr
                return (x + pivot[0] + move[0], y + pivot[1] + move[1], z + pivot[2] + move[2]) if offset else (x, y, z)
            for corners, normal, (fx, fy, fw, fh) in faces:
                a, b = (fx + fw, fx) if mirror else (fx, fx + fw)
                base = len(pos)
                for p, q in zip(corners, ((a, fy), (b, fy), (b, fy + fh), (a, fy + fh))):
                    pos.append(tuple(c * self.scale for c in place(p))); nor.append(place(normal, False)); tex.append((q[0] / tw, q[1] / th))
                    if isinstance(bone, str):
                        joints.append((used.index(bone), 0, 0, 0)); weights.append((1.0, 0.0, 0.0, 0.0))
                    else:
                        t = (p[1] - y0) / (y1 - y0) if y1 > y0 else 1.0
                        joints.append((used.index(bone[0]), used.index(bone[1]), 0, 0)); weights.append((t, 1.0 - t, 0.0, 0.0))
                tri += [(base, base + 3, base + 2), (base, base + 2, base + 1)]
            name = bone if isinstance(bone, str) else "-".join(bone)
            meshes.append({"name": f"{name} {n}", "primitives": [{"material": 0, "attributes": {
                "POSITION": buf.array(pos, "f", 5126, "VEC3", True), "NORMAL": buf.array(nor, "f", 5126, "VEC3"), "TEXCOORD_0": buf.array(tex, "f", 5126, "VEC2"),
                "JOINTS_0": buf.array(joints, "B", 5121, "VEC4"), "WEIGHTS_0": buf.array(weights, "f", 5126, "VEC4")},
                "indices": buf.array([(i,) for t in tri for i in t], "H", 5123, "SCALAR")}]})
        at = [named[b].glb for b in used]
        joint_nodes = [{"name": b, "translation": list(p)} for b, p in zip(used, at)]
        first = len(joint_nodes)
        nodes = joint_nodes + [{"name": m["name"], "mesh": i, "skin": 0} for i, m in enumerate(meshes)]
        inverse = [(1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -p[0], -p[1], -p[2], 1) for p in at]
        _write(path, {"scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}], "nodes": nodes, "meshes": meshes,
                      "skins": [{"joints": list(range(first)), "inverseBindMatrices": buf.array(inverse, "f", 5126, "MAT4")}],
                      "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}], "textures": [{"source": 0}],
                      "images": [{"bufferView": buf.view(png(image)), "mimeType": "image/png"}]}, buf)


class Scene:
    def __init__(self): self.images, self.parts, self.movers = {}, {}, {}

    def material(self, name, image): self.images[name] = image; self.parts.setdefault(name, []); return self

    def mover(self, name):
        """A part that travels along a path (content.json movers[name]); model it where it is at the path's first point.
        It shares this scene's materials."""
        if name not in self.movers:
            m = Scene(); m.images, m.parts = self.images, {k: [] for k in self.parts}; self.movers[name] = m
        m = self.movers[name]
        for k in self.parts: m.parts.setdefault(k, [])
        return m

    def quad(self, material, a, b, c, d, repeat=(1, 1), light=1.0):
        """Corners counter-clockwise seen from the front; the picture's top left is at d, bottom left at a."""
        self.parts[material].append(((a, b, c, d), repeat, light)); return self

    def box(self, material, low, high, scale=1.0, lights=(1.0, 0.8, 0.6), bottom=False):
        (x0, y0, z0), (x1, y1, z1) = low, high; w, h, d = (x1 - x0) / scale, (y1 - y0) / scale, (z1 - z0) / scale; top, front, side = lights
        self.quad(material, (x0, y1, z1), (x1, y1, z1), (x1, y1, z0), (x0, y1, z0), (w, d), top)
        self.quad(material, (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1), (w, h), front)
        self.quad(material, (x1, y0, z0), (x0, y0, z0), (x0, y1, z0), (x1, y1, z0), (w, h), front)
        self.quad(material, (x1, y0, z1), (x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (d, h), side)
        self.quad(material, (x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0), (d, h), side)
        if bottom: self.quad(material, (x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1), (w, d), 0.5)
        return self

    def save(self, path):
        buf, groups = _Buffer(), [("scene", self)] + [(f"mover:{k}", m) for k, m in self.movers.items()]
        names = [n for n in self.images if any(g.parts.get(n) for _, g in groups)]
        meshes = []
        for _, g in groups:
            prims = []
            for m, name in enumerate(names):
                if not g.parts.get(name): continue
                pos, tex, col, tri = [], [], [], []
                for corners, (ru, rv), light in g.parts[name]:
                    base, k = len(pos), max(0, min(255, round(light * 255)))
                    for p, q in zip(corners, ((0, rv), (ru, rv), (ru, 0), (0, 0))): pos.append(tuple(map(float, p))); tex.append(q); col.append((k, k, k, 255))
                    tri += [base, base + 1, base + 2, base, base + 2, base + 3]
                prims.append({"material": m, "attributes": {"POSITION": buf.array(pos, "f", 5126, "VEC3", True), "TEXCOORD_0": buf.array(tex, "f", 5126, "VEC2"),
                              "COLOR_0": buf.array(col, "B", 5121, "VEC4")}, "indices": buf.array([(i,) for i in tri], "I", 5125, "SCALAR")})
                buf.accessors[prims[-1]["attributes"]["COLOR_0"]]["normalized"] = True
            meshes.append({"primitives": prims})
        keep = [i for i, m in enumerate(meshes) if m["primitives"]]
        _write(path, {"scene": 0, "scenes": [{"nodes": list(range(len(keep)))}],
                      "nodes": [{"name": groups[i][0], "mesh": j} for j, i in enumerate(keep)], "meshes": [meshes[i] for i in keep],
                      "materials": [{"name": n, "pbrMetallicRoughness": {"baseColorTexture": {"index": i}}} for i, n in enumerate(names)],
                      "textures": [{"source": i} for i in range(len(names))],
                      "images": [{"bufferView": buf.view(png(self.images[n])), "mimeType": "image/png"} for n in names]}, buf)
