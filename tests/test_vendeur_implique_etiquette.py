"""L'invariant « vendeur ⇒ étiquette non vide ».

Tout `main._imprimees_sans_lecture` repose dessus : une offre est « non lue »
quand `enrichment_stage` est vide ET que `vendeur` l'est. Si une voie
d'enrichissement posait un vendeur sans étiquette, la lecture serait comptée
non tentée, et la mise en garde `marge:insuffisante` mentirait. Aucun réseau.
"""
import pytest

from scrapers.booking_enrichment import (
    enrich_offer_async, enrich_offers_async, outbound_segments_field,
    self_transfer_segments_field,
)
from tests.test_booking_enrichment_async import (
    CDG_CDG, CDG_MAD, LOOP_LEG, OUT_LEG, PANEL_HTML, REAL_CHAIN, RETURN_HTML,
    VY_BACK_LEG, VY_LEG, _no_throttle, _router, offer,
)


def _round_trip():
    return offer(segments=outbound_segments_field(OUT_LEG), prix_billet=571.0)


def _one_way():
    return offer(segments=self_transfer_segments_field([[LOOP_LEG]]),
                 self_transfer=True, prix_billet=571.0, **CDG_CDG)


def _deux_billets():
    return offer(
        segments=self_transfer_segments_field([[VY_LEG], [VY_BACK_LEG]]),
        self_transfer=True, **CDG_MAD)


def _partielle():
    return offer(segments=REAL_CHAIN, self_transfer=True,
                 from_airport="CDG", to_airport="LIM")


ROUTES_OK = {"/search?": RETURN_HTML, "/booking?": PANEL_HTML}
LIGNE_PERDUE = PANEL_HTML.replace('class="AovMJd"', 'class="PasUnLibelle"', 1)

SCENARIOS = {
    "lue sans perte": (_round_trip, ROUTES_OK),
    "aller simple": (_one_way, ROUTES_OK),
    "self-transfer, un panneau par billet": (_deux_billets, ROUTES_OK),
    "ligne vendeur perdue": (_one_way, {"/booking?": LIGNE_PERDUE}),
    "panneau vide": (_one_way, {"/booking?": "<html></html>"}),
}


@pytest.mark.parametrize("nom", SCENARIOS)
async def test_une_offre_avec_vendeur_porte_toujours_une_etiquette(nom):
    fabrique, pages = SCENARIOS[nom]
    enrichie, _ = await enrich_offer_async(
        fabrique(), locale="en-US", requirement="checked",
        fetch=_router(pages, default="<html></html>"),
        throttle=_no_throttle,
    )
    assert not enrichie.vendeur or enrichie.enrichment_stage, nom


async def test_une_lecture_partielle_porte_une_etiquette_meme_sans_vendeur():
    """Le versant inverse, celui que `_imprimees_sans_lecture` lit : toute
    TENTATIVE, réussie ou non, pose une étiquette."""
    vus = {"n": 0}

    async def fetch(url, ready):
        vus["n"] += 1
        if vus["n"] == 1:
            return "<html></html>"
        if vus["n"] == 2:
            raise RuntimeError("boom")
        return PANEL_HTML

    enrichie, _ = await enrich_offer_async(
        _partielle(), locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle)
    assert enrichie.enrichment_stage
    assert not enrichie.vendeur or enrichie.enrichment_stage


async def test_l_invariant_tient_sur_toute_la_passe():
    """Par `enrich_offers_async`, le chemin que `main` emprunte vraiment."""
    offres = [fab() for fab, _ in SCENARIOS.values()][:3]
    rendues, _ = await enrich_offers_async(
        offres, locale="en-US", requirement="checked",
        fetch=_router(ROUTES_OK, default="<html></html>"),
        throttle=_no_throttle,
    )
    assert rendues
    assert all(not o.vendeur or o.enrichment_stage for o in rendues)
