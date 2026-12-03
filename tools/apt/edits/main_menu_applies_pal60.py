#!/usr/bin/env python3
"""Edit for f_MAIN_i_0100 XML: send visual option 3 (PAL60) = 1 whenever the main menu loads.

The game stores PAL60 but its boot path never re-applies it (2026-12-01). Appends
`pushstring url; pushone; geturl2` (the game's own command pattern) just before the
`end` of the last frame-0 action block, after all branches, so no offsets move.
"""
import sys

p = sys.argv[1]
s = open(p).read()
anchor = '                    <end/>\n                </action>\n                <framelabel label="timer_mc" frame="0"/>'
assert s.count(anchor) == 1, s.count(anchor)
cmd = ('                    <pushstring str="visualoptions?sub=setoptions&amp;option=3&amp;value=1"/>\n'
       '                    <pushone/>\n'
       '                    <geturl2/>\n')
open(p, "w").write(s.replace(anchor, cmd + anchor))
