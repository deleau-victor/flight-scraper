"""Un gabarit appauvri est un TIRAGE, pas un état.

Cinq sondes consécutives sur le même profil et la même URL ont donné
4, 13, 13, 13, 13 vendeurs. Il se rejoue donc, et une seule tentative
jette 20 à 30 % des lectures — soit, à ce taux, une large part de la
valeur du produit.
"""

from scrapers.booking_panel import SegmentRef, TfsLeg, fetch_panel_async

import pathlib

#: La capture RÉELLE du dépôt est déjà le gabarit appauvri : elle porte
#: `div.UUyzUc` et quatre vendeurs. On en dérive le gabarit riche en
#: remplaçant ce seul marqueur — même contenu parsable, autre template.
#: Une fixture écrite à la main ne passerait pas `parse_booking_options`,
#: et mesurerait le test au lieu de l'artefact.
PAUVRE = (pathlib.Path(__file__).parent / "fixtures"
          / "booking_panel_vendors.html").read_text(encoding="utf-8")
RICHE = PAUVRE.replace("UUyzUc", "AnvSgb")


def _legs():
    return [TfsLeg(date="2027-04-28", from_iata="MAD", to_iata="LIM",
                   segments=(SegmentRef("MAD", "LIM", "PU", "301",
                                        "2027-04-28"),))]


async def test_un_gabarit_appauvri_est_rejoue():
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        return PAUVRE if len(appels) == 1 else RICHE

    res = await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                                  fetch=fetch)
    assert len(appels) == 2, "la première réponse appauvrie doit être rejouée"
    assert res.panel is not None
    assert len(res.panel.options) == 4   # ceux de la capture


async def test_la_reprise_s_arrete_apres_trois_tentatives():
    """L'offre sort avec son étiquette plutôt que de boucler ou de
    disparaître : un panneau pauvre vaut mieux que pas de panneau."""
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        return PAUVRE

    res = await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                                  fetch=fetch, tentatives=3)
    assert len(appels) == 3
    assert res.panel is not None
    assert "appauvri" in res.stage


async def test_un_gabarit_riche_du_premier_coup_ne_rejoue_rien():
    """La reprise ne doit pas tripler le coût du cas nominal."""
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        return RICHE

    await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                            fetch=fetch)
    assert len(appels) == 1


async def test_les_reprises_sont_comptees_par_cause():
    """Le plancher doit être rapporté : une reprise comptée nulle part se
    range en silence avec les succès."""
    from scrapers import booking_panel as bp

    avant = bp.reprises_de_panneau().get("appauvri", 0)
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        return PAUVRE if len(appels) == 1 else RICHE

    await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                            fetch=fetch)
    assert bp.reprises_de_panneau().get("appauvri", 0) == avant + 1
