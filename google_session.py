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
import shutil
import sqlite3
import sys
import tempfile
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


#: Firefox range ses cookies en SQLite NON CHIFFRÉ, là où Chrome sous Linux
#: les chiffre avec une clé du trousseau. C'est ce qui rend cette voie possible.
FIREFOX = Path.home() / ".mozilla" / "firefox"

#: Les cookies qui attestent une session connectée. S'ils manquent, inutile
#: d'aller plus loin : l'état produit ne vaudrait pas mieux que l'anonymat.
MARQUEURS = {"SID", "HSID", "SSID", "APISID", "SAPISID",
             "__Secure-1PSID", "__Secure-3PSID"}

#: Firefox code le sameSite en entier ; Playwright l'attend en toutes lettres.
_SAMESITE = {0: "None", 1: "Lax", 2: "Strict"}


def _profil_firefox() -> Path | None:
    """Le profil Firefox dont la base de cookies a été modifiée le plus
    récemment — donc celui dont on se sert vraiment."""
    bases = sorted(
        (f for f in FIREFOX.glob("*/cookies.sqlite") if f.is_file()),
        key=lambda f: f.stat().st_mtime, reverse=True,
    )
    return bases[0] if bases else None


def depuis_firefox() -> int:
    """Convertit les cookies Google de Firefox en état Playwright.

    Pourquoi cette voie : Google refuse la connexion depuis un navigateur
    piloté (« This browser or app may not be secure »), et aucun réglage de
    furtivité n'y change rien — c'est la page de connexion elle-même qui
    bloque. On ne se connecte donc PAS depuis l'automatisation : on réutilise
    une session déjà ouverte dans le vrai navigateur.

    Aucune valeur de cookie n'est affichée, et seuls les cookies `google.com`
    sont lus — pas les 2 282 autres de la base.
    """
    source = _profil_firefox()
    if source is None:
        print(f"  aucun profil Firefox sous {FIREFOX}")
        return 0

    # Firefox tient un verrou sur sa base : on travaille sur une copie, et on
    # emporte les journaux WAL sans lesquels la copie serait en retard.
    with tempfile.TemporaryDirectory() as tmp:
        copie = Path(tmp) / "cookies.sqlite"
        shutil.copy2(source, copie)
        for suffixe in ("-wal", "-shm"):
            annexe = source.with_name(source.name + suffixe)
            if annexe.exists():
                shutil.copy2(annexe, copie.with_name(copie.name + suffixe))

        db = sqlite3.connect(f"file:{copie}?mode=ro", uri=True)
        lignes = db.execute(
            "SELECT name, value, host, path, expiry, isSecure, isHttpOnly, "
            "sameSite FROM moz_cookies "
            "WHERE host LIKE '%google.com' AND originAttributes = ''"
        ).fetchall()
        db.close()

    cookies, corrections = [], {}
    for nom, valeur, hote, chemin, expiry, secure, http_only, same in lignes:
        expires, correction = _expires(expiry)
        if correction:
            corrections.setdefault(correction, []).append((nom, repr(expiry)))
        cookie = {
            "name": nom, "value": valeur, "domain": hote, "path": chemin,
            "expires": expires,
            "httpOnly": bool(http_only), "secure": bool(secure),
            "sameSite": _SAMESITE.get(same, "Lax"),
        }
        # Playwright refuse sameSite=None sur un cookie non sécurisé.
        if cookie["sameSite"] == "None" and not cookie["secure"]:
            cookie["sameSite"] = "Lax"
        cookies.append(cookie)

    # Les corrections sont ANNONCÉES, pas subies : la cause du refus n'était
    # pas celle qu'on croyait, et c'est ce rapport qui la nommera. On montre
    # le nom du cookie et sa date brute — jamais sa valeur, qui est le secret.
    for cause, touches in corrections.items():
        exemples = ", ".join(f"{n}={d}" for n, d in touches[:3])
        print(f"  expiration {cause} : {len(touches)} cookie(s) normalisé(s)"
              f" — {exemples}")

    # Garde-fou dur : Playwright rejette l'état ENTIER sur un seul
    # enregistrement mal formé, et l'erreur remonte sur `new_context`, loin du
    # coupable. Mieux vaut refuser ici, en nommant la ligne fautive.
    invalides = [(c["name"], c["expires"]) for c in cookies
                 if not (c["expires"] == -1 or c["expires"] > 0)]
    if invalides:
        print(f"  ANOMALIE : {len(invalides)} cookie(s) encore hors des bornes "
              f"admises après normalisation :")
        for nom, exp in invalides[:5]:
            print(f"    {nom} → {exp!r} ({type(exp).__name__})")
        return 0

    presents = MARQUEURS & {c["name"] for c in cookies}
    print(f"  profil   : {source.parent.name}")
    print(f"  cookies  : {len(cookies)} pour google.com")
    print(f"  session  : {len(presents)}/{len(MARQUEURS)} marqueurs présents")
    if len(presents) < 3:
        print("  → pas de session connectée dans ce profil ; rien à enregistrer.")
        return 0

    import json

    ETAT.parent.mkdir(parents=True, exist_ok=True)
    ETAT.write_text(json.dumps({"cookies": cookies, "origins": []}),
                    encoding="utf-8")
    os.chmod(ETAT, 0o600)
    print(f"  état enregistré : {ETAT}  (0600)")
    return len(cookies)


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
    parseur.add_argument("--from-firefox", action="store_true",
                         help="reprendre la session déjà ouverte dans Firefox "
                              "(Google refuse la connexion depuis un "
                              "navigateur piloté)")
    args = parseur.parse_args()

    if args.from_firefox:
        if not depuis_firefox():
            sys.exit(1)
    elif not args.check:
        asyncio.run(capturer())
    code = asyncio.run(verifier())
    sys.exit(0 if code > VENDEURS_ANONYME else 1)





_EXPIRES_MAX = 2**31 - 1


def _expires(brut):
    try:
        v = int(brut)
    except (TypeError, ValueError, OverflowError):
        return -1.0, "illisible"
    if v <= 0:
        return -1.0, "nulle ou negative"
    if v > _EXPIRES_MAX:
        return float(_EXPIRES_MAX), "au-dela de 2038"
    return float(v), None


if __name__ == "__main__":
    main()
