"""Agent de veille Vinted : cherche, trie, analyse, remplit Google Sheets et alerte.

Utilisation :
    python -m agent.main                # passage complet (Sheets, IA, Telegram si configurés)
    python -m agent.main --dry-run      # test local : affiche les opportunités, n'écrit rien
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date, datetime
from pathlib import Path

import yaml

from . import notify
from .scoring import Target, evaluate, load_targets_csv
from .sheets import Sheet, opportunity_row
from .vinted import VintedBlocked, VintedClient

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("agent")

OFFER_RULE = ("moins de 3 jours : acheter si le prix est sous l'achat max, sinon offre à 85-90 % ; "
              "3 à 7 jours : 80 % ; 1 à 4 semaines : 70-75 % ; plus d'un mois : 60 %.")


def load_config(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def collect(client: VintedClient, cfg: dict) -> dict[int, object]:
    listings = {}
    errors = 0
    for query in cfg["recherches"]:
        for page in range(1, cfg.get("pages_par_recherche", 1) + 1):
            try:
                found = client.search(query, cfg.get("categorie_vinted"), page,
                                      cfg["seuils"].get("prix_max_recherche"))
            except VintedBlocked as e:
                log.warning("%s", e)
                errors += 1
                if errors >= 3:
                    raise
                continue
            log.info("« %s » p.%d : %d annonces", query, page, len(found))
            for item in found:
                listings[item.id] = item
    return listings


def decide(ev, ai: dict, listing, cfg: dict):
    """Fusionne la pré-analyse et l'avis de l'IA : (reco, revente, marge, offre)."""
    s = cfg["seuils"]
    resale = ev.est_resale
    if ai.get("valeur_revente_totale_eur"):
        try:
            resale = float(ai["valeur_revente_totale_eur"])
        except (TypeError, ValueError):
            pass
    offer = ev.offer
    if ai.get("offre_conseillee_eur"):
        try:
            offer = float(ai["offre_conseillee_eur"])
        except (TypeError, ValueError):
            pass
    margin = None
    if resale is not None:
        n = int(ai.get("nb_pieces_total") or 1) if ev.is_lot else 1
        buy = offer if offer else listing.price
        margin = resale - (buy + listing.service_fee + s["port_achat_estime"]) - s["frais_revente"] * max(1, min(n, 10))
    reco = ai.get("recommandation")
    if not reco:
        reco = "à vérifier" if margin is None else ("faire_une_offre" if margin >= s["marge_min_eur"] else "ignorer")
    if "lev" in str(ai.get("risque_contrefacon", "")).lower():  # « eleve » ou « élevé »
        reco = "ignorer"
    return reco.replace("_", " "), resale, margin, offer


def run(config_path: Path, dry_run: bool) -> int:
    cfg = load_config(config_path)
    env = os.environ
    sheet = None
    if not dry_run and env.get("GOOGLE_SERVICE_ACCOUNT_JSON") and env.get("SHEET_ID"):
        sheet = Sheet(env["GOOGLE_SERVICE_ACCOUNT_JSON"], env["SHEET_ID"])
    elif not dry_run:
        log.error("GOOGLE_SERVICE_ACCOUNT_JSON et SHEET_ID manquants : lance avec --dry-run pour tester.")
        return 2

    csv_path = ROOT / cfg.get("fichier_cibles", "cibles.csv")
    records = sheet.load_targets() if sheet else None
    if records:
        targets = [Target.from_record(r) for r in records]
    else:
        targets = load_targets_csv(str(csv_path))
        if sheet:
            import csv
            with open(csv_path, newline="", encoding="utf-8") as f:
                sheet.seed_targets(list(csv.DictReader(f)))
    log.info("%d modèles cibles chargés", len(targets))

    state = sheet.read_state() if sheet else {}
    today = date.today().isoformat()
    ai_used = int(state.get("appels_ia_jour", 0)) if state.get("jour") == today else 0

    client = VintedClient(delay=tuple(cfg.get("pause_entre_requetes_s", [2, 4])))
    try:
        listings = collect(client, cfg)
    except VintedBlocked as e:
        if sheet:
            state.update({"dernier_passage": datetime.now().strftime("%d/%m/%Y %H:%M"),
                          "statut": f"Bloqué par Vinted : {e}"})
            sheet.write_state(state)
        log.error("Vinted bloque les requêtes : %s", e)
        return 1
    if not listings:
        log.error("Aucune annonce lue : Vinted a peut-être changé sa page ou bloque l'accès.")
        if sheet:
            state.update({"dernier_passage": datetime.now().strftime("%d/%m/%Y %H:%M"),
                          "statut": "Aucune annonce lue (page modifiée ou blocage)"})
            sheet.write_state(state)
        return 1

    ref_id = max(listings)
    seen = sheet.seen_ids() if sheet else set()
    candidates = []
    for item in listings.values():
        if item.id in seen or (cfg.get("ignorer_vendeurs_pro") and item.is_business):
            continue
        ev = evaluate(item, targets, cfg, ref_id)
        if ev.is_candidate:
            candidates.append((item, ev))
    candidates.sort(key=lambda c: c[1].priority, reverse=True)
    log.info("%d annonces lues, %d nouvelles pistes", len(listings), len(candidates))

    ia = cfg.get("ia", {})
    api_key = env.get("ANTHROPIC_API_KEY")
    use_ai = ia.get("active") and api_key and not dry_run
    tg_token, tg_chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    rows, alerts = [], 0
    for item, ev in candidates[: cfg.get("max_pistes_par_passage", 15)]:
        ai = {}
        if use_ai and ai_used < ia.get("max_appels_par_jour", 60):
            try:
                description, photos = client.item_details(item.url)
                photos = list(dict.fromkeys(item.photos + photos))
                from .ai import analyse
                ai = analyse(api_key, ia.get("modele"), item, description, photos, ev, targets,
                             OFFER_RULE, ia.get("max_photos", 4))
                ai_used += 1
            except Exception as e:  # une annonce en échec ne doit pas arrêter le passage
                log.warning("Analyse IA impossible pour %s : %s", item.url, e)
        reco, resale, margin, offer = decide(ev, ai, item, cfg)
        if dry_run:
            print(f"[{reco}] {item.title} | {item.price:.2f} € | revente≈{resale} | marge≈{margin} | "
                  f"offre {offer} | {ev.age_days:.0f} j | {ev.reason}\n    {item.url}")
            continue
        rows.append(opportunity_row(item, ev, ai, reco, resale, margin, offer))
        min_alert = cfg["seuils"]["marge_min_alerte_eur"]
        if (tg_token and tg_chat and reco in ("acheter", "faire une offre")
                and margin is not None and margin >= min_alert):
            text = notify.format_alert(item, ev, reco, resale, margin, offer, ai)
            if notify.send(tg_token, tg_chat, text, item.photos[0] if item.photos else None):
                alerts += 1

    if sheet:
        sheet.add_opportunities(rows)
        state.update({
            "dernier_passage": datetime.now().strftime("%d/%m/%Y %H:%M"),
            "statut": "OK",
            "annonces_lues": len(listings),
            "nouvelles_pistes": len(rows),
            "alertes_envoyees": alerts,
            "jour": today,
            "appels_ia_jour": ai_used,
        })
        sheet.write_state(state)
    log.info("Terminé : %d lignes ajoutées, %d alertes", len(rows), alerts)
    return 0


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser(description="Agent de veille Vinted (leurres)")
    p.add_argument("--config", default=str(ROOT / "config.yaml"))
    p.add_argument("--dry-run", action="store_true", help="n'écrit rien, affiche les pistes")
    args = p.parse_args(argv)
    return run(Path(args.config), args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
