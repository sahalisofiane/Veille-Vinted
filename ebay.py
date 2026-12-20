"""Recherche d'annonces eBay via l'API officielle (Browse API)."""
from __future__ import annotations

import base64
import time
from datetime import datetime, timezone

import requests

from listing import Listing

TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
SCOPE = "https://api.ebay.com/oauth/api_scope"
SOURCE_NAMES = {"EBAY_FR": "eBay FR", "EBAY_DE": "eBay DE", "EBAY_IT": "eBay IT", "EBAY_ES": "eBay ES",
                "EBAY_GB": "eBay UK", "EBAY_US": "eBay US"}


class EbayError(RuntimeError):
    pass


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_item(x: dict, marketplace: str, now: datetime | None = None) -> Listing:
    now = now or datetime.now(timezone.utc)
    options = x.get("buyingOptions") or []
    is_auction = "AUCTION" in options and "FIXED_PRICE" not in options
    price = _float((x.get("currentBidPrice") or {}).get("value")) if is_auction else None
    if price is None:
        price = _float((x.get("price") or {}).get("value"))
    shipping = None
    for opt in x.get("shippingOptions") or []:
        cost = _float((opt.get("shippingCost") or {}).get("value"))
        if cost is not None:
            shipping = cost if shipping is None else min(shipping, cost)
    created = _parse_date(x.get("itemCreationDate"))
    ends = _parse_date(x.get("itemEndDate"))
    photos = [(x.get("image") or {}).get("imageUrl")] + [i.get("imageUrl") for i in x.get("additionalImages") or []]
    return Listing(
        source=SOURCE_NAMES.get(marketplace, marketplace),
        id=str(x.get("itemId")),
        title=x.get("title") or "",
        url=x.get("itemWebUrl") or "",
        price=price,
        shipping=shipping,
        condition=x.get("condition") or "",
        photos=[p for p in photos if p],
        age_days=(now - created).total_seconds() / 86400 if created else None,
        is_auction=is_auction,
        ends_in_hours=(ends - now).total_seconds() / 3600 if (ends and is_auction) else None,
    )


class EbayClient:
    def __init__(self, client_id: str, client_secret: str, timeout: int = 30):
        self.client_id = client_id
        self.client_secret = client_secret
        self.timeout = timeout
        self._token = None
        self._token_expiry = 0.0

    def _get_token(self) -> str:
        if self._token and time.time() < self._token_expiry - 60:
            return self._token
        basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        r = requests.post(TOKEN_URL, timeout=self.timeout,
                          headers={"Authorization": f"Basic {basic}",
                                   "Content-Type": "application/x-www-form-urlencoded"},
                          data={"grant_type": "client_credentials", "scope": SCOPE})
        if r.status_code != 200:
            raise EbayError(f"eBay refuse les identifiants (code {r.status_code}) : vérifie EBAY_CLIENT_ID "
                            f"et EBAY_CLIENT_SECRET (clés de production). Détail : {r.text[:200]}")
        data = r.json()
        self._token = data["access_token"]
        self._token_expiry = time.time() + int(data.get("expires_in", 7200))
        return self._token

    def search(self, query: str, marketplace: str = "EBAY_FR", limit: int = 100,
               price_max: float | None = None, category_id: str | None = None) -> list[Listing]:
        filters = ["buyingOptions:{FIXED_PRICE|AUCTION}"]
        if price_max:
            filters.append(f"price:[..{price_max}],priceCurrency:EUR")
        params = {"q": query, "sort": "newlyListed", "limit": min(limit, 200), "filter": ",".join(filters)}
        if category_id:
            params["category_ids"] = category_id
        for attempt in range(2):
            r = requests.get(SEARCH_URL, params=params, timeout=self.timeout, headers={
                "Authorization": f"Bearer {self._get_token()}",
                "X-EBAY-C-MARKETPLACE-ID": marketplace,
            })
            if r.status_code == 401 and attempt == 0:
                self._token = None
                continue
            if r.status_code != 200:
                raise EbayError(f"Recherche eBay en échec (code {r.status_code}) : {r.text[:200]}")
            return [parse_item(x, marketplace) for x in r.json().get("itemSummaries") or []]
        return []
