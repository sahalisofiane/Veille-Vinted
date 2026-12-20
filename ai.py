"""Analyse d'une annonce (titre, description, photos) par l'API Claude."""
from __future__ import annotations

import base64
import json
import re

SYSTEM = """Tu es un expert de l'achat-revente de leurres de pêche japonais d'occasion en France \
(Megabass, Gan Craft, Deps, Duo, Evergreen, Jackall, Illex, Smith, Lucky Craft, Zipbaits, Imakatsu…).
Tu évalues une annonce (Vinted ou eBay) pour un revendeur qui achète sous le prix du marché et revend sur \
Vinted, Leboncoin, eBay ou des groupes Facebook de collectionneurs.
Règles :
- Base-toi sur ce que montrent les photos et le texte. N'invente aucune pièce que tu ne vois pas.
- Prix de revente : marché de l'occasion en France (en général 45 à 65 % du prix neuf). Les éditions \
limitées (SP-C, Exhibition, JDM, coloris d'événement) se revendent nettement plus cher, surtout sur eBay ; \
reste prudent si tu ne reconnais pas précisément le coloris.
- Contrefaçons fréquentes : copies Bearking et assimilées, marquage flou, finition grossière, prix \
anormalement bas pour plusieurs exemplaires neufs identiques.
- Les captures d'écran peuvent montrer l'interface Vinted : lis-y le titre, le prix et l'état.
- Certaines photos peuvent montrer d'autres articles ou le profil du vendeur : ignore-les.
Réponds UNIQUEMENT par un objet JSON valide, sans texte autour."""

SCHEMA = """{
  "pieces_identifiees": [{"marque": "...", "modele": "...", "coloris": "...", "edition_limitee": false, "revente_estimee_eur": 0}],
  "nb_pieces_total": 0,
  "prix_lu_eur": null,
  "valeur_revente_totale_eur": 0,
  "edition_limitee": false,
  "risque_contrefacon": "faible | moyen | eleve",
  "indices_authenticite": "...",
  "recommandation": "acheter | faire_une_offre | encherir | ignorer",
  "offre_conseillee_eur": 0,
  "questions_au_vendeur": "...",
  "resume": "une phrase"
}"""


class AIAuthError(RuntimeError):
    """Clé API Claude refusée."""


def _targets_context(targets, brands: list[str], limit: int = 30) -> str:
    rows = [t for t in targets if not brands or t.marque in brands] or targets
    return "\n".join(
        f"- {t.marque} {t.modele} : neuf {t.prix_neuf or '?'} €, revente occasion {t.revente or '?'} €, "
        f"achat max {t.achat_max or '?'} €"
        for t in rows[:limit]
    )


def build_prompt(listing, ev, targets, offer_rule: str) -> str:
    age = f"{ev.age_days:.1f} jours" if ev.age_days is not None else "inconnue"
    price = f"{listing.price:.2f} €" if listing.price is not None else "inconnu (lis-le sur les captures)"
    shipping = f"{listing.shipping:.2f} €" if listing.shipping is not None else "inconnu"
    auction = ""
    if listing.is_auction:
        end = f", fin dans {listing.ends_in_hours:.0f} h" if listing.ends_in_hours is not None else ""
        auction = f"\nType : ENCHÈRE (prix = enchère actuelle{end}). L'offre conseillée = ton enchère maximale."
    return f"""Annonce à évaluer ({listing.source})
Titre : {listing.title or '—'}
État : {listing.condition or '—'}
Prix : {price} (+ frais acheteur {listing.buyer_fee:.2f} €, port {shipping}){auction}
Ancienneté : {age} ; favoris : {listing.favourites}
Pré-analyse automatique : {ev.reason or '—'}
Description du vendeur :
{(listing.description or '—')[:1500]}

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


def build_content(listing, prompt: str, max_photos: int) -> list[dict]:
    content = []
    for data, media_type in listing.images[:max_photos]:
        content.append({"type": "image", "source": {
            "type": "base64", "media_type": media_type, "data": base64.b64encode(data).decode()}})
    for url in listing.photos[: max(0, max_photos - len(content))]:
        content.append({"type": "image", "source": {"type": "url", "url": url}})
    content.append({"type": "text", "text": prompt})
    return content


VERDICT_TOOL = {
    "name": "enregistrer_verdict",
    "description": "Enregistre ton évaluation de l'annonce.",
    "input_schema": {
        "type": "object",
        "properties": {
            "pieces_identifiees": {"type": "array", "items": {"type": "object", "properties": {
                "marque": {"type": "string"}, "modele": {"type": "string"}, "coloris": {"type": "string"},
                "edition_limitee": {"type": "boolean"}, "revente_estimee_eur": {"type": "number"}}}},
            "nb_pieces_total": {"type": "integer"},
            "prix_lu_eur": {"type": ["number", "null"], "description": "prix lu sur les captures, sinon null"},
            "valeur_revente_totale_eur": {"type": "number"},
            "edition_limitee": {"type": "boolean"},
            "risque_contrefacon": {"type": "string", "enum": ["faible", "moyen", "eleve"]},
            "indices_authenticite": {"type": "string"},
            "recommandation": {"type": "string", "enum": ["acheter", "faire_une_offre", "encherir", "ignorer"]},
            "offre_conseillee_eur": {"type": "number"},
            "questions_au_vendeur": {"type": "string"},
            "resume": {"type": "string", "description": "une phrase"},
        },
        "required": ["valeur_revente_totale_eur", "risque_contrefacon", "recommandation",
                     "offre_conseillee_eur", "resume"],
    },
}


def extract_verdict(msg) -> dict:
    """Lit la réponse : d'abord le formulaire structuré, sinon un JSON dans le texte."""
    for block in msg.content:
        if getattr(block, "type", "") == "tool_use" and isinstance(getattr(block, "input", None), dict):
            return block.input
    text = "".join(getattr(b, "text", "") for b in msg.content if getattr(b, "type", "") == "text")
    result = parse_json(text)
    if not result:
        raise ValueError(f"réponse non lisible : {text[:150]!r}")
    return result


def analyse(api_key: str, model: str, listing, ev, targets, offer_rule: str, max_photos: int = 4) -> dict:
    import anthropic  # import ici pour que les tests tournent sans la librairie

    client = anthropic.Anthropic(api_key=api_key)
    prompt = build_prompt(listing, ev, targets, offer_rule).split("Réponds avec ce format JSON")[0]
    prompt += "Remplis le formulaire enregistrer_verdict."
    content = build_content(listing, prompt, max_photos)
    kwargs = dict(model=model, max_tokens=1500, system=SYSTEM.replace(
        "Réponds UNIQUEMENT par un objet JSON valide, sans texte autour.",
        "Donne ta réponse en remplissant le formulaire enregistrer_verdict."),
        tools=[VERDICT_TOOL], tool_choice={"type": "tool", "name": "enregistrer_verdict"})
    try:
        try:
            msg = client.messages.create(messages=[{"role": "user", "content": content}], **kwargs)
        except anthropic.BadRequestError:
            # Une image illisible fait échouer l'appel : on réessaie avec le texte seul.
            msg = client.messages.create(messages=[{"role": "user", "content": content[-1:]}], **kwargs)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
        raise AIAuthError(str(e)) from e
    return extract_verdict(msg)
