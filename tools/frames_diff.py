#!/usr/bin/env python3
"""Compare two frame directories (frame_NNNNN.ppm/png) by exact bytes; one JSON line out.

Exit 0 iff all common frames in [--from, --to] are identical and overlap >= --min-common.
--crop X,Y,W,H compares only that region of binary PPM (P6) frames.
--expect-diff inverts the verdict (negative control: must differ somewhere).
"""
import argparse, hashlib, json, re, sys
from pathlib import Path


def index(d):
    out = {}
    for p in Path(d).glob("frame_*"):
        m = re.search(r"(\d+)", p.name)
        if m:
            out[int(m.group(1))] = p
    return out


def ppm_crop(data, crop):
    # P6 header: magic, width, height, maxval, then raw RGB.
    parts, pos = [], 0
    while len(parts) < 4:
        while data[pos:pos + 1].isspace():
            pos += 1
        if data[pos:pos + 1] == b"#":
            pos = data.index(b"\n", pos) + 1
            continue
        end = pos
        while not data[end:end + 1].isspace():
            end += 1
        parts.append(data[pos:end]); pos = end
    if parts[0] != b"P6":
        raise ValueError("crop needs binary PPM (P6)")
    w = int(parts[1]); pos += 1
    x, y, cw, ch = crop
    rows = [data[pos + ((y + r) * w + x) * 3: pos + ((y + r) * w + x + cw) * 3] for r in range(ch)]
    return b"".join(rows)


def digest(p, crop):
    b = p.read_bytes()
    return hashlib.sha256(ppm_crop(b, crop) if crop else b).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("a"); ap.add_argument("b")
    ap.add_argument("--from", dest="lo", type=int, default=0)
    ap.add_argument("--to", dest="hi", type=int, default=1 << 30)
    ap.add_argument("--min-common", type=int, default=1)
    ap.add_argument("--crop", type=lambda s: tuple(int(v) for v in s.split(",")))
    ap.add_argument("--expect-diff", action="store_true")
    a = ap.parse_args(argv)
    A, B = index(a.a), index(a.b)
    common = sorted(f for f in set(A) & set(B) if a.lo <= f <= a.hi)
    diff = [f for f in common if digest(A[f], a.crop) != digest(B[f], a.crop)]
    same = len(common) >= a.min_common and not diff
    ok = (len(common) >= a.min_common and bool(diff)) if a.expect_diff else same
    print(json.dumps({"ok": ok, "common": len(common), "range": common[:1] + common[-1:],
                      "first_diff": diff[0] if diff else None, "n_diff": len(diff),
                      "only_a": len(set(A) - set(B)), "only_b": len(set(B) - set(A))}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
