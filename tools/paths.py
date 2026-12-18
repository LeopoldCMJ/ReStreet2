"""Where things are.

The data folder holds the player's disc, card, mods and logs: RESTREET_DATA, else RESTREET_HOME, else ~/Library/Application Support/ReStreet
on macOS (where ~/.local/share/restreet, the folder of earlier versions, is moved once), %LOCALAPPDATA%\\ReStreetData on Windows and
~/.local/share/restreet elsewhere.
build/ holds what is compiled: RESTREET_BUILD, else DATA/build when RESTREET_DATA is set (the source may then be read-only), else ROOT/build.
"""
import os, shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


LAUNCHER_FILES = {"logs", "launcher.json", "launcher.json.new"}


def data_home(env=os.environ, platform=sys.platform, home=None):
    home = Path(home or Path.home())
    old, new = home / ".local/share/restreet", home / "Library/Application Support/ReStreet"
    chosen = env.get("RESTREET_DATA") or env.get("RESTREET_HOME")
    if chosen:
        chosen = Path(chosen).expanduser()
        # the launcher names the default macOS folder itself: the earlier folder is still moved there once
        if platform != "darwin" or chosen != new: return chosen
    if platform == "win32": return Path(env.get("LOCALAPPDATA") or home / "AppData/Local") / "ReStreetData"  # not ReStreet: the per-user installer puts the app there
    if platform != "darwin": return old
    # once: while the new folder holds nothing, or only what the launcher writes before its first run of this command
    if old.is_dir() and not old.is_symlink() and (not new.exists() or {p.name for p in new.iterdir()} <= LAUNCHER_FILES):
        new.mkdir(parents=True, exist_ok=True)
        for p in old.iterdir():
            at = new / p.name
            if not at.exists(): shutil.move(str(p), str(at))
            elif p.is_dir() and at.is_dir():  # logs/ on both sides
                for q in p.iterdir():
                    if not (at / q.name).exists(): shutil.move(str(q), str(at / q.name))
        shutil.rmtree(old, ignore_errors=True)
        # the override layers name their files by absolute path (the extracted disc's manifest is relative)
        for m in new.glob("layers/*/disc_manifest.tsv"):
            m.write_text(m.read_text(encoding="utf-8").replace(str(old), str(new)), encoding="utf-8")
    return new


HOME = data_home()
DATA = HOME
BUILD = Path(os.environ.get("RESTREET_BUILD") or (HOME / "build" if os.environ.get("RESTREET_DATA") else ROOT / "build")).expanduser()
DISC = HOME / "disc"
LOGS = HOME / "logs"
GENERATED = BUILD / "generated"
EXE = Path(os.environ.get("RESTREET_EXE", BUILD / "game" / ("ps2run.exe" if sys.platform == "win32" else "ps2run")))
# Downloaded libraries (wgpu-native; on Windows also llvm-mingw and SDL2, tools/toolchain.py): inside the source unless RESTREET_DATA says
# the source is not to be written. DOWNLOADS: where a file saved by hand is looked for (engine/scripts/fetch_lib.sh).
THIRD = HOME / "third_party" if os.environ.get("RESTREET_DATA") else ROOT / "engine/third_party"
DOWNLOADS = HOME / "downloads" if os.environ.get("RESTREET_DATA") else ROOT / "downloads"
WGPU = Path(os.environ.get("RESTREET_WGPU") or THIRD / "wgpu-native").expanduser()
