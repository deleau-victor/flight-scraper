# Design — Phase 0 : découverte automatique des hubs + refonte async du self-transfer

**Date** : 2026-10-07
**Statut** : design validé, prêt pour writing-plans

## Contexte et motivation

Le pipeline actuel ne remonte que des compagnies distribuées en GDS. Mesuré sur `data/final_ranking.csv` (77 offres) : **100 % `source=google_flights`, 0 self-transfer**, et 8 compagnies — Air France 29, KLM 27, Air Europa 16, Delta 12, Iberia 5, LATAM 4, United 2, Air Transat 1.

L'hypothèse de départ était que Google Flights n'indexe pas Plus Ultra / LEVEL / Condor. **C'est faux**, vérifié par sondage one-way au 2026-11-20 :

| Recherche | Résultat |
|---|---|
| `MAD→LIM` | 263 vols — Plus Ultra **présent**, LEVEL présent |
| `BCN→LIM` | 189 vols — LEVEL **présent** |
| `CDG→JFK` | 265 vols — Condor **présent**, LEVEL présent |

La cause réelle est l'**absence d'interline**. Plus Ultra et LEVEL sont du long-courrier low-cost sans accord de correspondance : Google ne peut pas vendre `CDG→MAD→LIM` sur un billet unique si aucun transporteur n'assume la connexion. Depuis `DEPARTURE_AIRPORTS = [CDG, ORY, BVA, CRL, BRU]`, ces compagnies sont structurellement inatteignables en billet unique — pas censurées, non-combinables.

Le `self_transfer_builder` existant est l'outil pour ça, mais il est neutralisé par `SELF_TRANSFER_HUBS = ["YUL"]` : Montréal pour l'Europe→Pérou, seuls Air Canada / Air Transat l'opèrent.

Élargir la liste à la main (`["MAD", "BCN", "LIS", "BOG", "PTY"]`) marcherait pour le Pérou, mais encode une connaissance humaine périmable et destination-spécifique. **Objectif de ce design : calculer les hubs au lieu de les déclarer.**

## Principe : un hub utile est un écart, pas une connaissance

```
réseau(destination)                    ← vols directs vers la destination
compagnies_vues(origine → destination) ← nos propres résultats billet-unique

écart          = réseau(destination) − compagnies_vues
hubs candidats = passerelles des compagnies de l'écart
```

Une compagnie qui dessert la destination en direct mais n'apparaît **jamais** dans nos résultats billet-unique est, par construction, une compagnie que Google ne peut pas nous vendre depuis nos aéroports de départ — donc sans interline, donc du low-cost long-courrier. Son aéroport de départ est un hub self-transfer à fort rendement.

Vérification sur les données réelles du projet. `réseau(LIM)` d'après Wikipédia contient notamment Level→BCN, Plus Ultra→MAD, American→MIA, Sky Airline Peru→MIA, Aeroméxico/Volaris→MEX, Air Canada/Air Transat→YUL+YYZ. Retranché des 8 compagnies vues, **l'écart fait remonter BCN et MAD en tête** — exactement les deux transporteurs cherchés, sans qu'aucun aéroport ne soit écrit dans la config. Le même calcul appliqué à BKK fonctionnerait sans modification de code.

## Deux signaux complémentaires

### Signal A — l'écart de distribution (proposition)

Source : Wikipédia, section « Airlines and destinations » de l'article de l'aéroport de destination. Chaîne de résolution **vérifiée** (2 appels, sans authentification) :

```
IATA → Wikidata (recherche haswbstatement:P238=<code>) → QID
QID  → wbgetentities props=sitelinks sitefilter=enwiki  → titre de l'article
```

Résultats du test : `LIM → Q1142219 → Jorge Chávez International Airport`, `CUZ → Q1431170`, `AQP → Q1430861`, `BKK → Q194316`. La chaîne est destination-agnostique.

Ce signal trouve les hubs dont Google ne peut **pas** vendre la correspondance. C'est le chasseur de pépites.

### Signal B — les escales réellement utilisées (pondération)

Les codes d'escale sont déjà présents dans le DOM que le scraper télécharge, et fast-flights les jette (son dataclass `Flight` n'a aucun champ escale). Extraction **vérifiée** sur un `CDG→LIM` réel :

```
.BbR8Ec (innerText)  →  '1 stop\n2 hr 15 min AMS'
aria-label           →  'Layover (1 of 1) is a 2 hr 15 min layover at
                         Amsterdam Airport Schiphol in Amsterdam.'
```

Sur ce seul `CDG→LIM` : AMS, MAD, YUL, BOG. Zéro requête supplémentaire — la donnée est déjà payée.

Ce signal trouve les hubs que Google **sait** vendre : il valide l'existence opérationnelle d'une correspondance et donne sa fréquence réelle.

**Chaîne de persistance.** La donnée est dans le HTML, mais `fast_flights.core.parse_response` la jette avant que le projet n'y touche, et `cache.py::_flight_obj_to_dict` ne la stocke donc pas. Il faut trois maillons :

```
parse_response étendu  →  Flight.layover_codes
    → _flight_obj_to_dict stocke "layover_codes"
        → round_trip cache  →  lu par Phase 0 (signal B)
```

Conséquence sur l'amorçage, assumée : au premier run après la modification, le cache round-trip ne contient aucun `layover_codes` → **signal B vide → le signal A pilote seul la découverte**. C'est acceptable parce que A est le signal qui porte la valeur (c'est lui qui fait remonter MAD et BCN) ; B n'est qu'une pondération qui s'enrichit aux runs suivants. Même logique d'amorçage que pour `compagnies_vues`.

### Pourquoi les deux

Ils sont complémentaires par construction, pas redondants :

- Le signal B ne verra **jamais** BCN/LEVEL ni MAD/Plus Ultra, puisque le non-interlining est précisément la cause de leur absence des itinéraires Google.
- Le signal A ignore si la passerelle est atteignable à bas prix depuis nos aéroports, et ne dit rien de la faisabilité horaire.

A propose, B pondère, et un troisième filtre tranche.

### Filtre C — leg-1 bon marché (décision)

Une passerelle ne vaut que si on l'atteint à bas coût depuis `DEPARTURE_AIRPORTS`. C'est une recherche one-way que le scraper sait déjà faire : une par couple (départ, candidat) sur une date témoin.

## Vue d'ensemble du pipeline

```
[main.py]
    │
    ▼
┌─────────────────────────────────────────────────────┐
│  PHASE 0 — Hub discovery                [NOUVEAU]   │
│   1. réseau(dest) : Wikidata → Wikipedia → wikitable│
│   2. compagnies_vues : data/google_flights.csv      │
│   3. écart = réseau − vues         → candidats      │
│   4. fréquence des escales observées → pondération  │
│   5. 1 one-way par (départ, candidat) → filtre prix │
│   6. tri, cap MAX_DISCOVERED_HUBS                   │
│  Cache data/hub_discovery.json, TTL 30 j            │
└─────────────────────────────────────────────────────┘
    │
    ▼  list[str] hubs  (override possible par config)
    │
[prefilter] ──► routes valides + hot zones     (inchangé)
    │
    ▼
[PHASE 1 — Calendar Picker]                    (inchangé)
    │
    ▼
[PHASE 2 — fast-flights ciblé]                 (inchangé)
    │
    ▼
┌─────────────────────────────────────────────────────┐
│  PHASE 3 — Self-transfer            [REFONTE]       │
│   collect  : set des (date, from, to) nécessaires   │
│   fetch    : async + sémaphore, 1 appel par clé     │
│   combine  : pur mémoire, testable sans réseau      │
└─────────────────────────────────────────────────────┘
    │
    ▼
[aggregator] ──► dédup + ranking               (inchangé)
```

**Ce qui ne change pas** : `models.py`, `aggregator.py`, `reporting.py`, `display.py`, `prefilter.py`, `calendar_picker_scraper.py`.

`fast_flights_patch.py` et `cache.py` reçoivent chacun un ajout strictement additif (cf. « Modules ») ; leurs comportements existants sont inchangés.

## Décisions d'architecture clés

### `SELF_TRANSFER_HUBS` devient un override, pas la source de vérité

La config garde la clé, mais sa sémantique change : `None` (défaut) → hubs calculés par Phase 0 ; liste non vide → override explicite, Phase 0 sautée. Permet de forcer un hub en debug et de reproduire l'ancien comportement sans branche de code.

### Phase 0 lit `compagnies_vues` depuis le CSV, pas d'un run live

Le signal A a besoin des compagnies déjà observées en billet unique. Les relire depuis `data/google_flights.csv` évite une dépendance circulaire (Phase 0 avant Phase 2, mais besoin des résultats de Phase 2). Au premier run le CSV est absent → `compagnies_vues = ∅` → l'écart vaut tout le réseau, ce qui est le comportement sûr : on teste tous les candidats. Les runs suivants affinent.

### Cache calqué sur `prefilter.py`, pas sur `cache.py`

`data/hub_discovery.json` avec son propre `HUB_DISCOVERY_TTL_DAYS = 30`, et une fonction de fraîcheur locale — exactement le pattern de `route_validity.json` / `ROUTE_VALIDITY_TTL_DAYS`. Raison : `cache.py::_is_cache_valid` est câblé sur `CACHE_TTL_HOURS` (24 h), inadapté à un réseau aérien qui bouge en semaines. Ne pas tordre `cache.py` pour ça.

### Filtre dur puis tri, pas une somme pondérée

Pas de `w1·a + w2·b + w3·c` : les poids seraient arbitraires et intestables. À la place :

- **Filtre (éliminatoire)** : le candidat doit avoir ≥ 1 compagnie en direct vers la destination, **et** un leg-1 sous `HUB_MAX_LEG1_PRICE` depuis au moins un aéroport de départ.
- **Tri (priorité lexicographique)** : par leg-1 le moins cher **d'abord** ; le signal B (bucketé à {0, 1} : au moins une escale observée ou aucune) ne départage qu'à prix strictement égal, en dernier recours avant le nom de la passerelle.
- **Cap** : `MAX_DISCOVERED_HUBS` (défaut 6).

Correction (revue finale de branche, finding I9) : une première version mettait B en premier critère (même bucketé). C'est l'inverse de ce que B signifie : un B élevé veut dire que Google vend **déjà** cette escale sur un billet unique (c'est exactement ce que lit `count_observed_layovers`, dans nos propres résultats round-trip), donc que le self-transfer n'y ajoute rien. B = 0 est au contraire la signature d'une compagnie non-interline — le profil même que l'écart existe pour trouver. B en premier critère fait donc évincer BCN/Level et MAD/Plus Ultra au profit des hubs d'interline de Google dès que `MAX_DISCOVERED_HUBS` serre, exactement ce que la fonctionnalité existe pour empêcher. D'où le prix en premier critère, B en pur départage d'égalité.

Lisible, tunable, et chaque étape se teste séparément.

### Extraction des escales limitée à Phase 0

Le parser d'escales alimente la pondération des hubs. Il **ne** se propage pas dans `FlightOffer`, le scoring ni le reporting dans cette itération — voir « Hors scope ». `utils.infer_layover()` et son dict `AIRLINE_HUBS` restent en place, inchangés.

### Le patch d'escales est additif et isolé

Le spec du pivot calendrier posait « `fast_flights_patch.py` strictement inchangé », pour protéger un module anti-détection difficile à faire marcher. On y déroge ici, de façon encadrée : une **troisième fonction de patch indépendante**, `patch_fast_flights_layovers()`, qui ne touche ni `patch_fast_flights_timeout()` ni `patch_fast_flights_protobuf()`.

Justification : le besoin est de récupérer un champ que `parse_response` extrait déjà du DOM puis jette (`.BbR8Ec` contient le code d'escale, le parser n'en garde que le nombre d'arrêts). Toute alternative — retenir le HTML brut, re-parser ailleurs — serait plus invasive. Le patch est additif : il enrichit `Flight` d'un attribut et laisse les champs existants intacts, donc une régression du patch dégrade le signal B sans casser le pipeline.

### Le builder passe en trois temps séparés

Le découpage collect / fetch / combine n'est pas qu'une optimisation : il rend la combinatoire de legs **testable sans réseau**, ce qui est aujourd'hui impossible (`run_self_transfer_builder` appelle le réseau au milieu de boucles imbriquées).

## Modules

### Nouveau : `scrapers/hub_discovery.py`

```python
@dataclass(frozen=True)
class DirectRoute:
    """Une liaison directe vers la destination, lue du réseau Wikipédia."""
    carrier: str        # "Plus Ultra Líneas Aéreas"
    gateway: str        # "MAD"
    seasonal: bool      # mention "seasonal" dans la cellule

@dataclass(frozen=True)
class HubCandidate:
    gateway: str
    gap_carriers: tuple[str, ...]   # compagnies de l'écart via ce hub
    observed_layovers: int          # fréquence signal B
    best_leg1_price: float
    best_leg1_from: str
```

Fonctions pures (testables sur fixtures, sans réseau) :

- `parse_destinations_table(html) -> list[tuple[str, list[str], bool]]` — `(compagnie, titres d'articles de destination, seasonal)`
- `compute_gap(network, seen_carriers) -> list[DirectRoute]`
- `rank_candidates(candidates) -> list[HubCandidate]` — filtre + tri + cap
- `normalize_carrier(name) -> str` — casefold + retrait des suffixes usuels

Fonctions réseau :

- `resolve_airport_article_async(iata) -> str | None` — chaîne Wikidata (2 appels)
- `resolve_titles_to_iata_async(titles) -> dict[str, str]` — résolution batchée (≤ 50 par appel)
- `fetch_destination_network_async(iata) -> list[DirectRoute]` — compose les trois précédentes
- `probe_leg1_prices_async(gateways, departures, probe_date) -> dict`
- `discover_hubs_async(arrival_airports, *, force_refresh=False) -> list[str]` — orchestration + cache

### Étendu : `utils.py`

`extract_layover_codes(stop_cell_text) -> list[str]` — `'1 stop\n2 hr 15 min AMS'` → `["AMS"]`.

Placé ici volontairement, et non dans `hub_discovery.py` : la fonction est consommée à la fois par `fast_flights_patch.py` et par Phase 0. Or `fast_flights_patch` doit être importé **avant** `fast_flights` (contrainte de monkey-patch, cf. `main.py:3`), donc il ne peut pas dépendre d'un module qui importe `cache.py`. `utils.py` ne tire que `config`, l'import reste sûr.

### Modifié : `scrapers/self_transfer_builder.py`

Refonte en trois passes. `build_offer_from_legs` et `try_combinations` sont **conservés tels quels** (logique métier validée) ; seule l'orchestration change.

```python
def collect_leg_queries(combos, hubs) -> set[tuple[date, str, str]]
async def fetch_legs_async(queries) -> dict[tuple, list]   # sémaphore PARALLEL_WORKERS
def combine_offers(combos, hubs, legs) -> list[FlightOffer] # pur, zéro réseau
async def run_self_transfer_builder_async(google_results, hubs) -> list[FlightOffer]
def run_self_transfer_builder(google_results, hubs=None) -> list[FlightOffer]  # wrapper sync
```

Gain attendu, chiffré sur 30 combos × 6 hubs : **1 080 recherches émises → ~470 clés uniques** (×2,3 par déduplication), puis parallélisation ×6 sur `PARALLEL_WORKERS`. Soit ~2,4 h séquentielles → ~10 min. Le cache disque one-way reste utilisé et bénéficie des deux effets.

Tracker Rich live aligné sur `ScraperTracker` / `_CalendarTracker` (barre, ETA pondéré, 10 lignes roulantes).

### Étendu : `fast_flights_patch.py`

Ajout d'une fonction indépendante, appelée à l'import comme les deux autres :

```python
def patch_fast_flights_layovers():
    """Enrichit Flight d'un attribut `layover_codes: list[str]`.

    `.BbR8Ec` contient déjà 'N stop\\n<durée> <IATA>' ; parse_response n'en
    retient que le nombre d'arrêts. Patch additif : les champs existants
    sont inchangés, seul un attribut est ajouté.
    """
```

### Étendu : `cache.py`

`_flight_obj_to_dict` sérialise `layover_codes` ; `CachedFlightObj` le relit avec `data.get("layover_codes", [])`. Rétrocompatible : les 528 fichiers de cache existants se relisent sans erreur, avec un signal B vide.

### Modifié : `config.py`

```python
# ============ PHASE 0 — HUB DISCOVERY ============
USE_HUB_DISCOVERY = True
HUB_DISCOVERY_TTL_DAYS = 30
MAX_DISCOVERED_HUBS = 6
HUB_MAX_LEG1_PRICE = 150          # € ; au-delà, la passerelle ne rentabilise pas
HUB_PROBE_DATE_OFFSET_DAYS = 30   # date témoin leg-1 = START_DATE + cet offset,
                                  # pour sonder en milieu de fenêtre plutôt qu'au bord
WIKIPEDIA_LANG = "en"             # les tables EN sont les mieux tenues

# SELF_TRANSFER_HUBS : None → calculé par Phase 0 ; liste → override explicite
SELF_TRANSFER_HUBS = None
```

### Modifié : `main.py`

Nouveaux modes, alignés sur les existants :

```
--discover-hubs    # Phase 0 seule, affiche la matrice des candidats (debug/scouting)
--force-hubs       # invalide data/hub_discovery.json et recalcule
```

`main()` insère Phase 0 avant le prefilter et passe `hubs` à `run_self_transfer_builder`. `main_self_transfer_only()` idem.

## Parsing du réseau Wikipédia

Récupération du **HTML rendu** via l'API MediaWiki (`action=parse&prop=text`), parsé avec `selectolax` — déjà présent comme dépendance transitive de fast-flights. Préféré au wikitext : pas d'expansion de templates à réimplémenter.

Structure visée : la `table.wikitable` qui suit la section « Airlines and destinations ». Colonnes `Airlines | Destinations [| Refs]`. Chaque cellule Destinations contient des `<a href="/wiki/...">` vers les articles d'aéroports.

Résolution destination → IATA, en **2 appels batchés** (et non 1 par destination) :

```
action=query&prop=pageprops&titles=A|B|C...   (≤ 50)  → wikibase_item par titre
action=wbgetentities&ids=Q1|Q2|...&props=claims        → P238 (code IATA)
```

**Spike effectué le 2026-10-07 — la structure réelle est confirmée.** Article LIM : `table.wikitable` d'en-têtes `['Airlines', 'Destinations']`, 33 lignes, 75 liens de destination uniques. Résultats :

- Les liens de destination pointent **tous** vers des articles d'aéroport. Le risque « article de ville sans P238 » que je pressentais ne s'est pas matérialisé : même `Aeroparque Jorge Newbery`, le seul titre sans « Airport », résout en `AEP`. La mitigation défensive est conservée, mais ce n'est pas un risque bloquant.
- **Les variantes de titre sont le vrai piège.** Madrid apparaît sous deux titres distincts dans la même table : `Adolfo Suárez Madrid-Barajas Airport` (trait d'union, depuis Air Europa/Iberia) et `Adolfo Suárez Madrid–Barajas Airport` (tiret demi-cadratin, depuis Plus Ultra). Les deux sont des redirections vers `Madrid–Barajas Airport`. **`redirects=1` est obligatoire** sur l'appel `pageprops`, sinon Plus Ultra et Air Europa comptent pour deux passerelles différentes et l'écart est faussé.
- Les liens de citation (`#cite_note-N`) doivent être filtrés : ne garder que les `href` commençant par `/wiki/` et sans `:`. Les titres sont URL-encodés, à passer par `unquote`.
- **Les API Wikimedia renvoient 403 sans `User-Agent` descriptif.** Non négociable.
- Chaîne validée de bout en bout, 7/7 : les deux variantes Madrid → `MAD`, Barcelone → `BCN`, Amsterdam → `AMS`, CDG → `CDG`, Aeroparque → `AEP`, Montréal → `YUL`.

Marqueur saisonnier : balisé proprement en `<b>Seasonal:</b>` dans le HTML de la cellule (2 lignes sur 33 — Air Canada, Delta). Les destinations situées après ce marqueur portent `seasonal=True`.

**Décision : pas de parsing de `begins <date>` / `ends <date>`.** Le cas existe (`United Airlines → Newark (ends 27 March 2027)`) mais une seule fois, en texte libre de format non garanti. Le coût d'un faux candidat est une sonde leg-1 inutile (~2 s) ; le coût d'un parser de dates fragile est une élimination silencieuse de hub valide. Filtre C et la recherche self-transfer elle-même sont les vrais validateurs : une passerelle dont le long-courrier n'opère pas dans la fenêtre ne produit simplement aucune offre. Le système s'autocorrige.

## Gestion des erreurs

| Situation | Comportement |
|---|---|
| Wikidata ne résout pas l'IATA | Pas de signal A pour cette destination ; Phase 0 continue sur le signal B seul |
| Article sans table « Airlines and destinations » | Idem, warning explicite |
| Destination non résolue en IATA | Ignorée, comptée, affichée dans le récap |
| Toutes les sondes leg-1 échouent | Phase 0 retourne `[]` → le builder est sauté avec un message clair, pas un crash |
| `hub_discovery.json` corrompu | Traité comme un miss (pattern `prefilter._load_validity`) |
| Réseau Wikipédia indisponible | Repli sur le cache même expiré s'il existe, sinon signal B seul |

Principe directeur, hérité du pivot calendrier : **jamais de dégradation silencieuse**. Chaque signal perdu est nommé dans la sortie.

## Tests

Fonctions pures, sur fixtures — pas de mock réseau :

1. `tests/fixtures/wikipedia_lim_destinations.html` — capture réelle de l'article LIM
   → `parse_destinations_table` : compte de routes, détection `seasonal`, cellule ville non résolue
2. `extract_layover_codes` — `'1 stop\n2 hr 15 min AMS'`, `'Nonstop'`, `'2 stops\n...MAD...BOG'`, chaîne vide
3. `compute_gap` — écart vide, écart total (premier run, `seen=∅`), compagnie vue sous un nom légèrement différent
4. `rank_candidates` — filtre prix, ordre lexicographique, cap `MAX_DISCOVERED_HUBS`
5. `collect_leg_queries` — vérifie la déduplication : N combos partageant une date_aller → 1 seule clé leg-1 par hub
6. `combine_offers` — sur legs synthétiques, reproduit les offres attendues sans réseau (couvre une logique aujourd'hui non testée)
7. Cache : save/load de `hub_discovery.json`, expiration TTL ; et **rétrocompatibilité** du cache round-trip — un fichier sans `layover_codes` se relit en `[]` sans lever

`normalize_carrier` (utilisée par `compute_gap`, point 3) : casefold + suppression des suffixes usuels (« Líneas Aéreas », « Airlines », « Air Lines »). À garder minimal et testé, **pas de fuzzy matching** — un faux positif de normalisation ferait disparaître une compagnie de l'écart, donc perdrait silencieusement un hub. En cas de doute, ne pas rapprocher.

## Ordre d'implémentation suggéré

1. ~~Spike `parse_destinations_table`~~ — **fait le 2026-10-07**, résultats intégrés ci-dessus. Reste à capturer la fixture depuis `/tmp/lim.html`.
2. `resolve_airport_article_async` + résolution batchée destination → IATA (avec `redirects=1` et `User-Agent`), avec tests.
3. `extract_layover_codes` (pur, tests) → `patch_fast_flights_layovers()` → sérialisation dans `cache.py`. Vérifier qu'un fichier de cache existant (sans le champ) se relit sans erreur.
4. `compute_gap` + `rank_candidates` (pur, tests).
5. `probe_leg1_prices_async` + `discover_hubs_async` + cache `hub_discovery.json`.
6. CLI `--discover-hubs` / `--force-hubs` + affichage Rich de la matrice candidats.
7. **Refonte builder** : `collect_leg_queries` → `fetch_legs_async` → `combine_offers`, en gardant `build_offer_from_legs` intact. Tests de dédup et de combinaison.
8. Câblage `main()` : Phase 0 → hubs → Phase 3.
9. **End-to-end** sur le Pérou : vérifier que Plus Ultra (via MAD) et/ou LEVEL (via BCN) apparaissent dans `final_ranking.csv` avec `source=self_transfer_built`. C'est le critère d'acceptation du design.

## Critère d'acceptation

Sur une fenêtre de dates future et `ARRIVAL_AIRPORTS = [LIM, CUZ, AQP]`, un run complet doit :

- produire `data/hub_discovery.json` contenant MAD **et** BCN — les deux sont dans l'écart, la découverte doit trouver les deux — **sans qu'aucun code d'aéroport de hub ne figure dans `config.py`** ;
- faire apparaître au moins une offre `source=self_transfer_built` dans `final_ranking.csv`. Via MAD ou via BCN indifféremment : que l'une des deux l'emporte dépend des prix du jour, pas du design ;
- terminer Phase 3 en moins de 20 min sur un cache froid.

## Hors scope

- **Propagation des escales réelles dans `FlightOffer`** / scoring / reporting, et retrait de `utils.infer_layover()` + `AIRLINE_HUBS`. Cohérent à terme, mais touche le modèle, le CSV, le scoring et 601 lignes de `reporting.py` — itération séparée.
- **Kiwi.com ou toute 2ᵉ source.** Adresse le résidu (Iberojet, Norse n'ont pas remonté dans les sondes), pas le cœur du problème.
- **Les optimisations de vitesse du scraping Google** : tier primp → fallback Playwright, réutilisation du browser, RPC direct `GetCalendarGrid`. Mesuré et chiffré, mais orthogonal à la couverture — sprint séparé (voir ci-dessous).
- Correction de `START_DATE` / `END_DATE` : trivial, hors design.

## Mesures acquises hors scope, à ne pas reperdre

Relevées pendant l'analyse, utiles au sprint vitesse :

- `fetch_mode="common"` (primp, zéro browser) échoue en 0,3 s parce que `fast_flights_patch.py` n'injecte les cookies CONSENT/SOCS que dans le contexte Playwright — `fast_flights.core.fetch` utilise `primp.Client` sans cookies. **Avec les cookies passés au client primp : CDG→LIM répond en 1,3 s / 71 vols, sans Chromium** (contre 2,3 s en mode `local`). CUZ/AQP restent vides en primp (résultats livrés par XHR après exécution JS) → le bon design est un tier primp avec repli Playwright.
- `fetch_with_playwright_patched` et `_stealth_browser_context` font `chromium.launch()` **à chaque appel** : un browser par route en Phase 1, par combo en Phase 2.
- `fast_flights.core.fetch` crée son client avec `verify=False`, désactivant la vérification TLS sans raison. À surcharger dans le patch.
- Les sélecteurs `.eQ35Ce` et `button[jsname="KqtnKd"]`, le patch protobuf `type=1` et le stealth **fonctionnent** (vérifié sur dates futures). Le tfs généré par fast-flights omet les champs Google 1, 2, 14, 16 ; testé avec et sans, résultats identiques — ne pas y toucher.
- Aucun test canari ne couvre les sélecteurs DOM ni la forme du RPC : une rupture Google se manifeste par « 0 résultat » silencieux.
