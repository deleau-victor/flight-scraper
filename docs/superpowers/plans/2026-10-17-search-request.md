# Modèle de voyage, contrat et paramètres — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use
> checkbox (`- [ ]`) syntax for tracking.

**Goal :** un run reçoit ses paramètres depuis un contrat JSON validé décrivant
un voyage à N tronçons, et le coût d'acheminement disparaît du projet.

**Architecture :** un module `search_request.py` sans aucune dépendance au
dépôt porte `LegSpec`, `SearchRequest` (immuable, validé, sans défaut) et la
génération de candidats. Un `cli.py` construit cet objet depuis un fichier et
des drapeaux, et le passe aux phases qui le reçoivent désormais en argument au
lieu de lire des globales. Les scrapers ne sont pas généralisés : un adaptateur
convertit un candidat à deux tronçons vers le 5-uplet qu'ils attendent.

**Tech Stack :** Python 3.14, `uv`, pytest (`asyncio_mode = "auto"`), aucune
bibliothèque de mock — injection de transport et `monkeypatch`.

**Spec :** [`docs/superpowers/specs/2026-10-17-search-request-design.md`](../specs/2026-10-17-search-request-design.md)

## Global Constraints

- `search_request.py` n'importe **rien du dépôt** : ni `config`, ni `utils`,
  ni `models`. C'est ce qui garantit l'absence de cycle.
- Aucune valeur par défaut sur les onze critères de recherche. Un paramètre
  manquant est une erreur.
- `@dataclass(frozen=True)` partout, et des `tuple` et non des `list` :
  `frozen=True` n'interdit pas de muter une liste portée par un champ.
- La validation **accumule toutes les fautes avant de lever**, dans un
  `SearchRequestError`. Chaque message nomme le champ (indexé quand il est
  dans un tronçon), la valeur fautive, et les valeurs admises.
- Les jours de semaine voyagent en **noms** (`mon`…`sun`), jamais en entiers :
  Python compte lundi = 0, `System.DayOfWeek` en .NET compte dimanche = 0.
- Nommage **anglais** pour le contrat et les nouveaux objets. Les champs
  français de `FlightOffer` ne sont pas touchés ici.
- Codes de sortie : `0` succès, `2` requête invalide, `3` requête valide mais
  non servie, `1` autre défaillance.
- Les bornes de prix restent **exclues** : `min_price < p < max_price`.
- Chaque test nouveau est prouvé par **mutation ciblée**, restauration
  vérifiée au `cmp`. Un test qui ne tombe sous aucune mutation ne prouve rien.
- Vider `__pycache__` avant toute mesure :
  `find . -name __pycache__ -type d -not -path './.venv/*' -exec rm -rf {} +`
- Aucune dégradation silencieuse : si le programme rend moins que ce qu'il
  pourrait, il le dit, par un drapeau unique par process.

## Review Focus

Cinq classes d'entrée que la spec implique sans qu'aucune de ses sections ne
les exerce, les plus susceptibles de mordre un utilisateur réel. Chacune reçoit
son test dans la tâche qui possède le code.

1. **Explosion combinatoire** — une fenêtre d'un an × 7 séjours × 5×3 aéroports
   fait des dizaines de milliers de candidats, soit des semaines de scraping.
   Attendu : le programme le dit avant de commencer. *(Tâche 5)*
2. **Fenêtre entièrement dans le passé** — Google ne rend rien pour des dates
   passées, donc le run est perdu en silence. Attendu : un avertissement nommé.
   *(détection en tâche 3, annonce en tâche 5)*
3. **Doublons dans `origins`, `destinations` ou `nights`** — produisent des
   candidats identiques, donc du réseau payé deux fois. Attendu : refus à la
   validation, qui nomme la valeur dupliquée. *(Tâche 1)*
4. **Un tronçon dont une origine est aussi une destination** (`CDG → CDG`) —
   un vol de longueur nulle. Attendu : refus à la validation. *(Tâche 1)*
5. **Codes d'aéroport en minuscules ou entourés d'espaces** — inévitable sur
   un fichier édité à la main. Attendu : refus explicite nommant la valeur,
   jamais une normalisation silencieuse qui masquerait une faute de frappe.
   *(Tâche 1)*

---

## Structure des fichiers

**Créés**

| fichier | responsabilité |
|---|---|
| `search_request.py` | `LegSpec`, `SearchRequest`, `TripCandidate`, validation, candidats, sérialisation. Aucune dépendance au dépôt. |
| `cli.py` | `argparse`, fusion fichier + drapeaux, codes de sortie. Dépend de `search_request` et `config`. |
| `tests/test_search_request.py` | le modèle, la validation, les candidats, le contrat. |
| `tests/test_cli.py` | l'adaptateur et ses codes de sortie. |
| `data/exemples/aller-retour.json` | un contrat valide, servant de fixture et d'exemple. |

**Modifiés** : `config.py`, `models.py`, `utils.py`, `main.py`, `aggregator.py`,
`prefilter.py`, `reporting.py`, `scrapers/calendar_picker_scraper.py`,
`scrapers/fast_flights_scraper.py`, `scrapers/self_transfer_builder.py`,
`scrapers/hub_discovery.py`, `scrapers/booking_enrichment.py`, et sept
fichiers de tests.

**Supprimés** : `debug_failing_url.py`, `debug_headless_fetch.py`,
`debug_self_transfer.py`, `debug_visual.py`.

---

## Task 1 : `LegSpec`, `SearchRequest` et la validation

**Files:**
- Create: `search_request.py`
- Test: `tests/test_search_request.py`

**Interfaces:**
- Consumes: rien.
- Produces: `CONTRACT: str`, `WEEKDAY_INDEX: dict[str, int]`,
  `SearchRequestError(ValueError)` avec `.faults: list[str]`,
  `LegSpec(origins: tuple[str, ...], destinations: tuple[str, ...],
  weekdays: tuple[str, ...], nights: tuple[int, ...] = ())`,
  `SearchRequest(departure_from: date, departure_to: date,
  legs: tuple[LegSpec, ...], max_duration_hours: int, min_price: int,
  max_price: int, baggage: str)`, et les méthodes
  `accepts_price(total: float) -> bool`,
  `accepts_duration(duration_min: int) -> bool`.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
"""Le modèle de voyage : validation, candidats, contrat. Aucun réseau."""

from dataclasses import replace
from datetime import date, timedelta

import pytest

from search_request import (
    CONTRACT, WEEKDAY_INDEX, LegSpec, SearchRequest, SearchRequestError,
)

ALLER = LegSpec(
    origins=("CDG", "ORY"), destinations=("LIM",),
    weekdays=("wed", "thu"), nights=(21, 22),
)
RETOUR = LegSpec(
    origins=("LIM",), destinations=("CDG", "ORY"), weekdays=("fri", "sat"),
)


def requete_aller_retour(**surcharges) -> SearchRequest:
    """Un aller-retour valide, que chaque test modifie par `replace`."""
    base = SearchRequest(
        departure_from=date(2027, 4, 28), departure_to=date(2027, 5, 21),
        legs=(ALLER, RETOUR), max_duration_hours=30,
        min_price=200, max_price=5000, baggage="checked",
    )
    return replace(base, **surcharges) if surcharges else base


def fautes(**surcharges) -> list[str]:
    """Les fautes levées par une requête, ou [] si elle est valide."""
    try:
        requete_aller_retour(**surcharges)
    except SearchRequestError as e:
        return e.faults
    return []


def test_un_aller_retour_valide_ne_leve_pas():
    assert requete_aller_retour().baggage == "checked"


def test_la_table_des_jours_correspond_a_date_weekday():
    """LE test qui protège du décalage Python/.NET.

    Python compte lundi = 0 (`date.weekday()`), `System.DayOfWeek` en .NET
    compte dimanche = 0. Si le contrat transportait des entiers, les deux
    côtés décaleraient tout d'une case en silence, chacun trouvant ses
    valeurs parfaitement légales. La table est donc vérifiée contre une
    semaine réelle, pas contre elle-même.
    """
    lundi = date(2027, 4, 26)          # un lundi vérifiable
    assert lundi.weekday() == 0
    attendu = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    for decalage, nom in enumerate(attendu):
        jour = lundi + timedelta(days=decalage)
        assert WEEKDAY_INDEX[nom] == jour.weekday(), nom


def test_la_fenetre_a_l_envers_est_nommee():
    f = fautes(departure_to=date(2027, 3, 1))
    assert len(f) == 1
    assert "departure_to" in f[0] and "2027-03-01" in f[0]


def test_un_prix_max_sous_le_min_est_nomme():
    f = fautes(min_price=5000, max_price=150)
    assert len(f) == 1
    assert "max_price" in f[0] and "150" in f[0] and "5000" in f[0]


def test_un_bagage_inconnu_nomme_les_valeurs_admises():
    f = fautes(baggage="soute")
    assert len(f) == 1
    assert "baggage" in f[0] and "cabin" in f[0] and "checked" in f[0]


def test_aucun_troncon_est_une_faute():
    f = fautes(legs=())
    assert len(f) == 1
    assert "legs" in f[0]


def test_toutes_les_fautes_sont_nommees_ensemble():
    """Un service appelant doit apprendre ses erreurs en UN aller-retour.

    Les lever une par une le forcerait à un déploiement par faute.
    """
    f = fautes(departure_to=date(2027, 3, 1), max_price=100, baggage="soute")
    assert len(f) == 3
    assert any("departure_to" in x for x in f)
    assert any("max_price" in x for x in f)
    assert any("baggage" in x for x in f)


def test_le_message_porte_les_trois_fautes():
    with pytest.raises(SearchRequestError) as exc:
        requete_aller_retour(
            departure_to=date(2027, 3, 1), max_price=100, baggage="soute")
    texte = str(exc.value)
    assert "3 paramètres invalides" in texte
    assert texte.count("\n  - ") == 3


def test_un_jour_inconnu_est_nomme_avec_son_troncon():
    mauvais = replace(ALLER, weekdays=("mercredi",))
    f = fautes(legs=(mauvais, RETOUR))
    assert len(f) == 1
    assert "legs[0].weekdays" in f[0] and "mercredi" in f[0]


def test_un_code_iata_minuscule_est_refuse_sans_etre_normalise():
    """Refus explicite, jamais de normalisation silencieuse.

    Normaliser « cdg » en « CDG » masquerait aussi « CGD », qui est une
    faute de frappe et non une casse. Mieux vaut nommer la valeur.
    """
    f = fautes(legs=(replace(ALLER, origins=("cdg",)), RETOUR))
    assert len(f) == 1
    assert "legs[0].origins" in f[0] and "cdg" in f[0]


def test_un_code_iata_entoure_d_espaces_est_refuse():
    f = fautes(legs=(replace(ALLER, origins=(" CDG",)), RETOUR))
    assert len(f) == 1
    assert "legs[0].origins" in f[0]


def test_un_doublon_d_aeroport_est_refuse():
    """Un doublon produit des candidats identiques, donc du réseau payé
    deux fois pour le même vol."""
    f = fautes(legs=(replace(ALLER, origins=("CDG", "CDG")), RETOUR))
    assert len(f) == 1
    assert "legs[0].origins" in f[0] and "CDG" in f[0]


def test_un_doublon_de_sejour_est_refuse():
    f = fautes(legs=(replace(ALLER, nights=(21, 21)), RETOUR))
    assert len(f) == 1
    assert "legs[0].nights" in f[0]


def test_un_troncon_dont_l_origine_est_aussi_destination_est_refuse():
    """`CDG → CDG` est un vol de longueur nulle."""
    f = fautes(legs=(replace(ALLER, destinations=("CDG",)),
                     replace(RETOUR, origins=("CDG",))))
    assert any("legs[0]" in x and "CDG" in x for x in f)


def test_la_continuite_rompue_est_nommee():
    """Les origines du tronçon n doivent être un SOUS-ENSEMBLE des
    destinations du n−1 : on repart d'où l'on est arrivé."""
    f = fautes(legs=(ALLER, replace(RETOUR, origins=("YUL",))))
    assert len(f) == 1
    assert "legs[1].origins" in f[0] and "YUL" in f[0]


def test_des_sejours_sur_le_dernier_troncon_sont_refuses():
    """Le dernier tronçon n'a pas de séjour : on est rentré."""
    f = fautes(legs=(ALLER, replace(RETOUR, nights=(3,))))
    assert len(f) == 1
    assert "legs[1].nights" in f[0]


def test_des_sejours_absents_sur_un_troncon_intermediaire_sont_refuses():
    f = fautes(legs=(replace(ALLER, nights=()), RETOUR))
    assert len(f) == 1
    assert "legs[0].nights" in f[0]


def test_un_sejour_de_zero_nuit_est_accepte():
    """Une escale de même journée est un voyage légitime ; c'est à
    `max_duration_hours` de dire si le vol tient."""
    assert requete_aller_retour(
        legs=(replace(ALLER, nights=(0,)), RETOUR)).legs[0].nights == (0,)


def test_un_sejour_negatif_est_refuse():
    f = fautes(legs=(replace(ALLER, nights=(-1,)), RETOUR))
    assert len(f) == 1
    assert "legs[0].nights" in f[0]


def test_la_requete_est_immuable():
    r = requete_aller_retour()
    with pytest.raises(Exception):
        r.baggage = "cabin"


def test_les_bornes_de_prix_sont_exclues():
    """Fidélité au comportement actuel : `MIN_PRICE < p < MAX_PRICE` est
    écrit à l'identique dans aggregator et les deux scrapers."""
    r = requete_aller_retour(min_price=200, max_price=5000)
    assert r.accepts_price(201) is True
    assert r.accepts_price(4999) is True
    assert r.accepts_price(200) is False
    assert r.accepts_price(5000) is False


def test_la_duree_accepte_la_limite_exacte():
    r = requete_aller_retour(max_duration_hours=30)
    assert r.accepts_duration(30 * 60) is True
    assert r.accepts_duration(30 * 60 + 1) is False


def test_le_contrat_porte_son_numero_de_version():
    assert CONTRACT == "search/v1"
```

- [ ] **Step 2 : lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_search_request.py -q`
Expected: FAIL avec `ModuleNotFoundError: No module named 'search_request'`

- [ ] **Step 3 : écrire `search_request.py`**

```python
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
```

- [ ] **Step 4 : lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_search_request.py -q`
Expected: PASS, 22 tests

- [ ] **Step 5 : prouver les tests par mutation**

Pour chacune, appliquer la mutation, lancer
`uv run pytest tests/test_search_request.py -q`, vérifier l'échec, restaurer
depuis une copie de référence, vérifier `cmp`.

| mutation | échec attendu |
|---|---|
| `WEEKDAY_INDEX["sun"] = 0` (convention .NET) | `test_la_table_des_jours...` |
| `if faults: raise` → `if len(faults) > 2: raise` | les tests de faute unique |
| `faults.append(...)` → `raise SearchRequestError([...])` dans `_check_globals` | `test_toutes_les_fautes_sont_nommees_ensemble` |
| `min_price < total < max_price` → `<=` des deux côtés | `test_les_bornes_de_prix_sont_exclues` |
| `duration_min <= …` → `<` | `test_la_duree_accepte_la_limite_exacte` |
| `_IATA_RE` → `re.compile(r"^[A-Za-z]{3}$")` | les deux tests de casse/espaces |
| retrait du bloc `doublons` dans `_check_airports` | `test_un_doublon_d_aeroport...` |
| retrait du bloc `communs` | `test_un_troncon_dont_l_origine...` |
| `set(leg.origins) - set(...)` → `&` | `test_la_continuite_rompue_est_nommee` |
| `if derniere: if leg.nights` → `if False` | `test_des_sejours_sur_le_dernier...` |

- [ ] **Step 6 : commit**

```bash
git add search_request.py tests/test_search_request.py
git commit -m "feat(recherche): modèle de voyage à N tronçons et validation

Un voyage est une suite de tronçons, chacun portant ses ensembles
d'origines et de destinations et le séjour à sa destination. L'aller-retour
n'est qu'un cas à deux tronçons.

La validation ACCUMULE toutes les fautes avant de lever : un service
appelant doit apprendre ses erreurs en un aller-retour, pas une par
déploiement. Chaque message nomme le champ indexé, la valeur fautive et
les valeurs admises.

WEEKDAY_INDEX est vérifiée contre date.weekday() sur une semaine réelle,
et non contre elle-même : Python compte lundi = 0, System.DayOfWeek en
.NET compte dimanche = 0, et des entiers dans le contrat décaleraient tout
d'une case en silence.

Aucune normalisation des codes IATA : « cdg » est refusé plutôt que
corrigé, parce que corriger masquerait aussi « CGD », qui est une faute de
frappe et non une casse.

Dix mutations, dix échecs, restauration vérifiée au cmp."
```

---

## Task 2 : `unsupported_reason`

**Files:**
- Modify: `search_request.py`
- Test: `tests/test_search_request.py`

**Interfaces:**
- Consumes: `SearchRequest` (Task 1).
- Produces: `SearchRequest.unsupported_reason() -> str | None`.

- [ ] **Step 1 : écrire les tests qui échouent**

Ajouter `import re` en tête du fichier de tests — la tâche 1 ne l'importait
pas, parce qu'un import mort dans un commit à part entière est une faute de
lint.

```python
def test_un_aller_retour_est_servi():
    assert requete_aller_retour().unsupported_reason() is None


def test_un_aller_simple_est_refuse_par_une_etiquette():
    """Exprimable par le modèle, pas encore cherchable — sous-projet 2."""
    r = requete_aller_retour(legs=(replace(ALLER, nights=()),))
    assert r.unsupported_reason() == "search:unsupported:one-way"


def test_un_multi_destinations_est_refuse_et_porte_son_arite():
    yul = LegSpec(origins=("CDG",), destinations=("YUL",),
                  weekdays=("wed",), nights=(3,))
    lim = LegSpec(origins=("YUL",), destinations=("LIM",),
                  weekdays=("sat",), nights=(20,))
    rentree = LegSpec(origins=("LIM",), destinations=("CDG",),
                      weekdays=("fri",))
    r = requete_aller_retour(legs=(yul, lim, rentree))
    assert r.unsupported_reason() == "search:unsupported:multi-city:3"


def test_une_machoire_ouverte_est_refusee():
    """Arriver à LIM et repartir de LIM vers ORY quand on est parti de CDG :
    le dernier tronçon ne revient pas à l'origine du premier."""
    r = requete_aller_retour(
        legs=(replace(ALLER, origins=("CDG",)),
              replace(RETOUR, destinations=("ORY",))))
    assert r.unsupported_reason() == "search:unsupported:open-jaw"


def test_l_etiquette_suit_la_convention_des_tags_du_depot():
    """Même forme que les `panel:*` du panneau de réservation, pour qu'un
    tag se lise de la même façon d'un bout à l'autre du projet."""
    r = requete_aller_retour(legs=(replace(ALLER, nights=()),))
    assert re.match(r"^search:unsupported:[a-z-]+(:\d+)?$",
                    r.unsupported_reason())
```

- [ ] **Step 2 : lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_search_request.py -q -k unsupported or machoire or etiquette`
Expected: FAIL avec `AttributeError: 'SearchRequest' object has no attribute 'unsupported_reason'`

- [ ] **Step 3 : implémenter**

Ajouter à `SearchRequest`, après les prédicats :

```python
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
```

- [ ] **Step 4 : lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_search_request.py -q`
Expected: PASS, 27 tests

- [ ] **Step 5 : prouver les tests par mutation**

| mutation | échec attendu |
|---|---|
| `len(self.legs) == 1` → `== 0` | `test_un_aller_simple_est_refuse...` |
| `len(self.legs) > 2` → `> 3` | `test_un_multi_destinations...` |
| retrait du bloc mâchoire ouverte | `test_une_machoire_ouverte_est_refusee` |
| `f"…multi-city:{len(self.legs)}"` → `"…multi-city"` | `test_un_multi_destinations...` |

- [ ] **Step 6 : commit**

```bash
git add search_request.py tests/test_search_request.py
git commit -m "feat(recherche): refus nommé des formes non encore servies

unsupported_reason rend une étiquette du style des panel:* du panneau —
search:unsupported:one-way, multi-city:3, open-jaw — ou None.

SÉPARÉ de la validation, et c'est le point : une requête refusée ici est
bien FORMÉE. Ce n'est pas une faute de l'utilisateur mais une capacité que
le moteur n'a pas encore, d'où un code de sortie distinct (3, pas 2) et
une étiquette que l'interface affiche comme « pas encore ». Les confondre
ferait mentir l'interface : une requête invalide doit repartir vers
l'utilisateur, une requête non servie redeviendra servable après une
livraison sans qu'il touche à quoi que ce soit.

Quatre mutations, quatre échecs."
```

---

## Task 3 : `TripCandidate`, `candidates()` et les garde-fous de volume

**Files:**
- Modify: `search_request.py`
- Test: `tests/test_search_request.py`

**Interfaces:**
- Consumes: `SearchRequest`, `LegSpec` (Task 1).
- Produces: `TripCandidate(legs: tuple[tuple[date, str, str], ...])`,
  `SearchRequest.candidates() -> tuple[TripCandidate, ...]`,
  `SearchRequest.accepts_candidate(candidate: TripCandidate) -> bool`,
  `SearchRequest.window_is_past(today: date) -> bool`.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_un_candidat_porte_une_date_et_deux_aeroports_par_troncon():
    r = requete_aller_retour(
        departure_from=date(2027, 4, 28), departure_to=date(2027, 4, 28),
        legs=(LegSpec(origins=("CDG",), destinations=("LIM",),
                      weekdays=("wed",), nights=(21,)),
              LegSpec(origins=("LIM",), destinations=("CDG",),
                      weekdays=("wed",))))
    assert date(2027, 4, 28).weekday() == WEEKDAY_INDEX["wed"]
    (candidat,) = r.candidates()
    assert candidat.legs == (
        (date(2027, 4, 28), "CDG", "LIM"),
        (date(2027, 5, 19), "LIM", "CDG"),
    )


def test_le_jour_du_second_troncon_filtre_le_candidat():
    """2027-04-28 + 21 nuits = 2027-05-19, un mercredi. Si le retour
    n'autorise que le jeudi, le candidat disparaît."""
    r = requete_aller_retour(
        departure_from=date(2027, 4, 28), departure_to=date(2027, 4, 28),
        legs=(LegSpec(origins=("CDG",), destinations=("LIM",),
                      weekdays=("wed",), nights=(21,)),
              LegSpec(origins=("LIM",), destinations=("CDG",),
                      weekdays=("thu",))))
    assert r.candidates() == ()


def test_une_fenetre_sans_jour_autorise_rend_zero_candidat_sans_lever():
    r = requete_aller_retour(
        departure_from=date(2027, 4, 26), departure_to=date(2027, 4, 27),
        legs=(LegSpec(origins=("CDG",), destinations=("LIM",),
                      weekdays=("sat",), nights=(21,)),
              LegSpec(origins=("LIM",), destinations=("CDG",),
                      weekdays=("sat",))))
    assert r.candidates() == ()


def test_les_aeroports_sont_apparies_a_l_identique_d_un_troncon_a_l_autre():
    """V1 : on revient de l'aéroport où l'on est arrivé, et vers celui dont
    on est parti. La mâchoire ouverte est refusée par unsupported_reason."""
    r = requete_aller_retour(
        departure_from=date(2027, 4, 28), departure_to=date(2027, 4, 28),
        legs=(LegSpec(origins=("CDG", "ORY"), destinations=("LIM", "CUZ"),
                      weekdays=("wed",), nights=(21,)),
              LegSpec(origins=("LIM", "CUZ"), destinations=("CDG", "ORY"),
                      weekdays=("wed",))))
    paires = {(c.legs[0][1], c.legs[0][2]) for c in r.candidates()}
    assert paires == {("CDG", "LIM"), ("CDG", "CUZ"),
                      ("ORY", "LIM"), ("ORY", "CUZ")}
    for c in r.candidates():
        assert c.legs[1][1] == c.legs[0][2]   # on repart d'où l'on arrive
        assert c.legs[1][2] == c.legs[0][1]   # on rentre d'où l'on part


def test_un_aller_simple_rend_un_candidat_a_un_troncon():
    """`candidates` sait déjà le faire, même si le pipeline le refuse : ça
    coûte deux lignes et c'est exercé, donc le sous-projet 2 n'aura rien à
    y reprendre."""
    r = requete_aller_retour(
        departure_from=date(2027, 4, 28), departure_to=date(2027, 4, 28),
        legs=(LegSpec(origins=("CDG",), destinations=("LIM",),
                      weekdays=("wed",)),))
    (candidat,) = r.candidates()
    assert candidat.legs == ((date(2027, 4, 28), "CDG", "LIM"),)


def test_trois_troncons_levent_plutot_que_de_rendre_un_resultat_tronque():
    yul = LegSpec(origins=("CDG",), destinations=("YUL",),
                  weekdays=("wed",), nights=(3,))
    lim = LegSpec(origins=("YUL",), destinations=("LIM",),
                  weekdays=("sat",), nights=(20,))
    rentree = LegSpec(origins=("LIM",), destinations=("CDG",),
                      weekdays=("fri",))
    r = requete_aller_retour(legs=(yul, lim, rentree))
    with pytest.raises(NotImplementedError) as exc:
        r.candidates()
    assert "multi-city" in str(exc.value)


def test_accepts_candidate_refuse_un_sejour_hors_liste():
    r = requete_aller_retour()
    from search_request import TripCandidate
    mauvais = TripCandidate(legs=(
        (date(2027, 4, 28), "CDG", "LIM"),
        (date(2027, 5, 1), "LIM", "CDG"),      # 3 nuits, hors (21, 22)
    ))
    assert r.accepts_candidate(mauvais) is False


def test_accepts_candidate_refuse_une_date_hors_fenetre():
    r = requete_aller_retour()
    from search_request import TripCandidate
    mauvais = TripCandidate(legs=(
        (date(2027, 1, 6), "CDG", "LIM"),      # avant departure_from
        (date(2027, 1, 27), "LIM", "CDG"),
    ))
    assert r.accepts_candidate(mauvais) is False


def test_accepts_candidate_accepte_ce_que_candidates_produit():
    """Le seul invariant qui compte entre les deux : tout ce qui est généré
    doit être accepté. Sans lui, un filtre pourrait jeter la production du
    générateur sans que rien ne le signale."""
    r = requete_aller_retour()
    produits = r.candidates()
    assert produits
    assert all(r.accepts_candidate(c) for c in produits)


def test_une_fenetre_entierement_passee_est_detectable():
    """Google ne rend rien pour des dates passées : le run serait perdu en
    silence. L'appelant doit pouvoir le dire avant de commencer."""
    r = requete_aller_retour(
        departure_from=date(2020, 1, 1), departure_to=date(2020, 2, 1))
    assert r.window_is_past(today=date(2027, 1, 1)) is True
    assert requete_aller_retour().window_is_past(
        today=date(2027, 1, 1)) is False
```

- [ ] **Step 2 : lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_search_request.py -q`
Expected: FAIL avec `ImportError: cannot import name 'TripCandidate'`

- [ ] **Step 3 : implémenter**

Ajouter à `search_request.py`, après `LegSpec` pour `TripCandidate` et dans
`SearchRequest` pour le reste :

```python
@dataclass(frozen=True)
class TripCandidate:
    """Un voyage CONCRET à explorer : une date et une paire d'aéroports par
    tronçon.

    Généralise le 5-uplet `(aller, retour, durée, dep, arrival)` que les
    scrapers consomment aujourd'hui. La durée n'y figure pas : elle se
    déduit des dates, et la porter en double serait deux sources de vérité.
    """
    legs: tuple[tuple[date, str, str], ...]   # (date, origine, destination)
```

```python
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
        for i, (jour, _, _) in enumerate(candidate.legs):
            if jour.weekday() not in self._indexes(self.legs[i].weekdays):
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
```

Ajouter `from datetime import date, timedelta` en tête du module.

- [ ] **Step 4 : lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_search_request.py -q`
Expected: PASS, 37 tests

- [ ] **Step 5 : prouver les tests par mutation**

| mutation | échec attendu |
|---|---|
| `if len(self.legs) > 2: raise` → `pass` | `test_trois_troncons_levent...` |
| `premier + timedelta(days=nuits)` → `days=nuits + 1` | `test_un_candidat_porte_une_date...` |
| retrait du filtre `retour.weekday() not in …` | `test_le_jour_du_second_troncon...` |
| `legs.append((retour, destination, origine))` → `(retour, origine, destination)` | `test_les_aeroports_sont_apparies...` |
| `nuits not in self.legs[i].nights` → `in` | `test_accepts_candidate_refuse_un_sejour...` |
| `self.departure_to < today` → `>` | `test_une_fenetre_entierement_passee...` |
| `(self.legs[0].nights or (None,))` → `self.legs[0].nights` | `test_un_aller_simple_rend_un_candidat...` |

- [ ] **Step 6 : commit**

```bash
git add search_request.py tests/test_search_request.py
git commit -m "feat(recherche): génération des candidats de voyage

TripCandidate porte une date et une paire d'aéroports par tronçon, et
généralise le 5-uplet (aller, retour, durée, dep, arrival) des scrapers.
La durée n'y figure pas : elle se déduit des dates, et la porter en double
serait deux sources de vérité.

candidates() gère un et DEUX tronçons, et lève au-delà. Écrire un
appariement général à N tronçons produirait du code que rien n'exercerait
— le défaut même contre lequel la spec met en garde. L'aller simple coûte
deux lignes et il est testé, donc le sous-projet 2 n'aura rien à reprendre
ici.

Un invariant lie le générateur au filtre : tout ce que candidates produit
doit être accepté par accepts_candidate. Sans lui, un filtre pourrait
jeter la production du générateur sans que rien ne le signale.

window_is_past prend `today` en argument plutôt que de lire l'horloge,
pour que le test ne dépende pas du jour où il tourne.

Sept mutations, sept échecs."
```

---

## Task 4 : sérialisation du contrat

**Files:**
- Modify: `search_request.py`
- Create: `data/exemples/aller-retour.json`
- Test: `tests/test_search_request.py`

**Interfaces:**
- Consumes: `SearchRequest`, `LegSpec` (Task 1).
- Produces: `SearchRequest.from_dict(raw: dict) -> SearchRequest`,
  `SearchRequest.from_json_file(path: str | Path) -> SearchRequest`,
  `SearchRequest.to_dict() -> dict`.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
CONTRAT_VALIDE = {
    "contract": "search/v1",
    "departure_from": "2027-04-28",
    "departure_to": "2027-05-21",
    "legs": [
        {"origins": ["CDG", "ORY"], "destinations": ["LIM"],
         "weekdays": ["wed", "thu"], "nights": [21, 22]},
        {"origins": ["LIM"], "destinations": ["CDG", "ORY"],
         "weekdays": ["fri", "sat"]},
    ],
    "max_duration_hours": 30,
    "min_price": 200,
    "max_price": 5000,
    "baggage": "checked",
}


def test_un_contrat_valide_construit_la_requete():
    r = SearchRequest.from_dict(CONTRAT_VALIDE)
    assert r.departure_from == date(2027, 4, 28)
    assert r.legs[0].nights == (21, 22)
    assert r.legs[1].nights == ()
    assert isinstance(r.legs, tuple) and isinstance(r.legs[0].origins, tuple)


def test_le_round_trip_est_fidele():
    """Le seul test qui attrape une divergence entre lecture et écriture du
    contrat — et le sous-projet 4 écrira la recherche en base avec to_dict."""
    assert SearchRequest.from_dict(CONTRAT_VALIDE).to_dict() == CONTRAT_VALIDE


def test_une_version_de_contrat_inconnue_est_refusee():
    raw = {**CONTRAT_VALIDE, "contract": "search/v2"}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    assert "search/v2" in str(exc.value) and "search/v1" in str(exc.value)


def test_un_contrat_sans_version_est_refuse():
    raw = {k: v for k, v in CONTRAT_VALIDE.items() if k != "contract"}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    assert "contract" in str(exc.value)


def test_une_cle_racine_inconnue_est_refusee():
    """Sur un contrat entre deux dépôts, une clé que le lecteur ignore est
    presque toujours une clé que l'écrivain croyait prise en compte."""
    raw = {**CONTRAT_VALIDE, "currency": "EUR"}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    assert "currency" in str(exc.value)


def test_une_cle_de_troncon_inconnue_est_refusee():
    raw = {**CONTRAT_VALIDE,
           "legs": [{**CONTRAT_VALIDE["legs"][0], "cabin": "economy"},
                    CONTRAT_VALIDE["legs"][1]]}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    assert "cabin" in str(exc.value) and "legs[0]" in str(exc.value)


def test_une_cle_racine_manquante_est_nommee():
    raw = {k: v for k, v in CONTRAT_VALIDE.items() if k != "min_price"}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    assert "min_price" in str(exc.value)


def test_toutes_les_cles_manquantes_sont_nommees_ensemble():
    raw = {"contract": "search/v1"}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    texte = str(exc.value)
    for cle in ("departure_from", "departure_to", "legs", "max_duration_hours",
                "min_price", "max_price", "baggage"):
        assert cle in texte, cle


def test_une_date_mal_formee_est_nommee():
    raw = {**CONTRAT_VALIDE, "departure_from": "28/04/2027"}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    assert "departure_from" in str(exc.value) and "28/04/2027" in str(exc.value)


def test_un_fichier_absent_leve_une_erreur_de_requete():
    """Une seule famille d'erreurs pour l'appelant : pas d'OSError qui
    remonte."""
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_json_file("/n/existe/pas.json")
    assert "pas.json" in str(exc.value)


def test_un_json_mal_forme_leve_une_erreur_de_requete(tmp_path):
    f = tmp_path / "casse.json"
    f.write_text("{ ceci n'est pas du json", encoding="utf-8")
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_json_file(f)
    assert str(f) in str(exc.value)


def test_le_fichier_d_exemple_du_depot_est_valide():
    """L'exemple livré doit rester valide : c'est la première chose qu'un
    nouvel utilisateur copie."""
    r = SearchRequest.from_json_file("data/exemples/aller-retour.json")
    assert r.unsupported_reason() is None
```

- [ ] **Step 2 : lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_search_request.py -q`
Expected: FAIL avec `AttributeError: type object 'SearchRequest' has no attribute 'from_dict'`

- [ ] **Step 3 : implémenter**

Ajouter `import json` et `from pathlib import Path` en tête, puis dans
`SearchRequest` :

```python
    # ─── sérialisation ───

    _ROOT_KEYS = frozenset({
        "contract", "departure_from", "departure_to", "legs",
        "max_duration_hours", "min_price", "max_price", "baggage",
    })
    _LEG_KEYS = frozenset({
        "origins", "destinations", "weekdays", "nights",
    })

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
            legs.append(LegSpec(
                origins=tuple(brut["origins"]),
                destinations=tuple(brut["destinations"]),
                weekdays=tuple(brut["weekdays"]),
                nights=tuple(brut.get("nights", ())),
            ))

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
    def from_json_file(cls, path: str | Path) -> SearchRequest:
        """Lit, désérialise, délègue.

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
        return cls.from_dict(brut)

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
```

Créer `data/exemples/aller-retour.json` :

```json
{
  "contract": "search/v1",
  "departure_from": "2027-04-28",
  "departure_to": "2027-05-21",
  "legs": [
    {
      "origins": ["CDG", "ORY", "BVA", "CRL", "BRU"],
      "destinations": ["LIM", "CUZ", "AQP"],
      "weekdays": ["wed", "thu", "fri", "sat"],
      "nights": [21, 22, 23, 24, 25, 26, 27]
    },
    {
      "origins": ["LIM", "CUZ", "AQP"],
      "destinations": ["CDG", "ORY", "BVA", "CRL", "BRU"],
      "weekdays": ["fri", "sat", "sun", "mon"]
    }
  ],
  "max_duration_hours": 30,
  "min_price": 200,
  "max_price": 5000,
  "baggage": "checked"
}
```

- [ ] **Step 4 : lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_search_request.py -q`
Expected: PASS, 49 tests

- [ ] **Step 5 : prouver les tests par mutation**

| mutation | échec attendu |
|---|---|
| `version != CONTRACT` → `version.split("/")[0] != "search"` | `test_une_version_de_contrat_inconnue...` |
| retrait du bloc `inconnues` racine | `test_une_cle_racine_inconnue...` |
| retrait du bloc `inconnues` de tronçon | `test_une_cle_de_troncon_inconnue...` |
| `if leg.nights:` → toujours écrire `nights` | `test_le_round_trip_est_fidele` |
| `except OSError` retiré | `test_un_fichier_absent...` |
| `tuple(brut["origins"])` → `brut["origins"]` | `test_un_contrat_valide...` (assert `isinstance ... tuple`) |

- [ ] **Step 6 : commit**

```bash
git add search_request.py tests/test_search_request.py data/exemples/aller-retour.json
git commit -m "feat(recherche): contrat search/v1, lecture et écriture

from_dict accumule les fautes de FORME (version, clés, types) puis laisse
__post_init__ accumuler celles de DOMAINE. Deux passes parce qu'on ne peut
pas construire l'objet avant d'avoir des types corrects — et une requête
vide ne doit pas rendre un KeyError nu.

Les clés inconnues sont refusées aux DEUX niveaux, racine et tronçon : sur
un contrat entre deux dépôts, une clé que le lecteur ignore est presque
toujours une clé que l'écrivain croyait prise en compte.

from_json_file ne laisse remonter ni OSError ni JSONDecodeError :
l'appelant n'a qu'une famille d'erreurs à traiter.

to_dict n'est pas de la symétrie gratuite — le sous-projet 4 écrira la
recherche en base avec, et le round-trip est le seul test qui attrape une
divergence entre lecture et écriture.

Six mutations, six échecs."
```

---

## Task 5 : l'adaptateur de ligne de commande

**Files:**
- Create: `cli.py`
- Create: `tests/test_cli.py`
- Modify: `main.py`
- Modify: `config.py`

**Interfaces:**
- Consumes: `SearchRequest.from_json_file`, `from_dict`, `unsupported_reason`,
  `window_is_past`, `SearchRequestError` (Tasks 1-4).
- Produces: `cli.build_request(argv: list[str]) -> SearchRequest` (lève
  `SearchRequestError` ou `UnsupportedSearch`), `cli.UnsupportedSearch`
  (porte `.reason: str`), `cli.EXIT_INVALID = 2`, `cli.EXIT_UNSUPPORTED = 3`,
  `cli.main(argv) -> int`, et dans `config.py` la constante
  `MAX_CANDIDATES_WARN = 5000`.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
"""L'adaptateur de ligne de commande : fusion, validation, codes de sortie."""

import json

import pytest

import cli
from search_request import SearchRequestError

EXEMPLE = "data/exemples/aller-retour.json"


def test_un_fichier_seul_construit_la_requete():
    r = cli.build_request(["--search", EXEMPLE])
    assert r.baggage == "checked"
    assert r.max_price == 5000


def test_un_drapeau_global_surcharge_le_fichier():
    r = cli.build_request(["--search", EXEMPLE, "--max-price", "3000"])
    assert r.max_price == 3000
    assert r.min_price == 200          # le reste du fichier est conservé


def test_search_absent_est_une_erreur_d_usage():
    with pytest.raises(SystemExit) as exc:
        cli.build_request([])
    assert exc.value.code == cli.EXIT_INVALID


def test_un_fichier_incomplet_nomme_toutes_ses_cles_manquantes(tmp_path):
    f = tmp_path / "partiel.json"
    f.write_text(json.dumps({"contract": "search/v1"}), encoding="utf-8")
    with pytest.raises(SearchRequestError) as exc:
        cli.build_request(["--search", str(f)])
    for cle in ("departure_from", "legs", "baggage"):
        assert cle in str(exc.value), cle


def test_un_aller_simple_est_refuse_avec_le_code_trois(tmp_path):
    """Requête bien FORMÉE que le moteur ne sait pas servir : code 3, pas 2.

    Le worker du sous-projet 4 a besoin de la distinction — une requête
    invalide repart vers l'utilisateur, une requête non servie redeviendra
    servable après une livraison sans qu'il touche à rien.
    """
    contrat = json.loads(open(EXEMPLE, encoding="utf-8").read())
    contrat["legs"] = [{k: v for k, v in contrat["legs"][0].items()
                        if k != "nights"}]
    f = tmp_path / "aller-simple.json"
    f.write_text(json.dumps(contrat), encoding="utf-8")
    with pytest.raises(cli.UnsupportedSearch) as exc:
        cli.build_request(["--search", str(f)])
    assert exc.value.reason == "search:unsupported:one-way"


def test_main_rend_deux_sur_une_requete_invalide(tmp_path, capsys):
    f = tmp_path / "partiel.json"
    f.write_text(json.dumps({"contract": "search/v1"}), encoding="utf-8")
    assert cli.main(["--search", str(f)]) == cli.EXIT_INVALID
    assert "departure_from" in capsys.readouterr().err


def test_main_rend_trois_sur_une_requete_non_servie(tmp_path, capsys):
    contrat = json.loads(open(EXEMPLE, encoding="utf-8").read())
    contrat["legs"] = [{k: v for k, v in contrat["legs"][0].items()
                        if k != "nights"}]
    f = tmp_path / "aller-simple.json"
    f.write_text(json.dumps(contrat), encoding="utf-8")
    assert cli.main(["--search", str(f)]) == cli.EXIT_UNSUPPORTED
    assert "one-way" in capsys.readouterr().err


def test_les_deux_codes_sont_distincts():
    """Les confondre ferait mentir l'interface."""
    assert cli.EXIT_INVALID != cli.EXIT_UNSUPPORTED


def test_une_fenetre_passee_est_annoncee(tmp_path, capsys):
    """Google ne rend rien pour des dates passées : le run serait perdu en
    silence."""
    contrat = json.loads(open(EXEMPLE, encoding="utf-8").read())
    contrat["departure_from"] = "2020-01-01"
    contrat["departure_to"] = "2020-02-01"
    f = tmp_path / "passe.json"
    f.write_text(json.dumps(contrat), encoding="utf-8")
    cli.build_request(["--search", str(f)])
    assert "search:window:past" in capsys.readouterr().out


def test_un_volume_de_candidats_excessif_est_annonce(monkeypatch, capsys):
    """Des dizaines de milliers de candidats, c'est des semaines de
    scraping. Le programme doit le dire AVANT de commencer."""
    import config
    monkeypatch.setattr(config, "MAX_CANDIDATES_WARN", 1)
    cli.build_request(["--search", EXEMPLE])
    assert "search:candidates:large" in capsys.readouterr().out


def test_un_volume_normal_ne_dit_rien(monkeypatch, capsys):
    import config
    monkeypatch.setattr(config, "MAX_CANDIDATES_WARN", 10 ** 9)
    cli.build_request(["--search", EXEMPLE])
    assert "search:candidates:large" not in capsys.readouterr().out
```

- [ ] **Step 2 : lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_cli.py -q`
Expected: FAIL avec `ModuleNotFoundError: No module named 'cli'`

- [ ] **Step 3 : implémenter**

Créer `cli.py` :

```python
"""L'adaptateur de ligne de commande vers `SearchRequest`.

Deux chemins d'entrée — un fichier de contrat et des drapeaux de surcharge —
mais UN seul chemin de validation : la fusion se fait sur des dictionnaires,
et `SearchRequest.from_dict` valide une fois.

Les tronçons ne sont pas exprimables en drapeaux : une structure imbriquée de
longueur variable n'a pas de syntaxe de ligne de commande lisible, et toutes
celles qu'on inventerait seraient pires que le JSON. `--search` est donc
obligatoire, et les drapeaux ne servent qu'à varier une recherche existante
sans éditer son fichier.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date

import config
from search_request import SearchRequest, SearchRequestError

#: Convention d'`argparse` pour une erreur d'usage.
EXIT_INVALID = 2
#: Requête bien formée que le moteur ne sait pas encore servir. DISTINCT de
#: `EXIT_INVALID`, et la distinction est pour le worker : une requête invalide
#: doit repartir vers l'utilisateur, une requête non servie redeviendra
#: servable après une livraison, sans qu'il ait rien à corriger.
EXIT_UNSUPPORTED = 3

_fenetre_passee_annoncee = False
_volume_annonce = False


class UnsupportedSearch(Exception):
    """Une requête valide que le moteur ne sait pas encore servir."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(
            f"{reason} — le contrat l'exprime, le moteur ne le sert pas "
            f"encore. Rien à corriger de votre côté.")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="main.py",
        description="Recherche de vols. Les critères viennent d'un contrat "
                    "JSON ; les drapeaux surchargent ses champs globaux.")
    p.add_argument("--search", required=True, metavar="FICHIER",
                   help="contrat search/v1 (voir data/exemples/)")
    p.add_argument("--departure-from", metavar="YYYY-MM-DD")
    p.add_argument("--departure-to", metavar="YYYY-MM-DD")
    p.add_argument("--max-duration-hours", type=int)
    p.add_argument("--min-price", type=int)
    p.add_argument("--max-price", type=int)
    p.add_argument("--baggage", choices=("cabin", "checked"))
    return p


#: Drapeau → clé du contrat. Les tronçons n'y figurent pas, par conception.
_SURCHARGES = {
    "departure_from": "departure_from",
    "departure_to": "departure_to",
    "max_duration_hours": "max_duration_hours",
    "min_price": "min_price",
    "max_price": "max_price",
    "baggage": "baggage",
}


def build_request(argv: list[str]) -> SearchRequest:
    """Le contrat fusionné et validé, ou une exception.

    `--search` manquant sort par `SystemExit(2)`, via `argparse` : c'est une
    erreur d'usage et non une requête invalide, et le code est le même.
    """
    args = _parser().parse_args(argv)

    chemin = args.search
    try:
        brut = json.loads(open(chemin, encoding="utf-8").read())
    except OSError as e:
        raise SearchRequestError([f"{chemin} : illisible ({e.strerror})"])
    except json.JSONDecodeError as e:
        raise SearchRequestError(
            [f"{chemin} : JSON mal formé ligne {e.lineno} ({e.msg})"])

    if isinstance(brut, dict):
        for attribut, cle in _SURCHARGES.items():
            valeur = getattr(args, attribut)
            if valeur is not None:
                brut[cle] = valeur

    request = SearchRequest.from_dict(brut)

    raison = request.unsupported_reason()
    if raison is not None:
        raise UnsupportedSearch(raison)

    _warn_window_past(request)
    _warn_volume(request)
    return request


def _warn_window_past(request: SearchRequest) -> None:
    """Annonce une fenêtre entièrement derrière nous.

    Google ne rend rien pour des dates passées : le run tournerait des heures
    pour zéro offre, sans que rien ne dise pourquoi. Un avertissement et non
    un refus — rejouer une recherche passée pour comparer est légitime.
    """
    global _fenetre_passee_annoncee
    if _fenetre_passee_annoncee or not request.window_is_past(date.today()):
        return
    _fenetre_passee_annoncee = True
    print(f"⚠️  search:window:past — la fenêtre de départ s'arrête le "
          f"{request.departure_to.isoformat()}, déjà passée. Google ne rend "
          f"rien pour des dates passées : attends-toi à zéro offre "
          f"(avertissement unique par process).")


def _warn_volume(request: SearchRequest) -> None:
    """Annonce un volume de candidats qui coûtera des heures.

    Lu PAR ATTRIBUT (`config.MAX_CANDIDATES_WARN`) et non figé par
    `from config import …` : un `from` au sommet du module figerait le nom à
    l'import et rendrait tout `monkeypatch.setattr` inopérant — même
    distinction que pour les constantes du panneau de réservation.
    """
    global _volume_annonce
    n = len(request.candidates())
    if _volume_annonce or n <= config.MAX_CANDIDATES_WARN:
        return
    _volume_annonce = True
    print(f"ℹ️  search:candidates:large — {n} combinaisons à explorer, "
          f"au-delà du seuil de {config.MAX_CANDIDATES_WARN}. Le run durera "
          f"d'autant plus longtemps ; resserre la fenêtre, les séjours ou "
          f"les aéroports pour aller plus vite (information unique par "
          f"process).")


def main(argv: list[str]) -> int:
    """Construit la requête et rend un code de sortie. Ne lance rien."""
    try:
        build_request(argv)
    except SearchRequestError as e:
        print(str(e), file=sys.stderr)
        return EXIT_INVALID
    except UnsupportedSearch as e:
        print(str(e), file=sys.stderr)
        return EXIT_UNSUPPORTED
    return 0
```

Ajouter à `config.py`, dans la section de déploiement :

```python
# Au-delà de ce nombre de combinaisons, le run durera des heures et on le
# dit avant de commencer. Un seuil, pas une limite : une recherche large
# reste légitime, elle doit juste être annoncée.
MAX_CANDIDATES_WARN = 5000
```

Dans `main.py`, remplacer le bloc `if __name__ == "__main__":` par une
construction de la requête **qui n'est pas encore transmise** :

```python
if __name__ == "__main__":
    import cli
    from search_request import SearchRequestError

    # Étape 2 du plan : la requête est construite et validée, mais pas encore
    # transmise aux phases, qui lisent toujours les globales. C'est la SEULE
    # étape où deux sources de vérité coexistent, et c'est délibéré — c'est
    # ce qui permet aux étapes suivantes d'être chacune vérifiable sur un
    # programme qui tourne.
    modes = {
        "--from-csv": main_from_csv,
        "--self-transfer-only": main_self_transfer_only,
        "--google-only": main_google_only,
        "--legacy": main_legacy,
        "--calendar-only": main_calendar_only,
        "--clear-cache": main_clear_cache,
        "--force-prefilter": main_force_prefilter,
        "--cache-stats": main_cache_stats,
        "--discover-hubs": main_discover_hubs,
        "--force-hubs": main_force_hubs,
    }
    argv = sys.argv[1:]
    sans_reseau = {"--clear-cache", "--cache-stats", "-h", "--help"}
    if argv and argv[0] in sans_reseau:
        if argv[0] in ("-h", "--help"):
            print_usage()
        else:
            modes[argv[0]]()
        sys.exit(0)

    try:
        request = cli.build_request(
            [a for a in argv if a not in modes])
    except SearchRequestError as e:
        print(str(e), file=sys.stderr)
        sys.exit(cli.EXIT_INVALID)
    except cli.UnsupportedSearch as e:
        print(str(e), file=sys.stderr)
        sys.exit(cli.EXIT_UNSUPPORTED)

    mode = next((a for a in argv if a in modes), None)
    (modes[mode] if mode else main)()
    sys.exit(0)
```

- [ ] **Step 4 : lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_cli.py tests/test_search_request.py -q`
Expected: PASS, 60 tests

- [ ] **Step 5 : vérifier à la main que le programme refuse un lancement nu**

```bash
uv run python main.py; echo "code=$?"
```
Expected: message `--search` requis, `code=2`

```bash
uv run python main.py --search data/exemples/aller-retour.json --max-price 1
echo "code=$?"
```
Expected: `max_price : 1 doit être strictement supérieur à min_price (200)`,
`code=2`

- [ ] **Step 6 : prouver les tests par mutation**

| mutation | échec attendu |
|---|---|
| `EXIT_UNSUPPORTED = 2` | `test_les_deux_codes_sont_distincts` et `test_main_rend_trois...` |
| `required=True` → `required=False` sur `--search` | `test_search_absent_est_une_erreur_d_usage` |
| `if valeur is not None` → `if valeur` | `test_un_drapeau_global_surcharge_le_fichier` avec `--min-price 0` |
| retrait de l'appel à `_warn_window_past` | `test_une_fenetre_passee_est_annoncee` |
| `n <= config.MAX_CANDIDATES_WARN` → `n <= 10 ** 9` | `test_un_volume_de_candidats_excessif...` |
| `import config` + `config.MAX_CANDIDATES_WARN` → `from config import MAX_CANDIDATES_WARN` | `test_un_volume_de_candidats_excessif...` (le monkeypatch devient inopérant) |

- [ ] **Step 7 : commit**

```bash
git add cli.py tests/test_cli.py main.py config.py
git commit -m "feat(cli): contrat en entrée, codes de sortie distincts

--search est OBLIGATOIRE et les tronçons ne sont pas exprimables en
drapeaux : une structure imbriquée de longueur variable n'a pas de syntaxe
de ligne de commande lisible, et toutes celles qu'on inventerait seraient
pires que le JSON. Les drapeaux ne surchargent que les champs globaux.

Deux chemins d'entrée, UN seul chemin de validation : la fusion se fait
sur des dictionnaires et from_dict valide une fois.

Code 2 pour une requête invalide, 3 pour une requête valide que le moteur
ne sert pas encore. La distinction est pour le worker du sous-projet 4 :
une requête invalide repart vers l'utilisateur, une requête non servie
redeviendra servable après une livraison sans qu'il touche à rien.

Deux avertissements uniques par process, parce qu'aucune de ces deux
situations ne doit coûter des heures en silence : search:window:past (une
fenêtre déjà passée, dont Google ne rendra rien) et
search:candidates:large (au-delà de MAX_CANDIDATES_WARN combinaisons).
MAX_CANDIDATES_WARN est lu PAR ATTRIBUT, jamais figé par un from-import,
sans quoi le monkeypatch des tests serait inopérant.

main.py construit désormais la requête sans encore la transmettre : c'est
la seule étape du plan où deux sources de vérité coexistent, et c'est ce
qui rend les suivantes vérifiables sur un programme qui tourne.

Six mutations, six échecs."
```

---

## Task 6 : suppression du coût d'acheminement et de `prix_total`

**Files:**
- Modify: `config.py`, `utils.py:149-154`, `utils.py:231-260`, `models.py`,
  `scrapers/fast_flights_scraper.py:214-273`,
  `scrapers/self_transfer_builder.py:217-338`,
  `scrapers/booking_enrichment.py:249-258`, `reporting.py`
- Test: `tests/test_offer_persistence.py`, `tests/test_reporting.py`,
  `tests/test_booking_wiring.py`, `tests/test_booking_enrichment.py`,
  `tests/test_booking_enrichment_async.py`

**Interfaces:**
- Consumes: rien des tâches précédentes.
- Produces: `utils.calculate_score(prix, duree_min, escales, *,
  self_transfer=False, baggage_penalty=0.0) -> float` ; `FlightOffer` sans
  `transport_cost`, `arrival_transport_cost` ni `prix_total`.

- [ ] **Step 1 : écrire les tests qui échouent**

Dans `tests/test_offer_persistence.py` :

```python
def test_un_csv_portant_les_colonnes_supprimees_se_charge_encore(tmp_path):
    """Tous les CSV de `data/` portent transport_cost, arrival_transport_cost
    et prix_total, et `--from-csv` est un vrai flux de travail.

    `load_flights_from_csv` fait `FlightOffer(**row)`, donc il passe TOUTES
    les colonnes en arguments nommés : sans filtrage, une colonne supprimée
    lève `TypeError: unexpected keyword argument`. Les colonnes inconnues
    sont ignorées EN SILENCE, contrairement au contrat JSON où elles sont
    une erreur — un CSV est une archive d'un format passé, dont les colonnes
    périmées sont attendues ; un contrat est une requête présente, dont une
    clé inconnue signale un malentendu.
    """
    import csv

    from models import load_flights_from_csv

    f = tmp_path / "ancien.csv"
    with open(f, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[
            "source", "depart_date", "depart_jour", "retour_date",
            "retour_jour", "nuits", "from_airport", "to_airport",
            "prix_billet", "transport_cost", "arrival_transport_cost",
            "prix_total", "prix_str", "compagnies", "escale", "duree_min",
            "duree_fmt", "nb_escales", "is_best", "self_transfer", "score",
        ])
        w.writeheader()
        w.writerow({
            "source": "google", "depart_date": "2027-04-28",
            "depart_jour": "mer", "retour_date": "2027-05-19",
            "retour_jour": "mer", "nuits": "21", "from_airport": "CDG",
            "to_airport": "LIM", "prix_billet": "676.0",
            "transport_cost": "155", "arrival_transport_cost": "0",
            "prix_total": "831.0", "prix_str": "€676",
            "compagnies": "Plus Ultra", "escale": "Nonstop",
            "duree_min": "900", "duree_fmt": "15 hr", "nb_escales": "0",
            "is_best": "False", "self_transfer": "False", "score": "676.0",
        })
    (offre,) = load_flights_from_csv(str(f))
    assert offre.prix_billet == 676.0
    assert not hasattr(offre, "transport_cost")
    assert not hasattr(offre, "prix_total")
```

Dans `tests/test_booking_wiring.py` :

```python
def test_le_score_ne_depend_plus_de_l_aeroport():
    """`dep_airport` et `arrival_airport` ne servaient QU'aux deux
    recherches de coût d'acheminement. Les retirer rend les deux arguments
    morts, et la fonction devient un pur coût généralisé du vol."""
    import inspect

    from utils import calculate_score

    params = inspect.signature(calculate_score).parameters
    assert "dep_airport" not in params
    assert "arrival_airport" not in params
    assert calculate_score(500.0, 600, 0) == calculate_score(500.0, 600, 0)


def test_les_arguments_restants_sont_en_mots_cles_obligatoires():
    """Pour qu'aucun appel existant ne continue de tourner en silence avec
    un argument positionnel décalé."""
    import inspect

    from utils import calculate_score

    params = inspect.signature(calculate_score).parameters
    for nom in ("self_transfer", "baggage_penalty"):
        assert params[nom].kind is inspect.Parameter.KEYWORD_ONLY, nom
```

- [ ] **Step 2 : lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_offer_persistence.py tests/test_booking_wiring.py -q`
Expected: FAIL — `TypeError: unexpected keyword argument 'transport_cost'`, et
`assert 'dep_airport' not in params`

- [ ] **Step 3 : supprimer, de bas en haut**

**`config.py`** — retirer `DEPARTURE_AIRPORTS_COST` et
`ARRIVAL_AIRPORTS_TRANSPORT_COST` (lignes 24-39), commentaires compris.

**`utils.py`** — retirer `get_transport_cost` et
`get_arrival_transport_cost` (149-154) ; retirer les deux noms de
l'`from config import` de tête ; et réécrire `calculate_score` :

```python
def calculate_score(
    prix: float, duree_min: int, escales: int, *,
    self_transfer: bool = False, baggage_penalty: float = 0.0,
) -> float:
    """Coût généralisé d'un VOL, tout en euros.

    `prix` reçoit le prix RÉSERVABLE dès qu'un panneau a été lu, sinon le
    prix affiché par Google. `baggage_penalty` est déjà sommée sur les
    directions de l'offre par `compute_baggage_penalty`.

    Ne dépend PLUS de l'aéroport : `dep_airport` et `arrival_airport` ne
    servaient qu'aux deux recherches de coût d'acheminement, supprimées
    parce qu'en choisissant ses aéroports de départ l'utilisateur déclare
    déjà qu'ils sont à sa portée. Les deux arguments étaient donc morts.

    Les paramètres restants sont en mots-clés OBLIGATOIRES : un appel
    antérieur qui passait `dep_airport` en quatrième position positionnelle
    doit échouer bruyamment, pas glisser sa valeur dans `self_transfer`.
    """
    if prix == float("inf"):
        return float("inf")

    duree_h = duree_min / 60
    duree_penalty = max(
        0, (duree_h - DURATION_REFERENCE_HOURS) * COST_PER_HOUR_OVER_REF)
    escale_penalty = max(0, escales - 1) * COST_PER_EXTRA_STOP
    self_transfer_pen = SELF_TRANSFER_PENALTY if self_transfer else 0

    return (prix + duree_penalty + escale_penalty + self_transfer_pen
            + baggage_penalty)
```

**`models.py`** — retirer les champs `transport_cost`,
`arrival_transport_cost`, `prix_total` ; retirer leurs trois transtypages de
`load_flights_from_csv` ; et filtrer les colonnes inconnues :

```python
def load_flights_from_csv(filepath: str) -> list[FlightOffer]:
    if not os.path.exists(filepath):
        return []

    # Les colonnes inconnues sont IGNORÉES, contrairement au contrat JSON où
    # elles sont une erreur. Un CSV est une archive d'un format passé, dont
    # les colonnes périmées sont attendues ; un contrat est une requête
    # présente, dont une clé inconnue signale un malentendu. Sans ce filtre,
    # `FlightOffer(**row)` lève sur tout CSV écrit avant une suppression de
    # champ — et tous ceux de `data/` portent les trois champs retirés.
    connus = {f.name for f in fields(FlightOffer)}

    flights = []
    with open(filepath, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for brut in reader:
            row = {k: v for k, v in brut.items() if k in connus}
            row["nuits"] = int(row["nuits"])
            row["prix_billet"] = float(row["prix_billet"])
            row["prix_reservable"] = float(row.get("prix_reservable") or 0.0)
            row["baggage_penalty"] = float(row.get("baggage_penalty") or 0.0)
            row["duree_min"] = int(row["duree_min"])
            row["nb_escales"] = int(row["nb_escales"])
            row["is_best"] = row["is_best"] == "True"
            row["self_transfer"] = row["self_transfer"] == "True"
            row["score"] = float(row["score"])
            flights.append(FlightOffer(**row))

    return flights
```

Ajouter `fields` à l'import : `from dataclasses import dataclass, asdict, fields`.

**`scrapers/fast_flights_scraper.py`** — dans `flight_to_offer`, retirer les
paramètres et le calcul de coût, et retirer `prix_total=` de la construction.
L'appel à `calculate_score` perd ses deux arguments d'aéroport et passe les
deux restants en mots-clés.

**`scrapers/self_transfer_builder.py`** — dans `build_offer_from_legs`,
retirer `transport_cost` / `arrival_cost`, la ligne `prix_total = …` (262) et
`prix_total=` (314). Même traitement de `calculate_score`.

**`scrapers/booking_enrichment.py`** — retirer `prix_total=bookable + …`
(257) et le commentaire des lignes 249-256 qui l'explique.

**`reporting.py`** — remplacer les 22 lectures de `f.prix_total` par
`f.prix_billet`, et retirer les colonnes de coût d'acheminement des tableaux.

- [ ] **Step 4 : lancer la suite complète**

```bash
find . -name __pycache__ -type d -not -path './.venv/*' -exec rm -rf {} +
uv run pytest -q
```
Expected: PASS. Corriger les tests dont les montages construisent un
`FlightOffer` avec les champs retirés, en les retirant de leurs montages.

- [ ] **Step 5 : prouver les tests par mutation**

| mutation | échec attendu |
|---|---|
| retrait du filtre `{k: v for k, v in brut.items() if k in connus}` | `test_un_csv_portant_les_colonnes_supprimees...` |
| remettre `dep_airport` dans la signature | `test_le_score_ne_depend_plus_de_l_aeroport` |
| retirer le `*` de la signature | `test_les_arguments_restants_sont_en_mots_cles...` |

- [ ] **Step 6 : commit**

```bash
git add -A
git commit -m "refactor(score): supprimer le coût d'acheminement et prix_total

En choisissant ses aéroports de départ, l'utilisateur déclare déjà qu'ils
sont à sa portée : DEPARTURE_AIRPORTS_COST et
ARRIVAL_AIRPORTS_TRANSPORT_COST disparaissent, avec leurs deux helpers et
les deux champs de FlightOffer.

CONSÉQUENCE À ASSUMER : le coût entrait dans calculate_score, donc les
offres sont RÉELLEMENT reclassées. BVA (110 €) et CRL (280 €), séparés de
170 € dans le score, sont désormais à égalité. Les classements enregistrés
avant et après ne sont pas comparables, et aucun test ne rattrape ça —
c'est le changement voulu.

calculate_score perd deux arguments : dep_airport et arrival_airport ne
servaient QU'aux deux recherches de coût, donc ils étaient morts. La
signature passe de sept paramètres à cinq et la fonction cesse de dépendre
de l'aéroport — une suppression de fonctionnalité qui SIMPLIFIE une
signature. Les deux restants passent en mots-clés obligatoires pour qu'un
appel antérieur ne glisse pas silencieusement un aéroport dans
self_transfer.

prix_total valait exactement prix_billet une fois les deux termes retirés,
et 22 de ses 24 lectures étaient dans reporting.py.

load_flights_from_csv filtre les colonnes inconnues : il fait
FlightOffer(**row), donc il passait TOUTES les colonnes en arguments
nommés, et tous les CSV de data/ portent les trois champs supprimés.
Ignorées en silence ici, refusées dans le contrat JSON — un CSV est une
archive d'un format passé, un contrat une requête présente.

Trois mutations, trois échecs."
```

---

## Task 7 : l'adaptateur `TripCandidate` → 5-uplet

**Files:**
- Create: `trip_adapter.py`
- Create: `tests/test_trip_adapter.py`
- Modify: `utils.py` (retrait de `generate_combinations`)
- Modify: `scrapers/fast_flights_scraper.py`, `scrapers/self_transfer_builder.py`

**Interfaces:**
- Consumes: `TripCandidate` (Task 3), `SearchRequest.candidates()`.
- Produces: `trip_adapter.to_legacy_combo(candidate: TripCandidate) ->
  tuple[date, date, int, str, str]`,
  `trip_adapter.to_legacy_combos(candidates) -> list[tuple]`.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
"""L'adaptateur vers le 5-uplet que les scrapers attendent encore."""

from datetime import date

import pytest

from search_request import TripCandidate
from trip_adapter import to_legacy_combo, to_legacy_combos

ALLER_RETOUR = TripCandidate(legs=(
    (date(2027, 4, 28), "CDG", "LIM"),
    (date(2027, 5, 19), "LIM", "CDG"),
))


def test_un_candidat_a_deux_troncons_donne_le_cinq_uplet():
    assert to_legacy_combo(ALLER_RETOUR) == (
        date(2027, 4, 28), date(2027, 5, 19), 21, "CDG", "LIM")


def test_la_duree_est_calculee_et_non_portee():
    """Le 5-uplet porte la durée, `TripCandidate` non : elle se déduit des
    dates, et la porter en double serait deux sources de vérité."""
    court = TripCandidate(legs=(
        (date(2027, 4, 28), "CDG", "LIM"),
        (date(2027, 4, 29), "LIM", "CDG"),
    ))
    assert to_legacy_combo(court)[2] == 1


def test_un_aller_simple_leve_plutot_que_de_tronquer():
    """Un 5-uplet tronqué serait accepté par les scrapers et produirait des
    résultats faux en silence. Mieux vaut lever."""
    simple = TripCandidate(legs=((date(2027, 4, 28), "CDG", "LIM"),))
    with pytest.raises(ValueError) as exc:
        to_legacy_combo(simple)
    assert "1 tronçon" in str(exc.value)


def test_un_multi_destinations_leve_plutot_que_de_tronquer():
    multi = TripCandidate(legs=(
        (date(2027, 4, 28), "CDG", "YUL"),
        (date(2027, 5, 1), "YUL", "LIM"),
        (date(2027, 5, 21), "LIM", "CDG"),
    ))
    with pytest.raises(ValueError) as exc:
        to_legacy_combo(multi)
    assert "3 tronçon" in str(exc.value)


def test_la_conversion_en_lot_preserve_l_ordre():
    autre = TripCandidate(legs=(
        (date(2027, 4, 29), "ORY", "CUZ"),
        (date(2027, 5, 20), "CUZ", "ORY"),
    ))
    combos = to_legacy_combos([ALLER_RETOUR, autre])
    assert [c[3] for c in combos] == ["CDG", "ORY"]
```

- [ ] **Step 2 : lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_trip_adapter.py -q`
Expected: FAIL avec `ModuleNotFoundError: No module named 'trip_adapter'`

- [ ] **Step 3 : implémenter**

Créer `trip_adapter.py` :

```python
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
```

**`utils.py`** — supprimer `generate_combinations` (263-276) et les six noms
qu'elle seule utilisait de l'`from config import` de tête (`START_DATE`,
`END_DATE`, `TRIP_DURATIONS`, `ALLOWED_DEPARTURE_WEEKDAYS`,
`ALLOWED_RETURN_WEEKDAYS`, et les deux listes d'aéroports si plus rien ne les
lit dans ce fichier).

**`scrapers/fast_flights_scraper.py`** — `run_google_flights_scraper` prend
`request` en premier paramètre et, sans `combos_override`, appelle
`to_legacy_combos(request.candidates())` au lieu de `generate_combinations()`.

**`scrapers/self_transfer_builder.py`** — `_target_combos` fait de même.

- [ ] **Step 4 : lancer la suite complète**

```bash
find . -name __pycache__ -type d -not -path './.venv/*' -exec rm -rf {} +
uv run pytest -q
```
Expected: PASS

- [ ] **Step 5 : vérifier la non-régression du modèle à la main**

```bash
uv run python -c "
from datetime import date
from search_request import SearchRequest
from trip_adapter import to_legacy_combos
r = SearchRequest.from_json_file('data/exemples/aller-retour.json')
combos = to_legacy_combos(r.candidates())
print(f'{len(combos)} combinaisons, première : {combos[0]}')
"
```
Expected: un nombre non nul, et un 5-uplet de la forme
`(datetime.date(2027, 4, 28), datetime.date(...), 21, 'CDG', 'LIM')`

- [ ] **Step 6 : prouver les tests par mutation**

| mutation | échec attendu |
|---|---|
| `len(candidate.legs) != 2` → `pass` | les deux tests de levée |
| `(retour - aller).days` → `.days + 1` | `test_la_duree_est_calculee_et_non_portee` |
| `(aller, retour, …, dep, arrival)` → `arrival, dep` inversés | `test_un_candidat_a_deux_troncons...` |

- [ ] **Step 7 : commit**

```bash
git add trip_adapter.py tests/test_trip_adapter.py utils.py scrapers/
git commit -m "refactor(recherche): les candidats alimentent les scrapers

to_legacy_combo convertit un TripCandidate à deux tronçons vers le
5-uplet (aller, retour, durée, dep, arrival), et generate_combinations —
qui lisait six globales — disparaît.

L'adaptateur LÈVE sur toute autre arité. Un 5-uplet tronqué serait accepté
sans broncher par les scrapers et produirait des résultats faux en
silence : exactement la dégradation muette que ce projet s'interdit.

trip_adapter.py est TRANSITOIRE et doit disparaître au sous-projet 2,
quand les scrapers recevront des TripCandidate. Il existe pour que ce
sous-projet reste tractable : généraliser les scrapers maintenant
doublerait son périmètre, et le ferait sans qu'aucun deuxième cas réel ne
guide la généralisation.

Trois mutations, trois échecs."
```

---

## Task 8 : propagation dans `utils`, `prefilter` et `hub_discovery`

**Files:**
- Modify: `utils.py:203-228`, `prefilter.py:318`, `prefilter.py:428`,
  `scrapers/hub_discovery.py:476`, `scrapers/hub_discovery.py:618`,
  `main.py`
- Test: `tests/test_hub_discovery.py`, `tests/test_baggage_penalty.py`

**Interfaces:**
- Consumes: `SearchRequest` (Task 1).
- Produces: `utils.min_layover_minutes(baggage: str) -> int` ;
  `prefilter.prefilter_routes_async(request, *, force_refresh=False)` ;
  `prefilter.prefilter_routes(request, *, force_refresh=False)` ;
  `hub_discovery.discover_hubs(request, *, force_refresh=False)` ;
  `hub_discovery.discover_hubs_async(request, *, force_refresh=False)`.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_min_layover_depend_du_bagage_passe_et_non_d_une_globale():
    """Une FEUILLE reçoit la valeur qu'elle utilise, pas l'objet entier :
    elle reste testable sans construire une requête complète, et sa
    signature dit ce dont elle dépend."""
    from utils import min_layover_minutes

    assert min_layover_minutes("checked") > min_layover_minutes("cabin")


def test_un_bagage_inconnu_leve_dans_min_layover():
    from utils import min_layover_minutes

    with pytest.raises(ValueError) as exc:
        min_layover_minutes("soute")
    assert "soute" in str(exc.value)


def test_la_decouverte_de_hubs_lit_la_requete_et_non_config():
    """`discover_hubs` prend l'objet entier : il lit les destinations du
    premier tronçon ET la fenêtre de dates, dont il tire sa date témoin."""
    import inspect

    from scrapers.hub_discovery import discover_hubs

    params = list(inspect.signature(discover_hubs).parameters)
    assert params[0] == "request"
    assert "arrival_airports" not in params
```

- [ ] **Step 2 : lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_baggage_penalty.py tests/test_hub_discovery.py -q`
Expected: FAIL — `min_layover_minutes() takes 0 positional arguments`, et
`params[0] == 'arrival_airports'`

- [ ] **Step 3 : implémenter**

**`utils.py`** :

```python
def min_layover_minutes(baggage: str) -> int:
    """Le temps au sol minimal d'un self-transfer, en minutes.

    Deux planchers parce que le temps au sol ne contient pas les mêmes
    opérations selon ce qu'on emporte : avec une soute il faut le tapis, le
    dépôt, et le couperet d'enregistrement du second billet à T−60.

    Reçoit `baggage` et non l'objet entier : c'est une FEUILLE, elle doit
    rester testable sans construire une requête complète, et sa signature
    doit dire ce dont elle dépend.
    """
    from config import MIN_LAYOVER_HOURS_CABIN, MIN_LAYOVER_HOURS_CHECKED

    planchers = {
        "cabin": MIN_LAYOVER_HOURS_CABIN,
        "checked": MIN_LAYOVER_HOURS_CHECKED,
    }
    if baggage not in planchers:
        raise ValueError(
            f"bagage inconnu : {baggage!r} (attendu l'un de "
            f"{sorted(planchers)})")
    return int(planchers[baggage] * 60)
```

**`prefilter.py`** — `prefilter_routes_async(request, *, force_refresh=False)`
et son enveloppe synchrone. Les routes à tester se construisent depuis
`request.legs[0].origins` et `request.legs[0].destinations`, et les dates
témoins depuis `request.departure_from` / `departure_to` au lieu de
`START_DATE` / `END_DATE`. Retirer les cinq noms correspondants de
l'`from config import` de tête.

**`scrapers/hub_discovery.py`** — `discover_hubs(request, *,
force_refresh=False)` et `discover_hubs_async` de même. La date témoin leg-1
reste le milieu de la fenêtre, désormais lu depuis `request`. Les passerelles
candidates viennent de `request.legs[0].origins`.

**`main.py`** — `resolve_hubs(request)` passe l'objet, et
`_run_phase1_then_phase2(request)` le transmet à `prefilter_routes_async`.

- [ ] **Step 4 : lancer la suite complète**

```bash
find . -name __pycache__ -type d -not -path './.venv/*' -exec rm -rf {} +
uv run pytest -q
```
Expected: PASS, après migration des montages de `tests/test_hub_discovery.py`
qui patchaient `config.START_DATE` vers la construction d'un `SearchRequest`.

- [ ] **Step 5 : prouver les tests par mutation**

| mutation | échec attendu |
|---|---|
| `planchers[baggage]` → toujours `MIN_LAYOVER_HOURS_CABIN` | `test_min_layover_depend_du_bagage...` |
| retrait du `raise ValueError` | `test_un_bagage_inconnu_leve...` |
| `discover_hubs(request, …)` → `discover_hubs(arrival_airports, …)` | `test_la_decouverte_de_hubs_lit_la_requete...` |

- [ ] **Step 6 : commit**

```bash
git add -A
git commit -m "refactor(recherche): propager la requête dans utils, prefilter et hubs

Les ORCHESTRATEURS reçoivent SearchRequest ; les FEUILLES reçoivent les
valeurs qu'elles utilisent. min_layover_minutes prend donc `baggage` et
non l'objet : elle reste testable sans construire une requête complète, et
sa signature dit ce dont elle dépend.

discover_hubs prend l'objet entier parce qu'il lit deux choses — les
origines du premier tronçon pour ses passerelles, et la fenêtre de dates
dont il tire sa date témoin leg-1.

Les cinq globales correspondantes quittent config.py.

Trois mutations, trois échecs."
```

---

## Task 9 : propagation dans la phase calendaire

**Files:**
- Modify: `scrapers/calendar_picker_scraper.py:178`, `:626`, `:670`,
  `main.py:94-123`
- Test: `tests/test_calendar_filter.py`

**Interfaces:**
- Consumes: `SearchRequest`, ses prédicats (Tasks 1, 3).
- Produces: `filter_and_select_top_n(cells, request, *, top_n)`,
  `run_calendar_picker_scraper_async(valid_routes, request)`,
  `run_calendar_picker_scraper(valid_routes, request)`.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_le_filtre_calendaire_lit_la_requete_et_non_config():
    """Les critères viennent de l'objet, et la cellule est jugée par les
    prédicats partagés plutôt que par six comparaisons recopiées."""
    from datetime import date

    from scrapers.calendar_picker_scraper import (
        CalendarCell, filter_and_select_top_n,
    )
    from tests.test_search_request import requete_aller_retour

    requete = requete_aller_retour(
        departure_from=date(2027, 4, 28), departure_to=date(2027, 5, 21),
        min_price=200, max_price=800)
    cellules = [
        CalendarCell(date_aller=date(2027, 4, 28),
                     date_retour=date(2027, 5, 19),
                     dep="CDG", arrival="LIM", prix=676.0),
        CalendarCell(date_aller=date(2027, 4, 28),
                     date_retour=date(2027, 5, 19),
                     dep="CDG", arrival="LIM", prix=900.0),   # hors prix
    ]
    retenues = filter_and_select_top_n(cellules, requete, top_n=10)
    assert [c.prix for c in retenues] == [676.0]
```

- [ ] **Step 2 : lancer le test pour vérifier qu'il échoue**

Run: `uv run pytest tests/test_calendar_filter.py -q -k lit_la_requete`
Expected: FAIL avec `filter_and_select_top_n() takes 1 positional argument`

- [ ] **Step 3 : implémenter**

Les deux fonctions d'enveloppe prennent `request` et le transmettent, et
`main.py` construit la requête une fois puis la passe à
`_run_phase1_then_phase2`. Le seul point non mécanique est la conversion
d'une cellule en candidat : l'ordre des aéroports s'inverse au second
tronçon, et s'y tromper ferait passer le filtre sans rien casser
visiblement.

```python
def _cellule_en_candidat(cell: CalendarCell) -> TripCandidate:
    """Une cellule de la matrice est un candidat à deux tronçons.

    Les aéroports s'INVERSENT au retour : on repart de l'arrivée vers le
    départ. S'y tromper laisserait passer le filtre sans rien casser
    visiblement — d'où un helper nommé et testé plutôt qu'une expression
    en ligne.
    """
    return TripCandidate(legs=(
        (cell.date_aller, cell.dep, cell.arrival),
        (cell.date_retour, cell.arrival, cell.dep),
    ))


def filter_and_select_top_n(
    cells: list[CalendarCell], request: SearchRequest, *, top_n: int,
) -> list[CalendarCell]:
    retenues = [
        c for c in cells
        if request.accepts_price(c.prix)
        and request.accepts_candidate(_cellule_en_candidat(c))
    ]
    retenues.sort(key=lambda c: c.prix)
    return retenues[:top_n]
```

Importer `TripCandidate` et `SearchRequest` depuis `search_request` en tête du
module.

- [ ] **Step 4 : lancer la suite complète**

```bash
find . -name __pycache__ -type d -not -path './.venv/*' -exec rm -rf {} +
uv run pytest -q
```
Expected: PASS

- [ ] **Step 5 : prouver le test par mutation**

| mutation | échec attendu |
|---|---|
| `request.accepts_price(c.prix)` → `True` | `test_le_filtre_calendaire_lit_la_requete...` |

- [ ] **Step 6 : commit**

```bash
git add -A
git commit -m "refactor(calendrier): la phase 1 reçoit la requête

filter_and_select_top_n juge une cellule par les prédicats partagés de
SearchRequest au lieu de six comparaisons recopiées sur des globales. Les
critères cessent d'être dupliqués ; la FORME (une cellule de calendrier)
reste où elle est, parce qu'elle diffère réellement des autres.

Une mutation, un échec."
```

---

## Task 10 : propagation dans les deux scrapers

**Files:**
- Modify: `scrapers/fast_flights_scraper.py:274`, `:378`, `:458`,
  `scrapers/self_transfer_builder.py:110`, `:217`, `:340`, `:386`, `:430`
- Test: `tests/test_self_transfer_passes.py`, `tests/test_booking_wiring.py`

**Interfaces:**
- Consumes: `SearchRequest` et ses prédicats.
- Produces: `run_google_flights_scraper(request, *, combos_override=None)`,
  `run_self_transfer_builder(google_results, request, *, hubs)`.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_le_scraper_google_juge_par_les_predicats():
    import inspect

    from scrapers.fast_flights_scraper import run_google_flights_scraper

    params = list(inspect.signature(run_google_flights_scraper).parameters)
    assert params[0] == "request"


def test_le_constructeur_self_transfer_recoit_la_requete():
    import inspect

    from scrapers.self_transfer_builder import run_self_transfer_builder

    params = list(inspect.signature(run_self_transfer_builder).parameters)
    assert params[1] == "request"
```

- [ ] **Step 2 : lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_booking_wiring.py tests/test_self_transfer_passes.py -q`
Expected: FAIL avec `assert 'combos_override' == 'request'`

- [ ] **Step 3 : implémenter**

Les deux scrapers prennent `request` et remplacent leurs tests en ligne
`MIN_PRICE < p < MAX_PRICE` par `request.accepts_price(p)`, et
`duree > MAX_DURATION_HOURS * 60` par `not request.accepts_duration(duree)`.
`build_offer_from_legs` reçoit `request` pour le prédicat de prix.
`min_layover_minutes(request.baggage)` remplace l'appel sans argument.
`main.py` transmet la requête aux deux.

- [ ] **Step 4 : lancer la suite complète**

```bash
find . -name __pycache__ -type d -not -path './.venv/*' -exec rm -rf {} +
uv run pytest -q
```
Expected: PASS

- [ ] **Step 5 : prouver les tests par mutation**

| mutation | échec attendu |
|---|---|
| `run_google_flights_scraper(request, …)` → ordre inversé | `test_le_scraper_google_juge_par_les_predicats` |
| `request.accepts_price(p)` → `True` dans `self_transfer_builder` | les tests de bornes de `test_self_transfer_passes.py` |

- [ ] **Step 6 : commit**

```bash
git add -A
git commit -m "refactor(scrapers): les deux scrapers reçoivent la requête

Leurs tests en ligne MIN_PRICE < p < MAX_PRICE et MAX_DURATION_HOURS
deviennent des appels aux prédicats partagés. Deux des quatre sites de
filtrage dupliqués disparaissent.

min_layover_minutes reçoit request.baggage au lieu de lire une globale.

Deux mutations, deux échecs."
```

---

## Task 11 : `aggregator` et fin de la consolidation

**Files:**
- Modify: `aggregator.py:17`, `aggregator.py:74`, `main.py`
- Test: `tests/test_calendar_filter.py`, `tests/test_reporting.py`

**Interfaces:**
- Consumes: `SearchRequest` et ses prédicats.
- Produces: `aggregator.filter_offers(flights, request)` (remplace
  `filter_flights_by_config`), `aggregator.aggregate_and_rank(google,
  self_transfer, request)`.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_filter_offers_remplace_filter_flights_by_config():
    """Renommée parce qu'elle ne filtre plus « selon config »."""
    import aggregator

    assert hasattr(aggregator, "filter_offers")
    assert not hasattr(aggregator, "filter_flights_by_config")


def test_filter_offers_applique_les_predicats_de_la_requete():
    from models import FlightOffer
    from aggregator import filter_offers
    from tests.test_search_request import requete_aller_retour

    requete = requete_aller_retour(min_price=200, max_price=800)
    offres = [
        FlightOffer(source="google", depart_date="2027-04-28",
                    depart_jour="mer", retour_date="2027-05-19",
                    retour_jour="mer", nuits=21, from_airport="CDG",
                    to_airport="LIM", prix_billet=676.0, prix_str="€676",
                    compagnies="Plus Ultra", escale="Nonstop",
                    duree_min=900, duree_fmt="15 hr", nb_escales=0),
        FlightOffer(source="google", depart_date="2027-04-28",
                    depart_jour="mer", retour_date="2027-05-19",
                    retour_jour="mer", nuits=21, from_airport="CDG",
                    to_airport="LIM", prix_billet=900.0, prix_str="€900",
                    compagnies="Plus Ultra", escale="Nonstop",
                    duree_min=900, duree_fmt="15 hr", nb_escales=0),
    ]
    assert [o.prix_billet for o in filter_offers(offres, requete)] == [676.0]
```

- [ ] **Step 2 : lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_calendar_filter.py -q -k filter_offers`
Expected: FAIL avec `AttributeError: module 'aggregator' has no attribute 'filter_offers'`

- [ ] **Step 3 : implémenter**

Renommer `filter_flights_by_config` en `filter_offers(flights, request)` et
remplacer ses six lectures de globales par les prédicats.
`aggregate_and_rank(google, self_transfer, request)` transmet. Mettre à jour
les quatre sites d'appel dans `main.py`. Retirer de `config.py` les dernières
globales de recherche : `START_DATE`, `END_DATE`, `TRIP_DURATIONS`,
`ALLOWED_DEPARTURE_WEEKDAYS`, `ALLOWED_RETURN_WEEKDAYS`,
`DEPARTURE_AIRPORTS`, `ARRIVAL_AIRPORTS`, `MAX_DURATION_HOURS`, `MIN_PRICE`,
`MAX_PRICE`, `BAGGAGE_REQUIREMENT`.

- [ ] **Step 4 : vérifier qu'aucune globale de recherche ne subsiste**

```bash
grep -nE "START_DATE|END_DATE|TRIP_DURATIONS|ALLOWED_.*_WEEKDAYS|DEPARTURE_AIRPORTS|ARRIVAL_AIRPORTS|MAX_DURATION_HOURS|MIN_PRICE|MAX_PRICE|BAGGAGE_REQUIREMENT" config.py
```
Expected: aucune sortie

```bash
find . -name __pycache__ -type d -not -path './.venv/*' -exec rm -rf {} +
uv run pytest -q
```
Expected: PASS

- [ ] **Step 5 : prouver les tests par mutation**

| mutation | échec attendu |
|---|---|
| garder un alias `filter_flights_by_config = filter_offers` | `test_filter_offers_remplace...` |
| `request.accepts_price(...)` → `True` | `test_filter_offers_applique_les_predicats...` |

- [ ] **Step 6 : commit**

```bash
git add -A
git commit -m "refactor(aggregator): dernier site de filtrage consolidé

filter_flights_by_config devient filter_offers(flights, request) :
renommée parce qu'elle ne filtre plus « selon config ». Les quatre sites
qui appliquaient les mêmes critères sur des globales les demandent
désormais aux prédicats de la requête.

Les onze globales de recherche quittent config.py. Le double mode de
lecture disparaît PAR CONSTRUCTION : plus aucun paramètre de recherche
n'étant une globale, la question « figé ou tardif » ne se pose plus pour
eux.

Deux mutations, deux échecs."
```

---

## Task 12 : nettoyage et migration des tests restants

**Files:**
- Delete: `debug_failing_url.py`, `debug_headless_fetch.py`,
  `debug_self_transfer.py`, `debug_visual.py`
- Modify: `config.py`, `tests/test_booking_wiring.py`,
  `tests/test_self_transfer_passes.py`, `tests/test_booking_enrichment.py`,
  `tests/test_booking_enrichment_async.py`, `tests/test_baggage_penalty.py`,
  `tests/test_hub_discovery.py`, `tests/test_calendar_filter.py`

**Interfaces:**
- Consumes: tout ce qui précède.
- Produces: une fixture partagée `requete_aller_retour(**surcharges)`
  exportée depuis `tests/test_search_request.py`.

- [ ] **Step 1 : vérifier qu'aucun test ne patche encore `config`**

```bash
grep -rn "setattr(config" tests/ | grep -vE "MAX_CANDIDATES_WARN|USE_|THROTTLE|PARALLEL|BOOKING_PANEL|CALENDAR_|HUB_|CACHE"
```
Expected: aucune sortie. Chaque ligne restante doit porter sur un réglage de
**déploiement**, jamais sur un critère de recherche.

- [ ] **Step 2 : supprimer les quatre scripts de debug**

```bash
git rm debug_failing_url.py debug_headless_fetch.py debug_self_transfer.py debug_visual.py
```

- [ ] **Step 3 : ajouter le commentaire des poids de scoring dans `config.py`**

```python
# ─── Poids du score ───
# Ce sont de vraies PRÉFÉRENCES utilisateur — « combien vaut une heure de
# trajet pour toi » — laissées ici par YAGNI. Ce sont les premières
# candidates au contrat search/v* si l'interface propose un jour un curseur
# « privilégier le prix / la rapidité ». Écrit pour qu'on sache que leur
# présence ici est un choix et non un oubli.
COST_PER_HOUR_OVER_REF = 30
DURATION_REFERENCE_HOURS = 16
COST_PER_EXTRA_STOP = 100
SELF_TRANSFER_PENALTY = 80
```

- [ ] **Step 4 : lancer la suite complète**

```bash
find . -name __pycache__ -type d -not -path './.venv/*' -exec rm -rf {} +
uv run pytest -q
```
Expected: PASS

- [ ] **Step 5 : commit**

```bash
git add -A
git commit -m "chore: supprimer les scripts de debug et clore config.py

Les quatre debug_*.py lisaient les globales de config et auraient dû être
retouchés par ce chantier ; le registre garde une décision (F4) où l'un
d'eux a forcé une correction pendant un refactor précédent. Récupérables
dans git.

Les quatre poids de scoring gardent un commentaire disant qu'ils sont de
vraies préférences utilisateur, laissées en déploiement par YAGNI, et
qu'ils sont les premières candidates au contrat si l'interface propose un
curseur prix/rapidité. Écrit pour qu'on sache que c'est un choix et non un
oubli.

Aucun test ne patche plus un critère de recherche sur config : ils
déclarent leurs critères en construisant un SearchRequest."
```

---

## Task 13 : vérification d'intégration

**Files:** aucun. C'est une mesure, pas une modification.

- [ ] **Step 1 : archiver le classement actuel avant qu'il devienne incomparable**

```bash
cp data/final_ranking.csv data/final_ranking.avant-industrialisation.csv
```

Le coût d'acheminement entrait dans le score : les classements d'avant et
d'après ne sont pas comparables, et aucun test ne rattrape ça.

- [ ] **Step 2 : run complet réel**

```bash
export FLIGHT_SCRAPER_FIREFOX_PROFILE=$HOME/.config/flight-scraper/ff-profil
find . -name __pycache__ -type d -not -path './.venv/*' -exec rm -rf {} +
uv run python main.py --search data/exemples/aller-retour.json 2>&1 | tee /tmp/run-apres.log
echo "code=$?"
```
Expected: `code=0`, un classement final écrit, et les mêmes **offres** qu'avant
au coût d'acheminement près.

- [ ] **Step 3 : comparer sur les offres et non sur les scores**

```bash
uv run python -c "
import csv
def cles(p):
    with open(p, encoding='utf-8') as f:
        return {(r['from_airport'], r['to_airport'], r['depart_date'],
                 r['retour_date'], r['compagnies']) for r in csv.DictReader(f)}
avant = cles('data/final_ranking.avant-industrialisation.csv')
apres = cles('data/final_ranking.csv')
print(f'avant {len(avant)}, après {len(apres)}')
print(f'perdues : {len(avant - apres)}')
print(f'nouvelles : {len(apres - avant)}')
"
```
Expected: les ensembles se recouvrent largement. Les scores diffèrent **par
construction** — c'est pour ça que la comparaison porte sur l'identité des
offres.

- [ ] **Step 4 : vérifier les trois codes de sortie**

```bash
uv run python main.py; echo "nu → $?"
uv run python main.py --search /absent.json; echo "absent → $?"
uv run python -c "
import json
c = json.load(open('data/exemples/aller-retour.json'))
c['legs'] = [{k: v for k, v in c['legs'][0].items() if k != 'nights'}]
json.dump(c, open('/tmp/aller-simple.json', 'w'))
"
uv run python main.py --search /tmp/aller-simple.json; echo "aller simple → $?"
```
Expected: `nu → 2`, `absent → 2`, `aller simple → 3`

- [ ] **Step 5 : consigner au registre d'exécution**

Créer `docs/superpowers/2026-10-17-search-request-suivi.md` avec : le nombre
de combinaisons produites, le recouvrement des offres avant/après, les trois
codes de sortie vérifiés, et la mention explicite que le classement est
désormais incomparable avec l'historique.

- [ ] **Step 6 : commit**

```bash
git add docs/superpowers/2026-10-17-search-request-suivi.md
git commit -m "docs: registre du sous-projet 1, vérifié par un run réel

Le run complet passe avec le contrat en entrée, les trois codes de sortie
sont vérifiés (2 sur requête invalide, 3 sur aller simple, 0 sur
aller-retour), et le recouvrement des offres avant/après est mesuré.

La comparaison porte sur l'IDENTITÉ des offres et non sur les scores : le
coût d'acheminement entrait dans calculate_score, donc les scores
changent par construction et une comparaison sur eux ne prouverait rien."
```
