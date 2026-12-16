"""The launcher's game loop (tools/restreet_games.py) with a stand-in game (tests/fake_game.py): starts, restarts, crashes, quits."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tools"))
sys.path.insert(0, str(HERE))
import restreet_games as rg  # noqa: E402
from test_control import Client  # noqa: E402
from test_party import wait as party_wait  # noqa: E402


def wait(cond, timeout=20.0):
    """Longer than test_party's: a restart stops and starts a Python process, slow on Windows runners."""
    return party_wait(cond, timeout)


class Launcher:
    def __init__(self, out: Path, port: int):
        self.out = out
        out.mkdir()
        make = lambda online, note: ([sys.executable, str(HERE / "fake_game.py"), str(out)], dict(os.environ, **(online["env"] if online else {})))  # Windows: no socket without SYSTEMROOT
        self.loop = rg.GameLoop(make, str(out), "g", "e", None, port, upnp=False, log=lambda **kw: None,
                                party_timing=dict(ping_every=0.2, silent_after=1.5))
        self.rc = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        assert wait(lambda: self.runs())
        self.client = Client(self.loop.control.port, self.loop.control.secret)

    def _run(self):
        self.rc = self.loop.run()

    def runs(self):
        return [json.loads(p.read_text()) for p in sorted(self.out.glob("run-*.json"), key=lambda p: int(p.stem[4:]))]

    def quit(self):
        (self.out / "quit").write_text("")
        self.thread.join(15)


class GameLoopTest(unittest.TestCase):
    port = 47950

    def setUp(self):
        GameLoopTest.port += 1
        self.td = tempfile.TemporaryDirectory()
        self.launchers = []

    def tearDown(self):
        for l in self.launchers:
            if l.thread.is_alive():
                l.quit()
            l.client.sock.close()
        self.td.cleanup()

    def pair(self):
        h = Launcher(Path(self.td.name, "h"), 0)
        m = Launcher(Path(self.td.name, "m"), 0)
        self.launchers += [h, m]
        h.client.send("host\t1")
        self.assertTrue(wait(lambda: h.loop.party.state()["role"] == "host"), h.loop.party.state()["status"])
        m.client.send(f"join\t127.0.0.1:{h.loop.party.port}\t1")
        self.assertTrue(wait(lambda: h.loop.party.state()["can_start"]))
        h.client.send("start")
        self.assertTrue(wait(lambda: len(h.runs()) == 2 and len(m.runs()) == 2))
        return h, m

    def test_start_restarts_both_games_online(self):
        h, m = self.pair()
        self.assertNotIn("PS2_NET_TOKEN", h.runs()[0])
        self.assertEqual(h.runs()[1]["PS2_NET_TOKEN"], m.runs()[1]["PS2_NET_TOKEN"])
        self.assertEqual((h.runs()[1]["PS2_NET_ROLE"], m.runs()[1]["PS2_NET_ROLE"]), ("host", "join"))
        self.assertIn("RESTREET_LOBBY", m.runs()[1])

    def test_crash_ends_online_game(self):
        h, m = self.pair()
        (m.out / "crash").write_text("")
        self.assertTrue(wait(lambda: len(h.runs()) == 3 and len(m.runs()) == 3))
        for l in (h, m):
            self.assertNotIn("PS2_NET_TOKEN", l.runs()[2])
            self.assertIn("Back in the lobby", l.runs()[2]["RESTREET_LOBBY_NOTE"])
        self.assertIn("Computer 2", h.runs()[2]["RESTREET_LOBBY_NOTE"])
        self.assertEqual(len(h.loop.party.state()["members"]), 2)  # still together
        h.client.send("start")  # and play again without reconnecting
        self.assertTrue(wait(lambda: len(h.runs()) == 4 and len(m.runs()) == 4))
        self.assertEqual(h.runs()[3]["PS2_NET_TOKEN"], m.runs()[3]["PS2_NET_TOKEN"])
        self.assertNotEqual(h.runs()[3]["PS2_NET_TOKEN"], h.runs()[1]["PS2_NET_TOKEN"])

    def test_quit_ends_loop(self):
        h, m = self.pair()
        m.quit()
        self.assertEqual(m.rc, 0)
        self.assertTrue(wait(lambda: len(h.runs()) == 3))  # the host's game comes back local
        self.assertIn("left", h.runs()[2]["RESTREET_LOBBY_NOTE"])
        self.assertEqual(len(h.loop.party.state()["members"]), 1)

    def test_lobby_ctl_drives_it(self):
        import subprocess
        h = Launcher(Path(self.td.name, "h"), 0)
        self.launchers.append(h)
        f = Path(self.td.name, "lobby"); f.write_text(h.loop.control.env()["RESTREET_LOBBY"])
        ctl = lambda *a: subprocess.run([sys.executable, str(HERE.parent / "tools/restreet_lobby_ctl.py"), str(f), *a],
                                        capture_output=True, text=True, timeout=20)
        self.assertEqual(ctl("send", "host 2").returncode, 0)
        r = ctl("wait", "role", "host", "5")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(json.loads(r.stdout)["members"][0]["players"], 2)
        self.assertEqual(ctl("wait", "members", "3", "0.5").returncode, 1)

    def test_runtime_reports_end(self):
        h, m = self.pair()
        m.client.send("ended\tthe computers no longer play the same match (from frame 300)")
        self.assertTrue(wait(lambda: len(h.runs()) == 3 and len(m.runs()) == 3), f"host {len(h.runs())} runs, member {len(m.runs())}")
        self.assertIn("same match", h.runs()[2]["RESTREET_LOBBY_NOTE"])


if __name__ == "__main__":
    unittest.main()
