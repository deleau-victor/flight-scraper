"""Orchestration de l'enrichissement — transport injecté, aucun réseau."""
import inspect
from pathlib import Path

import pytest

from models import FlightOffer
from scrapers.booking_enrichment import (
    enrich_offer_async, enrich_offers_async, outbound_segments_field,
    self_transfer_segments_field,
)
from scrapers.booking_panel import SegmentRef, TfsLeg

FIXTURES = Path(__file__).parent / "fixtures"
D1, D2 = "2027-04-28", "2027-05-21"

OUT_LEG = TfsLeg(
    date=D1, from_iata="MAD", to_iata="LIM",
    segments=(SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                         number="301", date=D1),),
)
VY_LEG = TfsLeg(
    date=D1, from_iata="CDG", to_iata="MAD",
    segments=(SegmentRef(from_iata="CDG", to_iata="MAD", carrier="VY",
                         number="8472", date=D1),),
)
VY_BACK_LEG = TfsLeg(
    date=D2, from_iata="MAD", to_iata="CDG",
    segments=(SegmentRef(from_iata="MAD", to_iata="CDG", carrier="VY",
                         number="8473", date=D2),),
)
# Un billet seul qui part de CDG et y revient : la seule chaîne à un billet
# que la garde de `self_transfer_legs` laisse passer (offre CDG→CDG).
LOOP_LEG = TfsLeg(
    date=D1, from_iata="CDG", to_iata="CDG",
    segments=(SegmentRef(from_iata="CDG", to_iata="MAD", carrier="VY",
                         number="8472", date=D1),
              SegmentRef(from_iata="MAD", to_iata="CDG", carrier="VY",
                         number="8473", date=D1)),
)
CDG_MAD = dict(from_airport="CDG", to_airport="MAD")
CDG_CDG = dict(from_airport="CDG", to_airport="CDG")
#: La capture du dépôt est le gabarit APPAUVRI (elle porte `div.UUyzUc`).
#: Depuis que `fetch_panel_async` rejoue sur ce marqueur, l'utiliser telle
#: quelle ferait trois tentatives par lecture et fausserait tout comptage
#: de fetchs. Ces tests mesurent des comptes de BILLETS, pas la variance
#: de template : on neutralise donc le marqueur. La reprise a ses propres
#: tests dans `test_panneau_reprise.py`.
PANEL_HTML = (FIXTURES / "booking_panel_vendors.html").read_text(
    encoding="utf-8").replace("UUyzUc", "AnvSgb")
RETURN_HTML = (FIXTURES / "booking_return_options.html").read_text(encoding="utf-8")


def offer(**overrides):
    base = dict(
        source="google_flights", depart_date=D1, depart_jour="Wed",
        retour_date=D2, retour_jour="Fri", nuits=23,
        from_airport="MAD", to_airport="LIM",
        prix_billet=676.0, prix_str="€676", compagnies="Plus Ultra",
        escale="Nonstop", duree_min=730, duree_fmt="12h10", nb_escales=0,
        score=676.0,
    )
    base.update(overrides)
    return FlightOffer(**base)


def _router(mapping, default=None):
    """Rend une page selon l'endpoint demandé, et compte les appels."""
    calls = []

    async def fetch(url, ready):
        calls.append(url)
        for fragment, page in mapping.items():
            if fragment in url:
                return page
        if default is None:
            raise AssertionError(f"URL inattendue : {url}")
        return default

    fetch.calls = calls
    return fetch


async def _no_throttle() -> None:
    """Neutralise la temporisation de production : un test unitaire ne dort pas."""


async def test_a_round_trip_offer_takes_two_fetches():
    """Épinglage puis panneau : deux fetchs, zéro clic."""
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    enriched, warnings = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG),
              prix_billet=571.0),   # équivalence : la normale
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert len(fetch.calls) == 2
    assert "/search?" in fetch.calls[0]
    assert "/booking?" in fetch.calls[1]
    assert enriched.prix_reservable == 571.0
    assert warnings == ()


async def test_a_one_way_ticket_takes_a_single_fetch():
    """Un one-way est déjà complet : pas d'étape d'épinglage."""
    fetch = _router({"/booking?": PANEL_HTML})
    enriched, warnings = await enrich_offer_async(
        offer(segments=self_transfer_segments_field([[LOOP_LEG]]),
              self_transfer=True, prix_billet=571.0, **CDG_CDG),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert len(fetch.calls) == 1
    assert "/booking?" in fetch.calls[0]
    assert enriched.prix_reservable == 571.0
    assert warnings == ()


async def test_a_self_transfer_fetches_one_panel_per_ticket():
    fetch = _router({"/booking?": PANEL_HTML})
    enriched, _ = await enrich_offer_async(
        offer(segments=self_transfer_segments_field([[VY_LEG], [VY_BACK_LEG]]),
              self_transfer=True, **CDG_MAD),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert len(fetch.calls) == 2
    assert enriched.prix_reservable == 1142.0      # 571 + 571
    assert enriched.vendeur == "lastminute.com + lastminute.com"


async def test_a_dropped_vendor_row_warns_but_still_enriches():
    """C2 : une ligne perdue en silence par `parse_booking_options` ne doit
    pas disparaître aussi en silence ici. `panel:no-vendors` ne se déclenche
    pas (3 options restent) ; le panneau reste exploitable, mais la perte
    doit être nommée dans les avertissements."""
    html = PANEL_HTML.replace('class="AovMJd"', 'class="PasUnLibelle"', 1)
    fetch = _router({"/booking?": html})
    enriched, warnings = await enrich_offer_async(
        offer(segments=self_transfer_segments_field([[LOOP_LEG]]),
              self_transfer=True, **CDG_CDG),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert enriched.vendeur != ""                      # exploitable malgré la perte
    assert any("rows-dropped" in w for w in warnings)


async def test_a_partially_read_self_transfer_keeps_the_displayed_price():
    """LA règle qui compte. Sommer 3 panneaux sur 4 rendrait l'offre
    artificiellement moins chère et la ferait remonter à tort."""
    seen = {}

    async def fetch(url, ready):
        # Le SECOND BILLET est illisible, pas le second APPEL. Depuis que
        # `fetch_panel_async` rejoue les timeouts, compter les appels
        # ferait réussir le billet à la troisième tentative et changerait
        # la prémisse du test. On distingue donc par l'URL — chaque billet
        # a son `tfs`, et la reprise redemande la MÊME.
        premier = seen.setdefault("premier", url)
        if url != premier:
            raise TimeoutError("second billet illisible")
        return PANEL_HTML

    original = offer(
        segments=self_transfer_segments_field([[VY_LEG], [VY_BACK_LEG]]),
        self_transfer=True, prix_billet=900.0, **CDG_MAD,
    )
    enriched, warnings = await enrich_offer_async(
        original, locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert enriched.prix_reservable == 900.0
    assert enriched.vendeur == ""
    assert any("1/2" in w for w in warnings)


async def test_a_non_pinnable_offer_is_not_fetched_at_all():
    fetch = _router({}, default="<div></div>")
    enriched, warnings = await enrich_offer_async(
        offer(segments=""), locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert fetch.calls == []
    assert enriched.prix_reservable == 676.0
    assert any("not-pinnable" in w for w in warnings)


async def test_a_failed_pinning_step_is_named_distinctly():
    """« retour introuvable » n'est pas « panneau vide » : confondre les deux
    masquerait un changement de DOM derrière un problème réseau."""
    fetch = _router({"/search?": "<div></div>", "/booking?": PANEL_HTML})
    _, warnings = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert any("return-segments" in w for w in warnings)


async def test_a_raising_pinning_fetch_degrades_only_that_offer():
    """Une exception à l'épinglage ne doit pas emporter le lot.

    Cause distincte de `return-segments:empty` : là la page répondait mais
    sans retour exploitable ; ici le fetch a levé.
    """
    calls = {"n": 0}

    async def fetch(url, ready):
        calls["n"] += 1
        if "/search?" in url:
            raise TimeoutError("épinglage injoignable")
        return PANEL_HTML

    _, warnings = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert any("pin:exception:TimeoutError: épinglage injoignable" in w for w in warnings)
    assert not any("return-segments:empty" in w for w in warnings)


# ─── le retour découvert doit couvrir le tronçon demandé, pas un bond ───

#: Un seul candidat, retour LIM→BOG — alors que le tronçon demandé par
#: `tickets_for_offer` (OUT_LEG est MAD→LIM) est LIM→MAD. Même forme que la
#: fixture `booking_return_options.html` (1 seule ligne, régime du
#: raccourci « un seul candidat » de `resolve_return_segments_async`), mais
#: avec un segment qui ne va pas jusqu'à MAD : c'est le cas réel observé en
#: run (CDG→LIM, retour via Bogotá par Avianca).
_MISMATCHED_RETURN_HTML = """
<div jsname="IWWDBc"><ul class="Rk10dc">
  <li class="pIav2d"><div class="YMlIz FpEdX">€900</div>
    <div data-travelimpactmodelwebsiteurl="x?itinerary=LIM-BOG-AV-50-20270521"></div></li>
</ul></div>
"""


async def test_a_mismatched_return_segment_is_not_sent_to_the_panel_fetch():
    """Le point entier du correctif : ne pas brûler les 30 s du timeout de
    panneau sur un `tfs` dont on sait déjà, avant de le construire, qu'il
    est auto-contradictoire. Un seul fetch doit avoir lieu — l'épinglage —
    et aucun vers `/booking?`."""
    fetch = _router({"/search?": _MISMATCHED_RETURN_HTML, "/booking?": PANEL_HTML})
    _, warnings = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert len(fetch.calls) == 1
    assert "/search?" in fetch.calls[0]
    assert any("return-segments:mismatch" in w for w in warnings)


async def test_a_mismatched_return_segment_names_what_was_asked_and_received():
    """Le message doit porter de quoi diagnostiquer : les deux bouts du
    tronçon demandé (LIM→MAD ici) ET le segment partiel reçu (LIM→BOG,
    AV50) — sans ça, l'avertissement est aussi indiagnosticable que le
    `panel:exception:TimeoutError` qu'il remplace."""
    fetch = _router({"/search?": _MISMATCHED_RETURN_HTML, "/booking?": PANEL_HTML})
    _, warnings = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    warning = next(w for w in warnings if "return-segments:mismatch" in w)
    assert "LIM→MAD" in warning        # tronçon demandé
    assert "LIM→BOG" in warning        # segment reçu
    assert "AV50" in warning           # vol reçu


async def test_a_mismatched_return_segment_is_named_distinctly_from_empty():
    """`return-segments:mismatch` et `return-segments:empty` sont deux
    causes distinctes (page sans ligne utilisable vs. ligne reçue mais hors
    tronçon) : les confondre masquerait laquelle s'est produite, même
    discipline que `test_a_raising_pinning_fetch_degrades_only_that_offer`
    pour pin:exception vs. return-segments:empty."""
    fetch = _router({"/search?": _MISMATCHED_RETURN_HTML, "/booking?": PANEL_HTML})
    _, warnings = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert any("return-segments:mismatch" in w for w in warnings)
    assert not any("return-segments:empty" in w for w in warnings)


async def test_a_correctly_spanning_return_segment_still_enriches():
    """Garde non-régression : le contrôle manuel de ce run a confirmé qu'un
    `tfs` nonstop correctement épinglé rend bien 4 vendeurs. La nouvelle
    validation ne doit pas rejeter à tort un retour qui couvre son tronçon
    de bout en bout (LIM→MAD ici, via `booking_return_options.html`)."""
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    enriched, warnings = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert len(fetch.calls) == 2
    assert "/booking?" in fetch.calls[1]
    assert enriched.prix_reservable == 571.0
    assert not any("return-segments:mismatch" in w for w in warnings)




async def test_une_offre_sans_panneau_est_conservee_sur_son_prix_affiche():
    """Un panneau illisible ne doit pas EFFACER l'offre.

    Ce test remplace `test_enrich_offers_returns_only_enriched_offers`, qui
    affirmait l'inverse — « ne rendre que les offres enrichies » — au motif
    que mêler prix affichés et prix réservables rendrait le classement
    malhonnête. L'argument était juste sur la provenance et faux sur la
    conclusion, et le run d'intégration du 2026-10-17 a montré le prix de
    l'erreur : 23 panneaux échoués sur 25, et un classement final de DEUX
    offres sur 55.

    Ce qui sauve l'honnêteté sans perdre les offres : une offre non
    enrichie est classée sur son prix AFFICHÉ, c'est-à-dire sur son pire
    cas. Elle ne peut donc être que sous-estimée, jamais survendue — le
    biais penche du côté qui ne trompe pas. Et la provenance reste lisible,
    puisque `prix_reservable == 0` signale « aucun panneau lu ».
    """
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    offers = [
        offer(segments=outbound_segments_field(OUT_LEG), score=600.0, prix_billet=600.0),
        offer(segments="", score=610.0, prix_billet=610.0),
    ]
    enriched, _ = await enrich_offers_async(
        offers, locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    # Les DEUX sont rendues, et non la seule qui portait un vendeur.
    assert len(enriched) == 2
    # Celle qu'on a su lire porte son prix réservable et son vendeur.
    lue = [o for o in enriched if o.vendeur]
    assert len(lue) == 1 and lue[0].prix_reservable > 0
    # L'autre est là aussi. Sa provenance se lit sur `vendeur`, VIDE, et
    # non sur `prix_reservable` : la convention du module est que le prix
    # affiché est RECOPIÉ dans le champ réservable quand aucun panneau n'a
    # pu être lu (c'est le sens de l'avertissement « prix affiché
    # conservé »). `prix_reservable == 0` ne signale donc pas « non lu »
    # sur ce chemin, et c'est `vendeur` qui porte l'information.
    muette = [o for o in enriched if not o.vendeur]
    assert len(muette) == 1
    assert muette[0].prix_billet == 610.0
    assert muette[0].prix_reservable == 610.0   # recopié, pas négocié
    # Et son classement se fait bien sur ce prix affiché, donc sur son pire
    # cas : elle ne peut pas doubler une offre dont la remise est prouvée.
    assert muette[0].score >= lue[0].score


async def test_one_failing_finalist_does_not_discard_the_others():
    """Le cœur du correctif : un finaliste qui lève laisse les autres enrichis.

    Sans `return_exceptions=True`, `asyncio.gather` propageait et les 24 autres
    finalistes perdaient leur enrichissement déjà réussi.
    """
    async def fetch(url, ready):
        if "BROKEN" in url:
            raise RuntimeError("boom")
        return RETURN_HTML if "/search?" in url else PANEL_HTML

    good = offer(segments=outbound_segments_field(OUT_LEG), score=600.0,
                 prix_billet=600.0)
    # Un `segments` malformé fait lever `parse_segment_refs_field` dans
    # `tickets_for_offer`, donc AVANT tout fetch : c'est le chemin que la
    # couche 2 protège, et que la couche 1 ne voit pas.
    broken = offer(segments="PAS-UN-SEGMENT", score=610.0, prix_billet=610.0)

    enriched, warnings = await enrich_offers_async(
        [good, broken], locale="en-US", requirement="checked",
        fetch=fetch, throttle=_no_throttle,
    )
    assert len(enriched) == 1
    assert enriched[0].prix_reservable == 571.0
    assert any("offer:exception:" in w for w in warnings)


async def test_offer_exception_warning_keeps_the_message_and_the_traceback():
    """I2 : `{type(result).__name__}` seul ne pointe vers rien — à
    BOOKING_PANEL_TOP_N=25, ça fait 25 lignes `ValueError` identiques. Le
    message ET un traceback complet doivent survivre, puisque c'est le SEUL
    tag qui signifie « bug de code » plutôt que « réseau »."""
    broken = offer(segments="PAS-UN-SEGMENT", score=610.0, prix_billet=610.0)

    enriched, warnings = await enrich_offers_async(
        [broken], locale="en-US", requirement="checked",
        fetch=_router({}), throttle=_no_throttle,
    )
    assert enriched == []
    warning = next(w for w in warnings if "offer:exception:" in w)
    assert "not enough values to unpack" in warning       # le message de l'exception
    assert "parse_segment_refs_field" in warning           # preuve que c'est un traceback



async def test_the_real_throttle_is_the_default():
    """Sans ce test, supprimer la temporisation de production passerait
    inaperçu : tous les autres tests l'ont justement neutralisée.

    On ne mesure pas une durée — ce serait fragile et lent. On vérifie que le
    défaut du paramètre EST la fonction de production.
    """
    from scrapers.booking_enrichment import _real_throttle, enrich_offers_async

    signature = inspect.signature(enrich_offers_async)
    assert signature.parameters["throttle"].default is _real_throttle


def test_the_real_throttle_is_also_the_default_of_enrich_offer_async():
    """Même garde-fou que ci-dessus, mais sur `enrich_offer_async` (I3) :
    c'est désormais LUI qui attend entre les fetchs, pas `enrich_offers_async`."""
    from scrapers.booking_enrichment import _real_throttle, enrich_offer_async

    signature = inspect.signature(enrich_offer_async)
    assert signature.parameters["throttle"].default is _real_throttle


# ─── I3 : la temporisation s'applique à CHAQUE fetch, pas une fois par offre ───

async def test_throttle_is_awaited_before_each_fetch_of_a_round_trip():
    """Un aller-retour émet 2 fetchs (épinglage puis panneau). Avant I3, la
    seule pause avait lieu une fois par offre dans `enrich_offers_async` :
    ce test échoue si `await throttle()` ne descend pas jusqu'à CHAQUE fetch
    de `enrich_offer_async`."""
    calls = {"n": 0}

    async def counting_throttle():
        calls["n"] += 1

    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=counting_throttle,
    )
    assert calls["n"] == 2


async def test_throttle_is_awaited_once_per_self_transfer_ticket():
    """4 billets self-transfer → jusqu'à 4 fetchs, jusqu'à 4 pauses — pas 1."""
    calls = {"n": 0}

    async def counting_throttle():
        calls["n"] += 1

    fetch = _router({"/booking?": PANEL_HTML})
    await enrich_offer_async(
        offer(segments=self_transfer_segments_field([[VY_LEG], [VY_BACK_LEG]]),
              self_transfer=True, **CDG_MAD),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=counting_throttle,
    )
    assert calls["n"] == 2       # 2 billets ici, 2 fetchs


async def test_throttle_passed_to_enrich_offers_async_reaches_every_fetch():
    """Le risque exact que la revue signale : si `one()` ne transmettait pas
    `throttle` jusqu'à `enrich_offer_async`, celui-ci retomberait sur SON
    PROPRE défaut `_real_throttle` et la suite redeviendrait lente — sans
    qu'aucun test qui neutralise juste la temporisation ne le voie, puisque
    `_no_throttle` ne dort déjà pas."""
    calls = {"n": 0}

    async def counting_throttle():
        calls["n"] += 1

    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    await enrich_offers_async(
        [offer(segments=outbound_segments_field(OUT_LEG))], locale="en-US", requirement="checked", fetch=fetch,
        throttle=counting_throttle,
    )
    assert calls["n"] == 2


# ─── I2 : échouer avant le premier fetch, pas après ~50 ───

async def test_an_unknown_requirement_fails_before_any_fetch():
    fetch = _router({})      # AssertionError si jamais appelé

    with pytest.raises(ValueError, match="BAGGAGE_REQUIREMENT"):
        await enrich_offers_async(
            [offer(segments=outbound_segments_field(OUT_LEG))], locale="en-US", requirement="Checked",
            fetch=fetch, throttle=_no_throttle,
        )
    assert fetch.calls == []


async def test_an_unsupported_locale_fails_before_any_fetch():
    fetch = _router({})

    with pytest.raises(ValueError, match="BOOKING_PANEL_LOCALE"):
        await enrich_offers_async(
            [offer(segments=outbound_segments_field(OUT_LEG))], locale="fr-FR", requirement="checked",
            fetch=fetch, throttle=_no_throttle,
        )
    assert fetch.calls == []


# ─── avertissements que seule cette couche peut émettre ───

def test_baggage_unknown_warning_quotes_the_raw_text():
    # Sans le texte brut, un changement de formulation cote Google rendrait la
    # penalite de soute silencieusement inoperante.
    from scrapers.booking_enrichment import baggage_unknown_warning
    from scrapers.booking_panel import (
        BaggageAllowance, BookingOption, BookingPanel,
    )

    panel = BookingPanel(
        options=(BookingOption(vendor="X", price=1.0, is_airline=False),),
        baggage=BaggageAllowance(carry_on=-1, checked=-1,
                                 raw="Baggage policy varies by fare"),
    )
    warning = baggage_unknown_warning(offer(), [panel])
    assert warning is not None
    assert "Baggage policy varies by fare" in warning


def test_baggage_unknown_warning_is_silent_on_a_known_allowance():
    from scrapers.booking_enrichment import baggage_unknown_warning
    from scrapers.booking_panel import (
        BaggageAllowance, BookingOption, BookingPanel,
    )

    panel = BookingPanel(
        options=(BookingOption(vendor="X", price=1.0, is_airline=False),),
        baggage=BaggageAllowance(carry_on=1, checked=1, raw="1 free carry-on"),
    )
    assert baggage_unknown_warning(offer(), [panel]) is None


async def test_enrich_offer_reports_an_unknown_allowance():
    from scrapers.booking_panel import PANEL_READY  # noqa: F401

    html = PANEL_HTML.replace("1st checked bag free", "Baggage policy varies")
    fetch = _router({"/search?": RETURN_HTML, "/booking?": html})
    _, warnings = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert any("Baggage policy varies" in w for w in warnings)


async def test_enrich_offers_is_sorted_on_the_bookable_score():
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    offers = [
        offer(segments=outbound_segments_field(OUT_LEG), score=s, prix_billet=s)
        for s in (700.0, 600.0)
    ]
    enriched, _ = await enrich_offers_async(
        offers, locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert [o.score for o in enriched] == sorted(o.score for o in enriched)


async def test_the_resolved_return_is_kept_on_the_enriched_offer():
    """Le retour découvert pendant l'enrichissement était jeté avec la
    variable locale ; le fetch a pourtant déjà été payé."""
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    enriched, _ = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert enriched.segments_retour == "LIM-MAD-PU-302-20270521"
    assert "/travel/flights/booking" in enriched.booking_url


async def test_a_return_known_from_an_earlier_run_is_neither_refetched_nor_erased():
    """Le `or offer.segments_retour` : ce run n'a pas eu à résoudre le retour,
    il ne doit pas pour autant l'effacer. Valeur volontairement différente
    de celle de RETURN_HTML pour que la conservation soit discriminante."""
    fetch = _router({"/booking?": PANEL_HTML})
    known = "LIM-MAD-PU-999-20270521"
    enriched, _ = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG), segments_retour=known),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert len(fetch.calls) == 1 and "/booking?" in fetch.calls[0]
    assert enriched.segments_retour == known


async def test_a_partial_outbound_is_announced_and_never_priced():
    """Jamais TARIFÉ : aucun panneau lu pour un vol qu'on ne peut épingler.

    Depuis le filet (spec §4, troisième temps), une page de RECHERCHE part
    pour tenter de résoudre la chaîne — c'est son objet. L'assertion porte
    donc sur ce que ce test protège vraiment : aucun `/booking?`, donc aucun
    prix lu sur un itinéraire différent de celui qu'on a classé.
    """
    fetch = _router({}, default="<html></html>")
    enriched, warnings = await enrich_offer_async(
        offer(segments="MAD-BOG-AV-51-20270428"),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert not any("/booking?" in u for u in fetch.calls), fetch.calls
    # Le filet de PRODUCTION (`resoudre_chaine=None`) : sans cette ligne,
    # retirer `or _filet_de_production(fetch)` laissait tous les tests verts
    # — revue du 2026-11-06, Importante 7.
    assert any("/search?" in u for u in fetch.calls), fetch.calls
    assert any(w.startswith("not-pinnable") for w in warnings)
    assert enriched.prix_reservable == enriched.prix_billet


# ─── la raison, portée par l'offre ───

REAL_CHAIN = self_transfer_segments_field([
    [VY_LEG], [OUT_LEG],
    [TfsLeg(date=D2, from_iata="LIM", to_iata="MAD", segments=(
        SegmentRef(from_iata="LIM", to_iata="MAD", carrier="PU",
                   number="302", date=D2),))],
    [TfsLeg(date=D2, from_iata="MAD", to_iata="CDG", segments=(
        SegmentRef(from_iata="MAD", to_iata="CDG", carrier="VY",
                   number="8473", date=D2),))],
])


async def test_a_not_pinnable_offer_carries_its_stage():
    fetch = _router({})
    enriched, warnings = await enrich_offer_async(
        offer(segments=""), locale="en-US", requirement="checked",
        fetch=fetch, throttle=_no_throttle,
    )
    assert enriched.enrichment_stage.startswith("not-pinnable:")
    assert enriched.enrichment_stage == warnings[0]
    assert fetch.calls == []


async def test_a_chain_that_never_reaches_the_destination_is_not_priced():
    """Une chaîne CDG→MAD→CDG sur une offre classée CDG→LIM décrit un autre
    voyage : aucun PANNEAU lu, et la raison est annoncée.

    Le filet dépense une page de recherche pour tenter de résoudre — c'est son
    objet. Ce qui reste interdit, et que ce test garde, c'est de LIRE UN PRIX
    sur cet autre voyage."""
    other_trip = self_transfer_segments_field([
        [VY_LEG],
        [TfsLeg(date=D2, from_iata="MAD", to_iata="CDG", segments=(
            SegmentRef(from_iata="MAD", to_iata="CDG", carrier="VY",
                       number="8473", date=D2),))],
    ])
    fetch = _router({}, default="<html></html>")
    enriched, _ = await enrich_offer_async(
        offer(segments=other_trip, self_transfer=True,
              from_airport="CDG", to_airport="LIM"),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert not any("/booking?" in u for u in fetch.calls), fetch.calls
    assert enriched.prix_reservable == enriched.prix_billet
    assert enriched.enrichment_stage.startswith("not-pinnable:")


async def test_a_partial_read_carries_one_aggregate_stage_not_the_causes():
    """Quatre billets, deux échecs de causes différentes : une seule étiquette
    agrégée sur l'offre ; les causes restent dans `warnings`."""
    seen = {"n": 0}

    async def fetch(url, ready):
        seen["n"] += 1
        if seen["n"] == 1:
            return "<html></html>"
        if seen["n"] == 2:
            raise RuntimeError("boom")
        return PANEL_HTML

    enriched, warnings = await enrich_offer_async(
        offer(segments=REAL_CHAIN, self_transfer=True,
              from_airport="CDG", to_airport="LIM"),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert enriched.enrichment_stage.startswith("partial:2/4")
    assert enriched.enrichment_stage == warnings[-1]
    assert len(warnings) >= 3        # deux causes, plus l'agrégat


async def test_a_fully_read_offer_is_ok():
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    enriched, warnings = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG),
              prix_billet=571.0),   # équivalence : la normale
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert enriched.enrichment_stage == "ok"
    assert warnings == ()          # « ok » veut dire sans perte annoncée


async def test_a_panel_read_with_a_dropped_vendor_row_is_degraded_not_ok():
    """Lue, mais une ligne vendeur perdue : « ok » serait un mensonge."""
    html = PANEL_HTML.replace('class="AovMJd"', 'class="PasUnLibelle"', 1)
    fetch = _router({"/booking?": html})
    enriched, warnings = await enrich_offer_async(
        offer(segments=self_transfer_segments_field([[LOOP_LEG]]),
              self_transfer=True, **CDG_CDG),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert enriched.vendeur != ""
    assert enriched.enrichment_stage == "degraded:1/1 billets"
    assert any("rows-dropped" in w for w in warnings)


async def test_le_classement_est_retrie_apres_enrichissement():
    """L'enrichissement change les rangs, donc le tri final est obligatoire.

    Le tri ne s'observe PAS sur une liste finalistes-puis-reste : celle-ci
    est déjà croissante, puisque la coupe sélectionne les scores les plus
    bas. Il faut qu'un finaliste DOUBLE un finaliste mieux classé que lui
    au départ — ce qui est précisément le cas réel qui motive toute la
    passe : l'offre qui décroche son tarif OTA passe devant celle dont le
    panneau n'a pas pu être lu.

    Montage : A part à 600 € sans segments (donc aucun panneau possible,
    il reste à 600) et B part à 700 € avec segments (son panneau le ramène
    à 571). `asyncio.gather` les rend dans l'ordre d'entrée, soit
    [600, 571] — inversé. Sans le tri, le « TOP 30 » mentirait.
    """
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    offers = [
        offer(segments="", score=600.0, prix_billet=600.0),
        offer(segments=outbound_segments_field(OUT_LEG), score=700.0,
              prix_billet=700.0),
    ]
    enriched, _ = await enrich_offers_async(
        offers, locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert len(enriched) == 2
    scores = [o.score for o in enriched]
    # B (571, enrichi) doit précéder A (600, non lu) : l'inversion est le
    # comportement attendu, pas un effet de bord.
    assert scores == [571.0, 600.0], scores
    assert enriched[0].vendeur and not enriched[1].vendeur


async def test_un_journal_playwright_ne_noie_pas_l_avertissement():
    """Le câblage de `_cause_courte` sur `pin:exception`.

    Sans lui, les 25 finalistes du run du 2026-10-17 ont craché chacun
    vingt-cinq lignes de journal de navigateur : 500 lignes de plomberie
    pour trois lignes de résultat. Le test épingle le câblage, pas
    seulement l'helper — c'est la différence entre « la fonction existe »
    et « la fonction est appelée ».
    """
    bavard = (
        "BrowserType.launch_persistent_context: Failed to launch the browser "
        "process.\nBrowser logs:\n\n<launching> /home/x/firefox -headless\n"
        "<launched> pid=260153\n[pid=260153][err] *** You are running in "
        "headless mode.\n[pid=260153] <gracefully close end>"
    )

    async def fetch(url, ready):
        if "/search?" in url:
            raise RuntimeError(bavard)
        return PANEL_HTML

    _, warnings = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    pin = [w for w in warnings if w.startswith("pin:exception:")]
    assert len(pin) == 1
    # La cause est là…
    assert "Failed to launch the browser process." in pin[0]
    # …et la plomberie n'y est pas.
    assert "pid=" not in pin[0]
    assert "Browser logs" not in pin[0]


# ============ self_transfer_segments_field prend des BILLETS ============

def _leg_nomme(frm, to, jour, vol):
    from scrapers.booking_panel import SegmentRef, TfsLeg
    return TfsLeg(date=jour, from_iata=frm, to_iata=to,
                  segments=(SegmentRef(frm, to, vol[:2], vol[2:], jour),))


def test_un_groupe_de_deux_troncons_forme_un_seul_billet():
    """Depuis que le long-courrier s'achète en aller-retour, leg2 et leg3
    sont un seul contrat. Un voyage via hub compte donc trois billets et
    non quatre — moitié moins de frais de réservation et d'exposition à
    l'annulation."""
    from scrapers.booking_enrichment import self_transfer_segments_field
    from scrapers.booking_panel import parse_segment_refs_field

    champ = self_transfer_segments_field([
        [_leg_nomme("CDG", "MAD", "2027-04-28", "IB572")],           # billet 1
        [_leg_nomme("MAD", "LIM", "2027-04-28", "PU301"),
         _leg_nomme("LIM", "MAD", "2027-05-21", "PU302")],           # billet 2
        [_leg_nomme("MAD", "CDG", "2027-05-21", "IB573")],           # billet 3
    ])

    billets = parse_segment_refs_field(champ)
    assert len(billets) == 3
    assert len(billets[1]) == 2          # le long-courrier porte deux tronçons


def test_quatre_billets_separes_restent_quatre():
    """La forme groupée doit reproduire l'ancien comportement quand chaque
    groupe ne porte qu'un tronçon : c'est ce qui permet de changer la
    signature sans changer le résultat."""
    from scrapers.booking_enrichment import self_transfer_segments_field
    from scrapers.booking_panel import parse_segment_refs_field

    champ = self_transfer_segments_field([
        [_leg_nomme("CDG", "MAD", "2027-04-28", "IB572")],
        [_leg_nomme("MAD", "LIM", "2027-04-28", "PU301")],
        [_leg_nomme("LIM", "MAD", "2027-05-21", "PU302")],
        [_leg_nomme("MAD", "CDG", "2027-05-21", "IB573")],
    ])
    assert len(parse_segment_refs_field(champ)) == 4


def test_un_troncon_non_epinglable_annule_tout_le_champ():
    """Garantie préexistante : enrichir une partie seulement donnerait un
    prix qui ne correspond à aucun voyage réel."""
    from scrapers.booking_enrichment import self_transfer_segments_field
    from scrapers.booking_panel import TfsLeg

    muet = TfsLeg(date="2027-04-28", from_iata="CDG", to_iata="MAD",
                  segments=())
    bon = _leg_nomme("MAD", "LIM", "2027-04-28", "PU301")
    assert self_transfer_segments_field([[muet], [bon]]) == ""


# ===== la COUTURE producteur → consommateurs, sur la forme à 3 billets =====
# Le changement de forme a été propagé par SIGNATURE : le producteur a ses
# tests, les consommateurs ont les leurs, et le défaut vivait entre les
# deux. `self_transfer_legs` ne lisait que le premier tronçon de chaque
# billet, donc un billet A/R perdait son retour, la chaîne cessait d'être
# contiguë, et la garde rendait `()`. Résultat en run réel : aucun lien de
# réservation et aucune remise OTA sur CHAQUE offre self-transfer.

def _offre_trois_billets():
    from models import FlightOffer
    from scrapers.booking_enrichment import self_transfer_segments_field
    from scrapers.booking_panel import SegmentRef, TfsLeg

    def leg(frm, to, jour, c, n):
        return TfsLeg(date=jour, from_iata=frm, to_iata=to,
                      segments=(SegmentRef(frm, to, c, n, jour),))

    champ = self_transfer_segments_field([
        [leg("CDG", "MAD", "2027-04-28", "IB", "3400")],
        [leg("MAD", "LIM", "2027-04-28", "PU", "301"),
         leg("LIM", "MAD", "2027-05-21", "PU", "302")],
        [leg("MAD", "CDG", "2027-05-21", "IB", "3401")],
    ])
    return FlightOffer(
        source="self_transfer_built", depart_date="2027-04-28",
        depart_jour="Wed", retour_date="2027-05-21", retour_jour="Fri",
        nuits=23, from_airport="CDG", to_airport="LIM",
        prix_billet=662.0, prix_str="€662", compagnies="Iberia + Plus Ultra",
        escale="MAD (self-transfer)", duree_min=900, duree_fmt="15h00",
        nb_escales=1, self_transfer=True, segments=champ, score=662.0,
    )


def test_un_billet_a_deux_troncons_reste_lisible_par_ses_consommateurs():
    """Le test de couture qui manquait, et qui aurait attrapé le défaut."""
    from scrapers.booking_enrichment import tickets_for_offer
    from scrapers.booking_panel import offer_booking_urls

    offre = _offre_trois_billets()
    billets = tickets_for_offer(offre)

    assert len(billets) == 3, billets
    assert [len(b.legs) for b in billets] == [1, 2, 1]
    # Et un lien par billet, donc trois.
    assert len(offer_booking_urls(offre, locale="en-US")) == 3


def test_le_long_courrier_est_facture_comme_un_aller_retour():
    """Sinon l'enrichissement OTA irait chercher DEUX prix d'aller simple
    pour le long-courrier et écraserait le prix A/R — la surtaxe
    unidirectionnelle que ce sous-projet existe pour fuir, réintroduite par
    la porte de l'enrichissement.

    `directions` est aussi l'unité de facturation du bagage : un A/R compte
    pour deux trajets, pas un.
    """
    from scrapers.booking_enrichment import tickets_for_offer

    billets = tickets_for_offer(_offre_trois_billets())
    long_courrier = [b for b in billets if len(b.legs) == 2]
    assert len(long_courrier) == 1
    assert long_courrier[0].trip == "round-trip"
    assert long_courrier[0].directions == 2
    # Les court-courriers restent des allers simples.
    courts = [b for b in billets if len(b.legs) == 1]
    assert all(b.trip == "one-way" and b.directions == 1 for b in courts)


# ============ la coupe top-N disparaît ============

async def test_toutes_les_offres_sont_enrichies_aucune_n_est_coupee():
    """Aucune coupe fondée sur le prix affiché n'est sûre.

    La remise mesurée va de 3,4 % à 30 % — Plus Ultra à 676 € en prix
    compagnie contre 471 € chez eDreams. Tant qu'on ne l'a pas LUE, on ne
    sait pas laquelle s'applique : une coupe à 10, 20 ou même 30 % du
    meilleur prix affiché peut écarter l'offre gagnante, qui est
    exactement le cas que ce projet existe pour trouver.

    Mesuré le 2026-10-17 : la coupe à 25 laissait 48 offres sur 73 sans
    jamais voir de panneau, tout en les faisant concourir au classement.
    """
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    offres = [
        offer(segments=outbound_segments_field(OUT_LEG), score=s, prix_billet=s)
        for s in (600.0, 700.0, 800.0, 900.0, 2000.0)
    ]
    enriched, _ = await enrich_offers_async(
        offres, locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert len(enriched) == 5
    # TOUTES portent un prix réservable : c'est la garantie, et elle ne
    # se mesure pas en nombre de requêtes.
    assert all(o.vendeur for o in enriched)

    # Le nombre de fetchs n'est PLUS la mesure. Ces cinq offres partagent
    # le même itinéraire — seuls leur score et leur prix diffèrent — donc
    # le mémo de panneaux ne lit leur panneau qu'une fois. Épingler « 10
    # appels » reviendrait à interdire l'économie qui a été ajoutée après
    # qu'un run de 2 500 chargements a fait brider le compte.
    panneaux = [u for u in fetch.calls if "/booking?" in u]
    assert len(panneaux) == len(set(panneaux)), (
        "un itinéraire partagé ne doit être lu qu'une fois")


async def test_la_signature_ne_porte_plus_de_coupe():
    """`top_n` doit DISPARAÎTRE et non prendre une grande valeur par
    défaut : un paramètre qui subsiste finit par être repassé, et la coupe
    reviendrait par la porte d'un appelant distrait."""
    import inspect

    from scrapers.booking_enrichment import enrich_offers_async

    assert "top_n" not in inspect.signature(enrich_offers_async).parameters


async def test_une_offre_tres_chere_est_enrichie_comme_les_autres():
    """Le cas que la coupe écartait : 2000 € affichés peuvent cacher une
    remise de 30 %, donc 1400 € — moins cher qu'une offre à 1500 € sans
    remise. On ne peut pas le savoir avant de lire."""
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    chere = offer(segments=outbound_segments_field(OUT_LEG),
                  score=2000.0, prix_billet=2000.0)
    enriched, _ = await enrich_offers_async(
        [offer(segments=outbound_segments_field(OUT_LEG), score=600.0,
               prix_billet=600.0), chere],
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert len(enriched) == 2
    assert all(o.vendeur for o in enriched), "les deux ont été lues"


# ============ le câblage de la capture des liens ============

async def test_une_offre_enrichie_porte_ses_liens_vendeur():
    """La capture a lieu PENDANT l'enrichissement, qui a déjà payé le
    chargement du panneau. La faire ailleurs le paierait deux fois."""
    from scrapers.ota_links import parse_liens

    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})

    async def capturer(vendeurs):
        from scrapers.ota_links import LienVendeur
        return [LienVendeur(v, f"https://{v.lower()}.fr/b",
                            "2027-04-28T10:00:00")
                for v in vendeurs], []

    enrichie, _ = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle, capturer=capturer,
    )
    liens = parse_liens(enrichie.liens_ota)
    assert liens, "l'offre doit porter ses liens"
    assert all(l.capture_le for l in liens), "chaque lien est horodaté"


async def test_une_capture_qui_echoue_ne_retire_pas_l_offre():
    """Un lien est ADDITIF : l'offre garde prix, vendeur et classement."""
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})

    async def capturer(vendeurs):
        raise RuntimeError("le navigateur a fermé")

    enrichie, avertissements = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle, capturer=capturer,
    )
    assert enrichie.prix_reservable > 0, "le prix survit"
    assert enrichie.vendeur, "le vendeur survit"
    assert enrichie.liens_ota == ""
    assert any("lien:" in w for w in avertissements)


async def test_sans_capteur_l_offre_est_enrichie_sans_liens():
    """La capture est OPTIONNELLE : les chemins qui ne la veulent pas —
    tests, modes dégradés — ne la paient pas."""
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})

    enrichie, _ = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert enrichie.prix_reservable > 0
    assert enrichie.liens_ota == ""


async def test_les_vendeurs_sont_dedupliques_en_gardant_l_ordre():
    """Un self-transfer a PLUSIEURS panneaux, qui partagent souvent leurs
    vendeurs — les mêmes agences revendent les deux billets. Cliquer deux
    fois le même coûterait une requête pour rien, et sur 32 offres à
    treize vendeurs la facture est lourde.

    Une offre à UN seul billet ne peut pas produire de doublon : elle ne
    départagerait donc rien.
    """
    vus = []

    async def capturer(vendeurs):
        vus.extend(vendeurs)
        return [], []

    fetch = _router({"/booking?": PANEL_HTML})
    deux_billets = offer(
        segments=self_transfer_segments_field([[VY_LEG], [VY_BACK_LEG]]),
        self_transfer=True, **CDG_MAD,
    )
    await enrich_offer_async(
        deux_billets, locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle, capturer=capturer,
    )
    assert len(vus) > 0, "des vendeurs doivent avoir été proposés"
    assert len(vus) == len(set(vus)), f"doublons : {vus}"


async def test_la_capture_de_liens_passe_par_la_temporisation():
    """L'invariant I3 de `enrich_offer_async` : `throttle` est attendu
    AVANT CHAQUE fetch, pas une fois par offre.

    Le ledger 10bis a établi que la capture EST un chargement de page.
    C'était donc le seul fetch du module à ne pas être précédé d'une
    temporisation — et le risque de grappe a été confirmé en mesure.
    """
    ordre = []

    async def throttle():
        ordre.append("pause")

    async def fetch(url, ready):
        ordre.append("fetch")
        return PANEL_HTML if "/booking?" in url else RETURN_HTML

    async def capturer(vendeurs):
        ordre.append("capture")
        return [], []

    await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=throttle, capturer=capturer,
    )
    assert "capture" in ordre
    assert ordre[ordre.index("capture") - 1] == "pause", (
        f"la capture doit être précédée d'une temporisation : {ordre}")


async def test_un_panneau_sans_aucun_vendeur_ne_declenche_pas_de_capture():
    """Une fois branchée, la capture coûte un chargement de page : la
    déclencher sur une liste vide le paierait pour rien."""
    appele = []

    async def capturer(vendeurs):
        appele.append(vendeurs)
        return [], []

    async def fetch(url, ready):
        # Un panneau structurellement valide dont aucune ligne ne parse.
        return PANEL_HTML.replace("gN1nAc", "zzzz")

    enrichie, _ = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle, capturer=capturer,
    )
    assert appele == [], "aucun vendeur : aucune capture"


# ════════ le filet : tenter la résolution avant d'abandonner l'offre ════════
#
# Mesuré au run du 2026-11-06 : 6 offres sur 60 tentées abandonnées en
# `not-pinnable`, dont la moins chère à 653 € quand la gagnante est à 641 €.
# Le filet s'insère au site `if not tickets:` et nulle part ailleurs — c'est
# ce qui le borne à ~6 requêtes par run au lieu de 770.

#: Une amorce qui ne couvre PAS le voyage MAD→LIM : l'état exact que laisse
#: le repli de `extract_segments_from_html`.
AMORCE_SEULE = self_transfer_segments_field([[TfsLeg(
    date=D1, from_iata="MAD", to_iata="BOG",
    segments=(SegmentRef(from_iata="MAD", to_iata="BOG", carrier="AV",
                         number="47", date=D1),))]])


def _offre_sans_chaine():
    """Offre MAD→LIM dont la chaîne est tronquée à MAD→BOG."""
    return offer(segments=AMORCE_SEULE)


def _filet_qui_reussit():
    async def filet(offre):
        return outbound_segments_field(OUT_LEG), ()
    return filet


def _filet_qui_echoue():
    async def filet(offre):
        return "", ("chaine:sans-issue MAD→LIM 2027-04-28",)
    return filet


def _filet_qui_rend_une_chaine_non_contigue(appels):
    """Résout quelque chose, que `tickets_for_offer` refuse quand même."""
    async def filet(offre):
        appels.append(offre)
        return AMORCE_SEULE, ()
    return filet


def _filet_compteur(appels):
    async def filet(offre):
        appels.append(offre)
        return "", ("chaine:sans-issue MAD→LIM 2027-04-28",)
    return filet


async def test_une_offre_non_epinglable_passe_par_le_filet_avant_d_abandonner():
    enrichie, _ = await enrich_offer_async(
        _offre_sans_chaine(), locale="en-US", requirement="checked",
        fetch=_router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML}),
        throttle=_no_throttle, resoudre_chaine=_filet_qui_reussit())
    assert enrichie.enrichment_stage == "ok", enrichie.enrichment_stage


async def test_un_filet_qui_echoue_laisse_l_etiquette_not_pinnable():
    enrichie, warns = await enrich_offer_async(
        _offre_sans_chaine(), locale="en-US", requirement="checked",
        fetch=_router({}), throttle=_no_throttle,
        resoudre_chaine=_filet_qui_echoue())
    assert enrichie.enrichment_stage.startswith("not-pinnable")
    assert any("chaine:sans-issue" in w for w in warns), warns


async def test_une_chaine_resolue_mais_toujours_refusee_ne_redepense_pas():
    """Review Focus 5 : résolue mais non épinglable — un seul passage."""
    appels = []
    enrichie, _ = await enrich_offer_async(
        _offre_sans_chaine(), locale="en-US", requirement="checked",
        fetch=_router({}), throttle=_no_throttle,
        resoudre_chaine=_filet_qui_rend_une_chaine_non_contigue(appels))
    assert enrichie.enrichment_stage.startswith("not-pinnable")
    assert len(appels) == 1, "le filet ne se rejoue pas"


async def test_au_dela_du_bornage_aucune_requete_n_est_emise(monkeypatch):
    """Review Focus 4. Le bornage est lu PAR ATTRIBUT au moment de l'appel :
    importé par valeur, ce `monkeypatch` n'aurait aucun effet et le test
    passerait sans rien éprouver."""
    import config

    from scrapers import booking_enrichment

    monkeypatch.setattr(config, "FILET_MAX_RESOLUTIONS", 1)
    appels = []
    for _ in range(3):
        await enrich_offer_async(
            _offre_sans_chaine(), locale="en-US", requirement="checked",
            fetch=_router({}), throttle=_no_throttle,
            resoudre_chaine=_filet_compteur(appels))
    assert len(appels) == 1, appels
    assert booking_enrichment.filet_sautees() == 2


async def test_le_filet_compte_ce_qu_il_a_recupere():
    from scrapers import booking_enrichment

    await enrich_offer_async(
        _offre_sans_chaine(), locale="en-US", requirement="checked",
        fetch=_router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML}),
        throttle=_no_throttle, resoudre_chaine=_filet_qui_reussit())
    assert booking_enrichment.filet_resolutions() == 1


# ════════ refuser AVANT de dépenser ════════
#
# Revue du 2026-11-06, Importantes 2 et 4. Le bornage existe pour plafonner
# des CHARGEMENTS ; une offre sans amorce et une offre self-transfer n'en
# coûtent aucun, et les compter laissait tout le budget consommable par des
# refus gratuits — 6 cas sur 6 dans le run mesuré.


async def test_une_offre_self_transfer_est_refusee_avant_de_depenser():
    """`self_transfer_legs` exige que la chaîne revienne à l'aéroport de
    départ : un tronçon aller seul ne le fera jamais. Le refus doit donc
    arriver avant la requête, pas après."""
    from scrapers import booking_enrichment

    appels = []
    enrichie, warns = await enrich_offer_async(
        offer(segments=AMORCE_SEULE, self_transfer=True),
        locale="en-US", requirement="checked", fetch=_router({}),
        throttle=_no_throttle, resoudre_chaine=_filet_compteur(appels))
    assert appels == [], "le filet ne doit pas être appelé"
    assert any("self-transfer" in w for w in warns), warns
    assert enrichie.enrichment_stage.startswith("not-pinnable")
    assert booking_enrichment.filet_sautees() == 0, "ce n'est pas un bornage"


async def test_sans_amorce_le_bornage_n_est_PAS_consomme(monkeypatch):
    """Le cas 6/6 du run mesuré. Trois offres sans amorce ne doivent pas
    priver de filet la quatrième, qui elle en a une."""
    import config

    monkeypatch.setattr(config, "FILET_MAX_RESOLUTIONS", 1)
    appels = []
    for _ in range(3):
        await enrich_offer_async(
            offer(segments=""), locale="en-US", requirement="checked",
            fetch=_router({}), throttle=_no_throttle,
            resoudre_chaine=_filet_compteur(appels))
    assert appels == [], "aucun filet sur une offre sans amorce"

    await enrich_offer_async(
        _offre_sans_chaine(), locale="en-US", requirement="checked",
        fetch=_router({}), throttle=_no_throttle,
        resoudre_chaine=_filet_compteur(appels))
    assert len(appels) == 1, "le budget avait été mangé par des refus gratuits"


# ════════ de bout en bout : une offre de PRODUCTION atteint le filet ════════
#
# La revue du 2026-11-06 a montré que `AMORCE_SEULE` ci-dessus est un état que
# la production ne peut PAS produire : `flight_to_offer` vide `segments` par
# `outbound_segments_field`. Tous les tests du filet passaient donc sur une
# fixture irréelle, pendant qu'en production il était inerte — 6 offres sur 6.
# Ce test construit l'offre par le chemin de production, et c'est le seul qui
# prouve que la réparation de la prémisse arrive jusqu'au filet.


def _offre_de_production_non_epinglable():
    import datetime as _dt

    from scrapers.fast_flights_scraper import flight_to_offer

    class VolNonCouvrant:
        name, price, duration, stops = "Iberia", "€918", "24 hr 15 min", 1
        departure = "5:20 PM on Wed, Apr 28"
        arrival = "10:35 AM on Thu, Apr 29"
        segments = (SegmentRef(from_iata="CDG", to_iata="MAD", carrier="IB",
                               number="590", date=D1),)

    return flight_to_offer(VolNonCouvrant(), _dt.date(2027, 4, 28),
                           _dt.date(2027, 5, 21), 1455, "CDG", "LIM",
                           "typical")


async def test_une_offre_construite_PAR_LA_PRODUCTION_atteint_le_filet():
    offre = _offre_de_production_non_epinglable()
    assert offre.segments == "", "la production vide bien `segments`"

    appels = []
    await enrich_offer_async(
        offre, locale="en-US", requirement="checked", fetch=_router({}),
        throttle=_no_throttle, resoudre_chaine=_filet_compteur(appels))
    assert len(appels) == 1, (
        "le filet doit être appelé : sans l'amorce portée jusqu'à l'offre, "
        "il renonce en silence sur toutes les offres qu'il existe pour "
        "récupérer")
