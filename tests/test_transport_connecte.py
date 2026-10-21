"""Le transport connecté partagé — sans Playwright, sans réseau."""

import sys
import types

from scrapers import transport_connecte


class _FauxContexte:
    def __init__(self):
        self.ferme = False

    async def close(self):
        self.ferme = True


class _FauxPlaywright:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _brancher(monkeypatch, travaux=None, applique=None):
    """Remplace Playwright et les deux indirections ; rend le contexte."""
    ctx = _FauxContexte()

    async def faux_lancer(p, travail):
        if travaux is not None:
            travaux.append(travail)
        return ctx

    async def faux_furtif(c):
        if applique is not None:
            applique.append(c)

    faux = types.ModuleType("playwright.async_api")
    faux.async_playwright = lambda: _FauxPlaywright()
    monkeypatch.setitem(sys.modules, "playwright.async_api", faux)
    monkeypatch.setattr(transport_connecte, "_lancer", faux_lancer)
    monkeypatch.setattr(transport_connecte, "_appliquer_furtif", faux_furtif)
    return ctx


async def test_le_contexte_copie_le_profil_et_ne_touche_pas_l_original(
        tmp_path, monkeypatch):
    """Le verrou de `launch_persistent_context` est exclusif : deux
    contextes sur le même répertoire se bloquent."""
    appels = []
    travaux = []
    monkeypatch.setattr(
        transport_connecte, "_copie_de_travail",
        lambda src, dst: appels.append((src, dst)) or dst)
    ctx = _brancher(monkeypatch, travaux=travaux)
    async with transport_connecte.contexte_connecte("/profil") as c:
        assert c is ctx
    assert appels and appels[0][0] == "/profil"
    assert appels[0][1] != "/profil", "jamais sur l'original"
    assert travaux == [appels[0][1]], "Firefox travaille sur la copie"
    assert ctx.ferme


async def test_le_furtif_est_applique_au_contexte(monkeypatch):
    """`navigator.webdriver = False` est l'un des deux facteurs."""
    applique = []
    ctx = _brancher(monkeypatch, applique=applique)
    monkeypatch.setattr(
        transport_connecte, "_copie_de_travail", lambda s, d: d)
    async with transport_connecte.contexte_connecte("/profil"):
        pass
    assert applique == [ctx], "sans furtif, Google sert le gabarit pauvre"


async def test_sans_profil_le_contexte_est_anonyme_et_ne_copie_rien(
        monkeypatch):
    copies = []
    monkeypatch.setattr(
        transport_connecte, "_copie_de_travail",
        lambda s, d: copies.append(s))
    ctx = _brancher(monkeypatch)
    async with transport_connecte.contexte_connecte(None) as c:
        assert c is ctx
    assert copies == []


async def test_le_contexte_est_ferme_meme_si_le_corps_leve(monkeypatch):
    ctx = _brancher(monkeypatch)
    try:
        async with transport_connecte.contexte_connecte(None):
            raise RuntimeError("boum")
    except RuntimeError:
        pass
    assert ctx.ferme


def test_une_seule_definition_de_la_variable_d_environnement():
    """Pas d'`is` : Python interne les littéraux, il rendrait True même
    avec deux définitions. On interdit l'affectation dans `booking_panel`."""
    import ast
    import inspect

    from scrapers import booking_panel
    assert transport_connecte.PROFIL_ENV == "FLIGHT_SCRAPER_FIREFOX_PROFILE"
    assert booking_panel.PROFIL_ENV == transport_connecte.PROFIL_ENV
    affectations = [
        n for n in ast.walk(ast.parse(inspect.getsource(booking_panel)))
        if isinstance(n, (ast.Assign, ast.AnnAssign))
        and any(isinstance(c, ast.Name) and c.id == "PROFIL_ENV"
                for c in (n.targets if isinstance(n, ast.Assign)
                          else [n.target]))
    ]
    assert not affectations, "PROFIL_ENV ne se définit que dans transport_connecte"
