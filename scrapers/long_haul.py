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
from datetime import date

from utils import parse_price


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


def _horaire_date(heure: str, jour: date) -> str:
    """Recolle sa date à une heure nue.

    `parse_time_str` coupe sur « on » et parse `"%I:%M %p %b %d %Y"` : une
    heure sans date rend `None`, donc `calculate_layover_minutes` rendrait
    `None`, donc TOUTES les offres seraient écartées. En silence.
    """
    return f"{heure} on {jour.strftime('%a, %b %d')}"


async def resolve_long_haul_async(
    query, options, *, k: int = 2, resoudre, date_retour: date,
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
            avertissements.append(
                f"retour:irresolu {route} ({type(exc).__name__})")
            continue
        if ligne is None or not ligne.heure_depart or not ligne.heure_arrivee:
            avertissements.append(
                f"retour:irresolu {route} — horaires illisibles")
            continue
        completees.append(OptionLongCourrier(
            aller=aller,
            retour=RetourResolu(
                name=getattr(ligne, "name", "") or getattr(aller, "name", ""),
                price="€0",
                departure=_horaire_date(ligne.heure_depart, date_retour),
                arrival=_horaire_date(ligne.heure_arrivee, date_retour),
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
