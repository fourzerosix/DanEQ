#!/usr/bin/env python3
"""Fills in index.html and makes web-sized copies of the pictures. Usage: build_pages.py OUT. Needs Pillow."""
import re
import sys
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
IMAGES, ART = ROOT / "assets" / "images", ROOT / "assets" / "art"
# these open the gallery; the other screenshots follow behind "More screenshots", newest first
FEATURED = ["daneq-2026-12-30-shoreline.png", "daneq-2026-12-30-skyline.png", "daneq-2026-12-30-parametric.png"]


def web(src, dest, size, quality=82):
    im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    im.thumbnail(size, Image.LANCZOS)
    im.save(dest, quality=quality)                       # a fresh file: no camera data, no location
    return im.size


def main():
    out = Path(sys.argv[1])
    img, art = out / "assets" / "images", out / "assets" / "art"
    for d in (img, art):
        d.mkdir(parents=True, exist_ok=True)
    for name in ("daneq-header.jpg", "daneq-header-wide.jpg", "daneq-icon.png", "social-card.jpg"):
        (img / name).write_bytes((IMAGES / name).read_bytes())
    web(IMAGES / "pops-n-danny-1600.jpg", img / "pops-and-dan.webp", (1100, 1100), 86)
    web(IMAGES / "Dan N I.jpg", img / "dan-and-me.webp", (1100, 1100), 90)
    for p in sorted(ART.glob("*.jpg")):
        (art / p.name).write_bytes(p.read_bytes())
        web(p, art / f"{p.stem}.webp", (900, 1200), 84)

    def shot(p, big):
        w, h = web(p, img / f"{p.stem}.webp", (1600, 1600) if big else (760, 760))
        full = f"assets/images/{p.stem}.webp" if big else f"assets/images/{p.stem}-full.webp"
        if not big:
            web(p, img / f"{p.stem}-full.webp", (1900, 1900))
        label = re.sub(r"^daneq-[\d-]+", "", p.stem).replace("-", " ").strip()
        alt = f"DanEQ in a terminal: {label}" if label else "DanEQ in a terminal"
        return f'    <a href="{full}"><img loading="lazy" width="{w}" height="{h}" src="assets/images/{p.stem}.webp" alt="{alt}"></a>'

    first = [IMAGES / n for n in FEATURED if (IMAGES / n).exists()]
    rest = [p for p in sorted(IMAGES.glob("daneq-2*.png"), reverse=True) if p not in first]
    gallery = "\n".join(shot(p, True) for p in first)
    if rest:
        gallery += f"\n    <details><summary>{len(rest)} more screenshots</summary><div>\n" + "\n".join(shot(p, False) for p in rest) + "\n    </div></details>"
    version = re.search(r'__version__ = "(.+?)"', (ROOT / "daneq" / "__init__.py").read_text(encoding="utf-8")).group(1)
    page = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    (out / "index.html").write_text(page.replace("@VERSION@", version).replace("@GALLERY@", gallery), encoding="utf-8")
    print(f"index.html for {version}, {len(first) + len(rest)} screenshots")


main()
