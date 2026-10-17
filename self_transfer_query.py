"""La requête d'un tronçon : aller simple ou aller-retour.

Aucun import du dépôt, délibérément : ce module est consommé par
`self_transfer_builder` et par `cache`, donc tout import entrant créerait un
cycle. Même règle que `search_request.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class LegQuery:
    """Un tronçon à chercher.

    `retour is None` signifie aller simple. Le type existe pour que cette
    distinction soit NOMMÉE plutôt que devinée d'une sentinelle à chaque
    site d'appel : la clé de cache en dérive ici, donc aucun appelant ne
    peut l'oublier.
    """

    depart: date
    retour: date | None
    origine: str
    destination: str

    @property
    def est_aller_retour(self) -> bool:
        return self.retour is not None

    @property
    def cle_cache(self) -> str:
        """Préfixée par famille, donc sans collision possible.

        Un aller simple CDG→MAD du 28 avril et un aller-retour CDG↔MAD
        partant le 28 avril partagent dates et aéroports : sans le préfixe,
        ils écriraient dans le même fichier et le cache rendrait un prix
        d'A/R pour un aller simple. Le préfixe est porté par le TYPE et non
        par l'appelant, donc il n'y a pas quatre sites à garder en phase.
        """
        if self.retour is None:
            return f"ow:{self.depart.isoformat()}:{self.origine}:{self.destination}"
        return (f"rt:{self.depart.isoformat()}:{self.retour.isoformat()}:"
                f"{self.origine}:{self.destination}")


def cle_retour(query: LegQuery, aller) -> str:
    """Clé de cache des retours offerts pour un aller donné.

    Le vol ALLER fait partie de la clé, et ce n'est pas optionnel : les
    retours que Google propose dépendent de l'aller épinglé. Une clé qui
    l'omettrait servirait les retours d'un autre itinéraire — avec des
    horaires faux, donc une correspondance au hub calculée sur rien, et
    aucun moyen de s'en apercevoir.

    Même piège de collision que `cle_cache` entre aller simple et
    aller-retour, et même parade : la clé est dérivée ici, pas composée
    par l'appelant.
    """
    numeros = "-".join(
        f"{s.carrier}{s.number}"
        for s in (getattr(aller, "segments", ()) or ())
    )
    retour = query.retour.isoformat() if query.retour else ""
    return (f"rtr:{query.depart.isoformat()}:{retour}:"
            f"{query.origine}:{query.destination}:{numeros}")
