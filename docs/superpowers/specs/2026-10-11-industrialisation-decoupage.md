# Industrialisation — découpage en trois sous-projets

**Objectif :** passer du petit programme personnel au logiciel déployable, de
qualité industrielle, pilotable par une API .NET qui servira l'interface web.

Ce document n'est pas une spec. C'est le **découpage** et le registre des
arbitrages pris le 2026-10-11 pendant le brainstorming, avant que la spec du
sous-projet 1 soit écrite. Chaque sous-projet aura ensuite son cycle spec →
plan → implémentation.

---

## État des lieux, mesuré

Ce qui justifie le chantier, en chiffres relevés sur l'arbre au 2026-10-11
(16 276 lignes de Python, 470 tests verts).

**Ce qui marche bien, et qu'il ne faut pas casser.** L'architecture en phases
(0 hubs → 1 calendrier → 2 fast-flights ciblé → 3 self-transfer → 4 panneau)
est saine, avec la séparation acquisition/décision tenue et documentée. La
discipline de dégradation est inhabituellement bonne : dix drapeaux
d'avertissement uniques par process, un par cause, qui ne se consomment
jamais entre eux ; un jeu de valeurs d'`enrichment_stage` documenté avec la
règle « l'interface traduit, elle n'a pas à deviner ». L'injection de
transport (`fetch=`) rend le réseau testable.

**Et surtout : le cœur rend déjà des objets.** `aggregate_and_rank` retourne
une liste de `FlightOffer`. Seules les fonctions `main_*` impriment et
écrivent du CSV. L'industrialisation est donc un travail de **bords**, pas
une réécriture.

**Ce qui bloque.**

| constat | mesure |
|---|---|
| `config.py` lu de deux façons incompatibles | 25 `from config import X` (figés) contre 27 `config.X` (tardifs) ; **3 fichiers de production utilisent les deux** : `main.py`, `utils.py`, `scrapers/booking_enrichment.py` |
| Le point d'entrée n'accepte aucune valeur | `main.py` compare `sys.argv[1]` à onze chaînes ; aucun `argparse`, donc aucun paramètre exprimable sans éditer un fichier |
| La sortie est du texte pour un œil humain | 260 `print()` hors tests ; progression, avertissements et résultats entrelacés |
| `FlightOffer` plié au CSV | 38 champs plats, dont 5 champs de présentation et 5 sérialisations maison de sous-structures — `segments_facts` contient du JSON dans une colonne CSV |
| Les phases communiquent par fichiers | `--google-only` recharge l'autre moitié depuis un CSV, ce qui rend `max_observed_discount` dénué de sens (dérive mesurée à +12 % en deux heures) |
| Les paramètres d'un seul voyage sont compilés | `START_DATE = date(2027, 4, 28)`, cinq aéroports de départ, et jusqu'aux coûts d'essence et de parking de l'auteur |

Deux constats de l'audit initial se sont révélés **faux** à la vérification,
et sont consignés pour qu'on ne les reprenne pas : `display.py` et
`reporting.py` ne se recouvrent pas, ils sont en couches (`display` fournit
la console `rich`, `reporting` compose par-dessus) ; et les `debug_*.py` ne
sont pas du code mort, leurs « références » sont leurs propres chaînes
d'usage.

---

## La décision d'architecture qui commande tout le reste

**Comment l'API .NET déclenche-t-elle un run ?** La contrainte est une
mesure, pas une préférence : **un scrape dure des heures**. Rien de
synchrone ne tient.

**Décision : la base de données sert de file de travaux.** Le .NET écrit une
ligne de recherche ; un worker Python long la réclame avec
`SELECT … FOR UPDATE SKIP LOCKED` ; résultats et progression s'écrivent dans
la même base, que le .NET relit pour l'interface.

*Pourquoi* : une seule pièce d'infrastructure, alors que la base arrive de
toute façon pour l'historique de prix ; `SKIP LOCKED` est une file de
production éprouvée ; la reprise après redémarrage est native ; l'état des
travaux s'inspecte en SQL.

**Écartées, et pourquoi :**

- **Le .NET engendre le process.** Le pod de l'API devrait surveiller un
  enfant vivant des heures ; un redémarrage (déploiement, éviction, OOM d'un
  voisin) tue le run sans trace. Pas de reprise, pas de contre-pression, et
  l'image de l'API devrait embarquer Python, Playwright et Firefox.
- **gRPC.** Le run durant des heures, aucun appel ne peut être synchrone : il
  faudrait un `StartSearch` rendant un identifiant puis du streaming ou du
  polling — c'est-à-dire reconstruire un système de travaux *à l'intérieur*
  de gRPC, plus la gestion de cycle de vie et de concurrence.
- **Courtier de messages** (NATS, RabbitMQ). Le plus conventionnel à
  l'échelle, mais une pièce d'infrastructure de plus à déployer, surveiller
  et sauvegarder pour une application essentiellement mono-tenant.

**Second choix sérieux, si la base comme file montre ses limites :** un **Job
Kubernetes par recherche**, créé par le .NET via l'API k8s. Isolation et
limites de ressources par run, logs vers Loki sans rien faire ; au prix du
RBAC côté .NET et du nettoyage des Jobs terminés.

**Conséquence qui débloque le reste :** dans les trois topologies, les
paramètres arrivent au process Python sous forme d'**objet sérialisé** — ligne
de base, payload de message, fichier monté — et jamais sous forme de ligne de
commande composée par le .NET. Le choix de topologie ne bloque donc pas le
sous-projet 1. Mais il change la nature du fichier de recherche : c'est le
**contrat d'interface** avec le .NET, pas une commodité de CLI.

---

## Le contrat d'entrée

Le fichier de recherche n'est pas une commodité de ligne de commande : c'est
l'interface avec l'API .NET, et il est versionné dès la v1.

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

**Les jours sont des noms, et c'est une décision de correction.** Aujourd'hui
`ALLOWED_DEPARTURE_WEEKDAYS = [2, 3, 4, 5]` suit `date.weekday()` en Python :
**lundi = 0**. Or `System.DayOfWeek` en .NET vaut **dimanche = 0**. Un contrat
transportant des entiers décalerait tous les jours autorisés d'une case, **en
silence** : les deux côtés trouveraient leurs valeurs parfaitement légales, et
aucune validation ne pourrait l'attraper. Le programme rendrait simplement des
résultats pour les mauvais jours — un bug qui survit des mois parce qu'il ne
casse rien. Des noms rendent l'erreur impossible, et la conversion vers
l'index Python vit en un seul endroit, testable.

**Nommage en anglais, des deux côtés.** Le contrat et `SearchParams` sont en
anglais. Les 38 champs français de `FlightOffer` (`prix_billet`, `duree_min`,
`escale`…) migrent vers l'anglais **au sous-projet 3**, porté par la création
du schéma de base : renommer est gratuit au moment où l'on définit des
colonnes, alors que ce serait un commit de pur brassage fait séparément.

---

## Sous-projet 1 — Paramètres de recherche et contrat d'entrée

**Livre :**

- Suppression du coût d'acheminement : `DEPARTURE_AIRPORTS_COST`,
  `ARRIVAL_AIRPORTS_TRANSPORT_COST`, les helpers `get_transport_cost` /
  `get_arrival_transport_cost`, les champs `transport_cost` /
  `arrival_transport_cost` de `FlightOffer`, et les deux termes
  correspondants de `calculate_score`.
- Suppression de `prix_total`.
- `SearchParams` : dataclass **immuable**, **onze champs obligatoires**,
  **aucun défaut**, validation à la construction.
- Le **contrat sérialisé** : schéma JSON nommé et versionné dès la v1, conçu
  comme l'interface avec le .NET.
- Un adaptateur ligne de commande par-dessus : `--recherche fichier.json`
  pour l'usage répété, drapeaux individuels pour le complément et la
  surcharge. Les deux chemins construisent le même objet validé.
- Codes de sortie non nuls sur paramètres invalides.
- Consolidation du filtrage dispersé en quatre endroits, propagation
  explicite de l'objet, `config.py` réduit au déploiement.
- Suppression des quatre `debug_*.py`.

**Pourquoi en premier :** il *rétrécit* le modèle de données. Concevoir un
schéma de base qui hérite de trois colonnes mortes serait payer l'erreur deux
fois, à la création puis à la migration.

**Diffère :** la fonction appelable, le résultat structuré, le retrait du
classement de `stdout`.

## Sous-projet 2 — Frontière appelable

**Livre :** `run_search(params) → RunResult` comme unique point d'appel —
exactement ce que le worker appellera. Résultat structuré. **Canal de
progression structuré.** Retrait du classement de `stdout`. Effondrement des
onze modes ad hoc de `main.py`.

**Dépend de 1** : il faut savoir quels paramètres existent.

## Sous-projet 3 — Base de données

**Livre :** le schéma (recherches, runs, offres, progression, historique de
prix), la boucle de worker avec `SKIP LOCKED`, l'adaptateur ligne →
`SearchParams`, le remplacement du CSV comme médium entre phases, et la
**migration des 38 champs de `FlightOffer` vers l'anglais** — portée ici parce
que le renommage est gratuit au moment de définir les colonnes.

**Dépend de 1** (jeu de champs figé) **et de 2** (un run a une identité et
rend un résultat structuré).

**Hors périmètre des trois :** l'API .NET et l'interface web. Elles se
construisent après le sous-projet 3, ou en parallèle contre le contrat
documenté au sous-projet 1.

---

## Arbitrages pris, avec leur raison

Ce sont eux qui se perdent le plus vite.

1. **Seuls les paramètres de recherche deviennent des arguments.** Le réglage
   technique (throttle, workers, timeouts, TTL) et les drapeaux de phase
   (`USE_*`) restent du déploiement. Une interface n'a aucune raison
   d'exposer `PARALLEL_WORKERS` à un utilisateur.

2. **Le coût d'acheminement est supprimé, pas paramétré.** En choisissant ses
   aéroports de départ, l'utilisateur déclare déjà qu'ils sont à sa portée.
   *Conséquence à assumer* : le coût entrait dans `calculate_score`
   (`utils.py:252-258`), donc **les offres seront réellement reclassées** —
   BVA (110 €) et CRL (280 €), aujourd'hui séparés de 170 € dans le score,
   seront à égalité. Les classements enregistrés avant et après ne sont pas
   comparables.

3. **`prix_total` est supprimé.** Les deux termes retirés, il valait
   exactement `prix_billet`. 22 de ses 24 lectures sont dans `reporting.py`,
   qui disparaît au sous-projet 2.

4. **Aucune recherche par défaut.** Les valeurs du voyage de l'auteur
   quittent le dépôt au lieu d'être rétrogradées en défauts. Un paramètre
   obligatoire manquant est une erreur, avec code de sortie non nul. Un
   logiciel industriel ne porte pas les paramètres d'un utilisateur dans son
   code source et ne devine pas ce qu'on ne lui a pas dit.

5. **Correction structurelle de `config.py`, pas correction de convention.**
   Les 25 sites d'import sont en jeu dans les deux cas ; le faire
   structurellement les touche **une fois** au lieu de deux. Le double mode de
   lecture est le symptôme d'un module servant à la fois de table de valeurs
   et de variable globale mutable — les tests dépendent de sa mutabilité, le
   code de production des deux.

6. **Propagation par paramètre explicite, avec consolidation du filtrage.**
   Les critères de filtrage sont aujourd'hui appliqués en quatre endroits
   (`aggregator.filter_flights_by_config`,
   `calendar_picker_scraper.filter_and_select_top_n`, et en ligne dans
   `fast_flights_scraper` et `self_transfer_builder`). Faire descendre l'objet
   est l'occasion de **réduire** le nombre de sites de lecture : les critères
   vivent une fois sur l'objet (`accepte_prix`, `accepte_duree`,
   `accepte_dates`), les formes restent où elles sont parce qu'elles diffèrent
   réellement.

7. **Le sous-projet 1 embarque un chemin d'entrée.** Sans défauts et sans
   analyse d'arguments, le dépôt serait **non exécutable entre les
   sous-projets 1 et 2**. La frontière a donc bougé : `argparse` descend en 1,
   et le sous-projet 2 garde la vraie frontière de service.

8. **Le contrat JSON est versionné dès la v1.** Un contrat entre deux dépôts
   qui ne porte pas son numéro de version se casse en silence au premier ajout
   de champ.

9. **La progression n'est pas supprimée, elle change de canal.** Le
   *classement* quitte `stdout` — l'interface joue ce rôle. Mais parmi les 260
   `print()` il y a la **progression**, et avec un run de plusieurs heures
   c'est ce dont l'interface aura le plus besoin : un utilisateur qui attend
   deux heures devant une page vide est un bug. Elle passe donc de `stdout` à
   des lignes de progression en base.

10. **Les quatre `debug_*.py` sont supprimés**, récupérables dans git. Ils
    lisent les globales de config, donc ils devraient être retouchés dans ce
    chantier ; le registre garde une décision (F4) où l'un d'eux a forcé une
    correction pendant un refactor précédent ; et leur fonction est
    aujourd'hui mieux assurée par des sondes jetables.

11. **Nommage en anglais, contrat compris.** Le contrat et `SearchParams`
    naissent en anglais ; `FlightOffer` migre au sous-projet 3, porté par la
    création du schéma. Évite une couche de traduction, et donc un endroit de
    plus où un nom peut diverger entre les deux dépôts.

12. **Les jours de semaine voyagent en noms, pas en entiers.** Python compte
    lundi = 0 (`date.weekday()`), .NET dimanche = 0 (`System.DayOfWeek`). Des
    entiers décaleraient tout d'une case sans qu'aucune validation ne puisse
    le voir.

### Frontière entre recherche et déploiement

Règle retenue : **un paramètre de recherche est ce qu'un utilisateur
choisit ; un réglage de déploiement est ce que la réalité impose.**

**Dans `SearchParams` (11 champs, en anglais) :** `start_date`, `end_date`,
`durations`, `departure_weekdays`, `return_weekdays`, `departure_airports`,
`arrival_airports`, `max_duration_hours`, `min_price`, `max_price`,
`baggage`.

**Hors de l'objet, avec leur raison :**

- `BAGGAGE_CABIN_COST_ONE_WAY` / `CHECKED` (20 €/35 €) — des **estimations de
  marché**, pas des choix. L'utilisateur choisit s'il emporte une soute, pas
  ce qu'elle coûte.
- `MIN_LAYOVER_HOURS_CABIN` / `CHECKED` (2,5 h / 4 h) — une **contrainte
  d'exploitation aéroportuaire** documentée dans `config.py` (« le tapis, le
  dépôt, et le couperet d'enregistrement du second billet à T−60 »), pas une
  préférence. Déjà dérivées de `bagage`, donc l'objet les détermine
  indirectement.
- `COST_PER_HOUR_OVER_REF`, `DURATION_REFERENCE_HOURS`,
  `COST_PER_EXTRA_STOP`, `SELF_TRANSFER_PENALTY` — **la zone la plus
  discutable** : ce sont de vraies préférences (« combien vaut une heure de
  trajet pour toi »). Laissées en déploiement par YAGNI, mais ce sont les
  premières candidates si l'interface propose un jour un curseur
  « privilégier le prix / la rapidité ».

---

## Pièges relevés, à traiter dans le sous-projet concerné

- **`calculate_score` perd deux arguments.** Ses paramètres `dep_airport` et
  `arrival_airport` ne servent **qu'aux deux recherches de coût
  d'acheminement**. Les retirer rend les deux arguments morts : la signature
  passe de sept à cinq paramètres, et la fonction cesse de dépendre de
  l'aéroport. Une suppression de fonctionnalité qui *simplifie* une signature
  au lieu d'y ajouter un objet. (Sous-projet 1.)

- **`load_flights_from_csv` doit ignorer les colonnes inconnues.** Il fait
  `FlightOffer(**row)`, donc il passe *toutes* les colonnes en arguments
  nommés. Retirer trois champs ne casse pas la lecture d'un CSV qui les
  *manque* — les défauts de dataclass couvrent ça, et un test l'épingle. Mais
  ça casse la lecture d'un CSV qui les **contient** :
  `TypeError: unexpected keyword argument 'transport_cost'`. Or tous les CSV
  de `data/` les contiennent, et `--from-csv` est un vrai flux de travail.
  (Sous-projet 1.)

- **`test_offer_persistence.py` teste le round-trip CSV**, dont la
  rétrocompatibilité des colonnes. Il n'existe aucune persistance aujourd'hui,
  et ce fichier est précisément ce qu'une base de données rendra caduc.
  (Sous-projet 3.)

- **Les cinq champs de `FlightOffer` qui empaquettent des sous-structures en
  chaînes** (`segments`, `segments_facts` qui contient du JSON,
  `segments_retour`, `booking_options`, `legs_detail`) existent parce que le
  CSV est le médium. Ils doivent redevenir des structures réelles quand la
  base arrive. (Sous-projet 3.)

- **`booking_panel.py` dépasse 1 700 lignes** et mélange le `tfs`, l'index de
  segments, les liens d'offres et le panneau. Découpe déjà différée avant ce
  chantier ; sans rapport avec l'industrialisation, à ne pas y mélanger.

---

## Standard de qualité attendu

Celui déjà en vigueur dans le dépôt, et qui ne baisse pas : chaque test
nouveau prouvé par **mutation ciblée** avec restauration vérifiée au `cmp` ;
commentaires portant la **mesure** qui justifie une constante ; un drapeau
d'avertissement par cause, unique par process, qui n'en consomme aucun
autre ; validation avant toute dépense réseau ; et aucune dégradation
silencieuse — si le programme rend moins que ce qu'il pourrait, il le dit.
