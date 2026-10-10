"""Capture et vérifie une session Google pour le scraper.

Pourquoi cet outil existe. Mesuré le 2026-10-10 sur MAD→LIM (Plus Ultra
PU301/PU302, 2027-04-30 → 2027-05-21) : une session anonyme voit **4 vendeurs**
dont le meilleur à 571 €, tandis qu'une session connectée en voit **13** dont
le meilleur à **471 €**. Soit 100 € d'écart, et une remise de 30 % au lieu de
15 %.

Trois hypothèses ont été éliminées par la mesure avant d'en arriver là :

- l'URL — l'URL EXACTE d'une session connectée, rejouée en anonyme, rend 4 ;
- le jeton `tfu` — trois variantes construites avec notre propre jeton de
  recherche rendent 4, comme la requête sans `tfu` du tout ;
- la locale — 4 vendeurs en `en-US`, en `fr` et en `es`, aux mêmes prix.

La seule variable restante est l'identité de qui demande.

Usage :

    uv run python google_session.py          # capture puis vérifie
    uv run python google_session.py --check   # vérifie seulement

Le fichier d'état contient des cookies de session VIVANTS : il est écrit hors
du dépôt, en 0600, et ne doit jamais être partagé ni committé.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from pathlib import Path

import fast_flights_patch as P  # noqa: F401  (patch des timeouts et du consent)
from playwright.async_api import async_playwright
from playwright_stealth import Stealth
from selectolax.lexbor import LexborHTMLParser

from scrapers.booking_panel import PANEL_READY

#: Hors du dépôt, délibérément : un fichier qui n'est pas dans l'arbre de
#: travail ne peut pas être committé par accident, même avec `git add -f`.
ETAT = Path.home() / ".config" / "flight-scraper" / "google-session.json"

#: Le témoin de la mesure. Si cette page rend 13 vendeurs, la session marche ;
#: si elle en rend 4, elle ne vaut pas mieux que l'anonymat.
TFS_TEMOIN = (
    "CBwQAhpEEgoyMDI3LTA0LTMwIh8KA01BRBIKMjAyNy0wNC0zMBoDTElNKgJQVTIDMzAxagcIAR"
    "IDTUFEcgwIAhIIL20vMGxwZmgaRBIKMjAyNy0wNS0yMSIfCgNMSU0SCjIwMjctMDUtMjEaA01B"
    "RCoCUFUyAzMwMmoMCAISCC9tLzBscGZocgcIARIDTUFEQAFIAXABggELCP___________wGYAQE"
)
URL_TEMOIN = (
    f"https://www.google.com/travel/flights/booking?tfs={TFS_TEMOIN}"
    f"&hl=en-US&gl=FR&curr=EUR"
)
VENDEURS_ANONYME = 4


async def _contexte(p, *, visible: bool, etat: Path | None):
    """Un contexte aux MÊMES réglages que le pipeline.

    L'UA et la locale doivent coïncider entre la capture et l'usage : des
    cookies posés sous une empreinte puis rejoués sous une autre sont
    exactement ce qu'un anti-robot cherche.
    """
    navigateur = await p.chromium.launch(
        headless=not visible,
        args=["--disable-blink-features=AutomationControlled"],
    )
    ctx = await navigateur.new_context(
        locale="en-US",
        timezone_id="Europe/Paris",
        user_agent=P.REALISTIC_UA,
        storage_state=str(etat) if etat and etat.exists() else None,
    )
    await Stealth().apply_stealth_async(ctx)
    return navigateur, ctx


def _lignes_vendeur(html: str) -> list[str]:
    """Lecture BRUTE des lignes, sans passer par `parse_booking_options`.

    Ce parseur-là n'accepte que le format en-US (« €571 ») : mesuré, il rend
    zéro ligne sur une page française (« 571 € »). Pour un diagnostic, on veut
    compter ce que Google envoie, pas ce que notre motif sait lire.
    """
    conteneur = LexborHTMLParser(html).css_first("div.UUyzUc")
    if conteneur is None:
        return []
    return [
        re.sub(r"\s+", " ", ligne.text(strip=True))
        for ligne in conteneur.css("div.gN1nAc")
    ]


def _prix(ligne: str) -> int | None:
    """Prix d'une ligne, dans l'un ou l'autre ordre symbole/chiffres."""
    m = re.search(r"[€€]\s?([\d,.\s]{3,7})|([\d,.\s]{3,7})\s?[€€]", ligne)
    if m is None:
        return None
    brut = m.group(1) or m.group(2)
    chiffres = re.sub(r"\D", "", brut)
    return int(chiffres) if chiffres else None


async def capturer() -> None:
    """Ouvre un navigateur VISIBLE et attend que tu te connectes toi-même."""
    ETAT.parent.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        navigateur, ctx = await _contexte(p, visible=True, etat=None)
        page = await ctx.new_page()
        await page.goto("https://www.google.com/travel/flights", timeout=60000)

        print()
        print("  Un navigateur s'est ouvert.")
        print("  Connecte-toi à ton compte Google dedans, puis reviens ici.")
        print("  Je ne touche pas à la fenêtre : la connexion est la tienne.")
        print()
        await asyncio.get_running_loop().run_in_executor(
            None, input, "  Appuie sur Entrée une fois connecté… "
        )

        await ctx.storage_state(path=str(ETAT))
        os.chmod(ETAT, 0o600)
        await navigateur.close()

    print(f"\n  État enregistré : {ETAT}  (0600)")
    print("  Ce fichier porte des cookies de session vivants. Ne le partage pas.")


async def verifier() -> int:
    """Rend le nombre de vendeurs vus avec l'état enregistré."""
    if not ETAT.exists():
        print(f"  Aucun état à {ETAT} — lance la capture d'abord.")
        return -1

    async with async_playwright() as p:
        navigateur, ctx = await _contexte(p, visible=False, etat=ETAT)
        html = None
        for essai in range(3):
            page = await ctx.new_page()
            try:
                await page.goto(URL_TEMOIN, timeout=45000)
                await page.locator(PANEL_READY).first.wait_for(timeout=35000)
                await asyncio.sleep(2.5)
                html = await page.content()
                break
            except Exception as e:  # rendu intermittent, connu sur ce site
                print(f"    essai {essai + 1}/3 : {type(e).__name__}")
                await asyncio.sleep(4)
            finally:
                await page.close()
        await navigateur.close()

    if html is None:
        print("  page inaccessible — réessaie dans un moment")
        return -1

    lignes = _lignes_vendeur(html)
    prix = sorted(p for p in (_prix(l) for l in lignes) if p)
    print(f"\n  {len(lignes)} vendeur(s) :")
    for ligne in lignes:
        print(f"    {ligne[:76]}")

    print()
    print(f"  anonyme, mesuré    : {VENDEURS_ANONYME} vendeurs, min 571 €")
    print(f"  connecté, attendu  : 13 vendeurs, min 471 €")
    print(f"  obtenu ici         : {len(lignes)} vendeurs"
          + (f", min {min(prix)} €" if prix else ""))
    print()
    if len(lignes) > VENDEURS_ANONYME:
        gagne = 571 - min(prix) if prix else 0
        print(f"  → la session APPORTE quelque chose : {len(lignes) - VENDEURS_ANONYME}"
              f" vendeur(s) de plus"
              + (f", {gagne} € de moins" if gagne > 0 else ""))
    else:
        print("  → la session n'apporte RIEN de plus que l'anonymat.")
        print("    Ne branche pas le pipeline dessus : ce serait du risque sans gain.")
    return len(lignes)


def main() -> None:
    parseur = argparse.ArgumentParser(description=__doc__)
    parseur.add_argument("--check", action="store_true",
                         help="vérifier l'état existant sans recapturer")
    args = parseur.parse_args()

    if not args.check:
        asyncio.run(capturer())
    code = asyncio.run(verifier())
    sys.exit(0 if code > VENDEURS_ANONYME else 1)


if __name__ == "__main__":
    main()
