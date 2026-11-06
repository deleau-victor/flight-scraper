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


def _offre(*, premier):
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
        escale="1 stop", duree_min=1455, duree_fmt="24h15", nb_escales=1,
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


async def test_les_segments_des_lignes_lues_sont_ceux_rendus(monkeypatch):
    """Le câblage : sans ce test la valeur de retour n'est éprouvée par rien,
    et c'est l'angle mort qui a produit trois défauts le 2026-11-06."""
    chaine = (_seg("CDG", "MAD", "IB", "590"), _seg("MAD", "LIM", "AV", "49"))

    class Ligne:
        segments = chaine

    monkeypatch.setattr(booking_panel, "parse_itinerary_rows",
                        lambda html: [Ligne()])
    amorce = _seg("CDG", "MAD", "IB", "590")
    rendu = await _resoudre_par_requete(
        amorce, _offre(premier=amorce), fetch=_fetch_qui_rend("<html></html>"))
    assert rendu == (chaine,)
