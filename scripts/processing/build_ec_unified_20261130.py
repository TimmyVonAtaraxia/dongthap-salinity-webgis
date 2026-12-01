"""Build a research-only EC table with the merged SIWRR and OCR observations."""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from backend.paths import source_dir  # noqa: E402

from scripts.processing import build_ec_unified_20261129 as previous

OUT = ROOT / "data/derived/ec_unified_20261130"
NEW_SOURCES = ("bulletins_2016_2020_20261129", "nchmf_ocr_20261129")


def input_files() -> list[tuple[str, Path]]:
    inputs = previous.input_files()
    for source in NEW_SOURCES:
        path = source_dir(source) / "observed_salinity.csv"
        if not path.is_file():
            raise FileNotFoundError(path)
        inputs.append((source, path))
    return inputs


def build(out_dir: Path = OUT) -> dict:
    return previous.build(out_dir, inputs=input_files(), source_id="ec_unified_20261130",
                          use_role="research_and_audit; not_served")


if __name__ == "__main__":
    result = build()
    print(f"{result['source_rows']} source rows: {result['normalized_rows']} kept, "
          f"{result['rejected_rows']} rejected, {result['duplicate_rows']} duplicates")
