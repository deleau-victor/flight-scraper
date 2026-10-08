"""Câblage : les segments arrivent sur l'offre, et le cache les conserve.

Note d'adaptation (brief Task 11, Step 2) : le brief nomme la fonction de
construction d'offre Google `build_offer` et la sérialisation cache
`cache._serialize_flight`. Ni l'un ni l'autre n'existe sous ce nom dans le
dépôt réel — les noms réels sont `flight_to_offer`
(`scrapers/fast_flights_scraper.py`) et `cache._flight_obj_to_dict`
(`cache.py`). Le code suit le nom réel ; ce test aussi.
"""
from datetime import date

from scrapers.fast_flights_scraper import flight_to_offer


class FakeFlight:
    """Objet minimal au contrat de `fast_flights.Flight`, segments compris."""
    def __init__(self, segments=()):
        self.name = "Plus Ultra"
        self.price = "€676"
        self.duration = "12 hr 10 min"
        self.stops = 0
        self.departure = "11:00 AM"
        self.arrival = "4:10 PM"
        self.arrival_time_ahead = ""
        self.is_best = False
        self.layover_codes = []
        self.segments = segments


def test_build_offer_carries_a_nonstop_segment():
    from scrapers.booking_panel import SegmentRef

    flight = FakeFlight(segments=(
        SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                   number="301", date="2027-04-28"),
    ))
    offer = flight_to_offer(
        flight, date(2027, 4, 28), date(2027, 5, 21), 24, "MAD", "LIM", "",
    )
    assert offer.segments == "MAD-LIM-PU-301-20270428"


def test_build_offer_leaves_segments_empty_for_a_connection():
    """Google n'expose que le 1er segment : un MAD→LIM via BOG n'est pas
    épinglable, et l'offre doit le dire par un champ vide."""
    from scrapers.booking_panel import SegmentRef

    flight = FakeFlight(segments=(
        SegmentRef(from_iata="MAD", to_iata="BOG", carrier="AV",
                   number="47", date="2027-04-28"),
    ))
    offer = flight_to_offer(
        flight, date(2027, 4, 28), date(2027, 5, 21), 24, "MAD", "LIM", "",
    )
    assert offer.segments == ""


def test_build_offer_tolerates_a_flight_without_segments():
    """Un objet servi par un cache antérieur à Phase 4 n'a pas l'attribut."""
    flight = FakeFlight()
    del flight.segments
    offer = flight_to_offer(
        flight, date(2027, 4, 28), date(2027, 5, 21), 24, "MAD", "LIM", "",
    )
    assert offer.segments == ""


def test_cached_flight_round_trips_its_segments(tmp_path, monkeypatch):
    """Sans ça, un run servi par le cache perdrait la capacité d'enrichir."""
    import cache
    from scrapers.booking_panel import SegmentRef

    monkeypatch.setattr(cache, "CACHE_DIR", str(tmp_path))
    flight = FakeFlight(segments=(
        SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                   number="301", date="2027-04-28"),
    ))
    serialised = cache._flight_obj_to_dict(flight)
    assert serialised["segments"] == ["MAD-LIM-PU-301-20270428"]

    restored = cache.CachedFlightObj(serialised)
    assert restored.segments[0].number == "301"


def test_cached_flight_without_segments_loads_as_empty():
    """Rétrocompatibilité : les caches antérieurs restent lisibles."""
    import cache

    restored = cache.CachedFlightObj({"name": "Plus Ultra", "price": "€676"})
    assert restored.segments == ()


# ============ câblage de enrich_with_booking_panels dans main.py ============
#
# `main.py` construit le classement final à CINQ endroits (main, main_legacy,
# main_google_only, main_self_transfer_only, main_from_csv), chacun suivant le
# motif `aggregate_and_rank` → `enrich_with_booking_panels` →
# `save_flights_to_csv` → `print_final_report`. La mésaventure déjà vécue sur
# ce dépôt (cf. tests/test_self_transfer_passes.py, section I5, pour
# `resolve_hubs`) est qu'un plan ne patche qu'une partie de ces sites et que
# l'oubli reste invisible faute de test. Même motif de test ici : on patche
# `main.enrich_with_booking_panels` pour prouver qu'il est APPELÉ et que
# c'est bien SON résultat qui atteint `print_final_report`, pas le résultat
# brut de `aggregate_and_rank`. Mutation visée : dropping la ligne
# `final = enrich_with_booking_panels(final)` sur l'un des cinq sites.

def test_main_enriches_the_final_ranking_before_reporting(monkeypatch):
    """Site main() (ligne ~123)."""
    import main

    monkeypatch.setattr(main, "USE_CALENDAR_PHASE", False)
    monkeypatch.setattr(main, "run_google_flights_scraper", lambda *a, **k: [])
    monkeypatch.setattr(main, "run_self_transfer_builder", lambda *a, **k: [])
    monkeypatch.setattr(main, "resolve_hubs", lambda: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: ["raw"])
    monkeypatch.setattr(main, "enrich_with_booking_panels", lambda final: ["enriched"])

    seen = {}
    monkeypatch.setattr(main, "print_final_report", lambda final: seen.setdefault("final", final))

    main.main()

    assert seen["final"] == ["enriched"]


def test_main_legacy_enriches_the_final_ranking_before_reporting(monkeypatch):
    """Site main_legacy() (ligne ~141) — c'est exactement ce type de site que
    l'oubli de l'amendement sur resolve_hubs avait laissé cassé."""
    import main

    monkeypatch.setattr(main, "run_google_flights_scraper", lambda *a, **k: [])
    monkeypatch.setattr(main, "run_self_transfer_builder", lambda *a, **k: [])
    monkeypatch.setattr(main, "resolve_hubs", lambda: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: ["raw"])
    monkeypatch.setattr(main, "enrich_with_booking_panels", lambda final: ["enriched"])

    seen = {}
    monkeypatch.setattr(main, "print_final_report", lambda final: seen.setdefault("final", final))

    main.main_legacy()

    assert seen["final"] == ["enriched"]


def test_main_google_only_enriches_the_final_ranking_before_reporting(monkeypatch):
    """Site main_google_only() (ligne ~200)."""
    import main

    monkeypatch.setattr(main, "USE_CALENDAR_PHASE", False)
    monkeypatch.setattr(main, "run_google_flights_scraper", lambda *a, **k: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "load_flights_from_csv", lambda *a, **k: [])
    monkeypatch.setattr(main, "filter_flights_by_config", lambda flights: flights)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: ["raw"])
    monkeypatch.setattr(main, "enrich_with_booking_panels", lambda final: ["enriched"])

    seen = {}
    monkeypatch.setattr(main, "print_final_report", lambda final: seen.setdefault("final", final))

    main.main_google_only()

    assert seen["final"] == ["enriched"]


def test_main_self_transfer_only_enriches_the_final_ranking_before_reporting(monkeypatch):
    """Site main_self_transfer_only() (ligne ~222)."""
    import main

    monkeypatch.setattr(main, "load_flights_from_csv", lambda *a, **k: ["un résultat"])
    monkeypatch.setattr(main, "filter_flights_by_config", lambda flights: flights)
    monkeypatch.setattr(main, "resolve_hubs", lambda: [])
    monkeypatch.setattr(main, "run_self_transfer_builder", lambda *a, **k: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: ["raw"])
    monkeypatch.setattr(main, "enrich_with_booking_panels", lambda final: ["enriched"])

    seen = {}
    monkeypatch.setattr(main, "print_final_report", lambda final: seen.setdefault("final", final))

    main.main_self_transfer_only()

    assert seen["final"] == ["enriched"]


def test_main_from_csv_enriches_the_final_ranking_before_reporting(monkeypatch):
    """Site main_from_csv() (ligne ~244)."""
    import main

    monkeypatch.setattr(main, "load_flights_from_csv", lambda *a, **k: ["un résultat"])
    monkeypatch.setattr(main, "filter_flights_by_config", lambda flights: flights)
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: ["raw"])
    monkeypatch.setattr(main, "enrich_with_booking_panels", lambda final: ["enriched"])

    seen = {}
    monkeypatch.setattr(main, "print_final_report", lambda final: seen.setdefault("final", final))

    main.main_from_csv()

    assert seen["final"] == ["enriched"]
