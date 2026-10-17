"""Du modèle général vers le 5-uplet que les scrapers attendent encore.

Ce module est TRANSITOIRE et doit disparaître au sous-projet 2, quand les
scrapers recevront des `TripCandidate`. Il existe pour que le sous-projet 1
reste tractable : généraliser les scrapers maintenant doublerait son
périmètre, et le ferait sans qu'aucun deuxième cas réel ne guide la
généralisation.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from search_request import TripCandidate


def to_legacy_combo(candidate: TripCandidate) -> tuple[date, date, int, str, str]:
    """`(aller, retour, durée, dep, arrival)`, la forme historique.

    LÈVE sur toute arité autre que deux. Un 5-uplet tronqué serait accepté
    sans broncher par les scrapers et produirait des résultats faux en
    silence — c'est exactement la dégradation muette que ce projet
    s'interdit.
    """
    if len(candidate.legs) != 2:
        raise ValueError(
            f"to_legacy_combo attend un aller-retour, reçu "
            f"{len(candidate.legs)} tronçon(s). Les autres formes ne sont "
            f"pas encore servies ; consulte "
            f"`SearchRequest.unsupported_reason` avant d'adapter.")
    (aller, dep, arrival), (retour, _, _) = candidate.legs
    return (aller, retour, (retour - aller).days, dep, arrival)


def to_legacy_combos(
    candidates: Iterable[TripCandidate],
) -> list[tuple[date, date, int, str, str]]:
    """L'ordre est préservé : il porte la priorité d'exploration."""
    return [to_legacy_combo(c) for c in candidates]
