import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

import inbox
from ai import build_content, parse_json
from ebay import parse_item
from listing import Listing
from main import decide
from scoring import evaluate, load_targets_csv, normalize, suggested_offer
from sheets import opportunity_row, safe_text
from vinted import parse_item_html

ROOT = Path(__file__).resolve().parent
CFG = yaml.safe_load(open(ROOT / "config.yaml", encoding="utf-8"))
TARGETS = load_targets_csv(str(ROOT / "cibles.csv"))
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def L(title, price, **kw):
    return Listing(source="eBay FR", id=kw.pop("id", "v1|1|0"), title=title, url="https://ebay.fr/itm/1",
                   price=price, **kw)


def test_parse_ebay_fixed_price():
    x = {"itemId": "v1|123|0", "title": "Megabass Vision Oneten 110 Wobbler",
         "price": {"value": "12.00", "currency": "EUR"}, "itemWebUrl": "https://www.ebay.fr/itm/123",
         "image": {"imageUrl": "https://i.ebayimg.com/a.jpg"},
         "additionalImages": [{"imageUrl": "https://i.ebayimg.com/b.jpg"}],
         "condition": "Gebraucht", "buyingOptions": ["FIXED_PRICE", "BEST_OFFER"],
         "itemCreationDate": "2026-12-19T12:00:00.000Z",
         "shippingOptions": [{"shippingCost": {"value": "4.90", "currency": "EUR"}}]}
    item = parse_item(x, "EBAY_DE", now=NOW)
    assert item.source == "eBay DE" and item.price == 12.0 and item.shipping == 4.9
    assert abs(item.age_days - 1.0) < 1e-6 and not item.is_auction
    assert item.photos == ["https://i.ebayimg.com/a.jpg", "https://i.ebayimg.com/b.jpg"]


def test_parse_ebay_auction():
    x = {"itemId": "v1|9|0", "title": "Gan Craft Jointed Claw Ratchet 184", "price": {"value": "1.00"},
         "currentBidPrice": {"value": "31.00"}, "buyingOptions": ["AUCTION"],
         "itemEndDate": "2026-12-21T00:00:00.000Z", "itemCreationDate": "2026-12-15T12:00:00.000Z"}
    item = parse_item(x, "EBAY_FR", now=NOW)
    assert item.is_auction and item.price == 31.0 and abs(item.ends_in_hours - 12) < 1e-6
    ev = evaluate(item, TARGETS, CFG)
    assert ev.target.modele == "Jointed Claw Ratchet 184" and ev.offer == 38  # enchère max = achat max


def test_model_match_margin_and_fresh_offer():
    ev = evaluate(L("Megabass Vision Oneten 110 FW", 5, shipping=2, age_days=0.5), TARGETS, CFG)
    assert ev.target.modele == "Vision 110 (Oneten) FW" and ev.is_candidate
    assert ev.offer == 5  # récent et sous l'achat max : acheter au prix


def test_most_specific_model_wins():
    ev = evaluate(L("Megabass Vision Oneten SW 110", 5, age_days=0), TARGETS, CFG)
    assert ev.target.modele == "Vision 110 LBO SW"


def test_overpriced_not_candidate():
    ev = evaluate(L("Megabass Vision Oneten 110", 22, shipping=5, age_days=0), TARGETS, CFG)
    assert ev.target is not None and not ev.is_candidate


def test_ambiguous_model_needs_brand():
    assert evaluate(L("Pop x leurre", 3, age_days=0), TARGETS, CFG).target is None


def test_limited_and_lots():
    ev = evaluate(L("Megabass Popmax SP-C Exhibition 2026", 20, age_days=0), TARGETS, CFG)
    assert ev.is_candidate and ev.is_limited
    ev = evaluate(L("Konvolut 20 Wobbler Megabass Jackall", 60, age_days=1), TARGETS, CFG)
    assert ev.kind == "lot" and {"Megabass", "Jackall"} <= set(ev.brands)
    ev = evaluate(L("Lot de 61 leurres", 50, age_days=1), TARGETS, CFG)
    assert ev.kind == "lot"
    assert not evaluate(L("Lot de 5 leurres", 50, age_days=1), TARGETS, CFG).is_candidate


def test_offer_rules():
    assert suggested_offer(20, 1, 25) == 20
    assert suggested_offer(40, 1, 25) == 25
    assert suggested_offer(100, 40, None) == 60
    assert suggested_offer(100, 10, None) == 72


def test_decide_counterfeit_and_ai_value():
    item = L("Megabass Popmax SP-C", 20, age_days=0)
    ev = evaluate(item, TARGETS, CFG)
    reco, resale, margin, offer = decide(ev, {"valeur_revente_totale_eur": 90, "recommandation": "acheter",
                                              "offre_conseillee_eur": 20}, item, CFG)
    assert reco == "acheter" and resale == 90 and margin > 50
    assert decide(ev, {"recommandation": "acheter", "risque_contrefacon": "élevé"}, item, CFG)[0] == "ignorer"


def test_telegram_grouping_and_parsing():
    updates = [
        {"update_id": 1, "message": {"message_id": 10, "chat": {"id": 42}, "media_group_id": "A",
                                     "caption": "https://www.vinted.fr/items/11248852224-megabass-popmax 18 €",
                                     "photo": [{"file_id": "small", "file_size": 1}, {"file_id": "big", "file_size": 9}]}},
        {"update_id": 2, "message": {"message_id": 11, "chat": {"id": 42}, "media_group_id": "A",
                                     "photo": [{"file_id": "p2", "file_size": 5}]}},
        {"update_id": 3, "message": {"message_id": 12, "chat": {"id": 999}, "text": "spam"}},
        {"update_id": 4, "message": {"message_id": 13, "chat": {"id": 42}, "text": "/aide"}},
    ]
    reqs = inbox.group_requests(updates, "42")
    assert len(reqs) == 2 and reqs[0]["photos"] == ["big", "p2"]
    parsed = inbox.parse_request(reqs[0])
    assert parsed["item_id"] == "11248852224" and parsed["price"] == 18.0
    listing = inbox.make_listing(parsed, reqs[0])
    assert listing.id == "vinted:11248852224" and listing.source == "Vinted (envoyé)"
    assert inbox.is_help("/aide")


def test_vinted_item_page_parse():
    text = '"description":"Neuf\\nbo\\u00eete","price":{"amount":"20.00"},"x":"https://images1.vinted.net/t/b/f800/1.webp?s=2"'
    html = ('<meta property="og:title" content="Megabass Popmax | Vinted">'
            f"<script>self.__next_f.push([1,{json.dumps(text)}])</script>")
    d = parse_item_html(html)
    assert d["title"] == "Megabass Popmax" and d["description"] == "Neuf\nboîte" and d["price"] == 20.0
    assert d["photos"] == ["https://images1.vinted.net/t/b/f800/1.webp?s=2"]


def test_ai_content_and_json():
    item = L("x", 10, photos=["https://a/1.jpg", "https://a/2.jpg"], images=[(b"img", "image/jpeg")])
    content = build_content(item, "prompt", 2)
    assert content[0]["source"]["type"] == "base64" and content[1]["source"]["type"] == "url"
    assert len(content) == 3 and content[-1]["text"] == "prompt"
    assert parse_json('blabla {"a": 1} fin') == {"a": 1}


def test_row_and_safe_text():
    item = L("=HACK()", 10, age_days=1, photos=["https://a/1.jpg"])
    ev = evaluate(item, TARGETS, CFG)
    row = opportunity_row(item, ev, {}, "ignorer", None, None, None)
    assert row[4] == "'=HACK()" and row[1] == "v1|1|0" and row[-1] == "https://a/1.jpg"
    assert safe_text("ok") == "ok"


def test_two_tier_ai_escalation(monkeypatch):
    import main
    calls = []

    def fake_analyse(key, model, listing, ev, targets, rule, max_photos):
        calls.append((model, max_photos))
        if "haiku" in model:
            return {"recommandation": "acheter", "valeur_revente_totale_eur": 60, "offre_conseillee_eur": 10}
        return {"recommandation": "faire_une_offre", "valeur_revente_totale_eur": 50,
                "offre_conseillee_eur": 12, "resume": "ok"}

    monkeypatch.setattr(main, "analyse", fake_analyse)
    budget = main.AIBudget(CFG, "k", {"tri": 0, "expert": 0}, dry_run=False)
    item = L("Megabass Popmax SP-C Exhibition", 10, age_days=0, id="v1|7|0")

    class FakeClient:
        def __init__(self, *a): pass
        def search(self, *a): return [item]

    monkeypatch.setattr(main, "EbayClient", FakeClient)
    monkeypatch.setenv("EBAY_CLIENT_ID", "x")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "y")
    sent = []
    rows, alerts, status = main.ebay_pass(CFG, TARGETS, set(), budget, lambda t, p: sent.append(t) or True, False)
    assert [c[0] for c in calls[:2]] == ["claude-haiku-5-5", "claude-sonnet-5-5"]
    assert calls[0][1] == 2 and calls[1][1] == 4
    assert rows[0][3] == "faire une offre" and "[vérifié]" in rows[0][14]
    assert alerts == 1 and budget.used == {"tri": 1, "expert": 1}


def test_ai_budget_caps():
    import main
    b = main.AIBudget(CFG, "k", {"tri": 200, "expert": 0}, dry_run=False)
    assert not b.available("tri") and b.available("expert")
    assert not main.AIBudget(CFG, None, {}, dry_run=False).available("tri")
