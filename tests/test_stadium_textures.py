import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import ssh_decode  # noqa: E402
import stadium_model  # noqa: E402
from PIL import Image  # noqa: E402


def sizes(images):
    blob = stadium_model.textures(set(images) | {"zzzz"}, images)
    return {i["name"]: (i["width"], i["height"]) for i in ssh_decode.images(blob)}


def test_ground_keeps_the_games_size():
    assert sizes({"aaaa": Image.new("RGBA", (1024, 512), (90, 80, 70, 255))})["aaaa"] == (1024, 512)


def test_sides_round_to_powers_of_two_up_to_1024():
    got = sizes({"aaaa": Image.new("RGBA", (2048, 300), (1, 2, 3, 255)), "aaab": Image.new("RGBA", (200, 100), (1, 2, 3, 255))})
    assert got["aaaa"] == (1024, 256) and got["aaab"] == (256, 128)


def test_pixel_art_still_enlarged_and_unused_shapes_tiny():
    got = sizes({"aaaa": Image.new("RGBA", (16, 16), (1, 2, 3, 255))})
    assert got["aaaa"] == (64, 64) and got["zzzz"] == (16, 16)


def _frame(name):
    import pytest
    import disc_layer, refpack
    disc = Path.home() / f".local/share/restreet/disc/layer0/DATA/STADIUM/{name}.BIG"
    if not disc.is_file():
        pytest.skip("needs the extracted disc")
    b = disc.read_bytes(); (_, at, size), = disc_layer.big_index(b)
    inner = b[at:at + size]
    return inner if inner[:4] in (b"BIGF", b"BIG4") else refpack.decode(inner)


def test_rio_frame_keeps_morph_geometry(tmp_path):
    """Rio's animated zones point into their own vertex data; the builder keeps it and still draws only the scene."""
    import disc_layer, glb, eagl_model
    s = glb.Scene().material("floor", Image.new("RGBA", (64, 64), (90, 90, 90, 255)))
    s.quad("floor", (-20, 0, 6), (20, 0, 6), (20, 0, -6), (-20, 0, -6), repeat=(4, 2))
    s.save(tmp_path / "s.glb")
    out = stadium_model.package(_frame("BRAZIL"), tmp_path / "s.glb", {})
    files = {n: out[o:o + k] for n, o, k in disc_layer.big_index(out)}
    piece = eagl_model.Piece(files["pitch.ord"], files["pitch.orl"])
    drawn = [h for h in stadium_model.lists(piece)]
    assert drawn and ssh_decode.images(files["pitch.ssh"])
