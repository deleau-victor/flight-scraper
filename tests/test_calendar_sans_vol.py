"""Une route sans vol n'est pas une panne, dans la phase calendaire non plus.

MESURÉ aux runs du 2026-11-07 : `❌ CRL→LIM: TimeoutError: Locator.wait_for:
Timeout 12000ms exceeded. (13.0s)` à chaque run. Google répond une page
COMPLÈTE qui dit « No options matching your search » — vérifié à l'œil par le
propriétaire sur BVA, même symptôme.

Le correctif existait déjà (`page_sans_vols`), mais il n'était câblé que sur
le transport de `fast_flights`. La phase calendaire a son PROPRE code
Playwright et attendait le même sélecteur sans la garde : deux sites d'appel,
un seul réparé. Une mutation prouve qu'un appel existe, jamais qu'il n'en
manque pas un autre.

Coût du défaut : 13 secondes par route morte et par run, plus un `❌` qui
ressemble à une panne alors que c'est une réponse. Les chargements, eux, ne
sont pas comptés ici — ce contexte est un Chromium anonyme, pas
`contexte_connecte`.
"""

import pathlib

import pytest

import scrapers.calendar_picker_scraper as cal

SANS_VOL = (pathlib.Path(__file__).parent / "fixtures"
            / "recherche_sans_vol.html").read_text(encoding="utf-8")


class _Locator:
    def __init__(self, leve):
        self._leve = leve

    async def wait_for(self, timeout=None):
        if self._leve:
            raise TimeoutError("Timeout 12000ms exceeded.")

    async def click(self, timeout=None):
        return None


class _Page:
    def __init__(self, html, leve=True):
        self._html, self._leve = html, leve
        self.clics = 0

    def on(self, _evt, _cb):
        return None

    def locator(self, _sel):
        return _Locator(self._leve)

    async def goto(self, _url, timeout=None):
        return None

    async def content(self):
        return self._html


def _installer(monkeypatch, page):
    import contextlib

    class _Ctx:
        async def new_page(self):
            return page

    @contextlib.asynccontextmanager
    async def faux_contexte():
        yield _Ctx()

    monkeypatch.setattr(cal, "_stealth_browser_context", faux_contexte)
    monkeypatch.setattr(cal, "_dismiss_consent_fallback",
                        lambda _p: _rien())


async def _rien():
    return None


async def test_une_route_SANS_VOL_rend_zero_cellule_sans_lever(monkeypatch):
    """CRL→LIM : la page a rendu et ne propose rien. Zéro cellule est la
    bonne réponse — pas une exception qui se lit comme une panne."""
    from datetime import date

    _installer(monkeypatch, _Page(SANS_VOL, leve=True))
    cellules = await cal._scrape_calendar_for_route_uncached(
        "CRL", "LIM", date(2027, 4, 28), date(2027, 5, 1), [21])
    assert cellules == []


async def test_une_page_QUI_N_A_PAS_RENDU_leve_toujours(monkeypatch):
    """La sûreté, identique à celle du transport : on exige la PREUVE que
    l'application a rendu. Une réponse tronquée reste une panne, sinon une
    coupure réseau se lirait comme « cette route n'a aucun vol »."""
    from datetime import date

    _installer(monkeypatch, _Page("<html><body></body></html>", leve=True))
    with pytest.raises(Exception):
        await cal._scrape_calendar_for_route_uncached(
            "CRL", "LIM", date(2027, 4, 28), date(2027, 5, 1), [21])
