"""Alertes Telegram."""
from __future__ import annotations

import html

import requests

API = "https://api.telegram.org/bot{token}/{method}"


def format_alert(listing, ev, reco: str, resale, margin, offer, ai: dict) -> str:
    e = html.escape
    lines = [
        f"<b>{e(reco.upper())}</b> · {e(listing.title)}",
        f"Prix : {listing.price:.2f} € (+{listing.service_fee:.2f} € frais)",
    ]
    if resale:
        lines.append(f"Revente estimée : {resale:.0f} € · marge ≈ {margin:.0f} €")
    if offer:
        lines.append(f"Offre conseillée : {offer:.0f} €")
    if ev.age_days is not None:
        lines.append(f"Ancienneté ≈ {ev.age_days:.0f} j · {listing.favourites} favoris")
    if ai.get("risque_contrefacon"):
        lines.append(f"Risque contrefaçon : {e(str(ai['risque_contrefacon']))}")
    if ai.get("resume"):
        lines.append(e(str(ai["resume"])))
    if ai.get("questions_au_vendeur"):
        lines.append("À demander : " + e(str(ai["questions_au_vendeur"])))
    lines.append(f'<a href="{e(listing.url)}">Ouvrir l\'annonce</a>')
    return "\n".join(lines)


def send(token: str, chat_id: str, text: str, photo_url: str | None = None) -> bool:
    if photo_url:
        r = requests.post(API.format(token=token, method="sendPhoto"), timeout=20, data={
            "chat_id": chat_id, "photo": photo_url, "caption": text[:1024], "parse_mode": "HTML"})
        if r.ok:
            return True
    r = requests.post(API.format(token=token, method="sendMessage"), timeout=20, data={
        "chat_id": chat_id, "text": text[:4000], "parse_mode": "HTML"})
    return r.ok
