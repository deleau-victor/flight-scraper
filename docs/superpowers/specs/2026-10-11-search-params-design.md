# Sous-projet 1 — Paramètres de recherche et contrat d'entrée

Premier des trois sous-projets du
[découpage de l'industrialisation](2026-10-11-industrialisation-decoupage.md),
dont ce document suppose les arbitrages connus.

**Objet :** un run de recherche reçoit ses paramètres explicitement, validés,
depuis un contrat sérialisé conçu comme l'interface avec l'API .NET. Les
paramètres du voyage de l'auteur quittent le code source, et le coût
d'acheminement est supprimé.

**Critère de réussite :** `python main.py` sans argument échoue avec un code de
sortie non nul et la liste des paramètres manquants ; `python main.py --search
fichier.json` relance le pipeline complet à l'identique ; aucune valeur de
recherche ne subsiste dans `config.py`.

**Non-objectifs**, traités ailleurs : la fonction appelable `run_search`, le
résultat structuré, le canal de progression et le retrait du classement de
`stdout` (sous-projet 2) ; la base de données, le worker, et la migration des
38 champs de `FlightOffer` vers l'anglais (sous-projet 3). La découpe de
`booking_panel.py` n'appartient à aucun des trois.

---

## 1. Le contrat `search/v1`

```json
{
  "contract": "search/v1",
  "start_date": "2027-04-28",
  "end_date": "2027-05-21",
  "durations": [21, 22, 23, 24, 25, 26, 27],
  "departure_weekdays": ["wed", "thu", "fri", "sat"],
  "return_weekdays": ["fri", "sat", "sun", "mon"],
  "departure_airports": ["CDG", "ORY", "BVA", "CRL", "BRU"],
  "arrival_airports": ["LIM", "CUZ", "AQP"],
  "max_duration_hours": 30,
  "min_price": 200,
  "max_price": 5000,
  "baggage": "checked"
}
```

Les douze clés sont **obligatoires**, `contract` comprise. Aucune n'a de
valeur par défaut. Une clé inconnue est une erreur, pas un avertissement : sur
un contrat entre deux dépôts, une clé que le lecteur ignore est presque
toujours une clé que l'écrivain croyait prise en compte.

| clé | type | règle |
|---|---|---|
| `contract` | chaîne | exactement `"search/v1"` |
| `start_date`, `end_date` | chaîne | ISO 8601 `YYYY-MM-DD` ; `start_date ≤ end_date` |
| `durations` | liste d'entiers | non vide, chaque valeur ≥ 1 |
| `departure_weekdays`, `return_weekdays` | liste de chaînes | non vide, valeurs dans `mon tue wed thu fri sat sun` |
| `departure_airports`, `arrival_airports` | liste de chaînes | non vide, trois lettres majuscules chacune |
| `max_duration_hours` | entier | ≥ 1 |
| `min_price`, `max_price` | entiers | `0 ≤ min_price < max_price` |
| `baggage` | chaîne | `"cabin"` ou `"checked"` |

**Les jours sont des noms, et c'est une décision de correction.** `date.weekday()`
en Python compte lundi = 0 ; `System.DayOfWeek` en .NET compte dimanche = 0.
Un contrat transportant des entiers décalerait tous les jours autorisés d'une
case **en silence** — les deux côtés trouveraient leurs valeurs parfaitement
légales, et aucune validation ne pourrait l'attraper. La conversion nom →
index Python vit dans une seule table, `WEEKDAY_INDEX`, et elle est testée.

---

## 2. `SearchParams`

Nouveau module `search_params.py`. Il n'importe rien du dépôt : ni `config`,
ni `utils`, ni `models`. C'est ce qui garantit l'absence de cycle quand
`utils`, les scrapers et `aggregator` l'importeront.

```python
WEEKDAY_INDEX = {
    "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
}

CONTRACT = "search/v1"


@dataclass(frozen=True)
class SearchParams:
    """Les critères d'UNE recherche. Immuable, sans défaut, validé.

    Immuable parce qu'un run ne doit pas pouvoir changer ses propres critères
    en cours de route — c'est ce qui rend sûre la consolidation du filtrage
    en un seul jeu de prédicats.
    """
    start_date: date
    end_date: date
    durations: tuple[int, ...]
    departure_weekdays: tuple[str, ...]
    return_weekdays: tuple[str, ...]
    departure_airports: tuple[str, ...]
    arrival_airports: tuple[str, ...]
    max_duration_hours: int
    min_price: int
    max_price: int
    baggage: str
```

Les séquences sont des `tuple` et non des `list` : `frozen=True` n'interdit
pas de muter une liste portée par un champ, donc une liste rendrait
l'immuabilité déclarative plutôt que réelle.

### Validation

`__post_init__` valide et **accumule toutes les fautes avant de lever**, dans
un `SearchParamsError` qui les nomme ensemble. Un service appelant doit
apprendre ses onze erreurs en un aller-retour, pas une par déploiement.

```
SearchParamsError: 3 paramètres invalides :
  - end_date : 2027-03-01 est antérieure à start_date (2027-04-28)
  - departure_weekdays : 'mercredi' inconnu (attendu : mon tue wed thu fri sat sun)
  - max_price : 150 doit être strictement supérieur à min_price (200)
```

Chaque message nomme **le champ, la valeur fautive, et les valeurs admises** —
la discipline déjà en vigueur dans `_validate_before_spending_network`
(décision I2 du panneau de réservation).

### Prédicats

Les critères de filtrage vivent sur l'objet, une seule fois :

```python
def accepts_price(self, price: float) -> bool:
    """`min_price < price < max_price`, bornes exclues comme aujourd'hui."""

def accepts_duration(self, duration_min: int) -> bool:
    """`duration_min ≤ max_duration_hours * 60`."""

def accepts_dates(self, outbound: date, inbound: date) -> bool:
    """Fenêtre, jours autorisés des deux côtés, et durée dans `durations`."""

def combinations(self) -> tuple[tuple, ...]:
    """Les (aller, retour, durée, départ, arrivée) valides. Remplace
    `utils.generate_combinations`, qui lisait six globales."""
```

Les bornes de prix restent **exclues** (`min_price < p < max_price`), à
l'identique du comportement actuel : `aggregator` et les deux scrapers
écrivent tous `MIN_PRICE < p < MAX_PRICE`. Ce n'est pas le choix que l'on
ferait de zéro, mais le changer ici mêlerait une modification de
comportement à un refactor, et rendrait les classements incomparables pour
une deuxième raison.

### Sérialisation

```python
@classmethod
def from_dict(cls, raw: dict) -> SearchParams:
    """Construit depuis un contrat déjà désérialisé. Vérifie `contract`,
    refuse les clés inconnues, convertit les dates ISO et les listes en
    tuples, puis délègue la validation à `__post_init__`."""

@classmethod
def from_json_file(cls, path: str | Path) -> SearchParams:
    """Lit, désérialise, délègue à `from_dict`. Un fichier absent ou un JSON
    mal formé lèvent `SearchParamsError`, pas `OSError` ni
    `JSONDecodeError` : l'appelant n'a qu'une famille d'erreurs à traiter."""

def to_dict(self) -> dict:
    """Rend un contrat `search/v1` sérialisable. Round-trip testé."""
```

`to_dict` n'est pas de la symétrie gratuite : le sous-projet 3 en aura besoin
pour écrire la recherche en base, et le round-trip est le seul test qui
attrape une divergence entre lecture et écriture du contrat.

---

## 3. Principe de propagation

**Les orchestrateurs reçoivent `SearchParams` ; les fonctions feuilles
reçoivent les valeurs qu'elles utilisent.**

Une phase entière a besoin de plusieurs critères et les transmet : elle prend
l'objet. Une fonction utilitaire qui n'a besoin que du type de bagage prend
`baggage: str`. Deux raisons : une feuille reste testable sans construire un
objet à onze champs, et sa signature dit ce dont elle dépend réellement.

C'est ce principe qui rend `calculate_score` **indépendant de l'objet** — après
la suppression du coût d'acheminement, il n'a plus besoin d'aucun paramètre de
recherche.

---

## 4. L'adaptateur ligne de commande

Deux chemins, un seul objet construit et validé.

```
python main.py --search recherche.json
python main.py --start-date 2027-04-28 --end-date 2027-05-21 \
               --durations 21,22,23,24,25,26,27 \
               --departure-weekdays wed,thu,fri,sat \
               --return-weekdays fri,sat,sun,mon \
               --departure-airports CDG,ORY,BVA,CRL,BRU \
               --arrival-airports LIM,CUZ,AQP \
               --max-duration-hours 30 --min-price 200 --max-price 5000 \
               --baggage checked
python main.py --search recherche.json --max-price 3000
```

Les drapeaux individuels **surchargent** le fichier, champ par champ. Les
listes se donnent en valeurs séparées par des virgules. Aucun drapeau n'a de
valeur par défaut.

**Un drapeau de liste remplace la liste entière, il n'y ajoute pas.**
`--search f.json --departure-airports CDG` donne exactement `["CDG"]`, et non
les cinq aéroports du fichier plus CDG. L'ajout demanderait une syntaxe de
retrait pour être utilisable, et personne n'a demandé ça.

La fusion se fait sur des dictionnaires, puis `SearchParams.from_dict` valide
une seule fois : il n'existe donc **qu'un chemin de validation**, quel que
soit le mode d'entrée. Un champ absent après fusion est une faute comme une
autre, nommée par le même message.

L'adaptateur **injecte lui-même `"contract": "search/v1"`** dans le
dictionnaire issu des drapeaux, de sorte que `from_dict` voie toujours la
même forme, qu'elle vienne d'un fichier ou d'une ligne de commande. Sans ça,
`from_dict` devrait rendre la clé optionnelle — et un contrat dont la version
est optionnelle n'est pas versionné.

Les onze sous-commandes existantes (`--legacy`, `--from-csv`,
`--google-only`, …) sont **conservées telles quelles** dans ce sous-projet,
et prennent les mêmes drapeaux de recherche. Leur effondrement appartient au
sous-projet 2 : les mêler ici ferait un chantier à deux sujets.

### Codes de sortie

| code | cas |
|---|---|
| `0` | run terminé |
| `2` | paramètres invalides ou manquants, contrat de version inconnue, fichier illisible |
| `1` | toute autre défaillance |

`2` est la convention d'`argparse` pour une erreur d'usage, et c'est ce code
que le worker du sous-projet 3 devra distinguer : une recherche mal formée ne
doit pas être réessayée, une panne réseau si.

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

**Conséquence à assumer, et à écrire dans le registre d'exécution :** le coût
entrait dans `calculate_score` (`utils.py:252-258`), donc les offres seront
**réellement reclassées**. BVA (110 €) et CRL (280 €), aujourd'hui séparés de
170 € dans le score, seront à égalité. Les classements enregistrés avant et
après ce sous-projet ne sont pas comparables, et aucun test ne peut le
rattraper — c'est le changement voulu.

### `prix_total`

Supprimé de `FlightOffer`. Les deux termes retirés, il valait exactement
`prix_billet`. Ses 22 lectures dans `reporting.py` deviennent `prix_billet`,
ou `prix_reservable` là où le panneau a été lu — `reporting.py` disparaît de
toute façon au sous-projet 2.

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
existant ne puisse continuer de compiler en silence avec un argument
positionnel décalé.

---

## 6. Consolidation du filtrage

Quatre endroits appliquent aujourd'hui les mêmes critères. Après :

| site | avant | après |
|---|---|---|
| `aggregator.filter_flights_by_config(flights)` | lit 6 globales | `filter_offers(flights, params)` — renommée, elle ne filtre plus « selon config » |
| `calendar_picker_scraper.filter_and_select_top_n(cells, top_n)` | lit 6 globales | reçoit `params`, appelle les prédicats |
| `scrapers/fast_flights_scraper.py` | tests en ligne `MIN_PRICE < p < MAX_PRICE`, `MAX_DURATION_HOURS` | `params.accepts_price`, `params.accepts_duration` |
| `scrapers/self_transfer_builder.py` | mêmes tests en ligne | mêmes prédicats |

Les **critères** cessent d'être dupliqués. Les **formes** — cellules de
calendrier, vols bruts, offres agrégées — restent où elles sont, parce
qu'elles diffèrent réellement et qu'un prédicat unique sur quatre formes
demanderait une abstraction que rien ne justifie.

---

## 7. Signatures modifiées

```python
# utils.py
generate_combinations()                      → supprimée (→ params.combinations())
min_layover_minutes()                        → min_layover_minutes(baggage: str)
calculate_score(...)                         → voir §5

# prefilter.py
prefilter_routes_async(force_refresh=False)  → (params, *, force_refresh=False)
prefilter_routes(force_refresh=False)        → (params, *, force_refresh=False)

# aggregator.py
filter_flights_by_config(flights)            → filter_offers(flights, params)
aggregate_and_rank(google, self_transfer)    → (google, self_transfer, params)

# scrapers/calendar_picker_scraper.py
filter_and_select_top_n(cells, top_n=…)      → (cells, params, *, top_n=…)
run_calendar_picker_scraper_async(routes)    → (routes, params)
run_calendar_picker_scraper(valid_routes)    → (valid_routes, params)

# scrapers/fast_flights_scraper.py
run_google_flights_scraper(combos_override)  → (params, *, combos_override=None)
run_google_flights_scraper_async(…)          → reçoit params
flight_to_offer(…)                           → perd les deux coûts
process_combo(…)                             → reçoit params

# scrapers/self_transfer_builder.py
run_self_transfer_builder(results, hubs)     → (results, params, *, hubs)
run_self_transfer_builder_async(…)           → reçoit params
build_offer_from_legs(…)                     → perd les deux coûts

# scrapers/hub_discovery.py
discover_hubs(arrival_airports, force_refresh) → (params, *, force_refresh=False)
discover_hubs_async(…)                         → reçoit params
```

`discover_hubs` prend l'objet entier plutôt que la liste d'aéroports :
il lit aussi la fenêtre de dates pour calculer sa date témoin leg-1, et
`departure_airports` pour ses passerelles.

---

## 8. `config.py` après

Ne subsistent que des réglages que la réalité impose, et aucune valeur de
recherche. Le double mode de lecture disparaît **par construction** : plus
aucun paramètre de recherche n'étant une globale, la question « figé ou
tardif » ne se pose plus pour eux. Les réglages restants se lisent
uniformément par `from config import X` — ils ne sont pas censés changer
pendant un run.

Restent : `THROTTLE_*`, `TOP_FLIGHTS_PER_COMBO`, `MAX_RETRIES`,
`SKIP_AIRPORT_AFTER_FAILURES`, `PARALLEL_WORKERS`, `USE_CACHE`,
`USE_PREFILTER`, `CACHE_TTL_HOURS`, `ROUTE_VALIDITY_TTL_DAYS`, les
`SELF_TRANSFER_*` techniques, `MIN_LAYOVER_HOURS_*`, `MAX_LAYOVER_HOURS`,
`USE_HUB_DISCOVERY`, `HUB_*`, `MAX_DISCOVERED_HUBS`, `WIKIPEDIA_LANG`, les
quatre poids de scoring, `BAGGAGE_*_COST_ONE_WAY`, `USE_BOOKING_PANEL`,
`BOOKING_PANEL_*`, `USE_CALENDAR_PHASE`, `TOP_COMBOS_PHASE2`, les
`CALENDAR_*`, et les chemins de fichiers.

`SELF_TRANSFER_HUBS` reste aussi : c'est un court-circuit de débogage, pas un
critère de recherche.

Les quatre poids de scoring (`COST_PER_HOUR_OVER_REF`,
`DURATION_REFERENCE_HOURS`, `COST_PER_EXTRA_STOP`, `SELF_TRANSFER_PENALTY`)
restent par YAGNI, avec un commentaire disant qu'ils sont les premières
candidates au contrat si l'interface propose un jour un curseur
« privilégier le prix / la rapidité ». Ce sont de vraies préférences
utilisateur, et il faut que ce soit écrit pour qu'on sache que ce n'est pas un
oubli.

---

## 9. Compatibilité CSV

`load_flights_from_csv` fait `FlightOffer(**row)`, donc il passe *toutes* les
colonnes en arguments nommés. Retirer trois champs ne casse pas la lecture
d'un CSV qui les **manque** — les défauts de dataclass couvrent ça, et
`test_offer_persistence.py` l'épingle déjà. Mais ça casse la lecture d'un CSV
qui les **contient** : `TypeError: unexpected keyword argument
'transport_cost'`. Or tous les CSV de `data/` les contiennent, et `--from-csv`
est un vrai flux de travail.

Le chargeur filtre donc les colonnes sur les champs connus de `FlightOffer`,
et les colonnes inconnues sont ignorées **en silence** — contrairement au
contrat JSON, où elles sont une erreur. La différence est voulue : un CSV est
une archive d'un format passé, dont les colonnes périmées sont attendues ; un
contrat est une requête présente, dont une clé inconnue signale un
malentendu.

---

## 10. Tests

Chaque test nouveau est prouvé par **mutation ciblée**, avec restauration
vérifiée au `cmp`, comme l'exige le dépôt.

**`SearchParams`** — un test par règle de validation (11 champs, et les cas
croisés `end_date < start_date`, `max_price ≤ min_price`) ; l'accumulation des
fautes (trois fautes → un message qui nomme les trois) ; le round-trip
`to_dict` → `from_dict` ; le refus d'une clé inconnue ; le refus d'un
`contract` de version inconnue ; l'immuabilité (une tentative de mutation
lève) ; et la table `WEEKDAY_INDEX` vérifiée contre `date.weekday()` sur une
semaine réelle — c'est le test qui protège du décalage Python/.NET.

**Les prédicats** — bornes de prix exclues, durée à la limite exacte, et pour
`accepts_dates` les trois raisons de refus prises séparément (hors fenêtre,
mauvais jour, durée absente de `durations`).

**L'adaptateur** — fichier seul, drapeaux seuls, surcharge d'un champ par un
drapeau, champ manquant après fusion, fichier absent, JSON mal formé. Chacun
vérifie aussi le **code de sortie**.

**Les sept fichiers de tests existants** passent de
`monkeypatch.setattr(config, …)` à la construction d'un `SearchParams`. C'est
mécanique mais volumineux, et c'est un gain : un test déclarera ses critères
au lieu de muter un état de module. Une fixture `params_de_test()` fournit un
objet valide que chaque test modifie par `dataclasses.replace`.

**Non testable unitairement, et assumé :** que le pipeline complet rende les
mêmes offres qu'avant à coût d'acheminement près. Ça demande un run réel, et
c'est la vérification d'intégration de fin de chantier — un run complet avant
et après, comparé sur les offres plutôt que sur les scores, puisque les scores
changent par construction.

---

## 11. Ordre d'implémentation

L'ordre est contraint par la compilabilité : le dépôt doit rester exécutable à
chaque étape.

1. `search_params.py` seul, avec ses tests. Rien ne l'utilise encore.
2. L'adaptateur de ligne de commande, et `main()` construit un `SearchParams`
   qu'il ne transmet pas encore. Les anciennes globales sont toujours lues :
   le programme fonctionne, et les deux sources coexistent brièvement.
3. Suppression du coût d'acheminement et de `prix_total`, de bas en haut :
   `utils`, `models`, puis les scrapers, puis `reporting`. Étape autonome,
   sans rapport avec la propagation.
4. Propagation de l'objet, phase par phase, en commençant par les feuilles.
   À chaque phase branchée, sa globale correspondante disparaît de `config`.
5. Consolidation du filtrage sur les prédicats.
6. Suppression des quatre `debug_*.py` et nettoyage final de `config.py`.
7. Vérification d'intégration : un run réel complet.

L'étape 2 est la seule où deux sources de vérité coexistent, et c'est
délibéré : c'est ce qui permet aux étapes 3 à 5 d'être chacune vérifiable par
la suite de tests sur un programme qui tourne.
