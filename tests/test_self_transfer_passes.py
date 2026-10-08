"""Les trois passes du self-transfer builder : collect / fetch / combine."""

from datetime import date

from scrapers import self_transfer_builder
from scrapers.self_transfer_builder import collect_leg_queries, fetch_legs_async

COMBO_A = (date(2026, 11, 20), date(2026, 12, 13), 23, "CDG", "LIM")
COMBO_B = (date(2026, 11, 20), date(2026, 12, 13), 23, "CDG", "CUZ")
COMBO_C = (date(2026, 11, 27), date(2026, 12, 20), 23, "CDG", "LIM")


class _Leg:
    """Objet Flight-like minimal. Les formats de `departure`/`arrival` sont ceux
    qu'attend `utils.parse_time_str` : '<h>:<m> <AM/PM> on <jour>, <mois> <j>'."""

    def __init__(self, name, price, departure, arrival, duration="2 hr 0 min"):
        self.name = name
        self.price = price
        self.departure = departure
        self.arrival = arrival
        self.duration = duration
        self.stops = 0


def test_six_queries_per_combo_and_hub():
    """leg1 jour J + leg1 veille + leg2 + leg3 + leg4 jour R + leg4 lendemain."""
    queries = collect_leg_queries([COMBO_A], ["MAD"])
    assert queries == {
        (date(2026, 11, 20), "CDG", "MAD"),   # leg1 jour J
        (date(2026, 11, 19), "CDG", "MAD"),   # leg1 veille
        (date(2026, 11, 20), "MAD", "LIM"),   # leg2
        (date(2026, 12, 13), "LIM", "MAD"),   # leg3
        (date(2026, 12, 13), "MAD", "CDG"),   # leg4 jour R
        (date(2026, 12, 14), "MAD", "CDG"),   # leg4 lendemain
    }


def test_deduplicates_legs_shared_across_combos():
    """COMBO_A et COMBO_B partagent les dates et le départ : les requêtes leg1
    et leg4 sont identiques, elles ne doivent apparaître qu'une fois. C'est tout
    l'intérêt de la passe collect."""
    single_combo = collect_leg_queries([COMBO_A], ["MAD"])
    two_combos = collect_leg_queries([COMBO_A, COMBO_B], ["MAD"])
    assert len(single_combo) == 6
    # +2 seulement : leg2 MAD->CUZ et leg3 CUZ->MAD. Les 4 autres sont partagées.
    assert len(two_combos) == 8
    assert (date(2026, 11, 20), "MAD", "CUZ") in two_combos
    assert (date(2026, 12, 13), "CUZ", "MAD") in two_combos


def test_distinct_dates_are_not_deduplicated():
    queries = collect_leg_queries([COMBO_A, COMBO_C], ["MAD"])
    assert len(queries) == 12


def test_skips_hub_equal_to_departure_or_arrival():
    assert collect_leg_queries([COMBO_A], ["CDG"]) == set()
    assert collect_leg_queries([COMBO_A], ["LIM"]) == set()


def test_several_hubs_multiply_queries():
    queries = collect_leg_queries([COMBO_A], ["MAD", "BCN"])
    assert len(queries) == 12
    assert {h for _, _, h in queries} | {h for _, h, _ in queries} >= {"MAD", "BCN"}


def test_without_day_before_or_after(monkeypatch):
    from scrapers import self_transfer_builder

    monkeypatch.setattr(
        self_transfer_builder, "SELF_TRANSFER_TEST_DAY_BEFORE", False
    )
    queries = collect_leg_queries([COMBO_A], ["MAD"])
    assert len(queries) == 4
    assert (date(2026, 11, 19), "CDG", "MAD") not in queries
    assert (date(2026, 12, 14), "MAD", "CDG") not in queries


async def test_fetch_legs_one_request_per_key(monkeypatch):
    # Throttle neutralisé : le `search` injecté n'appelle aucun service distant,
    # il n'y a personne à ménager. Les bornes sont importées dans le namespace du
    # module, donc on patche le module — patcher `config` serait sans effet.
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MIN", 0)
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MAX", 0)
    calls = []

    def search(date_dep, from_ap, to_ap, max_results):
        calls.append((date_dep, from_ap, to_ap))
        return [_Leg("Test", "€100", "", "")]

    queries = collect_leg_queries([COMBO_A, COMBO_B], ["MAD"])
    legs = await fetch_legs_async(queries, search=search)

    assert len(calls) == len(queries) == 8
    assert len(set(calls)) == len(calls), "aucune clé ne doit être demandée deux fois"
    assert set(legs) == queries


async def test_fetch_legs_isolates_failures(monkeypatch):
    """Une recherche qui lève ne doit pas faire tomber les autres."""
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MIN", 0)
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MAX", 0)

    def search(date_dep, from_ap, to_ap, max_results):
        if to_ap == "MAD" and from_ap == "CDG":
            raise RuntimeError("timeout simulé")
        return [_Leg("Test", "€100", "", "")]

    queries = collect_leg_queries([COMBO_A], ["MAD"])
    legs = await fetch_legs_async(queries, search=search)

    assert legs[(date(2026, 11, 20), "CDG", "MAD")] == []
    assert legs[(date(2026, 11, 20), "MAD", "LIM")] != []


async def test_fetch_legs_empty_set():
    async def _never_called(*a, **k):
        raise AssertionError("ne doit pas être appelé")

    assert await fetch_legs_async(set(), search=_never_called) == {}


async def test_fetch_legs_normalises_none_to_empty_list(monkeypatch):
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MIN", 0)
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MAX", 0)

    def search(date_dep, from_ap, to_ap, max_results):
        return None

    queries = collect_leg_queries([COMBO_A], ["MAD"])
    legs = await fetch_legs_async(queries, search=search)
    assert all(v == [] for v in legs.values())


async def test_fetch_legs_aggregates_errors_in_one_warning(monkeypatch, capsys):
    """Les échecs sont annoncés une fois, agrégés — pas un message par clé.

    `aucune dégradation silencieuse` exige de nommer le signal perdu ; la règle
    d'agrégation évite qu'un balayage de 200 clés noie la sortie.
    """
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MIN", 0)
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MAX", 0)

    def search(date_dep, from_ap, to_ap, max_results):
        raise RuntimeError("timeout simulé")

    queries = collect_leg_queries([COMBO_A], ["MAD"])
    legs = await fetch_legs_async(queries, search=search)

    # Toutes les clés restent présentes, avec [] : le contrat avec Task 11 tient.
    assert set(legs) == queries
    assert all(v == [] for v in legs.values())

    out = capsys.readouterr().out
    # Un seul ⚠️ pour les 6 clés en erreur, pas six.
    assert out.count("⚠️") == 1
    assert "6 recherche(s) one-way en erreur" in out


async def test_fetch_legs_survives_post_call_exception(monkeypatch):
    """Une exception APRÈS l'appel réseau ne doit pas avorter le balayage.

    Le throttle est le seul code qui tourne entre l'appel et l'écriture ; des
    bornes invalides le font lever pour toutes les clés simultanément. Sans un
    try englobant, la première exception s'échapperait vers asyncio.gather et
    ferait perdre les clés déjà résolues.
    """
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MIN", None)
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MAX", None)

    def search(date_dep, from_ap, to_ap, max_results):
        return [_Leg("Test", "€100", "", "")]

    queries = collect_leg_queries([COMBO_A], ["MAD"])
    legs = await fetch_legs_async(queries, search=search)

    # Le balayage rend bien un dict complet au lieu de lever.
    assert set(legs) == queries
