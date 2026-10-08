"""Logique de décision de Phase 0 : écart, classement, cache."""

from scrapers.hub_discovery import compute_gap, normalize_carrier
from scrapers.wiki_network import DirectRoute


def _route(carrier, gateway, seasonal=False):
    return DirectRoute(carrier=carrier, gateway=gateway, seasonal=seasonal)


def test_normalize_carrier_strips_common_suffixes():
    assert normalize_carrier("Plus Ultra Líneas Aéreas") == normalize_carrier(
        "Plus Ultra"
    )
    assert normalize_carrier("Delta Air Lines") == normalize_carrier("Delta")
    assert normalize_carrier("  LEVEL  ") == normalize_carrier("Level")


def test_normalize_carrier_does_not_conflate_distinct_carriers():
    """Un faux positif ferait disparaître une compagnie de l'écart, donc
    perdrait silencieusement un hub. Pas de fuzzy matching."""
    assert normalize_carrier("Air Europa") != normalize_carrier("Air France")
    assert normalize_carrier("LATAM") != normalize_carrier("Level")


def test_compute_gap_drops_already_seen_carriers():
    network = [
        _route("Air France", "CDG"),
        _route("KLM", "AMS"),
        _route("Plus Ultra Líneas Aéreas", "MAD"),
        _route("Level", "BCN"),
    ]
    seen = {"Air France", "KLM"}
    gap = compute_gap(network, seen)
    assert {r.gateway for r in gap} == {"MAD", "BCN"}


def test_compute_gap_tolerates_name_variants():
    """'Plus Ultra' vu dans nos résultats doit neutraliser
    'Plus Ultra Líneas Aéreas' du réseau."""
    network = [_route("Plus Ultra Líneas Aéreas", "MAD"), _route("Level", "BCN")]
    gap = compute_gap(network, {"Plus Ultra"})
    assert {r.gateway for r in gap} == {"BCN"}


def test_compute_gap_first_run_returns_whole_network():
    """Au premier run le CSV est absent, seen est vide : on teste tout.
    Comportement sûr — on n'élimine rien par ignorance."""
    network = [_route("Air France", "CDG"), _route("Level", "BCN")]
    assert len(compute_gap(network, set())) == 2


from scrapers.hub_discovery import prune_domestic_gateways


def test_prune_domestic_gateways_drops_same_country():
    """Les passerelles du pays de la destination sont écartées : un aéroport
    péruvien n'est pas un hub self-transfer vers le Pérou.

    CUZ porte deux compagnies de l'écart (deux `DirectRoute`) mais ne doit
    compter que pour une passerelle écartée : le compte porte sur les
    passerelles distinctes, pas sur les liaisons, sinon il ne serait plus
    comparable au nombre de passerelles affiché ailleurs. Avec un compte par
    liaison (bug corrigé), ce test verrait `pruned == 3`.
    """
    gap = [
        DirectRoute(carrier="A", gateway="MAD", seasonal=False, country="Q29"),
        DirectRoute(carrier="B", gateway="CUZ", seasonal=False, country="Q419"),
        DirectRoute(carrier="C", gateway="CUZ", seasonal=False, country="Q419"),
        DirectRoute(carrier="D", gateway="AQP", seasonal=False, country="Q419"),
    ]
    kept, pruned = prune_domestic_gateways(gap, {"Q419"})
    assert [r.gateway for r in kept] == ["MAD"]
    assert pruned == 2


def test_prune_domestic_gateways_without_country_prunes_nothing():
    """P17 absent → on préfère sonder pour rien que d'écarter à tort."""
    gap = [DirectRoute(carrier="A", gateway="MAD", seasonal=False, country="")]
    kept, pruned = prune_domestic_gateways(gap, set())
    assert kept == gap
    assert pruned == 0


def test_prune_domestic_gateways_several_destination_countries():
    """Plusieurs destinations peuvent être dans des pays différents ; une
    passerelle n'est écartée que si elle est dans l'un d'eux.

    GRU porte deux compagnies de l'écart mais ne doit compter que pour une
    passerelle écartée (compte par passerelle, pas par liaison — cf.
    `test_prune_domestic_gateways_drops_same_country`).
    """
    gap = [
        DirectRoute(carrier="A", gateway="MAD", seasonal=False, country="Q29"),
        DirectRoute(carrier="B", gateway="CUZ", seasonal=False, country="Q419"),
        DirectRoute(carrier="C", gateway="GRU", seasonal=False, country="Q155"),
        DirectRoute(carrier="D", gateway="GRU", seasonal=False, country="Q155"),
    ]
    kept, pruned = prune_domestic_gateways(gap, {"Q419", "Q155"})
    assert [r.gateway for r in kept] == ["MAD"]
    assert pruned == 2


def test_seen_carriers_from_csv_reads_carriers_column(tmp_path):
    from scrapers.hub_discovery import seen_carriers_from_csv

    csv = tmp_path / "google_flights.csv"
    csv.write_text(
        "source,compagnies\n"
        "google_flights,\"Air France, KLM\"\n"
        "google_flights,Air Europa\n"
        "google_flights,\"Delta + LATAM\"\n",
        encoding="utf-8",
    )
    assert seen_carriers_from_csv(str(csv)) == {
        "Air France", "KLM", "Air Europa", "Delta", "LATAM",
    }


def test_seen_carriers_from_csv_missing_returns_empty_set(tmp_path):
    from scrapers.hub_discovery import seen_carriers_from_csv

    assert seen_carriers_from_csv(str(tmp_path / "inexistant.csv")) == set()


def test_seen_carriers_from_csv_bad_encoding_warns_and_returns_empty_set(
    tmp_path, capsys,
):
    """Un CSV non UTF-8 (ex. ré-enregistré depuis Excel) n'est pas un fichier
    absent : il doit se degrader de façon visible, pas planter ni se taire."""
    from scrapers.hub_discovery import seen_carriers_from_csv

    csv_path = tmp_path / "google_flights.csv"
    csv_path.write_bytes(
        "source,compagnies\ngoogle_flights,Plus Ultra Líneas Aéreas\n".encode(
            "latin-1"
        )
    )

    assert seen_carriers_from_csv(str(csv_path)) == set()
    assert "⚠️" in capsys.readouterr().out


from scrapers.hub_discovery import HubCandidate, rank_candidates


def test_rank_candidates_drops_expensive_leg1():
    gap = [_route("Plus Ultra", "MAD"), _route("Sky Airline", "MIA")]
    ranking = rank_candidates(
        gap,
        layover_counts={},
        leg1_prices={"MAD": (60.0, "ORY"), "MIA": (480.0, "CDG")},
        max_leg1_price=150,
        max_hubs=6,
    )
    assert [c.gateway for c in ranking] == ["MAD"]


def test_rank_candidates_drops_gateways_without_leg1_price():
    """Pas de sonde réussie = passerelle inatteignable, on n'invente pas."""
    gap = [_route("Plus Ultra", "MAD")]
    assert rank_candidates(
        gap, layover_counts={}, leg1_prices={},
        max_leg1_price=150, max_hubs=6,
    ) == []


def test_rank_candidates_orders_by_observed_layovers_then_price():
    # Ordre d'insertion délibérément différent de l'ordre attendu (LIS, BCN,
    # MAD au lieu de MAD, BCN, LIS) : si l'insertion et le résultat correct
    # coïncidaient, un bug « pas de tri, ordre d'insertion rendu tel quel »
    # passerait le test sans être détecté.
    gap = [
        _route("C", "LIS"), _route("B", "BCN"), _route("A", "MAD"),
    ]
    ranking = rank_candidates(
        gap,
        layover_counts={"MAD": 12, "BCN": 0, "LIS": 0},
        leg1_prices={"MAD": (80.0, "ORY"), "BCN": (40.0, "CDG"),
                     "LIS": (90.0, "ORY")},
        max_leg1_price=150, max_hubs=6,
    )
    # MAD d'abord (12 escales observées), puis BCN et LIS à égalité sur les
    # escales, départagés par le prix du leg-1
    assert [c.gateway for c in ranking] == ["MAD", "BCN", "LIS"]


def test_rank_candidates_applies_cap():
    # Ordre d'insertion H0..H9 mais prix DECROISSANT : H9 est le moins cher.
    # Si les deux ordres coincidaient, un bug "cap avant tri" rendrait le meme
    # resultat et le test ne prouverait rien.
    gap = [_route(f"C{i}", f"H{i}") for i in range(10)]
    prix = {f"H{i}": (float(100 - i * 10), "CDG") for i in range(10)}
    ranking = rank_candidates(
        gap, layover_counts={}, leg1_prices=prix,
        max_leg1_price=150, max_hubs=3,
    )
    assert len(ranking) == 3
    assert [c.gateway for c in ranking] == ["H9", "H8", "H7"]


def test_rank_candidates_groups_carriers_by_gateway():
    gap = [
        _route("Plus Ultra", "MAD"),
        _route("Iberojet", "MAD"),
        _route("Level", "BCN"),
    ]
    ranking = rank_candidates(
        gap, layover_counts={},
        leg1_prices={"MAD": (60.0, "ORY"), "BCN": (40.0, "CDG")},
        max_leg1_price=150, max_hubs=6,
    )
    by_gateway = {c.gateway: c for c in ranking}
    assert set(by_gateway["MAD"].gap_carriers) == {"Plus Ultra", "Iberojet"}
    assert by_gateway["MAD"].best_leg1_from == "ORY"


def test_count_observed_layovers_aggregates_cache(tmp_path, monkeypatch):
    import json
    from datetime import datetime

    import cache
    from scrapers import hub_discovery

    monkeypatch.setattr(cache, "ROUND_TRIP_CACHE", str(tmp_path / "rt"))
    monkeypatch.setattr(cache, "_dirs_ensured", False)
    cache._ensure_cache_dirs()

    (tmp_path / "rt" / "CDG_LIM_2026-11-20_2026-12-13.json").write_text(
        json.dumps({
            "cached_at": datetime.now().isoformat(),
            "flights": [
                {"name": "KLM", "layover_codes": ["AMS"]},
                {"name": "Air Europa", "layover_codes": ["MAD"]},
                {"name": "Air France", "layover_codes": []},
                {"name": "Delta", "layover_codes": ["AMS"]},
            ],
        }), encoding="utf-8")

    assert hub_discovery.count_observed_layovers() == {"AMS": 2, "MAD": 1}


def test_count_observed_layovers_missing_cache(tmp_path, monkeypatch):
    import cache
    from scrapers import hub_discovery

    monkeypatch.setattr(cache, "ROUND_TRIP_CACHE", str(tmp_path / "vide"))
    monkeypatch.setattr(cache, "_dirs_ensured", False)
    assert hub_discovery.count_observed_layovers() == {}


def test_count_observed_layovers_warns_on_corrupt_file_but_keeps_valid_ones(
    tmp_path, monkeypatch, capsys,
):
    """Un fichier de cache corrompu doit se degrader de façon visible, pas
    silencieuse — et ne doit pas empoisonner l'agregat des fichiers valides."""
    import json
    from datetime import datetime

    import cache
    from scrapers import hub_discovery

    monkeypatch.setattr(cache, "ROUND_TRIP_CACHE", str(tmp_path / "rt"))
    monkeypatch.setattr(cache, "_dirs_ensured", False)
    cache._ensure_cache_dirs()

    (tmp_path / "rt" / "CDG_LIM_2026-11-20_2026-12-13.json").write_text(
        json.dumps({
            "cached_at": datetime.now().isoformat(),
            "flights": [{"name": "KLM", "layover_codes": ["AMS"]}],
        }), encoding="utf-8")
    (tmp_path / "rt" / "ORY_LIM_2026-11-21_2026-12-14.json").write_text(
        "{ceci n'est pas du json valide", encoding="utf-8")

    result = hub_discovery.count_observed_layovers()

    assert result == {"AMS": 1}
    out = capsys.readouterr().out
    assert "⚠️" in out
    assert "ORY_LIM_2026-11-21_2026-12-14.json" in out


from datetime import date

from scrapers.hub_discovery import probe_leg1_prices_async


class _FakeFlight:
    def __init__(self, price):
        self.price = price
        self.name = "Test Air"


async def test_probe_leg1_keeps_cheapest_per_gateway():
    calls = []

    def search(date_dep, from_ap, to_ap, max_results):
        calls.append((date_dep, from_ap, to_ap))
        fares = {("CDG", "MAD"): 120.0, ("ORY", "MAD"): 55.0,
                  ("CDG", "BCN"): 40.0, ("ORY", "BCN"): 95.0}
        prix = fares.get((from_ap, to_ap))
        return [_FakeFlight(f"€{prix:.0f}")] if prix else []

    result = await probe_leg1_prices_async(
        ["MAD", "BCN"], ["CDG", "ORY"], date(2026, 11, 20), search=search,
    )
    assert result == {"MAD": (55.0, "ORY"), "BCN": (40.0, "CDG")}
    assert len(calls) == 4


async def test_probe_leg1_skips_gateways_without_flights():
    def search(date_dep, from_ap, to_ap, max_results):
        return []

    result = await probe_leg1_prices_async(
        ["MAD"], ["CDG"], date(2026, 11, 20), search=search,
    )
    assert result == {}


async def test_probe_leg1_skips_gateway_equal_to_departure():
    """CDG comme passerelle depuis CDG n'a pas de sens — pas de requête.

    L'assertion négative seule ne distingue pas « filtre correct » de
    « plus aucune sonde ne part » (ex. filtre inversé) : on vérifie aussi
    que la paire légitime CDG→MAD a bien été requêtée.
    """
    calls = []

    def search(date_dep, from_ap, to_ap, max_results):
        calls.append((from_ap, to_ap))
        return [_FakeFlight("€50")]

    await probe_leg1_prices_async(
        ["CDG", "MAD"], ["CDG"], date(2026, 11, 20), search=search,
    )
    assert ("CDG", "CDG") not in calls
    assert ("CDG", "MAD") in calls


async def test_probe_leg1_survives_search_exception():
    def search(date_dep, from_ap, to_ap, max_results):
        if to_ap == "MAD":
            raise RuntimeError("timeout simulé")
        return [_FakeFlight("€40")]

    result = await probe_leg1_prices_async(
        ["MAD", "BCN"], ["CDG"], date(2026, 11, 20), search=search,
    )
    assert result == {"BCN": (40.0, "CDG")}


class _ExplodingFlight:
    """Vol dont la lecture de `.price` lève — simule une exception de
    post-traitement (hors appel réseau), ex. un champ inattendu renvoyé."""

    @property
    def price(self):
        raise ValueError("prix illisible")


async def test_probe_leg1_survives_post_processing_exception():
    """Une exception après l'appel réseau (ici pendant la lecture du prix,
    pas pendant `search`) doit être traitée comme une exception réseau :
    pas de propagation jusqu'à `asyncio.gather`, pas de perte des résultats
    des autres sondes. Le garde-fou ne doit pas être plus étroit que la
    garantie qu'il porte."""
    def search(date_dep, from_ap, to_ap, max_results):
        if to_ap == "MAD":
            return [_ExplodingFlight()]
        return [_FakeFlight("€40")]

    result = await probe_leg1_prices_async(
        ["MAD", "BCN"], ["CDG"], date(2026, 11, 20), search=search,
    )
    assert result == {"BCN": (40.0, "CDG")}


async def test_probe_leg1_warns_on_exception_but_stays_silent_on_empty_result(
    capsys,
):
    """Une sonde en erreur (on ignore ce qui s'est passé) doit se signaler ;
    une passerelle simplement sans vol (résultat ordinaire, attendu pour la
    plupart des 63 candidats) reste silencieuse — ce n'est pas la même
    situation, cf. `seen_carriers_from_csv` / `count_observed_layovers`."""
    def search(date_dep, from_ap, to_ap, max_results):
        if to_ap == "MAD":
            raise RuntimeError("timeout simulé")
        return []  # BCN : aucun vol trouvé, cas ordinaire

    result = await probe_leg1_prices_async(
        ["MAD", "BCN"], ["CDG"], date(2026, 11, 20), search=search,
    )
    assert result == {}
    out = capsys.readouterr().out
    assert "⚠️" in out
    assert "MAD" in out
    assert "BCN" not in out


def test_discovery_cache_roundtrip(tmp_path, monkeypatch):
    from scrapers import hub_discovery

    path = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(path))

    hub_discovery._save_discovery(["MAD", "BCN"], ["LIM"])
    assert hub_discovery._load_discovery(["LIM"]) == ["MAD", "BCN"]


def test_discovery_cache_expires(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timedelta

    from scrapers import hub_discovery

    path = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(path))
    stale = (datetime.now() - timedelta(days=60)).isoformat()
    path.write_text(json.dumps({
        "checked_at": stale, "arrivals": ["LIM"], "hubs": ["MAD"],
    }), encoding="utf-8")

    assert hub_discovery._load_discovery(["LIM"]) is None


def test_discovery_cache_invalid_when_arrivals_change(tmp_path, monkeypatch):
    """Changer ARRIVAL_AIRPORTS change le réseau, donc les hubs."""
    from scrapers import hub_discovery

    path = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(path))
    hub_discovery._save_discovery(["MAD"], ["LIM"])

    assert hub_discovery._load_discovery(["LIM", "CUZ"]) is None


def test_discovery_cache_corrupt_treated_as_miss(tmp_path, monkeypatch):
    from scrapers import hub_discovery

    path = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(path))
    path.write_text("{ ceci n'est pas du json", encoding="utf-8")

    assert hub_discovery._load_discovery(["LIM"]) is None
