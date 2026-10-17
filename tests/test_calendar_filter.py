from datetime import date

import pytest

from scrapers.calendar_picker_scraper import CalendarCell, filter_and_select_top_n
from search_request import LegSpec, SearchRequest


def requete_figee():
    """Les mêmes seuils que l'ancienne fixture `fixed_filter_thresholds`,
    désormais portés par une REQUÊTE au lieu d'attributs de module.

    Cette fixture existait parce que `calendar_picker_scraper` faisait
    `from config import START_DATE, ...` en tête : les noms étaient figés
    dans son espace de noms à l'import, donc `monkeypatch.setattr(config,
    ...)` n'avait aucun effet et il fallait patcher les attributs du module.
    Tout ce piège disparaît — les critères sont maintenant un argument, et il
    n'y a plus de nom à figer.
    """
    return SearchRequest(
        departure_from=date(2026, 8, 17), departure_to=date(2026, 9, 20),
        legs=(LegSpec(origins=("CDG", "BRU"), destinations=("LIM",),
                      weekdays=("thu", "fri", "sat"),
                      nights=(21, 22, 23, 24, 25, 26, 27)),
              LegSpec(origins=("LIM",), destinations=("CDG", "BRU"),
                      weekdays=("sat", "sun", "mon"))),
        max_duration_hours=30, min_price=200, max_price=5000,
        baggage="checked",
    )


def make_cell(da, dr, dep, arr, prix):
    return CalendarCell(date_aller=da, date_retour=dr, dep=dep, arrival=arr, prix=prix)


def test_filter_keeps_valid_weekday_and_duration():
    # Seuils figés par la fixture fixed_filter_thresholds (indépendants de
    # config.py) : 2026-08-27 = jeudi (weekday=3 ∈ ALLOWED_DEPARTURE_WEEKDAYS)
    # 2026-09-19 = samedi (weekday=5 ∈ ALLOWED_RETURN_WEEKDAYS)
    # diff = 23 jours ∈ TRIP_DURATIONS
    cells = [make_cell(date(2026, 8, 27), date(2026, 9, 19), "CDG", "LIM", 1000.0)]
    out = filter_and_select_top_n(cells, requete_figee(), top_n=10)
    assert len(out) == 1
    da, dr, dur, dep, arr = out[0]
    assert da == date(2026, 8, 27)
    assert dr == date(2026, 9, 19)
    assert dur == 23
    assert dep == "CDG"
    assert arr == "LIM"


def test_filter_drops_wrong_weekday():
    # 2026-08-25 = mardi (weekday=1) PAS dans ALLOWED_DEPARTURE_WEEKDAYS.
    # Les deux dates restent dans la fenêtre START_DATE/END_DATE figée par la
    # fixture, pour que ce soit bien le filtre weekday qui exclue la
    # cellule — pas un filtre de date antérieur qui rendrait l'assertion
    # vraie sans rien prouver sur la logique testée.
    cells = [make_cell(date(2026, 8, 25), date(2026, 9, 17), "CDG", "LIM", 1000.0)]
    assert filter_and_select_top_n(cells, requete_figee(), top_n=10) == []


def test_filter_drops_wrong_duration():
    # diff = 10 jours, PAS dans TRIP_DURATIONS. Dates dans la fenêtre figée
    # par la fixture, pour isoler le filtre durée.
    cells = [make_cell(date(2026, 8, 27), date(2026, 9, 6), "CDG", "LIM", 1000.0)]
    assert filter_and_select_top_n(cells, requete_figee(), top_n=10) == []


def test_filter_drops_too_cheap_or_too_expensive():
    # MIN_PRICE=200, MAX_PRICE=5000 (figés par la fixture). Dates dans la
    # fenêtre figée, pour isoler le filtre prix.
    cells = [
        make_cell(date(2026, 8, 27), date(2026, 9, 19), "CDG", "LIM", 100.0),    # sous MIN_PRICE
        make_cell(date(2026, 8, 27), date(2026, 9, 19), "CDG", "LIM", 6000.0),   # au-dessus de MAX_PRICE
    ]
    assert filter_and_select_top_n(cells, requete_figee(), top_n=10) == []


def test_filter_drops_outside_date_range():
    # START_DATE=2026-08-17, END_DATE=2026-09-20 : valeurs figées par la
    # fixture fixed_filter_thresholds, indépendantes de la fenêtre de voyage
    # réelle de config.py. Ces dates d'aller/retour tombent avant START_DATE.
    cells = [make_cell(date(2026, 6, 25), date(2026, 7, 18), "CDG", "LIM", 1000.0)]
    assert filter_and_select_top_n(cells, requete_figee(), top_n=10) == []


def test_filter_top_n_per_route():
    # Les 3 cellules CDG-LIM sont toutes valides (weekday/durée/prix/range,
    # au sens de la fenêtre figée par la fixture fixed_filter_thresholds) :
    # le cap top_n=2 doit donc réellement s'exercer sur le prix, pas sur un
    # filtre antérieur qui aurait déjà réduit le groupe à 2 (c'était le cas
    # avant correction, quand les dates étaient comparées à la fenêtre
    # START_DATE/END_DATE de config.py : un déplacement de cette fenêtre
    # pouvait écarter une cellule par le filtre de dates et non par le cap —
    # len(cdg_lim) == 2 passait alors vacuement). Désormais la fixture fixe
    # la fenêtre une fois pour toutes, donc ce test ne dépend plus de
    # config.py.
    cells = [
        make_cell(date(2026, 8, 27), date(2026, 9, 19), "CDG", "LIM", 1500.0),
        make_cell(date(2026, 8, 28), date(2026, 9, 19), "CDG", "LIM", 1200.0),
        make_cell(date(2026, 8, 29), date(2026, 9, 19), "CDG", "LIM",  900.0),
        make_cell(date(2026, 8, 27), date(2026, 9, 19), "BRU", "LIM", 1100.0),
    ]
    out = filter_and_select_top_n(cells, requete_figee(), top_n=2)
    cdg_lim = [t for t in out if t[3] == "CDG"]
    bru_lim = [t for t in out if t[3] == "BRU"]
    assert len(cdg_lim) == 2
    assert len(bru_lim) == 1
    # Top-2 CDG-LIM doivent être les 2 moins chers (900 le 08-29, 1200 le
    # 08-28) : vérifié sur `out`, pas sur l'entrée du test — sinon l'assertion
    # ne prouve rien du comportement de filter_and_select_top_n.
    cdg_dates_aller = {t[0] for t in cdg_lim}
    assert cdg_dates_aller == {date(2026, 8, 28), date(2026, 8, 29)}
    assert date(2026, 8, 27) not in cdg_dates_aller


def test_filter_dedup_same_combo_keeps_cheapest():
    # Dates dans la fenêtre figée par la fixture fixed_filter_thresholds.
    cells = [
        make_cell(date(2026, 8, 27), date(2026, 9, 19), "CDG", "LIM", 1500.0),
        make_cell(date(2026, 8, 27), date(2026, 9, 19), "CDG", "LIM", 1200.0),
    ]
    out = filter_and_select_top_n(cells, requete_figee(), top_n=10)
    assert len(out) == 1  # dedup'd by (dep, arr, da, dr)


def test_le_filtre_calendaire_lit_la_requete_et_non_config():
    """Les critères viennent de l'objet, et la cellule est jugée par les
    prédicats partagés plutôt que par six comparaisons recopiées."""
    from datetime import date

    from scrapers.calendar_picker_scraper import (
        CalendarCell, filter_and_select_top_n,
    )
    from search_request import LegSpec
    from tests.test_search_request import requete_aller_retour

    # Le 2027-04-28 est un mercredi et le 2027-05-19, 21 nuits plus tard, en
    # est un aussi (21 = 3x7). La requête doit donc autoriser le mercredi des
    # DEUX côtés, sinon la cellule est écartée pour la mauvaise raison et le
    # test ne prouve plus rien sur le prix.
    requete = requete_aller_retour(
        departure_from=date(2027, 4, 28), departure_to=date(2027, 5, 21),
        min_price=200, max_price=800,
        legs=(LegSpec(origins=("CDG",), destinations=("LIM",),
                      weekdays=("wed",), nights=(21,)),
              LegSpec(origins=("LIM",), destinations=("CDG",),
                      weekdays=("wed",))),
    )
    cellules = [
        CalendarCell(date_aller=date(2027, 4, 28),
                     date_retour=date(2027, 5, 19),
                     dep="CDG", arrival="LIM", prix=676.0),
        CalendarCell(date_aller=date(2027, 4, 28),
                     date_retour=date(2027, 5, 19),
                     dep="CDG", arrival="LIM", prix=900.0),   # hors prix
    ]
    # Rend des 5-uplets `(aller, retour, durée, dep, arrival)`, la forme que
    # `run_google_flights_scraper` consomme — la spec consolide les CRITÈRES,
    # elle ne change pas les formes.
    retenues = filter_and_select_top_n(cellules, requete, top_n=10)
    assert retenues == [
        (date(2027, 4, 28), date(2027, 5, 19), 21, "CDG", "LIM"),
    ]


def test_le_filtre_calendaire_deduplique_en_gardant_le_moins_cher():
    """Garantie préexistante que la consolidation ne doit pas perdre.

    Le 5-uplet rendu ne porte PAS le prix : deux cellules de mêmes dates
    donnent le même uplet, quelle que soit celle qui survit. Asserter
    `len(out) == 1` ne prouve donc rien sur « garde le moins cher ».
    Le choix n'est observable qu'à travers le top-N — d'où ce montage :
    la route a deux combos, et le premier ne gagne que si sa cellule à 900 €
    a bien supplanté son doublon à 1500 €.
    """
    cells = [
        # combo A, en double : 900 PUIS 1500 — l'ordre compte, sinon
        # « garder le dernier » garderait le moins cher par accident et la
        # mutation passerait inaperçue.
        make_cell(date(2026, 8, 27), date(2026, 9, 19), "CDG", "LIM", 900.0),
        make_cell(date(2026, 8, 27), date(2026, 9, 19), "CDG", "LIM", 1500.0),
        # combo B, seul, entre les deux
        make_cell(date(2026, 8, 28), date(2026, 9, 19), "CDG", "LIM", 1200.0),
    ]
    out = filter_and_select_top_n(cells, requete_figee(), top_n=1)
    assert [t[0] for t in out] == [date(2026, 8, 27)]


def test_le_filtre_calendaire_lit_la_requete_et_non_config():
    """Les critères viennent de l'objet, et la cellule est jugée par les
    prédicats partagés plutôt que par six comparaisons recopiées."""
    from datetime import date

    from scrapers.calendar_picker_scraper import (
        CalendarCell, filter_and_select_top_n,
    )
    from search_request import LegSpec
    from tests.test_search_request import requete_aller_retour

    # Le 2027-04-28 est un mercredi et le 2027-05-19, 21 nuits plus tard, en
    # est un aussi (21 = 3x7). La requête doit donc autoriser le mercredi des
    # DEUX côtés, sinon la cellule est écartée pour la mauvaise raison et le
    # test ne prouve plus rien sur le prix.
    requete = requete_aller_retour(
        departure_from=date(2027, 4, 28), departure_to=date(2027, 5, 21),
        min_price=200, max_price=800,
        legs=(LegSpec(origins=("CDG",), destinations=("LIM",),
                      weekdays=("wed",), nights=(21,)),
              LegSpec(origins=("LIM",), destinations=("CDG",),
                      weekdays=("wed",))),
    )
    cellules = [
        CalendarCell(date_aller=date(2027, 4, 28),
                     date_retour=date(2027, 5, 19),
                     dep="CDG", arrival="LIM", prix=676.0),
        CalendarCell(date_aller=date(2027, 4, 28),
                     date_retour=date(2027, 5, 19),
                     dep="CDG", arrival="LIM", prix=900.0),   # hors prix
    ]
    # Rend des 5-uplets `(aller, retour, durée, dep, arrival)`, la forme que
    # `run_google_flights_scraper` consomme — la spec consolide les CRITÈRES,
    # elle ne change pas les formes.
    retenues = filter_and_select_top_n(cellules, requete, top_n=10)
    assert retenues == [
        (date(2027, 4, 28), date(2027, 5, 19), 21, "CDG", "LIM"),
    ]
