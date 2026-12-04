"""Where things are. RESTREET_HOME (default ~/.local/share/restreet) holds the player's disc, card, mods; build/ holds what is compiled."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("RESTREET_HOME", "~/.local/share/restreet")).expanduser()
BUILD = Path(os.environ.get("RESTREET_BUILD", ROOT / "build")).expanduser()
DISC = HOME / "disc"
GENERATED = BUILD / "generated"
EXE = Path(os.environ.get("RESTREET_EXE", BUILD / "game" / "ps2run"))
APTCONVERT = Path(os.environ.get("RESTREET_APTCONVERT", BUILD / "apt" / "build" / "aptconvert"))
