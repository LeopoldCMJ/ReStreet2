#!/usr/bin/env python3
"""Build a ReStreet texture replacement mod from a PS2_TEX_DUMP directory."""
from __future__ import annotations
import argparse, hashlib, json, os, re, tempfile
from pathlib import Path
import numpy as np
from PIL import Image

HEADER = "# key_hex\twidth\theight\tmtime_ns\tsize_bytes\trel_path"

def upscale(src: Image.Image, scale: int, wrap: bool) -> Image.Image:
    rgba = np.asarray(src.convert("RGBA"), dtype=np.float32) / 255.0
    # Filter premultiplied color, preventing hidden RGB in transparent texels bleeding outward.
    # Games also draw with alpha ignored, so fully transparent texels keep their own filtered colour.
    h, w = rgba.shape[:2]
    if wrap:
        # A filter-radius halo joins opposite edges before resampling.
        pad = 4
        rgba = np.pad(rgba, ((pad,pad),(pad,pad),(0,0)), mode="wrap")
    def resize(a):
        size = (a.shape[1]*scale, a.shape[0]*scale)
        planes = [Image.fromarray(a[..., c]).resize(size, Image.Resampling.LANCZOS) for c in range(a.shape[2])]
        return np.clip(np.stack([np.asarray(p) for p in planes], axis=-1), 0, 1)
    straight = resize(rgba)
    premul = resize(np.ascontiguousarray(rgba[..., :3] * rgba[..., 3:4]))
    if wrap:
        crop = np.s_[pad*scale:(pad+h)*scale, pad*scale:(pad+w)*scale]
        straight, premul = straight[crop], premul[crop]
    alpha = straight[..., 3:4]
    rgb = np.divide(premul, alpha, out=straight[..., :3].copy(), where=alpha > 2/255)
    result = np.concatenate((rgb, alpha), axis=-1)
    return Image.fromarray(np.uint8(np.clip(result*255 + .5, 0, 255)), "RGBA")

def tiles(src: Image.Image) -> bool:
    """Opposite edges continue each other: upscale with wrapped borders so no seam appears."""
    a = np.asarray(src.convert("RGBA"), dtype=np.float32)
    if min(a.shape[:2]) < 16: return False
    for b in (a, a.swapaxes(0, 1)):
        inside = np.abs(np.diff(b, axis=0)).mean()
        if np.abs(b[0] - b[-1]).mean() > 1.5 * inside + 1: return False
    return True

NOISE = 30  # chroma step between neighbours; real FS2 textures stay under 16, misread memory is over 47

def unusable(src: Image.Image) -> str | None:
    """Why a dumped image should not be replaced: one flat colour, or memory read in the wrong format."""
    a = np.asarray(src.convert("RGBA"), dtype=np.float32)
    if a.reshape(-1, 4).std(axis=0).max() < 1: return "flat"
    chroma = a[..., :3] - a[..., :3].mean(axis=2, keepdims=True)
    steps = [np.abs(np.diff(chroma, axis=ax)).mean() for ax in (0, 1) if chroma.shape[ax] > 1]
    return "noise" if steps and np.mean(steps) > NOISE else None

HD_NAME = re.compile(r"[0-9a-f]{16}-[24]x(?:-a)?\.png")


def tidy(folder, *, apply=False, previous=None):
    """Find obsolete HD outputs. A rebuild may move only names in its previous generation record."""
    textures = folder / "textures"
    sources = textures / "sources.json"
    index = textures / "textures_index.tsv"
    if any(p.is_symlink() for p in (textures, sources, index)) or not (sources.is_file() and index.is_file()):
        raise ValueError("expected an HD pack with textures/sources.json and textures/textures_index.tsv")
    current = json.loads(sources.read_text(encoding="utf-8"))
    lines = index.read_text(encoding="utf-8-sig").splitlines()
    rows = [line.split("\t") for line in lines if line.strip() and not line.startswith("#")]
    if (not rows or not isinstance(current, dict)
            or any(len(row) != 6 or not HD_NAME.fullmatch(row[5]) for row in rows)
            or {row[5] for row in rows} != current.keys()):
        raise ValueError("HD index and source record disagree. Finish rebuilding the pack first.")
    stale = sorted(p.name for p in textures.iterdir()
                   if HD_NAME.fullmatch(p.name) and p.name not in current
                   and (previous is None or p.name in previous) and not p.is_symlink() and p.is_file())
    backup = None
    if apply and stale:
        backup = Path(tempfile.mkdtemp(dir=folder, prefix=".unused-textures-"))
        for name in stale:
            (textures / name).rename(backup / name)
    return {"files": stale, "backup": str(backup) if backup else None}


def build(dump: Path, out: Path, scale=2, min_size=1, include=(), exclude=(), wrap=(), model=None):
    """dump: one directory or several; the first with a key wins. model: Real-ESRGAN weights, else Lanczos."""
    dumps=[Path(d).resolve() for d in (dump if isinstance(dump,(list,tuple)) else [dump])]; out=out.expanduser().absolute()
    if scale not in (2,4): raise ValueError("scale must be 2 or 4")
    ai=None
    tag=f"lanczos-{scale}"
    if model:
        from ai_upscale import Upscaler
        ai=Upscaler(model); tag=f"{hashlib.sha256(Path(model).read_bytes()).hexdigest()}-{scale}-restore"
    record=out/"textures"/"sources.json"  # what each picture was made from, so a rebuild only does new ones
    made=json.loads(record.read_text()) if record.is_file() else {}
    sources={}; seen=set(); lines=[]
    for d in dumps:
        index=d/"textures_index.tsv"
        if not index.is_file(): raise ValueError(f"missing {index}")
        lines+=[(d,n,line) for n,line in enumerate(index.read_text(encoding="utf-8").splitlines(),1)]
    includes={x.lower() for x in include}; excludes={x.lower() for x in exclude}; wraps={x.lower() for x in wrap}
    rows=[]; unchanged=0; skipped={"flat":0,"noise":0}
    for dump,n,line in lines:
        if not line or line.startswith("#"): continue
        f=line.split("\t")
        try: key=int(f[0],16); w=int(f[1]); h=int(f[2]); rel=f[5]
        except (ValueError,IndexError) as e: raise ValueError(f"malformed index row {n}") from e
        if Path(rel).name != rel or rel in (".","..") or "\\" in rel: raise ValueError(f"unsafe texture path at row {n}")
        src_path=dump/rel
        if not src_path.is_file() or src_path.is_symlink(): raise ValueError(f"missing/unsafe image: {src_path}")
        if w < min_size and h < min_size: continue
        k=f"{key:016x}"
        if k in seen: continue
        if includes and k not in includes and f[0].lower() not in includes: continue
        if k in excludes or f[0].lower() in excludes: continue
        with Image.open(src_path) as image:
            if image.size != (w,h): raise ValueError(f"indexed dimensions mismatch: {rel}: {image.size} != {(w,h)}")
            why=None if k in includes else unusable(image)
            if why: skipped[why]+=1; continue
            wrapped=k in wraps or f[0].lower() in wraps or (ai is not None and tiles(image))
        tail="-a" if rel.endswith("-a.png") else ""  # runtime: this picture holds the console's alpha values
        name=f"{k}-{scale}x{tail}.png"; dest=out/"textures"/name; dest.parent.mkdir(parents=True,exist_ok=True)
        seen.add(k)
        sources[name]=f"{tag}-{int(wrapped)}-{hashlib.sha256(src_path.read_bytes()).hexdigest()}"
        rows.append((k,w,h,name))
        if dest.is_file() and made.get(name)==sources[name]: unchanged+=1; continue
        with Image.open(src_path) as image:
            if ai is None: result=upscale(image,scale,wrapped)
            else:
                y=ai.rgba(np.asarray(image.convert("RGBA"),dtype=np.float32)/255,scale,wrapped)
                result=Image.fromarray(np.uint8(np.clip(y*255+.5,0,255)),"RGBA")
        fd,tmp=tempfile.mkstemp(prefix=".hd-",suffix=".png",dir=dest.parent); os.close(fd)
        try:
            result.save(tmp,format="PNG",optimize=False)
            if dest.exists() and dest.read_bytes()==Path(tmp).read_bytes(): unchanged+=1
            else: os.replace(tmp,dest)
        finally:
            Path(tmp).unlink(missing_ok=True)
        if len(rows)%50==0: record.write_text(json.dumps({**made,**sources}),encoding="utf-8")  # an interrupted build resumes
    if not rows: raise ValueError("selection produced no textures")
    out.mkdir(parents=True,exist_ok=True)
    record.write_text(json.dumps(sources),encoding="utf-8")
    # The runtime matches the original dimensions and reads the scale from the PNG.
    rows=[f"{k}\t{w}\t{h}\t0\t{(out/'textures'/name).stat().st_size}\t{name}" for k,w,h,name in rows]
    (out/"textures"/"textures_index.tsv").write_text(HEADER+"\n"+"\n".join(rows)+"\n",encoding="utf-8")
    (out/"mod.json").write_text(json.dumps({"name":"HD texture pack","version":"1.0","priority":100},indent=2)+"\n",encoding="utf-8")
    retired = tidy(out, apply=True, previous=made)
    return {"textures":len(rows),"unchanged":unchanged,"scale":scale,"skipped":skipped,"backup":retired["backup"]}

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument("dump",type=Path,nargs="+",help="dump or texture_catalog.py directories; the first with a key wins"); p.add_argument("out",type=Path)
    p.add_argument("--scale",type=int,choices=(2,4),default=2); p.add_argument("--min-size",type=int,default=1)
    p.add_argument("--include",action="append",default=[]); p.add_argument("--model",type=Path,help="Real-ESRGAN weights (.pth)"); p.add_argument("--exclude",action="append",default=[]); p.add_argument("--wrap",action="append",default=[])
    a=p.parse_args(); print(json.dumps(build(a.dump,a.out,a.scale,a.min_size,a.include,a.exclude,a.wrap,a.model),sort_keys=True))
if __name__=="__main__": main()
