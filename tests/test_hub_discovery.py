"""Logique de décision de Phase 0 : écart, classement, cache."""

from datetime import date

import pytest

from scrapers.hub_discovery import compute_gap, normalize_carrier
from tests.test_search_request import requete_aller_retour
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


def test_normalize_carrier_folds_diacritics_instead_of_deleting_them():
    """Se contenter de retirer les caractères hors a-z0-9 perdrait aussi le
    'u' de 'Perú' (ne resterait que 'latamper') : l'accent doit être replié
    sur sa lettre de base, pas supprimé avec elle."""
    assert normalize_carrier("LATAM Perú") == "latamperu"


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


def test_seen_carriers_from_csv_os_error_warns_and_returns_empty_set(
    tmp_path, capsys,
):
    """Un fichier illisible pour une raison système (ici : c'est un
    répertoire, donc `open()` lève `IsADirectoryError`, une `OSError`) n'est
    pas un fichier absent non plus (I1) : avant le correctif, cette branche
    rendait `set()` sans un mot, indiscernable du premier run — alors que
    `discover_hubs_async` lirait ce silence comme « tout le réseau est
    candidat » et sonderait ~63 passerelles au lieu de ~11."""
    from scrapers.hub_discovery import seen_carriers_from_csv

    assert seen_carriers_from_csv(str(tmp_path)) == set()
    out = capsys.readouterr().out
    assert "⚠️" in out
    assert "OSError" in out or "IsADirectoryError" in out


def test_seen_carriers_from_csv_malformed_warns_and_returns_empty_set(
    tmp_path, monkeypatch, capsys,
):
    """Un CSV malformé (`csv.Error`) est la même situation que ci-dessus :
    une cause distincte du premier run, qui doit rester visible (I1)."""
    import csv as csv_module

    from scrapers.hub_discovery import seen_carriers_from_csv

    csv_path = tmp_path / "google_flights.csv"
    csv_path.write_text("source,compagnies\ngoogle_flights,Air France\n",
                         encoding="utf-8")

    def _raise_csv_error(*a, **k):
        raise csv_module.Error("CSV malformé (simulation de test)")

    monkeypatch.setattr(csv_module, "DictReader", _raise_csv_error)

    assert seen_carriers_from_csv(str(csv_path)) == set()
    out = capsys.readouterr().out
    assert "⚠️" in out
    assert "Error" in out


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


def test_rank_candidates_orders_by_price_then_observed_layovers():
    """Le prix décide D'ABORD, le bucket du signal B ne départage qu'à prix
    égal — correction de l'erreur de priorité (I9, deuxième passe) : border
    la plage de B à {0,1} ne suffisait pas tant que B restait le premier
    critère de tri, puisque -1 < 0 fait toujours gagner un bucket=1 sur un
    bucket=0 quel que soit le prix.

    MAD (12 escales observées, le prix le plus élevé) ne doit PAS passer
    devant BCN ou LIS : c'est exactement MAD/Plus Ultra que la spec cite
    comme hub que le signal B ne doit jamais faire gagner. BCN et LIS sont à
    prix égal : c'est alors le bucket qui les départage, LIS (au moins une
    escale observée) devant BCN (aucune).
    """
    gap = [
        _route("C", "LIS"), _route("B", "BCN"), _route("A", "MAD"),
    ]
    ranking = rank_candidates(
        gap,
        layover_counts={"MAD": 12, "BCN": 0, "LIS": 5},
        leg1_prices={"MAD": (80.0, "ORY"), "BCN": (40.0, "CDG"),
                     "LIS": (40.0, "ORY")},
        max_leg1_price=150, max_hubs=6,
    )
    assert [c.gateway for c in ranking] == ["LIS", "BCN", "MAD"]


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


def test_rank_candidates_price_decides_regardless_of_signal_b_magnitude():
    """Le prix décide, quelle que soit l'ampleur de l'écart sur B : une
    passerelle bon marché (1 escale observée) l'emporte sur une chère (50
    escales observées) — pas parce que B « tie-break » ici (les prix ne
    sont pas égaux), mais parce que B n'est JAMAIS le premier critère."""
    gap = [_route("Cheap Air", "CHP"), _route("Pricey Air", "EXP")]
    ranking = rank_candidates(
        gap,
        layover_counts={"CHP": 1, "EXP": 50},
        leg1_prices={"CHP": (40.0, "CDG"), "EXP": (140.0, "CDG")},
        max_leg1_price=150, max_hubs=6,
    )
    assert [c.gateway for c in ranking] == ["CHP", "EXP"]


def test_rank_candidates_bucket_only_separates_equal_price():
    """Le bucket ne décide qu'à prix strictement égal : une passerelle jamais
    vue en escale reste départagée après celles qui l'ont été au moins une
    fois, mais seulement parce que leurs prix sont ici identiques (40.0 pour
    les deux) — ce n'est pas B qui promeut ONE, c'est le prix qui ne
    pouvant pas décider, laisse B le faire."""
    gap = [_route("A", "ZER"), _route("B", "ONE")]
    ranking = rank_candidates(
        gap,
        layover_counts={"ZER": 0, "ONE": 1},
        leg1_prices={"ZER": (40.0, "CDG"), "ONE": (40.0, "CDG")},
        max_leg1_price=150, max_hubs=6,
    )
    assert [c.gateway for c in ranking] == ["ONE", "ZER"]


def test_rank_candidates_cap_does_not_evict_cheap_gap_hubs_for_an_expensive_interline_hub():
    """L'assertion qui aurait attrapé l'erreur initiale de la review (I9,
    deuxième passe) : avec B en premier critère de tri — même borné à
    {0,1} — un hub d'interline cher (AMS, B=1, Google le vend déjà en
    billet unique) évince au cap les deux hubs non-interline bon marché
    (BCN/Level, MAD/Plus Ultra, B=0) que toute la fonctionnalité existe pour
    trouver. Un test qui ne vérifie que l'ORDRE relatif sans jamais serrer
    le cap ne verrait rien : avec 3 candidats et max_hubs=6, personne n'est
    évincé quel que soit l'ordre — c'est précisément pourquoi l'erreur a
    survécu aux deux tests d'ordre ci-dessus lors de la première passe.
    """
    gap = [
        _route("Level", "BCN"), _route("Plus Ultra", "MAD"), _route("KLM", "AMS"),
    ]
    ranking = rank_candidates(
        gap,
        layover_counts={"BCN": 0, "MAD": 0, "AMS": 1},
        leg1_prices={"BCN": (51.0, "CDG"), "MAD": (54.0, "ORY"),
                     "AMS": (85.0, "CDG")},
        max_leg1_price=150, max_hubs=2,
    )
    assert [c.gateway for c in ranking] == ["BCN", "MAD"]
    assert "AMS" not in [c.gateway for c in ranking]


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


async def test_probe_leg1_truncates_long_error_list_like_fetch_legs(capsys):
    """Même format que `self_transfer_builder.fetch_legs_async` : avec ~315
    sondes possibles, joindre toutes les erreurs produirait une ligne de
    plusieurs kilo-octets — tronqué à 10 avec un compte du reste."""
    def search(date_dep, from_ap, to_ap, max_results):
        raise RuntimeError("timeout simulé")

    gateways = [f"H{i}" for i in range(12)]
    result = await probe_leg1_prices_async(
        gateways, ["CDG"], date(2026, 11, 20), search=search,
    )
    assert result == {}
    out = capsys.readouterr().out
    assert "12 sonde(s) leg-1 en erreur" in out
    assert "(+2)" in out


# ============ Cache de découverte : _load_discovery / _save_discovery ============
#
# Clé complète (I7) : la liste mise en cache dépend des arrivées, des départs
# (source des sondes), du plafond de prix, du cap et de la date témoin —
# changer n'importe lequel doit invalider le cache même avant son TTL.

_CACHE_KEY = dict(
    departure_airports=["CDG"], max_leg1_price=150, max_hubs=6,
    probe_date=date(2026, 9, 3),
)


def test_discovery_cache_roundtrip(tmp_path, monkeypatch):
    from scrapers import hub_discovery

    path = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(path))

    hub_discovery._save_discovery(["MAD", "BCN"], ["LIM"], **_CACHE_KEY)
    assert hub_discovery._load_discovery(["LIM"], **_CACHE_KEY) == ["MAD", "BCN"]


def test_discovery_cache_expires(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timedelta

    from scrapers import hub_discovery

    path = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(path))
    stale = (datetime.now() - timedelta(days=60)).isoformat()
    path.write_text(json.dumps({
        "checked_at": stale, "arrivals": ["LIM"],
        "departures": ["CDG"], "max_leg1_price": 150, "max_hubs": 6,
        "probe_date": "2026-09-03", "hubs": ["MAD"],
    }), encoding="utf-8")

    assert hub_discovery._load_discovery(["LIM"], **_CACHE_KEY) is None


def test_discovery_cache_expires_but_ignore_ttl_reads_it_anyway(tmp_path, monkeypatch):
    """I6 : le même cache périmé que ci-dessus doit se lire avec
    `ignore_ttl=True` — c'est le repli utilisé quand Wikipédia est
    indisponible, pas un bug du TTL."""
    import json
    from datetime import datetime, timedelta

    from scrapers import hub_discovery

    path = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(path))
    stale = (datetime.now() - timedelta(days=60)).isoformat()
    path.write_text(json.dumps({
        "checked_at": stale, "arrivals": ["LIM"],
        "departures": ["CDG"], "max_leg1_price": 150, "max_hubs": 6,
        "probe_date": "2026-09-03", "hubs": ["MAD"],
    }), encoding="utf-8")

    assert hub_discovery._load_discovery(["LIM"], **_CACHE_KEY) is None
    assert hub_discovery._load_discovery(
        ["LIM"], ignore_ttl=True, **_CACHE_KEY
    ) == ["MAD"]


def test_discovery_cache_invalid_when_arrivals_change(tmp_path, monkeypatch):
    """Changer ARRIVAL_AIRPORTS change le réseau, donc les hubs."""
    from scrapers import hub_discovery

    path = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(path))
    hub_discovery._save_discovery(["MAD"], ["LIM"], **_CACHE_KEY)

    assert hub_discovery._load_discovery(["LIM", "CUZ"], **_CACHE_KEY) is None


@pytest.mark.parametrize("field, changed_value", [
    ("departure_airports", ["CDG", "ORY"]),
    ("max_leg1_price", 200),
    ("max_hubs", 10),
    ("probe_date", date(2026, 9, 10)),
])
def test_discovery_cache_invalid_when_a_key_field_changes(
    tmp_path, monkeypatch, field, changed_value,
):
    """I7 : le cache n'est pas keyé que sur les arrivées. `departures`
    (source des sondes), `max_leg1_price` (filtre dur), `max_hubs` (cap) et
    `probe_date` (date sondée) en sont tout autant des entrées — c'est
    exactement ce que l'utilisateur édite (cf. commit "update dates,
    airports and transport costs"). Changer n'importe lequel doit invalider
    le cache, même avant son TTL."""
    from scrapers import hub_discovery

    path = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(path))
    hub_discovery._save_discovery(["MAD"], ["LIM"], **_CACHE_KEY)

    altered = {**_CACHE_KEY, field: changed_value}
    assert hub_discovery._load_discovery(["LIM"], **altered) is None


def test_discovery_cache_legacy_schema_without_new_keys_is_a_miss(tmp_path, monkeypatch):
    """I7 : un cache écrit avant l'ajout de departures/max_leg1_price/
    max_hubs/probe_date ne doit pas lever — juste se lire comme un miss,
    même schéma-garde que `prefilter._is_entry_usable`."""
    import json
    from datetime import datetime

    from scrapers import hub_discovery

    path = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(path))
    path.write_text(json.dumps({
        "checked_at": datetime.now().isoformat(),
        "arrivals": ["LIM"],
        "hubs": ["MAD"],
    }), encoding="utf-8")

    assert hub_discovery._load_discovery(["LIM"], **_CACHE_KEY) is None


def test_discovery_cache_corrupt_treated_as_miss(tmp_path, monkeypatch):
    from scrapers import hub_discovery

    path = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(path))
    path.write_text("{ ceci n'est pas du json", encoding="utf-8")

    assert hub_discovery._load_discovery(["LIM"], **_CACHE_KEY) is None


# ============ Orchestrateur : discover_hubs_async (I5, I6, I8) ============
#
# `discover_hubs_async` fait ses imports de config DANS son corps (comme
# `main.resolve_hubs`), donc patcher `config.X` directement est suffisant et
# pris en compte à l'appel — pas besoin de patcher le namespace du module.

def _patch_discovery_config(monkeypatch, tmp_path):
    """Les réglages de DÉPLOIEMENT restent patchés sur config ; la fenêtre et
    les aéroports viennent désormais de la requête, que ce helper rend pour
    que chaque test la passe à l'orchestrateur."""
    import config
    from dataclasses import replace

    from scrapers import hub_discovery
    from search_request import LegSpec

    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE",
                         str(tmp_path / "hub_discovery.json"))
    monkeypatch.setattr(config, "HUB_MAX_LEG1_PRICE", 150)
    monkeypatch.setattr(config, "MAX_DISCOVERED_HUBS", 6)
    monkeypatch.setattr(config, "GOOGLE_FLIGHTS_CSV", str(tmp_path / "absent.csv"))

    base = requete_aller_retour(
        departure_from=date(2026, 8, 17), departure_to=date(2026, 9, 20))
    return replace(
        base,
        legs=(replace(base.legs[0], origins=("CDG",)),
              replace(base.legs[1], destinations=("CDG",))),
    )


async def test_discover_hubs_async_prunes_probes_midwindow_and_saves_cache(
    tmp_path, monkeypatch,
):
    """Test de bout en bout de l'orchestrateur, sans aucun réseau réel :
    `fetch_network` et `probe` sont injectés (I5). Vérifie en une passe les
    trois mutations citées par la review qui passaient 118/118 :
    - le résultat de `prune_domestic_gateways` est bien utilisé (CUZ, même
      pays que LIM, doit disparaître) ;
    - la date de sonde est le milieu START_DATE..END_DATE (I8), pas
      START_DATE ni un décalage fixe ;
    - `_save_discovery` est bien appelée (le fichier de cache existe après).
    """
    import json

    from scrapers import hub_discovery
    from scrapers.wiki_network import DirectRoute

    requete = _patch_discovery_config(monkeypatch, tmp_path)
    cache_path = tmp_path / "hub_discovery.json"

    def fake_fetch_network(iata, *, lang="en"):
        return (
            [
                DirectRoute(carrier="Plus Ultra", gateway="MAD",
                            seasonal=False, country="Q29"),
                DirectRoute(carrier="LocalAir", gateway="CUZ",
                            seasonal=False, country="Q419"),
            ],
            0,
            "Q419",
        )

    probe_dates_seen = []

    def fake_probe(date_dep, from_ap, to_ap, max_results):
        probe_dates_seen.append(date_dep)
        return [_FakeFlight("€50")]

    hubs = await hub_discovery.discover_hubs_async(
        requete, fetch_network=fake_fetch_network, probe=fake_probe,
    )

    # Pruning appliqué : CUZ (même pays que LIM) a disparu, seul MAD reste.
    assert hubs == ["MAD"]
    # Date de sonde = milieu de START_DATE(2026-08-17)..END_DATE(2026-09-20).
    assert probe_dates_seen == [date(2026, 9, 3)]
    # Cache écrit.
    assert cache_path.exists()
    saved = json.loads(cache_path.read_text(encoding="utf-8"))
    assert saved["hubs"] == ["MAD"]
    assert saved["probe_date"] == "2026-09-03"


async def test_discover_hubs_async_falls_back_to_stale_cache_on_network_outage(
    tmp_path, monkeypatch, capsys,
):
    """I6 : réseau Wikipédia indisponible pour toutes les destinations (le
    mode de panne déjà vu deux fois, HTTP 429) → repli sur le cache même
    expiré plutôt que de sauter Phase 3 en silence."""
    import json
    from datetime import datetime, timedelta

    from scrapers import hub_discovery

    requete = _patch_discovery_config(monkeypatch, tmp_path)
    cache_path = tmp_path / "hub_discovery.json"
    stale = (datetime.now() - timedelta(days=60)).isoformat()
    cache_path.write_text(json.dumps({
        "checked_at": stale,
        "arrivals": ["LIM"], "departures": ["CDG"],
        "max_leg1_price": 150, "max_hubs": 6, "probe_date": "2026-09-03",
        "hubs": ["MAD"],
    }), encoding="utf-8")

    def failing_fetch_network(iata, *, lang="en"):
        raise RuntimeError("HTTP 429 simulé")

    hubs = await hub_discovery.discover_hubs_async(
        requete, fetch_network=failing_fetch_network,
    )

    assert hubs == ["MAD"]
    assert "cache" in capsys.readouterr().out.lower()


async def test_discover_hubs_async_returns_empty_when_outage_and_no_cache(
    tmp_path, monkeypatch, capsys,
):
    """Symétrique : sans cache de repli du tout, l'échec reste visible et la
    fonction rend [] (comportement d'avant I6, préservé)."""
    from scrapers import hub_discovery

    requete = _patch_discovery_config(monkeypatch, tmp_path)

    def failing_fetch_network(iata, *, lang="en"):
        raise RuntimeError("HTTP 429 simulé")

    hubs = await hub_discovery.discover_hubs_async(
        requete, fetch_network=failing_fetch_network,
    )

    assert hubs == []
    assert "❌" in capsys.readouterr().out


def test_la_decouverte_de_hubs_lit_la_requete_et_non_config():
    """`discover_hubs` prend l'objet entier : il lit les destinations du
    premier tronçon ET la fenêtre de dates, dont il tire sa date témoin."""
    import inspect

    from scrapers.hub_discovery import discover_hubs

    params = list(inspect.signature(discover_hubs).parameters)
    assert params[0] == "request"
    assert "arrival_airports" not in params
