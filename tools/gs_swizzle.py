"""The GS's memory layout for 32-bit and 4-bit pictures, as engine/runtime/src/gs/gs.cpp lays it out (build_tables, page_address).

Used to read images stored on the disc in GS memory order: an SSH image with the swizzle flag (0x2000) and 4 bits per texel holds the
bytes the game uploads as a 32-bit picture (upload_rect) and then reads as a 4-bit texture of w x h (128 x 128 4-bit texels fill the
same 8 KB page as 64 x 32 32-bit pixels).
"""
import numpy as np

K_BLOCK32 = [[0, 1, 4, 5, 16, 17, 20, 21], [2, 3, 6, 7, 18, 19, 22, 23], [8, 9, 12, 13, 24, 25, 28, 29], [10, 11, 14, 15, 26, 27, 30, 31]]
K_COLUMN32 = [[0, 1, 4, 5, 8, 9, 12, 13], [2, 3, 6, 7, 10, 11, 14, 15]]
K_BLOCK16 = [[0, 2, 8, 10], [1, 3, 9, 11], [4, 6, 12, 14], [5, 7, 13, 15], [16, 18, 24, 26], [17, 19, 25, 27], [20, 22, 28, 30], [21, 23, 29, 31]]
K_COLUMN_WORD = [[[0, 1, 4, 5, 8, 9, 12, 13], [2, 3, 6, 7, 10, 11, 14, 15]], [[8, 9, 12, 13, 0, 1, 4, 5], [10, 11, 14, 15, 2, 3, 6, 7]]]


def _tables():
    off32 = np.zeros((32, 64), np.int64)  # byte offset of a 32-bit pixel in its page
    for y in range(32):
        for x in range(64):
            off32[y, x] = K_BLOCK32[y // 8][x // 8] * 256 + ((y & 7) // 2) * 64 + K_COLUMN32[y & 1][x & 7] * 4
    off4 = np.zeros((128, 128), np.int64)  # nibble offset of a 4-bit texel in its page
    for y in range(128):
        for x in range(128):
            block = K_BLOCK16[(y // 16) & 7][(x // 32) & 3]
            wx, wy = x % 32, y % 16
            column = wy // 4
            wy %= 4
            nibble = ((wx & 0x18) + ((wy & 2) << 1)) // 4
            table = ((wy & 2) >> 1) ^ (column & 1)
            off4[y, x] = (column * 64 + block * 256 + K_COLUMN_WORD[table][wy & 1][wx & 7] * 4) * 2 + nibble
    return off32, off4


OFF32, OFF4 = _tables()


def _page(bw, x, y, pw, ph):
    per_row = max(1, bw * 64 // pw)
    return ((x // pw) + (y // ph) * per_row) * 8192


def write32(mem, bw, w, h, words):
    """Writes a w x h picture of 32-bit pixels (row-major little-endian bytes) at block 0 with buffer width bw (64-pixel units)."""
    src = np.frombuffer(words, np.uint8).reshape(h, w, 4)
    ys, xs = np.mgrid[0:h, 0:w]
    addr = _page(bw, xs, ys, 64, 32) + OFF32[ys & 31, xs & 63]
    for k in range(4):
        mem[addr + k] = src[:, :, k]


def read4(mem, bw, w, h):
    """The w x h 4-bit texels at block 0 with buffer width bw, packed two to a byte (even x in the low nibble), row-major."""
    ys, xs = np.mgrid[0:h, 0:w]
    n = OFF4[ys & 127, xs & 127]
    b = mem[_page(bw, xs, ys, 128, 128) + n // 2]
    v = np.where(n & 1, b >> 4, b & 15).astype(np.uint8)
    return (v[:, 0::2] | (v[:, 1::2] << 4)).tobytes()


def upload_rect(w, h):
    """The 32-bit picture (width, height) the game uploads for a 4-bit texture of w x h: from a whole page on, w/2 x h/4; below, the
    rectangle at the page's origin that covers the same 256-byte blocks as the texture (64 x 64 4-bit texels are blocks 0 to 7, which
    are 32 x 16 32-bit pixels, not 32 x 16 at another place)."""
    if w >= 128 and h >= 128:
        return w // 2, h // 4
    if w > 128 or h > 128:
        raise ValueError(f"a {w} x {h} 4-bit texture spans pages one way only: no single 32-bit rectangle")
    need = {K_BLOCK16[by][bx] for by in range((h + 15) // 16) for bx in range((w + 31) // 32)}
    for bh in range(1, 5):
        for bw in range(1, 9):
            if {K_BLOCK32[y][x] for y in range(bh) for x in range(bw)} == need:
                return bw * 8, bh * 8
    raise ValueError(f"no 32-bit rectangle covers the blocks of a {w} x {h} 4-bit texture")


def unswizzle4(stored, w, h):
    """The texels of a 4-bit image stored in GS order (the 32-bit picture of upload_rect), in the order a 4-bit read gives them."""
    if w % 32 or h % 16:
        raise ValueError("4-bit swizzle needs whole 32 x 16 blocks")
    cw, ch = upload_rect(w, h)
    if len(stored) < cw * ch * 4:
        raise ValueError("4-bit swizzled image is short")
    bw32 = max(1, (cw + 63) // 64)
    pages = bw32 * max(1, (ch + 31) // 32) + 1
    mem = np.zeros(pages * 8192, np.uint8)
    write32(mem, bw32, cw, ch, stored[:cw * ch * 4])
    return read4(mem, 2 * bw32, w, h)
