"""Pré-tri des annonces : modèles de la grille, lots, éditions limitées, marge, offre."""
from __future__ import annotations

import csv
import re
import unicodedata
from dataclasses import dataclass, field


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"[^a-z0-9+]+", " ", text)
    return f" {text.strip()} "


def _aliases(value: str) -> list[str]:
    return [normalize(a).strip() for a in (value or "").split(";") if a.strip()]


def _num(value) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(str(value).replace("€", "").replace(",", ".").strip())
    except ValueError:
        return None


@dataclass
class Target:
    marque: str
    modele: str
    marque_alias: list[str]
    modele_alias: list[str]
    modele_seul_ok: bool
    prix_neuf: float | None
    revente: float | None
    achat_max: float | None
    controle: str = ""

    @classmethod
    def from_record(cls, r: dict) -> "Target":
        return cls(
            marque=str(r.get("marque", "")),
            modele=str(r.get("modele", "")),
            marque_alias=_aliases(str(r.get("marque_alias", ""))),
            modele_alias=_aliases(str(r.get("modele_alias", ""))),
            modele_seul_ok=str(r.get("modele_seul_ok", "")).strip().lower() in ("oui", "yes", "true", "1"),
            prix_neuf=_num(r.get("prix_neuf")),
            revente=_num(r.get("revente")),
            achat_max=_num(r.get("achat_max")),
            controle=str(r.get("controle", "")),
        )


def load_targets_csv(path: str) -> list[Target]:
    with open(path, newline="", encoding="utf-8") as f:
        return [Target.from_record(r) for r in csv.DictReader(f)]


@dataclass
class Evaluation:
    kind: str | None = None
    target: Target | None = None
    brands: list[str] = field(default_factory=list)
    is_lot: bool = False
    is_limited: bool = False
    est_resale: float | None = None
    buy_max: float | None = None
    total_cost: float | None = None
    margin: float | None = None
    age_days: float | None = None
    offer: float | None = None
    reason: str = ""
    is_candidate: bool = False
    priority: float = 0.0


LOT_RE = re.compile(r" (lot|lots|boite|boites|lotto|lote|set|konvolut|paket|bundle|sammlung|"
                    r"x ?\d+|\d+ ?x|\d+ (?:leurres?|wobbler|koder|lures?)) ")
COUNT_RE = re.compile(r" (\d{1,3}) (leurres?|poissons? nageurs?|pieces?|lures?|esche|wobbler|koder|stuck) ")


def _contains(text: str, alias: str) -> bool:
    return f" {alias} " in text


def find_brands(text: str, targets: list[Target], extra_brands: dict) -> list[str]:
    brands = {}
    for t in targets:
        if any(_contains(text, a) for a in t.marque_alias):
            brands[t.marque] = True
    for name, aliases in (extra_brands or {}).items():
        if any(_contains(text, normalize(a).strip()) for a in aliases):
            brands[name] = True
    return list(brands)


def match_target(text: str, brand_text: str, targets: list[Target]) -> Target | None:
    best, best_len = None, 0
    for t in targets:
        brand_ok = any(_contains(text, a) or _contains(brand_text, a) for a in t.marque_alias)
        for alias in t.modele_alias:
            if _contains(text, alias) and (brand_ok or t.modele_seul_ok) and len(alias) > best_len:
                best, best_len = t, len(alias)
    return best


def suggested_offer(price: float, age_days: float | None, buy_max: float | None) -> float:
    """Offre conseillée selon l'ancienneté de l'annonce (règles du plan)."""
    if age_days is not None and age_days < 3 and buy_max is not None and price <= buy_max:
        return price
    if age_days is None:
        ratio = 0.8
    elif age_days < 3:
        ratio = 0.875
    elif age_days < 7:
        ratio = 0.8
    elif age_days < 30:
        ratio = 0.72
    else:
        ratio = 0.6
    offer = price * ratio
    if buy_max is not None:
        offer = min(offer, buy_max)
    return float(round(offer))


def evaluate(listing, targets: list[Target], cfg: dict) -> Evaluation:
    s = cfg["seuils"]
    text = normalize(listing.title + " " + (listing.description or "")[:300])
    title_text = normalize(listing.title)
    brand_text = normalize(listing.brand)
    ev = Evaluation(age_days=listing.age_days)
    shipping = listing.shipping if listing.shipping is not None else s["port_achat_estime"]
    if listing.price is not None:
        ev.total_cost = listing.price + listing.buyer_fee + shipping
    ev.brands = find_brands(text + brand_text, targets, cfg.get("marques_premium", {}))
    ev.is_lot = bool(LOT_RE.search(title_text))
    ev.is_limited = any(_contains(text, normalize(k).strip()) for k in cfg.get("mots_editions_limitees", []))

    target = None if ev.is_lot else match_target(text, brand_text, targets)
    if target:
        ev.target = target
        ev.kind = "modele"
        ev.est_resale = target.revente
        ev.buy_max = target.achat_max
    price = listing.price
    if target and target.revente and price is not None:
        ev.margin = target.revente - ev.total_cost - s["frais_revente"]
        ev.offer = target.achat_max if listing.is_auction else suggested_offer(price, ev.age_days, target.achat_max)
        offer_margin = target.revente - (ev.offer + listing.buyer_fee + shipping) - s["frais_revente"]
        if ev.margin >= s["marge_min_eur"] or (offer_margin >= s["marge_min_eur"] and ev.offer >= price * 0.55):
            ev.is_candidate = True
            ev.reason = f"{target.marque} {target.modele} sous le prix du marché"
            ev.priority = max(ev.margin, offer_margin)
    if price is not None and ev.is_limited and ev.brands and price <= s["prix_max_edition_limitee"]:
        ev.kind = ev.kind or "limite"
        ev.is_candidate = True
        ev.reason = (ev.reason + " ; " if ev.reason else "") + "édition limitée possible"
        ev.priority = max(ev.priority, 50)
    if price is not None and ev.is_lot and price <= s["prix_max_lot"]:
        m = COUNT_RE.search(title_text)
        count = int(m.group(1)) if m else None
        cheap_generic = bool(count and cfg.get("analyser_lots_generiques")
                             and price / count <= s["prix_max_par_piece_lot_generique"])
        if ev.brands or cheap_generic:
            ev.kind = "lot"
            ev.is_candidate = True
            ev.reason = "lot " + (f"avec {', '.join(ev.brands)}" if ev.brands
                                  else f"de {count} pièces à {price / count:.2f} € pièce")
            ev.priority = max(ev.priority, 30 + 5 * len(ev.brands))
    if (price is not None and not ev.is_candidate and ev.brands and not ev.is_lot and ev.target is None
            and price <= s["prix_max_marque_seule"]):
        ev.kind = "marque"
        ev.is_candidate = True
        ev.reason = f"{', '.join(ev.brands)} à petit prix, modèle à identifier"
        ev.priority = 20
    if price is not None and ev.offer is None and ev.is_candidate:
        ev.offer = suggested_offer(price, ev.age_days, None)
    return ev
