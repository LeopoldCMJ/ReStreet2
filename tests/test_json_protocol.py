"""The launcher's interface: `restreet COMMAND --json` prints one JSON event per line (docs/json-protocol.md). No game, no disc, a few seconds."""
import json, os, re, subprocess, sys, tempfile, time, unittest, zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
LEVELS = {"info", "warning", "error"}
FIELDS = {"stage": {"name": str, "index": int, "count": int}, "progress": {"done": int, "total": int}, "log": {"level": str, "text": str},
          "error": {"code": str, "text": str}, "result": {}, "done": {"ok": bool}}


class Protocol(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(); self.tmp = Path(self.td.name)
        self.data = self.tmp / "data"
        self.env = {k: v for k, v in os.environ.items() if k not in ("RESTREET_HOME", "RESTREET_BUILD", "RESTREET_EXE", "RESTREET_WGPU")}
        self.env.update(RESTREET_DATA=str(self.data), HOME=str(self.tmp / "home"))

    def tearDown(self):
        self.td.cleanup()

    def run_json(self, *args, ok=None, code=None):
        """The events of one run, after checking each line and that exactly one done ends it."""
        p = subprocess.run([sys.executable, str(ROOT / "restreet"), *map(str, args), "--json"], capture_output=True, text=True, env=self.env, timeout=120)
        events = []
        for line in p.stdout.splitlines():
            e = json.loads(line)
            self.assertIsInstance(e, dict, line)
            self.assertIn(e.get("event"), FIELDS, line)
            for field, kind in FIELDS[e["event"]].items():
                self.assertIs(type(e.get(field)), kind, f"{field} of {line}")
            if e["event"] == "log": self.assertIn(e["level"], LEVELS)
            if e["event"] == "error": self.assertRegex(e["code"], r"^[a-z][a-z_]*$")
            if e["event"] == "stage":
                self.assertTrue(1 <= e["index"] <= e["count"]); self.assertIn(e.get("skipped", False), (True, False))
            if e["event"] == "progress": self.assertTrue(0 <= e["done"] <= e["total"])
            events.append(e)
        self.assertTrue(events, p.stderr)
        self.assertEqual([e["event"] for e in events].count("done"), 1, p.stdout)
        self.assertEqual(events[-1]["event"], "done")
        errors = [e for e in events if e["event"] == "error"]
        self.assertLessEqual(len(errors), 1)
        done = events[-1]["ok"]
        self.assertEqual(done, not errors and p.returncode == 0, p.stdout + p.stderr)
        if ok is not None: self.assertEqual(done, ok, p.stdout + p.stderr)
        if code is not None: self.assertIn(errors[0]["code"], (code,) if isinstance(code, str) else code)
        return events

    def result(self, events):
        found = [e for e in events if e["event"] == "result"]
        self.assertEqual(len(found), 1, events)
        return found[0]

    def test_doctor(self):
        r = self.result(self.run_json("doctor"))
        self.assertIsInstance(r["ok"], bool)
        ids = [i["id"] for i in r["items"]]
        self.assertIn("compiler", ids); self.assertIn("python", ids)
        for i in r["items"]:
            self.assertEqual(set(i), {"id", "ok", "label", "fix"})
            self.assertIsInstance(i["ok"], bool); self.assertIsInstance(i["label"], str)
            self.assertTrue(i["fix"] is None or isinstance(i["fix"], str))
        if sys.platform == "darwin":
            self.assertEqual(next(i for i in r["items"] if i["id"] == "compiler")["fix"], "xcode-select")
        self.assertEqual(r["ok"], all(i["ok"] for i in r["items"]))
        for h in r["hints"]: self.assertEqual(set(h), {"what", "why", "fix"})

    def test_version(self):
        r = self.result(self.run_json("version", ok=True))
        for field in ("version", "python", "platform", "machine"): self.assertIsInstance(r[field], str)
        self.assertEqual(r["platform"], sys.platform)
        self.assertTrue(r["commit"] is None or isinstance(r["commit"], str))
        import versions
        self.assertEqual((r["components"], r["formats"]), (versions.components(), versions.formats()))
        self.assertEqual(r["protocol"], 1); self.assertEqual(r["protocol"], r["formats"]["launcher_protocol"])

    def test_check_disc(self):
        iso = self.tmp / "fake.iso"; iso.write_bytes(os.urandom(3 << 20))
        events = self.run_json("check-disc", iso, ok=False, code="wrong_disc")
        progress = [e for e in events if e["event"] == "progress"]
        self.assertTrue(progress); self.assertEqual(progress[-1]["done"], 3 << 20)
        self.run_json("check-disc", self.tmp / "none.iso", ok=False, code="no_file")

    def test_setup_and_build_without_a_disc(self):
        iso = self.tmp / "fake.iso"; iso.write_bytes(b"\0" * 4096)
        self.run_json("setup", iso, ok=False, code=("missing_requirements", "wrong_disc"))
        self.run_json("setup", self.tmp / "none.iso", ok=False, code="no_file")
        self.run_json("build", ok=False, code="not_set_up")
        self.run_json("play", ok=False, code="not_set_up")
        self.assertFalse((self.data / "disc").exists())

    def test_mods(self):
        self.assertEqual(self.result(self.run_json("mods", ok=True))["mods"], [])
        good = self.tmp / "src" / "good"; (good / "files").mkdir(parents=True)
        (good / "mod.json").write_text('{"name": "Good", "version": "1.0", "priority": 50}'); (good / "files" / "A.BIN").write_bytes(b"x")
        r = self.result(self.run_json("mod-add", good, ok=True))
        self.assertEqual((r["folder"], r["setup_script"]), ("good", None)); self.assertTrue(Path(r["path"], "mod.json").is_file())
        self.run_json("mod-add", good, ok=False, code="mod_exists")
        self.run_json("mod-add", self.tmp / "nothing", ok=False, code="not_found")
        self.run_json("mod-add", "file://" + str(self.tmp / "no-repo.git"), ok=False, code="download_failed")
        with zipfile.ZipFile(self.tmp / "bad.zip", "w") as z:  # a zip with the mod's folder inside
            z.writestr("broken/mod.json", '{"name": "Broken"}'); z.writestr("__MACOSX/broken/._mod.json", "")
        self.assertEqual(self.result(self.run_json("mod-add", self.tmp / "bad.zip", ok=True))["folder"], "broken")
        with zipfile.ZipFile(self.tmp / "flat.zip", "w") as z:  # a zip of the mod's files
            z.writestr("mod.json", '{"name": "Flat", "version": "1", "priority": 1}'); z.writestr("files/B.BIN", "y")
        self.assertEqual(self.result(self.run_json("mod-add", self.tmp / "flat.zip", ok=True))["folder"], "flat")
        with zipfile.ZipFile(self.tmp / "empty.zip", "w") as z: z.writestr("readme.txt", "no mod here")
        self.run_json("mod-add", self.tmp / "empty.zip", ok=False, code="mod_error")
        self.assertEqual(sorted(p.name for p in (self.data / "mods").iterdir()), ["broken", "flat", "good"])

        events = self.run_json("mods", ok=False, code="mod_error")
        r = self.result(events); mods = {m["folder"]: m for m in r["mods"]}
        self.assertEqual(set(mods), {"broken", "flat", "good"})
        for m in mods.values():
            self.assertEqual(set(m), {"folder", "name", "version", "path", "enabled", "ok", "errors", "warnings", "compatibility", "compatibility_reason"})
            self.assertTrue(m["enabled"])
        self.assertFalse(mods["broken"]["ok"]); self.assertTrue(mods["broken"]["errors"])
        self.assertTrue(all(e.startswith("broken: ") for e in mods["broken"]["errors"]))
        self.assertEqual((mods["good"]["errors"], mods["good"]["name"]), ([], "Good"))
        self.assertIs(r["checked_with_disc"], False)

        self.assertIs(self.result(self.run_json("mod-switch", "broken", "off", ok=True))["enabled"], False)
        mods = {m["folder"]: m for m in self.result(self.run_json("mods", ok=True))["mods"]}  # a mod that is off does not stop the game
        self.assertIs(mods["broken"]["enabled"], False); self.assertIs(mods["good"]["enabled"], True)
        self.run_json("mod-switch", "nothing", "on", ok=False, code="not_found")
        (self.data / "mods" / "flat").rename(self.data / "mods" / "flat.off")
        self.assertIs({m["folder"]: m for m in self.result(self.run_json("mods"))["mods"]}["flat.off"]["enabled"], False)
        self.assertEqual(self.result(self.run_json("mod-switch", "flat.off", "on", ok=True))["folder"], "flat")

    def test_nothing_written_in_the_source(self):
        start = time.time() - 1
        iso = self.tmp / "fake.iso"; iso.write_bytes(b"\0" * 4096)
        for args in (("doctor",), ("version",), ("check-disc", iso), ("mods",), ("build",), ("setup", iso)): self.run_json(*args)
        new = [p for p in ROOT.rglob("*") if not {".git", "launcher"} & set(p.relative_to(ROOT).parts) and p.is_file() and p.stat().st_mtime > start]
        self.assertEqual(new, [])


class DataFolder(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(); self.home = Path(self.td.name)
        with mock.patch.dict(os.environ, {"RESTREET_DATA": str(self.home / "unused")}):
            import paths
        self.paths = paths

    def tearDown(self):
        self.td.cleanup()

    def test_macos_moves_the_old_folder_once(self):
        old, new = self.home / ".local/share/restreet", self.home / "Library/Application Support/ReStreet"
        (old / "disc").mkdir(parents=True); (old / "card.ps2").write_bytes(b"card")
        (old / "layers/play").mkdir(parents=True); (old / "layers/play/disc_manifest.tsv").write_text(f"FILE\t0\t1\t2\tA\t{old}/layers/play/files/A\n")
        self.assertEqual(self.paths.data_home({}, "darwin", self.home), new)
        self.assertFalse(old.exists())
        self.assertEqual((new / "card.ps2").read_bytes(), b"card"); self.assertTrue((new / "disc").is_dir())
        self.assertEqual((new / "layers/play/disc_manifest.tsv").read_text(), f"FILE\t0\t1\t2\tA\t{new}/layers/play/files/A\n")
        old.mkdir(parents=True)  # once only: a new folder is never replaced
        self.assertEqual(self.paths.data_home({}, "darwin", self.home), new)
        self.assertTrue(old.is_dir()); self.assertEqual((new / "card.ps2").read_bytes(), b"card")

    def test_macos_move_when_the_launcher_names_the_folder(self):
        old, new = self.home / ".local/share/restreet", self.home / "Library/Application Support/ReStreet"
        (old / "logs").mkdir(parents=True); (old / "logs/a.log").write_text("a"); (old / "card.ps2").write_bytes(b"card")
        (new / "logs").mkdir(parents=True); (new / "logs/b.log").write_text("b"); (new / "launcher.json").write_text("{}")
        self.assertEqual(self.paths.data_home({"RESTREET_DATA": str(new)}, "darwin", self.home), new)
        self.assertFalse(old.exists())
        self.assertEqual((new / "card.ps2").read_bytes(), b"card")
        self.assertEqual(sorted(p.name for p in (new / "logs").iterdir()), ["a.log", "b.log"])
        old.mkdir(parents=True); (old / "card.ps2").write_bytes(b"other")  # once only
        self.assertEqual(self.paths.data_home({"RESTREET_DATA": str(new)}, "darwin", self.home), new)
        self.assertEqual((new / "card.ps2").read_bytes(), b"card")

    def test_other_choices(self):
        old = self.home / ".local/share/restreet"; old.mkdir(parents=True)
        self.assertEqual(self.paths.data_home({}, "linux", self.home), old)
        self.assertEqual(self.paths.data_home({"RESTREET_HOME": "/x/home"}, "darwin", self.home), Path("/x/home"))
        self.assertEqual(self.paths.data_home({"RESTREET_DATA": "/x/data", "RESTREET_HOME": "/x/home"}, "darwin", self.home), Path("/x/data"))
        self.assertTrue(old.is_dir())
        self.assertEqual(self.paths.data_home({}, "darwin", self.home / "empty"), self.home / "empty/Library/Application Support/ReStreet")

    def test_build_and_wgpu_follow_restreet_data(self):
        env = {**{k: v for k, v in os.environ.items() if not k.startswith("RESTREET_")}, "PYTHONDONTWRITEBYTECODE": "1"}
        show = [sys.executable, "-c", "import paths; print(paths.HOME); print(paths.BUILD); print(paths.WGPU)"]
        out = subprocess.run(show, cwd=ROOT / "tools", env={**env, "RESTREET_DATA": "/x/data"}, capture_output=True, text=True).stdout.split()
        self.assertEqual([Path(p) for p in out], [Path("/x/data"), Path("/x/data/build"), Path("/x/data/third_party/wgpu-native")])
        out = subprocess.run(show, cwd=ROOT / "tools", env={**env, "RESTREET_HOME": "/x/home"}, capture_output=True, text=True).stdout.split()
        self.assertEqual([Path(p) for p in out], [Path("/x/home"), ROOT / "build", ROOT / "engine/third_party/wgpu-native"])


if __name__ == "__main__":
    unittest.main()
