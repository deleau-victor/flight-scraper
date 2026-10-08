"""Rendu du rapport final — aucun réseau, aucune mutation du modèle.

`reporting.py` n'avait aucun test avant cette revue (T11-b). C1 et I1 l'ont
forcé à changer une table de 19 colonnes : ce fichier cible précisément les
deux points où une régression serait invisible à l'œil — le bandeau qui
choisit le « meilleur prix total », et l'alignement en-tête ↔ valeur des
colonnes de prix, le genre d'endroit où une permutation se glisse en
silence.
"""
from models import FlightOffer
from reporting import (
    _render_arrival_stats,
    _render_dashboard,
    _render_departure_stats,
    _render_route_stats,
    _render_self_transfer_blocks,
    _render_top_price,
    _render_top_score,
)


def offer(**overrides):
    base = dict(
        source="google_flights",
        depart_date="2027-04-28", depart_jour="Wed",
        retour_date="2027-05-21", retour_jour="Fri", nuits=23,
        from_airport="MAD", to_airport="LIM",
        prix_billet=676.0, transport_cost=0, arrival_transport_cost=0,
        prix_total=676.0, prix_str="€676",
        compagnies="Plus Ultra", escale="Nonstop",
        duree_min=730, duree_fmt="12h10", nb_escales=0,
        score=676.0,
    )
    base.update(overrides)
    return FlightOffer(**base)


# ─── C1 : le bandeau doit choisir l'offre au meilleur RÉSERVABLE ───

def test_dashboard_banner_picks_the_offer_with_the_best_bookable_total():
    """Reproduit la paire Plus Ultra / LEVEL de la revue de branche : prix
    affichés 676 €/650 €, prix réservables 571 €/650 € (remise nulle mesurée
    pour LEVEL, pas une invention). Le bandeau « Meilleur prix total » doit
    annoncer Plus Ultra à 571 €, pas LEVEL à 650 € — c'est l'inversion exacte
    que cette branche existe pour corriger (C1).

    Ce test suppose que `prix_total` a déjà été recalculé depuis le prix
    réservable (contrat de `apply_panels`, couvert séparément dans
    test_booking_enrichment.py) : il cible la sélection de reporting.py, pas
    le recalcul lui-même.
    """
    plus_ultra = offer(
        compagnies="Plus Ultra", from_airport="MAD", to_airport="LIM",
        prix_billet=676.0, prix_reservable=571.0, prix_total=571.0,
        score=571.0, nuits=23,
    )
    level = offer(
        compagnies="LEVEL", from_airport="BCN", to_airport="LIM",
        prix_billet=650.0, prix_reservable=650.0, prix_total=650.0,
        score=650.0, nuits=20,
    )

    panel = _render_dashboard([plus_ultra, level])
    text = panel.renderable.plain

    i = text.index("Meilleur prix total : ")
    line = text[i:i + 60]
    assert "€571" in line
    assert "MAD → LIM" in line
    assert "€650" not in line


# ─── T11-b : alignement en-tête ↔ valeur des colonnes de prix ───

def test_top_score_table_price_columns_align_header_to_value():
    """Colonnes « Total », « Billet », « Réserv. », « Vendeur », « Bag. » du
    TOP (19 colonnes) : vérifie à la fois le `header` ET le `_cells` de
    chaque index. C'est exactement le genre d'endroit où une permutation
    entre `add_column` et `add_row` se glisse sans qu'aucun test ne la voie.

    Les 3 lignes couvrent aussi les 3 branches du badge bagage (I1) :
    inclus (🧳), facturé (+35€), inconnu (?) — piloté sur `baggage_penalty`,
    pas sur une sous-chaîne de `baggage_detail`.
    """
    flights = [
        offer(
            compagnies="Plus Ultra", prix_billet=676.0, prix_str="€676",
            prix_reservable=571.0, prix_total=621.0, score=600.0,
            vendeur="lastminute.com",
            baggage_detail="MAD→LIM:cabine=1,soute=1", baggage_penalty=0.0,
        ),
        offer(
            compagnies="Iberia", prix_billet=800.0, prix_str="€800",
            prix_reservable=800.0, prix_total=800.0, score=835.0,
            vendeur="Iberia",
            baggage_detail="MAD→LIM:cabine=1,soute=0", baggage_penalty=35.0,
        ),
        offer(
            compagnies="KLM", prix_billet=900.0, prix_str="€900",
            prix_reservable=0.0, prix_total=900.0, score=900.0,
            vendeur="",
            baggage_detail="", baggage_penalty=0.0,
        ),
    ]

    table = _render_top_score(flights)
    headers = [c.header for c in table.columns]
    assert headers[2:7] == ["Total", "Billet", "Réserv.", "Vendeur", "Bag."]

    assert [cell.plain for cell in table.columns[2]._cells] == [
        "€621", "€800", "€900",
    ]
    assert table.columns[3]._cells == ["€676", "€800", "€900"]
    assert table.columns[4]._cells == ["571", "800", "—"]
    assert table.columns[5]._cells == ["lastminute.com", "Iberia", "—"]
    assert table.columns[6]._cells == ["🧳", "+35€", "?"]


# ─── I3 : le badge bagage ne doit pas confondre une date et « soute=-1 » ───

def test_baggage_badge_ignores_a_date_that_happens_to_contain_dash_one():
    """`"2027-10-28"` contient `"-1"` (dans `"-10"`), mais ni `"cabine=-1"`
    ni `"soute=-1"`. Avant I3, le test `"-1" in f.baggage_detail` l'aurait
    lu comme une franchise inconnue (« ? ») alors que cabine et soute sont
    connues et incluses (`baggage_penalty == 0`, donc 🧳 attendu).

    `baggage_detail` ne porte pas de date aujourd'hui (seulement un préfixe
    de route IATA) — ce test anticipe le jour où ce serait le cas (cf. I3),
    comme l'a fait la revue de branche qui l'a signalé.
    """
    flights = [
        offer(
            baggage_detail="2027-10-28:cabine=1,soute=1", baggage_penalty=0.0,
        ),
    ]
    table = _render_top_score(flights)
    assert table.columns[6]._cells == ["🧳"]


def test_baggage_badge_still_flags_an_actual_unknown_franchise():
    """Non-régression : `BAGGAGE_UNKNOWN` (`-1`) doit toujours produire « ? »
    quand il est bien `cabine=-1` ou `soute=-1`."""
    flights = [
        offer(baggage_detail="MAD→LIM:cabine=-1,soute=-1", baggage_penalty=0.0),
    ]
    table = _render_top_score(flights)
    assert table.columns[6]._cells == ["?"]


# ─── I1 : TOP 15 par prix total doit aussi porter Réserv./Vendeur ───

def test_top_price_table_shows_the_bookable_price_and_vendor():
    """Même défaut que le TOP par score avant I1 : « Total » (réservable
    depuis C1) et « Billet » (affiché) côte à côte sans rien pour combler
    l'écart. Vérifie en-tête ET cellules, comme T11-b pour _render_top_score.
    """
    flights = [
        offer(
            compagnies="Plus Ultra", prix_billet=676.0, prix_str="€676",
            prix_reservable=571.0, prix_total=621.0,
            vendeur="lastminute.com",
        ),
        offer(
            compagnies="KLM", prix_billet=900.0, prix_str="€900",
            prix_reservable=0.0, prix_total=900.0,
            vendeur="",
        ),
    ]
    table = _render_top_price(flights)
    headers = [c.header for c in table.columns]
    assert headers[1:4] == ["Total", "Billet", "Réserv."]
    assert headers[4] == "Vendeur"

    assert [c.plain for c in table.columns[1]._cells] == ["€621", "€900"]
    assert table.columns[2]._cells == ["€676", "€900"]
    assert table.columns[3]._cells == ["571", "—"]
    assert table.columns[4]._cells == ["lastminute.com", "—"]


# ─── I1 : bloc self-transfer, l'addition doit retomber sur le total du titre ───

def test_self_transfer_block_shows_the_bookable_price_and_vendor_in_the_sum():
    """Reproduit le panneau de la revue de branche : le titre annonce
    `€621 total`, calculé (C1) depuis `prix_reservable`. Avant I1, la ligne
    d'addition ne montrait que billet + transports (676+30+20=726≠621) —
    une contradiction visible dans le MÊME panel. Après I1, le réservable et
    son vendeur apparaissent dans la chaîne, et 571+30+20=621 s'y lit.
    """
    f = offer(
        self_transfer=True,
        compagnies="Vueling + Plus Ultra",
        prix_billet=676.0, prix_reservable=571.0, vendeur="lastminute.com",
        transport_cost=30, arrival_transport_cost=20,
        prix_total=621.0,
    )
    panels = _render_self_transfer_blocks([f])
    # panels[0] = en-tête, panels[1] = cette offre, panels[2] = avertissement.
    body_text = panels[1].renderable.plain
    title = panels[1].title

    assert "€621 total" in title
    assert "676€ billet" in body_text
    assert "571€ réservable" in body_text
    assert "(lastminute.com)" in body_text
    assert "30€ dep" in body_text
    assert "20€ dest" in body_text
    assert "621€" in body_text


def test_self_transfer_block_falls_back_to_the_displayed_price_without_a_vendor():
    """Sans panneau exploitable (`vendeur` vide, `prix_reservable` resté à
    0 — valeurs par défaut quand l'enrichissement n'a rien trouvé pour cette
    offre précise), l'addition doit retomber sur le prix AFFICHÉ, pas
    afficher un réservable fantôme à 0€."""
    f = offer(
        self_transfer=True,
        prix_billet=676.0, prix_reservable=0.0, vendeur="",
        transport_cost=30, arrival_transport_cost=20,
        prix_total=726.0,
    )
    panels = _render_self_transfer_blocks([f])
    body_text = panels[1].renderable.plain

    assert "réservable" not in body_text
    assert "676€ billet" in body_text
    assert "726€" in body_text


# ─── I1 : tableaux de stats — le total agrégé doit nommer sa base ───

def test_arrival_stats_names_the_bookable_basis_of_its_total_column():
    """Choix fait pour les 3 tableaux de stats (arrivée/départ/route) :
    renommer plutôt qu'ajouter une colonne « Réserv. min », parce que
    « Billet min » et « TOTAL min » sont déjà deux minima INDÉPENDANTS
    (potentiellement deux offres distinctes) — une 3e colonne n'aurait pas
    rendu les lignes additives pour autant, seulement rajouté une colonne à
    un tableau déjà dense."""
    flights = [offer(to_airport="LIM", prix_billet=676.0, prix_total=621.0)]
    table = _render_arrival_stats(flights)
    headers = [c.header for c in table.columns]
    assert "TOTAL min (réserv.)" in headers
    assert "TOTAL min" not in headers


def test_departure_stats_names_the_bookable_basis_of_its_total_column():
    flights = [offer(from_airport="MAD", prix_billet=676.0, prix_total=621.0)]
    table = _render_departure_stats(flights)
    headers = [c.header for c in table.columns]
    assert "TOTAL min (réserv.)" in headers


def test_route_stats_names_the_bookable_basis_of_its_total_column():
    flights = [offer(prix_billet=676.0, prix_total=621.0)]
    table = _render_route_stats(flights)
    headers = [c.header for c in table.columns]
    assert "TOTAL min (réserv.)" in headers
