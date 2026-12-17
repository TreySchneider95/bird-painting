"""Download appropriately licensed real recordings into the library.

Providers, in order of preference:

* xeno-canto (API v3) when XENO_CANTO_API_KEY is set: field recordings with
  quality ratings. Licences vary per recording (often CC BY-NC-SA): fine for
  this private, non-commercial test rig; each file's licence is recorded.
* Wikimedia Commons otherwise (no key): only files whose licence is public
  domain, CC0, CC BY or CC BY-SA are taken. Spoken name pronunciations
  (Lingua Libre "LL-Q…" files) are excluded.
* BirdNET-Go's own sample soundscape (5 North American species), pinned to a
  commit of its repository (CC BY-NC-SA 4.0).

Every download is recorded in the species folder's attribution.json.
"""

from __future__ import annotations

import html
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .library import SOUNDSCAPE_KEY, folder_name

log = logging.getLogger(__name__)

USER_AGENT = "bird-painting-birdsim/0.1 (personal test rig; +https://github.com/tphakala/birdnet-go)"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
XC_API = "https://xeno-canto.org/api/3/recordings"
SOUNDSCAPE_URL = (
    "https://raw.githubusercontent.com/tphakala/birdnet-go/"
    "75819598842ead5263d2c78291cf34a1a610b767/soundscape.wav"
)
_FREE = re.compile(r"^(public domain|pd|cc0|cc by(-sa)? \d)", re.IGNORECASE)
_AUDIO_MIME = {"audio/ogg", "application/ogg", "audio/mpeg", "audio/wav", "audio/x-wav", "audio/flac", "audio/webm"}
_TAGS = re.compile(r"<[^>]+>")
_XC_TITLE = re.compile(r"\bxc\d+")


@dataclass
class Found:
    url: str
    filename: str
    attribution: dict


def _clean(text: str) -> str:
    return html.unescape(_TAGS.sub("", text or "")).strip()


class Fetcher:
    def __init__(self, root: Path, xc_key: str = "", client: httpx.Client | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.root = root
        self.xc_key = xc_key
        self.client = client or httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=60,
                                             follow_redirects=True)
        self.sleep = sleep

    # -- HTTP with polite retries ---------------------------------------------

    def _get(self, url: str, **kwargs) -> httpx.Response:
        for attempt in range(5):
            response = self.client.get(url, **kwargs)
            if response.status_code not in (429, 503):
                response.raise_for_status()
                return response
            wait = float(response.headers.get("Retry-After") or 10 * (attempt + 1))
            log.info("rate limited by %s, waiting %.0fs", urlparse(url).netloc, wait)
            self.sleep(min(wait, 120))
        response.raise_for_status()
        return response

    # -- providers ---------------------------------------------------------------

    def commons(self, scientific: str, common: str, limit: int) -> list[Found]:
        # Commons search occasionally answers 200 with nothing (seen in testing
        # for a species it returned 17 files for seconds later), so a second,
        # simpler query runs after a pause before giving up.
        queries = (
            f'"{scientific}" OR "{common}" filetype:audio -intitle:"LL-Q"',
            f'"{scientific}" filetype:audio',
        )
        for attempt, query in enumerate(queries):
            if attempt:
                self.sleep(3)
            found = self._commons_query(query, scientific, common, limit)
            if found:
                return found
        return []

    def _commons_query(self, query: str, scientific: str, common: str, limit: int) -> list[Found]:
        data = self._get(COMMONS_API, params={
            "action": "query", "format": "json", "generator": "search", "gsrsearch": query,
            "gsrnamespace": 6, "gsrlimit": 40, "prop": "imageinfo",
            "iiprop": "url|extmetadata|size|mime",
        }).json()  # fmt: skip
        pages = (data.get("query") or {}).get("pages", {}).values()
        log.info("Commons search %r: %d files", query, len(pages))
        genus = scientific.split()[0].lower()
        candidates = []
        for page in pages:
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata") or {}
            title = page.get("title", "")
            licence = _clean(meta.get("LicenseShortName", {}).get("value", ""))
            lowered = title.lower()
            if (
                info.get("mime") not in _AUDIO_MIME
                or not _FREE.match(licence)
                or "ll-q" in lowered
                or not (genus in lowered or common.lower() in lowered)
                or not 30_000 <= info.get("size", 0) <= 15_000_000
            ):
                continue
            # Prefer xeno-canto field recordings mirrored to Commons, then longer files.
            score = (bool(_XC_TITLE.search(lowered)), info.get("size", 0))
            candidates.append((score, Found(
                url=info["url"],
                filename=Path(urlparse(info["url"]).path).name,
                attribution={
                    "source": "Wikimedia Commons",
                    "title": title,
                    "page": info.get("descriptionurl"),
                    "artist": _clean(meta.get("Artist", {}).get("value", "")),
                    "license": licence,
                    "license_url": meta.get("LicenseUrl", {}).get("value"),
                },
            )))
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        return [found for _, found in candidates[:limit]]

    def xeno_canto(self, scientific: str, limit: int) -> list[Found]:
        genus, species = scientific.split()[:2]
        data = self._get(XC_API, params={
            "query": f'gen:{genus} sp:{species} q:A len:5-90', "key": self.xc_key, "per_page": 50,
        }).json()  # fmt: skip
        recordings = sorted(
            data.get("recordings", []),
            key=lambda r: ("song" not in (r.get("type") or ""), r.get("id", "")),
        )
        out = []
        for rec in recordings[:limit]:
            url = rec["file"] if rec["file"].startswith("http") else "https:" + rec["file"]
            out.append(Found(
                url=url,
                filename=f"XC{rec['id']}{Path(rec.get('file-name') or '.mp3').suffix or '.mp3'}",
                attribution={
                    "source": "xeno-canto",
                    "title": f"XC{rec['id']} {rec.get('en', '')} ({rec.get('type', '')})",
                    "page": f"https://xeno-canto.org/{rec['id']}",
                    "artist": rec.get("rec", ""),
                    "license": rec.get("lic", ""),
                    "license_url": ("https:" + rec["lic"]) if rec.get("lic", "").startswith("//") else rec.get("lic"),
                },
            ))
        return out

    # -- downloading ----------------------------------------------------------

    def _save(self, key: str, items: list[Found]) -> int:
        folder = self.root / key
        folder.mkdir(parents=True, exist_ok=True)
        ledger_path = folder / "attribution.json"
        ledger = json.loads(ledger_path.read_text()) if ledger_path.exists() else []
        known = {entry["file"] for entry in ledger}
        saved = 0
        for item in items:
            if item.filename in known:
                continue
            target = folder / item.filename
            target.write_bytes(self._get(item.url).content)
            ledger.append({"file": item.filename, **item.attribution})
            saved += 1
            self.sleep(1.0)  # be gentle with the providers
        ledger_path.write_text(json.dumps(ledger, indent=2, ensure_ascii=False))
        return saved

    def species(self, scientific: str, common: str, per_species: int = 2) -> str:
        if self.xc_key:
            found = self.xeno_canto(scientific, per_species)
            provider = "xeno-canto"
        else:
            found = []
            provider = "Wikimedia Commons"
        if not found:
            found = self.commons(scientific, common, per_species)
            provider = "Wikimedia Commons"
        if not found:
            return f"{common}: no suitably licensed recording found"
        saved = self._save(folder_name(scientific), found)
        return f"{common}: {saved} new from {provider} ({len(found) - saved} already present)"

    def soundscape(self) -> str:
        found = Found(SOUNDSCAPE_URL, "soundscape.wav", {
            "source": "BirdNET-Go repository",
            "title": "soundscape.wav (BirdNET-Go test recording)",
            "page": "https://github.com/tphakala/birdnet-go",
            "artist": "BirdNET-Go project",
            "license": "CC BY-NC-SA 4.0",
            "license_url": "https://creativecommons.org/licenses/by-nc-sa/4.0/",
        })  # fmt: skip
        saved = self._save(SOUNDSCAPE_KEY, [found])
        return f"sample soundscape: {'downloaded' if saved else 'already present'}"
