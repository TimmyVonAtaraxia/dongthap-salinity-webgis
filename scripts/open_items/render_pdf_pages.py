"""Render six image-only bulletin pages at 200 dpi with installed Poppler."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

MAIN_RAW = Path(r"D:\Study\TLCN\data\external\nchmf_salinity_20261129\raw")
OUT = Path(__file__).resolve().parents[2] / "data/external/nchmf_ocr_20261129/pages"
PAGE_SPECS = (("22905", 2), ("22905", 4), ("22844", 2), ("22844", 4),
              ("19054", 1), ("19054", 2))


def render_pages(out_dir: Path = OUT) -> list[Path]:
    exe = shutil.which("pdftoppm")
    if exe is None:
        raise RuntimeError("pdftoppm is not installed")
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for stem, page in PAGE_SPECS:
        prefix = out_dir / f"{stem}_p{page}"
        subprocess.run([exe, "-f", str(page), "-l", str(page), "-singlefile",
                        "-r", "200", "-png", str(MAIN_RAW / f"{stem}.pdf"), str(prefix)],
                       check=True, capture_output=True)
        image = prefix.with_suffix(".png")
        if not image.is_file():
            raise RuntimeError(f"Render missing {image}")
        paths.append(image)
    return paths


if __name__ == "__main__":
    for path in render_pages():
        print(path)
