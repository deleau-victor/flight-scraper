"""Le profil Firefox porte-t-il encore une session Google vivante ?

Le registre du 2026-10-10 nomme la fraîcheur du profil « le risque
résiduel, et il est silencieux ». Le 2026-10-17 il a coûté un run entier :
161 panneaux appauvris sur 161 lectures, toutes les offres enrichies
depuis quatre vendeurs au lieu de treize, et quatre diagnostics
successifs avant d'en trouver la cause. Ce script lui donne une voix.

Il vérifie les DEUX facteurs, parce que les treize vendeurs tiennent à
leur interaction et non à l'un d'eux (mesuré le 2026-10-10) :

    loggé   navigator.webdriver   vendeurs
    oui     True                        4
    non     False                       4
    oui     False                      13

À noter : `google_session.py` écrit un état dans `google-session.json`
que **le scraper ne lit jamais**. Le scraper lit le RÉPERTOIRE de profil
désigné par `FLIGHT_SCRAPER_FIREFOX_PROFILE`. C'est celui-ci qu'on
vérifie.

    uv run python check_profil.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from dataclasses import dataclass

#: Le remède, nommé dans le verdict : un diagnostic sans remède fait
#: rouvrir la même enquête.
_REMEDE = (
    "Connecte-toi sur myaccount.google.com dans TON Firefox, FERME-le "
    "entièrement, puis recopie les fichiers de session vers ff-profil "
    "(procédure : docs/superpowers/2026-10-10-tarifs-ota-decouverte.md)."
)


@dataclass(frozen=True)
class Verdict:
    session_vivante: bool
    furtif_actif: bool
    resume: str

    @property
    def pret(self) -> bool:
        """Les treize vendeurs exigent les DEUX facteurs."""
        return self.session_vivante and self.furtif_actif


def juger(url_finale: str, *, webdriver: bool) -> Verdict:
    """Le verdict, séparé de toute navigation — donc testable.

    Seule `myaccount.google.com` atteste la session. Une redirection
    ailleurs — `accounts.google.com`, un captcha `/sorry/`, un
    interstitiel — ne se lit PAS comme un succès : conclure à la validité
    sur une URL inattendue rendrait ce script aussi silencieux que le
    risque qu'il surveille.
    """
    vivante = url_finale.startswith("https://myaccount.google.com")
    furtif = not webdriver

    if not vivante:
        resume = (f"session EXPIRÉE (redirigé vers {url_finale[:60]})\n"
                  f"  → {_REMEDE}")
    elif not furtif:
        resume = ("session vivante, mais navigator.webdriver = True : "
                  "Google sert 4 vendeurs à un navigateur piloté.\n"
                  "  → le furtif n'est pas appliqué au contexte")
    else:
        resume = "session VIVANTE et navigateur non détecté — 13 vendeurs attendus"
    return Verdict(vivante, furtif, resume)


async def _sonder(profil: str) -> Verdict:
    """Navigue avec le transport de production et rend le verdict."""
    from playwright.async_api import async_playwright
    from playwright_stealth import Stealth

    from scrapers.booking_panel import _copie_de_travail

    with tempfile.TemporaryDirectory() as travail:
        copie = os.path.join(travail, "profil")
        _copie_de_travail(profil, copie)
        stealth = Stealth()
        async with async_playwright() as pw:
            ctx = await pw.firefox.launch_persistent_context(
                copie, headless=True)
            try:
                await stealth.apply_stealth_async(ctx)
                page = await ctx.new_page()
                await page.goto("https://myaccount.google.com/",
                                wait_until="domcontentloaded", timeout=30000)
                await page.wait_for_timeout(3000)
                return juger(page.url,
                             webdriver=await page.evaluate(
                                 "() => navigator.webdriver"))
            finally:
                await ctx.close()


def main() -> int:
    profil = os.environ.get("FLIGHT_SCRAPER_FIREFOX_PROFILE")
    if not profil:
        print("profil:absent — FLIGHT_SCRAPER_FIREFOX_PROFILE n'est pas "
              "défini. Le scraper tournerait en anonyme : 4 vendeurs.")
        return 1
    if not os.path.isdir(profil):
        print(f"profil:introuvable — {profil}")
        return 1

    verdict = asyncio.run(_sonder(profil))
    print(f"\n  {verdict.resume}\n")
    return 0 if verdict.pret else 1


if __name__ == "__main__":
    sys.exit(main())
