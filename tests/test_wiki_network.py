"""Acquisition du réseau de vols directs depuis Wikipédia."""

from pathlib import Path

from scrapers.wiki_network import (
    _destinations_table,
    fetch_destination_network,
    parse_destinations_table,
    resolve_airport_article,
    resolve_titles_to_iata,
)

FIXTURES = Path(__file__).parent / "fixtures"
LIM_TABLE = (FIXTURES / "wikipedia_lim_destinations.html").read_text(encoding="utf-8")


def test_extracts_carrier_destination_rows():
    rows = parse_destinations_table(LIM_TABLE)
    assert len(rows) > 40, "la table LIM compte 75 liens de destination"
    carriers = {c for c, _, _ in rows}
    assert "Plus Ultra Líneas Aéreas" in carriers
    assert "Level" in carriers
    assert "Air Europa" in carriers


def test_resolves_article_titles_not_display_labels():
    """Le libellé affiché est 'Madrid', le titre d'article est tout autre —
    c'est le titre qu'il faut, c'est lui qui résout en IATA."""
    rows = parse_destinations_table(LIM_TABLE)
    plus_ultra = [t for c, t, _ in rows if c == "Plus Ultra Líneas Aéreas"]
    assert len(plus_ultra) == 1
    assert "Madrid" in plus_ultra[0] and "Barajas" in plus_ultra[0]


def test_ignores_citation_links():
    """Les <sup> de référence contiennent des <a href='#cite_note-N'> : aucun
    ne doit se retrouver pris pour une destination."""
    rows = parse_destinations_table(LIM_TABLE)
    assert not [t for _, t, _ in rows if t.startswith("#") or "cite_note" in t]


def test_detects_seasonal_destinations():
    """Air Canada : Montréal–Trudeau en régulier, Toronto–Pearson après
    <b>Seasonal:</b>."""
    rows = parse_destinations_table(LIM_TABLE)
    air_canada = {t: s for c, t, s in rows if c == "Air Canada"}
    montreal = [t for t in air_canada if "Trudeau" in t]
    toronto = [t for t in air_canada if "Pearson" in t]
    assert montreal and air_canada[montreal[0]] is False
    assert toronto and air_canada[toronto[0]] is True


def test_empty_table_returns_empty_list():
    assert parse_destinations_table("<table class='wikitable'></table>") == []


def test_missing_table_degrades_with_visible_warning(capsys):
    """Un fragment sans <table> n'est pas une table vide légitime (la Task 4
    aurait dû en isoler une) : le signal perdu doit rester visible — pas de
    dégradation silencieuse — même si le résultat rendu est [] dans les deux cas."""
    rows = parse_destinations_table("<p>pas de table ici</p>")
    assert rows == []
    assert "⚠️" in capsys.readouterr().out


def _fake_fetch(responses):
    """Transport factice : rend les réponses dans l'ordre et enregistre les appels."""
    calls = []

    def fetch(host, params):
        calls.append((host, params))
        return responses[len(calls) - 1]

    fetch.calls = calls
    return fetch


def test_resolve_airport_article_chains_wikidata():
    fetch = _fake_fetch([
        {"query": {"search": [{"title": "Q1142219"}]}},
        {"entities": {"Q1142219": {"sitelinks": {
            "enwiki": {"title": "Jorge Chávez International Airport"}}}}},
    ])
    assert resolve_airport_article("LIM", fetch=fetch) == (
        "Jorge Chávez International Airport"
    )
    assert fetch.calls[0][1]["srsearch"] == "haswbstatement:P238=LIM"


def test_resolve_airport_article_returns_none_when_not_found():
    fetch = _fake_fetch([{"query": {"search": []}}])
    assert resolve_airport_article("ZZZ", fetch=fetch) is None


def test_resolve_titles_to_iata_requests_redirects():
    """Sans redirects=1, les deux variantes de titre de Madrid comptent pour
    deux passerelles distinctes et l'écart est faussé. Non négociable."""
    fetch = _fake_fetch([
        {"query": {
            "redirects": [
                {"from": "Adolfo Suárez Madrid-Barajas Airport",
                 "to": "Madrid–Barajas Airport"},
                {"from": "Adolfo Suárez Madrid–Barajas Airport",
                 "to": "Madrid–Barajas Airport"},
            ],
            "pages": [{"title": "Madrid–Barajas Airport",
                       "pageprops": {"wikibase_item": "Q166276"}}],
        }},
        {"entities": {"Q166276": {"claims": {"P238": [
            {"mainsnak": {"datavalue": {"value": "MAD"}}}]}}}},
    ])
    result = resolve_titles_to_iata([
        "Adolfo Suárez Madrid-Barajas Airport",
        "Adolfo Suárez Madrid–Barajas Airport",
    ], fetch=fetch)
    assert fetch.calls[0][1]["redirects"] == "1"
    assert result == {
        "Adolfo Suárez Madrid-Barajas Airport": ("MAD", ""),
        "Adolfo Suárez Madrid–Barajas Airport": ("MAD", ""),
    }


def test_resolve_titles_to_iata_skips_entities_without_p238():
    fetch = _fake_fetch([
        {"query": {"pages": [
            {"title": "Lima", "pageprops": {"wikibase_item": "Q2868"}}]}},
        {"entities": {"Q2868": {"claims": {}}}},
    ])
    assert resolve_titles_to_iata(["Lima"], fetch=fetch) == {}


def test_resolve_titles_to_iata_returns_country():
    """P17 vient de la même réponse que P238, sans requête supplémentaire."""
    fetch = _fake_fetch([
        {"query": {"pages": [
            {"title": "Madrid Airport", "pageprops": {"wikibase_item": "Q1"}}]}},
        {"entities": {"Q1": {"claims": {
            "P238": [{"mainsnak": {"datavalue": {"value": "MAD"}}}],
            "P17": [{"mainsnak": {"datavalue": {"value": {"id": "Q29"}}}}],
        }}}},
    ])
    assert resolve_titles_to_iata(["Madrid Airport"], fetch=fetch) == {
        "Madrid Airport": ("MAD", "Q29"),
    }
    # Un seul appel wbgetentities : le pays ne coûte aucune requête de plus.
    assert sum(1 for h, p in fetch.calls
               if p.get("action") == "wbgetentities") == 1


def test_resolve_titles_to_iata_tolerates_missing_country():
    """Une entité sans P17 rend un pays vide, pas une exception."""
    fetch = _fake_fetch([
        {"query": {"pages": [
            {"title": "X Airport", "pageprops": {"wikibase_item": "Q1"}}]}},
        {"entities": {"Q1": {"claims": {
            "P238": [{"mainsnak": {"datavalue": {"value": "XXX"}}}]}}}},
    ])
    assert resolve_titles_to_iata(["X Airport"], fetch=fetch) == {
        "X Airport": ("XXX", ""),
    }


def test_fetch_destination_network_composes_the_chain():
    table = (
        '<table class="wikitable">'
        "<tr><th>Airlines</th><th>Destinations</th></tr>"
        '<tr><td>Plus Ultra Líneas Aéreas</td>'
        '<td><a href="/wiki/Madrid_Airport">Madrid</a>'
        '<sup><a href="#cite_note-1">[1]</a></sup></td></tr>'
        '<tr><td>Level</td>'
        '<td><a href="/wiki/Barcelona_Airport">Barcelona</a></td></tr>'
        "</table>"
    )
    fetch = _fake_fetch([
        {"query": {"search": [{"title": "Q1142219"}]}},
        {"entities": {"Q1142219": {"sitelinks": {"enwiki": {"title": "LIM Article"}}}}},
        {"parse": {"text": table}},
        {"query": {"pages": [
            {"title": "Madrid Airport", "pageprops": {"wikibase_item": "Q1"}},
            {"title": "Barcelona Airport", "pageprops": {"wikibase_item": "Q2"}},
            {"title": "LIM Article", "pageprops": {"wikibase_item": "Q3"}},
        ]}},
        {"entities": {
            "Q1": {"claims": {
                "P238": [{"mainsnak": {"datavalue": {"value": "MAD"}}}],
                "P17": [{"mainsnak": {"datavalue": {"value": {"id": "Q29"}}}}],
            }},
            "Q2": {"claims": {
                "P238": [{"mainsnak": {"datavalue": {"value": "BCN"}}}],
                "P17": [{"mainsnak": {"datavalue": {"value": {"id": "Q29"}}}}],
            }},
            "Q3": {"claims": {
                "P238": [{"mainsnak": {"datavalue": {"value": "LIM"}}}],
                "P17": [{"mainsnak": {"datavalue": {"value": {"id": "Q419"}}}}],
            }},
        }},
    ])
    routes, unresolved, destination_country = fetch_destination_network(
        "LIM", fetch=fetch,
    )
    assert unresolved == 0
    assert {(r.carrier, r.gateway, r.country) for r in routes} == {
        ("Plus Ultra Líneas Aéreas", "MAD", "Q29"),
        ("Level", "BCN", "Q29"),
    }
    assert destination_country == "Q419"


def test_fetch_destination_network_counts_unresolved():
    table = (
        '<table class="wikitable">'
        "<tr><th>Airlines</th><th>Destinations</th></tr>"
        '<tr><td>Test Air</td><td><a href="/wiki/Une_Ville">Ville</a></td></tr>'
        "</table>"
    )
    fetch = _fake_fetch([
        {"query": {"search": [{"title": "Q1"}]}},
        {"entities": {"Q1": {"sitelinks": {"enwiki": {"title": "A"}}}}},
        {"parse": {"text": table}},
        {"query": {"pages": [
            {"title": "Une Ville", "pageprops": {"wikibase_item": "Q9"}},
            {"title": "A", "pageprops": {"wikibase_item": "Q10"}},
        ]}},
        {"entities": {
            "Q9": {"claims": {}},
            "Q10": {"claims": {
                "P238": [{"mainsnak": {"datavalue": {"value": "LIM"}}}],
                "P17": [{"mainsnak": {"datavalue": {"value": {"id": "Q419"}}}}],
            }},
        }},
    ])
    routes, unresolved, destination_country = fetch_destination_network(
        "LIM", fetch=fetch,
    )
    assert routes == []
    assert unresolved == 1
    assert destination_country == "Q419"


def test_fetch_destination_network_counts_unresolved_destinations_once_each():
    """Une même destination non résolue, vue via deux compagnies différentes,
    ne doit compter qu'une fois : c'est une destination non résolue, pas
    deux lignes non résolues (le docstring parle de destinations)."""
    table = (
        '<table class="wikitable">'
        "<tr><th>Airlines</th><th>Destinations</th></tr>"
        '<tr><td>Test Air</td><td><a href="/wiki/Une_Ville">Ville</a></td></tr>'
        '<tr><td>Autre Air</td><td><a href="/wiki/Une_Ville">Ville</a></td></tr>'
        "</table>"
    )
    fetch = _fake_fetch([
        {"query": {"search": [{"title": "Q1"}]}},
        {"entities": {"Q1": {"sitelinks": {"enwiki": {"title": "A"}}}}},
        {"parse": {"text": table}},
        {"query": {"pages": [
            {"title": "Une Ville", "pageprops": {"wikibase_item": "Q9"}},
            {"title": "A", "pageprops": {"wikibase_item": "Q10"}},
        ]}},
        {"entities": {
            "Q9": {"claims": {}},
            "Q10": {"claims": {
                "P238": [{"mainsnak": {"datavalue": {"value": "LIM"}}}],
                "P17": [{"mainsnak": {"datavalue": {"value": {"id": "Q419"}}}}],
            }},
        }},
    ])
    routes, unresolved, _ = fetch_destination_network("LIM", fetch=fetch)
    assert routes == []
    assert unresolved == 1


def test_fetch_destination_network_article_not_found(capsys):
    """Un code IATA sans article résolu n'est pas un aéroport à zéro
    destination : les deux rendent ([], 0, ""), mais seul le premier est un
    signal perdu — il doit rester visible (pas de dégradation silencieuse)."""
    fetch = _fake_fetch([{"query": {"search": []}}])
    assert fetch_destination_network("ZZZ", fetch=fetch) == ([], 0, "")
    assert "⚠️" in capsys.readouterr().out


def test_destinations_table_ignores_decoy_tables():
    """Un article d'aéroport contient plusieurs table.wikitable (trafic
    annuel, classement des liaisons) : seule celle aux en-têtes
    Airlines/Destinations doit être retenue, sinon le gap serait calculé sur
    des statistiques de trafic plutôt que sur le réseau de vols directs."""
    html = (
        '<table class="wikitable">'
        "<tr><th>Rank</th><th>Airport</th><th>Passengers</th></tr>"
        '<tr><td>1</td><td><a href="/wiki/Decoy_Airport">Decoy</a></td>'
        "<td>12345</td></tr>"
        "</table>"
        '<table class="wikitable">'
        "<tr><th>Airlines</th><th>Destinations</th></tr>"
        '<tr><td>Real Carrier</td>'
        '<td><a href="/wiki/Real_Destination">Real</a></td></tr>'
        "</table>"
    )
    rows = parse_destinations_table(_destinations_table(html))
    assert {c for c, _, _ in rows} == {"Real Carrier"}
    assert not any(title == "Decoy Airport" for _, title, _ in rows)
