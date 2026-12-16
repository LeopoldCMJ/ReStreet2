#!/usr/bin/env python3
"""Version numbers of a release (docs/versioning.md): versions.json, and the launcher's version in its three files.

  python3 tools/release.py show                      versions.json
  python3 tools/release.py bump COMPONENT VERSION    set a component (launcher: also package.json, Cargo.toml, tauri.conf.json, Cargo.lock)
                                                     a lower version only with --force
  python3 tools/release.py check-tag TAG             exit 1 unless vX.Y.Z is the runtime's version (launcher-vX.Y.Z: the launcher's)
  python3 tools/release.py check                     exit 1 unless the launcher's files agree with versions.json

--root DIR works on another checkout (the tests use a copy). Files are edited in place, a number at a time: their layout stays.
"""
import argparse, json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import semver, versions  # noqa: E402

LAUNCHER_FILES = ("launcher/package.json", "launcher/src-tauri/Cargo.toml", "launcher/src-tauri/tauri.conf.json")
LOCK = "launcher/src-tauri/Cargo.lock"
# where each file keeps the launcher's version: (before)(version)(")
JSON_TOP = r'(^  "version":\s*")([^"]*)(")'  # the top-level key (two spaces in: the files' own layout)
PATTERNS = {"launcher/package.json": JSON_TOP, "launcher/src-tauri/tauri.conf.json": JSON_TOP,
            "launcher/src-tauri/Cargo.toml": r'(^\[package\]\n(?:(?!\[)[^\n]*\n)*?version\s*=\s*")([^"]*)(")',
            LOCK: r'(^name = "restreet-launcher"\nversion = ")([^"]*)(")'}


def _find(root, rel):
    m = re.search(PATTERNS[rel], (Path(root) / rel).read_text(encoding="utf-8"), re.M)
    if not m: raise SystemExit(f"{rel}: no version found")
    return m


def launcher_versions(root=versions.ROOT):
    """{file: the launcher version it holds} (Cargo.lock only when it is there)."""
    files = LAUNCHER_FILES + ((LOCK,) if (Path(root) / LOCK).is_file() else ())
    return {rel: _find(root, rel)[2] for rel in files}


def _edit(root, rel, pattern, value):
    """The file's text with its version changed (nothing is written)."""
    text = (Path(root) / rel).read_text(encoding="utf-8")
    new, n = re.subn(pattern, lambda m: m[1] + value + m[3], text, count=1, flags=re.M)
    if not n: raise SystemExit(f"{rel}: no version found")
    return new


def bump(component, value, root=versions.ROOT, force=False):
    if component not in versions.COMPONENTS: raise SystemExit(f"{component}: not a component ({', '.join(versions.COMPONENTS)})")
    if not semver.valid(value): raise SystemExit(f"{value}: not a version like 1.2.3")
    current = versions.component(component, root)
    if semver.compare(value, current) < 0 and not force: raise SystemExit(f"{component} is {current}: {value} is lower (--force to go back)")
    # every file's new text first: a file without its version stops the bump before anything is written
    edits = {versions.FILE: _edit(root, versions.FILE, rf'("{component}":\s*")([^"]*)(")', value)}
    json.loads(edits[versions.FILE])  # still JSON
    if component == "launcher":
        edits.update({rel: _edit(root, rel, PATTERNS[rel], value) for rel in launcher_versions(root)})
    for rel, text in edits.items(): (Path(root) / rel).write_text(text, encoding="utf-8")
    print(f"{component}: {current} -> {value} ({', '.join(edits)})")
    return 0


def check_tag(tag, root=versions.ROOT):
    component, want = ("launcher", tag[len("launcher-v"):]) if tag.startswith("launcher-v") else ("runtime", tag[1:] if tag.startswith("v") else None)
    have = versions.component(component, root)
    if want is None or not semver.valid(want):
        print(f"{tag}: not a release tag (vX.Y.Z or launcher-vX.Y.Z)", file=sys.stderr); return 1
    if want != have:
        print(f"{tag}: versions.json has {component} {have}", file=sys.stderr); return 1
    print(f"{tag}: {component} {have}")
    return 0


def check(root=versions.ROOT):
    want = versions.component("launcher", root)
    wrong = {rel: v for rel, v in launcher_versions(root).items() if v != want}
    for rel, v in wrong.items(): print(f"{rel}: {v}, versions.json has launcher {want}", file=sys.stderr)
    if not wrong: print(f"launcher {want} everywhere")
    return 1 if wrong else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=versions.ROOT, help="the checkout to work on")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    b = sub.add_parser("bump"); b.add_argument("component"); b.add_argument("version"); b.add_argument("--force", action="store_true")
    sub.add_parser("check-tag").add_argument("tag")
    sub.add_parser("check")
    a = ap.parse_args(argv)
    if a.cmd == "show": print(json.dumps(versions.load(a.root), indent=2)); return 0
    if a.cmd == "bump": return bump(a.component, a.version, a.root, a.force)
    if a.cmd == "check-tag": return check_tag(a.tag, a.root)
    return check(a.root)


if __name__ == "__main__":
    sys.exit(main())
