"""Échanges avec ton bot Telegram : alertes, messages reçus, réponses."""
from __future__ import annotations

import html
import time

import requests

API = "https://api.telegram.org/bot{token}/{method}"
FILE_API = "https://api.telegram.org/file/bot{token}/{path}"


def _call(token: str, method: str, **data) -> dict:
    """Appelle l'API Telegram (3 tentatives en cas de coupure réseau)."""
    for attempt in range(3):
        try:
            r = requests.post(API.format(token=token, method=method), data=data, timeout=30)
            return r.json()
        except (requests.RequestException, ValueError):
            time.sleep(2 * (attempt + 1))
    return {"ok": False}


def send(token: str, chat_id: str, text: str, photo_url: str | None = None, reply_to: int | None = None) -> bool:
    extra = {"reply_to_message_id": reply_to} if reply_to else {}
    if photo_url:
        if _call(token, "sendPhoto", chat_id=chat_id, photo=photo_url, caption=text[:1024],
                 parse_mode="HTML", **extra).get("ok"):
            return True
    return bool(_call(token, "sendMessage", chat_id=chat_id, text=text[:4000], parse_mode="HTML",
                      disable_web_page_preview="true", **extra).get("ok"))


def get_updates(token: str, offset: int | None) -> list[dict]:
    data = {"timeout": 0, "allowed_updates": '["message"]'}
    if offset is not None:
        data["offset"] = offset
    res = _call(token, "getUpdates", **data)
    return res.get("result", []) if res.get("ok") else []


def download_file(token: str, file_id: str) -> bytes | None:
    res = _call(token, "getFile", file_id=file_id)
    path = (res.get("result") or {}).get("file_path")
    if not path:
        return None
    for attempt in range(3):
        try:
            r = requests.get(FILE_API.format(token=token, path=path), timeout=30)
            if r.ok:
                return r.content
        except requests.RequestException:
            pass
        time.sleep(2 * (attempt + 1))
    return None


def format_verdict(listing, ev, reco: str, resale, margin, offer, ai: dict) -> str:
    e = html.escape
    lines = [f"<b>{e(reco.upper())}</b> · {e(listing.source)}", e(listing.title or "Annonce")]
    if listing.price is not None:
        port = f", port {listing.shipping:.2f} €" if listing.shipping is not None else ""
        lines.append(f"Prix : {listing.price:.2f} €{port}" + (" (enchère en cours)" if listing.is_auction else ""))
    if listing.is_auction and listing.ends_in_hours is not None:
        lines.append(f"Fin de l'enchère dans {listing.ends_in_hours:.0f} h")
    if resale:
        lines.append(f"Revente estimée : {resale:.0f} €" + (f" · marge ≈ {margin:.0f} €" if margin is not None else ""))
    if offer:
        lines.append(("Enchère max conseillée" if listing.is_auction else "Offre conseillée") + f" : {offer:.0f} €")
    if ev.age_days is not None:
        lines.append(f"Publiée il y a ≈ {ev.age_days:.0f} j")
    if ai.get("risque_contrefacon"):
        lines.append(f"Risque contrefaçon : {e(str(ai['risque_contrefacon']))}")
    if ai.get("resume"):
        lines.append(e(str(ai["resume"])))
    if ai.get("questions_au_vendeur"):
        lines.append("À demander : " + e(str(ai["questions_au_vendeur"])))
    if listing.url:
        lines.append(f'<a href="{e(listing.url)}">Ouvrir l\'annonce</a>')
    return "\n".join(lines)
