"""Public SDK version queries, exact runtime checks and release metadata."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import data_layout
import mod_releases
import paths
import runtimes
import semver
import versions


def describe(ident, version_file, commit):
    parts = version_file["components"]
    # sdk and minimum were the original integer pack-format API.
    return {"id": ident, "runtime": parts["runtime"], "engine": parts["engine"], "sdk_version": parts["sdk"],
            "sdk": version_file["formats"]["mod"], "minimum": 1, "commit": commit}


def current():
    import install_state
    return describe(os.environ.get("RESTREET_RUNTIME_ID", "bundled"), versions.load(), install_state.commit())


def target(manager, gh, ident):
    info = manager.resolve(gh, ident)
    v = info.get("versions")
    if not v or v["formats"].get("launcher_protocol") != 1:
        raise ValueError(f"{ident} has no supported version manifest")
    return info


def available(remote=False):
    manager, gh = runtimes.Runtimes(paths.HOME), runtimes.GitHub()
    ids = ["bundled", *manager.installed()]
    warnings = []
    if remote:
        listing = manager.list(gh, warnings.append)
        ids.extend(r["id"] for r in listing["releases"] if r["manifest"])
        if listing["main"]:
            ids.append(listing["main"]["id"])
    rows = []
    for ident in dict.fromkeys(ids):
        try:
            t = target(manager, gh, ident)
            row = describe(ident, t["versions"], t["commit"])
            row["installed"] = manager.valid(ident)
            if t["kind"] == "commit":
                row["checks"] = t["checks"]
            rows.append(row)
        except (ValueError, runtimes.Refused) as exc:
            warnings.append(f"{ident}: {exc}")
    return {"versions": rows, "warnings": warnings}


def compatibility(folder, ident=None):
    if ident:
        t = target(runtimes.Runtimes(paths.HOME), runtimes.GitHub(), ident)
        v = {**t["versions"], "commit": t["commit"]}
        summary = describe(ident, v, t["commit"])
    else:
        summary = current()
        v = {**versions.load(), "commit": summary["commit"]}
    meta = data_layout.read_json(folder / "mod.json")
    problems = []
    if not isinstance(meta, dict):
        problems.append(f"Missing or invalid {folder / 'mod.json'}")
        meta = {}
    if "id" in meta and not mod_releases.valid_id(meta["id"]):
        problems.append("Invalid mod ID")
    try:
        mod_releases.validate_links(meta)
    except ValueError as exc:
        problems.append(str(exc))
    release = mod_releases.receipt(folder)
    if release:
        import install_state
        if install_state.pack_hash(folder) != release["content_sha256"]:
            release = None
    status, why = mod_releases.compatibility(meta, v, release=release, errors=problems)
    return {"mod": meta.get("id") or folder.name, "version": meta.get("version"), "target": summary,
            "status": status, "why": why, "requires": meta.get("requires"), "dependencies": meta.get("dependencies", {}),
            "conflicts": meta.get("conflicts", {}), "checked_with_disc": False}


def check_target(folder, ident, strict, as_json):
    """Run the exact runtime's own check without activating it or preparing the game."""
    if not (folder / "mod.json").is_file():
        raise ValueError(f"Expected a single mod folder containing mod.json at {folder}")
    manager, gh = runtimes.Runtimes(paths.HOME), runtimes.GitHub()
    with data_layout.install_operation(paths.HOME), tempfile.TemporaryDirectory() as work:
        t = target(manager, gh, ident)
        if ident != "bundled":
            manager.install(gh, ident, lambda msg: print(msg, file=sys.stderr), target=t)
        env = manager.env(ident)
        env["RESTREET_SDK_LAYER_DATA"] = work
        cmd = [sys.executable, str(manager.path(ident) / "restreet"), "sdk", "check", str(folder)]
        if strict:
            cmd.append("--strict")
        if as_json:
            cmd.append("--json")
        result = subprocess.run(cmd, env=env, cwd=manager.path(ident), stdout=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace")
        if not as_json:
            print(result.stdout, end="")
            return result.returncode
        try:
            report = json.loads(result.stdout)
        except ValueError as exc:
            raise ValueError(f"{ident}: no SDK check report. Check setup and the SDK diagnostics.") from exc
        if not isinstance(report, dict) or not all(isinstance(report.get(k), list) for k in ("packs", "errors", "warnings")):
            raise ValueError(f"{ident}: incomplete SDK check report")
        report["target"] = describe(ident, t["versions"], t["commit"])
        print(json.dumps(report))
        return result.returncode or int(bool(report["errors"] or strict and report["warnings"]))


def commit_for(folder, supplied):
    if supplied is not None:
        if not mod_releases.COMMIT.fullmatch(supplied):
            raise ValueError("--commit needs a full lowercase Git SHA")
        return supplied
    try:
        return subprocess.check_output(["git", "-C", str(folder), "rev-parse", "--verify", "HEAD"],
                                       stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Commit the mod or specify the release's 40-character --commit SHA") from exc


def manifest(meta, asset, tag, commit, manual):
    if not mod_releases.valid_id(meta.get("id")) or not semver.valid(meta.get("version")):
        raise ValueError("Releases need a stable lowercase id and a three-part semantic version in mod.json")
    fields = ("id", "version", "sdk", "requires", "dependencies", "conflicts", "built_with")
    m = {key: meta[key] for key in fields if key in meta}
    m.update(schema=1, tag=tag if tag is not None else "v" + meta["version"], commit=commit,
             asset=asset, manual_setup=manual, sha256="0" * 64)
    mod_releases.validate_manifest(m)
    status, reason = mod_releases.compatibility(meta, versions.load())
    if status != "compatible":
        raise ValueError(f"Use a matching SDK to package this release. {reason}")
    return m
