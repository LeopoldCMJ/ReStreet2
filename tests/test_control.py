"""The launcher's control port (tools/restreet_control.py): the game and tests talk to the lobby through it."""
import socket
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import restreet_control as rc  # noqa: E402


class Client:
    def __init__(self, port, secret):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.buf = b""
        self.sock.sendall(f"secret {secret}\n".encode())

    def send(self, line):
        self.sock.sendall(line.encode() + b"\n")

    def line(self):
        while b"\n" not in self.buf:
            try:
                chunk = self.sock.recv(4096)
            except ConnectionResetError:  # closed with our line unread: closed all the same
                return None
            if not chunk:
                return None
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        return line.decode()

    def block(self):
        lines = []
        while True:
            line = self.line()
            if line is None or line == "end":
                return lines
            if line != "state":
                lines.append(line)


STATE = {"role": "host", "status": "Waiting for players", "code_internet": "", "code_local": "R2M0-255T-4JTG", "can_start": False,
         "members": [{"name": "Host", "players": 1, "rtt": -1, "ports": [1], "me": True},
                     {"name": "Computer 2", "players": 2, "rtt": 31, "ports": [2, 3], "me": False}]}


class ControlPort(unittest.TestCase):
    def setUp(self):
        self.got = []
        self.port = rc.ControlPort(self.got.append)

    def tearDown(self):
        self.port.close()

    def test_env(self):
        self.assertEqual(self.port.env(), {"RESTREET_LOBBY": f"{self.port.port}:{self.port.secret}"})

    def test_state_reaches_every_client(self):
        a, b = Client(self.port.port, self.port.secret), Client(self.port.port, self.port.secret)
        a.block(); b.block()  # the state they get on connecting
        self.port.send_state(STATE)
        want = ["role host", "status Waiting for players", "code_internet ", "code_local R2M0-255T-4JTG",
                "member Host\t1\t-1\t1\t1", "member Computer 2\t2\t31\t2,3\t0", "can_start 0"]
        self.assertEqual(a.block(), want)
        self.assertEqual(b.block(), want)

    def test_late_client_gets_latest_state(self):
        self.port.send_state(STATE)
        self.assertIn("role host", Client(self.port.port, self.port.secret).block())

    def test_commands_reach_callback(self):
        c = Client(self.port.port, self.port.secret)
        c.block()
        c.send("join\t7Q4M-K2XA-9B0C\t2")
        c.send("start")
        deadline = time.time() + 5
        while len(self.got) < 2 and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.got, [["join", "7Q4M-K2XA-9B0C", "2"], ["start"]])

    def test_control_port_needs_secret(self):
        c = Client(self.port.port, "wrong")
        c.send("start")
        self.assertIsNone(c.line())  # closed without a word
        time.sleep(0.1)
        self.assertEqual(self.got, [])

    def test_quit_is_sent(self):
        c = Client(self.port.port, self.port.secret)
        c.block()
        self.port.send_quit("restart")
        self.assertEqual(c.line(), "quit restart")


if __name__ == "__main__":
    unittest.main()
