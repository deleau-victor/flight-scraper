"""Une combinaison qui échoue doit pouvoir être rejouée.

Le run du 2026-10-18 a perdu deux offres sur deux expirations :

    ❌ CDG→LIM 2027-05-01: TimeoutError: Locator.wait_for: Timeout 12000ms

La date RETOUR n'y figure pas. Impossible, donc, de rejouer la
combinaison pour savoir si elle rend des résultats — et c'est
précisément ce qu'il faudrait savoir, parce que la phase 2 refuse de
rejouer les timeouts sur l'hypothèse qu'ils signifient « aucun résultat
pour cette combinaison » (`fast_flights_scraper.py:198`). Un diagnostic
qu'on ne peut pas reproduire ne peut pas trancher son hypothèse.

Les lignes de SUCCÈS portent déjà les deux dates. L'asymétrie est le
défaut : c'est la ligne d'échec qui en a le plus besoin.
"""

from datetime import date

from scrapers.fast_flights_scraper import libelle_combinaison


def test_le_libelle_porte_les_deux_dates():
    assert libelle_combinaison("CDG", "LIM",
                               date(2027, 5, 1), date(2027, 5, 23)) == (
        "CDG→LIM 2027-05-01 → 2027-05-23")


def test_un_aller_simple_n_invente_pas_de_retour():
    assert libelle_combinaison("MAD", "LIM", date(2027, 5, 1), None) == (
        "MAD→LIM 2027-05-01")


def test_le_libelle_accepte_des_chaines_comme_des_dates():
    """Les appelants ne passent pas tous des `date` : le libellé ne doit
    pas lever au milieu d'un rapport d'erreur, là où il est le plus
    attendu."""
    assert libelle_combinaison("CDG", "LIM", "2027-05-01", "2027-05-23") == (
        "CDG→LIM 2027-05-01 → 2027-05-23")


# ════════ un timeout de la phase 2 se rejoue ════════
#
# Le code refusait de les rejouer, sur cette hypothèse :
#
#     « Pas de retry sur TimeoutError : indique probablement
#       "no result round-trip" pour cette combinaison, pas un blip
#       transient. Retry coûterait 35-45s pour rien. »
#
# MESURÉE FAUSSE le 2026-10-18. La combinaison perdue par le run —
# ORY→LIM 2027-05-01 → 2027-05-23, identifiable grâce au libellé
# complet ci-dessus — rejouée à la main rend **103 vols, trois fois sur
# trois**, minimum 1030 €. Le timeout était transitoire.

import asyncio

import pytest

from scrapers import fast_flights_scraper as ffs


class _TimeoutPlaywright(Exception):
    """Playwright ne dérive pas du `TimeoutError` natif — la phase 2
    teste le NOM de la classe, et ce test doit respecter cette forme."""


_TimeoutPlaywright.__name__ = "TimeoutError"


async def test_un_timeout_de_la_phase_2_se_rejoue(monkeypatch):
    appels = []

    def _recherche(*a, **k):
        appels.append(a)
        if len(appels) < 2:
            raise _TimeoutPlaywright("Locator.wait_for: Timeout 12000ms")
        return "résultat"

    monkeypatch.setattr(ffs, "search_flights_sync", _recherche)
    monkeypatch.setattr(ffs, "USE_CACHE", False)
    _vrai_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda _: _vrai_sleep(0))

    res, depuis_cache = await ffs.search_with_retry_async(
        "2027-05-01", "2027-05-23", "ORY", "LIM")

    assert len(appels) == 2, f"le timeout doit être rejoué : {appels}"
    assert res == "résultat"


async def test_un_timeout_persistant_finit_par_lever(monkeypatch):
    """La reprise reste bornée : une combinaison vraiment morte ne doit
    pas coûter un nombre illimité de tentatives à 35-45 s pièce."""
    appels = []

    def _recherche(*a, **k):
        appels.append(a)
        raise _TimeoutPlaywright("Locator.wait_for: Timeout 12000ms")

    monkeypatch.setattr(ffs, "search_flights_sync", _recherche)
    monkeypatch.setattr(ffs, "USE_CACHE", False)
    _vrai_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda _: _vrai_sleep(0))

    with pytest.raises(Exception):
        await ffs.search_with_retry_async(
            "2027-05-01", "2027-05-23", "ORY", "LIM")

    assert len(appels) == ffs.MAX_RETRIES + 1, (
        f"{len(appels)} tentatives pour un budget de {ffs.MAX_RETRIES}")


async def test_la_derniere_pause_n_est_pas_payee_pour_rien(monkeypatch):
    """Après la dernière tentative il n'y a plus d'essai derrière.

    Les pauses de cette phase valent 5 à 15 s. Une de trop par
    combinaison morte, sur un run qui en compte plusieurs, c'est du
    temps mort pur. Même garantie que pour la lecture du panneau.
    """
    pauses = []
    _vrai_sleep = asyncio.sleep

    def _recherche(*a, **k):
        raise _TimeoutPlaywright("Locator.wait_for: Timeout 12000ms")

    async def _pause(secondes):
        pauses.append(secondes)
        await _vrai_sleep(0)

    monkeypatch.setattr(ffs, "search_flights_sync", _recherche)
    monkeypatch.setattr(ffs, "USE_CACHE", False)
    monkeypatch.setattr(asyncio, "sleep", _pause)

    with pytest.raises(Exception):
        await ffs.search_with_retry_async(
            "2027-05-01", "2027-05-23", "ORY", "LIM")

    assert len(pauses) == ffs.MAX_RETRIES, (
        f"{len(pauses)} pauses pour {ffs.MAX_RETRIES + 1} tentatives : "
        f"la dernière ne doit pas être payée")
