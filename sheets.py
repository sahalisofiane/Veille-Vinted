"""Écriture dans Google Sheets : opportunités, cibles, état de l'agent."""
from __future__ import annotations

import json
from datetime import datetime

OPPORTUNITES = "Opportunités"
CIBLES = "Cibles"
ETAT = "État"

HEADERS = [
    "Détecté le", "ID", "Source", "Recommandation", "Titre", "Prix (€)", "Port (€)",
    "Publiée il y a (j)", "Reconnu", "Revente estimée (€)", "Marge estimée (€)",
    "Offre / enchère max (€)", "Risque contrefaçon", "Édition limitée", "Analyse",
    "Questions au vendeur", "Lien", "Photo",
]
TARGET_HEADERS = ["marque", "marque_alias", "modele", "modele_alias", "modele_seul_ok",
                  "prix_neuf", "revente", "achat_max", "controle"]


def safe_text(value) -> str:
    """Empêche qu'un texte commençant par =, +, - ou @ soit lu comme une formule."""
    s = "" if value is None else str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


class Sheet:
    def __init__(self, service_account_json: str, sheet_id: str):
        import gspread

        self._gspread = gspread
        gc = gspread.service_account_from_dict(json.loads(service_account_json))
        self.sh = gc.open_by_key(sheet_id)

    def _ws(self, name: str, headers: list[str] | None = None):
        try:
            ws = self.sh.worksheet(name)
        except self._gspread.WorksheetNotFound:
            ws = self.sh.add_worksheet(title=name, rows=1000, cols=max(26, len(headers or [])))
            if headers:
                ws.update([headers], "A1")
                ws.format("1:1", {"textFormat": {"bold": True}})
                ws.freeze(rows=1)
            return ws
        if headers and name == OPPORTUNITES:
            first = ws.row_values(1)
            if first != headers:  # ancienne version de l'onglet : on remet les bons titres
                ws.update([headers], "A1")
        return ws

    def load_targets(self) -> list[dict] | None:
        try:
            ws = self.sh.worksheet(CIBLES)
        except self._gspread.WorksheetNotFound:
            return None
        return ws.get_all_records()

    def seed_targets(self, records: list[dict]):
        ws = self._ws(CIBLES, TARGET_HEADERS)
        ws.update([[r.get(h, "") for h in TARGET_HEADERS] for r in records], "A2")

    def seen_ids(self) -> set[str]:
        ws = self._ws(OPPORTUNITES, HEADERS)
        return {str(v).strip() for v in ws.col_values(2)[1:] if str(v).strip()}

    def add_opportunities(self, rows: list[list]):
        if rows:
            self._ws(OPPORTUNITES, HEADERS).insert_rows(rows, row=2, value_input_option="USER_ENTERED")

    def read_state(self) -> dict:
        ws = self._ws(ETAT, ["clé", "valeur"])
        return {r[0]: r[1] for r in ws.get_all_values()[1:] if len(r) >= 2 and r[0]}

    def write_state(self, state: dict):
        ws = self._ws(ETAT, ["clé", "valeur"])
        ws.batch_clear(["A2:B50"])
        ws.update([[k, str(v)] for k, v in state.items()], "A2")


def opportunity_row(listing, ev, ai: dict, reco: str, resale, margin, offer) -> list:
    analyse = ai.get("resume") or ev.reason
    if ai.get("indices_authenticite"):
        analyse += " | Authenticité : " + str(ai["indices_authenticite"])
    if ai.get("pieces_identifiees"):
        pieces = ", ".join(f"{p.get('marque', '')} {p.get('modele', '')}".strip()
                           for p in ai["pieces_identifiees"][:8] if isinstance(p, dict))
        analyse += " | Pièces : " + pieces
    reconnu = f"{ev.target.marque} {ev.target.modele}" if ev.target else ", ".join(ev.brands)
    price = listing.price if listing.price is not None else ai.get("prix_lu_eur")
    return [
        datetime.now().strftime("%d/%m/%Y %H:%M"),
        str(listing.id),
        listing.source + (" (enchère)" if listing.is_auction else ""),
        reco,
        safe_text(listing.title),
        price if price is not None else "",
        listing.shipping if listing.shipping is not None else "",
        round(ev.age_days, 1) if ev.age_days is not None else "",
        safe_text(reconnu),
        resale if resale is not None else "",
        round(margin, 2) if margin is not None else "",
        offer if offer is not None else "",
        safe_text(ai.get("risque_contrefacon", "")),
        "oui" if (ai.get("edition_limitee") or ev.is_limited) else "",
        safe_text(analyse),
        safe_text(ai.get("questions_au_vendeur", "")),
        listing.url,
        listing.photos[0] if listing.photos else "",
    ]
