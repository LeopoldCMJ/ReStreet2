"""Rebuild Harbour's original flag from simple shapes. Requires Pillow."""
from pathlib import Path
import random

from PIL import Image, ImageDraw


def main():
    rng = random.Random("harbour")
    background, band, spot = [tuple(rng.randrange(30, 240) for _ in range(3)) for _ in range(3)]
    flag = Image.new("RGB", (256, 256), background)
    draw = ImageDraw.Draw(flag)
    draw.rectangle((0, 86, 256, 170), fill=band)
    draw.ellipse((88, 88, 168, 168), fill=spot)
    flag.save(Path(__file__).with_name("flag.png"))


if __name__ == "__main__":
    main()
