"""Lobby codes and the router's port opening (tools/restreet_lobby.py), with a pretend router on 127.0.0.1."""
import http.server
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import restreet_lobby as rl  # noqa: E402

DESCRIPTION = """<?xml version="1.0"?><root xmlns="urn:schemas-upnp-org:device-1-0"><device><deviceList><device><deviceList><device>
<serviceList><service><serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType>
<controlURL>/ctl/IPConn</controlURL></service></serviceList></device></deviceList></device></deviceList></device></root>"""


def reply(action, inner=""):
    return (f'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
            f'<u:{action}Response xmlns:u="urn:schemas-upnp-org:service:WANIPConnection:1">{inner}</u:{action}Response>'
            f'</s:Body></s:Envelope>')


FAULT = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><s:Fault><detail>'
         '<UPnPError xmlns="urn:schemas-upnp-org:control-1-0"><errorCode>725</errorCode>'
         '<errorDescription>OnlyPermanentLeasesSupported</errorDescription></UPnPError></detail></s:Fault></s:Body></s:Envelope>')


class PretendRouter(http.server.BaseHTTPRequestHandler):
    calls, mappings, permanent_only = [], set(), False

    def log_message(self, *a):
        pass

    def send(self, code, body):
        self.send_response(code); self.send_header("Content-Type", "text/xml"); self.end_headers(); self.wfile.write(body.encode())

    def do_GET(self):
        self.send(200, DESCRIPTION)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        action = self.headers["SOAPAction"].strip('"').split("#")[1]
        field = lambda k: body.split(f"<{k}>")[1].split(f"</{k}>")[0]
        PretendRouter.calls.append(action)
        if action == "AddPortMapping":
            if PretendRouter.permanent_only and field("NewLeaseDuration") != "0":
                return self.send(500, FAULT)
            PretendRouter.mappings.add((field("NewExternalPort"), field("NewProtocol"), field("NewInternalClient")))
            return self.send(200, reply(action))
        if action == "DeletePortMapping":
            PretendRouter.mappings = {m for m in PretendRouter.mappings if m[:2] != (field("NewExternalPort"), field("NewProtocol"))}
            return self.send(200, reply(action))
        if action == "GetExternalIPAddress":
            return self.send(200, reply(action, "<NewExternalIPAddress>203.0.113.7</NewExternalIPAddress>"))
        self.send(500, FAULT)


class Codes(unittest.TestCase):
    def test_round_trip(self):
        for ip, port in (("203.0.113.7", 47652), ("0.0.0.0", 0), ("255.255.255.255", 65535), ("192.168.1.20", 1)):
            code = rl.encode(ip, port)
            self.assertRegex(code, r"^[0-9A-Z]{4}-[0-9A-Z]{4}-[0-9A-Z]{4}$")
            self.assertEqual(rl.decode(code), (ip, port))

    def test_read_loosely(self):
        code = rl.encode("198.51.100.4", 47652)
        self.assertEqual(rl.decode(code.lower().replace("-", " ")), ("198.51.100.4", 47652))
        self.assertEqual(rl.decode(code.replace("0", "O").replace("1", "I")), ("198.51.100.4", 47652))

    def test_typos_refused(self):
        code = rl.encode("198.51.100.4", 47652).replace("-", "")
        accepted = 0
        for i in range(len(code)):
            for c in rl.ALPHABET:
                if c != code[i] and rl.decode(code[:i] + c + code[i + 1:]):
                    accepted += 1
        self.assertLess(accepted, 3)  # of 372 one-letter typos; the check byte lets through about 1 in 256
        self.assertIsNone(rl.decode(code[:-1]))

    def test_addresses_are_not_codes(self):
        for text in ("192.168.1.20", "example.org", "myfriend-pc", "[::1]:47652", "localhost:47652"):
            self.assertIsNone(rl.decode(text))

    def test_internet_addresses(self):
        self.assertTrue(rl.reachable_from_internet("8.8.8.8"))
        for ip in ("192.168.1.1", "10.0.0.2", "100.64.3.4", "127.0.0.1"):
            self.assertFalse(rl.reachable_from_internet(ip))


class Router(unittest.TestCase):
    def setUp(self):
        PretendRouter.calls, PretendRouter.mappings, PretendRouter.permanent_only = [], set(), False
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), PretendRouter)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.location = f"http://127.0.0.1:{self.server.server_port}/rootDesc.xml"

    def tearDown(self):
        self.server.shutdown(); self.server.server_close()

    def test_open_and_close(self):
        r = rl.Router(self.location)
        got = r.open(47652, client="192.168.1.20")
        self.assertEqual(got["external_ip"], "203.0.113.7")
        self.assertEqual(PretendRouter.mappings, {("47652", "TCP", "192.168.1.20"), ("47652", "UDP", "192.168.1.20")})
        r.close()
        self.assertEqual(PretendRouter.mappings, set())

    def test_router_that_only_keeps_openings_forever(self):
        PretendRouter.permanent_only = True
        r = rl.Router(self.location)
        r.open(47652, client="192.168.1.20")
        self.assertEqual(len(PretendRouter.mappings), 2)
        r.close()

    def test_not_http_refused(self):
        with self.assertRaises(rl.RouterError):
            rl.Router("file:///etc/passwd")


if __name__ == "__main__":
    unittest.main()
