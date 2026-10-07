"""Acquisition du réseau de vols directs depuis Wikipédia."""

from pathlib import Path

from scrapers.wiki_network import parse_destinations_table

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
