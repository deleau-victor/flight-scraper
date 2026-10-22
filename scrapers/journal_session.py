"""Le journal de frontière : la trace qui laisse l'hypothèse du projet perdre.

Le projet parie que les écritures de cookies faites par Firefox pendant un
chargement de page, que l'architecture jetait, prolongent la session Google.
Un pari qui ne peut pas perdre ne se juge pas, il se croit. Il faut donc une
trace horodatée de l'état de la session à chaque frontière de phase.

Cette trace n'existait pas : `fast_flights_patch._noter_regime` revient tôt
quand le régime n'a pas changé (« un run qui commence riche est silencieux »),
donc un run sain n'imprime RIEN à ses frontières. Ce silence est voulu et
épinglé par des tests ; le journal le respecte entièrement en écrivant dans un
FICHIER, jamais sur la sortie standard. Sa seule voix est l'alarme de sa propre
panne (`_annoncer_panne`), sur la sortie d'erreur : la discipline de silence
porte sur le RÉGIME de session, pas sur la santé de l'instrument.

Il consigne les DEUX facteurs qui peuvent tuer une session : l'heure et les
chargements cumulés. La seule mesure faite jusqu'ici (un profil semé à 11 h 54,
trouvé mort à 18 h 47) ne pouvait pas dire si c'était le temps ou la charge.

`chargements` compte un PROCESS (`charge` le dit), pas la vie de la session :
d'un run à l'autre il repart de 0, et 166 puis 2 n'est pas un compteur cassé.
La colonne `run` (l'instant de démarrage du processus, calculé une fois à
l'import ; le PID se recycle) dit où passent les coupures. Une session vit des
jours, donc entre les runs : les chargements d'une session se somment par run,
jamais en lisant la croissance. La dernière frontière d'un run est « la fin du
run » (`main`) ; ce qui s'écoule après elle (écriture du rapport) n'est pas
consigné.

Deux horloges, car elles répondent à deux questions :
  * `age_graine_h` : l'âge des DONNÉES de la graine (`fraicheur_graine`, et non
    le `mtime` du répertoire, qui ne bouge pas quand `copier_profil` écrase des
    fichiers existants : une reconnexion ferait mentir la colonne de plusieurs
    jours) ;
  * `age_vivant_h` : depuis quand le vivant accumule des renouvellements (la
    marque de semence). Un ressemis remet cette horloge à zéro sans changer ni
    `age_graine_h` ni `profil_juge` ; sans elle, un verdict redevenu `ota`
    parce que le profil a été ressemé en silence passerait pour « la session a
    tenu ».

UN TROU N'EST PAS UNE LIGNE PERDUE. Une frontière où aucune graine n'est
utilisable n'écrit RIEN : rien n'y a été ouvert, donc aucune des deux valeurs de
`profil_juge` ne serait vraie, et en inventer une troisième corromprait la
colonne d'analyse (c'est l'arbitrage de `controler_session`, qui appelle
`noter`). Le nombre de lignes n'égale donc pas le nombre de frontières d'un run,
et une analyse qui les compare doit lire le manque comme « aucun profil à
constater », pas comme une ligne manquante. L'alarme, elle, parle fort sur la
sortie standard à ces frontières-là.

`profil_juge` vaut `"vivant"` ou `"graine"`. Quand le verrou exclusif manque,
le repli copie la GRAINE (copier le vivant exigerait un verrou partagé, qui
échouerait pour la même raison) : « copie de repli » et « graine » nomment la
même chose. Vocabulaires fermés (`VERDICTS`, `PROFILS`) : une troisième
orthographe corromprait en silence la colonne d'analyse.

TROIS VERDICTS, DEUX ORIGINES DE PRIX, et la distinction est tout l'objet de la
colonne. Le contrôle de frontière constate trois issues — session vivante, morte,
ou INDÉTERMINÉE (un `goto` expiré à 45 s, un Firefox qui ne démarre pas) — et ce
journal en reperdait une : les deux dernières s'écrivaient `compagnie`, donc une
panne de navigation et une session expirée donnaient le même « point de mort ».
Or la mesure décisive du projet est « à charge et à âge comparables, OÙ la
session meurt » : un seul faux point de mort suffit à conclure que l'hypothèse
est réfutée à tort. `INDETERMINE` est donc NOMMÉ ici (l'arbitrage R3 fermait les
vocabulaires contre une orthographe clandestine, pas contre une valeur
déclarée), et il n'est PAS une origine de prix : le régime déclaré aux écrivains
de cache reste `compagnie`, parce qu'on n'affirme jamais `ota` sans l'avoir
constaté.

Que des `stat` : aucun contenu de profil lu, aucun fichier de cookie nommé.
"""

from __future__ import annotations

import csv
import os
import sys
import time
from datetime import datetime

from scrapers import prix
from scrapers.charge import chargements
from scrapers.transport_connecte import (
    PROFIL_ENV, chemin_profil_vivant, date_du_semis, fraicheur_graine,
)

#: Chemin RELATIF : un run lancé hors de la racine du dépôt n'écrit rien.
#: C'est le mode de panne probable, d'où `_annoncer_panne`.
JOURNAL = "data/journal-session.csv"
COLONNES = ("heure", "run", "chargements", "age_graine_h", "age_vivant_h",
            "profil_juge", "verdict", "phase")

#: Le verdict d'une frontière où l'on n'a RIEN PU CONSTATER : `goto` expiré,
#: Firefox qui ne démarre pas. Ni une origine de prix ni une session jugée —
#: voir la note sur les trois verdicts dans l'en-tête de ce module.
INDETERMINE = "indéterminé"
VERDICTS = (prix.OTA, prix.COMPAGNIE, INDETERMINE)
PROFILS = ("vivant", "graine")

#: Instant de démarrage du processus : identifie le run, contrairement au PID
#: qui se recycle. Avec offset, pour que le changement d'heure ne l'ambiguïse pas.
_RUN = datetime.now().astimezone().isoformat(timespec="seconds")
#: Une annonce de panne par run, pas par frontière : la même faute se
#: reproduit à chaque frontière (même arbitrage que l'alarme de budget).
_panne_annoncee = False


def _heures(secondes: float) -> str:
    return f"{secondes / 3600:.2f}"


def _age_graine_h() -> str:
    """Âge des données de la graine en heures, ou « » si on ne peut pas le
    dire : une graine absente est un fait à consigner, pas une raison de perdre
    la ligne ni d'inventer un âge."""
    chemin = os.environ.get(PROFIL_ENV)
    if not chemin:
        return ""
    try:
        return _heures(time.time() - fraicheur_graine(chemin) / 1e9)
    except OSError:
        return ""


def _age_vivant_h() -> str:
    semis = date_du_semis(chemin_profil_vivant())
    return "" if semis is None else _heures(time.time() - semis)


def _annoncer_panne(erreur: OSError) -> None:
    """Dit UNE fois par run que l'instrument est en panne. Sans cela, « zéro
    ligne » serait ambigu entre aucune frontière, session inchangée et
    instrument mort."""
    global _panne_annoncee
    if _panne_annoncee:
        return
    _panne_annoncee = True
    print(f"⚠️  Journal de session muet : écriture impossible dans "
          f"« {os.path.abspath(JOURNAL)} » ({erreur}). Aucune frontière ne "
          f"sera consignée. → lance le run depuis la racine du dépôt, ou "
          f"crée le dossier « data/ ».", file=sys.stderr)


def noter(phase: str, *, verdict: str, profil_juge: str) -> None:
    """Ajoute une ligne au journal. Ne lève JAMAIS sur une panne de disque :
    un instrument d'observation qui peut avorter le run qu'il observe est pire
    que pas d'instrument.

    On n'attrape que `OSError` (fichier ou dossier introuvable, interdit,
    disque plein), seule famille de pannes que le journal subit du monde
    extérieur, et on l'ANNONCE (`_annoncer_panne`). Une `TypeError` ou une
    `ValueError` est une faute de programmation : l'avaler la rendrait
    invisible. Ce n'est donc pas « jamais » au sens strict, et c'est voulu.
    Le `try` ne contient pas que de l'E/S : il déréférence `JOURNAL`, la seule
    valeur qu'un appelant puisse remplacer. Un `JOURNAL` invalide (`None`) lève
    `TypeError` et doit se voir ; `except Exception` l'avalerait.
    """
    if verdict not in VERDICTS:
        raise ValueError(f"verdict {verdict!r} hors de {VERDICTS}")
    if profil_juge not in PROFILS:
        raise ValueError(f"profil_juge {profil_juge!r} hors de {PROFILS}")
    ligne = (datetime.now().astimezone().isoformat(timespec="seconds"), _RUN,
             chargements(), _age_graine_h(), _age_vivant_h(), profil_juge,
             verdict, phase)
    try:
        neuf = not os.path.exists(JOURNAL) or os.path.getsize(JOURNAL) == 0
        with open(JOURNAL, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if neuf:
                w.writerow(COLONNES)
            w.writerow(ligne)
    except OSError as e:
        _annoncer_panne(e)
