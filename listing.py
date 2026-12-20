"""Format commun d'une annonce, quelle que soit sa source (eBay, Vinted)."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Listing:
    source: str                      # "eBay FR", "eBay DE", "Vinted (envoyé)"
    id: str
    title: str
    url: str
    price: float | None              # None : prix inconnu
    buyer_fee: float = 0.0           # frais acheteur (protection Vinted…)
    shipping: float | None = None    # port affiché, None si inconnu
    brand: str = ""
    condition: str = ""
    favourites: int = 0
    photos: list[str] = field(default_factory=list)          # adresses d'images
    images: list[tuple[bytes, str]] = field(default_factory=list)  # images reçues (contenu, type)
    description: str = ""
    is_business: bool = False
    age_days: float | None = None
    is_auction: bool = False
    ends_in_hours: float | None = None
