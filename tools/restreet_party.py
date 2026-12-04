#!/usr/bin/env python3
"""The online lobby between launchers (docs/design/online-lobby.md).

The host's launcher listens on TCP PORT; other launchers join with a code or an address and stay connected while their games restart.
The host starts online games (each launcher then restarts its game with the start: restreet_play.py) and ends them for everyone when
one computer leaves, its game stops or the games differ. Messages are JSON lines (restreet_online.Line):

  member -> host: hello{protocol, game, engine, players}, pong, players, ended{why}, bye
  host -> member: welcome{index}, ping, roster[...], start{...} + card, ended{why}, closed{why}, error

  Party(game, engine, card, on_change, on_start, on_end).host(port, players, upnp, public_ip) / .join(code, players) / .start() /
  .set_players(n) / .game_ended(why) / .leave() / .state()

on_start(start) gets {"env", "card", "rtc"} for this computer's online game; on_end(why) when the lobby ended the online game (or the
host closed the lobby while one was on). on_change() after anything state() shows changed. Callbacks run on the lobby's threads.
"""
from __future__ import annotations

import base64
import secrets
import socket
import threading
import time
import zlib
from pathlib import Path

import restreet_lobby
import restreet_online as ro

MAX_COMPUTERS, MAX_PLAYERS = 4, 4
UNREADABLE = (ValueError, TypeError, KeyError, AttributeError, zlib.error)  # a message with fields of the wrong kind


def player_count(value) -> int:
    return max(1, min(MAX_PLAYERS, int(value)))


class Member:
    def __init__(self, line: ro.Line, number: int, players: int, engine: str):
        self.line, self.number, self.players, self.engine = line, number, players, engine
        self.rtts: list[float] = []
        self.send_lock = threading.Lock()
        self.gone = False

    @property
    def name(self) -> str:
        return f"Computer {self.number}"

    def send(self, **msg) -> bool:
        with self.send_lock:
            try:
                self.line.send(**msg)
                return True
            except OSError:
                return False

    def rtt(self) -> int:
        return int(max(self.rtts[-5:])) if self.rtts else -1


class Party:
    def __init__(self, game: str, engine: str, card: Path | None, on_change, on_start, on_end, say=print,
                 ping_every: float = 2.0, silent_after: float = 6.0):
        self.game, self.engine, self.card = game, engine, card
        self.on_change, self.on_start, self.on_end, self.say = on_change, on_start, on_end, say
        self.ping_every, self.silent_after = ping_every, silent_after
        self.fixed_delay: int | None = None  # --delay
        self.lock = threading.RLock()
        self.role = "none"          # none | joining | host | member
        self.status = "Not in a lobby"
        self.players = 1
        self.in_game = False
        self.codes = {"internet": "", "local": ""}
        self.port = 0
        # host
        self.srv: socket.socket | None = None
        self.members: list[Member] = []
        self.router = None
        # member
        self.line: ro.Line | None = None
        self.send_lock = threading.Lock()
        self.roster: list[dict] = []
        self.me = 0
        self.closing = False

    # --- what the page shows ---

    def _ports(self) -> list[list[int]]:
        """Controller ports (1-4) of the host and each member, in order."""
        out, port = [], 1
        for n in [self.players] + [m.players for m in self.members]:
            out.append(list(range(port, port + n)))
            port += n
        return out

    def _roster(self) -> list[dict]:  # host, under lock
        ports = self._ports()
        rows = [{"name": "Host", "players": self.players, "rtt": -1, "ports": [p for p in ports[0] if p <= 4]}]
        for m, pp in zip(self.members, ports[1:]):
            rows.append({"name": m.name, "players": m.players, "rtt": m.rtt(), "ports": [p for p in pp if p <= 4]})
        return rows

    def _why_not_start(self) -> str | None:  # host, under lock
        if self.role != "host":
            return "Only the host starts the game"
        if self.in_game:
            return "An online game is on"
        if not self.members:
            return "Nobody to play with yet: share a code"
        total = self.players + sum(m.players for m in self.members)
        if total > MAX_PLAYERS:
            return f"{total} players: 4 players at most, let some leave the controllers page"
        return None

    def state(self) -> dict:
        with self.lock:
            if self.role == "host":
                members = [dict(r, me=(i == 0)) for i, r in enumerate(self._roster())]
            else:
                members = [dict(r, me=(r["name"] == ("Host" if self.me == 0 else f"Computer {self.me}"))) for r in self.roster]
            role = "online" if self.in_game and self.role in ("host", "member") else self.role
            return {"role": role, "status": self.status, "code_internet": self.codes["internet"], "code_local": self.codes["local"],
                    "members": members, "can_start": self.role == "host" and self._why_not_start() is None}

    def _changed(self):
        try:
            self.on_change()
        except Exception as e:  # noqa: BLE001
            self.say(f"lobby: {e}")

    # --- host ---

    def host(self, port: int, players: int, upnp: bool = True, public_ip: str | None = None):
        with self.lock:
            if self.role != "none":
                return
            self.players, self.port = player_count(players), port
            try:
                self.srv = socket.create_server(("", port), family=socket.AF_INET6, dualstack_ipv6=True) if socket.has_dualstack_ipv6() \
                    else socket.create_server(("", port))
            except OSError as e:
                self.status = f"Cannot host on port {port}: {e}"
                self._changed()
                return
            self.port = self.srv.getsockname()[1]  # (port 0: the system chose one)
            self.role, self.closing = "host", False
            self.status = "Opening the port on the router..." if upnp else "Waiting for players: share a code"
        self._changed()
        threading.Thread(target=self._host_setup, args=(upnp, public_ip), daemon=True).start()
        threading.Thread(target=self._accept, daemon=True).start()
        threading.Thread(target=self._pinger, daemon=True).start()

    def _host_setup(self, upnp: bool, public_ip: str | None):
        notes, public = [], public_ip
        if upnp:
            router, found = restreet_lobby.open_port(self.port, say=self.say)
            if router:
                self.router = router
                if found and not restreet_lobby.reachable_from_internet(found):
                    notes.append("Your provider shares your internet address: players on the internet cannot join")
                public = public or found
            else:
                notes.append(f"No router answered: for the internet, open port {self.port} (TCP and UDP) on it")
        with self.lock:
            if self.role != "host":
                if self.router:
                    self.router.close()
                return
            if public and restreet_lobby.reachable_from_internet(public):
                self.codes["internet"] = restreet_lobby.encode(public, self.port)
            self.codes["local"] = restreet_lobby.encode(restreet_lobby.local_ip(), self.port)
            self.status = " ".join(notes) or "Waiting for players: share a code"
        self._changed()

    def _accept(self):
        srv = self.srv
        while True:
            try:
                conn, addr = srv.accept()
            except OSError:
                return
            threading.Thread(target=self._welcome, args=(conn, addr), daemon=True).start()

    def _welcome(self, conn: socket.socket, addr):
        ln = ro.Line(conn)
        try:
            hello = ln.recv(timeout=10)
            players = player_count(hello.get("players", 1))
            why = None
            if hello.get("protocol") != ro.PROTOCOL:
                why = "another version of ReStreet 2 (online protocol %s, the host has %s)" % (hello.get("protocol"), ro.PROTOCOL)
            elif hello.get("game") != self.game:
                why = "other game files: the same disc and the same game mods (texture packs may differ) are needed"
            with self.lock:
                if not why and len(self.members) >= MAX_COMPUTERS - 1:
                    why = "the lobby is full (4 computers)"
                if why:
                    ln.send(error=why)
                    self.say(f"{addr[0]} could not join: {why}")
                    conn.close()
                    return
                used = {m.number for m in self.members}
                member = Member(ln, next(n for n in range(2, MAX_COMPUTERS + 1) if n not in used), players, hello.get("engine", ""))
                self.members.append(member)
                member.send(welcome={"index": member.number})
                note = "" if member.engine == self.engine else " (another build of the engine)"
                self.say(f"{addr[0]} joined as {member.name}{note}")
                self._send_roster()
            self._changed()
        except (ro.MeetingError, OSError) + UNREADABLE as e:
            self.say(f"{addr[0]} could not join: {e}")
            conn.close()
            return
        self._member_reader(member)

    def _send_roster(self):  # under lock
        roster = self._roster()
        for m in self.members:
            m.send(roster=roster, status=self._member_status())

    def _member_status(self) -> str:
        return "Playing online" if self.in_game else "In the lobby: waiting for the host to start"

    def _member_reader(self, m: Member):
        why = f"{m.name} left"
        while True:
            try:
                msg = m.line.recv(timeout=self.silent_after)
            except (ro.MeetingError, OSError, ValueError) as e:
                why = f"{m.name} left" if "closed" in str(e) else f"{m.name} stopped answering"
                break
            try:
                if not self._from_member(m, msg):
                    break
            except UNREADABLE:
                why = f"{m.name} sent something unreadable"
                break
        self._remove(m, why)

    def _from_member(self, m: Member, msg: dict) -> bool:
        """One message of a member; False when it says goodbye."""
        if "pong" in msg:
            m.rtts.append((time.perf_counter() - float(msg["pong"])) * 1000)
            m.rtts = m.rtts[-5:]
            with self.lock:
                self._send_roster()
            self._changed()
        elif "players" in msg:
            with self.lock:
                m.players = player_count(msg["players"])
                self._send_roster()
            self._changed()
        elif "ended" in msg:
            self._end_game(f"{m.name}: {msg['ended'].get('why', 'the game ended')}")
        elif "bye" in msg:
            return False
        return True

    def _remove(self, m: Member, why: str):
        with self.lock:
            if m not in self.members:
                return
            self.members.remove(m)
            m.gone = True
            try:
                m.line.sock.close()
            except OSError:
                pass
            playing = self.in_game
            self.say(why)
            if not playing:
                self._send_roster()
                self.status = why
        if playing:
            self._end_game(why)
        else:
            self._changed()

    def _end_game(self, why: str, tell_launcher: bool = True):
        with self.lock:
            if not self.in_game:
                return
            self.in_game = False
            self.status = f"{why}. Back in the lobby"
            for m in self.members:
                m.send(ended={"why": why})
            self._send_roster()
        if tell_launcher:
            self.on_end(why)
        self._changed()

    def _pinger(self):
        while True:
            time.sleep(self.ping_every)
            with self.lock:
                if self.role != "host":
                    return
                members = list(self.members)
            for m in members:
                if not m.send(ping=time.perf_counter()):
                    self._remove(m, f"{m.name} left")

    def start(self) -> str | None:
        with self.lock:
            why = self._why_not_start()
            if why:
                return why
            owners = ["0"] * self.players
            for i, m in enumerate(self.members, 1):
                owners += [str(i)] * m.players
            owners += ["-"] * (4 - len(owners))
            worst = max((m.rtt() for m in self.members), default=-1)
            delay = self.fixed_delay or ro.choose_delay(max(worst, 1) + ro.simulated_rtt_ms())
            token, rtc = secrets.randbelow(1 << 31) + 1, int(time.time())
            data = Path(self.card).read_bytes() if self.card and Path(self.card).is_file() else None
            packed = base64.b64encode(zlib.compress(data, 6)).decode() if data else None
            common = dict(token=token, delay=delay, rtc=rtc, owners=",".join(owners), computers=len(self.members) + 1, port=self.port)
            for i, m in enumerate(self.members, 1):
                m.send(start=dict(common, peer=i), card=packed)
            self.in_game = True
            self.status = f"Playing online: {len(self.members) + 1} computers, delay {delay} frames"
            self._send_roster()
            start = {"env": ro.net_env("host", 0, common, ""), "card": data, "rtc": rtc}
        self.say(f"Starting: {common['computers']} computers, ports {common['owners']}, delay {delay} frames")
        self.on_start(start)
        self._changed()
        return None

    # --- member ---

    def join(self, code_or_address: str, players: int):
        with self.lock:
            if self.role != "none":
                return
            self.players, self.role, self.closing = player_count(players), "joining", False
            self.status = "Joining..."
        self._changed()
        threading.Thread(target=self._join, args=(code_or_address,), daemon=True).start()

    def _join(self, code_or_address: str):
        found = restreet_lobby.decode(code_or_address)
        address = f"{found[0]}:{found[1]}" if found else code_or_address.strip()
        try:
            host, port = ro.split_address(address)
            conn = socket.create_connection((host, port), timeout=10)
        except (OSError, ValueError) as e:
            return self._left(f"Cannot reach {address}: {e}" if found or ":" in address or "." in address
                              else "That is not a code: check its 12 letters and digits")
        ln = ro.Line(conn)
        with self.lock:
            self.line, self.host_address, self.port = ln, host, port
        self._send(protocol=ro.PROTOCOL, game=self.game, engine=self.engine, players=self.players)
        why = "Lost the connection to the host"
        while True:
            try:
                msg = ln.recv(timeout=max(self.silent_after, 3 * self.ping_every))
            except (ro.MeetingError, OSError, ValueError):
                break
            try:
                done, why_now = self._from_host(msg, host)
            except UNREADABLE:
                done, why_now = True, "The host sent something unreadable"
            if done:
                why = why_now or why
                break
        self._left(why)

    def _from_host(self, msg: dict, host: str) -> tuple[bool, str | None]:
        """One message of the host; (True, why) when this computer is out of the lobby."""
        if "error" in msg:
            return True, f"Could not join: {msg['error']}"
        if "ping" in msg:
            self._send(pong=msg["ping"])
        elif "welcome" in msg:
            with self.lock:
                self.me, self.role, self.status = int(msg["welcome"]["index"]), "member", "In the lobby: waiting for the host to start"
            self._changed()
        elif "roster" in msg:
            with self.lock:
                self.roster = msg["roster"]
                if msg.get("status") and not self.in_game:
                    self.status = msg["status"]
            self._changed()
        elif "start" in msg:
            s = msg["start"]
            data = zlib.decompress(base64.b64decode(msg["card"])) if msg.get("card") else None
            with self.lock:
                self.in_game, self.status = True, f"Playing online: {s['computers']} computers, delay {s['delay']} frames"
            self.on_start({"env": ro.net_env("join", s["peer"], s, host), "card": data, "rtc": s["rtc"]})
            self._changed()
        elif "ended" in msg:
            self._ended_by_host(msg["ended"].get("why", "The online game ended"))
        elif "closed" in msg:
            return True, msg["closed"].get("why", "The host closed the lobby")
        return False, None

    def _ended_by_host(self, why: str):
        with self.lock:
            if not self.in_game:
                return
            self.in_game, self.status = False, f"{why}. Back in the lobby"
        self.on_end(why)
        self._changed()

    def _left(self, why: str):
        with self.lock:
            if self.closing:
                return
            playing = self.in_game
            self.role, self.in_game, self.roster, self.status = "none", False, [], why
            if self.line:
                try:
                    self.line.sock.close()
                except OSError:
                    pass
                self.line = None
        if playing:
            self.on_end(why)
        self._changed()

    def _send(self, **msg):
        with self.send_lock:
            if self.line:
                try:
                    self.line.send(**msg)
                except OSError:
                    pass

    # --- both ---

    def set_players(self, n: int):
        with self.lock:
            self.players = player_count(n)
            if self.role == "host":
                self._send_roster()
        if self.role == "member":
            self._send(players=self.players)
        self._changed()

    def game_ended(self, why: str):
        """This computer's online game ended by itself (its process stopped, or its runtime ended the session)."""
        if self.role == "host":
            self._end_game(f"Host: {why}", tell_launcher=False)  # the launcher knows: it reported it
        elif self.role == "member":
            with self.lock:
                if not self.in_game:
                    return
                self.in_game, self.status = False, f"{why}. Back in the lobby"
            self._send(ended={"why": why})
            self._changed()

    def leave(self):
        with self.lock:
            self.closing = True
            role, self.role = self.role, "none"
            self.in_game, self.status, self.roster = False, "Not in a lobby", []
            self.codes = {"internet": "", "local": ""}
            members, self.members = list(self.members), []
            srv, self.srv = self.srv, None
            router, self.router = self.router, None
        if role == "host":
            for m in members:
                m.send(closed={"why": "The host closed the lobby"})
                try:
                    m.line.sock.close()
                except OSError:
                    pass
            if srv:
                srv.close()
            if router:
                router.close()
        elif role in ("member", "joining"):
            self._send(bye=1)
            with self.lock:
                if self.line:
                    try:
                        self.line.sock.close()
                    except OSError:
                        pass
                    self.line = None
        self._changed()
