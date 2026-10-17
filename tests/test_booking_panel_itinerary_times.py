"""Les lignes de retour doivent livrer leurs horaires, normalisés.

Sondé sur une page réelle le 2026-10-17 : les lignes `li.pIav2d` portent
bien les horaires, mais `ItineraryRow` ne les exposait pas. Sans l'heure
d'arrivée du retour, la correspondance au hub (leg3→leg4) n'est pas
calculable et toute la stratégie aller-retour s'effondre.
"""

import pathlib

from scrapers.booking_panel import parse_itinerary_rows

FIXTURE = (pathlib.Path(__file__).parent / "fixtures"
           / "return_rows_with_times.html").read_text(encoding="utf-8")


def test_une_ligne_livre_son_heure_de_depart_et_d_arrivee():
    rows = parse_itinerary_rows(FIXTURE)
    assert rows[0].heure_depart == "7:05 AM"
    assert rows[0].heure_arrivee == "5:05 PM"


def test_l_espace_fine_insecable_est_normalisee():
    """Google sépare l'heure de AM/PM par U+202F (espace fine insécable).

    `strptime`, avec une espace littérale dans son format, échoue dessus —
    et `parse_time_str` rendrait alors `None` pour CHAQUE retour, donc
    `calculate_layover_minutes` rendrait `None`, donc
    `build_offer_from_legs` écarterait toutes les offres. En silence.
    """
    rows = parse_itinerary_rows(FIXTURE)
    assert " " not in rows[0].heure_depart
    assert rows[0].heure_depart == "7:05 AM"       # espace ORDINAIRE
    # Et la normalisation doit survivre à un aller-retour par strptime.
    from datetime import datetime
    assert datetime.strptime(f"{rows[0].heure_depart} May 21 2027",
                             "%I:%M %p %b %d %Y")


def test_une_ligne_sans_horaire_lisible_rend_none_sans_casser_les_autres():
    """Une ligne abîmée ne doit pas emporter la page."""
    rows = parse_itinerary_rows(FIXTURE)
    assert len(rows) == 4
    assert rows[2].heure_depart is None
    assert rows[2].heure_arrivee is None
    assert rows[0].heure_depart == "7:05 AM"       # les autres sont intactes


def test_le_prix_reste_lu_comme_avant():
    """Garantie préexistante que l'ajout ne doit pas perdre."""
    rows = parse_itinerary_rows(FIXTURE)
    assert rows[0].price == 733.0
    assert rows[1].price == 812.0


def test_une_ligne_a_moitie_lue_ne_passe_pas_pour_complete():
    """Le cas qui discrimine la garde `>= 2`.

    Une ligne qui ne porte QUE son heure de départ est inutilisable : sans
    l'arrivée, la correspondance au hub n'est pas calculable. Accepter la
    première heure et aller chercher la seconde lèverait un IndexError au
    milieu d'un run — ou, pire selon l'écriture, construirait une offre
    dont l'arrivée serait le départ.

    Aucune des trois autres lignes de la fixture ne couvre ce cas : la
    troisième n'a AUCUNE heure, donc elle rend `None` quelle que soit la
    garde. Il fallait une ligne à exactement une heure.
    """
    rows = parse_itinerary_rows(FIXTURE)
    partielle = rows[3]
    assert partielle.price == 950.0        # la ligne existe bien
    assert partielle.heure_depart is None
    assert partielle.heure_arrivee is None
