#!/usr/bin/env python3
"""EA RefPack (0x10FB) decoder and LZ compressor for game asset containers.

``encode`` produces a valid stream the game decoder format accepts (hash-chain LZ77,
2/3/4-byte copy tokens, literal runs, stop token); it does not reproduce the original
EA compressor's bytes.
"""

import argparse
import json

MAX_SIZE = (1 << 24) - 1
WINDOW = 1 << 17


def _token_ok(length: int, off: int) -> bool:
    if length >= 5:
        return off <= WINDOW
    if length == 4:
        return off <= 1 << 14
    return length == 3 and off <= 1024


def encode(data: bytes, depth: int = 24, nice: int = 258) -> bytes:
    """Compress ``data``; ``depth`` bounds hash-chain probes per position."""
    n = len(data)
    if n > MAX_SIZE:
        raise ValueError("refpack: input larger than 16 MiB unsupported")
    out = bytearray(b"\x10\xfb" + n.to_bytes(3, "big"))
    head = {}
    prev = [0] * n
    lit_start = 0  # data[lit_start:i] are pending literals

    def flush_literals(upto):
        """Emit literal-run tokens for pending literals, leaving len%4 pending."""
        nonlocal lit_start
        cnt = upto - lit_start
        run = cnt - (cnt & 3)
        while run > 0:
            k = min(run, 112)
            out.append(0xE0 + ((k - 4) >> 2))
            out.extend(data[lit_start:lit_start + k])
            lit_start += k
            run -= k

    def insert(pos):
        if pos + 3 <= n:
            key = data[pos:pos + 3]
            prev[pos] = head.get(key, -1)
            head[key] = pos

    i = 0
    while i < n:
        best_len, best_off = 0, 0
        if i + 3 <= n:
            cand = head.get(data[i:i + 3], -1)
            limit = min(n - i, 1028)
            probes = depth
            while cand >= 0 and probes:
                off = i - cand
                if off > WINDOW:
                    break
                if best_len < limit and data[cand + best_len] == data[i + best_len]:
                    k = 3
                    while k + 16 <= limit and data[cand + k:cand + k + 16] == data[i + k:i + k + 16]:
                        k += 16
                    while k < limit and data[cand + k] == data[i + k]:
                        k += 1
                    if k > best_len and _token_ok(k, off):
                        best_len, best_off = k, off
                        if k >= nice or k >= limit:
                            break
                cand = prev[cand]
                probes -= 1
        if best_len >= 3:
            flush_literals(i)
            lit = i - lit_start
            L, off = best_len, best_off
            if L <= 10 and off <= 1024:
                o = off - 1
                out.append(((o >> 3) & 0x60) | ((L - 3) << 2) | lit)
                out.append(o & 255)
            elif L <= 67 and off <= 1 << 14 and L >= 4:
                o = off - 1
                out.append(0x80 | (L - 4))
                out.append((lit << 6) | (o >> 8))
                out.append(o & 255)
            else:
                o = off - 1
                c = L - 5
                out.append(0xC0 | ((o >> 12) & 0x10) | ((c >> 6) & 12) | lit)
                out.append((o >> 8) & 255)
                out.append(o & 255)
                out.append(c & 255)
            out += data[lit_start:i]
            for j in range(i, i + L):
                insert(j)
            i += L
            lit_start = i
        else:
            insert(i)
            i += 1
    flush_literals(n)
    tail = n - lit_start
    out.append(0xFC | tail)
    out += data[lit_start:n]
    return bytes(out)


def decode(src: bytes) -> bytes:
    if src[:2] != b"\x10\xfb":
        raise ValueError("not a 0x10fb RefPack stream")
    expected = int.from_bytes(src[2:5], "big")
    pos = 5
    out = bytearray()
    while pos < len(src):
        op = src[pos]
        pos += 1
        if op >= 0xfc:
            lit, count, offset = op & 3, 0, 0
            finished = True
        elif op >= 0xe0:
            lit, count, offset = ((op & 31) << 2) + 4, 0, 0
            finished = False
        elif op >= 0xc0:
            if pos + 3 > len(src):
                raise ValueError("truncated four-byte token")
            b1, b2, b3 = src[pos:pos+3]
            pos += 3
            lit = op & 3
            count = ((op & 12) << 6) + b3 + 5
            offset = ((op & 16) << 12) + (b1 << 8) + b2 + 1
            finished = False
        elif op >= 0x80:
            if pos + 2 > len(src):
                raise ValueError("truncated three-byte token")
            b1, b2 = src[pos:pos+2]
            pos += 2
            lit = b1 >> 6
            count = (op & 63) + 4
            offset = ((b1 & 63) << 8) + b2 + 1
            finished = False
        else:
            if pos >= len(src):
                raise ValueError("truncated two-byte token")
            b1 = src[pos]
            pos += 1
            lit = op & 3
            count = ((op & 28) >> 2) + 3
            offset = ((op & 96) << 3) + b1 + 1
            finished = False
        if pos + lit > len(src):
            raise ValueError("truncated literals")
        out.extend(src[pos:pos+lit])
        pos += lit
        if count:
            if offset > len(out):
                raise ValueError(f"invalid backward offset {offset} at {pos}")
            for _ in range(count):
                out.append(out[-offset])
        if len(out) > expected:
            raise ValueError("output exceeds declared size")
        if finished:
            if len(out) != expected:
                raise ValueError(f"size mismatch: got {len(out)}, expected {expected}")
            return bytes(out)
    raise ValueError("missing stream terminator")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("iso")
    p.add_argument("inventory")
    p.add_argument("archive")
    p.add_argument("member")
    p.add_argument("output")
    a = p.parse_args()
    inv = json.load(open(a.inventory))
    parent = next(x for x in inv["files"] if x["path"].lower() == a.archive.lower())
    child = next(x for x in parent["container"]["entries"] if x["name"].lower() == a.member.lower())
    with open(a.iso, "rb") as f:
        f.seek(parent["lba"] * 2048 + child["offset"])
        src = f.read(child["size"])
    data = decode(src) if src[:2] == b"\x10\xfb" else src
    with open(a.output, "wb") as f:
        f.write(data)
    print(f"{len(src)} -> {len(data)} bytes: {a.output}")


if __name__ == "__main__":
    main()
