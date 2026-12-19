import json
from pathlib import Path

import yaml

from agent.main import decide
from agent.scoring import evaluate, load_targets_csv, normalize, suggested_offer
from agent.sheets import safe_text
from agent.vinted import Listing, parse_catalog_html, parse_item_html

ROOT = Path(__file__).resolve().parent.parent
CFG = yaml.safe_load(open(ROOT / "config.yaml", encoding="utf-8"))
TARGETS = load_targets_csv(str(ROOT / "cibles.csv"))
REF_ID = 11_266_000_000


def raw_item(item_id, title, price, brand="Fishing", fee="1.50", fav=0, biz=False):
    return {
        "id": item_id,
        "productItem": {
            "id": item_id, "title": title, "url": f"/items/{item_id}-x",
            "favouriteCount": fav,
            "price": {"amount": f"{price:.2f}", "currencyCode": "EUR"},
            "serviceFee": {"amount": fee, "currencyCode": "EUR"},
            "photos": [{"url": f"https://images1.vinted.net/t/a/f800/{item_id}.webp?s=1"}],
            "itemBox": {"firstLine": brand, "secondLine": "Très bon état"},
            "user": {"id": 1, "isBusiness": biz},
        },
    }


def page_html(items, split=True):
    text = 'x:{"catalog":1,"items":{"items":' + json.dumps(items, ensure_ascii=False) + '},"y":"$undefined"}'
    cut = len(text) // 2 if split else len(text)
    chunks = [text[:cut], text[cut:]] if split else [text]
    scripts = "".join(f"<script>self.__next_f.push([1,{json.dumps(c)}])</script>" for c in chunks)
    return f"<html><body>{scripts}</body></html>"


def listing(item_id, title, price, **kw):
    return Listing.from_raw(raw_item(item_id, title, price, **kw))


def test_parse_catalog_across_chunks():
    items = [raw_item(11265247297, "Leurre Gan Craft Jointed Claw Ratched 184", 50, fee="3.20", fav=3),
             raw_item(11256506596, "Gan Craft « Ratchet » 144 F \\ é", 49, brand="GAN CRAFT", biz=True)]
    got = parse_catalog_html(page_html(items))
    assert [g.id for g in got] == [11265247297, 11256506596]
    assert got[0].price == 50.0 and got[0].service_fee == 3.2 and got[0].favourites == 3
    assert got[0].url == "https://www.vinted.fr/items/11265247297-x"
    assert got[1].brand == "GAN CRAFT" and got[1].is_business
    assert "« Ratchet »" in got[1].title


def test_parse_empty_page():
    assert parse_catalog_html("<html>pas de données</html>") == []


def test_parse_item_page():
    text = '"description":"Leurre neuf\\nboîte incluse","photos":"https://images1.vinted.net/t/b/f800/1.webp?s=2"'
    html = f"<script>self.__next_f.push([1,{json.dumps(text)}])</script>"
    desc, photos = parse_item_html(html)
    assert desc == "Leurre neuf\nboîte incluse"
    assert photos == ["https://images1.vinted.net/t/b/f800/1.webp?s=2"]


def test_normalize():
    assert normalize("Ganz-Craft  RATCHET 184!") == " ganz craft ratchet 184 "
    assert normalize("Édition limitée") == " edition limitee "


def test_model_match_and_margin():
    ev = evaluate(listing(11265247297, "Leurre Gan Craft Jointed Claw Ratched 184", 50, fee="3.20"),
                  TARGETS, CFG, REF_ID)
    assert ev.target.modele == "Jointed Claw Ratchet 184"
    assert ev.is_candidate and ev.kind == "modele"
    assert ev.age_days < 1


def test_most_specific_model_wins():
    ev = evaluate(listing(REF_ID, "Megabass Vision Oneten SW 110", 5), TARGETS, CFG, REF_ID)
    assert ev.target.modele == "Vision 110 LBO SW"


def test_overpriced_model_is_not_candidate():
    ev = evaluate(listing(REF_ID, "Megabass Vision Oneten 110", 22), TARGETS, CFG, REF_ID)
    assert ev.target is not None and not ev.is_candidate


def test_model_needs_brand_when_ambiguous():
    ev = evaluate(listing(REF_ID, "Pop x leurre", 3), TARGETS, CFG, REF_ID)
    assert ev.target is None


def test_limited_edition_flagged():
    ev = evaluate(listing(REF_ID, "Megabass Popmax SP-C – Édition limitée Exhibition 2026", 20,
                          brand="Megabass"), TARGETS, CFG, REF_ID)
    assert ev.is_candidate and ev.is_limited


def test_lot_with_brands_and_generic_lot():
    ev = evaluate(listing(REF_ID, "Lot 22 leurres Megabass, Duo Ryuki, D contact", 140), TARGETS, CFG, REF_ID)
    assert ev.kind == "lot" and "Megabass" in ev.brands
    ev2 = evaluate(listing(REF_ID, "Lot de 61 leurres", 50), TARGETS, CFG, REF_ID)
    assert ev2.kind == "lot"
    ev3 = evaluate(listing(REF_ID, "Lot de 5 leurres", 50), TARGETS, CFG, REF_ID)
    assert not ev3.is_candidate


def test_age_from_id():
    old = evaluate(listing(10_895_770_916, "Ganz Craft Ratchet 184 F", 65), TARGETS, CFG, REF_ID)
    assert 20 < old.age_days < 30
    assert old.offer <= 38  # plafonné à l'achat max de la grille


def test_offer_rules():
    assert suggested_offer(20, 1, 25) == 20          # récent et sous l'achat max : acheter
    assert suggested_offer(40, 1, 25) == 25          # récent mais trop cher : plafonné
    assert suggested_offer(100, 40, None) == 60      # plus d'un mois : 60 %
    assert suggested_offer(100, 10, None) == 72      # 1 à 4 semaines : 72 %


def test_decide_with_ai_and_counterfeit():
    item = listing(REF_ID, "Megabass Popmax SP-C", 20, brand="Megabass")
    ev = evaluate(item, TARGETS, CFG, REF_ID)
    reco, resale, margin, offer = decide(ev, {"valeur_revente_totale_eur": 90, "recommandation": "acheter",
                                              "offre_conseillee_eur": 20}, item, CFG)
    assert reco == "acheter" and resale == 90 and margin > 50
    reco2, *_ = decide(ev, {"recommandation": "acheter", "risque_contrefacon": "élevé"}, item, CFG)
    assert reco2 == "ignorer"


def test_safe_text():
    assert safe_text("=IMPORTXML(1)") == "'=IMPORTXML(1)"
    assert safe_text("Leurre") == "Leurre"
