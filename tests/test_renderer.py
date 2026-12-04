"""The renderer choice of the in-game Graphics page (graphics.ini, "renderer = 1") reaches the game as PS2_GPU_HW (tools/restreet_play.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import restreet_play  # noqa: E402


def test_renderer_from_ini(tmp_path):
    ini = tmp_path / "graphics.ini"
    assert restreet_play.renderer_from_ini(ini) == "classic"  # no file: the default
    ini.write_text("# Picture effects\nscene = 3\ndistance = 0\nrenderer = 1\n")
    assert restreet_play.renderer_from_ini(ini) == "gpu"
    ini.write_text("scene = 3\nrenderer = 0\n")
    assert restreet_play.renderer_from_ini(ini) == "classic"


def test_gpu_env_turns_the_card_path_on():
    env = restreet_play.GPU_RENDERER_ENV
    assert env["PS2_GPU_HW"] == "1"
    assert env["PS2_GPU_HW_INDEP_MAX"] == "all" and env["PS2_GPU_HW_SWITCH_MIN"] == "0"
