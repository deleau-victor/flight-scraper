"""Copie la session Firefox vers le profil du scraper, sans le piège.

Le 2026-10-18, la copie a été faite trois fois avec Firefox ouvert.
`cookies.sqlite` était alors pris pendant que Firefox l'écrivait, et son
`-wal` — 557 Ko de changements non reportés à la dernière mesure — est
resté derrière. Chaque diagnostic qui a suivi a été faussé par cette
copie douteuse.

Le registre disait déjà « FERME-le entièrement ». Une procédure qu'on
peut violer en silence finit par l'être : le garde-fou appartient à
l'outil, pas à la mémoire du propriétaire.

    uv run python copier_profil.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

#: Les sept fichiers qui portent la session. Liste établie le
#: 2026-10-10 : c'est le minimum qui rend les 13 vendeurs, et rien de
#: plus — un profil complet pèse 41 Mo et embarque des caches inutiles.
FICHIERS = (
    "cookies.sqlite", "cookies.sqlite-wal", "webappsstore.sqlite",
    "permissions.sqlite", "cert9.db", "key4.db", "prefs.js",
)

SOURCE = Path.home() / ".mozilla" / "firefox" / "m19k99l1.default-release"
CIBLE = Path.home() / ".config" / "flight-scraper" / "ff-profil"


@dataclass(frozen=True)
class Verdict:
    autorisee: bool
    motif: str


def verifier_avant_copie(*, firefox_tourne: bool, wal_octets: int) -> Verdict:
    """La copie peut-elle donner un instantané cohérent ?

    Deux refus, et chacun nomme son remède : un refus sans remède
    renvoie le propriétaire à l'enquête qu'on vient de faire.
    """
    if firefox_tourne:
        return Verdict(False, (
            "Firefox tourne. Un `cookies.sqlite` copié pendant que "
            "Firefox l'écrit n'est pas garanti cohérent, et c'est ce qui "
            "a faussé trois diagnostics le 2026-10-18.\n"
            "  → ferme Firefox ENTIÈREMENT, puis relance cette commande."))
    if wal_octets:
        return Verdict(False, (
            f"Le journal `cookies.sqlite-wal` pèse {wal_octets} octets : "
            f"des écritures n'ont pas été reportées dans la base. Les "
            f"copier séparément peut les désynchroniser.\n"
            f"  → rouvre Firefox, ferme-le proprement (pas `kill`), puis "
            f"relance : une fermeture propre vide le journal."))
    return Verdict(True, "Firefox fermé, journal vide — copie cohérente.")


def _firefox_tourne() -> bool:
    return subprocess.run(["pgrep", "-x", "firefox"],
                          capture_output=True).returncode == 0


def _dire_ce_que_le_run_fera_de_cette_copie() -> None:
    """Le run n'ouvre plus cette copie : il ouvre le profil vivant, qui n'en est
    re-dérivé qu'à la frontière suivante (règle de fraîcheur, qui couvre aussi
    une graine arrivée par rsync). Sans cette ligne le propriétaire recopie sa
    session et ne comprend pas pourquoi rien ne change.

    Et seulement si le scraper LIT cette copie : `PROFIL_ENV` peut désigner un
    autre répertoire, et affirmer un re-dérivé qui n'arrivera jamais ferait
    attendre un effet pour rien. `realpath` des deux côtés, comme partout.
    """
    # Importé ICI et non en tête : cet outil est le dernier recours du
    # propriétaire, et il doit copier même si le paquet du scraper ne s'importe
    # pas — seule cette ligne d'information en dépend.
    from scrapers.transport_connecte import PROFIL_ENV, chemin_profil_vivant

    lu = os.environ.get(PROFIL_ENV)
    if not lu:
        print(f"  ⚠️  {PROFIL_ENV} n'est pas défini : le scraper ne lira PAS "
              f"cette copie, et le profil vivant ne sera pas re-dérivé.\n"
              f"  → export {PROFIL_ENV}={CIBLE}")
    elif os.path.realpath(lu) != os.path.realpath(CIBLE):
        print(f"  ⚠️  {PROFIL_ENV} désigne {lu}, pas {CIBLE} : le scraper ne "
              f"lira PAS cette copie, et le profil vivant ne sera pas "
              f"re-dérivé.\n"
              f"  → pointe {PROFIL_ENV} sur {CIBLE}, ou recopie vers {lu}.")
    else:
        print(f"  → le profil vivant ({chemin_profil_vivant()}) sera re-dérivé "
              f"de cette copie à la prochaine frontière de phase d'un run, pas "
              f"tout de suite ; `check_profil` le fait aussi, hors run.")


def main() -> int:
    if not SOURCE.is_dir():
        print(f"profil source introuvable : {SOURCE}")
        return 1

    wal = SOURCE / "cookies.sqlite-wal"
    verdict = verifier_avant_copie(
        firefox_tourne=_firefox_tourne(),
        wal_octets=wal.stat().st_size if wal.exists() else 0)
    print(f"\n  {verdict.motif}\n")
    if not verdict.autorisee:
        return 1

    CIBLE.mkdir(parents=True, exist_ok=True)
    os.chmod(CIBLE, 0o700)
    copies = 0
    for nom in FICHIERS:
        src = SOURCE / nom
        if src.exists():
            shutil.copy2(src, CIBLE / nom)
            copies += 1
    print(f"  ✓ {copies} fichier(s) copié(s) vers {CIBLE}")
    _dire_ce_que_le_run_fera_de_cette_copie()
    print("  → vérifie : uv run python check_profil.py --panneau")
    return 0


if __name__ == "__main__":
    sys.exit(main())
