"""Where things are.

The data folder holds the player's disc, card, mods and logs: RESTREET_DATA, else RESTREET_HOME, else ~/Library/Application Support/ReStreet
on macOS (where ~/.local/share/restreet, the folder of earlier versions, is moved once) and ~/.local/share/restreet elsewhere.
build/ holds what is compiled: RESTREET_BUILD, else DATA/build when RESTREET_DATA is set (the source may then be read-only), else ROOT/build.
"""
import os, shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def data_home(env=os.environ, platform=sys.platform, home=None):
    if env.get("RESTREET_DATA"): return Path(env["RESTREET_DATA"]).expanduser()
    if env.get("RESTREET_HOME"): return Path(env["RESTREET_HOME"]).expanduser()
    home = Path(home or Path.home())
    old = home / ".local/share/restreet"
    if platform != "darwin": return old
    new = home / "Library/Application Support/ReStreet"
    if old.is_dir() and not old.is_symlink() and not new.exists():
        new.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(new))
        # the override layers name their files by absolute path (the extracted disc's manifest is relative)
        for m in new.glob("layers/*/disc_manifest.tsv"):
            m.write_text(m.read_text().replace(str(old), str(new)))
    return new


HOME = data_home()
DATA = HOME
BUILD = Path(os.environ.get("RESTREET_BUILD") or (HOME / "build" if os.environ.get("RESTREET_DATA") else ROOT / "build")).expanduser()
DISC = HOME / "disc"
LOGS = HOME / "logs"
GENERATED = BUILD / "generated"
EXE = Path(os.environ.get("RESTREET_EXE", BUILD / "game" / "ps2run"))
# wgpu-native, fetched by engine/scripts/fetch_wgpu.sh: inside the source unless RESTREET_DATA says the source is not to be written
WGPU = Path(os.environ.get("RESTREET_WGPU") or (HOME / "third_party/wgpu-native" if os.environ.get("RESTREET_DATA") else ROOT / "engine/third_party/wgpu-native")).expanduser()
