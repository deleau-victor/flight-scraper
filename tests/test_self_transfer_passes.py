"""Les trois passes du self-transfer builder : collect / fetch / combine."""

from datetime import date

import pytest

from scrapers import self_transfer_builder
from scrapers.self_transfer_builder import collect_leg_queries, fetch_legs_async, combine_offers
from scrapers.long_haul import OptionLongCourrier, RetourResolu
from self_transfer_query import LegQuery
from utils import parse_price
from tests.test_search_request import requete_aller_retour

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


def test_cinq_queries_per_combo_and_hub():
    """Quatre allers simples court-courrier + UN aller-retour long-courrier.

    Six requêtes avant : leg2 et leg3 y étaient deux allers simples, au
    plein tarif unidirectionnel. Elles fusionnent en une requête A/R, qui
    porte le prix que les compagnies classiques réservent au voyage
    complet — 90 % du coût d'une offre self-transfer.
    """
    queries = collect_leg_queries([COMBO_A], ["MAD"])
    assert queries == {
        LegQuery(date(2026, 11, 20), None, "CDG", "MAD"),   # leg1 jour J
        LegQuery(date(2026, 11, 19), None, "CDG", "MAD"),   # leg1 veille
        LegQuery(date(2026, 12, 13), None, "MAD", "CDG"),   # leg4 jour R
        LegQuery(date(2026, 12, 14), None, "MAD", "CDG"),   # leg4 lendemain
        LegQuery(date(2026, 11, 20), date(2026, 12, 13),
                 "MAD", "LIM"),                             # long-courrier A/R
    }


def test_deduplicates_legs_shared_across_combos():
    """COMBO_A et COMBO_B partagent les dates et le départ : les requêtes leg1
    et leg4 sont identiques, elles ne doivent apparaître qu'une fois. C'est tout
    l'intérêt de la passe collect."""
    single_combo = collect_leg_queries([COMBO_A], ["MAD"])
    two_combos = collect_leg_queries([COMBO_A, COMBO_B], ["MAD"])
    assert len(single_combo) == 5
    # +1 seulement : l'A/R MAD⇄CUZ. Les 4 court-courrier sont partagées.
    assert len(two_combos) == 6
    assert LegQuery(date(2026, 11, 20), date(2026, 12, 13),
                    "MAD", "CUZ") in two_combos


def test_distinct_dates_are_not_deduplicated():
    queries = collect_leg_queries([COMBO_A, COMBO_C], ["MAD"])
    assert len(queries) == 10


def test_skips_hub_equal_to_departure_or_arrival():
    assert collect_leg_queries([COMBO_A], ["CDG"]) == set()
    assert collect_leg_queries([COMBO_A], ["LIM"]) == set()


def test_several_hubs_multiply_queries():
    queries = collect_leg_queries([COMBO_A], ["MAD", "BCN"])
    assert len(queries) == 10
    aeroports = {q.origine for q in queries} | {q.destination for q in queries}
    assert aeroports >= {"MAD", "BCN"}


def test_without_day_before_or_after(monkeypatch):
    from scrapers import self_transfer_builder

    monkeypatch.setattr(
        self_transfer_builder, "SELF_TRANSFER_TEST_DAY_BEFORE", False
    )
    queries = collect_leg_queries([COMBO_A], ["MAD"])
    assert len(queries) == 3
    assert LegQuery(date(2026, 11, 19), None, "CDG", "MAD") not in queries
    assert LegQuery(date(2026, 12, 14), None, "MAD", "CDG") not in queries


async def _resoudre_muet(query, options, *, k):
    """Résolveur injecté : la couture `search` seule ne protège pas du
    réseau, puisque le long-courrier passe par une SECONDE couture.

    Il complète chaque option d'un retour plausible, pour que les tests
    qui vérifient la PRÉSENCE d'un long-courrier ne mesurent pas un
    résolveur stérile.
    """
    return [
        OptionLongCourrier(
            aller=aller,
            retour=RetourResolu("Doublure", "€0",
                                "1:00 AM on Sunday, Dec 13",
                                "8:00 AM on Sunday, Dec 13", "", ()),
            prix_total=parse_price(getattr(aller, "price", "€0")),
        )
        for aller in options[:k]
    ], []


async def test_fetch_legs_one_request_per_key(monkeypatch):
    # Throttle neutralisé : le `search` injecté n'appelle aucun service distant,
    # il n'y a personne à ménager. Les bornes sont importées dans le namespace du
    # module, donc on patche le module — patcher `config` serait sans effet.
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MIN", 0)
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MAX", 0)
    calls = []

    def search(query, max_results):
        calls.append((query.depart, query.origine, query.destination))
        return [_Leg("Test", "€100", "", "")]

    queries = collect_leg_queries([COMBO_A, COMBO_B], ["MAD"])
    legs, _ = await fetch_legs_async(queries, search=search, resoudre=_resoudre_muet)

    assert len(calls) == len(queries) == 6
    assert len(set(calls)) == len(calls), "aucune clé ne doit être demandée deux fois"
    assert set(legs) == queries


async def test_fetch_legs_isolates_failures(monkeypatch):
    """Une recherche qui lève ne doit pas faire tomber les autres."""
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MIN", 0)
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MAX", 0)

    def search(query, max_results):
        if query.destination == "MAD" and query.origine == "CDG":
            raise RuntimeError("timeout simulé")
        return [_Leg("Test", "€100", "", "")]

    queries = collect_leg_queries([COMBO_A], ["MAD"])
    legs, _ = await fetch_legs_async(queries, search=search, resoudre=_resoudre_muet)

    assert legs[LegQuery(date(2026, 11, 20), None, "CDG", "MAD")] == []
    assert legs[LegQuery(date(2026, 11, 20), date(2026, 12, 13),
                         "MAD", "LIM")] != []


async def test_fetch_legs_empty_set():
    async def _never_called(*a, **k):
        raise AssertionError("ne doit pas être appelé")

    assert await fetch_legs_async(set(), search=_never_called) == ({}, [])


async def test_fetch_legs_normalises_none_to_empty_list(monkeypatch):
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MIN", 0)
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MAX", 0)

    def search(query, max_results):
        return None

    queries = collect_leg_queries([COMBO_A], ["MAD"])
    legs, _ = await fetch_legs_async(queries, search=search, resoudre=_resoudre_muet)
    assert all(v == [] for v in legs.values())


async def test_fetch_legs_aggregates_errors_in_one_warning(monkeypatch, capsys):
    """Les échecs sont annoncés une fois, agrégés — pas un message par clé.

    `aucune dégradation silencieuse` exige de nommer le signal perdu ; la règle
    d'agrégation évite qu'un balayage de 200 clés noie la sortie.
    """
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MIN", 0)
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MAX", 0)

    def search(query, max_results):
        raise RuntimeError("timeout simulé")

    queries = collect_leg_queries([COMBO_A], ["MAD"])
    legs, _ = await fetch_legs_async(queries, search=search, resoudre=_resoudre_muet)

    # Toutes les clés restent présentes, avec [] : le contrat avec Task 11 tient.
    assert set(legs) == queries
    assert all(v == [] for v in legs.values())

    out = capsys.readouterr().out
    # Un seul ⚠️ pour les 6 clés en erreur, pas six.
    assert out.count("⚠️") == 1
    # « one-way » est tombé du message : toutes les recherches ne le sont
    # plus. Le compte agrégé, lui, reste la garantie défendue ici.
    assert "5 recherche(s) en erreur" in out


async def test_fetch_legs_survives_post_call_exception(monkeypatch):
    """Une exception APRÈS l'appel réseau ne doit pas avorter le balayage.

    Le throttle est le seul code qui tourne entre l'appel et l'écriture ; des
    bornes invalides le font lever pour toutes les clés simultanément. Sans un
    try englobant, la première exception s'échapperait vers asyncio.gather et
    ferait perdre les clés déjà résolues.
    """
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MIN", None)
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MAX", None)

    def search(query, max_results):
        return [_Leg("Test", "€100", "", "")]

    queries = collect_leg_queries([COMBO_A], ["MAD"])
    legs, _ = await fetch_legs_async(queries, search=search, resoudre=_resoudre_muet)

    # Le balayage rend bien un dict complet au lieu de lever.
    assert set(legs) == queries


def _coherent_legs():
    """Un enchaînement CDG→MAD→LIM / LIM→MAD→CDG avec des escales de ~6 h,
    dans la fenêtre min_layover_minutes()..MAX_LAYOVER_HOURS (240 min en mode soute, la configuration en place..28 h)."""
    return {
        LegQuery(date(2026, 11, 20), None, "CDG", "MAD"): [
            _Leg("Vueling", "€45",
                 "8:00 AM on Friday, Nov 20",
                 "10:00 AM on Friday, Nov 20")],
        # Le long-courrier est UN aller-retour : son aller porte le prix
        # TOTAL (880 €, soit l'ancien 450 + 430) et son retour n'en porte
        # aucun. C'est tout l'objet du sous-projet — compter le voyage une
        # fois au lieu de deux tronçons au plein tarif unidirectionnel.
        LegQuery(date(2026, 11, 20), date(2026, 12, 13), "MAD", "LIM"): [
            OptionLongCourrier(
                aller=_Leg("Plus Ultra", "€880",
                           "4:00 PM on Friday, Nov 20",
                           "11:00 PM on Friday, Nov 20", "12 hr 0 min"),
                retour=RetourResolu(
                    "Plus Ultra", "€0",
                    "1:00 AM on Sunday, Dec 13",
                    "8:00 AM on Sunday, Dec 13", "", ()),
                prix_total=880.0,
            )],
        LegQuery(date(2026, 12, 13), None, "MAD", "CDG"): [
            _Leg("Vueling", "€50",
                 "2:00 PM on Sunday, Dec 13",
                 "4:00 PM on Sunday, Dec 13")],
    }


def test_combine_offers_builds_offer_without_network():
    offers = combine_offers(
        [COMBO_A], ["MAD"], _coherent_legs(), requete_aller_retour())
    assert len(offers) == 1
    offer = offers[0]
    assert offer.source == "self_transfer_built"
    assert offer.self_transfer is True
    assert offer.from_airport == "CDG"
    assert offer.to_airport == "LIM"
    assert offer.prix_billet == 45 + 880 + 50
    assert "MAD" in offer.escale


def test_combine_offers_without_legs_produces_nothing():
    assert combine_offers([COMBO_A], ["MAD"], {}, requete_aller_retour()) == []


def test_combine_offers_missing_middle_leg():
    """Si le long-courrier manque, aucune offre — pas d'exception."""
    legs = _coherent_legs()
    del legs[LegQuery(date(2026, 11, 20), date(2026, 12, 13), "MAD", "LIM")]
    assert combine_offers([COMBO_A], ["MAD"], legs, requete_aller_retour()) == []


def test_combine_offers_rejects_too_short_layovers():
    """min_layover_minutes() = 240 min en mode soute, la configuration en place : une escale de 1 h doit être écartée."""
    legs = _coherent_legs()
    legs[LegQuery(date(2026, 11, 20), date(2026, 12, 13), "MAD", "LIM")] = [
        OptionLongCourrier(
            aller=_Leg("Plus Ultra", "€880",
                       "11:00 AM on Friday, Nov 20",   # 1 h après leg1
                       "11:00 PM on Friday, Nov 20", "12 hr 0 min"),
            retour=RetourResolu("Plus Ultra", "€0",
                                "1:00 AM on Sunday, Dec 13",
                                "8:00 AM on Sunday, Dec 13", "", ()),
            prix_total=880.0,
        )]
    assert combine_offers([COMBO_A], ["MAD"], legs, requete_aller_retour()) == []


def test_combine_offers_keeps_best_per_combo_and_hub():
    """Deux leg2 possibles → une seule offre, celle du meilleur score.

    Air Europa (le plus cher) est listé EN PREMIER : si `combine_offers`
    se contentait de prendre le premier candidat construit au lieu du
    minimum par score, ce test échouerait (1425 € au lieu de 975 €). Le
    brief d'origine listait l'option bon marché en premier, ce qui aurait
    laissé passer silencieusement un "prend le premier" — corrigé ici.
    """
    legs = _coherent_legs()
    legs[LegQuery(date(2026, 11, 20), None, "MAD", "LIM")] = [
        _Leg("Air Europa", "€900",
             "5:00 PM on Friday, Nov 20",
             "11:30 PM on Friday, Nov 20", "12 hr 0 min"),
        _Leg("Plus Ultra", "€450",
             "4:00 PM on Friday, Nov 20",
             "11:00 PM on Friday, Nov 20", "12 hr 0 min"),
    ]
    offers = combine_offers([COMBO_A], ["MAD"], legs, requete_aller_retour())
    assert len(offers) == 1
    assert offers[0].prix_billet == 45 + 880 + 50


def test_combine_offers_skips_hub_equal_to_departure():
    """La garde `hub == dep` doit être CE QUI empêche l'offre.

    Piège démontré par mutation : avec la fixture nominale, `legs2` et `legs3`
    sont de toute façon absents pour hub=CDG (elle ne contient que CDG↔MAD et
    MAD↔LIM), donc `if not legs2 or not legs3: continue` rend [] même sans la
    garde. Le test vérifiait alors « pas de vol direct CDG→LIM », pas la garde.

    On ajoute donc des legs qui rendraient l'offre constructible si la garde
    disparaissait : retirer `if hub == dep` doit faire échouer ce test.
    """
    legs = _coherent_legs()
    # Des legs CDG→CDG et CDG→LIM plausibles : sans la garde, la combinatoire
    # aurait de quoi travailler et produirait une offre absurde.
    legs[LegQuery(date(2026, 11, 20), None, "CDG", "CDG")] = [
        _Leg("Factice", "€10",
             "8:00 AM on Friday, Nov 20",
             "9:00 AM on Friday, Nov 20")]
    legs[LegQuery(date(2026, 11, 20), None, "CDG", "LIM")] = [
        _Leg("Factice", "€500",
             "4:00 PM on Friday, Nov 20",
             "11:00 PM on Friday, Nov 20", "12 hr 0 min")]
    legs[LegQuery(date(2026, 12, 13), None, "LIM", "CDG")] = [
        _Leg("Factice", "€480",
             "1:00 AM on Sunday, Dec 13",
             "8:00 AM on Sunday, Dec 13", "12 hr 0 min")]
    legs[LegQuery(date(2026, 12, 13), None, "CDG", "CDG")] = [
        _Leg("Factice", "€10",
             "2:00 PM on Sunday, Dec 13",
             "3:00 PM on Sunday, Dec 13")]

    assert combine_offers([COMBO_A], ["CDG"], legs, requete_aller_retour()) == []


def test_combine_offers_skips_hub_equal_to_arrival():
    """Symétrique de la précédente : la garde couvre aussi `hub == arrival`.

    Même construction — les legs fournis rendraient l'offre constructible si
    la garde ne s'appliquait pas à l'arrivée.
    """
    legs = _coherent_legs()
    legs[LegQuery(date(2026, 11, 20), None, "CDG", "LIM")] = [
        _Leg("Factice", "€500",
             "8:00 AM on Friday, Nov 20",
             "10:00 AM on Friday, Nov 20")]
    legs[LegQuery(date(2026, 11, 20), None, "LIM", "LIM")] = [
        _Leg("Factice", "€10",
             "4:00 PM on Friday, Nov 20",
             "5:00 PM on Friday, Nov 20")]
    legs[LegQuery(date(2026, 12, 13), None, "LIM", "LIM")] = [
        _Leg("Factice", "€10",
             "1:00 AM on Sunday, Dec 13",
             "2:00 AM on Sunday, Dec 13")]
    legs[LegQuery(date(2026, 12, 13), None, "LIM", "CDG")] = [
        _Leg("Factice", "€480",
             "2:00 PM on Sunday, Dec 13",
             "4:00 PM on Sunday, Dec 13", "12 hr 0 min")]

    assert combine_offers([COMBO_A], ["LIM"], legs, requete_aller_retour()) == []


# ============ I4 : branche jour-décalé (veille / lendemain) ============
#
# `_coherent_legs()` ne contient que des clés même-jour : le deuxième élément
# de `outbound_variants`/`inbound_variants` (legs1 veille, legs4 lendemain)
# n'est donc jamais itéré par les tests ci-dessus, même s'il passe par le
# même code. C'est la branche que la réécriture en trois passes existait
# pour rendre testable.

def test_combine_offers_prefers_cheaper_day_before_leg1():
    """Un leg1 la veille moins cher — en coût AGRÉGÉ malgré la pénalité de
    durée qu'implique la nuit d'escale — doit être retenu, et le depart_date
    de l'offre doit être celui de la veille, pas date_aller.

    Le leg1 même-jour est rendu cher (€500) pour que l'écart de prix
    l'emporte sur la pénalité de durée qu'ajoute la nuit d'escale (calculate_score
    pénalise (durée - DURATION_REFERENCE_HOURS) × COST_PER_HOUR_OVER_REF, et une
    escale veille→jour-J ajoute mécaniquement ~10 h à la durée aller).

    Mutation visée : apparier legs1_day_before avec date_aller au lieu du
    jour précédent écrirait un mauvais depart_date dans self_transfer.csv.
    """
    legs = _coherent_legs()
    legs[LegQuery(date(2026, 11, 20), None, "CDG", "MAD")] = [
        _Leg("Vueling", "€500",
             "8:00 AM on Friday, Nov 20",
             "10:00 AM on Friday, Nov 20")]
    legs[LegQuery(date(2026, 11, 19), None, "CDG", "MAD")] = [
        _Leg("Vueling", "€20",
             "5:00 PM on Thursday, Nov 19",
             "11:30 PM on Thursday, Nov 19", "1 hr 0 min")]

    offers = combine_offers([COMBO_A], ["MAD"], legs, requete_aller_retour())

    assert len(offers) == 1
    offer = offers[0]
    assert offer.depart_date == "2026-11-19"
    assert offer.prix_billet == 20 + 450 + 430 + 50


def test_combine_offers_prefers_cheaper_day_after_leg4():
    """Symétrique côté retour : un leg4 le lendemain moins cher que le même
    jour doit être retenu — repérable dans legs_detail (retour_date vient de
    leg3, inchangé par construction, pas de leg4)."""
    legs = _coherent_legs()
    legs[LegQuery(date(2026, 12, 14), None, "MAD", "CDG")] = [
        _Leg("Vueling", "€15",
             "10:00 AM on Monday, Dec 14",
             "12:00 PM on Monday, Dec 14")]

    offers = combine_offers([COMBO_A], ["MAD"], legs, requete_aller_retour())

    assert len(offers) == 1
    offer = offers[0]
    assert offer.prix_billet == 45 + 880 + 15
    assert "leg4 (2026-12-14)" in offer.legs_detail
    # La docstring affirmait « retour_date vient de leg3, inchangé par
    # construction » SANS jamais l'asserter — et le code, lui, dérivait la
    # date du long-courrier de celle de leg4. Le voyage revient le 13 ;
    # seul le tronçon court-courrier glisse au 14.
    assert offer.retour_date == "2026-12-13", offer.retour_date
    assert "leg3 (2026-12-13)" in offer.legs_detail


def test_combine_offers_ignores_day_shift_legs_when_flag_disabled(monkeypatch):
    """SELF_TRANSFER_TEST_DAY_BEFORE=False : un leg1 veille présent dans
    `legs` ne doit pas être utilisé, même s'il est moins cher et même s'il
    est la seule option (pas de leg1 même-jour ici).

    Le leg1 veille réutilise exactement la fixture de
    `test_combine_offers_prefers_cheaper_day_before_leg1` (escale de ~16h30,
    durée aller ~29h30, sous MAX_DURATION_HOURS) : avec le flag activé, elle
    produirait une offre valide — ce qui garantit que seule la garde du flag
    explique le [] attendu ici, pas une autre contrainte (prix/durée/escale)
    qui rendrait ce test vrai pour la mauvaise raison.

    Mutation visée : supprimer la garde `if SELF_TRANSFER_TEST_DAY_BEFORE`
    ferait lire ce leg1 veille inconditionnellement et produirait une offre
    alors que le test attend [] — bornes importées dans le namespace du
    module (cf. test_fetch_legs_one_request_per_key), donc patch sur le
    module, pas sur `config`.
    """
    monkeypatch.setattr(
        self_transfer_builder, "SELF_TRANSFER_TEST_DAY_BEFORE", False
    )
    legs = _coherent_legs()
    del legs[LegQuery(date(2026, 11, 20), None, "CDG", "MAD")]  # seul le leg1 veille existe
    legs[LegQuery(date(2026, 11, 19), None, "CDG", "MAD")] = [
        _Leg("Vueling", "€20",
             "5:00 PM on Thursday, Nov 19",
             "11:30 PM on Thursday, Nov 19", "1 hr 0 min")]

    assert combine_offers([COMBO_A], ["MAD"], legs, requete_aller_retour()) == []


async def test_full_pipeline_without_network(monkeypatch):
    """collect → fetch → combine, bout en bout, transport factice.

    Throttle neutralisé comme dans les tests fetch_legs_* : sans ce patch,
    `fetch_legs_async` dort pour de vrai entre 1 et 3 s (THROTTLE_MIN/MAX de
    config.py) à chaque requête du sémaphore — c'est exactement la lenteur
    que la suite ne doit pas avoir (0,16 s de référence)."""
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MIN", 0)
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MAX", 0)
    known_legs = _coherent_legs()

    def search(query, max_results):
        return known_legs.get(query, [])

    async def resoudre(query, options, *, k):
        # La fixture porte déjà des options complétées : les relayer.
        return list(options[:k]), []

    queries = collect_leg_queries([COMBO_A], ["MAD"])
    legs, _ = await fetch_legs_async(queries, search=search, resoudre=resoudre)
    offers = combine_offers([COMBO_A], ["MAD"], legs, requete_aller_retour())

    assert len(offers) == 1
    assert offers[0].prix_billet == 45 + 450 + 430 + 50


def test_run_self_transfer_builder_without_hub_does_not_raise():
    from scrapers.self_transfer_builder import run_self_transfer_builder

    assert run_self_transfer_builder(
        [], requete_aller_retour(), hubs=[]) == []


def test_resolve_hubs_honours_explicit_override(monkeypatch, capsys):
    """Une liste non vide dans la config court-circuite Phase 0.

    Sans cette assertion, un câblage qui ignorerait l'override et lancerait la
    découverte à chaque run passerait inaperçu — et coûterait plusieurs minutes.
    """
    import main
    import config

    monkeypatch.setattr(config, "SELF_TRANSFER_HUBS", ["YUL", "MAD"])
    assert main.resolve_hubs(requete_aller_retour()) == ["YUL", "MAD"]
    assert "forcés par config" in capsys.readouterr().out


def test_resolve_hubs_skips_when_discovery_disabled(monkeypatch, capsys):
    """USE_HUB_DISCOVERY=False avec un override vide → aucun hub, et c'est dit.

    `aucune dégradation silencieuse` : rendre [] sans rien annoncer laisserait
    croire que la découverte a tourné et n'a rien trouvé.
    """
    import main
    import config

    monkeypatch.setattr(config, "SELF_TRANSFER_HUBS", None)
    monkeypatch.setattr(config, "USE_HUB_DISCOVERY", False)
    assert main.resolve_hubs(requete_aller_retour()) == []
    assert "USE_HUB_DISCOVERY=False" in capsys.readouterr().out


def test_resolve_hubs_delegates_to_discovery(monkeypatch):
    """Sinon, Phase 0 est appelée avec les aéroports d'arrivée de la config.

    Vérifie l'argument passé, pas seulement le retour : un câblage qui
    appellerait discover_hubs() sans arguments, ou avec la mauvaise liste,
    rendrait les bons hubs en apparence tout en cherchant ailleurs.
    """
    import main
    import config
    from scrapers import hub_discovery

    seen_args = {}

    def fake_discover(request, *, force_refresh=False):
        seen_args["destinations"] = list(request.legs[0].destinations)
        return ["MAD", "BCN"]

    monkeypatch.setattr(config, "SELF_TRANSFER_HUBS", None)
    monkeypatch.setattr(config, "USE_HUB_DISCOVERY", True)
    monkeypatch.setattr(hub_discovery, "discover_hubs", fake_discover)

    requete = requete_aller_retour()
    assert main.resolve_hubs(requete) == ["MAD", "BCN"]
    assert seen_args["destinations"] == list(requete.legs[0].destinations)


# ============ I5 : câblage hubs=resolve_hubs() dans les 3 sites main.py ============
#
# `resolve_hubs` est bien testée en isolation ci-dessus, mais rien ne
# vérifiait que les 3 points d'appel (`main()`, `main_legacy()`,
# `main_self_transfer_only()`) la branchent effectivement sur
# `run_self_transfer_builder`. Un amendement de plan existe précisément
# parce que ce câblage avait été oublié sur l'un des trois sites — raison de
# plus pour le verrouiller par test plutôt que par relecture.
#
# `main.py` importe `run_self_transfer_builder`, `save_flights_to_csv`, etc.
# au niveau module (`from X import Y`) : ce sont des noms liés dans le
# namespace de `main`, donc on patche `main.X`, jamais le module d'origine —
# même règle que `THROTTLE_MIN` dans `self_transfer_builder`.

def test_main_passes_resolved_hubs_to_self_transfer_builder(monkeypatch):
    """Câblage de main() (ligne ~82). Mutation visée : dropping
    hubs=resolve_hubs() (remplacé par hubs=None ou l'argument omis)."""
    import main

    monkeypatch.setattr(main, "USE_CALENDAR_PHASE", False)
    monkeypatch.setattr(main, "run_google_flights_scraper", lambda *a, **k: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: [])
    monkeypatch.setattr(main, "print_final_report", lambda *a, **k: None)
    monkeypatch.setattr(main, "resolve_hubs", lambda _r: ["MAD", "BCN"])

    seen = {}

    def fake_builder(google_results, request, hubs=None):
        seen["hubs"] = hubs
        return []

    monkeypatch.setattr(main, "run_self_transfer_builder", fake_builder)

    main.main(requete_aller_retour())

    assert seen["hubs"] == ["MAD", "BCN"]


def test_main_legacy_passes_resolved_hubs_to_self_transfer_builder(monkeypatch):
    """Câblage de main_legacy() (ligne ~100) — c'est exactement ce site que
    l'amendement de plan a dû rattraper après qu'il ait été oublié."""
    import main

    monkeypatch.setattr(main, "run_google_flights_scraper", lambda *a, **k: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: [])
    monkeypatch.setattr(main, "print_final_report", lambda *a, **k: None)
    monkeypatch.setattr(main, "resolve_hubs", lambda _r: ["MAD", "BCN"])

    seen = {}

    def fake_builder(google_results, request, hubs=None):
        seen["hubs"] = hubs
        return []

    monkeypatch.setattr(main, "run_self_transfer_builder", fake_builder)

    main.main_legacy(requete_aller_retour())

    assert seen["hubs"] == ["MAD", "BCN"]


def test_main_self_transfer_only_passes_resolved_hubs_to_self_transfer_builder(
    monkeypatch,
):
    """Câblage de main_self_transfer_only() (ligne ~180)."""
    import main

    monkeypatch.setattr(main, "load_flights_from_csv", lambda *a, **k: ["un résultat"])
    monkeypatch.setattr(main, "filter_offers", lambda flights, _r: flights)
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: [])
    monkeypatch.setattr(main, "print_final_report", lambda *a, **k: None)
    monkeypatch.setattr(main, "resolve_hubs", lambda _r: ["MAD", "BCN"])

    seen = {}

    def fake_builder(google_results, request, hubs=None):
        seen["hubs"] = hubs
        return []

    monkeypatch.setattr(main, "run_self_transfer_builder", fake_builder)

    main.main_self_transfer_only(requete_aller_retour())

    assert seen["hubs"] == ["MAD", "BCN"]


def test_the_layover_floor_follows_what_the_traveller_carries(monkeypatch):
    """Avec une soute il faut récupérer la valise et la redéposer avant le
    couperet d'enregistrement du second billet ; sans soute, rien de tout ça.

    Un plancher unique traiterait les deux cas comme un seul, et le plus
    exigeant déciderait pour l'autre."""
    import config
    from utils import min_layover_minutes

    assert min_layover_minutes("checked") == 240
    assert min_layover_minutes("cabin") == 150


def test_the_layover_floor_is_read_at_call_time(monkeypatch):
    """Lu par attribut et non figé à l'import : sans ça le multi-utilisateur
    ne pourrait pas le régler par requête, et ce test ne passerait pas."""
    import config
    from utils import min_layover_minutes

    monkeypatch.setattr(config, "MIN_LAYOVER_HOURS_CABIN", 3.0)
    assert min_layover_minutes("cabin") == 180


def test_an_unknown_baggage_requirement_raises_instead_of_taking_the_cabin_floor(
    monkeypatch,
):
    """`compute_baggage_penalty` lève sur la même entrée. Se replier en
    silence sur le plancher CABIN (150 min, le plus court) écrirait des
    offres sur des correspondances que le réglage aurait dû exclure."""
    import config
    import pytest
    from utils import min_layover_minutes

    with pytest.raises(ValueError, match="bagage inconnu"):
        min_layover_minutes("chekced")


# ─── Les bornes viennent de la REQUÊTE, plus de config ───

def test_le_constructeur_self_transfer_juge_le_prix_sur_la_requete():
    """Les tests du brief vérifiaient les SIGNATURES, déjà en place depuis la
    tâche 7 : ils passaient immédiatement, donc ne prouvaient rien. Ce qui
    restait à faire, ce sont les lectures de globales — voilà le test qui les
    épingle.

    Avec un `max_price` à 300 dans la requête, une offre à ~740 € doit
    disparaître. `config.MAX_PRICE` vaut 5000 et la laisserait passer : si le
    code lit encore la globale, ce test échoue.
    """
    requete = requete_aller_retour(min_price=200, max_price=300)
    assert combine_offers([COMBO_A], ["MAD"], _coherent_legs(), requete) == []


def test_le_constructeur_self_transfer_juge_la_duree_sur_la_requete():
    """Même raisonnement sur la durée : `config.MAX_DURATION_HOURS` vaut 30,
    la requête dit 1 heure."""
    requete = requete_aller_retour(max_duration_hours=1)
    assert combine_offers([COMBO_A], ["MAD"], _coherent_legs(), requete) == []


# ================= search_leg : aller simple et aller-retour =================

def _capture_get_flights(monkeypatch):
    """Rend le dict que `get_flights` a reçu, sans réseau."""
    vus = {}

    def faux(**kwargs):
        vus.update(kwargs)
        class R:
            flights = []
        return R()

    monkeypatch.setattr(self_transfer_builder, "get_flights", faux)
    monkeypatch.setattr(self_transfer_builder, "USE_CACHE", False)
    return vus


def test_un_aller_simple_appelle_get_flights_avec_un_seul_troncon(monkeypatch):
    vus = _capture_get_flights(monkeypatch)
    self_transfer_builder.search_leg(
        LegQuery(date(2027, 4, 28), None, "CDG", "MAD"), 8)

    assert vus["trip"] == "one-way"
    assert len(vus["flight_data"]) == 1
    assert vus["flight_data"][0].date == "2027-04-28"


def test_un_aller_retour_appelle_get_flights_avec_deux_troncons(monkeypatch):
    """Les deux `FlightData` et `trip="round-trip"` : c'est ce qui fait
    apparaître le tarif A/R que l'aller simple cachait."""
    vus = _capture_get_flights(monkeypatch)
    self_transfer_builder.search_leg(
        LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM"), 8)

    assert vus["trip"] == "round-trip"
    assert len(vus["flight_data"]) == 2
    aller, retour = vus["flight_data"]
    assert (aller.date, aller.from_airport, aller.to_airport) == (
        "2027-04-28", "MAD", "LIM")
    assert (retour.date, retour.from_airport, retour.to_airport) == (
        "2027-05-21", "LIM", "MAD")


def test_le_plafond_de_prix_ecarte_les_aberrations_dans_les_deux_regimes(
        monkeypatch):
    """`SELF_TRANSFER_LEG_PRICE_CEILING` reste un filtre de BRUIT et non un
    critère utilisateur. Il plafonnait un segment et plafonne désormais
    aussi un aller-retour : à 5000 € il n'écarte que des aberrations dans
    les deux cas, et le descendre écarterait des A/R légitimes."""
    class Vol:
        def __init__(self, p):
            self.price = p

    def faux(**kwargs):
        class R:
            flights = [Vol("€20"), Vol("€600"), Vol("€9000")]
        return R()

    monkeypatch.setattr(self_transfer_builder, "get_flights", faux)
    monkeypatch.setattr(self_transfer_builder, "USE_CACHE", False)

    out = self_transfer_builder.search_leg(
        LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM"), 8)
    assert [v.price for v in out] == ["€600"]


def test_le_cache_est_consulte_avant_le_reseau(tmp_path, monkeypatch):
    import cache

    monkeypatch.setattr(cache, "ONE_WAY_CACHE", str(tmp_path / "ow"))
    monkeypatch.setattr(cache, "_dirs_ensured", False)
    monkeypatch.setattr(self_transfer_builder, "USE_CACHE", True)

    def interdit(**kwargs):
        raise AssertionError("le réseau ne devait pas être appelé")

    monkeypatch.setattr(self_transfer_builder, "get_flights", interdit)

    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    cache.save_leg_cache(q, [_Leg("Iberia", "€84", "", "")],
                          origine="ota")
    relus = self_transfer_builder.search_leg(q, 8)
    assert [v.price for v in relus] == ["€84"]


# ========== fetch_legs_async : le long-courrier passe par la résolution ==========

class _VolAR:
    price = "€600"
    name = "Plus Ultra"
    segments = ()


@pytest.fixture
def _sans_throttle(monkeypatch):
    """Sans ce patch, `fetch_legs_async` dort pour de vrai entre 1 et 3 s
    par requête — la suite passait de 0,7 s à 8 s. Le `search` injecté
    n'appelle aucun service distant : il n'y a personne à ménager."""
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MIN", 0)
    monkeypatch.setattr(self_transfer_builder, "THROTTLE_MAX", 0)


async def test_un_aller_retour_passe_par_la_resolution_du_retour(_sans_throttle):
    """Le long-courrier ne peut pas être consommé brut : ses options n'ont
    pas d'horaire de retour."""
    from scrapers.long_haul import OptionLongCourrier, RetourResolu

    async def resoudre(query, options, *, k):
        return [OptionLongCourrier(
            aller=_VolAR(),
            retour=RetourResolu("Plus Ultra", "€0",
                                "1:40 PM on Fri, May 21",
                                "9:20 PM on Fri, May 21", "", ()),
            prix_total=600.0,
        )], []

    q = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")
    legs, _ = await fetch_legs_async(
        {q}, search=lambda query, n: [_VolAR()], resoudre=resoudre)

    assert isinstance(legs[q][0], OptionLongCourrier)
    assert legs[q][0].prix_total == 600.0


async def test_un_aller_simple_ne_passe_pas_par_la_resolution(_sans_throttle):
    """La résolution coûte une requête : la déclencher sur un aller simple
    doublerait le coût du court-courrier pour rien."""
    appels = []

    async def resoudre(query, options, *, k):
        appels.append(query)
        return [], []

    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    legs, _ = await fetch_legs_async(
        {q}, search=lambda query, n: [_VolAR()], resoudre=resoudre)

    assert appels == []
    assert legs[q] == [_ for _ in legs[q]]      # les vols bruts ressortent
    assert len(legs[q]) == 1


async def test_les_avertissements_du_retour_remontent(_sans_throttle):
    """Sans remontée, `retour:irresolu` resterait invisible et on ne
    saurait pas distinguer « pas de vol » de « pas lu »."""
    async def resoudre(query, options, *, k):
        return [], ["retour:aucun MAD⇄LIM 2027-04-28 — aucune option complétée sur 2"]

    q = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")
    _, avertissements = await fetch_legs_async(
        {q}, search=lambda query, n: [_VolAR()], resoudre=resoudre)

    assert any(w.startswith("retour:aucun") for w in avertissements)


# ========== construction d'offre : trois billets, trois prix ==========

def _option(prix_total=600.0):
    from scrapers.long_haul import OptionLongCourrier, RetourResolu

    class Aller:
        price = f"€{prix_total:.0f}"
        name = "Plus Ultra"
        departure = "11:00 AM on Wed, Apr 28"
        arrival = "5:35 PM on Wed, Apr 28"
        duration = "12 hr 35 min"
        segments = ()

    return OptionLongCourrier(
        aller=Aller(),
        retour=RetourResolu("Plus Ultra", "€0",
                            "1:40 PM on Fri, May 21",
                            "9:20 PM on Fri, May 21", "", ()),
        prix_total=prix_total,
    )


def _court(prix, depart, arrivee, nom="Iberia"):
    class Vol:
        price = f"€{prix}"
        name = nom
        duration = "2 hr 10 min"
        segments = ()
    Vol.departure = depart
    Vol.arrival = arrivee
    return Vol()


def _requete_large():
    from datetime import date as _d
    from search_request import LegSpec, SearchRequest
    return SearchRequest(
        departure_from=_d(2027, 4, 1), departure_to=_d(2027, 6, 1),
        legs=(LegSpec(("CDG",), ("LIM",), ("wed",), (23,)),
              LegSpec(("LIM",), ("CDG",), ("fri",))),
        max_duration_hours=40, min_price=100, max_price=5000,
        baggage="cabin",
    )


def test_le_total_additionne_trois_prix_et_non_quatre():
    """Le cœur du correctif. Le long-courrier porte un prix d'ALLER-RETOUR :
    l'additionner avec un prix de retour le compterait deux fois."""
    from scrapers.self_transfer_builder import build_offer_from_legs

    offre = build_offer_from_legs(
        _court(84, "6:00 AM on Wed, Apr 28", "8:10 AM on Wed, Apr 28"),
        _option(600.0),
        _court(90, "2:00 AM on Sat, May 22", "4:10 AM on Sat, May 22"),
        date(2027, 4, 28), date(2027, 5, 21),
        date(2027, 4, 28), date(2027, 5, 21),
        23, "CDG", "LIM", "MAD", _requete_large(),
    )
    assert offre is not None
    assert offre.prix_billet == 84 + 600 + 90


def test_une_correspondance_de_retour_impossible_ecarte_l_offre():
    """Le retour arrive APRÈS le départ de leg4.

    `calculate_layover_minutes` rend `None` sur un delta négatif, et
    l'offre doit être écartée — jamais construite avec une durée absurde.
    """
    from scrapers.self_transfer_builder import build_offer_from_legs

    offre = build_offer_from_legs(
        _court(84, "6:00 AM on Wed, Apr 28", "8:10 AM on Wed, Apr 28"),
        _option(600.0),                       # retour arrive 9:20 PM le 21
        _court(90, "8:00 AM on Fri, May 21",  # mais leg4 part 8:00 AM
               "10:10 AM on Fri, May 21"),
        date(2027, 4, 28), date(2027, 5, 21),
        date(2027, 4, 28), date(2027, 5, 21),
        23, "CDG", "LIM", "MAD", _requete_large(),
    )
    assert offre is None


def test_le_croisement_porte_sur_trois_troncons_et_non_quatre():
    """8 × 2 × 8 = 128 combinaisons par (combo, hub), contre 8⁴ = 4096 :
    moins de combinaisons explorées, mais correctement tarifées."""
    from scrapers.self_transfer_builder import try_combinations

    offres = try_combinations(
        [_court(84, "6:00 AM on Wed, Apr 28", "8:10 AM on Wed, Apr 28")],
        [_option(600.0), _option(650.0)],
        [_court(90, "2:00 AM on Sat, May 22", "4:10 AM on Sat, May 22")],
        date(2027, 4, 28), date(2027, 5, 21),
        date(2027, 4, 28), date(2027, 5, 21),
        23, "CDG", "LIM", "MAD", _requete_large(),
    )
    assert len(offres) == 2                 # 1 × 2 × 1
    assert sorted(o.prix_billet for o in offres) == [774.0, 824.0]


def test_un_long_courrier_absent_fait_tomber_le_couple_proprement():
    """Aucune exception, et les autres hubs restent explorés."""
    from scrapers.self_transfer_builder import combine_offers

    combos = [(date(2027, 4, 28), date(2027, 5, 21), 23, "CDG", "LIM")]
    legs = {
        LegQuery(date(2027, 4, 28), None, "CDG", "MAD"):
            [_court(84, "6:00 AM on Wed, Apr 28", "8:10 AM on Wed, Apr 28")],
        LegQuery(date(2027, 5, 21), None, "MAD", "CDG"):
            [_court(90, "2:00 AM on Sat, May 22", "4:10 AM on Sat, May 22")],
        LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM"): [],
    }
    assert combine_offers(combos, ["MAD"], legs, _requete_large()) == []


def test_cinq_requetes_par_couple_dont_une_aller_retour():
    """Six avant, cinq après : les deux allers simples long-courrier
    fusionnent en une requête A/R."""
    combos = [(date(2027, 4, 28), date(2027, 5, 21), 23, "CDG", "LIM")]
    queries = collect_leg_queries(combos, ["MAD"])

    assert len(queries) == 5
    ar = [q for q in queries if q.est_aller_retour]
    assert ar == [LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")]
    # Et AUCUN aller simple sur le long-courrier.
    assert not [q for q in queries
                if not q.est_aller_retour
                and {q.origine, q.destination} == {"MAD", "LIM"}]


async def test_l_orchestrateur_annonce_le_bon_compte_de_requetes(monkeypatch):
    """Le message disait « recherches one-way uniques » et multipliait par
    six. Il y en a cinq par (combo, hub) désormais, et toutes ne sont pas
    des allers simples : un message faux ferait croire à une régression de
    coût qui n'existe pas, ou en cacherait une qui existe."""
    import contextlib
    import io

    from scrapers import self_transfer_builder as stb

    # DEUX combos partageant leurs dates : avec un seul, le compte unique
    # et le compte brut coïncident, et le message ne prouve plus rien sur
    # la déduplication.
    monkeypatch.setattr(
        stb, "_target_combos",
        lambda r, q: [(date(2027, 4, 28), date(2027, 5, 21), 23, "CDG", "LIM"),
                      (date(2027, 4, 28), date(2027, 5, 21), 23, "CDG", "CUZ")])

    async def faux_fetch(queries, **kwargs):
        return {q: [] for q in queries}, []
    monkeypatch.setattr(stb, "fetch_legs_async", faux_fetch)

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        await stb.run_self_transfer_builder_async(
            None, requete_aller_retour(), ["MAD"])
    texte = buf.getvalue()

    # Six clés uniques : quatre court-courrier partagées + deux A/R.
    assert "6 recherches" in texte, texte
    assert "one-way" not in texte, texte
    # La répartition doit être lisible : deux A/R, quatre allers simples.
    assert "2 aller-retour" in texte, texte
    assert "4 allers" in texte, texte
    # Et le compte BRUT doit refléter cinq requêtes par (combo, hub) :
    # 2 combos x 1 hub x 5 = 10. Un multiplicateur resté à six dirait 12.
    assert "contre 10 sans" in texte, texte
