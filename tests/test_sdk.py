import json, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import game_edits, glb, mod_content, mod_model, sdk, stadium_model  # noqa: E402


class Sdk(unittest.TestCase):
    def test_templates_are_valid(self):
        with tempfile.TemporaryDirectory() as td:
            for kind in ("team", "player", "model", "stadium", "rules", "memory", "texture"):
                sdk.new(kind, f"a-{kind}", Path(td))
                at = Path(td, f"a-{kind}")
                self.assertTrue((at / "mod.json").is_file())
                if (at / "content.json").is_file(): mod_content.read(at / "content.json")
            parts, image = mod_model.read_glb(Path(td, "a-model/models/body.glb"))
            self.assertEqual(sorted(p[0] for p in parts), sorted(glb.BONES)); self.assertEqual(image.size, (64, 64))
            self.assertGreater(len(stadium_model.read_scene(Path(td, "a-stadium/models/stadium.glb"))), 3)

    def test_memory(self):
        self.assertEqual(mod_content.memory_lines([{"address": "0x4c1234", "value": 1.5}]), ["1 4c1234 4 3fc00000"])
        for bad in ({"address": "0x123456", "value": 1}, {"address": "0x4c1235", "value": 1}, {"address": "x", "value": 1}, {"address": "0x4c1234", "bytes": 3, "value": 1},
                    {"address": "0x4c1234", "bytes": 1, "value": 256}, {"address": "0x4c1234", "value": 1, "more": 1}):
            with self.assertRaises(ValueError): mod_content.memory_lines([bad])

    def test_boxes(self):
        with tempfile.TemporaryDirectory() as td:
            from PIL import Image
            glb.Character().box("head", (-4, 24, -4), (8, 8, 8), (0, 0)).save(Path(td, "x.glb"), Image.new("RGBA", (64, 64), (1, 2, 3, 255)))
            (bone, pos, nor, uv, tri), = mod_model.read_glb(Path(td, "x.glb"))[0]
            self.assertEqual((bone, len(pos), len(tri)), ("head", 24, 12))
            import numpy as np
            for t in tri:  # outside is counter-clockwise
                a, b, c = pos[t]; self.assertGreater(float(np.dot(np.cross(b - a, c - a), nor[t[0]])), 0)
            with self.assertRaises(ValueError): glb.Character().box("tail", (0, 0, 0), (1, 1, 1), (0, 0))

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
