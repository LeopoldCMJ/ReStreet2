#!/usr/bin/env python3
"""Add pictures to the game's SHPS texture files as plain 8-bit images (the game's own use a lossy block format)."""
from __future__ import annotations

import struct

TEXT = b"EAGL240 metal bin attachment for runtime texture management"


def swizzle(i: int) -> int:
    """Where a colour is stored in a 256-colour palette."""
    return (i & ~0x18) | (i & 8) << 1 | (i & 16) >> 1


def indexed(image, size: tuple[int, int], resample) -> tuple[bytes, bytes]:
    """(pixels, stored palette) of the picture in at most 256 colours; alpha 0x80 is opaque."""
    from PIL import Image
    small = image.convert("RGBA")
    if small.size != size:
        small = small.resize(size, resample)
    small = small.quantize(256, Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
    colours = (small.getpalette("RGBA") or []) + [0] * 1024
    table = bytearray(1024)
    for c in range(256):
        r, g, b, a = colours[4 * c:4 * c + 4]
        table[4 * swizzle(c):4 * swizzle(c) + 4] = bytes((r, g, b, (a + 1) // 2))
    return small.tobytes(), bytes(table)


def chunk(name: str, image) -> bytes:
    """One picture with its palette, attachment and name; sides must be multiples of 16 pixels in all."""
    from PIL import Image
    w, h = image.size
    if w * h % 16:
        raise ValueError(f"{name}: {w}x{h} is not a texture size")
    pixels, palette = indexed(image, image.size, Image.BICUBIC)
    out = struct.pack("<IHH", 2 | (16 + w * h) << 8, w, h) + bytes(8) + pixels
    out += struct.pack("<I4H", 0x21 | 1040 << 8, 256, 1, 256, 0) + struct.pack("<I", 0x2000) + palette
    out += struct.pack("<II", 0x69 | 256 << 8, 0x1000F0) + bytes(8) + TEXT.ljust(240, b"\0")
    text = struct.pack("<I", 0x70) + name.encode("ascii") + b"\0"
    return out + text + bytes(-len(text) % 16)


def names(ssh: bytes) -> list[str]:
    """Full picture names (the directory only has four letters)."""
    count, = struct.unpack_from("<I", ssh, 8)
    out = []
    for i in range(count):
        at, name = struct.unpack_from("<I", ssh, 20 + 8 * i)[0], ""
        while True:
            size = int.from_bytes(ssh[at + 1:at + 4], "little")
            if ssh[at] == 0x70:
                name = ssh[at + 4:ssh.index(b"\0", at + 4)].decode("latin-1")
            if not size:
                break
            at += size
        out.append(name)
    return out


def add(ssh: bytes, pictures: dict) -> bytes:
    """Append pictures, updating existing directory entries when a full name matches."""
    if ssh[:4] != b"SHPS":
        raise ValueError("not an SHPS file")
    count, = struct.unpack_from("<I", ssh, 8)
    old = [struct.unpack_from("<4sI", ssh, 16 + 8 * i) for i in range(count)]
    first = min((at for _, at in old), default=len(ssh))
    existing = {name: i for i, name in enumerate(names(ssh)) if name in pictures}
    end = 16 + 8 * (count + len(pictures) - len(existing))
    start = (end + 8 + 15) // 16 * 16
    body = bytearray(ssh[first:])
    entries = [(tag, at - first) for tag, at in old]
    for name, image in pictures.items():
        body += bytes(-len(body) % 16)
        if name in existing:
            i = existing[name]
            entries[i] = (old[i][0], len(body))
        else:
            entries.append((name.encode("ascii")[:4].ljust(4, b"\0"), len(body)))
        body += chunk(name, image)
    head = b"SHPS" + struct.pack("<II", start + len(body), len(entries)) + ssh[12:16]
    head += b"".join(tag + struct.pack("<I", start + at) for tag, at in entries) + b"Buy ERTS"
    return head + bytes(start - len(head)) + bytes(body)


def build(pictures: dict) -> bytes:
    """A new file of the pictures (name -> PIL image)."""
    empty = b"SHPS" + struct.pack("<II", 16, 0) + b"G359"
    return add(empty, pictures)
