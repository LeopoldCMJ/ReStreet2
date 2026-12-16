"""Semantic versions (semver.org 2.0) and the ranges mods and runtimes require. The launcher has the same rules in Rust
(launcher/src-tauri/src/semver.rs); tests/data/semver_vectors.json keeps both deciding alike.

  parse("1.2.3-beta.1+abc")        strict: MAJOR.MINOR.PATCH[-pre][+build], no leading zeros, no "v"
  compare("1.0.0-rc.1", "1.0.0")   -1, 0 or 1; build metadata is ignored
  satisfies("0.2.1", ">=0.1.0 <0.3.0")   comparators (>=, >, <=, <, =, or a bare version) all hold; "*" is any version
  legacy("0.1")                    the lenient reading of older mod versions and tags ("v1.2", "1"), or None

A pre-release satisfies a comparator range only when one of its comparators names a pre-release of the same MAJOR.MINOR.PATCH
(as npm does): ">=0.1.0 <0.2.0" does not take 0.2.0-beta.1, whose breaking changes it never promised to accept.
"""
import re
from typing import NamedTuple

_ID = r"(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
STRICT = re.compile(rf"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-({_ID}(?:\.{_ID})*))?(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?", re.ASCII)
LEGACY = re.compile(r"[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?", re.ASCII)
OPS = (">=", "<=", ">", "<", "=")


class Version(NamedTuple):
    major: int
    minor: int
    patch: int
    pre: tuple = ()
    build: tuple = ()

    def __str__(self):
        return f"{self.major}.{self.minor}.{self.patch}" + (f"-{'.'.join(self.pre)}" if self.pre else "") + (f"+{'.'.join(self.build)}" if self.build else "")


MAX = 2**64 - 1  # the launcher reads numbers as u64


def _make(m):
    if any(int(n or 0) > MAX for n in m.group(1, 2, 3)): return None
    return Version(int(m[1]), int(m[2] or 0), int(m[3] or 0), tuple(m[4].split(".")) if m[4] else (), tuple(m[5].split(".")) if m[5] else ())


def parse(text):
    """A Version, or ValueError."""
    m = STRICT.fullmatch(text) if isinstance(text, str) else None
    v = _make(m) if m else None
    if not v: raise ValueError(f"{text!r} is not a version like 1.2.3")
    return v


def valid(text):
    try: return bool(parse(text))
    except ValueError: return False


def legacy(text):
    """Older versions ("0.1", "1", "v1.2.3"): a Version with the missing numbers 0, or None. Strict versions read the same."""
    m = LEGACY.fullmatch(text.strip()) if isinstance(text, str) else None
    return _make(m) if m else None


def _pre_key(ident):
    return (0, int(ident), "") if ident.isdigit() else (1, 0, ident)


def compare(a, b):
    """-1, 0 or 1 by semantic-version precedence (strings are parsed strictly; legacy() Versions compare too)."""
    a, b = (v if isinstance(v, Version) else parse(v) for v in (a, b))
    if a[:3] != b[:3]: return -1 if a[:3] < b[:3] else 1
    if a.pre == b.pre: return 0
    if not a.pre or not b.pre: return 1 if not a.pre else -1  # a release sorts after its pre-releases
    x, y = [_pre_key(i) for i in a.pre], [_pre_key(i) for i in b.pre]
    return 0 if x == y else -1 if x < y else 1  # lenient ids "01" and "1" are equal


def parse_range(text):
    """[(op, Version)], [] for "*"; ValueError when it is no range."""
    words = text.split() if isinstance(text, str) else []
    if not words: raise ValueError(f"{text!r} is not a version range")
    if words == ["*"]: return []
    out = []
    for w in words:
        op = next((o for o in OPS if w.startswith(o)), "")
        out.append((op or "=", parse(w[len(op):])))
    return out


def satisfies(version, rng):
    """Whether version is in the range (both strict; ValueError otherwise)."""
    v = version if isinstance(version, Version) else parse(version)
    comparators = parse_range(rng)
    if v.pre and comparators and not any(c.pre and c[:3] == v[:3] for _, c in comparators): return False
    for op, c in comparators:
        d = compare(v, c)
        if not {"=": d == 0, ">": d > 0, ">=": d >= 0, "<": d < 0, "<=": d <= 0}[op]: return False
    return True
