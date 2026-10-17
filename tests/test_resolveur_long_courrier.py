"""Le résolveur RÉEL du retour long-courrier, testé sans réseau.

La spec §7 annonçait « un seul chemin non couvrable : l'appel `get_flights`
lui-même ». Il y en avait deux : `_resoudre_long_courrier` contenait de la
logique non triviale et non vérifiée — composition de la clé de cache,
construction des deux `TfsLeg`, filtre des lignes, sélection du moins cher,
cache négatif. C'est là que vivaient deux défauts.

`fetch_html_async` est déjà injectable ailleurs dans ce dépôt
(`resolve_return_segments_async`) ; la même couture ici ramène le chemin
non couvrable à l'unique `get_flights`.
"""

from datetime import date

import pytest

from scrapers.booking_panel import SegmentRef
from scrapers.self_transfer_builder import _resoudre_long_courrier
from self_transfer_query import LegQuery

REQUETE = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")


class Aller:
    def __init__(self, *segs, prix="€600"):
        self.price = prix
        self.name = "Plus Ultra"
        self.segments = segs


def _seg():
    return SegmentRef("MAD", "LIM", "PU", "301", "2027-04-28")


def _page(lignes):
    """Une page de résultats minimale, au format que le parseur attend."""
    corps = "".join(
        f'<li class="pIav2d">'
        f'<span class="eoY5cb">{dep}</span>'
        f'<span class="eoY5cb">{arr}</span>'
        f'<div class="YMlIz FpEdX">{prix}</div></li>'
        for dep, arr, prix in lignes)
    return f"<!doctype html><html><body><ul>{corps}</ul></body></html>"


@pytest.fixture(autouse=True)
def _sans_cache(monkeypatch):
    from scrapers import self_transfer_builder as stb
    monkeypatch.setattr(stb, "USE_CACHE", False)


async def test_un_prix_illisible_ne_devient_pas_le_moins_cher(monkeypatch):
    """La règle que la fonction sœur documente explicitement.

    `resolve_return_segments_async` dit : « Si aucun n'est lisible, on ne
    choisit PAS arbitrairement — on échoue. Rendre la première ligne en la
    présentant comme la moins chère serait un résultat faux présenté avec
    confiance. » Traiter `price=None` comme 0 € faisait l'inverse : la
    donnée absente gagnait systématiquement le `min()`, donc le retour
    retenu n'était pas le moins cher mais une ligne arbitraire — avec des
    horaires arbitraires, donc une correspondance jugée sur le mauvais
    itinéraire.
    """
    async def fetch(url, ready):
        return _page([
            ("1:00 PM on Fri, May 21", "9:00 PM on Fri, May 21", "illisible"),
            ("6:00 AM on Fri, May 21", "2:00 PM on Fri, May 21", "€420"),
        ])

    completees, _ = await _resoudre_long_courrier(
        REQUETE, [Aller(_seg())], k=2, fetch=fetch)

    assert len(completees) == 1
    # Le moins cher LISIBLE, pas la ligne sans prix.
    assert completees[0].retour.departure == "6:00 AM on Fri, May 21"


async def test_aucun_prix_lisible_echoue_plutot_que_de_choisir(monkeypatch):
    """Plusieurs candidats et aucun prix : on échoue, on ne tranche pas."""
    async def fetch(url, ready):
        return _page([
            ("1:00 PM on Fri, May 21", "9:00 PM on Fri, May 21", "illisible"),
            ("6:00 AM on Fri, May 21", "2:00 PM on Fri, May 21", "illisible"),
        ])

    completees, avertissements = await _resoudre_long_courrier(
        REQUETE, [Aller(_seg())], k=2, fetch=fetch)

    assert completees == []
    assert any("retour:" in w for w in avertissements)


async def test_un_seul_candidat_sans_prix_reste_utilisable(monkeypatch):
    """Il n'y a pas de choix à faire, donc pas de risque de mal choisir —
    même nuance que la fonction sœur."""
    async def fetch(url, ready):
        return _page([
            ("1:00 PM on Fri, May 21", "9:00 PM on Fri, May 21", "illisible"),
        ])

    completees, _ = await _resoudre_long_courrier(
        REQUETE, [Aller(_seg())], k=2, fetch=fetch)

    assert len(completees) == 1


async def test_un_aller_sans_segment_est_ecarte_avant_tout_reseau():
    """Deux pannes d'un coup si on ne garde pas.

    Un `tfs` sans segment n'épingle NI l'aller NI le retour : Google rend
    la liste générale des allers, et le résolveur prend l'horaire d'un
    ALLER pour celui du retour. Faux, et muet. En parallèle, `cle_retour`
    produit une clé sans numéros de vol, donc deux allers distincts
    partagent leur cache et le second relit le retour du premier —
    exactement le piège que la spec §7 interdit.
    """
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        return _page([("1:00 PM on Fri, May 21",
                       "9:00 PM on Fri, May 21", "€420")])

    completees, avertissements = await _resoudre_long_courrier(
        REQUETE, [Aller()], k=2, fetch=fetch)      # aucun segment

    assert completees == []
    assert appels == [], "aucun appel réseau ne devait partir"
    assert any("épinglable" in w for w in avertissements), avertissements
