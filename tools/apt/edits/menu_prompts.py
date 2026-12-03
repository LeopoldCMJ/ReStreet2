#!/usr/bin/env python3
"""Prompts in the game's button bars for the runtime's own pages.

  f_GAME_i_0100 (Pick Sides)   (O) Controllers
  f_MAIN_i_0300 (Options list) [] Graphics   (O) Controllers

Copies of each screen's own "Help Button" clip are placed; no bytecode moves. Circle and Square do nothing on these screens in the game. The runtime
opens its pages for them (window-controllers-prompt.patch) and knows the screen from commands it watches (front_screen in
tools/runtime/code-immediates.json): Pick Sides asks which controllers are plugged in, and the Options list is given a call of
"numteamcontrollers", a command no screen of the game uses.
"""
import re
import sys

p = sys.argv[1]
s = open(p).read()
screen = re.search(r"f_[A-Z]+_i_\d{4}", p).group(0)
BARS = {"f_GAME_i_0100": [(190.0, 25, "Y", "Controllers")],
        "f_MAIN_i_0300": [(146.0, 8, "X", "Graphics"), (258.0, 9, "Y", "Controllers")]}
blocks = [m for m in re.finditer(r'[ ]*<placeobject (?:(?!</placeobject>).)*?</placeobject>\n', s, re.S) if 'str="~kBUTTON_BACK"' in m.group(0)]
assert len(blocks) == 1, len(blocks)
b, at, new = blocks[0].group(0), blocks[0].end(), ""
for x, depth, button, label in BARS[screen]:
    n = re.sub(r'depth="\d+"', f'depth="{depth}"', b, count=1)
    n = re.sub(r'tx="[^"]*"', f'tx="{x:f}"', n, count=1)
    n = n.replace('<setstringvar str="B"/>', f'<setstringvar str="{button}"/>').replace('str="~kBUTTON_BACK"', f'str="{label}"')
    assert n != b and f'str="{label}"' in n
    new += n
s = s[:at] + new + s[at:]
if screen == "f_MAIN_i_0300":  # at the end of the first action, after every branch
    i = s.index('<constant id="10" string="~kMENU_AV"/>')
    j = s.index("<end/>", i)
    s = s[:j] + '<pushstring str="controller?sub=numteamcontrollers"/>\n                    <pushthis/>\n                    <geturl2/>\n                    ' + s[j:]
open(p, "w").write(s)
