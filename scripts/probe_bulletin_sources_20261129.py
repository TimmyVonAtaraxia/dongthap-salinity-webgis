"""Record public bulletin portal reachability without bypassing site controls."""
import json
from pathlib import Path
import requests

URLS = [
    "http://thuyloitiengiang.vn/web/thuyloitiengiang/chi-tiet-tin-tuc?id=464847",
    "https://data.opendevelopmentmekong.net/api/3/action/package_search?q=saline%20intrusion",
    "https://nchmf.gov.vn",
]
out = []
for url in URLS:
    try:
        response = requests.get(url, timeout=15)
        out.append({"url": url, "status": response.status_code, "bytes": len(response.content),
                    "final_url": response.url, "preview": response.text[:160]})
    except Exception as exc:
        out.append({"url": url, "error": f"{type(exc).__name__}: {exc}"})
path = Path(__file__).resolve().parents[1] / "docs/bulletin_source_probe_20261129.json"
path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(path)
