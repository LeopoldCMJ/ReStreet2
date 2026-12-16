"""First-launch tests using synthetic disc sectors, downloads and compiler output."""
import contextlib
import hashlib
import io
import json
import runpy
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "engine/tools")]
import paths, restreet_play, restreet_warm_up, toolchain
from ps2_disc_toolkit.iso9660 import FileEntry, IsoFileSystem
from ps2_disc_toolkit.profiles import collect_non_file_gaps, scan_non_zero_runs


class Setup(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        self.cli = runpy.run_path(str(ROOT / "restreet"))

    def test_verified_padding_skips_reads_and_preserves_nonzero_sectors(self):
        image = self.tmp / "test.iso"
        block = bytes(1 << 22)
        image.write_bytes(block[:-1] + b"x" + block + b"y" + block[1:])
        signature = hashlib.sha256(image.read_bytes()).hexdigest()
        zeros = []
        check = self.cli["check_disc"]
        with mock.patch.dict(check.__globals__, disc_kind=lambda: ("test", {"name": "test", "iso_sha256": signature})), \
             contextlib.redirect_stdout(io.StringIO()):
            check(image, zero_ranges=zeros)
        self.assertEqual(zeros, [(2048, 4096)])
        dev = mock.Mock()
        data = image.read_bytes()
        dev.read_sectors.side_effect = lambda s, n: data[s * 2048:(s + n) * 2048]
        gaps = collect_non_file_gaps(6144, [FileEntry("file", 0, 2049, 2048)], known_zero=zeros)
        self.assertEqual(scan_non_zero_runs(dev, gaps), [(2047, 1), (4096, 1)])
        self.assertEqual(dev.read_sectors.call_count, 2)

    def test_extract_progress_includes_partial_sector(self):
        fs = object.__new__(IsoFileSystem)
        fs.device = mock.Mock()
        fs.device.read_sectors.return_value = b"x" * 2048
        chunks = []
        dest = self.tmp / "file"
        fs.copy_file_to_disk(FileEntry("file", 0, 0, 4123), dest, chunk_sectors=1, progress=chunks.append)
        self.assertEqual(chunks, [2048, 2048, 27])
        self.assertEqual(dest.stat().st_size, sum(chunks))

    def test_download_progress_and_checksum(self):
        data = b"x" * (2**20 + 7)
        target = self.tmp / "archive"
        stream = io.BytesIO(data)
        stream.headers = {"Content-Length": str(len(data))}
        counts = []
        with mock.patch.object(toolchain, "tls"), mock.patch("urllib.request.urlopen", return_value=stream):
            toolchain.download("https://example.invalid/test.zip", hashlib.sha256(data).hexdigest(),
                               target, mock.Mock(), lambda done, total: counts.append((done, total)))
        self.assertEqual(counts, [(2**20, len(data)), (len(data), len(data))])
        self.assertEqual(target.read_bytes(), data)
        with mock.patch.object(toolchain, "tls"), mock.patch("urllib.request.urlopen", return_value=io.BytesIO(b"bad")) as get:
            get.return_value.headers = {}
            with self.assertRaisesRegex(SystemExit, "wrong SHA-256"):
                toolchain.download("https://example.invalid/test.zip", "wrong", target, mock.Mock())
        self.assertFalse(target.exists())

    def test_resume_disc_without_original_iso(self):
        (self.tmp / "disc_manifest.tsv").touch()
        (self.tmp / "lib").mkdir()
        (self.tmp / "lib/libwgpu_native.a").touch()
        setup = self.cli["setup"]
        output = io.StringIO()
        with mock.patch.multiple(paths, DISC=self.tmp, WGPU=self.tmp), mock.patch.object(toolchain, "wanted", return_value=False), \
             mock.patch.dict(setup.__globals__, JSON=True, requirements=lambda: [], build=mock.Mock()), contextlib.redirect_stdout(output):
            self.assertEqual(setup(self.tmp / "missing.iso"), 0)
        events = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([e["name"] for e in events if e.get("skipped")], ["check_disc", "extract", "fetch_wgpu"])

    def test_known_mod_requires_pinned_release(self):
        catalog = self.tmp / "game/mods.json"
        catalog.parent.mkdir()
        catalog.write_text('{"sample":"https://github.com/owner/sample.git"}')
        with mock.patch.object(paths, "HOME", self.tmp), mock.patch.dict(self.cli["mod_add"].__globals__, ROOT=self.tmp):
            with self.assertRaisesRegex(self.cli["Failure"], "no pinned release"):
                self.cli["mod_add"]("sample")
            catalog.write_text('{"sample":{"repo":"owner/sample","tag":"v1.0.0","sha256":"' + "a"*64 + '"}}')
            install = mock.Mock()
            with mock.patch.dict(self.cli["mod_add"].__globals__, mod_release_command=install):
                self.cli["mod_add"]("sample")
            install.assert_called_once_with(["install", "owner/sample", "v1.0.0", "a"*64])

    def test_pass_completion_and_old_runner_fallback(self):
        compiled = "[vu-live +5.1s] 2 new vector programs compiled"
        self.assertTrue(restreet_warm_up.needs_another_pass(compiled))
        self.assertFalse(restreet_warm_up.needs_another_pass(compiled + "\n[prepare] cache complete\n"))
        self.assertTrue(restreet_warm_up.needs_another_pass("[prepare] cache incomplete\n"))
        self.assertFalse(restreet_warm_up.needs_another_pass("no new code"))

    def test_warm_cache_on_each_platform(self):
        exe = self.tmp / "runner"
        exe.write_bytes(b"version 1")
        (self.tmp / "warm-up.json").write_text(json.dumps({"stamp": restreet_warm_up.stamp(exe)}))
        for d in ("ee-live", "vu-live"):
            (self.tmp / d).mkdir()
        for platform, extension in (("win32", "dll"), ("darwin", "dylib"), ("linux", "so")):
            with mock.patch.object(sys, "platform", platform):
                for d in ("ee-live", "vu-live"):
                    self.assertTrue(restreet_warm_up.needed(exe, self.tmp))
                    (self.tmp / d / ("code." + extension)).touch()
                self.assertFalse(restreet_warm_up.needed(exe, self.tmp))
        exe.write_bytes(b"version 2")
        self.assertTrue(restreet_warm_up.needed(exe, self.tmp))

    def test_preparation_reports_frames_and_second_pass(self):
        events = []
        command = [sys.executable, "-c", 'print("[prepare] 200/400"); print("[pass] 2"); print("complete")']
        with mock.patch.object(restreet_play, "log", side_effect=lambda **kw: events.append(kw)):
            self.assertEqual(restreet_play.prepare("warm-up", command), 0)
        self.assertEqual(events[0], {"step": "prepare-progress", "done": 200, "total": 400})
        self.assertIn("pass 2", events[1]["status"])
        self.assertEqual(events[2]["result"], "complete")
