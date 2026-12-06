#!/usr/bin/env python3
"""Build the remaster texture pack DATA_DIR/mods/remaster from the player's own disc.

  restreet_remaster.py --disc EXTRACTED_DISC --model REALESRGAN.pth [--data-dir DIR] [--scale 2|4]

Menus, HUD, flags, portraits, player faces/hair and most stadium art come from the disc (texture_catalog.py). Player kits,
skin and shoes still need assembly: play with `restreet_play.py --dump-textures`, then run this again; only new pictures
are upscaled. The pack holds copyrighted art and stays on the player's computer.
"""
import argparse, json, subprocess, sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
NOT_DRAWN = r"^DATA/MODELS\.BIG/(tops|bott|tats|logo|star)"  # derived PLAYER/ variants must survive


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--disc", type=Path, required=True)
    ap.add_argument("--model", type=Path, required=True)
    sys.path.insert(0, str(Path(__file__).resolve().parent)); import paths
    ap.add_argument("--data-dir", type=Path, default=paths.HOME)
    ap.add_argument("--scale", type=int, choices=(2, 4), default=2)
    a = ap.parse_args()
    data = a.data_dir.expanduser().resolve()
    catalog, dump, pack = data / "texture-catalog", data / "texture-dump", data / "mods" / "remaster"
    subprocess.run([sys.executable, str(TOOLS / "texture_catalog.py"), str(a.disc.expanduser()), str(catalog), "--skip", NOT_DRAWN], check=True)
    layer = data / "layers" / "play"  # the edited menus (the RE Street 2 logo) have pictures of their own
    edited = data / "texture-catalog-menus"
    if (layer / "FE.VIV").is_file():
        subprocess.run([sys.executable, str(TOOLS / "texture_catalog.py"), str(layer), str(edited), "--skip", NOT_DRAWN], check=True)
    dumps = sorted(p.parent for p in dump.glob("**/textures_index.tsv"))  # one per recorded session or team tour
    sources = [*dumps, *([edited] if (edited / "textures_index.tsv").is_file() else []), catalog] if (catalog / "textures_index.tsv").is_file() else dumps
    subprocess.run([sys.executable, str(TOOLS / "make_hd_pack.py"), *map(str, sources), str(pack), "--scale", str(a.scale),
                    "--model", str(a.model.expanduser())], check=True)
    print(json.dumps({"pack": str(pack), "player_textures_from_play": len(dumps)}))


if __name__ == "__main__":
    main()
