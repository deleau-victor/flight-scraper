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
from tests.test_search_request import requete_aller_retour
from scrapers.long_haul import OptionLongCourrier, RetourResolu
from self_transfer_query import LegQuery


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


def test_cached_flight_round_trips_a_connecting_chain():
    """La vraie raison du changement de `cache.py` (fix round 1) : un
    tronçon à PLUSIEURS segments (ex. CDG-YUL-AC-871 + YUL-MIA-AC-98 +
    MIA-LIM-AV-49, mesuré en capture réelle) doit relire comme UN SEUL
    tronçon à 3 segments, dans l'ORDRE du voyage — pas comme 3 tronçons d'un
    segment chacun. `",".join(...)[0]` (l'ancien code) lirait ceci comme 3
    tronçons ; seul `"+".join(...)[0][0]` les recompose en un seul."""
    import cache
    from scrapers.booking_panel import SegmentRef

    flight = FakeFlight(segments=(
        SegmentRef(from_iata="CDG", to_iata="YUL", carrier="AC",
                   number="871", date="2026-11-20"),
        SegmentRef(from_iata="YUL", to_iata="MIA", carrier="AC",
                   number="98", date="2026-11-20"),
        SegmentRef(from_iata="MIA", to_iata="LIM", carrier="AV",
                   number="49", date="2026-11-20"),
    ))
    serialised = cache._flight_obj_to_dict(flight)
    assert serialised["segments"] == [
        "CDG-YUL-AC-871-20261120",
        "YUL-MIA-AC-98-20261120",
        "MIA-LIM-AV-49-20261120",
    ]

    restored = cache.CachedFlightObj(serialised)
    assert len(restored.segments) == 3
    assert [s.number for s in restored.segments] == ["871", "98", "49"]
    assert restored.segments[0].from_iata == "CDG"
    assert restored.segments[-1].to_iata == "LIM"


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

class _Ligne(str):
    """Une offre-sentinelle : comparable à son nom, mais lisible comme une
    offre. Le rapport de fin de run lit désormais l'origine et l'audit de
    chaque ligne du classement, donc une simple chaîne n'y suffit plus."""
    vendeur = ""
    enrichment_stage = ""
    origine_prix = "ota"


def test_main_enriches_the_final_ranking_before_reporting(monkeypatch):
    """Site main() (ligne ~123)."""
    import main

    monkeypatch.setattr(main, "USE_CALENDAR_PHASE", False)
    monkeypatch.setattr(main, "run_google_flights_scraper", lambda *a, **k: [])
    monkeypatch.setattr(main, "run_self_transfer_builder", lambda *a, **k: [])
    monkeypatch.setattr(main, "resolve_hubs", lambda _r: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: [_Ligne("raw")])
    monkeypatch.setattr(main, "enrich_with_booking_panels", lambda final, _r: [_Ligne("enriched")])

    seen = {}
    monkeypatch.setattr(main, "print_final_report", lambda final: seen.setdefault("final", final))

    main.main(requete_aller_retour())

    assert seen["final"] == [_Ligne("enriched")]


def test_main_legacy_enriches_the_final_ranking_before_reporting(monkeypatch):
    """Site main_legacy() (ligne ~141) — c'est exactement ce type de site que
    l'oubli de l'amendement sur resolve_hubs avait laissé cassé."""
    import main

    monkeypatch.setattr(main, "run_google_flights_scraper", lambda *a, **k: [])
    monkeypatch.setattr(main, "run_self_transfer_builder", lambda *a, **k: [])
    monkeypatch.setattr(main, "resolve_hubs", lambda _r: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: [_Ligne("raw")])
    monkeypatch.setattr(main, "enrich_with_booking_panels", lambda final, _r: [_Ligne("enriched")])

    seen = {}
    monkeypatch.setattr(main, "print_final_report", lambda final: seen.setdefault("final", final))

    main.main_legacy(requete_aller_retour())

    assert seen["final"] == [_Ligne("enriched")]


def test_main_google_only_enriches_the_final_ranking_before_reporting(monkeypatch):
    """Site main_google_only() (ligne ~200)."""
    import main

    monkeypatch.setattr(main, "USE_CALENDAR_PHASE", False)
    monkeypatch.setattr(main, "run_google_flights_scraper", lambda *a, **k: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "load_flights_from_csv", lambda *a, **k: [])
    monkeypatch.setattr(main, "filter_offers", lambda flights, _r: flights)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: [_Ligne("raw")])
    monkeypatch.setattr(main, "enrich_with_booking_panels", lambda final, _r: [_Ligne("enriched")])

    seen = {}
    monkeypatch.setattr(main, "print_final_report", lambda final: seen.setdefault("final", final))

    main.main_google_only(requete_aller_retour())

    assert seen["final"] == [_Ligne("enriched")]


def test_main_self_transfer_only_enriches_the_final_ranking_before_reporting(monkeypatch):
    """Site main_self_transfer_only() (ligne ~222)."""
    import main

    monkeypatch.setattr(main, "load_flights_from_csv", lambda *a, **k: ["un résultat"])
    monkeypatch.setattr(main, "filter_offers", lambda flights, _r: flights)
    monkeypatch.setattr(main, "resolve_hubs", lambda _r: [])
    monkeypatch.setattr(main, "run_self_transfer_builder", lambda *a, **k: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: [_Ligne("raw")])
    monkeypatch.setattr(main, "enrich_with_booking_panels", lambda final, _r: [_Ligne("enriched")])

    seen = {}
    monkeypatch.setattr(main, "print_final_report", lambda final: seen.setdefault("final", final))

    main.main_self_transfer_only(requete_aller_retour())

    assert seen["final"] == [_Ligne("enriched")]


def test_main_from_csv_does_not_enrich(monkeypatch, capsys):
    """Site main_from_csv() (ligne ~244) — câblage CORRIGÉ en fix round 1.

    `main_from_csv` recharge les DEUX côtés depuis un CSV : tous les
    `prix_billet` y sont périmés, et toute mesure qui en dérive (le ratio de
    `max_observed_discount`, le garde-fou de `cut_may_have_excluded`, la
    divergence de `price_divergence_warning`) ne mesurerait plus rien de
    réel — ce projet a constaté +12 % de dérive de prix en 2h. Le câblage
    original appelait `enrich_with_booking_panels` ici comme sur les 4 autres
    sites ; c'était le bug du round 1. Le test original
    (`test_main_from_csv_enriches_the_final_ranking_before_reporting`)
    aurait figé ce bug à la prochaine refactorisation — il est donc inversé
    ici plutôt que supprimé.
    """
    import main

    monkeypatch.setattr(main, "load_flights_from_csv", lambda *a, **k: ["un résultat"])
    monkeypatch.setattr(main, "filter_offers", lambda flights, _r: flights)
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: [_Ligne("raw")])

    def must_not_be_called(final):
        raise AssertionError(
            "enrich_with_booking_panels ne doit PAS être appelée par "
            "main_from_csv : les deux côtés viennent du CSV."
        )
    monkeypatch.setattr(main, "enrich_with_booking_panels", must_not_be_called)

    seen = {}
    monkeypatch.setattr(main, "print_final_report", lambda final: seen.setdefault("final", final))

    main.main_from_csv(requete_aller_retour())

    assert seen["final"] == [_Ligne("raw")]
    assert "sans enrichissement" in capsys.readouterr().out


# ============ câblage des segments self-transfer (Step 5) ============

def test_self_transfer_builds_segments_in_travel_order():
    """Les 4 billets doivent apparaître dans l'ordre du voyage — dep→hub,
    hub→arrival, arrival→hub, hub→dep — avec leurs dates et aéroports
    propres. Un billet au mauvais tronçon ou à la mauvaise date épinglerait
    un AUTRE vol que celui réellement combiné.

    Mutation visée : permuter deux tuples de la liste
    `(leg, leg_date, frm, to)` dans `build_offer_from_legs`.
    """
    from scrapers.booking_panel import SegmentRef, parse_segment_refs_field
    from scrapers.self_transfer_builder import combine_offers

    class SegLeg:
        """Même contrat que `_Leg` (test_self_transfer_passes.py), avec
        l'attribut `segments` que le patch de Task 2 ajoute en vrai."""
        def __init__(self, name, price, departure, arrival, seg, duration="2 hr 0 min"):
            self.name = name
            self.price = price
            self.departure = departure
            self.arrival = arrival
            self.duration = duration
            self.stops = 0
            self.segments = (seg,)

    combo = (date(2026, 11, 20), date(2026, 12, 13), 23, "CDG", "LIM")
    legs = {
    LegQuery(date(2026, 11, 20), None, "CDG", "MAD"): [SegLeg(
            "Vueling", "€45", "8:00 AM on Friday, Nov 20", "10:00 AM on Friday, Nov 20",
            SegmentRef(from_iata="CDG", to_iata="MAD", carrier="VY",
                       number="1", date="2026-11-20"),
        )],
        # Le long-courrier est UN aller-retour : un seul billet, deux
        # tronçons, et le prix TOTAL porté par l'aller.
        LegQuery(date(2026, 11, 20), date(2026, 12, 13), "MAD", "LIM"): [
            OptionLongCourrier(
                aller=SegLeg(
                    "Plus Ultra", "€880", "4:00 PM on Friday, Nov 20",
                    "11:00 PM on Friday, Nov 20",
                    SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                               number="2", date="2026-11-20"),
                    duration="12 hr 0 min",
                ),
                retour=RetourResolu(
                    "Plus Ultra", "€0",
                    "1:00 AM on Sunday, Dec 13", "8:00 AM on Sunday, Dec 13",
                    "", (SegmentRef(from_iata="LIM", to_iata="MAD",
                                    carrier="PU", number="3",
                                    date="2026-12-13"),)),
                prix_total=880.0,
            )],
        LegQuery(date(2026, 12, 13), None, "MAD", "CDG"): [SegLeg(
            "Vueling", "€50", "2:00 PM on Sunday, Dec 13", "4:00 PM on Sunday, Dec 13",
            SegmentRef(from_iata="MAD", to_iata="CDG", carrier="VY",
                       number="4", date="2026-12-13"),
        )],
    }

    offers = combine_offers([combo], ["MAD"], legs, requete_aller_retour())
    assert len(offers) == 1

    # `parse_segment_refs_field` rend des billets de TRONÇONS de segments
    # (3 niveaux) : `t[0]` est le premier tronçon du billet `t`, `t[0][0]`
    # son premier segment. Chaque billet self-transfer ici n'a qu'un tronçon
    # à un seul segment.
    tickets = parse_segment_refs_field(offers[0].segments)
    # TROIS billets désormais : le long-courrier en forme un seul, avec
    # ses deux tronçons. L'ordre de voyage reste la garantie défendue ici,
    # donc on l'observe sur les segments APLATIS plutôt que sur le premier
    # de chaque billet.
    assert [len(t) for t in tickets] == [1, 2, 1]
    plats = [seg.number for billet in tickets for tronc in billet
             for seg in tronc]
    assert plats == ["1", "2", "3", "4"]
    # Observés APLATIS : le voyage garde ses quatre tronçons dans l'ordre,
    # c'est leur regroupement en billets qui change.
    tous = [seg for billet in tickets for tronc in billet for seg in tronc]
    assert [(s.from_iata, s.to_iata) for s in tous] == [
        ("CDG", "MAD"), ("MAD", "LIM"), ("LIM", "MAD"), ("MAD", "CDG"),
    ]
    assert [s.date for s in tous] == [
        "2026-11-20", "2026-11-20", "2026-12-13", "2026-12-13",
    ]


# ============ comportement interne de enrich_with_booking_panels ============

def test_enrich_with_booking_panels_short_circuits_when_disabled(monkeypatch):
    """USE_BOOKING_PANEL=False : aucun import réseau, le classement affiché
    repart inchangé. Mutation visée : dropping le `if not
    config.USE_BOOKING_PANEL: return final` — la fonction tenterait alors
    d'enrichir une liste de chaînes et planterait au lieu de rendre `final`
    tel quel.

    On patche `config.USE_BOOKING_PANEL`, PAS `main.USE_BOOKING_PANEL` (Minor
    4) : `main.py` lit désormais cette constante par attribut, et ne la gèle
    plus par `from config import ...` — un `monkeypatch.setattr(main, ...)`
    n'aurait ici plus rien à patcher."""
    import config
    import main

    monkeypatch.setattr(config, "USE_BOOKING_PANEL", False)
    assert main.enrich_with_booking_panels(["untouched"], requete_aller_retour()) == ["untouched"]


def test_enrich_with_booking_panels_reads_its_config_by_attribute(monkeypatch):
    """Minor 4 : `BOOKING_PANEL_TOP_N` et `BOOKING_PANEL_LOCALE` sont lues par
    attribut (`config.XXX`), comme `USE_BOOKING_PANEL` et
    `BAGGAGE_REQUIREMENT` juste au-dessus — pas gelées par un
    `from config import ...` en tête de module, qui rendrait ce monkeypatch
    inopérant et laisserait passer les valeurs par défaut (25, "en-US")."""
    import config
    import main
    from scrapers import booking_enrichment

    seen = {}

    async def fake_enrich_offers_async(offers, *, locale, requirement,
                                       a_afficher=None):
        # `top_n` a disparu : la coupe n'existe plus, et une doublure qui
        # l'exigerait encore réintroduirait la contrainte par le test.
        seen["locale"] = locale
        seen["offres"] = len(offers)
        return [], []

    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)
    monkeypatch.setattr(config, "BOOKING_PANEL_LOCALE", "xx-XX")
    monkeypatch.setattr(
        booking_enrichment, "enrich_offers_async", fake_enrich_offers_async
    )

    main.enrich_with_booking_panels(
        [_offre_min(500.0)], requete_aller_retour())

    assert seen["locale"] == "xx-XX"


def test_enrich_with_booking_panels_marks_exception_warnings_distinctly(
    monkeypatch, capsys,
):
    """Revue de Task 10 : un `*:exception:` (vrai bug de code attrapé par les
    deux couches de garde de l'enrichissement) ne doit pas se perdre dans le
    même seau que les avertissements de routine (baggage-unknown,
    price-implausible, …). Mutation visée : un marqueur identique pour les
    deux catégories."""
    import config
    import main
    from scrapers import booking_enrichment

    async def fake_enrich_offers_async(offers, **kwargs):
        return [], [
            "offer:exception:RuntimeError MAD→LIM 2027-04-28",
            "baggage-unknown MAD→LIM 2027-04-28 : franchise non reconnue",
        ]

    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)
    monkeypatch.setattr(
        booking_enrichment, "enrich_offers_async", fake_enrich_offers_async
    )

    main.enrich_with_booking_panels(
        [_offre_min(500.0)], requete_aller_retour())

    out = capsys.readouterr().out
    assert "❌ offer:exception:RuntimeError" in out
    assert "⚠️  baggage-unknown" in out
    # Le marqueur d'exception ne doit jamais précéder un avertissement ordinaire.
    assert "❌ baggage-unknown" not in out
    assert "⚠️  offer:exception" not in out


def test_enrich_with_booking_panels_survives_a_validation_error(monkeypatch, capsys):
    """I2 — `_validate_before_spending_network` (appelée par
    `enrich_offers_async` avant le premier fetch) peut lever un `ValueError`
    diagnostique. Ce point d'appel arrive APRÈS Phase 1/2 et le self-transfer
    dans `main()` : des heures de scraping sont déjà payées, et rien ne
    rattrapait ce `ValueError` avant I2 — il remontait par `asyncio.run`
    jusqu'à `main()`, qui mourait avant d'écrire FINAL_RANKING_CSV ni
    d'appeler `print_final_report`, en contradiction avec la docstring de
    `enrich_with_booking_panels` (« mieux vaut un classement sur les prix
    affichés qu'un tableau vide »).

    Mutation visée : retirer le `try/except ValueError` — le test planterait
    alors avec le ValueError au lieu de récupérer `final` inchangé.
    """
    import config
    import main
    from scrapers import booking_enrichment

    async def fake_enrich_offers_async(offers, **kwargs):
        raise ValueError(
            "BOOKING_PANEL_LOCALE inconnu : 'fr-FR' (attendu 'en-US')"
        )

    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)
    monkeypatch.setattr(
        booking_enrichment, "enrich_offers_async", fake_enrich_offers_async
    )

    final = [_offre_min(500.0)]
    result = main.enrich_with_booking_panels(final, requete_aller_retour())

    assert result == final
    assert "BOOKING_PANEL_LOCALE inconnu" in capsys.readouterr().out


# ============ les faits sur l'offre et dans le cache (tâche 5) ============

def _a_fact():
    from scrapers.booking_panel import SegmentFacts

    return SegmentFacts(dep_time=(11, 0), arr_time=(16, 10),
                        aircraft="Boeing 787 9", co2_grams=1000)


def test_build_offer_populates_segments_facts():
    """Sans cette ligne, le champ, les sérialiseurs et le cache existent et
    la colonne reste vide à tout jamais."""
    from scrapers.booking_panel import parse_segment_facts_field

    flight = FakeFlight()
    flight.segment_facts = {"MAD-LIM-PU-301-20270428": _a_fact()}
    offer = flight_to_offer(
        flight, date(2027, 4, 28), date(2027, 5, 21), 24, "MAD", "LIM", "",
    )
    assert parse_segment_facts_field(offer.segments_facts) == flight.segment_facts


def test_build_offer_tolerates_a_flight_without_facts():
    flight = FakeFlight()
    offer = flight_to_offer(
        flight, date(2027, 4, 28), date(2027, 5, 21), 24, "MAD", "LIM", "",
    )
    assert offer.segments_facts == ""


def test_self_transfer_merges_the_facts_of_its_four_legs():
    from scrapers.booking_panel import SegmentFacts, parse_segment_facts_field
    from scrapers.self_transfer_builder import combine_offers

    class Leg:
        def __init__(self, price, dep, arr, key, duration="2 hr 0 min"):
            self.name = "X"
            self.price = price
            self.departure = dep
            self.arrival = arr
            self.duration = duration
            self.stops = 0
            self.segments = ()
            self.segment_facts = {key: SegmentFacts(aircraft=key)}

    combo = (date(2026, 11, 20), date(2026, 12, 13), 23, "CDG", "LIM")
    legs = {
    LegQuery(date(2026, 11, 20), None, "CDG", "MAD"): [Leg(
            "€45", "8:00 AM on Friday, Nov 20", "10:00 AM on Friday, Nov 20", "A")],
        LegQuery(date(2026, 11, 20), date(2026, 12, 13), "MAD", "LIM"): [
            OptionLongCourrier(
                aller=Leg("€880", "4:00 PM on Friday, Nov 20",
                          "11:00 PM on Friday, Nov 20", "B", "12 hr 0 min"),
                retour=Leg("€0", "1:00 AM on Sunday, Dec 13",
                           "8:00 AM on Sunday, Dec 13", "C", "12 hr 0 min"),
                prix_total=880.0,
            )],
        LegQuery(date(2026, 12, 13), None, "MAD", "CDG"): [Leg(
            "€50", "2:00 PM on Sunday, Dec 13", "4:00 PM on Sunday, Dec 13", "D")],
    }
    (offer,) = combine_offers([combo], ["MAD"], legs, requete_aller_retour())
    merged = parse_segment_facts_field(offer.segments_facts)
    assert sorted(merged) == ["A", "B", "C", "D"]


def test_cached_flight_round_trips_its_facts():
    """Un run à 3 cache / 0 réseau ne doit pas perdre les faits."""
    import cache

    flight = FakeFlight()
    flight.segment_facts = {"MAD-LIM-PU-301-20270428": _a_fact()}
    serialised = cache._flight_obj_to_dict(flight)
    restored = cache.CachedFlightObj(serialised)
    assert restored.segment_facts == flight.segment_facts


def test_cached_flight_without_facts_loads_as_empty():
    """Entrée de cache écrite avant ce plan : aucun fait, ce qui est exact."""
    import cache

    restored = cache.CachedFlightObj({"name": "Plus Ultra", "price": "€676"})
    assert restored.segment_facts == {}


def test_an_older_csv_without_the_facts_column_still_loads(tmp_path):
    """L'utilisateur a des CSV écrits avant ce plan, et `main_from_csv` les
    relit. Une colonne absente doit valoir « aucun fait », pas KeyError —
    sinon ce plan casse des données existantes pour un champ décoratif.

    Ce qui l'évite est la valeur par défaut du dataclass `FlightOffer` :
    `load_flights_from_csv` ne lit plus la colonne, `FlightOffer(**row)` pose
    « aucun fait » toute seule."""
    import csv

    from models import FlightOffer, load_flights_from_csv, save_flights_to_csv

    path = tmp_path / "ancien.csv"
    offer = FlightOffer(
        source="GF", depart_date="2027-04-28", depart_jour="mer",
        retour_date="2027-05-21", retour_jour="ven", nuits=23,
        from_airport="CDG", to_airport="LIM", prix_billet=898.0,
        prix_str="898 €", compagnies="Avianca", escale="BOG", duree_min=1130,
        duree_fmt="18h50", nb_escales=1,
    )
    save_flights_to_csv([offer], str(path))

    # On retire la colonne, comme le ferait un CSV antérieur
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    for row in rows:
        row.pop("segments_facts", None)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    (reloaded,) = load_flights_from_csv(str(path))
    assert reloaded.segments_facts == ""


def test_populated_segments_facts_survive_the_csv(tmp_path):
    """Le cas peuplé : virgules, guillemets et « - » dans le JSON ne doivent
    rien perdre à l'aller-retour CSV."""
    from models import FlightOffer, load_flights_from_csv, save_flights_to_csv
    from scrapers.booking_panel import (
        SegmentFacts, format_segment_facts, parse_segment_facts_field,
    )

    facts = {"CDG-BCN-VY-8061-20270428": SegmentFacts(
        aircraft='Boeing 737MAX 8, "winglets" - test', dep_time=(10, 10),
        carrier_name="Vueling", co2_grams=82958,
    )}
    offer = FlightOffer(
        source="GF", depart_date="2027-04-28", depart_jour="mer",
        retour_date="2027-05-21", retour_jour="ven", nuits=23,
        from_airport="CDG", to_airport="LIM", prix_billet=898.0,
        prix_str="898 €", compagnies="Avianca", escale="BOG", duree_min=1130,
        duree_fmt="18h50", nb_escales=1,
        segments_facts=format_segment_facts(facts),
    )
    path = tmp_path / "plein.csv"
    save_flights_to_csv([offer], str(path))
    (reloaded,) = load_flights_from_csv(str(path))
    assert reloaded.segments_facts == offer.segments_facts
    assert parse_segment_facts_field(reloaded.segments_facts) == facts


# ─── le retour épinglé, et un lien par offre ───

def _link_offer(**overrides):
    from models import FlightOffer

    base = dict(
        source="GF", depart_date="2027-04-28", depart_jour="mer",
        retour_date="2027-05-21", retour_jour="ven", nuits=23,
        from_airport="CDG", to_airport="LIM", prix_billet=898.0,
        prix_str="898 €", compagnies="Avianca", escale="BOG", duree_min=1130,
        duree_fmt="18h50", nb_escales=1,
    )
    base.update(overrides)
    return FlightOffer(**base)


def test_a_pinned_return_reaches_the_booking_page():
    """Aller ET retour épinglés : le lien doit mener à la RÉSERVATION, pas à
    une page de résultats où l'utilisateur doit rechoisir son retour."""
    from scrapers.booking_panel import offer_booking_url

    offer = _link_offer(
        segments="CDG-BOG-AV-55-20270428+BOG-LIM-AV-51-20270428",
        segments_retour="LIM-BOG-AV-52-20270521+BOG-CDG-AV-54-20270521",
    )
    url = offer_booking_url(offer, locale="en-US")
    assert "/travel/flights/booking" in url


def test_an_outbound_only_offer_reaches_the_results_page():
    """Sans retour épinglé, on ne PEUT pas pointer la réservation : le lien
    mène aux résultats avec l'aller épinglé, ce qui est exactement l'état de
    connaissance qu'on a. Mentir sur la destination du bouton serait pire
    que de l'annoncer pour ce qu'il est."""
    from scrapers.booking_panel import offer_booking_url

    offer = _link_offer(
        segments="CDG-BOG-AV-55-20270428+BOG-LIM-AV-51-20270428",
    )
    url = offer_booking_url(offer, locale="en-US")
    assert "/travel/flights/search" in url
    assert "/booking" not in url


def test_a_pinned_return_changes_the_link_it_is_encoded_in():
    """Le lien de réservation doit PORTER le retour : sans cela, un lien
    construit en ignorant `segments_retour` mais forcé sur /booking passerait
    le test d'endpoint ci-dessus."""
    from scrapers.booking_panel import offer_booking_url

    outbound = "CDG-BOG-AV-55-20270428+BOG-LIM-AV-51-20270428"
    with_return = offer_booking_url(_link_offer(
        segments=outbound,
        segments_retour="LIM-BOG-AV-52-20270521+BOG-CDG-AV-54-20270521",
    ), locale="en-US")
    other_return = offer_booking_url(_link_offer(
        segments=outbound,
        segments_retour="LIM-BOG-AV-62-20270521+BOG-CDG-AV-64-20270521",
    ), locale="en-US")
    assert with_return != other_return


def test_a_partially_known_return_falls_back_to_the_results_page():
    """Un retour LIM→BOG seul ne couvre pas LIM→CDG : `is_pinnable` le
    refuse, et l'épingler pointerait un AUTRE itinéraire que celui classé."""
    from scrapers.booking_panel import offer_booking_url

    url = offer_booking_url(_link_offer(
        segments="CDG-BOG-AV-55-20270428+BOG-LIM-AV-51-20270428",
        segments_retour="LIM-BOG-AV-52-20270521",
    ), locale="en-US")
    assert "/travel/flights/search" in url


def test_a_self_transfer_offer_gets_one_link_per_ticket():
    """Quatre billets, quatre réservations : la maquette le dit déjà
    (« répétez pour chaque billet »). Un lien unique prétendrait qu'un seul
    achat suffit."""
    from scrapers.booking_panel import offer_booking_urls

    offer = _link_offer(
        source="ST", prix_billet=740.0, prix_str="740 €",
        compagnies="Vueling + Plus Ultra", escale="MAD", duree_min=1400,
        duree_fmt="23h20", self_transfer=True,
        segments=(
            "CDG-MAD-VY-8001-20270428 | MAD-LIM-PU-301-20270428 | "
            "LIM-MAD-PU-302-20270521 | MAD-CDG-VY-8004-20270521"
        ),
    )
    urls = offer_booking_urls(offer, locale="en-US")
    assert len(urls) == 4
    assert all("/travel/flights/booking" in u for u in urls)
    assert len(set(urls)) == 4


def test_an_unpinnable_offer_gets_no_link_at_all():
    """`segments` vide : construire un tfs sans segment produirait un lien
    vers une recherche vide — un bouton qui mène nulle part en prétendant le
    contraire. `""` est la réponse honnête, et l'interface n'affiche alors
    aucun bouton."""
    from scrapers.booking_panel import offer_booking_url, offer_booking_urls

    offer = _link_offer()
    assert offer_booking_urls(offer, locale="en-US") == ()
    assert offer_booking_url(offer, locale="en-US") == ""


def test_a_partially_known_connection_gets_no_link():
    """Un tronçon CDG→LIM dont on n'a que `CDG-AMS` ne couvre pas le
    voyage : `is_pinnable` le refuse, donc pas de lien. C'est la même garde
    qui empêche d'enrichir au prix d'un autre itinéraire."""
    from scrapers.booking_panel import offer_booking_urls

    offer = _link_offer(
        compagnies="KLM", escale="AMS",
        segments="CDG-AMS-AF-1340-20270428",
    )
    assert offer_booking_urls(offer, locale="en-US") == ()


def test_segments_retour_survives_the_csv(tmp_path):
    from models import load_flights_from_csv, save_flights_to_csv

    offer = _link_offer(
        segments="CDG-BOG-AV-55-20270428+BOG-LIM-AV-51-20270428",
        segments_retour="LIM-BOG-AV-52-20270521+BOG-CDG-AV-54-20270521",
    )
    path = tmp_path / "retour.csv"
    save_flights_to_csv([offer], str(path))
    (reloaded,) = load_flights_from_csv(str(path))
    assert reloaded.segments_retour == offer.segments_retour != ""


def test_a_self_transfer_chain_that_does_not_reach_the_destination_gets_no_link():
    """Chaque billet est épinglable isolément, mais la chaîne s'arrête à MAD :
    quatre liens décriraient un voyage qui n'est pas celui classé."""
    from scrapers.booking_panel import offer_booking_urls

    offer = _link_offer(
        source="ST", self_transfer=True,
        segments="CDG-MAD-VY-8001-20270428 | LIM-MAD-PU-302-20270521",
    )
    assert offer_booking_urls(offer, locale="en-US") == ()


def test_a_closed_self_transfer_chain_that_skips_the_destination_gets_no_link():
    """CDG→MAD→CDG est contiguë et fermée sur CDG, mais ne visite jamais LIM :
    deux liens vers un aller-retour Paris–Madrid sur une offre Paris–Lima."""
    from scrapers.booking_panel import offer_booking_urls

    offer = _link_offer(
        source="ST", self_transfer=True,
        segments="CDG-MAD-VY-8001-20270428 | MAD-CDG-VY-8004-20270521",
    )
    assert offer_booking_urls(offer, locale="en-US") == ()


def test_le_score_ne_depend_plus_de_l_aeroport():
    """`dep_airport` et `arrival_airport` ne servaient QU'aux deux
    recherches de coût d'acheminement. Les retirer rend les deux arguments
    morts, et la fonction devient un pur coût généralisé du vol."""
    import inspect

    from utils import calculate_score

    params = inspect.signature(calculate_score).parameters
    assert "dep_airport" not in params
    assert "arrival_airport" not in params
    assert calculate_score(500.0, 600, 0) == calculate_score(500.0, 600, 0)


def test_les_arguments_restants_sont_en_mots_cles_obligatoires():
    """Pour qu'aucun appel existant ne continue de tourner en silence avec
    un argument positionnel décalé."""
    import inspect

    from utils import calculate_score

    params = inspect.signature(calculate_score).parameters
    for nom in ("self_transfer", "baggage_penalty"):
        assert params[nom].kind is inspect.Parameter.KEYWORD_ONLY, nom


# ====== comptage de enrich_with_booking_panels (chemin non couvert) ======
# Le run du 2026-10-17 a montré que ce compteur est le SEUL endroit où
# l'utilisateur apprend combien de panneaux ont été lus. Depuis que les
# offres hors coupe et non enrichies sont rendues, `len(enriched)` n'est
# plus ce nombre : c'est le total du classement. Non corrigé, l'affichage
# annoncerait « 55/25 offres enrichies » et le message « aucun panneau
# lisible » deviendrait inatteignable.

def _offre_min(prix, vendeur=""):
    from models import FlightOffer
    return FlightOffer(
        source="google_flights", depart_date="2027-04-28", depart_jour="Wed",
        retour_date="2027-05-21", retour_jour="Fri", nuits=23,
        from_airport="MAD", to_airport="LIM", prix_billet=prix,
        prix_str=f"{prix:.0f} €", compagnies="Avianca", escale="BOG",
        duree_min=915, duree_fmt="15h15", nb_escales=1,
        prix_reservable=prix, vendeur=vendeur, score=prix,
    )


def test_le_compteur_annonce_les_panneaux_lus_et_non_la_taille_du_classement(
        monkeypatch, capsys):
    """« N offres enrichies » doit compter les VENDEURS, pas les lignes."""
    import config
    import main as m

    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)
    rendues = [_offre_min(500.0, "eDreams"), _offre_min(600.0),
               _offre_min(700.0)]

    async def faux(*a, **k):
        return rendues, []
    monkeypatch.setattr(
        "scrapers.booking_enrichment.enrich_offers_async", faux)

    out = m.enrich_with_booking_panels(rendues, type("R", (), {"baggage": "checked"})())
    assert len(out) == 3                     # le classement complet ressort
    texte = capsys.readouterr().out
    # UN seul vendeur a été lu : le compteur doit dire 1, pas 3.
    assert "💳 1/" in texte, texte


def test_aucun_panneau_lu_reste_signale(monkeypatch, capsys):
    """Le message d'alerte ne doit pas devenir inatteignable.

    Avant le réattachement du reste, `if not enriched` l'attrapait : une
    liste vide signifiait « aucun panneau ». Maintenant la liste n'est
    jamais vide, donc la condition doit porter sur les vendeurs — sans
    quoi un run à zéro panneau lu se présente comme un succès.
    """
    import config
    import main as m

    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)
    rendues = [_offre_min(600.0), _offre_min(700.0)]   # aucun vendeur

    async def faux(*a, **k):
        return rendues, []
    monkeypatch.setattr(
        "scrapers.booking_enrichment.enrich_offers_async", faux)

    m.enrich_with_booking_panels(rendues, type("R", (), {"baggage": "checked"})())
    texte = capsys.readouterr().out
    assert "Aucun panneau de réservation lisible" in texte, texte


def test_le_taux_de_panneaux_appauvris_est_rapporte_en_fin_de_passe(
        monkeypatch, capsys):
    """Le compte ne sert à rien s'il reste dans le module.

    C'est le TAUX qui est interprétable : « 3 panneaux appauvris sur 25 »
    se lit immédiatement comme de la variance, là où « 1 occurrence » se
    lisait comme une panne et a coûté au propriétaire une repréparation de
    profil inutile.
    """
    import config
    import main as m
    from scrapers import booking_panel as bp

    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)
    monkeypatch.setattr(bp, "_session_inoperante_count", 3)

    rendues = [_offre_min(500.0, "eDreams"), _offre_min(600.0, "Trip.com"),
               _offre_min(700.0)]

    async def faux(*a, **k):
        return rendues, []
    monkeypatch.setattr(
        "scrapers.booking_enrichment.enrich_offers_async", faux)

    m.enrich_with_booking_panels(rendues, type("R", (), {"baggage": "checked"})())
    texte = capsys.readouterr().out
    assert "3" in texte and "appauvri" in texte, texte


def test_aucun_panneau_appauvri_ne_produit_aucune_ligne(monkeypatch, capsys):
    """Un compteur à zéro ne doit pas occuper une ligne : le silence est
    l'information, et une ligne « 0 appauvri » à chaque run rejoindrait le
    bruit qu'on vient de retirer."""
    import config
    import main as m
    from scrapers import booking_panel as bp

    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)
    monkeypatch.setattr(bp, "_session_inoperante_count", 0)

    rendues = [_offre_min(500.0, "eDreams"), _offre_min(600.0)]

    async def faux(*a, **k):
        return rendues, []
    monkeypatch.setattr(
        "scrapers.booking_enrichment.enrich_offers_async", faux)

    m.enrich_with_booking_panels(rendues, type("R", (), {"baggage": "checked"})())
    assert "appauvri" not in capsys.readouterr().out


# ============ le plancher d'enrichissement, rapporté par cause ============

def _passe_enrichissement(monkeypatch, rendues):
    """Lance `enrich_with_booking_panels` avec un enrichissement factice."""
    import config
    import main as m

    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)

    async def faux(*a, **k):
        return rendues, []
    monkeypatch.setattr(
        "scrapers.booking_enrichment.enrich_offers_async", faux)
    m.enrich_with_booking_panels(
        rendues, type("R", (), {"baggage": "checked"})())


def test_le_plancher_est_rapporte_par_cause(monkeypatch, capsys):
    """« 12 sur 73 » ne dit pas quoi corriger ; « 6 chaînes absentes, 8
    reprises appauvri, 4 reprises timeout » le dit.

    Le critère d'acceptation l'exige : une offre perdue en silence est un
    échec, même si le taux global est bon.
    """
    import fast_flights_patch as ffp
    from scrapers import booking_panel as bp

    monkeypatch.setattr(ffp, "_chaines_sans_appariement",
                        {"absente": 6, "ambigue": 2})
    monkeypatch.setattr(bp, "_reprises", {"appauvri": 8, "timeout": 4})

    _passe_enrichissement(monkeypatch, [_offre_min(500.0, "eDreams"),
                                        _offre_min(600.0)])
    texte = capsys.readouterr().out

    assert "6" in texte and "absente" in texte, texte
    assert "2" in texte and "ambigue" in texte, texte
    assert "8" in texte and "appauvri" in texte, texte
    assert "4" in texte and "timeout" in texte, texte


def test_un_plancher_nul_ne_produit_aucune_ligne(monkeypatch, capsys):
    """Le silence est l'information : une ligne « 0 partout » à chaque run
    rejoindrait le bruit qu'on a retiré."""
    import fast_flights_patch as ffp
    from scrapers import booking_panel as bp

    monkeypatch.setattr(ffp, "_chaines_sans_appariement", {})
    monkeypatch.setattr(bp, "_reprises", {})
    monkeypatch.setattr(bp, "_session_inoperante_count", 0)

    _passe_enrichissement(monkeypatch, [_offre_min(500.0, "eDreams")])
    texte = capsys.readouterr().out
    assert "plancher" not in texte, texte


def test_le_denominateur_est_le_classement_entier(monkeypatch, capsys):
    """Depuis que la coupe a disparu, « N/M » compare les panneaux LUS au
    classement entier — pas à une coupe qui n'existe plus."""
    import fast_flights_patch as ffp
    from scrapers import booking_panel as bp

    monkeypatch.setattr(ffp, "_chaines_sans_appariement", {})
    monkeypatch.setattr(bp, "_reprises", {})

    rendues = [_offre_min(500.0, "eDreams")] + [_offre_min(600.0 + i)
                                                for i in range(4)]
    _passe_enrichissement(monkeypatch, rendues)
    assert "💳 1/5" in capsys.readouterr().out


def test_le_plancher_affiche_la_part_et_non_le_seul_compte(monkeypatch, capsys):
    """« 3 308 ambiguës » alarme ; « 3 308 sur 11 420 (29 %) » informe.

    Mesuré au run du 2026-10-18 : le plancher annonçait 780 absentes et
    3 308 ambiguës pendant que 97 % des offres étaient enrichies. Les
    deux sont vrais — le compteur dénombre des lignes de vol analysées,
    pas des offres — mais le lecteur ne pouvait pas le savoir.
    """
    import fast_flights_patch as ffp
    from scrapers import booking_panel as bp

    monkeypatch.setattr(ffp, "_chaines_sans_appariement",
                        {"absente": 780, "ambigue": 3308})
    monkeypatch.setattr(ffp, "_chaines_examinees", 11420)
    monkeypatch.setattr(bp, "_reprises", {})

    _passe_enrichissement(monkeypatch, [_offre_min(500.0, "eDreams")])
    texte = capsys.readouterr().out

    assert "11420" in texte or "11 420" in texte, (
        f"le dénominateur doit figurer : {texte}")
    assert "%" in texte, "une part se lit mieux qu'un rapport brut"


def test_un_numerateur_sans_denominateur_ne_fait_pas_tomber_le_rapport(
        monkeypatch, capsys):
    """Le rapport ne doit JAMAIS faire tomber un run déjà terminé.

    Aujourd'hui le dénominateur s'incrémente dans la même branche que
    les échecs, donc un numérateur non nul implique un dénominateur non
    nul. Mais le rapport s'exécute APRÈS tout le travail coûteux du run :
    une ZeroDivisionError y jetterait des heures de réseau pour une
    ligne d'affichage. Le garde-fou protège contre un découplage futur
    de ces deux compteurs, pas contre l'état actuel.
    """
    import fast_flights_patch as ffp
    from scrapers import booking_panel as bp

    monkeypatch.setattr(ffp, "_chaines_sans_appariement", {"absente": 7})
    monkeypatch.setattr(ffp, "_chaines_examinees", 0)
    monkeypatch.setattr(bp, "_reprises", {})

    _passe_enrichissement(monkeypatch, [_offre_min(500.0, "eDreams")])
    texte = capsys.readouterr().out
    assert "7 chaîne(s) absente" in texte
    assert "%" not in texte, "sans dénominateur, pas de part inventée"
