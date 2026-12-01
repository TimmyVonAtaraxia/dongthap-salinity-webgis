"""Render the six audited bulletin pages at 200 dpi with an available renderer."""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCAL_RAW = ROOT / "data/raw/observations/nchmf_ocr_20261129/source_pdf"
MAIN_RAW = ROOT / "data/raw/observations/nchmf_salinity_20261129/raw"
OUT = ROOT / "data/raw/observations/nchmf_ocr_20261129/pages"
PAGE_SPECS = (("22905", 2), ("22905", 4), ("22844", 2), ("22844", 4),
              ("19054", 1), ("19054", 2))


def available_renderer() -> str | None:
    if importlib.util.find_spec("fitz") is not None:
        return "PyMuPDF"
    if importlib.util.find_spec("pypdfium2") is not None:
        return "pypdfium2"
    if shutil.which("pdftoppm"):
        return "pdftoppm"
    return None


def _render(source: Path, page: int, image: Path, renderer: str) -> None:
    if renderer == "PyMuPDF":
        import fitz
        with fitz.open(source) as document:
            document[page - 1].get_pixmap(dpi=200).save(image)
    elif renderer == "pypdfium2":
        import pypdfium2
        document = pypdfium2.PdfDocument(str(source))
        try:
            document[page - 1].render(scale=200 / 72).to_pil().save(image)
        finally:
            document.close()
    else:
        subprocess.run([shutil.which("pdftoppm"), "-f", str(page), "-l", str(page),
                        "-singlefile", "-r", "200", "-png", str(source), str(image.with_suffix(""))],
                       check=True, capture_output=True)
    if not image.is_file() or image.stat().st_size == 0:
        raise RuntimeError(f"Render missing {image}")


def render_pages(out_dir: Path = OUT) -> list[Path]:
    renderers = []
    if importlib.util.find_spec("fitz") is not None:
        renderers.append("PyMuPDF")
    if importlib.util.find_spec("pypdfium2") is not None:
        renderers.append("pypdfium2")
    if shutil.which("pdftoppm"):
        renderers.append("pdftoppm")
    if not renderers:
        raise RuntimeError("No PDF renderer available: PyMuPDF, pypdfium2, pdftoppm")
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for stem, page in PAGE_SPECS:
        source = LOCAL_RAW / f"{stem}.pdf"
        if not source.is_file():
            source = MAIN_RAW / f"{stem}.pdf"
        image = out_dir / f"{stem}_p{page}.png"
        errors = []
        for renderer in renderers:
            try:
                _render(source, page, image, renderer)
                break
            except Exception as exc:
                image.unlink(missing_ok=True)
                errors.append(f"{renderer}: {exc}")
        else:
            raise RuntimeError(f"Cannot render {source} page {page}: {'; '.join(errors)}")
        paths.append(image)
    return paths


if __name__ == "__main__":
    for path in render_pages():
        print(path)
