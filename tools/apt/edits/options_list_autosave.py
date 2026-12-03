#!/usr/bin/env python3
"""Edit for f_MAIN_i_0300 (Options list) XML: remove Save / Load and the save-on-exit prompts.

All changes keep instruction sizes, so no branch offsets or function sizes move:
1. The screen already dims and skips row r_2 (Save / Load) when GetContext() == "RTS" (career
   mode). Those three comparisons become `newadd` (string concatenation, always truthy), and the
   row's alpha becomes 0 instead of 50: Save / Load is hidden and skipped everywhere.
2. Controls (r_3) and Select Language (r_4) move up one row to close the gap (placeobject ty only).
3. Done (Start) and Back (Triangle, with changes) showed a "save changes?" / "discard changes?"
   popup. Both now do what the popup's Yes did: options?sub=done, then Click("done") on the screen
   manager. Leaving the Options list saves without asking, like a modern autosave.
"""
import re
import sys

p = sys.argv[1]
s = open(p).read()


def once(old, new, count=1):
    global s
    n = s.count(old)
    assert n == count, (old[:80], n)
    s = s.replace(old, new)


# 1a. frame-0: the alpha check `GetContext() == "RTS"` -> always true; alpha 50 -> 0.
once('<pushconstant val="12"/>\n                    <newequals/>\n                    <logicalnot/>\n'
     '                    <branchiftrue offset="12"/>\n                    <pushvalue val="17"/>\n'
     '                    <pushconstant val="18"/>\n                    <pushbyte val="50"/>',
     '<pushconstant val="12"/>\n                    <newadd/>\n                    <logicalnot/>\n'
     '                    <branchiftrue offset="12"/>\n                    <pushvalue val="17"/>\n'
     '                    <pushconstant val="18"/>\n                    <pushbyte val="0"/>')
# 1b. up/down navigation: `GetContext() == "RTS" && slot == 2` skips slot 2 -> always skip.
once('<pushconstant val="31"/>\n                            <newequals/>',
     '<pushconstant val="31"/>\n                            <newadd/>', count=2)
# 2. Close the gap left by r_2.
for name, old_ty, new_ty in (("r_3", "248.399994", "218.449997"), ("r_4", "279.000000", "248.399994")):
    m = re.search(r'(<placeobject [^>]*ty=")' + re.escape(old_ty) + r'("[^>]*>\s*<poflags[^>]*/>\s*<poname name="'
                  + name + '"/>)', s)
    assert m, name
    s = s[:m.start()] + m.group(1) + new_ty + m.group(2) + s[m.end():]
# 3. Done / Back: inline LeaveToSave's "Yes" path in place of ShowPopup(...).
#    original (8 bytes + pushdata + call): pushconstant cb; pushconstant choices; pushconstant title; pushbyte 3
#    new      (8 bytes + pushdata + call): pushconstant "options?sub=done"; pushconstant "1"; geturl2;
#                                          pushconstant "done"; pushone
#    then the same pushdata (register 2 = the screen manager) with callnamedmethodpop "Click".
#    Sizes match (pushconstant/pushbyte 2 bytes, geturl2/pushone 1 byte), so the aligned pushdata
#    and every later offset stay put.
I = "                            "
for cb, choices, title, reg in (("2", "3", "4", "73"), ("10", "11", "12", "76")):
    once(f'{I}<pushconstant val="{cb}"/>\n{I}<pushconstant val="{choices}"/>\n{I}<pushconstant val="{title}"/>\n'
         f'{I}<pushbyte val="3"/>\n{I}<pushdata>\n{I}    <data id="{reg}" integer="2"/>\n{I}</pushdata>\n'
         f'{I}<callnamedmethodpop val="5"/>',
         f'{I}<pushconstant val="19"/>\n{I}<pushconstant val="9"/>\n{I}<geturl2/>\n{I}<pushconstant val="20"/>\n'
         f'{I}<pushone/>\n{I}<pushdata>\n{I}    <data id="{reg}" integer="2"/>\n{I}</pushdata>\n'
         f'{I}<callnamedmethodpop val="14"/>')
open(p, "w").write(s)
