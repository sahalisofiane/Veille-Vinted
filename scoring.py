"""Pré-tri des annonces : reconnaissance des modèles de la grille, marge, offre."""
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
            marque=r.get("marque", ""),
            modele=r.get("modele", ""),
            marque_alias=_aliases(r.get("marque_alias", "")),
            modele_alias=_aliases(r.get("modele_alias", "")),
            modele_seul_ok=str(r.get("modele_seul_ok", "")).strip().lower() in ("oui", "yes", "true", "1"),
            prix_neuf=_num(r.get("prix_neuf")),
            revente=_num(r.get("revente")),
            achat_max=_num(r.get("achat_max")),
            controle=r.get("controle", ""),
        )


def load_targets_csv(path: str) -> list[Target]:
    with open(path, newline="", encoding="utf-8") as f:
        return [Target.from_record(r) for r in csv.DictReader(f)]


@dataclass
class Evaluation:
    kind: str | None = None            # "modele", "marque", "lot", "limite"
    target: Target | None = None
    brands: list[str] = field(default_factory=list)
    is_lot: bool = False
    is_limited: bool = False
    est_resale: float | None = None
    buy_max: float | None = None
    total_cost: float = 0.0
    margin: float | None = None
    age_days: float | None = None
    offer: float | None = None
    reason: str = ""
    is_candidate: bool = False
    priority: float = 0.0


LOT_RE = re.compile(r" (lot|lots|boite|boites|lotto|lote|set|x ?\d+|\d+ ?x|\d+ leurres?) ")
COUNT_RE = re.compile(r" (\d{1,3}) (leurres?|poissons? nageurs?|pieces?|lures?|esche) ")


def _contains(text: str, alias: str) -> bool:
    return f" {alias} " in text


def find_brands(text: str, targets: list[Target], extra_brands: dict[str, list[str]]) -> list[str]:
    brands = {}
    for t in targets:
        if any(_contains(text, a) for a in t.marque_alias):
            brands[t.marque] = True
    for name, aliases in extra_brands.items():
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
    """Offre conseillée selon l'ancienneté (règles du plan)."""
    if age_days is not None and age_days < 3 and buy_max is not None and price <= buy_max:
        return price  # acheter tout de suite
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


def estimate_age_days(item_id: int, ref_id: int, ids_per_day: float) -> float:
    return max(0.0, (ref_id - item_id) / ids_per_day)


def evaluate(listing, targets: list[Target], cfg: dict, ref_id: int) -> Evaluation:
    s = cfg["seuils"]
    text = normalize(listing.title)
    brand_text = normalize(listing.brand)
    ev = Evaluation()
    ev.age_days = estimate_age_days(listing.id, ref_id, cfg.get("ids_par_jour", 17_000_000))
    ev.total_cost = listing.price + listing.service_fee + s["port_achat_estime"]
    ev.brands = find_brands(text + brand_text, targets, cfg.get("marques_premium", {}))
    ev.is_lot = bool(LOT_RE.search(text))
    ev.is_limited = any(_contains(text, normalize(k).strip()) for k in cfg.get("mots_editions_limitees", []))

    target = None if ev.is_lot else match_target(text, brand_text, targets)
    if target and target.revente:
        ev.kind = "modele"
        ev.target = target
        ev.est_resale = target.revente
        ev.buy_max = target.achat_max
        ev.margin = target.revente - ev.total_cost - s["frais_revente"]
        ev.offer = suggested_offer(listing.price, ev.age_days, target.achat_max)
        offer_margin = target.revente - (ev.offer + listing.service_fee + s["port_achat_estime"]) - s["frais_revente"]
        if ev.margin >= s["marge_min_eur"] or offer_margin >= s["marge_min_eur"]:
            ev.is_candidate = True
            ev.reason = f"{target.marque} {target.modele} sous le prix du marché"
            ev.priority = max(ev.margin, offer_margin)
    if ev.is_limited and ev.brands and listing.price <= s["prix_max_edition_limitee"]:
        ev.kind = ev.kind or "limite"
        ev.is_candidate = True
        ev.reason = (ev.reason + " ; " if ev.reason else "") + "édition limitée possible"
        ev.priority = max(ev.priority, 50)
    if ev.is_lot and listing.price <= s["prix_max_lot"]:
        m = COUNT_RE.search(text)
        count = int(m.group(1)) if m else None
        cheap_generic = count and cfg.get("analyser_lots_generiques") and listing.price / count <= s["prix_max_par_piece_lot_generique"]
        if ev.brands or cheap_generic:
            ev.kind = "lot"
            ev.is_candidate = True
            ev.reason = "lot " + (f"avec {', '.join(ev.brands)}" if ev.brands else f"de {count} pièces à {listing.price / count:.2f} € pièce")
            ev.priority = max(ev.priority, 30 + 5 * len(ev.brands))
    if not ev.is_candidate and ev.brands and not ev.is_lot and listing.price <= s["prix_max_marque_seule"]:
        ev.kind = "marque"
        ev.is_candidate = True
        ev.reason = f"{', '.join(ev.brands)} à petit prix, modèle à identifier"
        ev.priority = 20
    if ev.is_candidate and ev.offer is None:
        ev.offer = suggested_offer(listing.price, ev.age_days, None)
    return ev
