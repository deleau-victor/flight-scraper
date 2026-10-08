from datetime import date

import pytest

from scrapers import calendar_picker_scraper
from scrapers.calendar_picker_scraper import CalendarCell, filter_and_select_top_n


@pytest.fixture(autouse=True)
def fixed_filter_thresholds(monkeypatch):
    """Fige les seuils de filtrage lus par `filter_and_select_top_n`, pour
    que ces tests vérifient la *logique* du filtre plutôt que son accord
    avec la fenêtre de voyage réelle de `config.py` (qui bouge à chaque fois
    que le propriétaire planifie un nouveau voyage).

    Piège du projet : `calendar_picker_scraper.py` fait
    `from config import START_DATE, END_DATE, ...` en tête de module. Ces
    noms sont donc figés dans l'espace de noms de `calendar_picker_scraper`
    au moment de l'import — ce ne sont pas des lectures dynamiques de
    `config`. Le pattern habituel `monkeypatch.setattr(config, "START_DATE",
    ...)` n'a donc AUCUN effet ici : il modifierait `config.START_DATE` sans
    jamais toucher `calendar_picker_scraper.START_DATE`, qui est ce que la
    fonction lit réellement. On monkeypatch donc directement les attributs
    du module `calendar_picker_scraper` — vérifié expérimentalement que
    patcher `config.START_DATE` ne change pas `calendar_picker_scraper.
    START_DATE`, alors que patcher ce dernier directement fonctionne.
    """
    monkeypatch.setattr(calendar_picker_scraper, "START_DATE", date(2026, 8, 17))
    monkeypatch.setattr(calendar_picker_scraper, "END_DATE", date(2026, 9, 20))
    monkeypatch.setattr(calendar_picker_scraper, "TRIP_DURATIONS", [21, 22, 23, 24, 25, 26, 27])
    monkeypatch.setattr(calendar_picker_scraper, "ALLOWED_DEPARTURE_WEEKDAYS", [3, 4, 5])
    monkeypatch.setattr(calendar_picker_scraper, "ALLOWED_RETURN_WEEKDAYS", [5, 6, 0])
    monkeypatch.setattr(calendar_picker_scraper, "MIN_PRICE", 200)
    monkeypatch.setattr(calendar_picker_scraper, "MAX_PRICE", 5000)


def make_cell(da, dr, dep, arr, prix):
    return CalendarCell(date_aller=da, date_retour=dr, dep=dep, arrival=arr, prix=prix)


def test_filter_keeps_valid_weekday_and_duration():
    # Seuils figés par la fixture fixed_filter_thresholds (indépendants de
    # config.py) : 2026-08-27 = jeudi (weekday=3 ∈ ALLOWED_DEPARTURE_WEEKDAYS)
    # 2026-09-19 = samedi (weekday=5 ∈ ALLOWED_RETURN_WEEKDAYS)
    # diff = 23 jours ∈ TRIP_DURATIONS
    cells = [make_cell(date(2026, 8, 27), date(2026, 9, 19), "CDG", "LIM", 1000.0)]
    out = filter_and_select_top_n(cells, top_n=10)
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
    assert filter_and_select_top_n(cells, top_n=10) == []


def test_filter_drops_wrong_duration():
    # diff = 10 jours, PAS dans TRIP_DURATIONS. Dates dans la fenêtre figée
    # par la fixture, pour isoler le filtre durée.
    cells = [make_cell(date(2026, 8, 27), date(2026, 9, 6), "CDG", "LIM", 1000.0)]
    assert filter_and_select_top_n(cells, top_n=10) == []


def test_filter_drops_too_cheap_or_too_expensive():
    # MIN_PRICE=200, MAX_PRICE=5000 (figés par la fixture). Dates dans la
    # fenêtre figée, pour isoler le filtre prix.
    cells = [
        make_cell(date(2026, 8, 27), date(2026, 9, 19), "CDG", "LIM", 100.0),    # sous MIN_PRICE
        make_cell(date(2026, 8, 27), date(2026, 9, 19), "CDG", "LIM", 6000.0),   # au-dessus de MAX_PRICE
    ]
    assert filter_and_select_top_n(cells, top_n=10) == []


def test_filter_drops_outside_date_range():
    # START_DATE=2026-08-17, END_DATE=2026-09-20 : valeurs figées par la
    # fixture fixed_filter_thresholds, indépendantes de la fenêtre de voyage
    # réelle de config.py. Ces dates d'aller/retour tombent avant START_DATE.
    cells = [make_cell(date(2026, 6, 25), date(2026, 7, 18), "CDG", "LIM", 1000.0)]
    assert filter_and_select_top_n(cells, top_n=10) == []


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
    out = filter_and_select_top_n(cells, top_n=2)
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
    out = filter_and_select_top_n(cells, top_n=10)
    assert len(out) == 1  # dedup'd by (dep, arr, da, dr)
