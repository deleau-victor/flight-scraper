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


async def test_le_corps_du_furtif_l_applique_au_contexte_et_non_a_l_instance(
        monkeypatch):
    """`_appliquer_furtif` est doublé partout ailleurs : son CORPS n'avait
    aucun test. Appliquer `Stealth` à l'instance (ou à autre chose que le
    contexte) ne casserait rien d'apparent et ne ferait apparaître que 4
    vendeurs au lieu de 13 — la dégradation silencieuse du projet."""
    recus = []

    class FauxStealth:
        async def apply_stealth_async(self, cible):
            recus.append(cible)

    faux = types.ModuleType("playwright_stealth")
    faux.Stealth = FauxStealth
    monkeypatch.setitem(sys.modules, "playwright_stealth", faux)
    ctx = object()
    await transport_connecte._appliquer_furtif(ctx)
    assert len(recus) == 1 and recus[0] is ctx


async def test_le_lancement_fixe_la_locale_et_le_fuseau(monkeypatch):
    """`en-US` est OBLIGATOIRE : `parse_booking_options` ne lit que les
    montants à virgule des milliers et les ordinaux anglais. Le fuseau, lui,
    a changé : les recherches avaient `America/New_York`."""
    recus = {}

    class FauxFirefox:
        async def launch_persistent_context(self, travail, **kw):
            recus.update(kw)
            return object()

    faux_p = types.SimpleNamespace(firefox=FauxFirefox())
    await transport_connecte._lancer(faux_p, "/travail")
    assert recus["locale"] == "en-US"
    assert recus["timezone_id"] == "Europe/Paris"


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


def test_une_seule_definition_des_cookies_de_consentement():
    """Même domaine, même transport : panneau et recherches posent LES MÊMES
    cookies. Interdit une seconde affectation dans l'un ou l'autre."""
    import ast
    import inspect

    import fast_flights_patch
    from scrapers import booking_panel

    assert booking_panel.CONSENTEMENT is transport_connecte.CONSENTEMENT
    assert fast_flights_patch.CONSENTEMENT is transport_connecte.CONSENTEMENT
    assert {c["name"] for c in transport_connecte.CONSENTEMENT} == {
        "CONSENT", "SOCS"}
    for module in (booking_panel, fast_flights_patch):
        affectations = [
            n for n in ast.walk(ast.parse(inspect.getsource(module)))
            if isinstance(n, ast.Assign)
            and any(isinstance(c, ast.Name) and c.id == "CONSENTEMENT"
                    for c in n.targets)
        ]
        assert affectations == [], f"{module.__name__} redéfinit CONSENTEMENT"
        assert '"SOCS"' not in inspect.getsource(module), (
            f"{module.__name__} porte un cookie de consentement en dur")
