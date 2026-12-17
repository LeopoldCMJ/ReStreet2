"""Offline release rehearsal, including the runtime manager's actual verification and extraction."""
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import release, release_package as package, release_signing, runtimes, versions  # noqa: E402


class ArchiveAudit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.root = self.work / "source"
        for name in ("restreet", "versions.json", "tools/runtimes.py", "tools/release_signing.py", *release.LAUNCHER_FILES):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, path)
        self.tag = "v" + versions.component("runtime")
        key = Ed25519PrivateKey.generate()
        self.seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()).hex()
        public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        (self.root / "release-key.pub").write_text(public.hex())
        self.git("init", "-q")
        self.git("add", ".")
        self.git("update-index", "--chmod=+x", "restreet")
        self.git("commit", "-qm", "test fixture")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                        "-c", "commit.gpgSign=false", *args], cwd=self.root, check=True)

    def test_signed_reproducible_archive_installs(self):
        one, two = self.work / "first", self.work / "second"
        with patch.dict(os.environ, RESTREET_SIGNING_SEED=self.seed):
            package.assemble(self.tag, "HEAD", one, signed=True, root=self.root)
            (self.root / "tools/disc.iso").write_bytes(b"local only")
            (self.root / "restreet").write_bytes(b"uncommitted")
            package.assemble(self.tag, "HEAD", two, signed=True, root=self.root)
        for file in one.iterdir():
            self.assertEqual(file.read_bytes(), (two / file.name).read_bytes())
        for line in (one / "SHA256SUMS").read_text().splitlines():
            sha, filename = line.split("  ")
            self.assertEqual(sha, package.digest(one / filename))
        tag = self.tag

        class Offline:
            def json(self, *args, **kwargs):
                return {"tag_name": tag, "assets": [{"name": p.name, "browser_download_url": p.name} for p in one.iterdir()]}

            def get(self, url):
                return (one / url).read_bytes()

            def download(self, url, dest, progress):
                shutil.copyfile(one / url, dest)

        rt = runtimes.Runtimes(self.work / "data", self.root)
        rt.install(Offline(), tag)
        tree = rt.path(tag)
        self.assertFalse((tree / "tools/disc.iso").exists())
        self.assertEqual((tree / "restreet").read_bytes(), (ROOT / "restreet").read_bytes().replace(b"\r\n", b"\n"))  # Windows checkouts: CRLF
        (tree / runtimes.SOURCE_RECEIPT).unlink()
        self.git("tag", tag)
        package.audit_bundle(tree, tag, self.root)
        (tree / "build").mkdir()
        with self.assertRaises(ValueError):
            package.audit_bundle(tree, tag, self.root)

    def test_repository_runtime_files_pass(self):
        names = subprocess.run(["git", "ls-files", "-z", "--", ".", ":(exclude)launcher", ":(exclude).github"],
                               cwd=ROOT, capture_output=True, check=True).stdout.decode().split("\0")
        for name in filter(None, names):
            with self.subTest(path=name):
                package.check_file(name, (ROOT / name).read_bytes())

    def test_rejects_unsafe_content(self):
        for path in ("../readme", "/game/hooks.inc", "tools\\a.py", "engine/.git/config.py",
                     "engine/Build/ok.cpp", "engine/generated/translated.cpp", "engine/unit_1af0.cpp",
                     "engine/m_a_unit_1234.cpp", "engine/vu1_table.cpp", "tools/disc_manifest.tsv",
                     "game/SLES_537.97", "tools/disc/secret.py", "docs/copy.iso", "game/menu.viv",
                     "docs/notes.md", "docs/wiki/draft.md", "docs/sdk/scratch.md", "game/other.json", "tools/local.bin", "examples/other/flag.png"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                package.check_file(path, b"text")
        with self.assertRaises(ValueError):
            package.check_file("engine/hidden.cpp", b"\x7fELF...")
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.CHRTYPE):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w") as archive:
                item = tarfile.TarInfo("restreet")
                item.type = kind
                archive.addfile(item)
            buf.seek(0)
            with self.assertRaisesRegex(ValueError, "non-file"):
                package.read_tree(buf)

    def test_missing_or_wrong_signing_key_blocks_release(self):
        with self.assertRaises(ValueError):
            release_signing.sign(self.root, b"manifest", "")
        with self.assertRaises(ValueError):
            release_signing.sign(self.root, b"manifest", "0" * 64)
        (self.root / "release-key.pub").unlink()
        with self.assertRaisesRegex(ValueError, "no release verification key"):
            release_signing.verify(self.root, b"manifest", b"")

    def test_launcher_is_separate_and_requires_all_platforms(self):
        installers = self.work / "installers"
        installers.mkdir()
        version = versions.component("launcher")
        tag = "launcher-v" + version
        out = self.work / "output"
        for filename in (f"ReStreet_{version}_amd64.AppImage", f"ReStreet_{version}_x64-setup.exe"):
            (installers / filename).write_bytes(b"fixture")
        with self.assertRaises(ValueError):
            package.assemble(tag, "HEAD", out, installers, root=self.root)
        (installers / f"ReStreet-{version}-arm64.dmg").write_bytes(b"mac")
        old = installers / "ReStreet_0.0.0_amd64.AppImage"
        current = installers / f"ReStreet_{version}_amd64.AppImage"
        current.rename(old)
        with self.assertRaisesRegex(ValueError, "Expected installers"):
            package.assemble(tag, "HEAD", out, installers, root=self.root)
        old.rename(current)
        with patch.dict(os.environ, RESTREET_TAG="v0.0.8", RESTREET_EXPECT_COMMIT="a" * 40):
            meta = package.assemble(tag, "HEAD", self.work / "second", installers, root=self.root)
        self.assertEqual(meta["bundled_runtime"], {"ref": "v0.0.8", "commit": "a" * 40})
        self.assertEqual(meta["launcher"], tag)
        self.assertNotIn("runtime", meta)
        self.assertEqual(len(meta["assets"]), 3)
        self.assertEqual(json.loads((self.work / "second" / package.MANIFEST).read_bytes()), meta)
