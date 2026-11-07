"""« Aucun vol » est un RÉSULTAT, pas une panne — des deux côtés.

MESURÉ au run du 2026-11-07 : BVA→LIM expire au bout de 12 s, la route est
classée « non testée », rien n'est mémorisé, et elle sera resondée à chaque
run. Elle était pourtant connue MORTE depuis le 2026-10-17 (0 date valide
sur 12) ; son entrée a expiré et la connaissance s'est perdue. ~13
chargements par run, indéfiniment.

Il y a DEUX verrous en série sur ce chemin, et il fallait les deux :

  1. le TRANSPORT attend `.eQ35Ce`, qui n'arrive jamais sur une page sans
     vol — timeout, et la page est perdue avec l'exception ;
  2. `parse_response` lève `RuntimeError("No flights found")` au lieu de
     rendre un résultat vide.

Le docstring de la sonde du préfiltre dit déjà la règle : « "aucun vol" est
un résultat (la route est peut-être morte), une exception est une absence de
résultat (on n'a pas pu savoir). Les confondre, c'est mémoriser sept jours
une panne comme si c'était une propriété de la route. »
"""

from pathlib import Path

import pytest

import fast_flights_patch as ffp

FIXTURES = Path(__file__).parent / "fixtures"
SANS_VOL = (FIXTURES / "recherche_sans_vol.html").read_text(encoding="utf-8")


class _Reponse:
    status_code = 200

    def __init__(self, html):
        self.text = html
        self.text_markdown = html
        self.text_content = html


# ---------------------------------------------- verrou 2 : parse_response

def test_une_page_sans_vol_rend_un_resultat_VIDE_au_lieu_de_lever():
    ffp.patch_fast_flights_layovers()
    from fast_flights import core

    resultat = core.parse_response(_Reponse(SANS_VOL))
    assert resultat.flights == []


def test_une_page_CASSEE_leve_toujours():
    """La sûreté : seule une page RENDUE sans vol devient un résultat vide.

    Une réponse tronquée doit continuer à lever, sinon une panne de réseau
    s'écrirait « route morte » dans un cache à TTL de sept jours.
    """
    ffp.patch_fast_flights_layovers()
    from fast_flights import core

    with pytest.raises(Exception):
        core.parse_response(_Reponse("<html><body>Error 500</body></html>"))


# ------------------------------------------------- verrou 1 : le transport

class _Locator:
    def __init__(self, leve):
        self._leve = leve

    @property
    def first(self):
        return self

    async def count(self):
        return 0

    async def wait_for(self, timeout=None):
        if self._leve:
            from playwright.async_api import TimeoutError as PWTimeout

            raise PWTimeout("Timeout 12000ms exceeded.")


class _Page:
    def __init__(self, html, leve=True):
        self._html = html
        self._leve = leve

    def locator(self, _sel):
        return _Locator(self._leve)

    async def goto(self, _url, timeout=None):
        return None

    async def content(self):
        return self._html


class _Contexte:
    def __init__(self, page):
        self._page = page

    async def add_cookies(self, _c):
        return None

    async def new_page(self):
        return self._page


async def _rien():
    return None


def _installer(monkeypatch, page):
    import contextlib

    @contextlib.asynccontextmanager
    async def faux_contexte(_profil):
        yield _Contexte(page)

    monkeypatch.setattr(ffp, "profil_de_travail_sans_semis", lambda: "/profil")
    monkeypatch.setattr(ffp, "url_avec_jeton", lambda u: u)
    monkeypatch.setattr(ffp, "attendre_prix_stables", lambda _p, **_k: _rien())
    monkeypatch.setattr(ffp, "contexte_connecte", faux_contexte)
    ffp.patch_fast_flights_timeout()


async def test_le_transport_REND_une_page_sans_vol_au_lieu_de_lever(monkeypatch):
    """Le câblage. Sans lui, `page_sans_vols` reste du code mort et la page
    part avec l'exception — on ne peut même pas la regarder."""
    import fast_flights.local_playwright as fl_pw

    _installer(monkeypatch, _Page(SANS_VOL, leve=True))
    html = await fl_pw.fetch_with_playwright("https://exemple/search?tfs=X")
    assert html == SANS_VOL


async def test_le_transport_LAISSE_LEVER_quand_la_page_n_a_pas_rendu(monkeypatch):
    """L'autre moitié, et celle qui protège : un timeout sur une page qui
    n'a pas rendu reste un timeout."""
    import fast_flights.local_playwright as fl_pw
    from playwright.async_api import TimeoutError as PWTimeout

    _installer(monkeypatch, _Page("<html><body></body></html>", leve=True))
    with pytest.raises(PWTimeout):
        await fl_pw.fetch_with_playwright("https://exemple/search?tfs=X")
