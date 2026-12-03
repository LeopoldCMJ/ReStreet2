#!/usr/bin/env python3
"""Decode observed PAL8 and GST422 images in FIFA Street 2 SHPS packages."""

import argparse
import json

from refpack import decode as refpack_decode


def images(blob):
    if blob[:4] != b"SHPS":
        raise ValueError("expected SHPS")
    declared = int.from_bytes(blob[4:8], "little")
    if declared > len(blob):
        raise ValueError("truncated SHPS")
    count = int.from_bytes(blob[8:12], "little")
    if count > 10000 or 16 + count * 8 > declared:
        raise ValueError("invalid image directory")
    result = []
    for i in range(count):
        pos = 16 + i * 8
        name = blob[pos:pos + 4].decode("ascii", "replace").rstrip()
        offset = int.from_bytes(blob[pos + 4:pos + 8], "little")
        if offset + 16 > declared:
            raise ValueError(f"image {name} is out of bounds")
        code = blob[offset]
        section_size = int.from_bytes(blob[offset + 1:offset + 4], "little")
        if section_size < 16 or offset + section_size > declared:
            raise ValueError(f"image {name} has an invalid section length")
        width = int.from_bytes(blob[offset + 4:offset + 6], "little")
        height = int.from_bytes(blob[offset + 6:offset + 8], "little")
        flags = int.from_bytes(blob[offset + 12:offset + 16], "little")
        result.append(dict(index=i, name=name, offset=offset, code=code,
                           section_size=section_size, width=width, height=height, flags=flags))
    return result


def _gst422_indices(stored, width, height, swizzled):
    """Expand a 4x2 base index and two-bit detail for each output texel."""
    if width % 16 or height % 16 or width < 16 or height < 16:
        raise ValueError("GST422 requires 16-pixel aligned dimensions")
    base_width = width // 4
    base_size = base_width * (height // 2)
    detail_size = width * height // 4
    detail_start = (base_size + 15) & ~15
    if len(stored) != detail_start + detail_size:
        raise ValueError("GST422 base/detail section has an unexpected size")
    base = stored[:base_size]
    detail = stored[detail_start:]

    def gs_halfword_address(x, y):
        """Return the GS byte/halfword tile coordinates for a texel."""
        coarse_x = ((x & ~15) >> 1) + ((x & 7) ^ ((y & 2) << 1) ^ (y & 4))
        coarse_y = ((y & ~3) >> 1) + (y & 1)
        lane = ((x & 8) >> 2) + ((y & 2) >> 1)
        return coarse_x, coarse_y, lane

    def base_offset(bx, by):
        px, py, lane = gs_halfword_address(bx * 4, by * 2)
        return (4 * ((py // 2) * (base_width // 2) + (px // 4)) + lane)

    def detail_bit_offset(x, y):
        px, py, lane0 = gs_halfword_address(x, y)
        qx, qy, lane1 = gs_halfword_address(px, py)
        return 32 * (qy * (width // 4) + qx) + 8 * lane1 + 2 * lane0

    out = bytearray(width * height)
    for y in range(height):
        for x in range(width):
            bx, by = x // 4, y // 2
            base_index = base_offset(bx, by) if swizzled else by * base_width + bx
            if base_index >= len(base):
                raise ValueError("GST422 base tile address is out of bounds")
            bit_index = detail_bit_offset(x, y) if swizzled else 2 * (y * width + x)
            if bit_index // 8 >= len(detail):
                raise ValueError("GST422 detail tile address is out of bounds")
            out[y * width + x] = (base[base_index] + ((detail[bit_index // 8] >> (bit_index & 7)) & 3)) & 255
    return out


def indexed8(blob, entry):
    """Return width, height, palette indices and stored palette bytes of a PAL8 (2) or GST422 (0x0e) image."""
    if entry["code"] not in (2, 0x0e):
        raise ValueError(f"unsupported SHPS image code {entry['code']:#x}")
    w, h = entry["width"], entry["height"]
    offset, section_size = entry["offset"], entry["section_size"]
    stored = blob[offset + 16:offset + section_size]
    if entry["code"] == 0x0e:
        indices = _gst422_indices(stored, w, h, bool(entry["flags"] & 0x2000))
    else:
        if section_size != 16 + w * h:
            raise ValueError("indexed image has an unexpected pixel section size")
        indices = bytearray(stored)
    if entry["code"] == 2 and entry["flags"] & 0x2000:
        if w < 16 or h < 16 or w % 16 or h % 16:
            raise ValueError("PS2 indexed-8 swizzle requires 16-pixel aligned dimensions")
        for y in range(h):
            for x in range(w):
                # GS 8-bit texels are arranged in 16x16 blocks with interleaved rows.
                tile = (y // 16 * 16 * w) + (x // 16 * 32)
                row = ((((y // 4) * 2) + (y & 1)) & 7) * (w * 2)
                column = ((x + (((y + 2) // 4) & 1) * 4) & 7) * 4
                lane = ((y // 2) & 1) + ((x // 4) & 2)
                indices[y * w + x] = stored[tile + row + column + lane]
    palpos = offset + section_size
    if palpos + 16 > len(blob) or blob[palpos] != 0x21:
        raise ValueError("missing palette section")
    pal_size = int.from_bytes(blob[palpos + 1:palpos + 4], "little")
    if not 20 <= pal_size <= 1040 or (pal_size - 16) % 4 or palpos + pal_size > len(blob):
        raise ValueError("unexpected palette section size")
    return w, h, indices, blob[palpos + 16:palpos + pal_size]


def decode_indexed8(blob, entry, *, swizzle_palette=True, double_alpha=True):
    """Return RGBA pixels for observed SHPS PAL8 (2) and GST422 (0x0e)."""
    w, h, indices, palette = indexed8(blob, entry)
    out = bytearray(w * h * 4)
    for pixel, raw_index in enumerate(indices):
        # PS2 CLUT groups 8..15 and 16..23 are exchanged in each 32-entry block.
        index = raw_index ^ 24 if swizzle_palette and (raw_index & 24) in (8, 16) else raw_index
        if index >= len(palette) // 4:
            raise ValueError("pixel index exceeds palette size")
        r, g, b, a = palette[4 * index:4 * index + 4]
        if double_alpha:
            a = min(a * 2, 255)
        out[4 * pixel:4 * pixel + 4] = bytes((r, g, b, a))
    return w, h, bytes(out)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("iso", help="source ISO")
    p.add_argument("inventory", help="JSON from iso_assets.py")
    p.add_argument("path", help="ISO path to SSH or BIG archive")
    p.add_argument("--member", help="SSH member inside BIG archive")
    p.add_argument("--image", type=int, default=0)
    p.add_argument("--output", help="PNG output; omit to list images")
    p.add_argument("--raw-palette", action="store_true", help="disable PS2 CLUT swap")
    p.add_argument("--raw-alpha", action="store_true", help="leave palette alpha at stored value")
    a = p.parse_args()
    inv = json.load(open(a.inventory))
    item = next(x for x in inv["files"] if x["path"].lower() == a.path.lower())
    with open(a.iso, "rb") as f:
        base = item["lba"] * 2048
        length = item["size"]
        if a.member:
            member = next(x for x in item["container"]["entries"] if x["name"].lower() == a.member.lower())
            base += member["offset"]
            length = member["size"]
        f.seek(base)
        blob = f.read(length)
    if blob[:2] == b"\x10\xfb":
        blob = refpack_decode(blob)
    directory = images(blob)
    if a.output is None:
        for x in directory:
            print(f"{x['index']:3} {x['name']:8} code={x['code']:#04x} {x['width']}x{x['height']} offset={x['offset']} section={x['section_size']} flags={x['flags']:#x}")
        return
    if not 0 <= a.image < len(directory):
        raise SystemExit("image index out of range")
    width, height, rgba = decode_indexed8(blob, directory[a.image],
                                         swizzle_palette=not a.raw_palette,
                                         double_alpha=not a.raw_alpha)
    from PIL import Image
    Image.frombytes("RGBA", (width, height), rgba).save(a.output)
    print(f"wrote {a.output}: {width}x{height}, image {directory[a.image]['name']}")


if __name__ == "__main__":
    main()
