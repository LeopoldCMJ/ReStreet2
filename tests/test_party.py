"""The lobby between launchers (tools/restreet_party.py) over 127.0.0.1, without the router."""
import json
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import restreet_party as rp  # noqa: E402
import restreet_online as ro  # noqa: E402

FAST = dict(ping_every=0.2, silent_after=1.5)


def wait(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class Computer:
    """One launcher: its Party and what its callbacks saw."""
    def __init__(self, game="g", card=None):
        self.starts, self.ends = [], []
        self.party = rp.Party(game, "e", card, on_change=lambda: None, on_start=self.starts.append, on_end=self.ends.append,
                              say=lambda t: None, **FAST)

    def members(self):
        return [m["name"] for m in self.party.state()["members"]]


class Lobby(unittest.TestCase):
    port = 47900

    def setUp(self):
        Lobby.port += 1
        self.computers = []

    def tearDown(self):
        for c in self.computers:
            c.party.leave()

    def make(self, **kw):
        c = Computer(**kw)
        self.computers.append(c)
        return c

    def hosted(self, players=1, card=None):
        h = self.make(card=card)
        h.party.host(0, players, upnp=False, public_ip=None)
        self.port = h.party.port
        return h

    def joined(self, players=1, game="g"):
        m = self.make(game=game)
        m.party.join(f"127.0.0.1:{self.port}", players)
        return m

    def test_two_join_and_start(self):
        with tempfile.TemporaryDirectory() as td:
            card = Path(td, "card.ps2"); card.write_bytes(b"CARD" * 100)
            h = self.hosted(card=card)
            m = self.joined()
            self.assertTrue(wait(lambda: h.members() == ["Host", "Computer 2"] and m.members() == ["Host", "Computer 2"]))
            self.assertTrue(wait(lambda: h.party.state()["can_start"]))
            self.assertEqual(h.party.start(), None)
            self.assertTrue(wait(lambda: h.starts and m.starts))
            he, me = h.starts[0]["env"], m.starts[0]["env"]
            for k in ("PS2_NET_TOKEN", "PS2_NET_DELAY", "PS2_NET_OWNERS", "PS2_NET_PORT"):
                self.assertEqual(he[k], me[k])
            self.assertEqual(he["PS2_NET_OWNERS"], "0,1,-,-")
            self.assertEqual((he["PS2_NET_ROLE"], me["PS2_NET_ROLE"], me["PS2_NET_PEER"]), ("host", "join", "1"))
            self.assertEqual(h.starts[0]["rtc"], m.starts[0]["rtc"])
            self.assertEqual(m.starts[0]["card"], b"CARD" * 100)
            self.assertEqual(h.party.state()["role"], "online")
            self.assertTrue(wait(lambda: m.party.state()["role"] == "online"))

    def test_late_member_plays_next_start(self):
        h = self.hosted()
        a = self.joined()
        self.assertTrue(wait(lambda: len(h.members()) == 2))
        h.party.start()
        self.assertTrue(wait(lambda: a.starts))
        b = self.joined(players=2)
        self.assertTrue(wait(lambda: b.members() == ["Host", "Computer 2", "Computer 3"]))
        self.assertEqual(b.starts, [])  # waits for the next start
        h.party.game_ended("back to the lobby")
        self.assertTrue(wait(lambda: a.ends))
        self.assertEqual(h.party.start(), None)
        self.assertTrue(wait(lambda: b.starts and len(a.starts) == 2))
        self.assertEqual(b.starts[0]["env"]["PS2_NET_OWNERS"], "0,1,2,2")
        self.assertEqual(b.starts[0]["env"]["PS2_NET_PEER"], "2")

    def test_member_leaves_ends_online_game(self):
        h = self.hosted()
        a, b = self.joined(), None
        self.assertTrue(wait(lambda: len(h.members()) == 2))
        b = self.joined()
        self.assertTrue(wait(lambda: len(h.members()) == 3))
        h.party.start()
        self.assertTrue(wait(lambda: a.starts and b.starts))
        b.party.leave()
        self.assertTrue(wait(lambda: h.ends and a.ends))
        self.assertIn("Computer 3", h.ends[0])
        self.assertTrue(wait(lambda: h.members() == ["Host", "Computer 2"] and a.members() == ["Host", "Computer 2"]))
        self.assertEqual(h.party.state()["role"], "host")

    def test_member_game_crash_ends_for_all(self):
        h = self.hosted()
        a = self.joined()
        self.assertTrue(wait(lambda: len(h.members()) == 2))
        h.party.start()
        self.assertTrue(wait(lambda: a.starts))
        a.party.game_ended("the game stopped")
        self.assertTrue(wait(lambda: h.ends))
        self.assertIn("the game stopped", h.ends[0])
        self.assertEqual(len(h.members()), 2)  # still in the lobby

    def test_host_leaves_closes_lobby(self):
        h = self.hosted()
        a = self.joined()
        self.assertTrue(wait(lambda: len(a.members()) == 2))
        h.party.leave()
        self.assertTrue(wait(lambda: a.party.state()["role"] == "none"))
        self.assertIn("closed", a.party.state()["status"])

    def test_silent_member_is_removed(self):
        h = self.hosted()
        raw = socket.create_connection(("127.0.0.1", self.port))
        raw.sendall(json.dumps(dict(protocol=ro.PROTOCOL, game="g", engine="e", players=1)).encode() + b"\n")
        self.assertTrue(wait(lambda: len(h.members()) == 2))
        self.assertTrue(wait(lambda: len(h.members()) == 1, timeout=4))  # never answers the pings
        raw.close()

    def test_garbage_from_member_removes_it(self):
        h = self.hosted()
        raw = socket.create_connection(("127.0.0.1", self.port))
        raw.sendall(json.dumps(dict(protocol=ro.PROTOCOL, game="g", engine="e", players=1)).encode() + b"\n")
        self.assertTrue(wait(lambda: len(h.members()) == 2))
        raw.sendall(b'{"players": "many"}\n')
        self.assertTrue(wait(lambda: len(h.members()) == 1, timeout=1.0))  # removed at once, not after the silence timeout
        raw.close()

    def test_huge_player_count_is_capped(self):
        h = self.hosted()
        a = self.joined(players=1000)
        self.assertTrue(wait(lambda: len(h.members()) == 2))
        self.assertEqual(h.party.state()["members"][1]["players"], 4)

    def test_start_ignores_half_joined(self):
        h = self.hosted()
        a = self.joined()
        half = socket.create_connection(("127.0.0.1", self.port))  # connected, no hello yet
        self.assertTrue(wait(lambda: len(h.members()) == 2))
        self.assertEqual(h.party.start(), None)
        self.assertTrue(wait(lambda: a.starts))
        self.assertEqual(h.starts[0]["env"]["PS2_NET_PEERS"], "2")
        half.close()

    def test_refuses_other_game(self):
        h = self.hosted()
        a = self.joined(game="other")
        self.assertTrue(wait(lambda: a.party.state()["role"] == "none"))
        self.assertIn("game files", a.party.state()["status"])
        self.assertEqual(h.members(), ["Host"])

    def test_too_many_players(self):
        h = self.hosted(players=2)
        a = self.joined(players=2)
        self.assertTrue(wait(lambda: len(h.members()) == 2))
        a.party.set_players(3)
        self.assertTrue(wait(lambda: not h.party.state()["can_start"]))
        self.assertIn("4 players", h.party.start())
        self.assertEqual(a.starts, [])

    def test_nobody_to_play_with(self):
        h = self.hosted()
        self.assertFalse(h.party.state()["can_start"])
        self.assertIsNotNone(h.party.start())


if __name__ == "__main__":
    unittest.main()
