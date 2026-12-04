"""The Options list of the play layer: options_list_autosave.py, then menu_prompts.py."""
from importlib import import_module


def edit(m, screen):
    for name in ("options_list_autosave", "menu_prompts"): import_module(name).edit(m, screen)
