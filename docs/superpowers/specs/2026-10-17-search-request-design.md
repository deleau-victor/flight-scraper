# Sous-projet 1 — Modèle de voyage, contrat et paramètres

Premier des cinq sous-projets du
[découpage de l'industrialisation](2026-10-11-industrialisation-decoupage.md),
dont ce document suppose le modèle de voyage et les arbitrages connus.

**Objet :** un run reçoit ses paramètres explicitement, validés, depuis un
contrat sérialisé conçu comme l'interface avec l'API .NET. Le modèle exprime
un voyage à N tronçons ; la V1 en implémente l'aller-retour. Les paramètres du
voyage de l'auteur quittent le code source, et le coût d'acheminement est
supprimé.

**Critères de réussite**

- `python main.py` sans argument échoue avec le code `2` en nommant
  `--search` comme requis ; un fichier incomplet échoue avec le code `2` en
  nommant **toutes** ses clés manquantes d'un coup.
- `python main.py --search aller-retour.json` relance le pipeline complet, à
  l'identique du comportement actuel au coût d'acheminement près.
- Un contrat à un seul tronçon, ou à trois, est **accepté par la validation**
  puis refusé par un message nommé et un code de sortie distinct.
- Aucune valeur de recherche ne subsiste dans `config.py`.

**Non-objectifs**, traités ailleurs : l'aller simple (sous-projet 2) ;
`run_search`, le résultat et le canal de progression structurés, le retrait du
classement de `stdout` (sous-projet 3) ; la base, le worker, la migration des
38 champs de `FlightOffer` vers l'anglais (sous-projet 4) ; le
multi-destinations (sous-projet 5). La découpe de `booking_panel.py`
n'appartient à aucun des cinq.

---

## 1. Le contrat `search/v1`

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

### Pourquoi ces noms

`origins` et `destinations` plutôt que `from` et `to` : **`from` est un
mot-clé Python**, donc une clé `from` ne pourrait pas être un nom de champ et
forcerait un renommage à la frontière — précisément l'endroit où les noms
divergent entre deux dépôts. Le pluriel dit en outre que ce sont des
ensembles, pas des valeurs.

La fenêtre est **plate** (`departure_from`, `departure_to`) et non imbriquée,
pour la même raison : un objet `{from, to}` ramènerait le mot-clé.

### Clés et règles

Toutes les clés sont **obligatoires**, `contract` comprise, et aucune n'a de
valeur par défaut. Une clé inconnue — au niveau racine comme au niveau d'un
tronçon — est une **erreur**, pas un avertissement : sur un contrat entre deux
dépôts, une clé que le lecteur ignore est presque toujours une clé que
l'écrivain croyait prise en compte.

| clé | type | règle |
|---|---|---|
| `contract` | chaîne | exactement `"search/v1"` |
| `departure_from`, `departure_to` | chaîne | ISO 8601 `YYYY-MM-DD` ; `departure_from ≤ departure_to` |
| `legs` | liste d'objets | au moins un élément |
| `legs[].origins`, `legs[].destinations` | liste de chaînes | non vide, trois lettres majuscules chacune |
| `legs[].weekdays` | liste de chaînes | non vide, valeurs dans `mon tue wed thu fri sat sun` |
| `legs[].nights` | liste d'entiers | **obligatoire sauf sur le dernier tronçon**, où la clé est interdite ; non vide, chaque valeur ≥ 0 |
| `max_duration_hours` | entier | ≥ 1, s'applique à **chaque vol** pris isolément |
| `min_price`, `max_price` | entiers | `0 ≤ min_price < max_price`, sur le **total du voyage** |
| `baggage` | chaîne | `"cabin"` ou `"checked"` |

**Continuité :** `legs[n].origins` doit être un **sous-ensemble** de
`legs[n-1].destinations`. On repart d'où l'on est arrivé, et le sous-ensemble
permet d'écrire « j'arrive à LIM, CUZ ou AQP, mais je ne reviens que de LIM ».

`nights` vaut 0 au minimum et non 1 : une escale de même journée est un voyage
légitime, et c'est au `max_duration_hours` de dire si le vol tient.

**Les jours sont des noms, et c'est une décision de correction.**
`date.weekday()` en Python compte lundi = 0 ; `System.DayOfWeek` en .NET compte
dimanche = 0. Un contrat transportant des entiers décalerait tous les jours
autorisés d'une case **en silence** : les deux côtés trouveraient leurs valeurs
parfaitement légales, aucune validation ne pourrait l'attraper, et le programme
rendrait des résultats pour les mauvais jours. La conversion nom → index Python
vit dans une seule table, `WEEKDAY_INDEX`, et un test la compare à
`date.weekday()` sur une semaine réelle.

---

## 2. Les objets

Nouveau module `search_request.py`. Il n'importe **rien du dépôt** : ni
`config`, ni `utils`, ni `models`. C'est ce qui garantit l'absence de cycle
quand `utils`, les scrapers et `aggregator` l'importeront.

```python
WEEKDAY_INDEX = {
    "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
}

CONTRACT = "search/v1"


@dataclass(frozen=True)
class LegSpec:
    """La SPÉCIFICATION d'un tronçon : des ensembles, pas un vol.

    Nommé `LegSpec` et non `Leg` pour ne pas se confondre avec `TfsLeg`, qui
    décrit un tronçon CONCRET et épinglé. Ici, chaque champ est un espace de
    recherche.

    `nights` est le séjour à la DESTINATION de ce tronçon, avant le suivant.
    Le dernier tronçon d'un voyage n'en a pas : `()`.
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
    un seul jeu de prédicats.
    """
    departure_from: date
    departure_to: date
    legs: tuple[LegSpec, ...]
    max_duration_hours: int
    min_price: int
    max_price: int
    baggage: str
```

Les séquences sont des `tuple` et non des `list` : `frozen=True` n'interdit pas
de muter une liste portée par un champ, donc une liste rendrait l'immuabilité
déclarative plutôt que réelle.

### Validation

`__post_init__` valide et **accumule toutes les fautes avant de lever**, dans
un `SearchRequestError` qui les nomme ensemble. Un service appelant doit
apprendre ses erreurs en un aller-retour, pas une par déploiement.

```
SearchRequestError: 3 paramètres invalides :
  - departure_to : 2027-03-01 est antérieure à departure_from (2027-04-28)
  - legs[0].weekdays : 'mercredi' inconnu (attendu : mon tue wed thu fri sat sun)
  - legs[1].origins : {'YUL'} absent des destinations du tronçon 0 ({'LIM','CUZ','AQP'})
```

Chaque message nomme **le champ (indexé quand il est dans un tronçon), la
valeur fautive, et les valeurs admises** — la discipline déjà en vigueur dans
`_validate_before_spending_network` (décision I2 du panneau de réservation).

### Formes supportées, et refus nommé

La validation accepte **tout N ≥ 1**. C'est le moteur, pas le contrat, qui
limite :

```python
def unsupported_reason(self) -> str | None:
    """Pourquoi ce voyage n'est pas cherchable, ou `None` s'il l'est.

    Rend une étiquette du même style que les `panel:*` du panneau :
      "search:unsupported:one-way"          un seul tronçon (sous-projet 2)
      "search:unsupported:multi-city:3"     trois tronçons ou plus (sous-projet 5)
      "search:unsupported:open-jaw"         le retour ne revient pas à l'origine

    Appelée AVANT toute dépense réseau. Un refus ici n'est pas une requête
    invalide : la requête est bien formée, et le moteur ne sait pas encore la
    servir. L'interface peut donc l'afficher comme « pas encore » plutôt que
    comme une faute de l'utilisateur.
    """
```

**Mâchoire ouverte :** détectée ici, pas à la validation. Un voyage dont le
dernier tronçon n'a pas pour destination l'origine du premier est exprimable et
sera cherchable un jour ; la V1 le refuse.

### Prédicats

Les critères de filtrage vivent sur l'objet, une seule fois :

```python
def accepts_price(self, total: float) -> bool:
    """`min_price < total < max_price`, bornes exclues comme aujourd'hui."""

def accepts_duration(self, duration_min: int) -> bool:
    """`duration_min ≤ max_duration_hours * 60`, sur UN vol."""

def accepts_candidate(self, candidate: TripCandidate) -> bool:
    """Fenêtre de départ, jours autorisés de chaque tronçon, et séjours
    appartenant aux `nights` de leur tronçon."""
```

Les bornes de prix restent **exclues** (`min_price < p < max_price`), à
l'identique du comportement actuel : `aggregator` et les deux scrapers écrivent
tous `MIN_PRICE < p < MAX_PRICE`. Ce n'est pas le choix qu'on ferait de zéro —
un `max_price` de 5000 rejette une offre à exactement 5000 € — mais le changer
ici mêlerait une modification de comportement à un refactor, et rendrait les
classements incomparables pour une **deuxième** raison.

### Génération des candidats

```python
@dataclass(frozen=True)
class TripCandidate:
    """Un voyage CONCRET à explorer : une date et une paire d'aéroports par
    tronçon. Généralise le 5-uplet `(aller, retour, durée, dep, arrival)`."""
    legs: tuple[tuple[date, str, str], ...]   # (date, origine, destination)


def candidates(self) -> tuple[TripCandidate, ...]:
    """Les voyages à explorer. Remplace `utils.generate_combinations`, qui
    lisait six globales.

    Produit : chaque date de départ de la fenêtre dont le jour est autorisé
    pour le tronçon 0, croisée avec chaque choix de séjour et chaque paire
    d'aéroports. Les dates des tronçons suivants se déduisent par cumul des
    séjours, et le jour obtenu doit être autorisé pour son tronçon.

    APPARIEMENT V1 : l'origine du tronçon n est la destination du tronçon n−1,
    et le dernier tronçon revient à l'origine du premier. C'est le
    comportement actuel, et c'est ce que `unsupported_reason` garantit en
    refusant la mâchoire ouverte.
    """
```

### Sérialisation

```python
@classmethod
def from_dict(cls, raw: dict) -> SearchRequest:
    """Depuis un contrat déjà désérialisé. Vérifie `contract`, refuse les clés
    inconnues aux deux niveaux, convertit les dates ISO et les listes en
    tuples, puis délègue la validation à `__post_init__`."""

@classmethod
def from_json_file(cls, path: str | Path) -> SearchRequest:
    """Lit, désérialise, délègue. Un fichier absent ou un JSON mal formé lèvent
    `SearchRequestError`, pas `OSError` ni `JSONDecodeError` : l'appelant n'a
    qu'une famille d'erreurs à traiter."""

def to_dict(self) -> dict:
    """Rend un contrat `search/v1` sérialisable. Round-trip testé."""
```

`to_dict` n'est pas de la symétrie gratuite : le sous-projet 4 en aura besoin
pour écrire la recherche en base, et le round-trip est le seul test qui attrape
une divergence entre lecture et écriture du contrat.

---

## 3. Principe de propagation

**Les orchestrateurs reçoivent `SearchRequest` ; les fonctions feuilles
reçoivent les valeurs qu'elles utilisent.**

Une phase entière a besoin de plusieurs critères et les transmet : elle prend
l'objet. Une fonction utilitaire qui n'a besoin que du type de bagage prend
`baggage: str`. Deux raisons : une feuille reste testable sans construire un
objet complet, et sa signature dit ce dont elle dépend réellement.

C'est ce principe qui rend `calculate_score` **indépendant de l'objet** — après
la suppression du coût d'acheminement, il n'a plus besoin d'aucun paramètre de
recherche.

### Ce qui garde les scrapers hors du chantier

`TripCandidate` est général, mais les scrapers attendent le 5-uplet
`(aller, retour, durée, dep, arrival)`. **La V1 ne les généralise pas :** un
adaptateur convertit un `TripCandidate` à deux tronçons vers le 5-uplet, à la
frontière des scrapers.

C'est ce qui rend ce sous-projet tractable. La généralisation des scrapers
appartient au sous-projet 2, où elle sera guidée par un deuxième cas réel
plutôt que par une anticipation. L'adaptateur lève si on lui passe un candidat
qui n'a pas exactement deux tronçons — il ne peut donc pas masquer un oubli.

---

## 4. L'adaptateur ligne de commande

Deux chemins, un seul objet construit et validé.

```
python main.py --search recherche.json
python main.py --search recherche.json --max-price 3000
```

Les drapeaux individuels **surchargent** le fichier, champ par champ, pour les
champs **globaux** seulement : `--departure-from`, `--departure-to`,
`--max-duration-hours`, `--min-price`, `--max-price`, `--baggage`.

**Les tronçons ne sont pas exprimables en drapeaux.** Une structure imbriquée
et de longueur variable n'a pas de syntaxe de ligne de commande lisible, et
toutes celles qu'on inventerait seraient pires que le JSON. `--search` est donc
**obligatoire**, et les drapeaux ne servent qu'à varier une recherche existante
sans éditer son fichier — ce qui est l'usage réel en exploration manuelle.

Un drapeau de liste remplace la liste entière, il n'y ajoute pas.

La fusion se fait sur des dictionnaires, puis `SearchRequest.from_dict` valide
une seule fois : il n'existe donc **qu'un chemin de validation**, quel que soit
le mode d'entrée.

### Codes de sortie

| code | cas |
|---|---|
| `0` | run terminé |
| `2` | requête **invalide** : champ manquant, valeur hors domaine, clé inconnue, contrat de version inconnue, fichier illisible |
| `3` | requête **valide mais non servie** : aller simple, multi-destinations, mâchoire ouverte |
| `1` | toute autre défaillance |

`2` est la convention d'`argparse` pour une erreur d'usage. **La distinction
entre `2` et `3` est pour le worker du sous-projet 4** : une requête invalide
ne doit jamais être réessayée et doit être renvoyée à l'utilisateur ; une
requête non servie ne doit pas être réessayée non plus, mais elle le
redeviendra après une livraison, sans que l'utilisateur ait rien à corriger.
Les confondre ferait mentir l'interface.

Les onze sous-commandes existantes (`--legacy`, `--from-csv`, `--google-only`,
…) sont **conservées telles quelles** et prennent les mêmes drapeaux. Leur
effondrement appartient au sous-projet 3 : les mêler ici ferait un chantier à
deux sujets.

---

## 5. Ce qui est supprimé

### Le coût d'acheminement

| fichier | ce qui part |
|---|---|
| `config.py` | `DEPARTURE_AIRPORTS_COST`, `ARRIVAL_AIRPORTS_TRANSPORT_COST` |
| `utils.py` | `get_transport_cost`, `get_arrival_transport_cost`, et les deux termes de `calculate_score` |
| `models.py` | champs `transport_cost`, `arrival_transport_cost` |
| `scrapers/fast_flights_scraper.py` | calcul et passage (dont `flight_to_offer`) |
| `scrapers/self_transfer_builder.py` | calcul et passage (dont `build_offer_from_legs`) |
| `scrapers/booking_enrichment.py` | le recalcul de `prix_total` ligne 257 |
| `reporting.py` | colonnes et ventilations qui l'affichent |

**Conséquence à assumer, et à écrire au registre d'exécution :** le coût entrait
dans `calculate_score` (`utils.py:252-258`), donc les offres seront
**réellement reclassées**. BVA (110 €) et CRL (280 €), aujourd'hui séparés de
170 € dans le score, seront à égalité. Les classements enregistrés avant et
après ne sont pas comparables, et aucun test ne peut le rattraper — c'est le
changement voulu.

### `prix_total`

Supprimé de `FlightOffer`. Les deux termes retirés, il valait exactement
`prix_billet`. Ses 22 lectures dans `reporting.py` deviennent `prix_billet`, ou
`prix_reservable` là où le panneau a été lu.

### Les scripts de debug

`debug_failing_url.py`, `debug_headless_fetch.py`, `debug_self_transfer.py`,
`debug_visual.py` sont supprimés. Ils lisent les globales de config et
devraient donc être retouchés par ce chantier ; le registre garde une décision
(F4) où l'un d'eux a forcé une correction pendant un refactor précédent. Ils
restent récupérables dans git.

### `calculate_score` perd deux arguments

```python
# avant
def calculate_score(prix, duree_min, escales, dep_airport,
                    arrival_airport=None, self_transfer=False,
                    baggage_penalty=0.0) -> float

# après
def calculate_score(prix, duree_min, escales, *,
                    self_transfer=False, baggage_penalty=0.0) -> float
```

`dep_airport` et `arrival_airport` ne servaient **qu'aux deux recherches de
coût**. Les retirer rend les deux arguments morts, et la fonction cesse de
dépendre de l'aéroport : elle devient un pur coût généralisé du vol. Les
paramètres restants passent en mots-clés obligatoires, pour qu'aucun appel
existant ne puisse continuer de tourner en silence avec un argument positionnel
décalé.

---

## 6. Consolidation du filtrage

| site | avant | après |
|---|---|---|
| `aggregator.filter_flights_by_config(flights)` | lit 6 globales | `filter_offers(flights, request)` — renommée, elle ne filtre plus « selon config » |
| `calendar_picker_scraper.filter_and_select_top_n(cells, top_n)` | lit 6 globales | reçoit `request`, appelle les prédicats |
| `scrapers/fast_flights_scraper.py` | tests en ligne `MIN_PRICE < p < MAX_PRICE`, `MAX_DURATION_HOURS` | `request.accepts_price`, `request.accepts_duration` |
| `scrapers/self_transfer_builder.py` | mêmes tests en ligne | mêmes prédicats |

Les **critères** cessent d'être dupliqués. Les **formes** — cellules de
calendrier, vols bruts, offres agrégées — restent où elles sont, parce qu'elles
diffèrent réellement et qu'un prédicat unique sur quatre formes demanderait une
abstraction que rien ne justifie.

---

## 7. Signatures modifiées

```python
# utils.py
generate_combinations()                      → supprimée (→ request.candidates())
min_layover_minutes()                        → min_layover_minutes(baggage: str)
calculate_score(...)                         → voir §5

# prefilter.py
prefilter_routes_async(force_refresh=False)  → (request, *, force_refresh=False)
prefilter_routes(force_refresh=False)        → (request, *, force_refresh=False)

# aggregator.py
filter_flights_by_config(flights)            → filter_offers(flights, request)
aggregate_and_rank(google, self_transfer)    → (google, self_transfer, request)

# scrapers/calendar_picker_scraper.py
filter_and_select_top_n(cells, top_n=…)      → (cells, request, *, top_n=…)
run_calendar_picker_scraper_async(routes)    → (routes, request)
run_calendar_picker_scraper(valid_routes)    → (valid_routes, request)

# scrapers/fast_flights_scraper.py
run_google_flights_scraper(combos_override)  → (request, *, combos_override=None)
run_google_flights_scraper_async(…)          → reçoit request
flight_to_offer(…)                           → perd les deux coûts
process_combo(…)                             → reçoit request

# scrapers/self_transfer_builder.py
run_self_transfer_builder(results, hubs)     → (results, request, *, hubs)
run_self_transfer_builder_async(…)           → reçoit request
build_offer_from_legs(…)                     → perd les deux coûts

# scrapers/hub_discovery.py
discover_hubs(arrival_airports, force_refresh) → (request, *, force_refresh=False)
discover_hubs_async(…)                         → reçoit request
```

`discover_hubs` prend l'objet entier plutôt qu'une liste d'aéroports : il lit
aussi la fenêtre de dates pour calculer sa date témoin leg-1, et les origines
du premier tronçon pour ses passerelles.

---

## 8. `config.py` après

Ne subsistent que des réglages que la réalité impose, et aucune valeur de
recherche. Le double mode de lecture disparaît **par construction** : plus aucun
paramètre de recherche n'étant une globale, la question « figé ou tardif » ne se
pose plus pour eux. Les réglages restants se lisent uniformément par
`from config import X` — ils ne changent pas pendant un run.

Restent : `THROTTLE_*`, `TOP_FLIGHTS_PER_COMBO`, `MAX_RETRIES`,
`SKIP_AIRPORT_AFTER_FAILURES`, `PARALLEL_WORKERS`, `USE_CACHE`,
`USE_PREFILTER`, `CACHE_TTL_HOURS`, `ROUTE_VALIDITY_TTL_DAYS`, les
`SELF_TRANSFER_*` techniques, `SELF_TRANSFER_HUBS` (court-circuit de débogage),
`MIN_LAYOVER_HOURS_*`, `MAX_LAYOVER_HOURS`, `USE_HUB_DISCOVERY`, `HUB_*`,
`MAX_DISCOVERED_HUBS`, `WIKIPEDIA_LANG`, les quatre poids de scoring,
`BAGGAGE_*_COST_ONE_WAY`, `USE_BOOKING_PANEL`, `BOOKING_PANEL_*`,
`USE_CALENDAR_PHASE`, `TOP_COMBOS_PHASE2`, les `CALENDAR_*`, et les chemins de
fichiers.

Les quatre poids de scoring gardent un commentaire disant qu'ils sont les
premières candidates au contrat si l'interface propose un jour un curseur
« privilégier le prix / la rapidité ». Ce sont de vraies préférences
utilisateur, et il faut que ce soit écrit pour qu'on sache que ce n'est pas un
oubli.

---

## 9. Compatibilité CSV

`load_flights_from_csv` fait `FlightOffer(**row)`, donc il passe *toutes* les
colonnes en arguments nommés. Retirer trois champs ne casse pas la lecture d'un
CSV qui les **manque** — les défauts de dataclass couvrent ça, et
`test_offer_persistence.py` l'épingle déjà. Mais ça casse la lecture d'un CSV
qui les **contient** : `TypeError: unexpected keyword argument
'transport_cost'`. Or tous les CSV de `data/` les contiennent, et `--from-csv`
est un vrai flux de travail.

Le chargeur filtre donc les colonnes sur les champs connus de `FlightOffer`, et
les colonnes inconnues sont ignorées **en silence** — contrairement au contrat
JSON, où elles sont une erreur. La dissymétrie est voulue : un CSV est une
archive d'un format passé, dont les colonnes périmées sont attendues ; un
contrat est une requête présente, dont une clé inconnue signale un malentendu.

---

## 10. Tests

Chaque test nouveau est prouvé par **mutation ciblée**, avec restauration
vérifiée au `cmp`.

**`LegSpec` et `SearchRequest`** — un test par règle de validation ; les cas
croisés (`departure_to < departure_from`, `max_price ≤ min_price`) ; la
continuité violée entre deux tronçons ; `nights` présent sur le dernier
tronçon ; `nights` absent sur un tronçon intermédiaire ; l'accumulation des
fautes (trois fautes → un message qui nomme les trois, avec les index de
tronçon) ; le round-trip `to_dict` → `from_dict` ; le refus d'une clé inconnue
aux **deux** niveaux ; le refus d'un `contract` de version inconnue ;
l'immuabilité (une tentative de mutation lève) ; et `WEEKDAY_INDEX` comparée à
`date.weekday()` sur une semaine réelle — c'est le test qui protège du décalage
Python/.NET.

**`unsupported_reason`** — un tronçon → `one-way` ; trois → `multi-city:3` ;
deux tronçons dont le retour ne revient pas à l'origine → `open-jaw` ; un
aller-retour normal → `None`. Et le **code de sortie 3**, distinct de 2.

**`candidates()`** — qu'un aller-retour reproduise exactement les combinaisons
de `generate_combinations` sur les paramètres actuels (c'est le test de
non-régression du modèle) ; qu'un jour non autorisé sur le second tronçon
élimine le candidat ; qu'un séjour hors `nights` l'élimine ; et qu'une fenêtre
trop courte pour un séjour rende zéro candidat sans lever.

**Les prédicats** — bornes de prix exclues, durée à la limite exacte, et les
trois raisons de refus d'`accepts_candidate` prises séparément.

**L'adaptateur** — fichier seul, surcharge d'un champ global par un drapeau,
`--search` absent, champ manquant, fichier absent, JSON mal formé. Chacun
vérifie aussi le **code de sortie**.

**L'adaptateur vers le 5-uplet** — qu'un candidat à deux tronçons donne
exactement `(aller, retour, durée, dep, arrival)`, et qu'un candidat à un ou
trois tronçons **lève** plutôt que de produire un 5-uplet tronqué.

**Les sept fichiers de tests existants** passent de
`monkeypatch.setattr(config, …)` à la construction d'un `SearchRequest`.
Mécanique mais volumineux, et c'est un gain : un test déclarera ses critères au
lieu de muter un état de module. Une fixture `requete_aller_retour()` fournit un
objet valide que chaque test modifie par `dataclasses.replace`.

**Non testable unitairement, et assumé :** que le pipeline complet rende les
mêmes offres qu'avant, au coût d'acheminement près. Ça demande un run réel —
c'est la vérification d'intégration de fin de chantier, comparée sur les
**offres** et non sur les scores, puisque les scores changent par construction.

---

## 11. Ordre d'implémentation

Contraint par une règle non négociable : **le dépôt doit rester exécutable à
chaque étape.**

1. `search_request.py` seul, avec ses tests : `LegSpec`, `SearchRequest`, la
   validation, `unsupported_reason`, les prédicats, `candidates`, la
   sérialisation. Rien ne l'utilise encore.
2. L'adaptateur de ligne de commande, et `main()` construit un `SearchRequest`
   qu'il **ne transmet pas encore**. Les anciennes globales sont toujours lues :
   le programme fonctionne, et les deux sources coexistent brièvement. C'est la
   seule étape où il y a deux vérités, et c'est délibéré — c'est ce qui permet
   aux suivantes d'être chacune vérifiable sur un programme qui tourne.
3. Suppression du coût d'acheminement et de `prix_total`, de bas en haut :
   `utils`, `models`, les scrapers, `reporting`. Étape autonome, sans rapport
   avec la propagation.
4. L'adaptateur `TripCandidate` → 5-uplet, et `candidates()` branché à la place
   de `generate_combinations`. Première étape où le modèle alimente réellement
   le pipeline.
5. Propagation de l'objet, phase par phase, en commençant par les feuilles. À
   chaque phase branchée, sa globale correspondante disparaît de `config`.
6. Consolidation du filtrage sur les prédicats.
7. Suppression des quatre `debug_*.py` et nettoyage final de `config.py`.
8. Vérification d'intégration : un run réel complet, comparé sur les offres.
