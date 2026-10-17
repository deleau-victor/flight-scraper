"""Une requête de tronçon : aller simple ou aller-retour, sans ambiguïté."""

from datetime import date

import pytest

from self_transfer_query import LegQuery


def test_un_aller_simple_n_a_pas_de_retour():
    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    assert q.est_aller_retour is False


def test_un_aller_retour_porte_ses_deux_dates():
    q = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")
    assert q.est_aller_retour is True
    assert q.retour == date(2027, 5, 21)


def test_les_cles_de_cache_des_deux_familles_ne_peuvent_pas_se_percuter():
    """Mêmes aéroports, même date de départ : sans préfixe porté par le
    TYPE, un aller simple CDG→MAD du 28 avril et un aller-retour CDG↔MAD
    partant le 28 avril écriraient dans le même fichier. Le cache rendrait
    alors un prix d'aller-retour pour un aller simple — une erreur
    silencieuse qui fausserait tous les totaux sans rien casser.
    """
    simple = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    retour = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "CDG", "MAD")
    assert simple.cle_cache != retour.cle_cache
    assert simple.cle_cache.startswith("ow:")
    assert retour.cle_cache.startswith("rt:")


def test_deux_aller_retours_de_retours_differents_ont_des_cles_differentes():
    """Le couplage des deux dates est précisément ce qui distingue une clé
    A/R : l'oublier ferait servir le prix d'un séjour de 21 nuits pour un
    séjour de 24."""
    a = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")
    b = LegQuery(date(2027, 4, 28), date(2027, 5, 24), "MAD", "LIM")
    assert a.cle_cache != b.cle_cache


def test_la_requete_est_hachable_donc_deduplicable():
    """`collect_leg_queries` rend un `set` : sans hachabilité, la
    déduplication — qui fait tomber 540 recherches à 75 — disparaît."""
    a = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    b = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    assert a == b
    assert len({a, b}) == 1


def test_la_requete_est_immuable():
    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    with pytest.raises(Exception):
        q.origine = "ORY"


# ============== la clé de cache des retours résolus ==============

class _Seg:
    def __init__(self, carrier, number):
        self.carrier = carrier
        self.number = number


class _Aller:
    def __init__(self, *segs):
        self.segments = segs


def test_deux_allers_differents_ne_partagent_pas_leur_cache_de_retour():
    """Les retours offerts DÉPENDENT de l'aller épinglé : une clé qui
    omettrait le vol aller rendrait les retours d'un autre itinéraire,
    avec des horaires faux et donc une correspondance calculée sur rien."""
    from self_transfer_query import cle_retour

    q = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")
    a = _Aller(_Seg("PU", "301"))
    b = _Aller(_Seg("IB", "6651"))

    assert cle_retour(q, a) != cle_retour(q, b)
    assert cle_retour(q, a).startswith("rtr:")
    assert "PU301" in cle_retour(q, a)


def test_un_aller_a_escale_porte_ses_deux_numeros_dans_l_ordre():
    from self_transfer_query import cle_retour

    q = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")
    assert cle_retour(q, _Aller(_Seg("AV", "11"), _Seg("AV", "52"))).endswith(
        "AV11-AV52")


def test_un_aller_sans_segment_reste_cachable():
    """Un vol dont les segments n'ont pas été capturés ne doit pas faire
    lever la construction de clé : il partage alors le sort des autres
    sans segment, dégradation acceptable — jamais une exception en plein
    run."""
    from self_transfer_query import cle_retour

    q = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")
    assert cle_retour(q, _Aller()).endswith(":")
