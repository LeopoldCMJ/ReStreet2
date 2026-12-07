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
