"""Annonces Vinted que tu envoies à ton bot Telegram (lien, prix, captures d'écran)."""
from __future__ import annotations

import re

from listing import Listing

VINTED_URL_RE = re.compile(r"https?://(?:www\.)?vinted\.[a-z.]+/items/(\d+)[^\s]*", re.I)
PRICE_RE = re.compile(r"(\d{1,4}(?:[.,]\d{1,2})?)\s?(?:€|eur\b|euros?\b)", re.I)


def group_requests(updates: list[dict], allowed_chat_id: str) -> list[dict]:
    """Regroupe les messages en demandes : un album photo = une seule demande."""
    groups: dict[str, dict] = {}
    order = []
    for upd in updates:
        msg = upd.get("message") or {}
        chat_id = str((msg.get("chat") or {}).get("id", ""))
        if chat_id != str(allowed_chat_id):
            continue  # on ignore toute personne autre que toi
        key = msg.get("media_group_id") or f"m{msg.get('message_id')}"
        if key not in groups:
            groups[key] = {"chat_id": chat_id, "message_id": msg.get("message_id"), "texts": [], "photos": []}
            order.append(key)
        g = groups[key]
        for field in ("text", "caption"):
            if msg.get(field):
                g["texts"].append(msg[field])
        if msg.get("photo"):
            g["photos"].append(max(msg["photo"], key=lambda p: p.get("file_size", 0))["file_id"])
        doc = msg.get("document") or {}
        if str(doc.get("mime_type", "")).startswith("image/"):
            g["photos"].append(doc["file_id"])
    return [groups[k] for k in order]


def parse_request(req: dict) -> dict:
    text = "\n".join(req["texts"]).strip()
    url_match = VINTED_URL_RE.search(text)
    url = url_match.group(0) if url_match else ""
    item_id = url_match.group(1) if url_match else None
    rest = VINTED_URL_RE.sub("", text).strip()
    price_match = PRICE_RE.search(rest)
    price = float(price_match.group(1).replace(",", ".")) if price_match else None
    return {"url": url, "item_id": item_id, "price": price, "note": rest}


def make_listing(parsed: dict, req: dict) -> Listing:
    return Listing(
        source="Vinted (envoyé)",
        id=f"vinted:{parsed['item_id']}" if parsed["item_id"] else f"tg:{req['message_id']}",
        title=parsed["note"][:200],
        url=parsed["url"],
        price=parsed["price"],
    )


def is_help(text: str) -> bool:
    return text.strip().lower() in ("/start", "/aide", "/help", "aide", "help")


HELP_TEXT = (
    "Envoie-moi une annonce Vinted à analyser :\n"
    "• le lien de l'annonce, et/ou\n"
    "• 2 à 4 captures d'écran (photos + prix), en un seul envoi,\n"
    "• éventuellement le prix, ex. « 18 € ».\n"
    "Je réponds au prochain passage (15 min max) et j'ajoute l'annonce au Google Sheet."
)
