"""Les lignes d'itinéraire livrent leurs horaires COMPLETS et DATÉS.

Pourquoi ce fichier a été réécrit : sa première version testait une fixture
SYNTHÉTIQUE, écrite à la main après avoir sondé une page réelle mais sans
en garder la structure. Elle ne portait qu'un exemplaire de chaque horaire,
là où Google en écrit trois (span visible, `role="text"`, span caché). Une
extraction par indice positionnel sur le texte du nœud prenait donc DEUX
COPIES DU DÉPART, et l'« heure d'arrivée » valait l'heure de départ.

Conséquence sur le run : la correspondance au hub au retour était
surestimée de toute la durée du long-courrier, soit dix à douze heures.
Des offres impossibles étaient acceptées, des offres valides rejetées.

La règle qui en sort, et qui vaut au-delà de ce fichier : **un parseur de
HTML Google se teste sur une capture réelle.** Une fixture synthétique ne
peut servir qu'à ajouter un cas limite PAR-DESSUS. Le dépôt possédait déjà
deux captures qui invalidaient le code.
"""

import pathlib

from scrapers.booking_panel import parse_itinerary_rows

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
REELLE = (FIXTURES / "google_flights_chains.html").read_text(encoding="utf-8")
SYNTHETIQUE = (FIXTURES / "return_rows_with_times.html").read_text(encoding="utf-8")


def test_l_arrivee_n_est_pas_le_depart_sur_une_capture_reelle():
    """Le défaut que la fixture synthétique cachait.

    Sur `google_flights_chains.html`, le texte du premier nœud porte
    ['8:00 AM', '8:00 AM', '6:10 PM', '6:10 PM', '8:00 AM', '6:10 PM'] :
    six horaires pour deux valeurs. L'arrivée réelle est 6:10 PM.
    """
    rows = parse_itinerary_rows(REELLE)
    assert rows[0].depart_date_heure.startswith("8:00 AM")
    assert rows[0].arrivee_date_heure.startswith("6:10 PM")
    assert rows[0].depart_date_heure != rows[0].arrivee_date_heure


def test_les_horaires_portent_leur_date():
    """Sans la date, `parse_time_str` rend `None` — il coupe sur « on ».

    Et surtout, un long-courrier vers l'est atterrit LE LENDEMAIN : recoller
    une date unique aux deux bouts produit une arrivée antérieure au
    départ, donc une correspondance calculée à l'envers.
    """
    from utils import parse_time_str

    rows = parse_itinerary_rows(REELLE)
    assert rows[0].depart_date_heure == "8:00 AM on Fri, Nov 20"
    assert rows[0].arrivee_date_heure == "6:10 PM on Fri, Nov 20"
    # Et le format doit réellement traverser le parseur du dépôt.
    assert parse_time_str(rows[0].depart_date_heure) is not None
    assert parse_time_str(rows[0].arrivee_date_heure) is not None


def test_les_espaces_insecables_sont_normalisees():
    """Google sépare par U+202F (fine insécable) ET U+00A0 (insécable).

    `strptime`, avec des espaces littérales dans son format, échoue sur les
    deux — et `parse_time_str` rendrait alors `None` pour CHAQUE ligne,
    donc toutes les offres seraient écartées en silence.
    """
    rows = parse_itinerary_rows(REELLE)
    for valeur in (rows[0].depart_date_heure, rows[0].arrivee_date_heure):
        assert " " not in valeur
        assert "\xa0" not in valeur


def test_une_ligne_sans_horaire_date_rend_none_sans_casser_les_autres():
    """Une ligne abîmée ne doit pas emporter la page.

    La fixture synthétique sert ICI, et seulement ici : elle ajoute des cas
    limites — ligne illisible, ligne à moitié lue — qu'aucune capture
    réelle ne contient.
    """
    rows = parse_itinerary_rows(SYNTHETIQUE)
    assert all(r.depart_date_heure is None for r in rows)
    assert all(r.arrivee_date_heure is None for r in rows)
    # Les prix, eux, restent lus : la garantie préexistante est intacte.
    assert [r.price for r in rows[:2]] == [733.0, 812.0]


def test_le_prix_reste_lu_comme_avant():
    rows = parse_itinerary_rows(REELLE)
    assert rows[0].price is not None
