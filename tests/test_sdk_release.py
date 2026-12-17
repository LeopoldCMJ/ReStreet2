"""Public SDK contract, including SDK -> GitHub fixture -> managed installation."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tests")]
import test_runtimes as rt
import install_state, sdk_pack, versions


class SdkRelease(rt.Base):
    def setUp(self):
        super().setUp()
        # The CLI resolves the public key alongside its own tools.
        for name in ("restreet", "versions.json"):
            shutil.copyfile(ROOT / name, self.bundled / name)
        for directory in ("tools", "game"):
            shutil.copytree(ROOT / directory, self.bundled / directory, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        self.pack = Path(self.tmp.name) / "club"
        self.pack.mkdir()
        self.meta = {"name": "Club", "id": "test.club", "version": "1.2.3", "priority": 50, "sdk": 2,
                     "requires": {"engine": "*", "sdk": ">=0.1.0 <0.2.0"}}
        self.write_meta()
        (self.pack / "content.json").write_text("{}")
        (self.pack / "setup.py").write_text("raise RuntimeError('do not run')")
        (self.pack / "distribution.json").write_text(json.dumps({
            "ready": ["mod.json", "content.json"], "source": ["mod.json", "content.json", "setup.py"]}))
        self.out = self.data / "release/club.zip"
        self.env = dict(os.environ, RESTREET_DATA=str(self.data), GITHUB_TOKEN="",
                        RESTREET_GITHUB_BASE=self.gh_fixture.base, PYTHONDONTWRITEBYTECODE="1")

    def write_meta(self):
        (self.pack / "mod.json").write_text(json.dumps(self.meta))

    def command(self, *args, ok=True):
        p = subprocess.run([sys.executable, str(self.bundled / "restreet"), *args], env=self.env,
                           cwd=self.tmp.name, text=True, capture_output=True, timeout=30)
        self.assertEqual(p.returncode == 0, ok, (p.stdout, p.stderr))
        return p.stdout if ok or p.stdout else p.stderr

    def test_version_pairs_and_legacy_contract(self):
        info = json.loads(self.command("sdk", "version"))
        self.assertEqual(info["sdk"], versions.format_version("mod"))
        self.assertEqual(info["minimum"], 1)
        self.assertEqual(info["sdk_version"], versions.component("sdk"))
        self.assertEqual(info["engine"], versions.component("engine"))
        self.assertEqual(len(json.loads(self.command("sdk", "versions"))["versions"]), 1)
        self.assertEqual(self.gh_fixture.paths(), [])
        result = json.loads(self.command("sdk", "versions", "--remote"))
        pairs = {v["id"]: v for v in result["versions"]}
        self.assertEqual(pairs["v0.2.0-beta.1"]["sdk_version"], "0.2.0-beta.1")
        self.assertIn("main-" + rt.SHA["main"], pairs)
        self.assertFalse((self.data / "runtime.json").exists())

    def test_compatibility_is_metadata_only(self):
        args = ["sdk", "compatibility", self.pack, "--json"]
        self.assertEqual(json.loads(self.command(*args))["status"], "compatible")
        result = json.loads(self.command(*args, "--target", "v0.2.0-beta.1", ok=False))
        self.assertEqual(result["status"], "incompatible")
        self.assertIn("sdk", result["why"])
        self.assertFalse((self.data / "runtimes").exists())
        self.meta.pop("requires")
        self.write_meta()
        self.assertEqual(json.loads(self.command(*args))["status"], "legacy")

    def test_target_runs_that_sdk_without_activation_and_reuses_it_offline(self):
        ident = "v0.1.0"
        script = """import json,os,sys
assert sys.argv[1:3] == ["sdk", "check"]
assert "--strict" in sys.argv and "--json" in sys.argv
print(json.dumps({"packs": [], "errors": [], "warnings": [], "metrics": {},
                  "ran": os.environ["RESTREET_RUNTIME_ID"], "pack_path":sys.argv[3]}))
"""
        files = rt.tree_files(self.gh_fixture.v[ident])
        files["restreet"] = script
        blob = rt.tarball(files, "release")
        name = "restreet-runtime-v0.1.0.tar.gz"
        routes = self.gh_fixture.routes
        routes["/dl/v0.1.0/" + name] = blob
        routes["/dl/v0.1.0/restreet-release.json"]["assets"][name] = hashlib.sha256(blob).hexdigest()
        self.gh_fixture.resign(ident)
        self.rt.channel("pinned", "v0.2.0-beta.1")
        args = ["sdk", "check", self.pack, "--target", ident, "--strict", "--json"]
        for _ in range(2):
            out = json.loads(self.command(*args))
            self.assertEqual(out["ran"], ident)
            self.assertEqual(Path(out["pack_path"]).resolve(), self.pack.resolve())  # macOS: /var is a link; Windows: 8.3 temp path
            self.assertEqual(out["target"]["commit"], rt.SHA[ident])
            self.assertEqual(self.rt.effective(), "bundled")
            self.assertEqual(self.rt.state()["pinned"], "v0.2.0-beta.1")
            self.assertFalse((self.data / "build").exists())
            routes.clear()

    def test_target_refuses_failed_ci_before_running_code(self):
        err = self.command("sdk", "check", self.pack, "--target", "main-" + rt.SHA["red"], ok=False)
        self.assertIn("failure", err)
        self.assertEqual(self.rt.installed(), [])

    def install(self, result):
        meta = json.loads(Path(result["manifest"]).read_text())
        self.assertEqual(meta, result["release"])
        digest = hashlib.sha256(self.out.read_bytes()).hexdigest()
        self.assertEqual(meta["sha256"], digest)
        self.assertEqual(Path(result["checksum"]).read_text(), digest + "  club.zip\n")
        repo = "author/club"
        base = self.gh_fixture.base
        release = {"tag_name": meta["tag"], "assets": [
            {"name": n, "browser_download_url": base + "/dl/" + n} for n in ("restreet-mod.json", self.out.name)]}
        self.gh_fixture.routes.update({
            f"/repos/{repo}/releases": [release], f"/repos/{repo}/releases/tags/{meta['tag']}": release,
            "/dl/restreet-mod.json": meta, "/dl/club.zip": self.out.read_bytes()})
        listing = self.command("mod-releases", "list", repo, "--json")
        self.assertEqual(json.loads(listing.splitlines()[-2])["versions"][0]["manifest"], meta)
        self.command("mod-releases", "install", repo, meta["tag"], digest, "--json")
        self.assertEqual(install_state.read_lock(self.data)["mods"]["test.club"]["archive_sha256"], digest)

    def test_ready_archive_install_round_trip(self):
        base = self.data / "base"
        base.mkdir()
        (base / "disc_manifest.tsv").write_text("# test\n")
        self.meta["conflicts"] = {"other": "*"}
        self.write_meta()
        result = sdk_pack.pack(self.pack, release=True, base=base, output=self.out, commit="a"*40)
        self.assertEqual(result["release"]["tag"], "v1.2.3")
        self.assertEqual(result["release"]["conflicts"], {"other":"*"})
        self.install(result)
        self.assertTrue(install_state.mod_states(self.data)["test.club"]["enabled"])
        self.assertFalse((self.data / "mods/test.club/setup.py").exists())

    def test_source_pack_dry_run_and_reproducibility(self):
        args = ["sdk", "pack", self.pack, "--release", "--source", "--tag", "club-1", "--commit", "b"*40, "--out", self.out]
        preview = json.loads(self.command(*args, "--dry-run"))
        self.assertFalse(self.out.parent.exists())
        os.utime(self.pack / "content.json", (1000000000, 1000000000))
        result = json.loads(self.command(*args))
        self.assertEqual(preview["sha256"], result["sha256"])
        self.assertTrue(result["release"]["manual_setup"])
        self.assertEqual(result["release"]["tag"], "club-1")
        self.install(result)
        self.assertFalse(install_state.mod_states(self.data)["test.club"]["enabled"])

    def test_invalid_release_fields_cannot_produce_a_release(self):
        for bad in ({"version": "0.1"}, {"id": "../escape"}, {"requires": {"engine": "*"}},
                    {"dependencies": {"other": "invalid"}}, {"requires": {"engine":"*", "sdk":">=9.0.0"}}):
            with self.subTest(bad=bad):
                (self.pack / "mod.json").write_text(json.dumps({**self.meta, **bad}))
                with self.assertRaises(ValueError):
                    sdk_pack.pack(self.pack, mode="source", release=True, output=self.out, commit="a"*40)
                self.assertFalse(self.out.exists())

    def test_example_generates_the_shipped_flag_and_excludes_sources_from_ready(self):
        pack = Path(self.tmp.name) / "harbour"
        shutil.copytree(ROOT / "examples/harbour", pack)
        from PIL import Image
        with Image.open(pack / "flag.png") as original:
            pixels = original.tobytes()
        (pack / "flag.png").unlink()
        subprocess.run([sys.executable, str(pack / "setup.py")], check=True)
        with Image.open(pack / "flag.png") as regenerated:
            self.assertEqual(regenerated.tobytes(), pixels)
        self.assertNotIn("setup.py", sdk_pack.selection(pack, "ready"))
        result = sdk_pack.pack(pack, mode="source", release=True, output=self.out, commit="c"*40)
        self.assertTrue(result["release"]["manual_setup"])
        with zipfile.ZipFile(self.out) as z:
            self.assertNotIn("harbour/flag.png", z.namelist())
