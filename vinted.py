"""Lecture d'une annonce Vinted précise (lien envoyé par toi sur Telegram).

L'agent ne parcourt PAS les recherches Vinted : Vinted bloque les programmes.
Il tente seulement d'ouvrir la page d'une annonce que tu lui envoies. Si Vinted
refuse, l'agent te demande des captures d'écran à la place.
"""
from __future__ import annotations

import json
import re

import requests

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,\s*"((?:[^"\\]|\\.)*)"\]\)', re.S)
PHOTO_RE = re.compile(r'https://images1\.vinted\.net/t/[^"\s]+/f800/[^"\s]+')
DESC_RE = re.compile(r'"description":"((?:[^"\\]|\\.)*)"')
OG_RE = re.compile(r'<meta property="og:(title|description)" content="([^"]*)"')
PRICE_RE = re.compile(r'"price":\{"amount":"([\d.]+)"')


class VintedBlocked(RuntimeError):
    pass


def _rsc_text(html: str) -> str:
    parts = []
    for m in PUSH_RE.finditer(html):
        try:
            parts.append(json.loads('"' + m.group(1) + '"'))
        except json.JSONDecodeError:
            continue
    return "".join(parts)


def parse_item_html(html: str) -> dict:
    text = _rsc_text(html)
    og = dict(OG_RE.findall(html))
    desc = ""
    m = DESC_RE.search(text)
    if m:
        try:
            desc = json.loads('"' + m.group(1) + '"')
        except json.JSONDecodeError:
            desc = m.group(1)
    price = None
    m = PRICE_RE.search(text)
    if m:
        price = float(m.group(1))
    title = og.get("title", "").replace(" | Vinted", "")
    return {
        "title": title,
        "description": desc or og.get("description", ""),
        "photos": list(dict.fromkeys(PHOTO_RE.findall(text))),
        "price": price,
    }


def fetch_item(url: str, timeout: int = 30) -> dict:
    try:
        r = requests.get(url, timeout=timeout, headers={
            "User-Agent": USER_AGENT, "Accept": "text/html", "Accept-Language": "fr-FR,fr;q=0.9"})
    except requests.RequestException as e:
        raise VintedBlocked(str(e)) from e
    if r.status_code != 200:
        raise VintedBlocked(f"code {r.status_code}")
    data = parse_item_html(r.text)
    if not data["title"] and not data["photos"]:
        raise VintedBlocked("page illisible")
    return data
