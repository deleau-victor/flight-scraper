"""La charge sur le compte connecté : comptée, annoncée, jamais interrompue.

Aucun test ne touche le réseau : Playwright et ses indirections sont des
doublures (voir `test_transport_connecte`).
"""

import asyncio
import sys
import types

import pytest

import fast_flights_patch as P
import main
from scrapers import booking_panel, charge, transport_connecte
from scrapers.charge import (
    RUN_CHAUD,
    BUDGET_PAR_RUN, chargements, compter_chargement, depassement,
)
from scrapers.transport_connecte import PROFIL_ENV, contexte_connecte

# Capturée à la collecte : le conftest remplace `P._sonder_session` par une
# doublure pour chaque test, et c'est le VRAI chemin qu'on veut ici.
_SONDE_REELLE = P._sonder_session


def test_le_budget_depasse_est_annonce(capsys):
    for _ in range(BUDGET_PAR_RUN + 1):
        compter_chargement()
    assert depassement() is True
    assert "budget" in capsys.readouterr().out.lower()


def test_le_budget_n_interrompt_PAS_le_run():
    """Un run coupé au milieu laisse un cache à moitié écrit et des offres
    sans prix. Avertir, pas tuer."""
    for _ in range(BUDGET_PAR_RUN * 2):
        compter_chargement()
    assert chargements() == BUDGET_PAR_RUN * 2


def test_pile_au_budget_rien_n_est_annonce(capsys):
    for _ in range(BUDGET_PAR_RUN):
        compter_chargement()
    assert depassement() is False
    assert capsys.readouterr().out == ""


def test_le_depassement_est_annonce_une_fois(capsys):
    for _ in range(BUDGET_PAR_RUN * 2):
        compter_chargement()
    assert capsys.readouterr().out.lower().count("budget") == 1


def test_l_avertissement_nomme_un_ordre_de_grandeur_et_un_remede(capsys):
    for _ in range(BUDGET_PAR_RUN + 1):
        compter_chargement()
    sortie = capsys.readouterr().out
    assert str(RUN_CHAUD) in sortie and "ne relance pas" in sortie


# --- les deux transports -----------------------------------------------------


class _Timeout(Exception):
    """Le `TimeoutError` de la doublure de Playwright."""


class _Locator:
    first = None

    def __init__(self, page=None):
        self.first = self
        self.page = page

    async def count(self):
        return 0

    async def all_text_contents(self):
        return ["€571"]

    async def wait_for(self, **kw):
        if self.page is not None and self.page.attentes_qui_echouent > 0:
            self.page.attentes_qui_echouent -= 1
            raise _Timeout("panneau absent")


class _Page:
    url = "https://x/"

    def __init__(self):
        self.gotos = 0
        self.reloads = 0
        self.attentes_qui_echouent = 0

    async def goto(self, url, **kw):
        self.gotos += 1

    async def wait_for_timeout(self, ms):
        pass

    async def reload(self, **kw):
        self.reloads += 1

    def locator(self, sel):
        return _Locator(self)

    async def content(self):
        return "<html></html>"


class _Contexte:
    def __init__(self):
        self.page = _Page()

    async def add_cookies(self, c):
        pass

    async def new_page(self):
        return self.page

    async def close(self):
        pass


class _FauxPlaywright:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def faux_firefox(monkeypatch):
    """Playwright et les deux indirections, doublés — et le profil vivant SEMÉ.

    Semé parce que les tests qui prennent cette fixture traversent les sites
    copieurs, et qu'un worker ne sème JAMAIS : sa résolution lève si le vivant
    manque (le semis appartient à la sonde de frontière, qui tourne avant toute
    phase). La graine de `conftest` est vide, donc ce semis ne copie rien.
    """
    transport_connecte.profil_de_travail()
    ctx = _Contexte()

    async def lancer(p, travail):
        return ctx

    async def furtif(c):
        pass

    faux = types.ModuleType("playwright.async_api")
    faux.async_playwright = lambda: _FauxPlaywright()
    faux.TimeoutError = _Timeout
    monkeypatch.setitem(sys.modules, "playwright.async_api", faux)
    monkeypatch.setattr(transport_connecte, "_lancer", lancer)
    monkeypatch.setattr(transport_connecte, "_appliquer_furtif", furtif)
    return ctx


def test_un_contexte_connecte_compte_un_chargement(faux_firefox):
    async def corps():
        async with contexte_connecte(None):
            pass

    asyncio.run(corps())
    assert chargements() == 1


def test_un_contexte_qui_n_a_pas_pu_se_lancer_ne_compte_pas(monkeypatch):
    async def echoue(p, travail):
        raise RuntimeError("Firefox is already running")

    faux = types.ModuleType("playwright.async_api")
    faux.async_playwright = lambda: _FauxPlaywright()
    monkeypatch.setitem(sys.modules, "playwright.async_api", faux)
    monkeypatch.setattr(transport_connecte, "_lancer", echoue)

    async def corps():
        async with contexte_connecte(None):
            pass

    with pytest.raises(RuntimeError):
        asyncio.run(corps())
    assert chargements() == 0


def test_une_recherche_compte_exactement_un_chargement(faux_firefox):
    """Pas deux : la recherche passe par `contexte_connecte`, qui compte déjà."""
    fetch = P.fl_pw.fetch_with_playwright
    asyncio.run(fetch("https://x/search?tfs=A"))
    assert chargements() == 1


def test_une_recherche_refusee_ne_compte_rien(monkeypatch, faux_firefox):
    monkeypatch.delenv(PROFIL_ENV, raising=False)
    with pytest.raises(RuntimeError):
        asyncio.run(P.fl_pw.fetch_with_playwright("https://x/search?tfs=A"))
    assert chargements() == 0


def test_le_rechargement_du_panneau_compte_un_chargement_de_plus():
    page = _Page()
    asyncio.run(booking_panel._recharger(page))
    assert page.reloads == 1
    assert chargements() == 1


# --- le MONTAGE : les tests ci-dessus vérifient les pièces, ceux-ci le fil ----


def test_le_panneau_qui_se_recharge_compte_ses_deux_chargements(faux_firefox):
    """Passe par `fetch_html_async`, pas par `_recharger` : si le rechargement
    y est recâblé sur `page.reload` en direct, le compteur le rate — et c'est
    la source du run à 636 chargements."""
    faux_firefox.page.attentes_qui_echouent = 1
    asyncio.run(booking_panel.fetch_html_async("https://x/booking", ".prete"))
    assert faux_firefox.page.reloads == 1
    assert chargements() == 2


def test_la_sonde_de_session_compte_un_chargement(faux_firefox, tmp_path):
    """Le vrai chemin de `_sonder_session` : les tests du régime la doublent."""
    # `gardien=False` : c'est le chemin par COPIE qui compte dans
    # `contexte_connecte` ; le gardien compte son chargement lui-même, et
    # `test_gardien` l'épingle de son côté.
    asyncio.run(_SONDE_REELLE(str(tmp_path), gardien=False))
    assert chargements() == 1


# --- le rapport de fin de run --------------------------------------------------


def test_sans_chargement_le_rapport_se_tait(capsys):
    main._rapporter_charge()
    assert capsys.readouterr().out == ""


def test_le_rapport_donne_le_repere_du_budget(capsys):
    for _ in range(RUN_CHAUD):
        compter_chargement()
    capsys.readouterr()
    main._rapporter_charge()
    sortie = capsys.readouterr().out
    assert f"{RUN_CHAUD} chargements" in sortie and str(BUDGET_PAR_RUN) in sortie
    assert "au-delà" not in sortie


def test_le_rapport_d_un_depassement_nomme_le_remede(capsys):
    for _ in range(BUDGET_PAR_RUN + 1):
        compter_chargement()
    capsys.readouterr()
    main._rapporter_charge()
    sortie = capsys.readouterr().out
    assert "au-delà" in sortie and "repos" in sortie


def test_la_cloture_du_run_rapporte_la_charge(capsys):
    compter_chargement()
    main._rapporter_regime()
    assert "1 chargements" in capsys.readouterr().out


# --- le consentement : les DEUX voies posent les mêmes cookies ---------------


def _cookies_poses(faux_firefox):
    vus = []

    async def ajoute(c):
        vus.extend(c)

    faux_firefox.add_cookies = ajoute
    return vus


def test_le_panneau_pose_les_cookies_de_consentement(faux_firefox):
    """Sans eux /booking part sur consent.google.com et le panneau n'existe
    jamais (0 ligne vendeur)."""
    from scrapers.transport_connecte import CONSENTEMENT

    vus = _cookies_poses(faux_firefox)
    asyncio.run(booking_panel.fetch_html_async("https://x/booking", ".prete"))
    assert vus == list(CONSENTEMENT)


def test_la_recherche_pose_les_memes_cookies_de_consentement(faux_firefox):
    from scrapers.transport_connecte import CONSENTEMENT

    vus = _cookies_poses(faux_firefox)
    asyncio.run(P.fl_pw.fetch_with_playwright("https://x/search?tfs=A"))
    assert vus == list(CONSENTEMENT)
