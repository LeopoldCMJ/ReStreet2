"""f_MAIN_i_0100 (main menu): send visual option 3 (PAL60) = 1 whenever the main menu loads.

The game stores PAL60 but its boot path never applies it again. The command goes before the end of the last action of the first
frame, after all branches.
"""
from movie import ACTION, GET_URL2, LABEL, PUSH_ONE, PUSH_STRING


def edit(m, screen):
    items = m.items(m._frames(m.movie)[0])
    k = next(k for k, i in enumerate(items) if i.kind == LABEL and m.string(m.u(i.at + 4)) == "timer_mc")
    assert items[k - 1].kind == ACTION
    m.append_code(items[k - 1], [(PUSH_STRING, "visualoptions?sub=setoptions&option=3&value=1"), (PUSH_ONE, None), (GET_URL2, None)])
