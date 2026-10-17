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
