#!/usr/bin/env python3
"""Lobby codes without a server (docs/online.md).

A code is the host's address written short: IPv4 address, port and a check byte, in 12 letters and digits (Crockford base32,
e.g. "7Q4M-K2XA-9B0C"). Mistyped codes are refused instead of joining a stranger. The host's computer asks its router (UPnP) to
open the port and to say the internet address; when the router does not answer, the code works on the local network only, or with
an address given by hand (--public-ip).

  encode(ip, port) -> code          decode(code) -> (ip, port) or None
  Router(...).open(port) -> {"external_ip", "local_ip"}; .close()
"""
from __future__ import annotations

import hashlib
import ipaddress
import socket
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford: no I, L, O, U
_READ = {c: i for i, c in enumerate(ALPHABET)}
_READ.update({"O": 0, "I": 1, "L": 1})
CODE_LETTERS = 12


def _check(payload: bytes) -> int:
    return hashlib.sha256(b"restreet-lobby" + payload).digest()[0]


def encode(ip: str, port: int) -> str:
    raw = ipaddress.IPv4Address(ip).packed + int(port).to_bytes(2, "big")
    n = int.from_bytes(raw + bytes([_check(raw)]), "big") << 4  # 56 bits in 60
    s = "".join(ALPHABET[(n >> (5 * (CODE_LETTERS - 1 - i))) & 31] for i in range(CODE_LETTERS))
    return f"{s[0:4]}-{s[4:8]}-{s[8:12]}"


def decode(code: str) -> tuple[str, int] | None:
    s = "".join(ch for ch in code.upper() if ch not in "- ")
    if len(s) != CODE_LETTERS or any(ch not in _READ for ch in s):
        return None
    n = 0
    for ch in s:
        n = n << 5 | _READ[ch]
    if n & 15:
        return None
    raw = (n >> 4).to_bytes(7, "big")
    if _check(raw[:6]) != raw[6]:
        return None
    return str(ipaddress.IPv4Address(raw[:4])), int.from_bytes(raw[4:6], "big")


def reachable_from_internet(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    return a.is_global and a not in ipaddress.ip_network("100.64.0.0/10")  # 100.64/10: the provider shares the address (CGNAT)


def local_ip(toward: str = "192.0.2.1") -> str:
    """This computer's address on the network that leads to `toward` (no packet is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((toward, 9))
            return s.getsockname()[0]
    except OSError:  # no network
        return "127.0.0.1"


# --- UPnP: ask the router to open a port --------------------------------------------------------------------------------------------

SERVICES = ("urn:schemas-upnp-org:service:WANIPConnection:2", "urn:schemas-upnp-org:service:WANIPConnection:1",
            "urn:schemas-upnp-org:service:WANPPPConnection:1")
LEASE_S = 4 * 3600  # the router forgets the opening by itself after this, if the game ends without closing it
MAX_BODY = 256 << 10


class RouterError(Exception):
    pass


def discover(timeout: float = 2.0) -> list[str]:
    """Description URLs of the routers on the local network that answer UPnP."""
    found = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        for st in ("urn:schemas-upnp-org:device:InternetGatewayDevice:1", *SERVICES):
            msg = (f"M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 1\r\nST: {st}\r\n\r\n")
            s.sendto(msg.encode(), ("239.255.255.250", 1900))
        try:
            while True:
                data, _ = s.recvfrom(4096)
                for line in data.decode("latin-1").split("\r\n"):
                    k, _, v = line.partition(":")
                    if k.strip().lower() == "location" and v.strip() not in found:
                        found.append(v.strip())
        except (socket.timeout, OSError):
            pass
    return found


def _get(url: str, timeout: float, data: bytes | None = None, headers: dict | None = None) -> bytes:
    if urllib.parse.urlparse(url).scheme != "http":
        raise RouterError(f"not a router address: {url}")
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(MAX_BODY)
    except urllib.error.HTTPError as e:
        return e.read(MAX_BODY)  # SOAP faults come back as HTTP 500 with a body
    except OSError as e:
        raise RouterError(str(e)) from None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


class Router:
    def __init__(self, location: str, timeout: float = 3.0):
        self.location, self.timeout = location, timeout
        root = ET.fromstring(_get(location, timeout))
        base = next((e.text for e in root.iter() if _local(e.tag) == "URLBase" and e.text), location)
        self.control = self.service = None
        for svc in (e for e in root.iter() if _local(e.tag) == "service"):
            fields = {_local(c.tag): (c.text or "").strip() for c in svc}
            if fields.get("serviceType") in SERVICES:
                self.service, self.control = fields["serviceType"], urllib.parse.urljoin(base, fields.get("controlURL", ""))
                break
        if not self.control:
            raise RouterError("the router does not offer port openings")
        self.opened: list[tuple[int, str]] = []

    def _soap(self, action: str, **args) -> dict:
        body = "".join(f"<{k}>{v}</{k}>" for k, v in args.items())
        envelope = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                    's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
                    f'<u:{action} xmlns:u="{self.service}">{body}</u:{action}></s:Body></s:Envelope>')
        reply = _get(self.control, self.timeout, envelope.encode(),
                     {"Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{self.service}#{action}"'})
        try:
            root = ET.fromstring(reply)
        except ET.ParseError:
            raise RouterError(f"{action}: unreadable answer") from None
        values = {_local(e.tag): (e.text or "").strip() for e in root.iter()}
        if "errorCode" in values or "Fault" in values:
            raise RouterError(f"{action}: error {values.get('errorCode', '?')} {values.get('errorDescription', '')}".strip())
        return values

    def external_ip(self) -> str:
        return self._soap("GetExternalIPAddress").get("NewExternalIPAddress", "")

    def open(self, port: int, client: str | None = None) -> dict:
        client = client or local_ip(urllib.parse.urlparse(self.control).hostname or "192.0.2.1")
        for proto in ("TCP", "UDP"):
            args = dict(NewRemoteHost="", NewExternalPort=port, NewProtocol=proto, NewInternalPort=port, NewInternalClient=client,
                        NewEnabled=1, NewPortMappingDescription="ReStreet 2 online", NewLeaseDuration=LEASE_S)
            try:
                self._soap("AddPortMapping", **args)
            except RouterError as e:
                if "725" not in str(e):  # OnlyPermanentLeasesSupported
                    raise
                self._soap("AddPortMapping", **dict(args, NewLeaseDuration=0))
            self.opened.append((port, proto))
        return {"external_ip": self.external_ip(), "local_ip": client}

    def close(self) -> None:
        for port, proto in self.opened:
            try:
                self._soap("DeletePortMapping", NewRemoteHost="", NewExternalPort=port, NewProtocol=proto)
            except RouterError:
                pass
        self.opened = []


def open_port(port: int, say=print, timeout: float = 2.0) -> tuple[Router | None, str | None]:
    """Asks the routers on the network to open `port`; returns the router (to close it later) and the internet address."""
    for location in discover(timeout):
        try:
            router = Router(location)
            got = router.open(port)
            return router, got["external_ip"] or None
        except (RouterError, ET.ParseError) as e:
            say(f"router at {urllib.parse.urlparse(location).hostname}: {e}")
    return None, None
