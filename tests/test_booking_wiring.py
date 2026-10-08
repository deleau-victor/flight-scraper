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
