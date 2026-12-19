"""Analyse d'une annonce (titre, description, photos) par l'API Claude."""
from __future__ import annotations

import json
import re

SYSTEM = """Tu es un expert de l'achat-revente de leurres de pêche japonais d'occasion en France \
(Megabass, Gan Craft, Deps, Duo, Evergreen, Jackall, Illex, Smith, Lucky Craft, Zipbaits, Imakatsu…).
Tu évalues une annonce Vinted pour un revendeur qui achète sous le prix du marché et revend sur \
Vinted, Leboncoin, eBay ou des groupes Facebook de collectionneurs.
Règles :
- Base-toi sur ce que montrent les photos et le texte. N'invente aucune pièce que tu ne vois pas.
- Prix de revente : marché de l'occasion en France (en général 45 à 65 % du prix neuf). Les éditions \
limitées (SP-C, Exhibition, JDM, coloris d'événement) se revendent nettement plus cher, surtout sur eBay ; \
reste prudent si tu ne reconnais pas précisément le coloris.
- Contrefaçons fréquentes : copies Bearking et assimilées, marquage flou, finition grossière, prix \
anormalement bas pour plusieurs exemplaires neufs identiques.
- Certaines photos peuvent montrer d'autres articles ou le profil du vendeur : ignore-les.
Réponds UNIQUEMENT par un objet JSON valide, sans texte autour."""

SCHEMA = """{
  "pieces_identifiees": [{"marque": "...", "modele": "...", "coloris": "...", "edition_limitee": false, "revente_estimee_eur": 0}],
  "nb_pieces_total": 0,
  "valeur_revente_totale_eur": 0,
  "edition_limitee": false,
  "risque_contrefacon": "faible | moyen | eleve",
  "indices_authenticite": "...",
  "recommandation": "acheter | faire_une_offre | ignorer",
  "offre_conseillee_eur": 0,
  "questions_au_vendeur": "...",
  "resume": "une phrase"
}"""


def _targets_context(targets, brands: list[str], limit: int = 30) -> str:
    rows = [t for t in targets if not brands or t.marque in brands] or targets
    lines = [
        f"- {t.marque} {t.modele} : neuf {t.prix_neuf or '?'} €, revente occasion {t.revente or '?'} €, "
        f"achat max {t.achat_max or '?'} €"
        for t in rows[:limit]
    ]
    return "\n".join(lines)


def build_prompt(listing, description: str, ev, targets, offer_rule: str) -> str:
    age = f"{ev.age_days:.0f} jours" if ev.age_days is not None else "inconnue"
    return f"""Annonce Vinted à évaluer
Titre : {listing.title}
Marque indiquée : {listing.brand or '—'}
État : {listing.condition or '—'}
Prix : {listing.price:.2f} € (+ {listing.service_fee:.2f} € de frais acheteur, + port)
Ancienneté estimée : {age} ; favoris : {listing.favourites}
Vendeur professionnel : {'oui' if listing.is_business else 'non'}
Pré-analyse automatique : {ev.reason or '—'}
Description du vendeur :
{(description or '—')[:1500]}

Grille de prix de référence (marché français, décembre 2026) :
{_targets_context(targets, ev.brands)}

Règle d'offre selon l'ancienneté : {offer_rule}

Réponds avec ce format JSON :
{SCHEMA}"""


def parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}


def analyse(api_key: str, model: str, listing, description: str, photos: list[str], ev, targets,
            offer_rule: str, max_photos: int = 4) -> dict:
    import anthropic  # import ici pour que le reste fonctionne sans la librairie

    client = anthropic.Anthropic(api_key=api_key)
    content = [{"type": "image", "source": {"type": "url", "url": url}} for url in photos[:max_photos]]
    content.append({"type": "text", "text": build_prompt(listing, description, ev, targets, offer_rule)})
    try:
        msg = client.messages.create(model=model, max_tokens=1200, system=SYSTEM,
                                     messages=[{"role": "user", "content": content}])
    except anthropic.BadRequestError:
        # Une photo illisible fait échouer l'appel : on réessaie sur le texte seul.
        msg = client.messages.create(model=model, max_tokens=1200, system=SYSTEM,
                                     messages=[{"role": "user", "content": content[-1:]}])
    text = "".join(block.text for block in msg.content if getattr(block, "type", "") == "text")
    return parse_json(text)
