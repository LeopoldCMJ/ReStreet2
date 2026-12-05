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


def test_pipeline_list_is_seeded_once(tmp_path, monkeypatch):
    shipped = tmp_path / "repo" / "game" / "hw-pipelines.txt"
    shipped.parent.mkdir(parents=True)
    shipped.write_text("00007002\n")
    monkeypatch.setattr(restreet_play, "TOOLS", tmp_path / "repo" / "tools")
    data = tmp_path / "data"
    path = restreet_play.pipeline_list(data)
    assert path == data / "live" / "hw-pipelines.txt" and path.read_text() == "00007002\n"
    path.write_text("00007002\n0000f802\n")  # the game added one: a later start keeps it
    assert restreet_play.pipeline_list(data).read_text() == "00007002\n0000f802\n"


def test_widescreen_from_ini(tmp_path):
    ini = tmp_path / "graphics.ini"
    assert restreet_play.widescreen_from_ini(ini) is True  # no file: 16:9, as the first start sets the game's own Widescreen on
    ini.write_text("scene = 3\nwidescreen = 0\n")
    assert restreet_play.widescreen_from_ini(ini) is False
    ini.write_text("widescreen = 1\n")
    assert restreet_play.widescreen_from_ini(ini) is True


def test_widescreen_flags(tmp_path):
    assert restreet_play.present_widescreen(False, False, tmp_path / "none.ini") is True
    assert restreet_play.present_widescreen(False, True, tmp_path / "none.ini") is False
    ini = tmp_path / "graphics.ini"
    ini.write_text("widescreen = 0\n")
    assert restreet_play.present_widescreen(True, False, ini) is True  # --widescreen wins over the page
