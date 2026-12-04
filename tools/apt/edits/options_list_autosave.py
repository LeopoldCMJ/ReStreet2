"""f_MAIN_i_0300 (Options list): remove Save / Load and the save-on-exit prompts.

All changes keep instruction sizes, so no branch offsets or function sizes move:
1. The screen already dims and skips row r_2 (Save / Load) when GetContext() == "RTS" (career mode). Those three comparisons become
   `newadd` (string concatenation, always true), and the row's alpha becomes 0 instead of 50: the row is hidden and skipped.
2. Controls (r_3) and Select Language (r_4) move up one row to close the gap.
3. Done (Start) and Back (Triangle, with changes) showed a "save changes?" / "discard changes?" popup. Both now do what the popup's
   Yes did: options?sub=done, then Click("done") on the screen manager. Leaving the Options list saves without asking.
"""
from movie import ACTION, CALL_METHOD_POP, GET_URL2, INIT_ACTION, NEW_ADD, NEW_EQUALS, PLACE_TY, PUSH_BYTE, PUSH_CONSTANT, PUSH_ONE

PUSH_VALUE, PUSH_DATA, NOT, IF_TRUE = 0xAE, 0x96, 0x12, 0x9D


def edit(m, screen):
    streams = []
    for i in m.all_items():
        if i.kind in (ACTION, INIT_ACTION): streams.append(m.u(m.action_code(i)))
        streams += [m.u(c) for c in m.clip_code(i)]
    streams = [m.code(s) for s in dict.fromkeys(streams)]

    def hits(count, *want):
        found = [ops[k:k + len(want)] for ops in streams for k in m.find(ops, *want)]
        assert len(found) == count, (want, len(found))
        return found

    for ops in hits(1, (PUSH_CONSTANT, 12), NEW_EQUALS, NOT, IF_TRUE, (PUSH_VALUE, 17), (PUSH_CONSTANT, 18), (PUSH_BYTE, 50)):
        m.b[ops[1].at] = NEW_ADD
        m.b[ops[6].arg] = 0
    for ops in hits(2, (PUSH_CONSTANT, 31), NEW_EQUALS): m.b[ops[1].at] = NEW_ADD
    for name, old, new in (("r_3", 248.4, 218.45), ("r_4", 279.0, 248.4)):
        (item,) = [i for i in m.placed(name) if abs(m.float(i.at + 4 * PLACE_TY) - old) < 0.01]
        m.put_float(item.at + 4 * PLACE_TY, new)
    # before: pushconstant callback, choices, title; pushbyte 3; pushdata (register 2, the screen manager); ShowPopup
    # after:  pushconstant "options?sub=done", "1"; geturl2; pushconstant "done"; pushone; the same pushdata; Click
    for callback, choices, title in ((2, 3, 4), (10, 11, 12)):
        (ops,) = hits(1, (PUSH_CONSTANT, callback), (PUSH_CONSTANT, choices), (PUSH_CONSTANT, title), (PUSH_BYTE, 3), PUSH_DATA, (CALL_METHOD_POP, 5))
        m.replace(ops[0], ops[3], bytes((PUSH_CONSTANT, 19, PUSH_CONSTANT, 9, GET_URL2, PUSH_CONSTANT, 20, PUSH_ONE)))
        m.b[ops[5].arg] = 14
