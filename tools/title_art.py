#!/usr/bin/env python3
"""The game's logo says "RE Street 2" instead of "FIFA Street 2" (rebrand_ssh, used by tools/apt/make_fe_override_layer.py --title-art).

Only the word on the red banner changes. The old letters are recoloured with the banner's own red and the new ones with the old letters' own white,
pixel by pixel keeping the light and dark of the wall or spray under them, so grain, bricks and colours stay the game's. The player's own disc is the
source; nothing of it is stored here.
"""
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

# key: (x, y of the first letter's bottom left corner, letter height, rise per pixel, width of the old word) in 2x pixels
LOGOS = {"784497d6cfd41bca": (137.4, 97.7, 39.0, -0.1754, 203.0),   # main menu
         "eeb5b4253b1628ba": (315.8, 192.3, 40.5, -0.1805, 206.6),   # loading
         "33c6c2f8f6c1acf3": (323.3, 375.9, 71.5, -0.1767, 374.0),   # title 4:3
         "107ea9e616753212": (533.5, 376.5, 72.0, -0.1767, 376.0)}   # title wide
R = [[(0, 1), (0, 0), (.66, 0), (.82, .03), (.93, .11), (.98, .22), (.98, .38), (.94, .48), (.86, .56), (.77, .61), (1.0, 1), (.62, 1), (.42, .67), (.37, .67), (.37, 1)],
     [(.37, .25), (.58, .25), (.625, .29), (.625, .38), (.58, .43), (.37, .43)]]
E_ = [[(0, 1), (0, 0), (1, 0), (1, .27), (.40, .27), (.40, .38), (.94, .38), (.94, .61), (.40, .61), (.40, .72), (1, .72), (1, 1)]]
GLYPHS = ((R, 0.0, 0.43), (E_, 0.47, 0.40))  # shape, left edge and width in parts of the old word's width


def mask(size, x0, y0, h, rise, width):
    """Coverage of the new letters."""
    n = 4
    im = Image.new("L", (size[0] * n, size[1] * n), 0)
    d = ImageDraw.Draw(im)
    for shape, left, w in GLYPHS:
        for k, poly in enumerate(shape):
            pts = []
            for u, v in poly:
                x = (left + u * w) * width
                pts.append(((x0 + x) * n, (y0 + rise * x - h * (1 - v)) * n))
            d.polygon(pts, fill=255 if k == 0 else 0)
    return np.asarray(im.resize(size, Image.LANCZOS).filter(ImageFilter.GaussianBlur(h / 80)), float) / 255


def soft(f, r):
    """Gaussian blur of a plane or of colour planes; a plane comes back with one channel."""
    f = f if f.ndim == 3 else f[..., None]
    n = max(1, int(r * 2.5)); k = np.exp(-.5 * (np.arange(-n, n + 1) / r) ** 2); k /= k.sum()
    for axis in (0, 1):
        pad = [(0, 0)] * 3; pad[axis] = (n, n)
        g = np.pad(f, pad, mode="edge")
        f = sum(w * np.take(g, range(i, i + f.shape[axis]), axis) for i, w in enumerate(k))
    return f


def rebrand(im, anchor, seed=2):
    x0, y0, h, rise, width = anchor
    a = np.asarray(im.convert("RGBA"), float).copy()
    rgb = a[..., :3]
    yy, xx = np.mgrid[0:a.shape[0], 0:a.shape[1]]
    u = xx - x0
    v = 1 - (y0 + rise * u - yy) / h
    zone = (u > -5) & (u < width + 5) & (v > -.10) & (v < 1.09) & (a[..., 3] > 60)
    lum = rgb @ np.array([.3, .59, .11]) + 1
    ratio = rgb[..., 1] / (rgb[..., 0] + 1)
    white = np.clip((ratio - .38) / .37, 0, 1) * zone
    core = zone & (v > 0) & (v < 1)
    red_px, white_px = core & (white < .05) & (rgb[..., 0] > 90), core & (white > .95)
    red, pale = np.median(rgb[red_px], 0), np.median(rgb[white_px], 0)
    pale = np.percentile(rgb[white_px], 72, axis=0)
    plaster = np.roll(lum / np.maximum(soft(lum, h * .4)[..., 0], 1), (round(h * 1.75), 0), (0, 1))  # the wall's own detail, for the new letters
    wall = float(a[..., 3].min()) > 100
    red_lum, pale_lum = np.median(lum[red_px]), np.median(lum[white_px])
    # what is under the old word: the banner's red around it, with the letters' own light and dark
    clean = (zone & (white < .04) & (rgb[..., 0] > 80)).astype(float)
    field = (soft(rgb * clean[..., None], h * .35) + red * 1e-3) / (soft(clean, h * .35) + 1e-3)
    solid = (white > .9).astype(float)
    local = (soft(lum * solid, h * .12) + pale_lum * 1e-3) / (soft(solid, h * .12) + 1e-3)
    grain = np.clip(lum / local[..., 0], .7, 1.2)
    under = np.clip(field * (1 + (grain - 1)[..., None] * .8), 0, 255)
    grow = np.asarray(Image.fromarray((white * 255).astype("uint8")).filter(ImageFilter.MaxFilter(2 * max(1, round(h / 26)) + 1)), float) / 255
    shrink = np.asarray(Image.fromarray((white * 255).astype("uint8")).filter(ImageFilter.MinFilter(2 * max(1, round(h / 30)) + 1)), float) / 255
    edge = np.clip(soft((grow - shrink).clip(0, 1) * zone, h / 40)[..., 0] * 1.6, 0, 1)  # the old outline: only the red around, no light and dark
    speck = np.random.default_rng(seed + 1).normal(1, .05, lum.shape)[..., None]
    under = under * (1 - edge[..., None]) + np.clip(field * speck, 0, 255) * edge[..., None]
    wide = np.maximum(white, edge)
    rgb[:] = rgb * (1 - wide[..., None]) + under * wide[..., None]
    # the banner's right end wears off as it does further right
    s = np.clip((u / width - .86) / .16, 0, 1) * zone * (v > -.06) * (v < .98)
    dx = round(.17 * width)
    far = np.roll(a, (-round(rise * dx), -dx), (0, 1))
    pick = soft((np.random.default_rng(seed + 2).random(s.shape) < s).astype(float), h / 60)[..., 0] * (s > 0)
    pick = np.clip(pick * 1.5, 0, 1)[..., None]
    a[:] = a * (1 - pick) + far * pick
    lum = rgb @ np.array([.3, .59, .11]) + 1
    m = mask(im.size, x0, y0, h, rise, width)
    # worn paint: specks, more towards the upper right, as on the old last letter
    rng = np.random.default_rng(seed)
    noise = Image.fromarray((rng.random((a.shape[0] // 2, a.shape[1] // 2)) * 255).astype("uint8")).resize(im.size, Image.BICUBIC)
    worn = np.clip((np.asarray(noise, float) / 255 - (.93 - .25 * np.clip(u / width / .72, 0, 1) * np.clip(1 - v, 0, 1))) * 4, 0, .6)
    m = m * (1 - worn)
    over = np.clip(pale[None, None] * 1.04 * np.clip(lum / np.maximum(soft(lum, h * .8)[..., 0], 1), .78, 1.12)[..., None] * (np.clip(plaster, .68, 1.14)[..., None] if wall else 1), 0, 255)
    rgb[:] = rgb * (1 - m[..., None]) + over * m[..., None]
    a[..., 3] = np.maximum(a[..., 3], m * 255)
    return Image.fromarray(a.round().clip(0, 255).astype("uint8"), "RGBA")


# the same pictures in the game's own menu files: where they are in FE.VIV
ART = {"f_MAIN_i_0100": "784497d6cfd41bca", "f_LOADING_i_0001": "eeb5b4253b1628ba", "f_bg_press": "33c6c2f8f6c1acf3", "f_bg_press_w": "107ea9e616753212"}


def rebrand_ssh(blob, stem):
    """A menu package's .ssh with the new word, in the picture's own 256 colours; only the pixels of the word change."""
    import ssh_decode
    from texture_catalog import combined_key, base_keys, rgba
    key = ART[stem]
    for e in ssh_decode.images(blob):
        if e["code"] != 2 or e["width"] < 256: continue
        indices, palette = ssh_decode.indexed8(blob, e)[2:]
        base = int(base_keys(np.frombuffer(bytes(indices), np.uint8).reshape(1, -1))[0])
        if f"{combined_key(base, palette):016x}" != key: continue
        at = blob.find(bytes(indices))
        if at < 0: raise ValueError(f"{stem}: the picture is not stored row by row")
        w, h = e["width"], e["height"]
        raw = rgba(dict(w=w, h=h, indices=bytes(indices), palette=palette, code=2)).astype(int)
        old = raw.copy(); old[..., 3] = np.minimum(old[..., 3] * 2, 255)
        big = Image.fromarray(old.astype("uint8"), "RGBA").resize((w * 2, h * 2), Image.LANCZOS)
        new = np.asarray(rebrand(big, LOGOS[key]).resize((w, h), Image.BOX), int)
        ref = np.asarray(big.resize((w, h), Image.BOX), int)
        changed = np.abs(new - ref).max(-1) > 6
        colours = rgba(dict(w=16, h=16, indices=bytes(range(256)), palette=palette, code=2)).astype(int).reshape(256, 4)
        colours[:, 3] = np.minimum(colours[:, 3] * 2, 255)
        out = np.frombuffer(bytes(indices), np.uint8).reshape(h, w).copy()
        want = new[changed]
        out[changed] = [int(np.argmin(((colours - c) ** 2 * [2, 4, 1, 3]).sum(1))) for c in want]
        return blob[:at] + out.tobytes() + blob[at + w * h:]
    raise ValueError(f"{stem}: the logo is not where it is expected")
