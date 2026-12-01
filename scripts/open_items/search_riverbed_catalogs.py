"""Record public metadata searches for a surveyed lower Tien River bed."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import requests

OUT = Path(__file__).resolve().parents[2] / "data/raw/terrain/riverbed_bathymetry_20261129"
TERMS = (
    "Mekong bathymetry", "Mekong riverbed", "Mekong channel bed",
    "multibeam Mekong delta", "Tien river bathymetry", "riverbed incision Mekong",
    "Hull 2018 Mekong bathymetry",
)


def main() -> None:
    session = requests.Session()
    session.headers.update({"User-Agent": "TLCN academic source verification/1.0"})
    entries = []
    for term in TERMS:
        url = "https://api.crossref.org/works"
        try:
            res = session.get(url, params={"query.bibliographic": term, "rows": 5}, timeout=20)
            res.raise_for_status()
            hits = [{"title": (i.get("title") or [""])[0], "doi": i.get("DOI", ""), "url": i.get("URL", "")}
                    for i in res.json()["message"]["items"]]
            entries.append({"catalog": "Crossref", "term": term, "url": res.url, "status": res.status_code, "hits": hits})
        except Exception as exc:
            entries.append({"catalog": "Crossref", "term": term, "url": url, "error": str(exc)})
    catalogs = [
        ("DataCite", "https://api.datacite.org/dois", {"query": "Mekong bathymetry", "page[size]": 5}),
        ("Zenodo", "https://zenodo.org/api/records", {"q": "Mekong bathymetry", "size": 5}),
        ("PANGAEA", "https://www.pangaea.de/advanced/search.php", {"query": "Mekong bathymetry"}),
        ("NERC EDS", "https://data-search.nerc.ac.uk/geonetwork/srv/eng/q", {"any": "Mekong bathymetry"}),
        ("Mendeley Data", "https://data.mendeley.com/api/datasets", {"query": "Mekong bathymetry"}),
    ]
    for name, url, params in catalogs:
        try:
            res = session.get(url, params=params, timeout=20)
            content = res.text[:5000]
            entries.append({"catalog": name, "term": "Mekong bathymetry", "url": res.url,
                            "status": res.status_code, "excerpt": content[:500]})
        except Exception as exc:
            entries.append({"catalog": name, "term": "Mekong bathymetry", "url": url, "error": str(exc)})
    try:
        url = "https://api.figshare.com/v2/articles/search"
        res = session.post(url, json={"search_for": "Mekong bathymetry", "page_size": 5}, timeout=20)
        hits = [{"title": h.get("title", ""), "doi": h.get("doi", ""), "url": h.get("url_public_html", "")}
                for h in res.json()] if res.ok and isinstance(res.json(), list) else []
        entries.append({"catalog": "figshare", "term": "Mekong bathymetry", "url": url,
                        "status": res.status_code, "hits": hits})
    except Exception as exc:
        entries.append({"catalog": "figshare", "term": "Mekong bathymetry", "url": url, "error": str(exc)})
    OUT.mkdir(parents=True, exist_ok=True)
    payload = {"searched_at_utc": datetime.now(timezone.utc).isoformat(), "entries": entries}
    (OUT / "search_inventory.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps([{"catalog": e["catalog"], "term": e["term"], "status": e.get("status"),
                       "hits": len(e.get("hits", [])), "error": e.get("error", "")[:80]} for e in entries],
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
