"""Le long-courrier d'une offre self-transfer, acheté en aller-retour.

Une recherche A/R ne rend PAS des paires appariées : elle rend des
itinéraires ALLER, chacun étiqueté du prix TOTAL du voyage. Le retour n'est
pas encore choisi, donc ses horaires sont inconnus — et sans eux, la
correspondance au hub au retour (leg3→leg4) n'est pas calculable.

Ce module résout ce retour, en réemployant le mécanisme d'épinglage déjà
présent pour le scraper principal : on épingle l'aller, Google énumère les
retours.
"""

from __future__ import annotations

from dataclasses import dataclass
from utils import parse_price, parse_time_str


@dataclass(frozen=True)
class RetourResolu:
    """Le tronçon retour, dans la forme qu'attend `build_offer_from_legs`.

    Imite les attributs d'un `Flight` fast-flights pour que la construction
    d'offre n'ait pas à distinguer d'où vient chaque tronçon.

    `price` vaut toujours `"€0"` : le prix du voyage long-courrier est porté
    PAR L'ALLER (c'est le total de l'aller-retour). L'ajouter ici le
    compterait deux fois, ce qui est exactement le défaut que ce
    sous-projet corrige.
    """
    name: str
    price: str
    departure: str
    arrival: str
    duration: str
    segments: tuple


@dataclass(frozen=True)
class OptionLongCourrier:
    aller: object
    retour: RetourResolu
    prix_total: float


def _coherent(depart: str, arrivee: str) -> bool:
    """L'arrivée suit-elle le départ ?

    Invariant gratuit à vérifier, et qui n'existait pas. Sans lui, un
    retour incohérent atteignait la construction d'offre où
    `calculate_layover_minutes` rendait `None` sur le delta négatif — ce
    qui ressemble à « horaires illisibles » et masque la vraie cause.

    Un horaire non parsable n'est PAS une incohérence : on ne tranche que
    sur ce qu'on sait lire.
    """
    a, b = parse_time_str(depart), parse_time_str(arrivee)
    if a is None or b is None:
        return True
    return b >= a


async def resolve_long_haul_async(
    query, options, *, k: int = 2, resoudre,
) -> tuple[list[OptionLongCourrier], list[str]]:
    """Complète les `k` options les moins chères de leur retour.

    Chaque résolution coûte une requête. À huit options par clé ce serait
    360 requêtes de plus sur un run : d'où le bornage. Avec k=1, une option
    dont l'horaire ne connecte avec aucun leg1 ferait perdre le couple
    (combo, hub) silencieusement, pour une raison indiscernable d'une
    absence de vol.

    Rend `(options complétées, avertissements)`. Une résolution qui échoue
    retire SON option et laisse les autres vivre.
    """
    avertissements: list[str] = []
    route = f"{query.origine}⇄{query.destination} {query.depart}"

    if not options:
        return [], [f"retour:aucun {route} — aucun itinéraire aller"]

    completees: list[OptionLongCourrier] = []
    for aller in options[:k]:
        try:
            ligne = await resoudre(query, aller)
        except Exception as exc:
            # Le type ET la cause : « ValueError » seul ne distingue pas
            # un aller non épinglable d'un timeout, et les deux appellent
            # des actions différentes. Tronqué, parce qu'une exception
            # Playwright porte vingt-cinq lignes de journal.
            cause = str(exc).splitlines()[0] if str(exc).strip() else ""
            detail = f": {cause[:60]}" if cause else ""
            avertissements.append(
                f"retour:irresolu {route} ({type(exc).__name__}{detail})")
            continue
        if (ligne is None or not ligne.depart_date_heure
                or not ligne.arrivee_date_heure):
            avertissements.append(
                f"retour:irresolu {route} — horaires illisibles")
            continue
        if not _coherent(ligne.depart_date_heure, ligne.arrivee_date_heure):
            avertissements.append(
                f"retour:irresolu {route} — horaires incohérents "
                f"(arrivée avant départ)")
            continue
        completees.append(OptionLongCourrier(
            aller=aller,
            retour=RetourResolu(
                name=getattr(ligne, "name", "") or getattr(aller, "name", ""),
                price="€0",
                # Tels quels : ils arrivent DÉJÀ datés. Les recomposer à
                # partir d'une date unique plaçait l'atterrissage d'un
                # long-courrier vers l'est avant son décollage.
                departure=ligne.depart_date_heure,
                arrival=ligne.arrivee_date_heure,
                duration="",
                segments=tuple(getattr(ligne, "segments", ()) or ()),
            ),
            prix_total=parse_price(aller.price),
        ))

    if not completees:
        avertissements.append(
            f"retour:aucun {route} — aucune option complétée sur "
            f"{len(options[:k])}")
    return completees, avertissements
