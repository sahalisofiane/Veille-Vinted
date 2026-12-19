"""Lecture des annonces Vinted publiques (sans compte, sans achat).

Vinted n'expose plus d'API publique : les annonces sont intégrées dans le code
de la page de recherche (flux « __next_f »). Ce module récupère la page et en
extrait la liste des annonces.
"""
from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass, field

import requests

BASE = "https://www.vinted.fr"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,\s*"((?:[^"\\]|\\.)*)"\]\)', re.S)
PHOTO_RE = re.compile(r'https://images1\.vinted\.net/t/[^"\s]+/f800/[^"\s]+')
DESC_RE = re.compile(r'"description":"((?:[^"\\]|\\.)*)"')
OG_DESC_RE = re.compile(r'<meta property="og:description" content="([^"]*)"')


class VintedBlocked(RuntimeError):
    """Vinted refuse les requêtes (blocage anti-robot ou limite de débit)."""


@dataclass
class Listing:
    id: int
    title: str
    url: str
    price: float
    service_fee: float
    brand: str
    condition: str
    favourites: int
    photos: list[str] = field(default_factory=list)
    is_business: bool = False

    @classmethod
    def from_raw(cls, raw: dict) -> "Listing | None":
        p = raw.get("productItem") or {}
        try:
            item_id = int(p.get("id") or raw.get("id"))
            price = float((p.get("price") or {}).get("amount"))
        except (TypeError, ValueError):
            return None
        box = p.get("itemBox") or {}
        brand = box.get("firstLine") or ""
        if brand == "$undefined":
            brand = ""
        condition = box.get("secondLine") or ""
        if condition == "$undefined":
            condition = ""
        fee = (p.get("serviceFee") or {}).get("amount")
        photos = [ph.get("url") for ph in (p.get("photos") or []) if ph.get("url")]
        url = p.get("url") or f"/items/{item_id}"
        if url.startswith("/"):
            url = BASE + url
        return cls(
            id=item_id,
            title=p.get("title") or "",
            url=url,
            price=price,
            service_fee=float(fee) if fee else 0.0,
            brand=brand,
            condition=condition,
            favourites=int(p.get("favouriteCount") or 0),
            photos=photos,
            is_business=bool((p.get("user") or {}).get("isBusiness")),
        )


def _rsc_text(html: str) -> str:
    """Recolle le flux de données de la page (morceaux échappés en JSON)."""
    parts = []
    for m in PUSH_RE.finditer(html):
        try:
            parts.append(json.loads('"' + m.group(1) + '"'))
        except json.JSONDecodeError:
            continue
    return "".join(parts)


def _extract_json_value(text: str, start: int):
    """Décode la valeur JSON (tableau ou objet) qui commence à `start`."""
    value, _ = json.JSONDecoder().raw_decode(text, start)
    return value


def parse_catalog_html(html: str) -> list[Listing]:
    text = _rsc_text(html)
    key = '"items":{"items":['
    i = text.find(key)
    if i < 0:
        return []
    try:
        raw_items = _extract_json_value(text, i + len(key) - 1)
    except json.JSONDecodeError:
        return []
    listings = []
    for raw in raw_items:
        if isinstance(raw, dict) and "productItem" in raw:
            listing = Listing.from_raw(raw)
            if listing:
                listings.append(listing)
    return listings


def parse_item_html(html: str) -> tuple[str, list[str]]:
    """Renvoie (description, photos grand format) d'une page d'annonce."""
    text = _rsc_text(html)
    desc = ""
    m = DESC_RE.search(text)
    if m:
        try:
            desc = json.loads('"' + m.group(1) + '"')
        except json.JSONDecodeError:
            desc = m.group(1)
    if not desc:
        m = OG_DESC_RE.search(html)
        desc = m.group(1) if m else ""
    photos = list(dict.fromkeys(PHOTO_RE.findall(text)))
    return desc, photos


class VintedClient:
    def __init__(self, delay: tuple[float, float] = (2.0, 4.0), timeout: int = 30):
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "fr-FR,fr;q=0.9",
            }
        )
        self.delay = delay
        self.timeout = timeout

    def _pause(self):
        time.sleep(random.uniform(*self.delay))

    def _get(self, url: str, params=None) -> str:
        last_status = None
        for attempt in range(3):
            try:
                r = self.session.get(url, params=params, timeout=self.timeout)
            except requests.RequestException as e:
                last_status = type(e).__name__
                time.sleep(5 * (attempt + 1))
                continue
            last_status = r.status_code
            if r.status_code == 200:
                return r.text
            if r.status_code in (403, 429, 503):
                time.sleep(15 * (attempt + 1))
                continue
            r.raise_for_status()
        raise VintedBlocked(f"Vinted a refusé la requête (code {last_status}) : {url}")

    def search(self, query: str, catalog_id: int | None = None, page: int = 1,
               price_to: float | None = None) -> list[Listing]:
        params = [("search_text", query), ("order", "newest_first"), ("page", page)]
        if catalog_id:
            params.append(("catalog[]", catalog_id))
        if price_to:
            params.append(("price_to", price_to))
        html = self._get(BASE + "/catalog", params)
        self._pause()
        return parse_catalog_html(html)

    def item_details(self, url: str) -> tuple[str, list[str]]:
        html = self._get(url)
        self._pause()
        return parse_item_html(html)
