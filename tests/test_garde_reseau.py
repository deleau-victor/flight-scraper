"""Le garde qui empêche la suite d'atteindre Google doit se faire ENTENDRE.

Un garde silencieux est pire qu'un garde absent : il laisse croire que la
protection fonctionne. Celui-ci a failli l'être — cf. le commentaire de
`ReseauInterdit` dans `conftest`.
"""
import asyncio

import pytest

from tests.conftest import ReseauInterdit
from tests.test_search_request import requete_aller_retour


def test_le_garde_ne_derive_pas_d_exception():
    """`prefilter` rattrape `Exception` à dessein : le garde doit passer outre.

    C'est l'invariant qui rend le garde audible. Le faire dériver
    d'`Exception` le rendrait indiscernable d'une sonde en panne.
    """
    assert issubclass(ReseauInterdit, BaseException)
    assert not issubclass(ReseauInterdit, Exception)


def test_traverser_le_vrai_prefiltrage_fait_echouer_le_test():
    """Le MONTAGE : pas le garde seul, mais le garde vu depuis le préfiltre.

    `_test_route_async` rattrape `Exception` pour distinguer « sonde en
    panne » de « route morte ». Un garde dérivé d'`Exception` serait avalé
    là, et le test resterait vert en comptant les sondes comme erreurs.
    """
    import prefilter

    with pytest.raises(ReseauInterdit):
        asyncio.run(prefilter.prefilter_routes_async(requete_aller_retour()))
