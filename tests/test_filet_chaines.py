"""Le filet de résolution : récupérer une offre dont la chaîne est absente.

Le troisième temps de la spec §4 du 2026-10-17, jamais porté au plan jusqu'ici.
Mesuré au run du 2026-11-06 : 6 offres sur 60 tentées perdues faute de chaîne
épinglable, dont la moins chère à 653 € quand la gagnante du classement est à
641 €. Trois des six sont des constructions self-transfer.

Le filet ne devine jamais : plusieurs continuations possibles valent un refus
nommé. Deviner tarifierait un autre vol, qui est le défaut d'origine de §4.
"""
import pytest

from models import FlightOffer
from scrapers import booking_panel
from scrapers.booking_panel import (
    SegmentRef, TfsLeg, build_tfs, format_segment_refs, search_url,
)
from scrapers.filet_chaines import _resoudre_par_requete, resoudre_chaine_async

D1 = "2027-04-28"


def _seg(frm, to, carrier, number, date=D1):
    return SegmentRef(from_iata=frm, to_iata=to, carrier=carrier,
                      number=number, date=date)


def _offre(*, premier, nb_escales=1):
    """Une offre CDG→LIM dont `segments` ne porte que l'amorce.

    C'est l'état exact que laisse le repli de `extract_segments_from_html`
    (`fast_flights_patch.py:1229`) : la chaîne tronquée à son premier segment,
    que `is_pinnable` refusera ensuite. `premier=None` est le cas où même
    l'amorce manque.
    """
    champ = (
        format_segment_refs([[TfsLeg(
            date=premier.date, from_iata=premier.from_iata,
            to_iata=premier.to_iata, segments=(premier,))]])
        if premier is not None else ""
    )
    return FlightOffer(
        source="google_flights", depart_date=D1, depart_jour="Wed",
        retour_date="2027-05-21", retour_jour="Fri", nuits=23,
        from_airport="CDG", to_airport="LIM",
        prix_billet=918.0, prix_str="€918", compagnies="Iberia",
        escale="1 stop", duree_min=1455, duree_fmt="24h15",
        nb_escales=nb_escales,
        segments=champ,
    )


def _resolveur(continuations):
    async def resoudre(premier, offer):
        return [tuple(c) for c in continuations]
    return resoudre


def _compteur(appels):
    async def resoudre(premier, offer):
        appels.append(premier)
        return []
    return resoudre


def _qui_leve(exc):
    async def resoudre(premier, offer):
        raise exc
    return resoudre


async def test_une_continuation_qui_atteint_la_destination_est_retenue():
    champ, avert = await resoudre_chaine_async(
        _offre(premier=_seg("CDG", "MAD", "IB", "590")),
        resoudre=_resolveur([[_seg("CDG", "MAD", "IB", "590"),
                              _seg("MAD", "LIM", "AV", "49")]]))
    assert champ, champ
    assert avert == ()


async def test_deux_continuations_valables_sont_un_REFUS_nomme():
    champ, avert = await resoudre_chaine_async(
        _offre(premier=_seg("CDG", "BCN", "VY", "8061")),
        resoudre=_resolveur([
            [_seg("CDG", "BCN", "VY", "8061"), _seg("BCN", "LIM", "LL", "2611")],
            [_seg("CDG", "BCN", "VY", "8061"), _seg("BCN", "LIM", "IB", "2611")],
        ]))
    assert champ == ""
    assert any("chaine:ambigue-apres-filet" in a for a in avert)


async def test_une_continuation_qui_n_atteint_pas_la_destination_est_refusee():
    champ, avert = await resoudre_chaine_async(
        _offre(premier=_seg("CDG", "MAD", "IB", "590")),
        resoudre=_resolveur([[_seg("CDG", "MAD", "IB", "590"),
                              _seg("MAD", "EZE", "IB", "6841")]]))
    assert champ == ""
    assert any("chaine:sans-issue" in a for a in avert)


async def test_sans_premier_segment_AUCUNE_requete_n_est_emise():
    """Review Focus 1 : un `tfs` sans segment n'épingle rien et Google
    rendrait la liste générale des vols."""
    appels = []
    champ, avert = await resoudre_chaine_async(
        _offre(premier=None), resoudre=_compteur(appels))
    assert champ == ""
    assert appels == [], "aucune requête ne doit partir"
    assert any("chaine:sans-amorce" in a for a in avert)


async def test_un_resolveur_qui_leve_nomme_son_type_sans_bloquer():
    """Review Focus 2."""
    champ, avert = await resoudre_chaine_async(
        _offre(premier=_seg("CDG", "MAD", "IB", "590")),
        resoudre=_qui_leve(TimeoutError("Timeout 30000ms exceeded\nCall log:\n…")))
    assert champ == ""
    assert any("TimeoutError" in a for a in avert)
    assert all(len(a) < 200 for a in avert), "cause tronquée à 60 caractères"


# ════════ le résolveur réel : il IDENTIFIE la ligne, il n'épingle pas ════════
#
# L'amorce ne couvre pas le voyage — c'est le problème qu'on résout — donc
# `is_pinnable` la refuserait toujours. La requête cherche le voyage entier
# sans rien épingler, et l'amorce sert à reconnaître la bonne ligne parmi
# celles que Google énumère. Détail dans le registre, Task 2.


def _fetch_qui_rend(html):
    async def fetch(url, ready):
        return html
    return fetch


def _fetch_compteur(urls):
    async def fetch(url, ready):
        urls.append(url)
        return "<html></html>"
    return fetch


async def test_l_url_cherche_le_voyage_entier_sans_rien_epingler():
    """Assertion EXACTE plutôt qu'un `in` : le `tfs` est du protobuf encodé,
    donc on ne peut pas y chercher « CDG ». On compare à l'URL construite des
    mêmes entrées, ce qui pince la route, la date ET l'absence d'épinglage."""
    vues = {}

    async def fetch(url, ready):
        vues["url"] = url
        return "<html></html>"

    amorce = _seg("CDG", "MAD", "IB", "590")
    offre = _offre(premier=amorce)
    await _resoudre_par_requete(amorce, offre, fetch=fetch)

    attendu = search_url(build_tfs(
        [TfsLeg(date=offre.depart_date, from_iata="CDG", to_iata="LIM",
                segments=())], trip="one-way"), locale="en-US")
    assert vues["url"] == attendu


async def test_le_transport_par_defaut_est_celui_qui_COMPTE(monkeypatch):
    """Contrainte globale, pincée par la propriété qui la rend vraie.

    Le filet ne compte pas lui-même : `fetch_html_async` ouvre un
    `contexte_connecte`, qui compte à l'ouverture et dit « compter aussi dans
    l'appelant ferait double compte ». Ce qui doit donc être vrai, c'est que le
    transport par défaut soit CELUI-LÀ.
    """
    appels = []

    async def faux(url, ready):
        appels.append(url)
        return "<html></html>"

    monkeypatch.setattr(booking_panel, "fetch_html_async", faux)
    amorce = _seg("CDG", "MAD", "IB", "590")
    await _resoudre_par_requete(amorce, _offre(premier=amorce))
    assert len(appels) == 1, "le transport par défaut n'a pas été appelé"


async def test_une_amorce_non_identifiable_leve_AVANT_toute_requete():
    """Sans transporteur ni numéro, aucune ligne énumérée ne peut être
    appariée : partir quand même ferait lire l'itinéraire d'un autre vol."""
    urls = []
    muette = _seg("CDG", "MAD", "", "")
    with pytest.raises(ValueError, match="amorce non identifiable"):
        await _resoudre_par_requete(
            muette, _offre(premier=_seg("CDG", "MAD", "IB", "590")),
            fetch=_fetch_compteur(urls))
    assert urls == [], "aucune requête ne doit partir"


async def test_le_resolveur_lit_le_BLOB_et_jamais_les_libelles_d_escale(
        monkeypatch):
    """Revue, Importante 3 — et le câblage, éprouvé du même coup.

    `parse_itinerary_rows` ne complète une ligne que sur un hit EXACT de
    `chain_key(premier, extract_layover_codes(...))`, et un `[]` d'escales est
    la cause racine que §4 ouvre (« 515 vols, tous avec layover_codes = [] »).
    Une offre arrive au filet PRÉCISÉMENT parce que cet appariement a échoué :
    le refaire échouerait pareil, après avoir payé la page. Le blob `ds:1`,
    lui, porte la chaîne entière et ne lit aucun libellé.
    """
    chaine = (_seg("CDG", "MAD", "IB", "590"), _seg("MAD", "LIM", "AV", "49"))

    def interdit(html):
        raise AssertionError("parse_itinerary_rows ne doit plus être appelé")

    monkeypatch.setattr(booking_panel, "parse_itinerary_rows", interdit)
    monkeypatch.setattr(booking_panel, "parse_segment_index",
                        lambda html: "INDEX")
    monkeypatch.setattr(
        booking_panel, "chaines_candidates",
        lambda index, premier: (chaine,) if index == "INDEX" else ())

    amorce = _seg("CDG", "MAD", "IB", "590")
    rendu = await _resoudre_par_requete(
        amorce, _offre(premier=amorce), fetch=_fetch_qui_rend("<html></html>"))
    assert rendu == (chaine,)


async def test_une_continuation_dont_les_escales_ne_collent_pas_est_refusee():
    """Revue, Importante 6 : une seule continuation couvrante n'est une preuve
    que sur CETTE page, et la requête du filet n'est pas celle qui a produit
    l'offre. §4 documente que de vraies continuations divergent après un
    premier segment partagé. `nb_escales` est porté par l'offre, gratuit.
    """
    champ, avert = await resoudre_chaine_async(
        _offre(premier=_seg("CDG", "MAD", "IB", "590"), nb_escales=2),
        resoudre=_resolveur([[_seg("CDG", "MAD", "IB", "590"),
                              _seg("MAD", "LIM", "AV", "49")]]))
    assert champ == "", "2 segments = 1 escale, l'offre en annonce 2"
    assert any("chaine:sans-issue" in a for a in avert)


# ════════ la prémisse : l'amorce doit SURVIVRE jusqu'à l'offre ════════
#
# Revue du 2026-11-06, Critique 1. `flight_to_offer` écrit
# `offer.segments = outbound_segments_field(...)`, qui rend `""` exactement
# pour les chaînes que `is_pinnable` refuse — donc l'amorce était détruite une
# couche AU-DESSUS de l'offre, et le filet était inerte. Vérifié sur les 6
# offres `not-pinnable` du run : `segments` vide 6/6.
#
# Cette fixture est construite COMME LA PRODUCTION construit une offre, et pas
# par `self_transfer_segments_field` : une fixture que la production ne peut
# pas produire ne prouve rien sur la production.


class _VolNonCouvrant:
    """Un vol dont la chaîne s'arrête à la première escale."""
    name = "Iberia"
    price = "€918"
    duration = "24 hr 15 min"
    stops = 1
    departure = "5:20 PM on Wed, Apr 28"
    arrival = "10:35 AM on Thu, Apr 29"
    segments = (SegmentRef(from_iata="CDG", to_iata="MAD", carrier="IB",
                           number="590", date=D1),)


def _offre_de_production():
    import datetime as _dt

    from scrapers.fast_flights_scraper import flight_to_offer

    return flight_to_offer(
        _VolNonCouvrant(), _dt.date(2027, 4, 28), _dt.date(2027, 5, 21),
        1455, "CDG", "LIM", "typical")


def test_une_chaine_non_couvrante_laisse_segments_vide_mais_garde_l_amorce():
    from scrapers.filet_chaines import amorce_de

    offre = _offre_de_production()
    assert offre.segments == "", (
        "non couvrante : `segments` doit rester vide, c'est l'invariant "
        "« épinglable » dont dépendent `tickets_for_offer` et "
        "`offer_booking_urls`")
    assert offre.segments_amorce, "mais l'amorce doit survivre ailleurs"
    assert amorce_de(offre) == _VolNonCouvrant.segments[0]


def test_une_chaine_couvrante_ne_pose_aucune_amorce():
    """Rien à récupérer : l'offre est épinglable, le filet ne la verra jamais."""
    import datetime as _dt

    from scrapers.fast_flights_scraper import flight_to_offer

    class VolDirect:
        name, price, duration, stops = "Plus Ultra", "€676", "12 hr 10 min", 0
        departure = "5:20 PM on Wed, Apr 28"
        arrival = "10:35 AM on Thu, Apr 29"
        segments = (SegmentRef(from_iata="CDG", to_iata="LIM", carrier="PU",
                               number="301", date=D1),)

    offre = flight_to_offer(VolDirect(), _dt.date(2027, 4, 28),
                            _dt.date(2027, 5, 21), 730,
                            "CDG", "LIM", "typical")
    assert offre.segments, "couvrante : elle s'épingle"
    assert offre.segments_amorce == "", "et n'a aucune amorce à porter"
