"""Download the official legal texts listed in tools/sources.json.

The files are fetched from the EU Publications Office (cellar) via content
negotiation and verified against the SHA-256 recorded in sources.json, so the
extraction in tools/extract.py is reproducible byte for byte.

Usage:
    python tools/fetch_sources.py <output-dir>
"""

from __future__ import annotations

import hashlib
import json
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CELLAR = "http://publications.europa.eu/resource/celex/{celex}"
HEADERS = {
    "User-Agent": "cbamkit-source-fetcher",
    "Accept": "application/xhtml+xml;q=0.9, text/html;q=0.8",
    "Accept-Language": "eng",
}


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    out = Path(argv[1])
    out.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))
    bad = 0
    for doc in manifest["documents"]:
        target = out / f"{doc['celex']}.xhtml"
        if not target.exists():
            req = urllib.request.Request(CELLAR.format(celex=doc["celex"]), headers=HEADERS)
            with urllib.request.urlopen(req, timeout=300) as resp:
                target.write_bytes(resp.read())
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        status = "ok" if digest == doc["sha256"] else "HASH MISMATCH (document changed?)"
        bad += status != "ok"
        print(f"{doc['celex']:<22} {status}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
