#!/usr/bin/env python3
"""The launcher's control port: the game (engine/host/lobby_link.cpp) and tests talk to the online lobby through it.

TCP on 127.0.0.1, a free port; the game finds it and its secret in RESTREET_LOBBY=PORT:SECRET. Lines of UTF-8, fields separated by a
tab (a space also separates when a line has no tab). A client's first line is `secret S`; a wrong one closes the connection.

  client -> launcher: host N | join CODE N | start | leave | players N | ended WHY
  launcher -> client: a state block (state, role R, status TEXT, code_internet C, code_local C,
                      member NAME<tab>PLAYERS<tab>RTT<tab>PORTS<tab>ME ..., can_start 0|1, end) and `quit REASON`

docs/design/online-lobby.md.
"""
from __future__ import annotations

import secrets
import socket
import threading
from typing import Callable

MAX_LINE = 4096


def _clean(text) -> str:
    return str(text).replace("\n", " ").replace("\r", " ").replace("\t", " ")


def state_lines(state: dict) -> list[str]:
    lines = ["state", f"role {state.get('role', 'none')}", f"status {_clean(state.get('status', ''))}",
             f"code_internet {state.get('code_internet') or ''}", f"code_local {state.get('code_local') or ''}"]
    for m in state.get("members", []):
        ports = ",".join(str(p) for p in m.get("ports", []))
        lines.append(f"member {_clean(m['name'])}\t{int(m.get('players', 1))}\t{int(m.get('rtt', -1))}\t{ports}\t{1 if m.get('me') else 0}")
    lines += [f"can_start {1 if state.get('can_start') else 0}", "end"]
    return lines


def split(line: str) -> list[str]:
    return line.split("\t") if "\t" in line else line.split()


class ControlPort:
    def __init__(self, on_command: Callable[[list[str]], None]):
        self.on_command = on_command
        self.secret = secrets.token_hex(16)
        self.srv = socket.create_server(("127.0.0.1", 0))
        self.port = self.srv.getsockname()[1]
        self.lock = threading.Lock()
        self.clients: list[socket.socket] = []
        self.state: list[str] = state_lines({})
        self.closed = False
        threading.Thread(target=self._accept, daemon=True).start()

    def env(self) -> dict:
        return {"RESTREET_LOBBY": f"{self.port}:{self.secret}"}

    def _accept(self):
        while not self.closed:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket):
        buf, trusted = b"", False
        conn.settimeout(None)
        try:
            while True:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
                if len(buf) > MAX_LINE and b"\n" not in buf:
                    break
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    fields = split(raw.decode("utf-8", "replace").strip())
                    if not trusted:
                        if fields[:1] != ["secret"] or len(fields) != 2 or not secrets.compare_digest(fields[1], self.secret):
                            return
                        trusted = True
                        with self.lock:
                            self.clients.append(conn)
                            self._send(conn, self.state)
                        continue
                    if fields:
                        self.on_command(fields)
        except OSError:
            pass
        finally:
            with self.lock:
                if conn in self.clients:
                    self.clients.remove(conn)
            conn.close()

    def _send(self, conn: socket.socket, lines: list[str]):  # under lock
        try:
            conn.sendall(("\n".join(lines) + "\n").encode())
        except OSError:
            pass

    def _broadcast(self, lines: list[str]):
        with self.lock:
            for c in list(self.clients):
                self._send(c, lines)

    def send_state(self, state: dict):
        lines = state_lines(state)
        with self.lock:
            self.state = lines
        self._broadcast(lines)

    def send_quit(self, reason: str):
        self._broadcast([f"quit {_clean(reason)}"])

    def close(self):
        self.closed = True
        try:
            self.srv.close()
        except OSError:
            pass
        with self.lock:
            for c in self.clients:
                try:
                    c.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
