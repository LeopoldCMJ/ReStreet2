"""versions.json (docs/versioning.md), the constants that must agree with it, and tools/semver.py against the vectors the
launcher's Rust tests also read (tests/data/semver_vectors.json)."""
import json, re, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import semver, versions  # noqa: E402

VECTORS = json.loads((ROOT / "tests/data/semver_vectors.json").read_text())


class VersionsFile(unittest.TestCase):
    def test_shape(self):
        v = versions.load()
        self.assertEqual(set(v), {"schema", "components", "formats"}); self.assertEqual(v["schema"], 1)
        self.assertEqual(tuple(v["components"]), versions.COMPONENTS)
        self.assertEqual(tuple(v["formats"]), versions.FORMATS)
        for name, value in v["components"].items(): self.assertTrue(semver.valid(value), f"{name}: {value!r}")
        for name, value in v["formats"].items(): self.assertTrue(type(value) is int and value >= 1, f"{name}: {value!r}")
        self.assertEqual(versions.format_version("launcher_protocol"), 1)

    def test_constants_agree(self):
        import mod_content, restreet_online
        f = versions.formats()
        self.assertEqual(restreet_online.PROTOCOL, f["online_protocol"])
        self.assertEqual(mod_content.SDK_VERSION, f["mod"])
        state = re.search(r"constexpr std::uint32_t kStateVersion = (\d+);", (ROOT / "engine/runtime/src/system.cpp").read_text())
        self.assertIsNotNone(state, "kStateVersion not found in engine/runtime/src/system.cpp")
        self.assertEqual(int(state[1]), f["save_state"])

    def test_launcher_files_agree(self):
        import release
        found = release.launcher_versions(ROOT)
        self.assertLessEqual(set(release.LAUNCHER_FILES), set(found))
        self.assertEqual(set(found.values()), {versions.component("launcher")}, found)


class Semver(unittest.TestCase):
    def test_parse(self):
        for s in VECTORS["parse"]["valid"]: self.assertEqual(str(semver.parse(s)), s); self.assertTrue(semver.valid(s))
        for s in VECTORS["parse"]["invalid"]:
            self.assertFalse(semver.valid(s), s)
            with self.assertRaises(ValueError, msg=s): semver.parse(s)
        self.assertEqual(semver.parse("1.2.3-rc.1+b.2"), (1, 2, 3, ("rc", "1"), ("b", "2")))

    def test_compare(self):
        for a, b, want in VECTORS["compare"]:
            self.assertEqual(semver.compare(a, b), want, (a, b)); self.assertEqual(semver.compare(b, a), -want, (b, a))
        self.assertGreaterEqual(len(VECTORS["compare"]) + len(VECTORS["satisfies"]) + len(VECTORS["parse"]["invalid"]), 40)

    def test_satisfies(self):
        for v, r, want in VECTORS["satisfies"]: self.assertIs(semver.satisfies(v, r), want, (v, r))
        for r in VECTORS["invalid_ranges"]:
            with self.assertRaises(ValueError, msg=repr(r)): semver.satisfies("1.0.0", r)
        with self.assertRaises(ValueError): semver.satisfies("0.1", "*")

    def test_legacy(self):
        for text, want in VECTORS["legacy"]: self.assertEqual(None if semver.legacy(text) is None else str(semver.legacy(text)), want, text)
        for a, b, want in VECTORS["legacy_compare"]:
            x, y = semver.legacy(a), semver.legacy(b)
            self.assertEqual(semver.compare(x, y), want, (a, b)); self.assertEqual(semver.compare(y, x), -want, (b, a))


if __name__ == "__main__":
    unittest.main()
