"""Audit dates against the preserved report headers and leave the raw CSV intact."""

import csv
from collections import Counter
from datetime import date
from functools import lru_cache
from html import unescape
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from backend.paths import source_dir  # noqa: E402
DATASETS = ("tiengiang_dry_bulletins_20261129", "tiengiang_dry_notices_20261129")
OUT = ROOT / "outputs/data_quality/enrichment_time_audit_20261129"
FIELDS = ("input_dataset", "source_row", "source_url", "observation_time", "available_at",
          "lag_days", "audit_flag", "corrected_observation_date", "evidence")
DATE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-]+(20\d{2})\b")


def dates(text: str) -> list[date]:
    result = []
    for day, month, year in DATE.findall(text):
        try:
            result.append(date(int(year), int(month), int(day)))
        except ValueError:
            continue
    return result


def plain(fragment: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def page_evidence(html: str) -> tuple[str, str]:
    title = re.search(r"<title\b[^>]*>(.*?)</title>", html, re.I | re.S)
    table = re.search(r"<table\b[^>]*>(.*?)</table>", html, re.I | re.S)
    rows = re.findall(r"<tr\b[^>]*>.*?</tr>", table[1], re.I | re.S) if table else []
    title_text = plain(title[1]) if title else ""
    opening = " ".join(filter(None, map(plain, rows[:3])))
    return title_text, opening


def parse_date(text: str) -> date | None:
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def audit_time(
    observation_time: str, available_at: str, evidence: tuple[str, str] = ("", "")
) -> tuple[int | str, str, str]:
    observed, available = parse_date(observation_time), parse_date(available_at)
    if observed is None:
        return "", "OBSERVATION_TIME_MISSING", ""
    if available is None:
        return "", "OK", ""
    lag = (available - observed).days
    if lag < 0:
        return lag, "AVAILABLE_BEFORE_OBSERVATION", ""
    if lag <= 30:
        return lag, "OK", ""
    title, opening = evidence
    body_dates = dates(opening)
    if body_dates:
        # The end of a stated reporting window takes precedence over its start
        # or the date typed in the page title.
        matching_day = [value for value in body_dates
                        if (value.month, value.day) == (observed.month, observed.day)]
        candidates = set(matching_day)
        if len(candidates) > 1:
            return lag, "YEAR_SUSPECT", ""
        published_date = next(iter(candidates)) if candidates else None
    else:
        title_dates = dates(title)
        published_date = title_dates[0] if len(title_dates) == 1 else None
    if published_date is None:
        return lag, "YEAR_SUSPECT", ""
    if published_date.year != observed.year:
        return lag, "YEAR_SUSPECT", published_date.isoformat()
    return lag, "REPOSTED_LATE", ""


@lru_cache(maxsize=64)
def evidence_for(folder: Path, url: str) -> tuple[str, str]:
    ids = parse_qs(urlsplit(url).query).get("id", [])
    if not ids or not ids[0].isdigit():
        return "", ""
    page = folder / "raw_html" / (ids[0] + ".html")
    if not page.is_file():
        return "", ""
    return page_evidence(page.read_text(encoding="utf-8", errors="replace"))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    counts = Counter()
    samples = []
    with (OUT / "time_audit.csv").open("w", newline="", encoding="utf-8") as target:
        writer = csv.writer(target, lineterminator="\n")
        writer.writerow(FIELDS)
        for dataset in DATASETS:
            folder = source_dir(dataset)
            with (folder / "observed_salinity.csv").open(newline="", encoding="utf-8-sig") as stream:
                for line, row in enumerate(csv.DictReader(stream), 2):
                    obs, available = row["observation_time"], row["available_at"]
                    lag, flag, corrected = audit_time(obs, available)
                    evidence = ("", "")
                    if flag == "YEAR_SUSPECT":
                        evidence = evidence_for(folder, row["source_url"])
                        lag, flag, corrected = audit_time(obs, available, evidence)
                    writer.writerow([dataset, line, row["source_url"], obs, available, lag,
                                     flag, corrected, " | ".join(filter(None, evidence))])
                    counts[flag] += 1
                    if corrected and len(samples) < 5:
                        samples.append((line, row["source_url"], obs, corrected, evidence[0]))
    summary = ["# Kiểm tra ngày trong bản tin", "", "| Cờ | Số hàng |", "| --- | ---: |"]
    summary.extend(f"| {flag} | {count:,} |".replace(",", ".") for flag, count in sorted(counts.items()))
    summary += ["", "Đối chiếu ngày trong phần mở đầu của bảng với tiêu đề trang. Ghi ngày sửa vào tệp kiểm tra và giữ nguyên tệp nguồn.", "",
                "| Dòng CSV | Ngày nguồn | Ngày sửa | Tiêu đề |", "| ---: | --- | --- | --- |"]
    summary.extend(f"| {line} | {obs} | {corrected} | [{title}]({url}) |"
                   for line, url, obs, corrected, title in samples)
    (OUT / "summary.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
    print(dict(counts))


if __name__ == "__main__":
    main()
