#!/usr/bin/env python3
"""Talk to a launcher's online lobby like the game's Online page does (tests and scripts; tools/restreet_control.py).

  restreet_lobby_ctl.py LOBBY_FILE send LINE...          e.g. send "host 1" "start"
  restreet_lobby_ctl.py LOBBY_FILE wait FIELD VALUE [S]  until the state's FIELD (role, members, can_start) is VALUE; prints the state
  restreet_lobby_ctl.py LOBBY_FILE state

LOBBY_FILE holds PORT:SECRET (restreet_play.py --lobby-file). Prints one JSON line; exit 1 when a wait times out.
"""
import json
import socket
import sys
import time
from pathlib import Path


def connect(lobby_file):
    port, secret = Path(lobby_file).read_text().strip().split(":")
    sock = socket.create_connection(("127.0.0.1", int(port)), timeout=5)
    sock.sendall(f"secret {secret}\n".encode())
    return sock


def states(sock, until):
    """Yields each state block (a dict) until the time `until`."""
    buf, block = b"", None
    while time.time() < until:
        sock.settimeout(max(0.05, until - time.time()))
        try:
            chunk = sock.recv(4096)
        except socket.timeout:
            return
        if not chunk:
            return
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            line = line.decode()
            if line == "state":
                block = {"members": []}
            elif line == "end" and block is not None:
                yield block
                block = None
            elif block is not None:
                key, _, value = line.partition(" ")
                if key == "member":
                    name, players, rtt, ports, me = value.split("\t")
                    block["members"].append({"name": name, "players": int(players), "rtt": int(rtt), "ports": ports, "me": me == "1"})
                else:
                    block[key] = value


def main(argv):
    lobby_file, what, args = argv[0], argv[1], argv[2:]
    sock = connect(lobby_file)
    if what == "send":
        for line in args:
            sock.sendall(line.encode() + b"\n")
        time.sleep(0.2)
        print(json.dumps({"sent": args}))
        return 0
    if what == "state":
        for st in states(sock, time.time() + 2):
            print(json.dumps(st))
            return 0
        return 1
    if what == "wait":
        field, value = args[0], args[1]
        until = time.time() + (float(args[2]) if len(args) > 2 else 60)
        last = None
        for st in states(sock, until):
            last = st
            got = str(len(st["members"])) if field == "members" else st.get(field)
            if got == value:
                print(json.dumps(st))
                return 0
        print(json.dumps({"timeout": True, "last": last}))
        return 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
