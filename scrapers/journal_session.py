"""Le journal de frontière : la trace qui laisse l'hypothèse du projet perdre.

Le projet parie que les écritures de cookies faites par Firefox pendant un
chargement de page, que l'architecture jetait, prolongent la session Google.
Un pari qui ne peut pas perdre ne se juge pas, il se croit. Il faut donc une
trace horodatée de l'état de la session à chaque frontière de phase.

Cette trace n'existait pas : `fast_flights_patch._noter_regime` revient tôt
quand le régime n'a pas changé (« un run qui commence riche est silencieux »),
donc un run sain n'imprime RIEN à ses frontières. Ce silence est voulu et
épinglé par des tests ; le journal le respecte entièrement en écrivant dans un
FICHIER, jamais sur la sortie standard.

Il consigne les DEUX facteurs qui peuvent tuer une session : l'heure et les
chargements cumulés. La seule mesure faite jusqu'ici (un profil semé à 11 h 54,
trouvé mort à 18 h 47) ne pouvait pas dire si c'était le temps ou la charge.

`profil_juge` vaut `"vivant"` ou `"graine"`. Quand le verrou exclusif manque,
le repli copie la GRAINE (copier le vivant exigerait un verrou partagé, qui
échouerait pour la même raison) : « copie de repli » et « graine » nomment la
même chose.

L'âge de la graine se lit sur les métadonnées du RÉPERTOIRE de la graine,
jamais sur un fichier qu'il contient.
"""

from __future__ import annotations

import csv
import os
import time
from datetime import datetime

from scrapers.charge import chargements
from scrapers.transport_connecte import PROFIL_ENV

JOURNAL = "data/journal-session.csv"
COLONNES = ("heure", "chargements", "age_graine_h", "profil_juge", "verdict",
            "phase")


def _age_graine_h() -> str:
    """Âge de la graine en heures, ou « » si on ne peut pas le dire : une
    graine absente est un fait à consigner, pas une raison de perdre la ligne
    ni d'inventer un âge."""
    chemin = os.environ.get(PROFIL_ENV)
    if not chemin:
        return ""
    try:
        return f"{(time.time() - os.path.getmtime(chemin)) / 3600:.2f}"
    except OSError:
        return ""


def noter(phase: str, *, verdict: str, profil_juge: str) -> None:
    """Ajoute une ligne au journal. Ne lève JAMAIS sur une panne de disque :
    un instrument d'observation qui peut avorter le run qu'il observe est pire
    que pas d'instrument.

    On n'attrape que `OSError` (fichier ou dossier introuvable, interdit,
    disque plein) : c'est la seule famille de pannes que le journal subit du
    monde extérieur. Une `TypeError` ou une `KeyError` est une faute de
    programmation, et l'avaler la rendrait invisible, avec un journal muet
    pour seule trace. Les valeurs sont calculées HORS du `try` pour la même
    raison.
    """
    ligne = (datetime.now().isoformat(timespec="seconds"), chargements(),
             _age_graine_h(), profil_juge, verdict, phase)
    try:
        neuf = not os.path.exists(JOURNAL) or os.path.getsize(JOURNAL) == 0
        with open(JOURNAL, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if neuf:
                w.writerow(COLONNES)
            w.writerow(ligne)
    except OSError:
        pass
