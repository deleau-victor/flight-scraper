"""La charge que le run fait peser sur le compte Google connecté.

Chaque chargement de page depuis le profil connecté coûte au compte. Le
2026-10-18, environ 2 500 chargements en une journée l'ont fait brider
pendant trois heures : plus aucun prix d'agence, ni ici ni dans le navigateur
personnel du propriétaire. Un run normal en coûte environ 166, soit une
quinzaine de runs de marge ; un run pathologique en a coûté 636, et quatre de
suite ont suffi. Ce module rend la dérive visible AVANT qu'elle coûte trois
heures.

Le budget AVERTIT, il n'INTERROMPT jamais : un run coupé au milieu laisse un
cache à moitié écrit et des offres sans prix, ce qui coûte plus cher que de
le laisser finir. C'est une décision, pas un oubli — ne pas lever d'exception
ici.

État de PROCESS, comme les autres compteurs du dépôt : il mesure un run.
"""

from __future__ import annotations

#: Au-delà, le run est anormalement lourd pour le compte. Entre le run normal
#: (~166) et le run pathologique mesuré (636), avec de la marge pour un
#: voyage plus large que d'ordinaire.
BUDGET_PAR_RUN = 250

_chargements = 0


def compter_chargement() -> None:
    """Enregistre un chargement de page sur le compte connecté.

    Annonce le dépassement UNE fois, à l'instant où il survient — pas à
    chaque chargement suivant, ce qui noierait le journal.
    """
    global _chargements
    _chargements += 1
    if _chargements == BUDGET_PAR_RUN + 1:
        print(
            f"⚠️  Budget de chargements dépassé : plus de {BUDGET_PAR_RUN} "
            f"pages chargées sur le compte Google dans ce run (un run normal "
            f"en coûte ~166). Le run continue, mais un run à 636 suivi de "
            f"trois autres a déjà fait brider le compte pendant 3 h : ne "
            f"relance pas tout de suite, et réduis la fenêtre ou les "
            f"aéroports."
        )


def chargements() -> int:
    return _chargements


def depassement() -> bool:
    return _chargements > BUDGET_PAR_RUN
