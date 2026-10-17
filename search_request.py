"""Les critères d'une recherche : un voyage à N tronçons, validé.

N'importe RIEN du dépôt — ni `config`, ni `utils`, ni `models`. C'est ce qui
garantit l'absence de cycle quand `utils`, les scrapers et `aggregator`
l'importeront.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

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

#: `fullmatch` et non `match` : avec `match`, `$` accepte un saut de ligne
#: final, donc « CDG\n » passait — dans un validateur dont la raison
#: d'être est de refuser plutôt que de normaliser.
_IATA_RE = re.compile(r"[A-Z]{3}")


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
class TripCandidate:
    """Un voyage CONCRET à explorer : une date et une paire d'aéroports par
    tronçon.

    Généralise le 5-uplet `(aller, retour, durée, dep, arrival)` que les
    scrapers consomment aujourd'hui. La durée n'y figure pas : elle se
    déduit des dates, et la porter en double serait deux sources de vérité.
    """
    legs: tuple[tuple[date, str, str], ...]   # (date, origine, destination)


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
            if not _IATA_RE.fullmatch(code):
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

    # ─── génération des candidats ───

    def candidates(self) -> tuple[TripCandidate, ...]:
        """Les voyages à explorer. Remplace `utils.generate_combinations`,
        qui lisait six globales.

        Gère un et deux tronçons, et LÈVE au-delà. Écrire dès maintenant un
        appariement général à N tronçons produirait du code que rien
        n'exercerait — le défaut même contre lequel la spec met en garde.
        Un et deux sont tous deux testés, donc le sous-projet 2 (aller
        simple) n'aura rien à reprendre ici.
        """
        if len(self.legs) > 2:
            raise NotImplementedError(
                f"multi-city : {len(self.legs)} tronçons, non implémenté "
                f"(sous-projet 5). `unsupported_reason` doit être consultée "
                f"avant d'appeler `candidates`.")

        out: list[TripCandidate] = []
        for origine, destination in self._airport_pairings():
            for premier in self._departure_dates():
                for nuits in (self.legs[0].nights or (None,)):
                    legs = [(premier, origine, destination)]
                    if nuits is not None:
                        retour = premier + timedelta(days=nuits)
                        if retour.weekday() not in self._indexes(
                                self.legs[1].weekdays):
                            continue
                        legs.append((retour, destination, origine))
                    out.append(TripCandidate(legs=tuple(legs)))
        return tuple(out)

    def _airport_pairings(self) -> tuple[tuple[str, str], ...]:
        """Les paires (origine, destination) du PREMIER tronçon.

        V1 : l'origine du tronçon n est la destination du n−1, et le dernier
        tronçon revient à l'origine du premier. `unsupported_reason` garantit
        cette forme en refusant la mâchoire ouverte, donc une seule paire
        détermine tout le voyage.
        """
        premier = self.legs[0]
        return tuple(
            (o, d) for o in premier.origins for d in premier.destinations)

    def _departure_dates(self) -> tuple[date, ...]:
        permis = self._indexes(self.legs[0].weekdays)
        jours = (self.departure_to - self.departure_from).days + 1
        return tuple(
            self.departure_from + timedelta(days=i)
            for i in range(jours)
            if (self.departure_from + timedelta(days=i)).weekday() in permis
        )

    @staticmethod
    def _indexes(weekdays: tuple[str, ...]) -> frozenset[int]:
        return frozenset(WEEKDAY_INDEX[j] for j in weekdays)

    # ─── prédicats de candidat ───

    def accepts_candidate(self, candidate: TripCandidate) -> bool:
        """Fenêtre de départ, jours autorisés de chaque tronçon, et séjours
        appartenant aux `nights` de leur tronçon."""
        if len(candidate.legs) != len(self.legs):
            return False
        premier = candidate.legs[0][0]
        if not self.departure_from <= premier <= self.departure_to:
            return False
        for i, (jour, origine, destination) in enumerate(candidate.legs):
            if jour.weekday() not in self._indexes(self.legs[i].weekdays):
                return False
            # Les aéroports aussi : un candidat n'est acceptable que si cette
            # requête aurait pu le produire. Sans ce test, un appelant qui
            # inverserait origine et destination verrait son candidat accepté,
            # et l'invariant « accepts_candidate accepte ce que candidates
            # produit » ne dirait plus rien sur les routes.
            if origine not in self.legs[i].origins:
                return False
            if destination not in self.legs[i].destinations:
                return False
        for i in range(len(candidate.legs) - 1):
            nuits = (candidate.legs[i + 1][0] - candidate.legs[i][0]).days
            if nuits not in self.legs[i].nights:
                return False
        return True

    def window_is_past(self, today: date) -> bool:
        """La fenêtre est-elle entièrement derrière nous ?

        Google ne rend rien pour des dates passées : le run serait perdu en
        silence. `today` est injecté plutôt que lu de l'horloge, pour que le
        test ne dépende pas du jour où il tourne.
        """
        return self.departure_to < today

    # ─── sérialisation ───

    _ROOT_KEYS = frozenset({
        "contract", "departure_from", "departure_to", "legs",
        "max_duration_hours", "min_price", "max_price", "baggage",
    })
    _LEG_KEYS = frozenset({
        "origins", "destinations", "weekdays", "nights",
    })

    @staticmethod
    def _entier(faults: list[str], label: str, valeur) -> bool:
        """Un entier, et pas un booléen ni une chaîne de chiffres.

        Les fautes de TYPE sont des fautes de DOMAINE, pas des plantages :
        sans ce contrôle, un `"min_price": "200"` levait un `TypeError` nu et
        sortait en code 1 — réessayable — alors que le worker a besoin du
        code 2 pour savoir qu'il ne doit jamais réessayer.

        `bool` est exclu parce qu'il est sous-classe de `int` : un
        `"min_price": true` passerait pour 1.
        """
        if isinstance(valeur, bool) or not isinstance(valeur, int):
            faults.append(
                f"{label} : {valeur!r} n'est pas un entier "
                f"(reçu {type(valeur).__name__})")
            return False
        return True

    @staticmethod
    def _liste(faults: list[str], label: str, valeur) -> bool:
        if not isinstance(valeur, list):
            faults.append(
                f"{label} : attendu une liste, reçu "
                f"{type(valeur).__name__}")
            return False
        return True

    @classmethod
    def from_dict(cls, raw: dict) -> SearchRequest:
        """Depuis un contrat déjà désérialisé.

        Accumule les fautes de FORME (version, clés, types) ici, puis laisse
        `__post_init__` accumuler celles de DOMAINE. Deux passes parce qu'on
        ne peut pas construire l'objet avant d'avoir des types corrects — et
        une requête vide ne doit pas rendre un `KeyError` nu.
        """
        faults: list[str] = []

        version = raw.get("contract")
        if version is None:
            faults.append(
                f"contract : clé manquante (attendu : {CONTRACT!r})")
        elif version != CONTRACT:
            faults.append(
                f"contract : {version!r} inconnu (attendu : {CONTRACT!r})")

        inconnues = set(raw) - cls._ROOT_KEYS
        if inconnues:
            faults.append(
                f"clés inconnues à la racine : {sorted(inconnues)} — sur un "
                f"contrat entre deux dépôts, une clé que le lecteur ignore "
                f"est presque toujours une clé que l'écrivain croyait prise "
                f"en compte")

        for cle in sorted(cls._ROOT_KEYS - {"contract"}):
            if cle not in raw:
                faults.append(f"{cle} : clé manquante")

        dates = {}
        for cle in ("departure_from", "departure_to"):
            brut = raw.get(cle)
            if brut is None:
                continue
            try:
                dates[cle] = date.fromisoformat(brut)
            except (TypeError, ValueError):
                faults.append(
                    f"{cle} : {brut!r} n'est pas une date ISO 8601 "
                    f"(YYYY-MM-DD)")

        legs: list[LegSpec] = []
        brut_legs = raw.get("legs")
        if brut_legs is not None and not isinstance(brut_legs, list):
            faults.append(f"legs : attendu une liste, reçu {type(brut_legs).__name__}")
            brut_legs = None
        for i, brut in enumerate(brut_legs or []):
            if not isinstance(brut, dict):
                faults.append(f"legs[{i}] : attendu un objet")
                continue
            inconnues = set(brut) - cls._LEG_KEYS
            if inconnues:
                faults.append(
                    f"legs[{i}] : clés inconnues {sorted(inconnues)}")
            manquantes = {"origins", "destinations", "weekdays"} - set(brut)
            if manquantes:
                faults.append(
                    f"legs[{i}] : clés manquantes {sorted(manquantes)}")
                continue
            formes_ok = True
            for cle in ("origins", "destinations", "weekdays"):
                formes_ok &= cls._liste(faults, f"legs[{i}].{cle}", brut[cle])
            nuits = brut.get("nights", [])
            if "nights" in brut:
                formes_ok &= cls._liste(faults, f"legs[{i}].nights", nuits)
            if not formes_ok:
                continue
            for n in nuits:
                cls._entier(faults, f"legs[{i}].nights", n)
            legs.append(LegSpec(
                origins=tuple(brut["origins"]),
                destinations=tuple(brut["destinations"]),
                weekdays=tuple(brut["weekdays"]),
                nights=tuple(nuits),
            ))

        for cle in ("max_duration_hours", "min_price", "max_price"):
            if cle in raw:
                cls._entier(faults, cle, raw[cle])

        if faults:
            raise SearchRequestError(faults)

        return cls(
            departure_from=dates["departure_from"],
            departure_to=dates["departure_to"],
            legs=tuple(legs),
            max_duration_hours=raw["max_duration_hours"],
            min_price=raw["min_price"],
            max_price=raw["max_price"],
            baggage=raw["baggage"],
        )

    @classmethod
    def load_contract(cls, path: str | Path) -> dict:
        """Lit et désérialise un contrat, SANS le valider.

        Public et partagé, parce que l'adaptateur de ligne de commande a
        besoin du dictionnaire avant validation pour y appliquer ses
        surcharges. Il avait sa propre copie de ce code, et cette copie avait
        perdu le garde `isinstance(brut, dict)` : un contrat enveloppé dans un
        tableau sortait en `AttributeError` et code 1. Deux copies d'un
        chargeur divergent toujours, et c'est la copie qui TOURNE qui perd le
        garde-fou — l'autre étant celle que les tests regardent.

        Un fichier absent ou un JSON mal formé lèvent `SearchRequestError`,
        pas `OSError` ni `JSONDecodeError` : l'appelant n'a qu'une famille
        d'erreurs à traiter.
        """
        chemin = Path(path)
        try:
            brut = json.loads(chemin.read_text(encoding="utf-8"))
        except OSError as e:
            raise SearchRequestError(
                [f"{chemin} : illisible ({e.strerror})"]) from e
        except json.JSONDecodeError as e:
            raise SearchRequestError(
                [f"{chemin} : JSON mal formé ligne {e.lineno} ({e.msg})"]
            ) from e
        if not isinstance(brut, dict):
            raise SearchRequestError(
                [f"{chemin} : attendu un objet JSON, reçu "
                 f"{type(brut).__name__}"])
        return brut

    @classmethod
    def from_json_file(cls, path: str | Path) -> SearchRequest:
        """Lit, désérialise, valide."""
        return cls.from_dict(cls.load_contract(path))

    def to_dict(self) -> dict:
        """Rend un contrat `search/v1` sérialisable.

        Pas de la symétrie gratuite : le sous-projet 4 en aura besoin pour
        écrire la recherche en base, et le round-trip est le seul test qui
        attrape une divergence entre lecture et écriture du contrat.
        """
        legs = []
        for leg in self.legs:
            out = {
                "origins": list(leg.origins),
                "destinations": list(leg.destinations),
                "weekdays": list(leg.weekdays),
            }
            if leg.nights:
                out["nights"] = list(leg.nights)
            legs.append(out)
        return {
            "contract": CONTRACT,
            "departure_from": self.departure_from.isoformat(),
            "departure_to": self.departure_to.isoformat(),
            "legs": legs,
            "max_duration_hours": self.max_duration_hours,
            "min_price": self.min_price,
            "max_price": self.max_price,
            "baggage": self.baggage,
        }
