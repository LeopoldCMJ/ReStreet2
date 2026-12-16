"""The versions of ReStreet's parts: versions.json at the top of the repository (docs/versioning.md).

components are semantic versions (runtime, launcher, engine, game, sdk); formats are whole numbers that change only when a
contract does (mod, launcher_protocol, online_protocol, save_state). The launcher's bundled copy carries the file too.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILE = "versions.json"
COMPONENTS = ("runtime", "launcher", "engine", "game", "sdk")
FORMATS = ("mod", "launcher_protocol", "online_protocol", "save_state")


def load(root=ROOT):
    return json.loads((Path(root) / FILE).read_text(encoding="utf-8"))


def components(root=ROOT):
    return dict(load(root)["components"])


def formats(root=ROOT):
    return dict(load(root)["formats"])


def component(name, root=ROOT):
    return load(root)["components"][name]


def format_version(name, root=ROOT):
    return load(root)["formats"][name]
