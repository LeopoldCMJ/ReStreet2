"""Prompts in the game's button bars for the runtime's own pages.

  f_GAME_i_0100 (Pick Sides)   (O) Controllers
  f_MAIN_i_0300 (Options list) [] Graphics   (O) Controllers

Copies of each screen's own "Help Button" clip are placed. Circle and Square do nothing on these screens in the game. The runtime
opens its pages for them and knows the screen from commands it watches (front_screen in game/code-edits.json): Pick Sides asks
which controllers are plugged in, and the Options list is given a call of "numteamcontrollers", a command no screen of the game uses.
"""
from movie import ACTION, CONSTANTS, GET_URL2, PLACE, PUSH_STRING, PUSH_THIS

BARS = {"f_GAME_i_0100": [(190.0, 25, "Y", "Controllers")],
        "f_MAIN_i_0300": [(146.0, 8, "X", "Graphics"), (258.0, 9, "Y", "Controllers")]}


def edit(m, screen):
    back = [i for i in m.all_items() if i.kind == PLACE and any("~kBUTTON_BACK" in m.strings(m.code(m.u(c))).values() for c in m.clip_code(i))]
    assert len(back) == 1, len(back)
    behind = back[0]
    for x, depth, button, label in BARS[screen]:
        behind = m.place_copy(back[0], x=x, depth=depth, strings={"B": button, "~kBUTTON_BACK": label}, behind=behind)
    if screen == "f_MAIN_i_0300":
        for i in m.all_items():
            if i.kind != ACTION: continue
            o = m.code(m.u(i.at + 4))[0]
            if o.op == CONSTANTS and "~kMENU_AV" in (m.constants[m.u(m.u(o.arg + 4) + 4 * k)] for k in range(m.u(o.arg))):
                m.append_code(i, [(PUSH_STRING, "controller?sub=numteamcontrollers"), (PUSH_THIS, None), (GET_URL2, None)])
                break
        else: raise AssertionError("the Options list's first action was not found")
