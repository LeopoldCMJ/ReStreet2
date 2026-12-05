"""./restreet bench: the figures of a run from the frame log (tools/restreet_bench.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import restreet_bench  # noqa: E402


def test_frame_stats():
    ms = [16.67] * 98 + [50.0, 100.0]
    st = restreet_bench.frame_stats(ms)
    assert st["frames"] == 100 and st["max_ms"] == 100.0 and st["min_fps"] == 10.0
    assert st["over_33ms"] == 2 and st["median_ms"] == 16.67
    assert st["low1_fps"] == 10.0  # the slowest 1 % is the 100 ms frame
    assert 56 < st["mean_fps"] < 56.1  # 100 frames in 1783.7 ms


def test_read_frame_log(tmp_path):
    log = tmp_path / "frames.log"
    log.write_text("frame wall_ms cpu_ms\n8599 40 1\n8600 16.5 1\n8601 17.0 1\n")
    assert restreet_bench.read_frame_log(log, 8600) == [16.5, 17.0]


def test_table_has_a_row_per_renderer():
    t = restreet_bench.table({"classic": restreet_bench.frame_stats([20.0] * 10), "gpu": {"error": "no frames"}})
    assert "classic" in t and "gpu" in t and "mean fps" in t
