"""Rendu du rapport final — aucun réseau, aucune mutation du modèle.

`reporting.py` n'avait aucun test avant cette revue (T11-b). C1 et I1 l'ont
forcé à changer une table de 19 colonnes : ce fichier cible précisément les
deux points où une régression serait invisible à l'œil — le bandeau qui
choisit le « meilleur prix total », et l'alignement en-tête ↔ valeur des
colonnes de prix, le genre d'endroit où une permutation se glisse en
silence.
"""
from models import FlightOffer
from reporting import _render_dashboard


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
