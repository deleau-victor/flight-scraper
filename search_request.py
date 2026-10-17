"""Les critères d'une recherche : un voyage à N tronçons, validé.

N'importe RIEN du dépôt — ni `config`, ni `utils`, ni `models`. C'est ce qui
garantit l'absence de cycle quand `utils`, les scrapers et `aggregator`
l'importeront.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

#: Le contrat porte son numéro de version : un contrat entre deux dépôts qui
#: ne le porte pas se casse en silence au premier ajout de champ.
CONTRACT = "search/v1"

#: Nom → index de `date.weekday()`. Les jours voyagent en NOMS dans le contrat
#: parce que Python compte lundi = 0 et `System.DayOfWeek` en .NET compte
#: dimanche = 0 : des entiers décaleraient tout d'une case EN SILENCE, les deux
#: côtés trouvant leurs valeurs parfaitement légales.
WEEKDAY_INDEX = {
    "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
}

BAGGAGE_VALUES = ("cabin", "checked")

_IATA_RE = re.compile(r"^[A-Z]{3}$")


class SearchRequestError(ValueError):
    """Toutes les fautes d'une requête, nommées ensemble.

    Une seule famille d'erreurs pour l'appelant — fichier absent, JSON mal
    formé, clé inconnue, valeur hors domaine — parce qu'un service doit
    apprendre ses erreurs en UN aller-retour, pas une par déploiement.
    """

    def __init__(self, faults: list[str]) -> None:
        self.faults = list(faults)
        n = len(self.faults)
        pluriel = "s" if n > 1 else ""
        entete = f"{n} paramètre{pluriel} invalide{pluriel} :"
        super().__init__("\n".join([entete, *(f"  - {f}" for f in self.faults)]))


@dataclass(frozen=True)
class LegSpec:
    """La SPÉCIFICATION d'un tronçon : des ensembles, pas un vol.

    Nommé `LegSpec` et non `Leg` pour ne pas se confondre avec `TfsLeg`, qui
    décrit un tronçon CONCRET et épinglé. Ici chaque champ est un espace de
    recherche.

    `nights` est le séjour à la DESTINATION de ce tronçon, avant le suivant.
    Le dernier tronçon d'un voyage n'en a pas : `()`.

    Ne valide RIEN lui-même : c'est `SearchRequest` qui valide, parce que lui
    seul connaît l'index du tronçon et peut écrire `legs[1].origins` dans un
    message. Valider ici aussi dupliquerait la règle et produirait des
    messages moins utiles.
    """
    origins: tuple[str, ...]
    destinations: tuple[str, ...]
    weekdays: tuple[str, ...]
    nights: tuple[int, ...] = ()


@dataclass(frozen=True)
class SearchRequest:
    """Les critères d'UNE recherche. Immuable, sans défaut, validé.

    Immuable parce qu'un run ne doit pas pouvoir changer ses propres critères
    en cours de route — c'est ce qui rend sûre la consolidation du filtrage en
    un seul jeu de prédicats. Les séquences sont des `tuple` : `frozen=True`
    n'interdit pas de muter une `list` portée par un champ, donc une liste
    rendrait l'immuabilité déclarative plutôt que réelle.
    """
    departure_from: date
    departure_to: date
    legs: tuple[LegSpec, ...]
    max_duration_hours: int
    min_price: int
    max_price: int
    baggage: str

    def __post_init__(self) -> None:
        faults: list[str] = []
        self._check_globals(faults)
        self._check_legs(faults)
        if faults:
            raise SearchRequestError(faults)

    # ─── validation ───

    def _check_globals(self, faults: list[str]) -> None:
        if self.departure_to < self.departure_from:
            faults.append(
                f"departure_to : {self.departure_to.isoformat()} est "
                f"antérieure à departure_from "
                f"({self.departure_from.isoformat()})")
        if self.max_duration_hours < 1:
            faults.append(
                f"max_duration_hours : {self.max_duration_hours} doit être "
                f"au moins 1")
        if self.min_price < 0:
            faults.append(f"min_price : {self.min_price} doit être positif")
        if self.max_price <= self.min_price:
            faults.append(
                f"max_price : {self.max_price} doit être strictement "
                f"supérieur à min_price ({self.min_price})")
        if self.baggage not in BAGGAGE_VALUES:
            faults.append(
                f"baggage : {self.baggage!r} inconnu "
                f"(attendu : {' '.join(BAGGAGE_VALUES)})")
        if not self.legs:
            faults.append("legs : au moins un tronçon est requis")

    def _check_legs(self, faults: list[str]) -> None:
        dernier = len(self.legs) - 1
        for i, leg in enumerate(self.legs):
            for nom, codes in (("origins", leg.origins),
                               ("destinations", leg.destinations)):
                self._check_airports(faults, f"legs[{i}].{nom}", codes)
            self._check_weekdays(faults, i, leg.weekdays)
            self._check_nights(faults, i, leg, derniere=(i == dernier))
            communs = set(leg.origins) & set(leg.destinations)
            if communs:
                faults.append(
                    f"legs[{i}] : {sorted(communs)} figure(nt) à la fois en "
                    f"origine et en destination — un vol de longueur nulle")
            if i > 0:
                manquants = set(leg.origins) - set(self.legs[i - 1].destinations)
                if manquants:
                    faults.append(
                        f"legs[{i}].origins : {sorted(manquants)} absent(s) "
                        f"des destinations du tronçon {i - 1} "
                        f"({sorted(self.legs[i - 1].destinations)}) — on "
                        f"repart d'où l'on est arrivé")

    @staticmethod
    def _check_airports(faults: list[str], label: str,
                        codes: tuple[str, ...]) -> None:
        if not codes:
            faults.append(f"{label} : au moins un aéroport est requis")
            return
        for code in codes:
            if not _IATA_RE.match(code):
                faults.append(
                    f"{label} : {code!r} n'est pas un code IATA (trois "
                    f"lettres majuscules) — aucune normalisation n'est faite, "
                    f"parce qu'elle masquerait une faute de frappe")
        doublons = {c for c in codes if codes.count(c) > 1}
        if doublons:
            faults.append(
                f"{label} : {sorted(doublons)} en double — un doublon "
                f"produit des candidats identiques, donc du réseau payé deux "
                f"fois")

    @staticmethod
    def _check_weekdays(faults: list[str], i: int,
                        weekdays: tuple[str, ...]) -> None:
        if not weekdays:
            faults.append(f"legs[{i}].weekdays : au moins un jour est requis")
            return
        for jour in weekdays:
            if jour not in WEEKDAY_INDEX:
                faults.append(
                    f"legs[{i}].weekdays : {jour!r} inconnu "
                    f"(attendu : {' '.join(WEEKDAY_INDEX)})")

    @staticmethod
    def _check_nights(faults: list[str], i: int, leg: LegSpec, *,
                      derniere: bool) -> None:
        label = f"legs[{i}].nights"
        if derniere:
            if leg.nights:
                faults.append(
                    f"{label} : interdit sur le dernier tronçon — on est "
                    f"rentré, il n'y a pas de séjour après")
            return
        if not leg.nights:
            faults.append(
                f"{label} : requis sur un tronçon intermédiaire — c'est le "
                f"séjour à sa destination")
            return
        for n in leg.nights:
            if n < 0:
                faults.append(f"{label} : {n} doit être positif ou nul")
        doublons = {n for n in leg.nights if leg.nights.count(n) > 1}
        if doublons:
            faults.append(f"{label} : {sorted(doublons)} en double")

    # ─── prédicats ───

    def accepts_price(self, total: float) -> bool:
        """Bornes EXCLUES, à l'identique du comportement actuel :
        `aggregator` et les deux scrapers écrivent tous
        `MIN_PRICE < p < MAX_PRICE`."""
        return self.min_price < total < self.max_price

    def accepts_duration(self, duration_min: int) -> bool:
        """Sur UN vol pris isolément, pas sur le voyage entier."""
        return duration_min <= self.max_duration_hours * 60

    def unsupported_reason(self) -> str | None:
        """Pourquoi ce voyage n'est pas cherchable, ou `None` s'il l'est.

        SÉPARÉ de la validation, et c'est le point important : une requête
        refusée ici est bien FORMÉE. Ce n'est pas une faute de l'utilisateur,
        c'est une capacité que le moteur n'a pas encore. D'où un code de
        sortie distinct (3, et non 2) et une étiquette que l'interface peut
        afficher comme « pas encore » — elle redeviendra servable après une
        livraison, sans que l'utilisateur ait rien à corriger.

        Appelée AVANT toute dépense réseau.
        """
        if len(self.legs) == 1:
            return "search:unsupported:one-way"
        if len(self.legs) > 2:
            return f"search:unsupported:multi-city:{len(self.legs)}"
        if set(self.legs[-1].destinations) != set(self.legs[0].origins):
            return "search:unsupported:open-jaw"
        return None
