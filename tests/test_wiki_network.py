"""Acquisition du réseau de vols directs depuis Wikipédia."""

from pathlib import Path

import pytest

from scrapers.wiki_network import (
    _destinations_table,
    fetch_destination_network,
    parse_destinations_table,
    resolve_airport_article,
    resolve_titles_to_iata,
)

FIXTURES = Path(__file__).parent / "fixtures"
LIM_TABLE = (FIXTURES / "wikipedia_lim_destinations.html").read_text(encoding="utf-8")


def test_extrait_les_lignes_compagnie_destination():
    lignes = parse_destinations_table(LIM_TABLE)
    assert len(lignes) > 40, "la table LIM compte 75 liens de destination"
    compagnies = {c for c, _, _ in lignes}
    assert "Plus Ultra Líneas Aéreas" in compagnies
    assert "Level" in compagnies
    assert "Air Europa" in compagnies


def test_resout_les_titres_darticle_pas_les_libelles():
    """Le libellé affiché est 'Madrid', le titre d'article est tout autre —
    c'est le titre qu'il faut, c'est lui qui résout en IATA."""
    lignes = parse_destinations_table(LIM_TABLE)
    plus_ultra = [t for c, t, _ in lignes if c == "Plus Ultra Líneas Aéreas"]
    assert len(plus_ultra) == 1
    assert "Madrid" in plus_ultra[0] and "Barajas" in plus_ultra[0]


def test_ignore_les_liens_de_citation():
    """Les <sup> de référence contiennent des <a href='#cite_note-N'> : aucun
    ne doit se retrouver pris pour une destination."""
    lignes = parse_destinations_table(LIM_TABLE)
    assert not [t for _, t, _ in lignes if t.startswith("#") or "cite_note" in t]


def test_detecte_les_destinations_saisonnieres():
    """Air Canada : Montréal–Trudeau en régulier, Toronto–Pearson après
    <b>Seasonal:</b>."""
    lignes = parse_destinations_table(LIM_TABLE)
    air_canada = {t: s for c, t, s in lignes if c == "Air Canada"}
    montreal = [t for t in air_canada if "Trudeau" in t]
    toronto = [t for t in air_canada if "Pearson" in t]
    assert montreal and air_canada[montreal[0]] is False
    assert toronto and air_canada[toronto[0]] is True


def test_table_vide_rend_une_liste_vide():
    assert parse_destinations_table("<table class='wikitable'></table>") == []


def test_absence_de_table_degrade_avec_avertissement_visible(capsys):
    """Un fragment sans <table> n'est pas une table vide légitime (la Task 4
    aurait dû en isoler une) : le signal perdu doit rester visible — pas de
    dégradation silencieuse — même si le résultat rendu est [] dans les deux cas."""
    lignes = parse_destinations_table("<p>pas de table ici</p>")
    assert lignes == []
    assert "⚠️" in capsys.readouterr().out


def _fetch_factice(reponses):
    """Transport factice : rend les réponses dans l'ordre et enregistre les appels."""
    calls = []

    def fetch(host, params):
        calls.append((host, params))
        return reponses[len(calls) - 1]

    fetch.calls = calls
    return fetch


def test_resolve_airport_article_enchaine_wikidata():
    fetch = _fetch_factice([
        {"query": {"search": [{"title": "Q1142219"}]}},
        {"entities": {"Q1142219": {"sitelinks": {
            "enwiki": {"title": "Jorge Chávez International Airport"}}}}},
    ])
    assert resolve_airport_article("LIM", fetch=fetch) == (
        "Jorge Chávez International Airport"
    )
    assert fetch.calls[0][1]["srsearch"] == "haswbstatement:P238=LIM"


def test_resolve_airport_article_rend_none_si_introuvable():
    fetch = _fetch_factice([{"query": {"search": []}}])
    assert resolve_airport_article("ZZZ", fetch=fetch) is None


def test_resolve_titles_to_iata_demande_les_redirections():
    """Sans redirects=1, les deux variantes de titre de Madrid comptent pour
    deux passerelles distinctes et l'écart est faussé. Non négociable."""
    fetch = _fetch_factice([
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
        "Adolfo Suárez Madrid-Barajas Airport": "MAD",
        "Adolfo Suárez Madrid–Barajas Airport": "MAD",
    }


def test_resolve_titles_to_iata_ignore_les_entites_sans_p238():
    fetch = _fetch_factice([
        {"query": {"pages": [
            {"title": "Lima", "pageprops": {"wikibase_item": "Q2868"}}]}},
        {"entities": {"Q2868": {"claims": {}}}},
    ])
    assert resolve_titles_to_iata(["Lima"], fetch=fetch) == {}


def test_fetch_destination_network_compose_la_chaine():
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
    fetch = _fetch_factice([
        {"query": {"search": [{"title": "Q1142219"}]}},
        {"entities": {"Q1142219": {"sitelinks": {"enwiki": {"title": "LIM Article"}}}}},
        {"parse": {"text": table}},
        {"query": {"pages": [
            {"title": "Madrid Airport", "pageprops": {"wikibase_item": "Q1"}},
            {"title": "Barcelona Airport", "pageprops": {"wikibase_item": "Q2"}},
        ]}},
        {"entities": {
            "Q1": {"claims": {"P238": [{"mainsnak": {"datavalue": {"value": "MAD"}}}]}},
            "Q2": {"claims": {"P238": [{"mainsnak": {"datavalue": {"value": "BCN"}}}]}},
        }},
    ])
    routes, unresolved = fetch_destination_network("LIM", fetch=fetch)
    assert unresolved == 0
    assert {(r.carrier, r.gateway) for r in routes} == {
        ("Plus Ultra Líneas Aéreas", "MAD"),
        ("Level", "BCN"),
    }


def test_fetch_destination_network_compte_les_non_resolues():
    table = (
        '<table class="wikitable">'
        "<tr><th>Airlines</th><th>Destinations</th></tr>"
        '<tr><td>Test Air</td><td><a href="/wiki/Une_Ville">Ville</a></td></tr>'
        "</table>"
    )
    fetch = _fetch_factice([
        {"query": {"search": [{"title": "Q1"}]}},
        {"entities": {"Q1": {"sitelinks": {"enwiki": {"title": "A"}}}}},
        {"parse": {"text": table}},
        {"query": {"pages": [{"title": "Une Ville",
                              "pageprops": {"wikibase_item": "Q9"}}]}},
        {"entities": {"Q9": {"claims": {}}}},
    ])
    routes, unresolved = fetch_destination_network("LIM", fetch=fetch)
    assert routes == []
    assert unresolved == 1


def test_fetch_destination_network_article_introuvable(capsys):
    """Un code IATA sans article résolu n'est pas un aéroport à zéro
    destination : les deux rendent ([], 0), mais seul le premier est un
    signal perdu — il doit rester visible (pas de dégradation silencieuse)."""
    fetch = _fetch_factice([{"query": {"search": []}}])
    assert fetch_destination_network("ZZZ", fetch=fetch) == ([], 0)
    assert "⚠️" in capsys.readouterr().out


def test_destinations_table_ignore_les_tables_decoy():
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
