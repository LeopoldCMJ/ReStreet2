#!/usr/bin/env python3
"""The Options list of the play layer: options_list_autosave.py, then menu_prompts.py."""
import subprocess
import sys
from pathlib import Path

for edit in ("options_list_autosave.py", "menu_prompts.py"):
    subprocess.run([sys.executable, str(Path(__file__).resolve().parent / edit), sys.argv[1]], check=True)
