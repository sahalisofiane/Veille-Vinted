"""Agent de veille leurres japonais : eBay automatique + annonces Vinted envoyées sur Telegram.

    python main.py             passage complet
    python main.py --dry-run   test : affiche les pistes eBay, n'écrit rien, ne lit pas Telegram
"""
from __future__ import annotations

import argparse
import csv
import logging
import os
import sys
from datetime import date, datetime
from pathlib import Path

import yaml

import inbox
import telegram_bot as tg
from ai import AIAuthError, analyse
from ebay import EbayClient, EbayError
from scoring import Target, evaluate, load_targets_csv
from sheets import Sheet, opportunity_row
from vinted import VintedBlocked, fetch_item

ROOT = Path(__file__).resolve().parent
log = logging.getLogger("agent")

OFFER_RULE = ("moins de 3 jours : acheter si le prix est sous l'achat max, sinon offre à 85-90 % ; "
              "3 à 7 jours : 80 % ; 1 à 4 semaines : 70-75 % ; plus d'un mois : 60 %. "
              "Enchère : enchère maximale = achat max.")


def load_config(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def decide(ev, ai: dict, listing, cfg: dict):
    """Fusionne la pré-analyse et l'avis de l'IA : (reco, revente, marge, offre)."""
    s = cfg["seuils"]

    def num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    resale = num(ai.get("valeur_revente_totale_eur")) or ev.est_resale
    offer = num(ai.get("offre_conseillee_eur")) or ev.offer
    price = listing.price if listing.price is not None else num(ai.get("prix_lu_eur"))
    margin = None
    if resale is not None and (offer or price):
        n = int(num(ai.get("nb_pieces_total")) or 1) if ev.is_lot else 1
        shipping = listing.shipping if listing.shipping is not None else s["port_achat_estime"]
        margin = resale - ((offer or price) + listing.buyer_fee + shipping) - s["frais_revente"] * max(1, min(n, 10))
    reco = str(ai.get("recommandation") or "")
    if not reco:
        if margin is None:
            reco = "à vérifier"
        elif margin >= s["marge_min_eur"]:
            reco = "encherir" if listing.is_auction else "faire_une_offre"
        else:
            reco = "ignorer"
    if "lev" in str(ai.get("risque_contrefacon", "")).lower():  # « eleve » ou « élevé »
        reco = "ignorer"
    return reco.replace("_", " ").replace("encherir", "enchérir"), resale, margin, offer


TIERS = ("tri", "expert")
DEFAULT_TIERS = {
    "tri": {"modele": "claude-haiku-5-5", "max_photos": 2, "max_appels_par_jour": 200},
    "expert": {"modele": "claude-sonnet-5-5", "max_photos": 4, "max_appels_par_jour": 40},
}


class AIBudget:
    """Deux niveaux d'analyse : « tri » (Haiku, bon marché) et « expert » (Sonnet, plus fin)."""

    def __init__(self, cfg: dict, api_key: str | None, used_today: dict, dry_run: bool):
        ia = cfg.get("ia", {})
        self.enabled = bool(ia.get("active") and api_key and not dry_run)
        self.api_key = api_key
        self.tiers = {t: {**DEFAULT_TIERS[t], **(ia.get(t) or {})} for t in TIERS}
        self.used = {t: int(used_today.get(t, 0)) for t in TIERS}
        self.confirm = bool(ia.get("confirmer_avec_expert", True))
        self.problem = "" if api_key else "pas de clé ANTHROPIC_API_KEY"

    def available(self, tier: str) -> bool:
        return self.enabled and self.used[tier] < self.tiers[tier]["max_appels_par_jour"]

    def run(self, listing, ev, targets, tier: str = "tri") -> dict:
        if not self.available(tier):
            return {}
        t = self.tiers[tier]
        try:
            result = analyse(self.api_key, t["modele"], listing, ev, targets, OFFER_RULE, t["max_photos"])
            self.used[tier] += 1
            return result
        except AIAuthError as e:
            self.enabled = False
            self.problem = f"clé Claude refusée ({str(e)[:120]})"
            log.error("Clé Claude refusée : l'analyse IA est coupée pour ce passage.")
        except Exception as e:  # une annonce en échec ne doit pas arrêter le passage
            msg = f"{type(e).__name__} : {str(e)[:200]}"
            log.warning("Analyse IA impossible : %s", msg)
            self.problem = self.problem or f"erreur IA ({msg})"
        return {}


def is_alert(reco: str, margin, cfg: dict) -> bool:
    return (reco in ("acheter", "faire une offre", "enchérir") and margin is not None
            and margin >= cfg["seuils"]["marge_min_alerte_eur"])


def ebay_pass(cfg, targets, seen, budget, alert, dry_run) -> tuple[list, int, str]:
    e_cfg = cfg.get("ebay", {})
    cid, secret = os.environ.get("EBAY_CLIENT_ID"), os.environ.get("EBAY_CLIENT_SECRET")
    if not (cid and secret):
        return [], 0, "eBay non configuré (EBAY_CLIENT_ID / EBAY_CLIENT_SECRET manquants)"
    client = EbayClient(cid, secret)
    listings = {}
    try:
        for query in e_cfg.get("recherches", []):
            for mp in e_cfg.get("marketplaces", ["EBAY_FR"]):
                for item in client.search(query, mp, e_cfg.get("resultats_par_recherche", 100),
                                          cfg["seuils"].get("prix_max_recherche"), e_cfg.get("categorie")):
                    listings[item.id] = item
    except EbayError as e:
        log.error("%s", e)
        if not listings:
            return [], 0, str(e)
    max_age = e_cfg.get("age_max_jours", 3)
    candidates = []
    for item in listings.values():
        if item.id in seen or (item.age_days is not None and item.age_days > max_age and not item.is_auction):
            continue
        if item.is_auction and (item.ends_in_hours is None or item.ends_in_hours > e_cfg.get("encheres_fin_max_heures", 48)):
            continue
        ev = evaluate(item, targets, cfg)
        if ev.is_candidate:
            candidates.append((item, ev))
    candidates.sort(key=lambda c: c[1].priority, reverse=True)
    log.info("eBay : %d annonces lues, %d nouvelles pistes", len(listings), len(candidates))
    rows, alerts = [], 0
    for item, ev in candidates[: cfg.get("max_pistes_par_passage", 15)]:
        ai = budget.run(item, ev, targets, "tri")
        reco, resale, margin, offer = decide(ev, ai, item, cfg)
        if (budget.confirm and ai and is_alert(reco, margin, cfg) and budget.available("expert")):
            # Piste prometteuse : contre-expertise par le modèle fin avant de t'alerter.
            expert = budget.run(item, ev, targets, "expert")
            if expert:
                ai = {**expert, "resume": "[vérifié] " + str(expert.get("resume", ""))}
                reco, resale, margin, offer = decide(ev, ai, item, cfg)
        if dry_run:
            print(f"[{reco}] {item.source} | {item.title} | {item.price} € | revente≈{resale} | "
                  f"marge≈{margin} | offre {offer} | {ev.reason}\n    {item.url}")
            continue
        rows.append(opportunity_row(item, ev, ai, reco, resale, margin, offer))
        if alert and is_alert(reco, margin, cfg):
            if alert(tg.format_verdict(item, ev, reco, resale, margin, offer, ai),
                     item.photos[0] if item.photos else None):
                alerts += 1
    return rows, alerts, f"OK ({len(listings)} annonces lues)"


def telegram_pass(cfg, targets, budget, token, chat_id, offset) -> tuple[list, int | None, int]:
    updates = tg.get_updates(token, offset)
    if not updates:
        return [], offset, 0
    new_offset = max(u["update_id"] for u in updates) + 1
    rows, handled = [], 0
    for req in inbox.group_requests(updates, chat_id):
        try:
            row = handle_request(req, cfg, targets, budget, token, chat_id)
        except Exception as e:  # une annonce en échec ne doit pas bloquer les suivantes
            log.exception("Annonce Telegram en échec")
            tg.send(token, chat_id, f"Je n'ai pas pu traiter cet envoi ({type(e).__name__}). "
                    "Renvoie-le, je réessaierai au prochain passage.", reply_to=req["message_id"])
            continue
        if row:
            rows.append(row)
            handled += 1
    return rows, new_offset, handled


def image_type(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def handle_request(req, cfg, targets, budget, token, chat_id) -> list | None:
    text = "\n".join(req["texts"])
    if inbox.is_help(text) or (not req["photos"] and not inbox.VINTED_URL_RE.search(text)):
        tg.send(token, chat_id, inbox.HELP_TEXT, reply_to=req["message_id"])
        return None
    parsed = inbox.parse_request(req)
    listing = inbox.make_listing(parsed, req)
    for file_id in req["photos"][:4]:
        data = tg.download_file(token, file_id)
        if data:
            listing.images.append((data, image_type(data)))
    if parsed["url"]:
        try:
            page = fetch_item(parsed["url"])
            listing.title = listing.title or page["title"]
            listing.description = page["description"]
            listing.photos = page["photos"][:4]
            if listing.price is None:
                listing.price = page["price"]
        except VintedBlocked:
            if not listing.images:
                tg.send(token, chat_id, "Vinted m'empêche d'ouvrir ce lien. Renvoie-le avec 2 à 4 "
                        "captures d'écran (photos et prix) dans le même envoi.", reply_to=req["message_id"])
                return None
    ev = evaluate(listing, targets, cfg)
    ai = budget.run(listing, ev, targets, "expert") or budget.run(listing, ev, targets, "tri")
    if not ai:
        why = budget.problem or "réponse de l'IA illisible"
        tg.send(token, chat_id, f"Analyse IA impossible : {why}", reply_to=req["message_id"])
    reco, resale, margin, offer = decide(ev, ai, listing, cfg)
    tg.send(token, chat_id, tg.format_verdict(listing, ev, reco, resale, margin, offer, ai),
            reply_to=req["message_id"])
    return opportunity_row(listing, ev, ai, reco, resale, margin, offer)


def run(config_path: Path, dry_run: bool) -> int:
    cfg = load_config(config_path)
    env = os.environ
    sa_json = env.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    if not sa_json and env.get("GOOGLE_SERVICE_ACCOUNT_FILE"):
        p = Path(env["GOOGLE_SERVICE_ACCOUNT_FILE"])
        p = p if p.is_absolute() else ROOT / p
        if p.exists():
            sa_json = p.read_text(encoding="utf-8")
    sheet = None
    if not dry_run:
        if not (sa_json and env.get("SHEET_ID")):
            log.error("GOOGLE_SERVICE_ACCOUNT_JSON et SHEET_ID manquants : lance avec --dry-run pour tester.")
            return 2
        sheet = Sheet(sa_json, env["SHEET_ID"])

    csv_path = ROOT / cfg.get("fichier_cibles", "cibles.csv")
    records = sheet.load_targets() if sheet else None
    if records:
        targets = [Target.from_record(r) for r in records]
    else:
        targets = load_targets_csv(str(csv_path))
        if sheet:
            with open(csv_path, newline="", encoding="utf-8") as f:
                sheet.seed_targets(list(csv.DictReader(f)))
    log.info("%d modèles cibles chargés", len(targets))

    state = sheet.read_state() if sheet else {}
    today = date.today().isoformat()
    same_day = state.get("jour") == today
    used = {t: int(state.get(f"appels_ia_{t}_jour", 0) or 0) if same_day else 0 for t in TIERS}
    budget = AIBudget(cfg, env.get("ANTHROPIC_API_KEY"), used, dry_run)
    token, chat_id = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    alert = (lambda text, photo: tg.send(token, chat_id, text, photo)) if (token and chat_id and not dry_run) else None

    seen = sheet.seen_ids() if sheet else set()
    rows, alerts, ebay_status = ebay_pass(cfg, targets, seen, budget, alert, dry_run)

    tg_status = "non configuré"
    if token and chat_id and not dry_run:
        offset = int(state["telegram_offset"]) if str(state.get("telegram_offset", "")).isdigit() else None
        tg_rows, offset, handled = telegram_pass(cfg, targets, budget, token, chat_id, offset)
        rows = tg_rows + rows
        if offset is not None:
            state["telegram_offset"] = offset
        tg_status = f"OK ({handled} annonces analysées)"

    if sheet:
        sheet.add_opportunities(rows)
        state.update({
            "dernier_passage": datetime.now().strftime("%d/%m/%Y %H:%M"),
            "ebay": ebay_status,
            "telegram": tg_status,
            "ia": budget.problem or ("OK" if budget.enabled else "désactivée"),
            "nouvelles_lignes": len(rows),
            "alertes_envoyees": alerts,
            "jour": today,
            "appels_ia_tri_jour": budget.used["tri"],
            "appels_ia_expert_jour": budget.used["expert"],
            "cout_ia_estime_jour_usd": round(budget.used["tri"] * 0.001 + budget.used["expert"] * 0.02, 2),
        })
        state.pop("appels_ia_jour", None)
        sheet.write_state(state)
    log.info("Terminé : %d lignes ajoutées, %d alertes. eBay : %s. Telegram : %s. IA : %s",
             len(rows), alerts, ebay_status, tg_status, budget.problem or "OK")
    return 0 if not ebay_status.startswith("eBay refuse") else 1


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser(description="Agent de veille leurres (eBay + Vinted via Telegram)")
    p.add_argument("--config", default=str(ROOT / "config.yaml"))
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    return run(Path(args.config), args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
