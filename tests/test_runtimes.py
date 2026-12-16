"""Runtime management (docs/runtime-releases.md): release discovery and channels, the update preview,
verified installs into versioned folders, interrupted installs, use, rollback, confirm-start and gc. GitHub is a local fixture server
(no real network); every data folder is a temporary one."""
import shutil
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import copy, hashlib, io, json, os, subprocess, sys, tarfile, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import runtimes  # noqa: E402

R = runtimes.REPO
SHA = {"v0.1.0": "1" * 40, "v0.2.0-beta.1": "2" * 40, "main": "3" * 40, "red": "4" * 40, "side": "5" * 40}
BUNDLED_SHA = "0" * 40


def versions(runtime, engine=None, game=None, save=12):
    return {"schema": 1, "components": {"runtime": runtime, "launcher": "0.1.0", "engine": engine or runtime, "game": game or "0.1.0", "sdk": runtime},
            "formats": {"mod": 2, "launcher_protocol": 1, "online_protocol": 3, "save_state": save}}


def tree_files(v, engine_src="int main() {}\n"):
    script = """import json, os, sys
from pathlib import Path
exe = Path(os.environ["RESTREET_BUILD"]) / "game" / ("ps2run.exe" if os.name == "nt" else "ps2run")
if sys.argv[1] == "prepare-runtime":
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.touch()
print(json.dumps({"event":"result", "playable":exe.is_file(), "ids":{}}))
print(json.dumps({"event":"done", "ok":True}))
"""
    return {"restreet": script, "versions.json": json.dumps(v), "engine/runtime/main.cpp": engine_src,
            "game/entries.txt": "entries\n", "tools/x.py": "", "launcher/package.json": "{}", ".github/workflows/test.yml": ""}


def tarball(files, top):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        d = tarfile.TarInfo(top); d.type = tarfile.DIRTYPE; d.mode = 0o755; t.addfile(d)
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"{top}/{name}"); info.size = len(data); info.mode = 0o755 if name == "restreet" else 0o644
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        srv = self.server
        srv.requests.append((self.path, dict(self.headers)))
        path = self.path.split("?")[0]
        page = dict(p.split("=") for p in self.path.split("?")[1].split("&")).get("page", "1") if "?" in self.path else "1"
        body = srv.routes.get(f"{path}#page={page}", srv.routes.get(path))
        if body is None:
            self.send_response(404); self.end_headers(); self.wfile.write(b'{"message": "Not Found"}'); return
        if not isinstance(body, bytes): body = json.dumps(body).encode()
        start = 0
        rng = self.headers.get("Range")
        if rng and srv.ranges:
            start = int(rng.split("=")[1].split("-")[0])
            if start >= len(body): self.send_response(416); self.end_headers(); return
            self.send_response(206)
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(body) - start)); self.end_headers()
        self.wfile.write(body[start:])


class GitHubFixture:
    """A fake api.github.com + codeload + raw on 127.0.0.1: two runtime releases, a launcher release and noise, main and its checks."""

    def __init__(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        self.server.requests, self.server.ranges = [], True
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.v = {"v0.1.0": versions("0.1.0"), "v0.2.0-beta.1": versions("0.2.0-beta.1", game="0.2.0"),
                  "main": versions("0.2.0-beta.1", game="0.2.0", save=13), "red": versions("0.2.0-beta.1"), "side": versions("0.2.0-beta.1")}
        self.archives = {k: tarball(tree_files(v, engine_src=f"// {k}\n"), f"ReStreet2-{SHA[k]}") for k, v in self.v.items()}
        beta_asset = tarball(tree_files(self.v["v0.2.0-beta.1"], "// beta\n"), "restreet-v0.2.0-beta.1")
        self.manifest = {"schema": 1, "runtime": "v0.2.0-beta.1", "commit": SHA["v0.2.0-beta.1"], "versions": self.v["v0.2.0-beta.1"],
                         "assets": {"restreet-runtime-v0.2.0-beta.1.tar.gz": hashlib.sha256(beta_asset).hexdigest()}}
        dl = lambda tag, name: {"name": name, "browser_download_url": f"{self.base}/dl/{tag}/{name}"}
        rel = lambda tag, pre=False, assets=(), draft=False: {"tag_name": tag, "prerelease": pre, "draft": draft, "html_url": f"https://github.com/{R}/releases/tag/{tag}",
                                                             "published_at": "2026-12-01T00:00:00Z", "assets": [dl(tag, a) for a in assets]}
        page1 = [rel(f"launcher-v0.0.{i}") for i in range(97)] + [rel("launcher-v0.3.0"), rel("v9.9.9", draft=True), rel("nightly")]
        beta = rel("v0.2.0-beta.1", pre=True, assets=["restreet-release.json", "restreet-release.json.sig", "restreet-runtime-v0.2.0-beta.1.tar.gz"])
        asset = "restreet-runtime-v0.1.0.tar.gz"
        stable = rel("v0.1.0", assets=["restreet-release.json", "restreet-release.json.sig", asset])
        page2 = [beta, stable]
        main_c = lambda sha, msg: {"sha": sha, "commit": {"message": msg + "\n\nbody", "committer": {"date": "2026-12-10T00:00:00Z"}}}
        green = {"state": "success", "total_count": 1, "statuses": [{"context": "ci", "state": "success"}]}
        runs_ok = {"check_runs": [{"name": name, "app": {"slug": "github-actions"}, "status": "completed", "conclusion": "success"}
                                  for name in ("test", "engine", "launcher-linux", "launcher-windows")]}
        self.routes = {
            f"/repos/{R}/releases#page=1": page1, f"/repos/{R}/releases#page=2": page2,
            f"/repos/{R}/releases/tags/v0.1.0": stable, f"/repos/{R}/releases/tags/v0.2.0-beta.1": beta,
            "/dl/v0.1.0/restreet-release.json": {"schema": 1, "runtime": "v0.1.0", "commit": SHA["v0.1.0"],
                "versions": self.v["v0.1.0"], "assets": {asset: hashlib.sha256(self.archives["v0.1.0"]).hexdigest()}},
            "/dl/v0.1.0/" + asset: self.archives["v0.1.0"],
            "/dl/v0.2.0-beta.1/restreet-release.json": json.dumps(self.manifest).encode(),
            "/dl/v0.2.0-beta.1/restreet-runtime-v0.2.0-beta.1.tar.gz": beta_asset,
            f"/repos/{R}/commits/v0.1.0": main_c(SHA["v0.1.0"], "Release 0.1.0"),
            f"/repos/{R}/commits/main": main_c(SHA["main"], "Faster menus"),
            f"/repos/{R}/compare/{SHA['main']}...main": {"status": "identical"},
            f"/repos/{R}/compare/{SHA['red']}...main": {"status": "ahead"},
            f"/repos/{R}/compare/{SHA['side']}...main": {"status": "diverged"},
            f"/repos/{R}/compare/{BUNDLED_SHA}...{SHA['main']}": {"status": "ahead", "ahead_by": 25, "behind_by": 0, "total_commits": 25,
                                                                   "commits": [main_c(f"{i:040x}", f"change {i}") for i in range(25)]},
            f"/repos/{R}/commits/{SHA['red']}/status": {"state": "failure", "total_count": 1, "statuses": [{"context": "ci", "state": "failure"}]},
            f"/repos/{R}/commits/{SHA['red']}/check-runs": {"check_runs": [{"name": "test", "app":{"slug":"github-actions"}, "status": "completed", "conclusion": "failure"}]},
        }
        for k in ("main", "red", "side"): self.routes[f"/repos/{R}/commits/{SHA[k]}"] = main_c(SHA[k], f"commit {k}")
        for k in ("main", "side"):
            self.routes[f"/repos/{R}/commits/{SHA[k]}/status"] = green
            self.routes[f"/repos/{R}/commits/{SHA[k]}/check-runs"] = runs_ok
        for k in SHA:
            self.routes[f"/{R}/tar.gz/{SHA[k]}"] = self.archives.get(k, b"")
            self.routes[f"/{R}/{SHA[k]}/versions.json"] = json.dumps(self.v.get(k)).encode()
        # Ephemeral test fixture, never a release credential.
        self.key = Ed25519PrivateKey.generate()
        self.resign("v0.1.0")
        self.resign("v0.2.0-beta.1")
        self.server.routes = self.routes
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def resign(self, tag):
        name = f"/dl/{tag}/restreet-release.json"
        body = self.routes[name]
        if not isinstance(body, bytes): body = json.dumps(body).encode()
        self.routes[name + ".sig"] = self.key.sign(body).hex().encode()

    def close(self):
        self.server.shutdown(); self.server.server_close()

    def paths(self):
        return [p.split("?")[0] for p, _ in self.server.requests]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "data"; self.data.mkdir()
        self.bundled = Path(self.tmp.name) / "bundled"
        for name, text in tree_files(versions("0.1.0"), "// bundled\n").items():
            (self.bundled / name).parent.mkdir(parents=True, exist_ok=True); (self.bundled / name).write_text(text)
        (self.bundled / ".restreet-commit").write_text(BUNDLED_SHA + "\n")
        self.gh_fixture = GitHubFixture()
        key = self.gh_fixture.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        (self.bundled / "release-key.pub").write_text(key.hex())
        self.gh = runtimes.GitHub(self.gh_fixture.base, token="")
        self.rt = runtimes.Runtimes(self.data, self.bundled)
        self.gh_fixture.server.daemon_threads = True

    def tearDown(self):
        self.gh_fixture.close(); self.tmp.cleanup()

    def cli(self, *args, fault=None):
        env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "RESTREET_RUNTIMES_FAULT")}
        env.update(RESTREET_DATA=str(self.data), RESTREET_GITHUB_BASE=self.gh_fixture.base, PYTHONDONTWRITEBYTECODE="1")
        if fault: env["RESTREET_RUNTIMES_FAULT"] = fault
        if not (self.bundled / "tools/runtimes.py").exists():
            shutil.copytree(ROOT / "tools", self.bundled / "tools", dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        p = subprocess.run([sys.executable, str(self.bundled / "tools/runtimes.py"), *args, "--json"], env=env, capture_output=True, text=True, timeout=60)
        events = [json.loads(line) for line in p.stdout.splitlines() if line.strip()]
        return p.returncode, events

    def state_bytes(self):
        f = self.data / "runtime.json"
        return f.read_bytes() if f.exists() else None


class Discovery(Base):
    def test_releases_and_prereleases_newest_first_launcher_tags_ignored(self):
        rels = runtimes.releases(self.gh)
        self.assertEqual([r["id"] for r in rels], ["v0.2.0-beta.1", "v0.1.0"])  # not launcher-v*, drafts or "nightly"
        self.assertEqual([r["prerelease"] for r in rels], [True, False])
        self.assertTrue(rels[0]["manifest"]); self.assertTrue(rels[1]["manifest"])
        self.assertIn(f"/repos/{R}/releases", self.gh_fixture.paths())
        self.assertNotIn(f"/repos/{R}/releases/latest", self.gh_fixture.paths())
        self.assertEqual(sum(1 for p, _ in self.gh_fixture.server.requests if p.startswith(f"/repos/{R}/releases?")), 2)  # both pages

    def test_channels(self):
        r = self.rt.list(self.gh)
        self.assertEqual(r["channels"], {"latest-stable": "v0.1.0", "latest-beta": "v0.2.0-beta.1", "latest-commit": f"main-{SHA['main']}", "pinned": None})
        self.assertEqual((r["channel"], r["offered"], r["active"], r["update"]), ("latest-beta", "v0.2.0-beta.1", "bundled", True))
        self.assertTrue(r["main"]["checks"]["green"])
        before = self.state_bytes()
        self.assertIsNone(before)  # listing writes nothing
        self.rt.channel("latest-stable")
        self.assertEqual(self.rt.list(self.gh)["offered"], "v0.1.0")
        self.rt.channel("pinned", "v0.1.0")
        self.assertEqual(self.rt.list(self.gh)["offered"], "v0.1.0")
        self.rt.channel("latest-commit")
        r = self.rt.list(self.gh)
        self.assertEqual((r["offered"], r["pinned"]), (f"main-{SHA['main']}", "v0.1.0"))
        for bad in (("nightly",), ("pinned",), ("latest-beta", "v0.1.0"), ("pinned", "bundled"), ("pinned", "v1")):
            with self.assertRaises(runtimes.Refused): self.rt.channel(*bad)
        self.assertEqual(self.rt.state()["channel"], "latest-commit")

    def test_token_only_goes_to_the_api(self):
        gh = runtimes.GitHub(self.gh_fixture.base, token="secret")
        gh.json(f"/repos/{R}/commits/main")
        self.assertEqual(self.gh_fixture.server.requests[-1][1].get("Authorization"), "Bearer secret")
        with self.assertRaises(runtimes.Refused): gh.get("https://example.com/x")  # only GitHub's (or the fixture's) addresses


class Plan(Base):
    def mod(self, name, **meta):
        d = self.data / "mods" / name; d.mkdir(parents=True)
        (d / "mod.json").write_text(json.dumps({"name": name, "version": meta.pop("version", "1.0.0"), **meta}))

    def test_update_preview(self):
        self.mod("keeps", requires={"engine": ">=0.1.0"})
        self.mod("breaks", requires={"engine": ">=0.1.0 <0.2.0"})
        self.mod("legacy", version="0.1")
        self.mod("future", sdk=3)
        (self.data / "disc").mkdir(); (self.data / "disc/disc_manifest.tsv").write_text("x")
        p = self.rt.plan(self.gh, "v0.2.0-beta.1")
        comps = {c["name"]: (c["from"], c["to"], c["change"]) for c in p["components"]}
        self.assertEqual(comps["engine"], ("0.1.0", "0.2.0-beta.1", "upgrade"))
        self.assertEqual(comps["launcher"], ("0.1.0", "0.1.0", "same"))
        mods = {m["mod"]: m["status"] for m in p["mods"]}
        # a pre-release only meets a range that names a pre-release of it (docs/versioning.md): ">=0.1.0" does not take 0.2.0-beta.1
        self.assertEqual(mods, {"keeps": "incompatible", "breaks": "incompatible", "legacy": "requires validation", "future": "incompatible"})
        self.assertEqual((p["build"]["kind"], p["disc"], p["verify"], p["installable"]), ("full", "reused", "signed release manifest", True))
        self.assertTrue(p["save_backup"]["required"])  # game 0.1.0 -> 0.2.0 and mods turned off
        p = self.rt.plan(self.gh, "v0.1.0")
        self.assertEqual({m["mod"]: m["status"] for m in p["mods"]}, {"keeps": "keep", "breaks": "keep", "legacy": "requires validation", "future": "incompatible"})
        self.assertEqual(p["verify"], "signed release manifest")
        self.assertTrue(all(c["change"] == "same" for c in p["components"]))
        self.assertIsNone(self.state_bytes())  # a preview changes nothing

    def test_latest_commit_shows_full_sha_log_and_checks(self):
        p = self.rt.plan(self.gh, f"main-{SHA['main']}")
        self.assertEqual(p["target"]["commit"], SHA["main"])
        self.assertTrue(p["target"]["checks"]["green"] and p["installable"])
        self.assertEqual((p["log"]["from"], p["log"]["total"], len(p["log"]["commits"])), (BUNDLED_SHA, 25, 20))
        self.assertEqual(p["log"]["commits"][-1]["message"], "change 24")
        self.assertIn({"name": "save_state", "from": 12, "to": 13, "change": "upgrade"}, p["formats"])
        self.assertIn("the quick-save format changes", p["save_backup"]["why"])
        red = self.rt.plan(self.gh, f"main-{SHA['red']}")
        self.assertFalse(red["installable"]); self.assertIn("test (failure)", red["refused"][0])
        self.assertIn("it is not on the main branch", self.rt.plan(self.gh, f"main-{SHA['side']}")["refused"])
        with self.assertRaises(runtimes.Refused) as e: self.rt.plan(self.gh, "main-" + "9" * 40)
        self.assertEqual(e.exception.code, "not_found")
        with self.assertRaises(runtimes.Refused): self.rt.plan(self.gh, "main-abc")  # short SHAs are no ids

    def test_cli_plan_json(self):
        rc, ev = self.cli("plan", "v0.1.0")
        self.assertEqual(rc, 0, ev)
        self.assertEqual([e["event"] for e in ev], ["result", "done"])
        self.assertEqual(ev[0]["id"], "v0.1.0")


class Install(Base):
    def test_release_with_manifest_installs_verified(self):
        r = self.rt.install(self.gh, "v0.2.0-beta.1")
        self.assertEqual(r["verified_by"], "signed release manifest")
        at = self.data / "runtimes/v0.2.0-beta.1"
        self.assertTrue((at / "restreet").is_file() and os.access(at / "restreet", os.X_OK))
        self.assertEqual((at / ".restreet-tag").read_text().strip(), "v0.2.0-beta.1")
        self.assertEqual((at / ".restreet-commit").read_text().strip(), SHA["v0.2.0-beta.1"])
        self.assertFalse((at / "launcher").exists() or (at / ".github").exists())
        self.assertFalse((self.data / "runtimes/.staging/v0.2.0-beta.1").exists())
        self.assertEqual(self.rt.state()["active"], "bundled")  # installing never switches
        self.assertEqual(self.rt.state()["archives"]["v0.2.0-beta.1"], r["sha256"])
        self.assertTrue(self.rt.install(self.gh, "v0.2.0-beta.1")["already"])

    def test_bad_signature_stops_before_archive_or_activation(self):
        tag = "v0.1.0"
        routes = self.gh_fixture.routes
        name = "/dl/v0.1.0/restreet-release.json"
        routes[name]["commit"] = "a" * 40
        with self.assertRaisesRegex(runtimes.Refused, "Invalid release signature"):
            self.rt.install(self.gh, tag)
        routes[f"/repos/{R}/releases/tags/{tag}"]["assets"].pop(1)
        with self.assertRaisesRegex(runtimes.Refused, "missing release signature"):
            self.rt.install(self.gh, tag)
        self.assertFalse(any(path.endswith(".tar.gz") for path in self.gh_fixture.paths()))
        self.assertIsNone(self.state_bytes())

    def test_checksum_mismatch_refuses(self):
        self.gh_fixture.manifest["assets"]["restreet-runtime-v0.2.0-beta.1.tar.gz"] = "f" * 64
        self.gh_fixture.routes["/dl/v0.2.0-beta.1/restreet-release.json"] = json.dumps(self.gh_fixture.manifest).encode()
        self.gh_fixture.resign("v0.2.0-beta.1")
        with self.assertRaises(runtimes.Refused) as e: self.rt.install(self.gh, "v0.2.0-beta.1")
        self.assertEqual(e.exception.code, "checksum_mismatch")
        self.assertFalse((self.data / "runtimes/v0.2.0-beta.1").exists())
        self.assertFalse((self.data / "runtimes/.staging/v0.2.0-beta.1/archive.tar.gz").exists())
        with self.assertRaises(runtimes.Refused) as e: self.rt.activate("v0.2.0-beta.1")
        self.assertEqual(e.exception.code, "not_installed")
        self.assertEqual(self.rt.effective(), "bundled")

    def test_manifest_versions_must_match_the_archive(self):
        m = copy.deepcopy(self.gh_fixture.manifest); m["versions"]["components"]["engine"] = "9.9.9"
        self.gh_fixture.routes["/dl/v0.2.0-beta.1/restreet-release.json"] = json.dumps(m).encode()
        self.gh_fixture.resign("v0.2.0-beta.1")
        with self.assertRaises(runtimes.Refused) as e: self.rt.install(self.gh, "v0.2.0-beta.1")
        self.assertEqual(e.exception.code, "checksum_mismatch")
        self.assertFalse((self.data / "runtimes/v0.2.0-beta.1").exists())

    def test_no_unsigned_fallback_for_tags(self):
        self.gh_fixture.routes[f"/repos/{R}/releases/tags/v0.1.0"]["assets"] = []
        with self.assertRaisesRegex(runtimes.Refused, "missing"):
            self.rt.install(self.gh, "v0.1.0")

    def test_trust_on_first_use(self):
        import shutil
        ident = "main-" + SHA["main"]
        r = self.rt.install(self.gh, ident)
        good = hashlib.sha256(self.gh_fixture.archives["main"]).hexdigest()
        self.assertEqual((r["verified_by"], r["sha256"]), ("first download (trust on first use)", good))
        shutil.rmtree(self.rt.path(ident))
        self.gh_fixture.routes[f"/{R}/tar.gz/{SHA['main']}"] = b"changed"
        with self.assertRaises(runtimes.Refused) as e:
            self.rt.install(self.gh, ident)
        self.assertEqual(e.exception.code, "checksum_mismatch")
        self.assertEqual(self.rt.state()["archives"][ident], good)

    def test_ci_red_commit_refused(self):
        with self.assertRaises(runtimes.Refused) as e: self.rt.install(self.gh, f"main-{SHA['red']}")
        self.assertEqual(e.exception.code, "ci_not_green")
        self.assertFalse((self.data / "runtimes" / f"main-{SHA['red']}").exists())
        self.assertNotIn(f"/{R}/tar.gz/{SHA['red']}", self.gh_fixture.paths())  # not even downloaded
        # pending checks, and a commit nothing ran on, are not green either
        self.gh_fixture.routes[f"/repos/{R}/commits/{SHA['red']}/status"] = {"state": "pending", "total_count": 0, "statuses": []}
        self.gh_fixture.routes[f"/repos/{R}/commits/{SHA['red']}/check-runs"] = {"check_runs": [{"name": "test", "status": "in_progress", "conclusion": None}]}
        self.assertFalse(runtimes.checks(self.gh, SHA["red"])["green"])
        self.gh_fixture.routes[f"/repos/{R}/commits/{SHA['red']}/check-runs"] = {"check_runs": []}
        self.assertIn("test (missing)", runtimes.checks(self.gh, SHA["red"])["why"])
        with self.assertRaises(runtimes.Refused) as e: self.rt.install(self.gh, f"main-{SHA['side']}")  # green, but not on main
        self.assertEqual(e.exception.code, "not_found")

    def test_green_commit_installs_then_switches_only_on_use(self):
        ident = f"main-{SHA['main']}"
        self.rt.install(self.gh, ident)
        self.assertEqual(self.rt.effective(), "bundled")
        self.assertEqual((self.data / "runtimes" / ident / "VERSION").read_text().strip(), f"main@{SHA['main'][:12]}")
        plan = self.rt.plan(self.gh, ident)
        with self.assertRaisesRegex(runtimes.Refused, "Review"):
            self.rt.use(self.gh, ident, "wrong")
        with self.assertRaisesRegex(runtimes.Refused, "disc"):
            self.rt.use(self.gh, ident, plan["confirmation"])
        self.assertEqual(self.rt.effective(), "bundled")
        (self.data / "disc").mkdir()
        (self.data / "disc/disc_manifest.tsv").touch()
        self.rt.use(self.gh, ident, plan["confirmation"])
        self.assertEqual(self.rt.effective(), ident)
        self.assertTrue(self.rt.describe(ident)["built"])

    def test_download_resumes(self):
        stage = self.data / "runtimes/.staging/v0.1.0"; stage.mkdir(parents=True)
        whole = self.gh_fixture.archives["v0.1.0"]
        (stage / "archive.tar.gz.part").write_bytes(whole[:100])
        self.rt.install(self.gh, "v0.1.0")
        ranges = [h.get("Range") for p, h in self.gh_fixture.server.requests if p.startswith("/dl/v0.1.0/restreet-runtime-")]
        self.assertEqual(ranges, ["bytes=100-"])
        self.assertEqual(self.rt.state()["archives"]["v0.1.0"], hashlib.sha256(whole).hexdigest())
        # a server without ranges sends it whole: still right
        self.gh_fixture.server.ranges = False
        import shutil; shutil.rmtree(self.data / "runtimes/v0.1.0")
        stage.mkdir(parents=True); (stage / "archive.tar.gz.part").write_bytes(b"junk" * 50)
        self.assertEqual(self.rt.install(self.gh, "v0.1.0")["sha256"], hashlib.sha256(whole).hexdigest())

    def test_interrupted_install_never_activates_and_resumes(self):
        """Killed at every step (as a crash or a closed launcher would): active stays, the next run finishes, staging is cleaned."""
        self.rt.activate("bundled")
        for i, step in enumerate(("download", "downloaded", "verified", "extracting", "extracted", "recorded", "moved")):
            with self.subTest(step=step):
                ident = "v0.1.0" if i % 2 == 0 else "v0.2.0-beta.1"
                rc, ev = self.cli("install", ident, fault=step)
                self.assertEqual(rc, 70, ev)
                self.assertEqual(self.rt.state()["active"], "bundled")
                self.assertEqual(self.rt.valid(ident), step == "moved")
                if step != "moved":
                    with self.assertRaises(runtimes.Refused):
                        self.rt.activate(ident)
                rc, ev = self.cli("install", ident)
                self.assertEqual(rc, 0, ev)
                self.assertTrue(self.rt.valid(ident))
                self.assertFalse((self.data / "runtimes/.staging" / ident).exists())
                import shutil; shutil.rmtree(self.data / "runtimes" / ident)
                s = self.rt.state(); s["archives"].pop(ident, None); self.rt.save(s)

    def test_interrupted_preparation_requires_confirmation_and_resumes(self):
        (self.data / "disc").mkdir()
        (self.data / "disc/disc_manifest.tsv").touch()
        ident = "v0.1.0"
        rc, preview = self.cli("plan", ident)
        self.assertEqual(rc, 0, preview)
        args = ("use", ident, preview[0]["confirmation"])
        for fault in ("built", "validated"):
            rc, events = self.cli(*args, fault=fault)
            self.assertEqual(rc, 70, events)
            self.assertEqual(self.rt.effective(), "bundled")
        rc, events = self.cli(*args)
        self.assertEqual(rc, 0, events)
        self.assertEqual(self.rt.effective(), ident)

    def test_review_expires_after_local_mod_change(self):
        plan = self.rt.plan(self.gh, "v0.1.0")
        pack = self.data / "mods/custom"
        pack.mkdir(parents=True)
        (pack / "mod.json").write_text('{"name":"Local","version":"1"}')
        with self.assertRaisesRegex(runtimes.Refused, "Review"):
            self.rt.use(self.gh, "v0.1.0", plan["confirmation"])
        self.assertFalse(self.rt.valid("v0.1.0"))

    def test_lock_excludes_a_second_writer(self):
        with runtimes.data_layout.install_operation(self.data):
            rc, events = self.cli("channel", "latest-stable")
            self.assertEqual(rc, 1)
            self.assertIn("Finish that operation first", events[-2]["text"])
        self.assertEqual(self.rt.state()["channel"], "latest-beta")

    def test_missing_or_unrelated_check_is_not_success(self):
        runs = self.gh_fixture.routes[f"/repos/{R}/commits/{SHA['main']}/check-runs"]["check_runs"]
        runs[0]["app"] = {"slug": "other-app"}
        self.assertFalse(self.rt.plan(self.gh, f"main-{SHA['main']}")["installable"])
        runs[0]["app"] = {"slug": "github-actions"}
        runs.append(dict(runs[0], id=42, status="in_progress", conclusion=None))
        self.assertFalse(self.rt.plan(self.gh, f"main-{SHA['main']}")["installable"])

    def test_installed_commit_plans_offline_and_detects_changed_metadata(self):
        ident = "main-" + SHA["main"]
        self.rt.install(self.gh, ident)
        self.gh_fixture.routes.clear()
        plan = self.rt.plan(self.gh, ident)
        self.assertTrue(plan["installable"])
        self.assertEqual(plan["verify"], "recorded at first download")
        (self.rt.path(ident) / "versions.json").write_text("{}")
        with self.assertRaisesRegex(runtimes.Refused, "metadata has changed"):
            self.rt.plan(self.gh, ident)

    def test_leftover_staging_is_cleaned(self):
        (self.data / "runtimes/.staging/v9.9.9/tree.part").mkdir(parents=True)
        self.rt.install(self.gh, "v0.1.0")
        self.assertEqual(list((self.data / "runtimes/.staging").iterdir()), [])

    def test_unsafe_archive_refused(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            info = tarfile.TarInfo("top/../../evil"); info.size = 1; t.addfile(info, io.BytesIO(b"x"))
        a = Path(self.tmp.name) / "a.tar.gz"; a.write_bytes(buf.getvalue())
        with self.assertRaises(runtimes.Refused): runtimes.extract(a, Path(self.tmp.name) / "out")
        self.assertFalse((Path(self.tmp.name).parent / "evil").exists())


class Switching(Base):
    def install_fake(self, ident, runtime="0.1.0"):
        at = self.data / "runtimes" / ident
        for name, text in tree_files(versions(runtime), f"// {ident}\n").items():
            (at / name).parent.mkdir(parents=True, exist_ok=True); (at / name).write_text(text)

    def test_legacy_install_runs_bundled(self):
        """No runtime.json (every install before runtimes): the bundled copy, the default channel, nothing written."""
        s = self.rt.state()
        self.assertEqual((s["active"], s["channel"], s["previous"]), ("bundled", "latest-beta", None))
        self.assertEqual(self.rt.effective(), "bundled")
        self.assertEqual(self.rt.build("bundled"), self.data / "build")
        self.assertIsNone(self.state_bytes())
        (self.data / "runtime.json").write_text("{not json")
        self.assertEqual(self.rt.effective(), "bundled")
        rc, ev = self.cli("state")
        self.assertEqual((rc, ev[0]["running"]), (0, "bundled"))

    def test_active_never_points_at_a_partial_runtime(self):
        (self.data / "runtimes/v0.1.0").mkdir(parents=True)  # a folder without restreet/versions.json
        with self.assertRaises(runtimes.Refused): self.rt.activate("v0.1.0")
        runtimes.data_layout.write_json(self.data / "runtime.json", {**runtimes.DEFAULT, "active": "v0.1.0"})  # written by hand
        self.assertEqual(self.rt.effective(), "bundled")
        with self.assertRaises(runtimes.Refused): self.rt.activate("../etc")

    def test_use_rollback_confirm_and_gc(self):
        def fakes(*ids):
            for i in ids: self.install_fake(i); (self.data / "build" / i / "game").mkdir(parents=True, exist_ok=True)
        (self.data / "disc").mkdir()
        (self.data / "disc/disc_manifest.tsv").touch()
        fakes("v0.1.0", "v0.2.0-beta.1", "v0.3.0")
        (self.data / "build/game").mkdir(parents=True)  # the bundled build: never a runtime's
        self.assertEqual(self.rt.activate("v0.1.0")["previous"], "bundled")
        self.assertEqual(self.rt.gc(), [])  # v0.1.0 has not started yet: everything stays
        r = self.rt.confirm_start("v0.1.0")
        self.assertEqual(sorted(r["removed"]), ["build/v0.2.0-beta.1", "build/v0.3.0", "v0.2.0-beta.1", "v0.3.0"])
        self.assertTrue((self.data / "build/game").is_dir() and (self.data / "build/v0.1.0").is_dir())
        fakes("v0.2.0-beta.1", "v0.3.0")
        self.assertEqual(self.rt.activate("v0.2.0-beta.1")["previous"], "v0.1.0")
        self.rt.activate("v0.3.0")  # v0.2.0-beta.1 never started: the one to go back to stays v0.1.0
        self.assertEqual(self.rt.state()["previous"], "v0.1.0")
        self.assertEqual(self.rt.gc(), [])
        self.assertEqual(self.rt.rollback(), {"active": "v0.1.0", "previous": "v0.3.0"})
        self.assertEqual(self.rt.activate("v0.3.0")["previous"], "v0.1.0")
        r = self.rt.confirm_start("v0.3.0")
        self.assertEqual(sorted(r["removed"]), ["build/v0.2.0-beta.1", "v0.2.0-beta.1"])
        self.assertEqual(self.rt.installed(), ["v0.1.0", "v0.3.0"])  # the previous working one is kept for rollback
        self.assertEqual(self.rt.rollback()["active"], "v0.1.0")
        self.rt.activate("bundled")
        self.assertEqual((self.rt.effective(), self.rt.state()["previous"]), ("bundled", "v0.1.0"))

    def test_pinned_runtime_is_kept(self):
        for i in ("v0.1.0", "v0.2.0-beta.1", "v0.3.0"): self.install_fake(i)
        self.rt.channel("pinned", "v0.1.0")
        self.rt.activate("v0.2.0-beta.1")  # choosing one while pinned moves the pin
        self.assertEqual(self.rt.state()["pinned"], "v0.2.0-beta.1")
        self.rt.channel("pinned", "v0.1.0"); self.rt.channel("latest-beta")
        self.assertEqual(self.rt.state()["pinned"], "v0.1.0")
        self.rt.activate("v0.3.0"); self.rt.confirm_start("v0.3.0")
        self.assertEqual(self.rt.installed(), ["v0.1.0", "v0.3.0"])  # active and pinned (previous: bundled)

    def test_launcher_update_keeps_the_selected_runtime(self):
        """A new launcher is a new bundled copy: the runtime chosen stays, byte for byte."""
        self.install_fake("v0.1.0")
        self.rt.channel("pinned", "v0.1.0"); self.rt.activate("v0.1.0")
        before = self.state_bytes()
        newer = Path(self.tmp.name) / "newer-bundle"
        for name, text in tree_files(versions("0.5.0")).items():
            (newer / name).parent.mkdir(parents=True, exist_ok=True); (newer / name).write_text(text)
        new = runtimes.Runtimes(self.data, newer)
        self.assertEqual(new.effective(), "v0.1.0")
        new.report(); new.list(self.gh); new.gc()
        self.assertEqual(self.state_bytes(), before)


class Status(unittest.TestCase):
    def result(self, cmd, env):
        out = subprocess.run([sys.executable, str(ROOT / "restreet"), cmd, "--json"], env=env, capture_output=True, text=True, timeout=120).stdout
        return next(json.loads(line) for line in out.splitlines() if '"result"' in line)

    def test_version_and_status_name_the_runtime(self):
        """Under the launcher (RESTREET_RUNTIME_ID), restreet says which runtime it is; from a terminal, null."""
        with tempfile.TemporaryDirectory() as t:
            env = {**os.environ, "RESTREET_DATA": t, "RESTREET_RUNTIME_ID": "v0.1.0"}
            self.assertEqual(self.result("version", env)["runtime"], "v0.1.0")
            self.assertEqual(self.result("status", env)["runtime"], "v0.1.0")
            env.pop("RESTREET_RUNTIME_ID")
            self.assertIsNone(self.result("version", env)["runtime"])


if __name__ == "__main__":
    unittest.main()
