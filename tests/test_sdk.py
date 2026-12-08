import json, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import game_edits, glb, mod_content, mod_model, rig, sdk, stadium_model  # noqa: E402
from unittest import mock  # noqa: E402
from tests import fake_skeleton  # noqa: E402


class Sdk(unittest.TestCase):
    def test_templates_are_valid(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(rig, "load", fake_skeleton.bones):
            for kind in ("team", "player", "model", "stadium", "rules", "memory", "texture"):
                sdk.new(kind, f"a-{kind}", Path(td))
                at = Path(td, f"a-{kind}")
                self.assertTrue((at / "mod.json").is_file())
                if (at / "content.json").is_file(): mod_content.read(at / "content.json")
            parts, image, bind = mod_model.read_glb(Path(td, "a-model/models/body.glb"))
            used = mod_model.used_joints(parts)
            self.assertTrue({"head", "pelvis", "shin.L", "hand.R"} <= used <= set(rig.RECORDS)); self.assertEqual(image.size, (64, 64))
            mod_model.check_bind(bind, fake_skeleton.bones(), used)
            mesh = mod_model.to_mesh(parts, fake_skeleton.bones())
            self.assertLessEqual(len({b for s in mesh.strips for v in s for b, _ in v.weights}), 14)
            self.assertGreater(len(stadium_model.read_scene(Path(td, "a-stadium/models/stadium.glb"))), 3)

    def test_memory(self):
        self.assertEqual(mod_content.memory_lines([{"address": "0x4c1234", "value": 1.5}]), ["1 4c1234 4 3fc00000"])
        for bad in ({"address": "0x123456", "value": 1}, {"address": "0x4c1235", "value": 1}, {"address": "x", "value": 1}, {"address": "0x4c1234", "bytes": 3, "value": 1},
                    {"address": "0x4c1234", "bytes": 1, "value": 256}, {"address": "0x4c1234", "value": 1, "more": 1}):
            with self.assertRaises(ValueError): mod_content.memory_lines([bad])

    def test_boxes(self):
        with tempfile.TemporaryDirectory() as td:
            from PIL import Image
            import numpy as np
            bones = fake_skeleton.bones()
            glb.Character().box("head", (-4, 24, -4), (8, 8, 8), (0, 0)).box(("pelvis", "shin.L"), (0, 0, -2), (4, 12, 4), (0, 16)) \
                .save(Path(td, "x.glb"), Image.new("RGBA", (64, 64), (1, 2, 3, 255)), bones)
            parts, _, bind = mod_model.read_glb(Path(td, "x.glb"))
            (pos, nor, uv, joints, weights, tri), leg = parts
            self.assertEqual((len(pos), len(tri), {j[0] for j in joints}), (24, 12, {"head"}))
            for t in tri:  # outside is counter-clockwise
                a, b, c = pos[t]; self.assertGreater(float(np.dot(np.cross(b - a, c - a), nor[t[0]])), 0)
            # a box on two bones: its top follows the first, its bottom the second
            for p, j, w in zip(leg[0], leg[3], leg[4]):
                self.assertEqual((j[0], j[1]), ("pelvis", "shin.L")); self.assertAlmostEqual(float(w[0]), float(p[1]) / .75, places=5)
            self.assertEqual(set(bind), {"head", "pelvis", "shin.L"})
            mod_model.check_bind(bind, bones, mod_model.used_joints(parts))
            with self.assertRaises(ValueError): glb.Character().box("tail", (0, 0, 0), (1, 1, 1), (0, 0))
            # an arm modelled hanging, rolled out to the left: its far end goes to +x
            glb.Character().box("upper_arm.L", (4, 12, -2), (4, 12, 4), (0, 0), roll=np.pi / 2, pivot=(6, 24, 0)) \
                .save(Path(td, "a.glb"), Image.new("RGBA", (64, 64)), bones)
            (pos, *_), = mod_model.read_glb(Path(td, "a.glb"))[0]
            self.assertAlmostEqual(float(pos[:, 0].max()), 18 / 16, places=5); self.assertAlmostEqual(float(pos[:, 1].min()), 22 / 16, places=5)

    def test_rig(self):
        bones = fake_skeleton.bones()
        self.assertEqual((len(bones), bones[46].name, bones[42].name), (56, "thigh.R", "shin.L"))
        self.assertEqual(bones[48].game, (4, 24, 0)); self.assertAlmostEqual(bones[48].glb[0], -4 / rig.METRE)  # the game's right is a GLB's -x
        with tempfile.TemporaryDirectory() as td:
            rig.template(Path(td, "rig.glb"), bones)
            raw = Path(td, "rig.glb").read_bytes(); n, = __import__("struct").unpack_from("<I", raw, 12); doc = json.loads(raw[20:20 + n])
            self.assertEqual([doc["nodes"][j]["name"] for j in doc["skins"][0]["joints"]], [rig.NAMES[r] for r in range(56)])

    def test_code_edits(self):
        entry = {"unit": "u.cpp", "after": "L_1:", "before": "L_2:", "edits": [["x = 1;", "x = 2;"]]}
        text = "using namespace ps2;\nL_1:\nx = 1;\nL_2:\nx = 1;\n"
        self.assertEqual(game_edits.edit_unit(text, entry, "H\n"), "using namespace ps2;\nH\nL_1:\nx = 2;\nL_2:\nx = 1;\n")
        with self.assertRaises(ValueError): game_edits.edit_unit(text.replace("x = 1;\nL_2", "L_2"), entry, "H\n")
        for e in json.loads((ROOT / "game/code-edits.json").read_text()): self.assertTrue(e["why"] and e["edits"])


class Clean(unittest.TestCase):
    def test_nothing_of_the_game(self):
        """No file that could come from the disc, no personal path."""
        import subprocess
        files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split("\n")
        for f in filter(None, files):
            p = ROOT / f
            self.assertFalse(p.suffix.lower() in (".iso", ".bin", ".elf", ".viv", ".big", ".bh", ".ssh", ".ord", ".orl", ".ps2", ".state", ".ppm", ".irx"), f)
            data = p.read_bytes()
            self.assertFalse(data[:4] in (b"SHPS", b"BIGF", b"BIG4", b"\x7fELF") or data[:2] == b"\x10\xfb", f)
            self.assertNotIn(b"/home" + b"/", data, f)


if __name__ == "__main__":
    unittest.main()
