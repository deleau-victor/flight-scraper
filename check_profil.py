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

    uv run python check_profil.py              # session seule
    uv run python check_profil.py --panneau    # + compte de vendeurs,
                                               # une seule page chargée
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import dataclasses
from dataclasses import dataclass

#: Le remède, nommé dans le verdict : un diagnostic sans remède fait
#: rouvrir la même enquête.
_REMEDE = (
    "Connecte-toi sur myaccount.google.com dans TON Firefox, FERME-le "
    "entièrement, puis recopie les fichiers de session vers ff-profil "
    "(procédure : docs/superpowers/2026-10-10-tarifs-ota-decouverte.md)."
)


#: En dessous de combien de vendeurs un panneau est jugé pauvre. Le
#: gabarit riche en sert 10 à 13 (mesuré le 2026-10-18 : 10, 11, 12), le
#: pauvre 1 à 4.
SEUIL_PANNEAU_RICHE = 6


@dataclass(frozen=True)
class Verdict:
    session_vivante: bool
    furtif_actif: bool
    resume: str
    #: `None` quand aucun panneau n'a été chargé : le mode rapide ne doit
    #: rien affirmer sur un compte qu'il n'a pas mesuré.
    vendeurs: int | None = None

    @property
    def pret(self) -> bool:
        """Les treize vendeurs exigeaient DEUX facteurs — il y en a trois.

        Le 2026-10-18 au soir, le propriétaire était connecté dans son
        propre navigateur, non automatisé, et ne voyait plus que 2-4
        vendeurs. Session valide et panneau pauvre peuvent donc
        coexister : un contrôle qui ne regarderait que les deux premiers
        facteurs dirait « tout va bien » au moment précis où ça ne va
        pas.
        """
        if not (self.session_vivante and self.furtif_actif):
            return False
        if self.vendeurs is None:
            return True
        return self.vendeurs >= SEUIL_PANNEAU_RICHE


def juger(url_finale: str, *, webdriver: bool,
          vendeurs: int | None = None) -> Verdict:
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
    elif vendeurs is not None and vendeurs < SEUIL_PANNEAU_RICHE:
        resume = (
            f"session vivante, navigateur non détecté, et pourtant "
            f"{vendeurs} vendeur(s) : le panneau est PAUVRE malgré les "
            f"deux facteurs.\n"
            f"  → cause la plus probable : un bridage lié au VOLUME. Le "
            f"2026-10-18, ~2 500 chargements de panneau en une journée "
            f"depuis un seul compte ont précédé exactement ce symptôme, "
            f"y compris dans le navigateur personnel du propriétaire.\n"
            f"  → laisser reposer quelques heures, puis refaire CE "
            f"contrôle avant de relancer un run complet.")
    elif vendeurs is not None:
        resume = (f"session vivante, navigateur non détecté, "
                  f"{vendeurs} vendeurs — le gabarit riche est servi")
    else:
        resume = "session VIVANTE et navigateur non détecté — 13 vendeurs attendus"
    return Verdict(vivante, furtif, resume, vendeurs)


def legs_de_controle(offres):
    """Un itinéraire de contrôle, tiré du DERNIER classement.

    Codé en dur il se périmerait : les dates passent, les vols
    disparaissent, et le contrôle finirait par mesurer sa propre
    obsolescence plutôt que le compte de vendeurs. Le dernier
    `final_ranking.csv` est à jour par construction.

    On prend la première offre épinglable — une offre sans segments ne
    donnerait aucune URL de panneau. Rend `None` si aucune ne l'est :
    mieux vaut dire qu'on ne peut pas mesurer que mesurer autre chose.
    """
    from scrapers.booking_enrichment import tickets_for_offer

    for offre in offres:
        try:
            billets = tickets_for_offer(offre)
        except Exception:
            continue
        if billets and billets[0].legs:
            return list(billets[0].legs)
    return None


async def _sonder(profil: str, legs=None) -> Verdict:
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
                url_session = page.url
                automatise = await page.evaluate("() => navigator.webdriver")

                vendeurs = None
                if legs is not None:
                    # UNE page. Le contrôle doit pouvoir se refaire
                    # souvent sans peser : c'est précisément le volume
                    # qui est en cause.
                    from scrapers.booking_panel import (
                        PANEL_READY, booking_url, build_tfs,
                        parse_booking_options,
                    )

                    await page.goto(
                        booking_url(build_tfs(legs, trip="round-trip"),
                                    locale="en-US"),
                        wait_until="domcontentloaded", timeout=30000)
                    try:
                        await page.locator(PANEL_READY).first.wait_for(
                            timeout=15000)
                    except Exception:
                        pass
                    vendeurs = len(parse_booking_options(
                        await page.content()))

                return juger(url_session, webdriver=automatise,
                             vendeurs=vendeurs)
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

    legs = None
    if "--panneau" in sys.argv:
        from models import load_flights_from_csv

        try:
            legs = legs_de_controle(
                load_flights_from_csv("data/final_ranking.csv"))
        except Exception as exc:
            print(f"  (pas d'itinéraire de contrôle : {type(exc).__name__})")
        if legs is None:
            print("  aucune offre épinglable dans data/final_ranking.csv : "
                  "le compte de vendeurs ne sera pas mesuré.")

    verdict = asyncio.run(_sonder(profil, legs))
    print(f"\n  {verdict.resume}\n")
    return 0 if verdict.pret else 1


if __name__ == "__main__":
    sys.exit(main())
