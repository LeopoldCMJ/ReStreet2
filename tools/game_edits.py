#!/usr/bin/env python3
"""Apply game/code-edits.json to the generated C++ of the game (called by ./restreet build).

  game_edits.py GENERATED_DIR

Each entry names a generated file, two labels (guest addresses) and edits whose old text must occur exactly once between them. The functions the new
text may call are in game/hooks.inc.
"""
import json, sys
from pathlib import Path

GAME = Path(__file__).resolve().parent.parent / "game"
MARK = "using namespace ps2;\n"


def edit_unit(text, entry, helpers):
    start = text.index(entry["after"]); stop = text.index(entry["before"], start)
    part = text[start:stop]
    for old, new in entry["edits"]:
        if part.count(old) != 1: raise ValueError(f"{entry['unit']}: {old!r} occurs {part.count(old)} times between {entry['after']} and {entry['before']}")
        part = part.replace(old, new)
    text = text[:start] + part + text[stop:]
    if helpers in text: return text
    if text.count(MARK) != 1: raise ValueError(f"{entry['unit']}: unexpected layout")
    return text.replace(MARK, MARK + helpers)


def main(folder):
    helpers, changed = (GAME / "hooks.inc").read_text(), {}
    for entry in json.loads((GAME / "code-edits.json").read_text()):
        path = Path(folder) / entry["unit"]
        changed[path] = edit_unit(changed.get(path) or path.read_text(), entry, helpers)
    for path, text in changed.items(): path.write_text(text)
    print(f"{len(changed)} generated files edited")


if __name__ == "__main__":
    main(sys.argv[1])
