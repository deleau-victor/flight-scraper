# Industrialisation — modèle de voyage et découpage

**Objectif :** passer du petit programme personnel au logiciel déployable, de
qualité industrielle, pilotable par une API .NET qui servira l'interface web.

Ce document n'est pas une spec. C'est le **modèle de domaine**, le **découpage**
et le registre des arbitrages, tenus à jour pendant la conception. Chaque
sous-projet a ensuite son cycle spec → plan → implémentation.

> **Révisé le 2026-10-17.** La première version de ce document, et la spec qui
> en découlait, encodaient l'aller-retour dans la forme même du contrat
> (`start_date` + `end_date` + `durations` + `return_weekdays`). Le propriétaire
> a signalé que le produit doit aussi couvrir l'aller simple et le
> multi-destinations — un voyage composé, par exemple
> `CDG → YUL → 3 jours → YUL → LIM → 20 jours → LIM → CDG`. Ce n'était pas
> réparable en marge : aucune clé ajoutée ne rend un tel voyage exprimable
> dans ce contrat. Le modèle de voyage ci-dessous remplace cette forme, et la
> spec du sous-projet 1 a été réécrite dessus.

---

## 1. Le modèle de voyage

**Un voyage est une suite ordonnée de tronçons.** Chaque tronçon porte ses
**ensembles** d'origines et de destinations — c'est ce qui permet d'explorer
plusieurs aéroports — et le **séjour** à sa destination avant le tronçon
suivant. Le dernier tronçon n'a pas de séjour.

Seule la fenêtre du **premier** vol est absolue. Les dates des tronçons
suivants se déduisent par cumul des séjours, et leur contrainte de jour de
semaine filtre la date ainsi calculée.

| forme | tronçons |
|---|---|
| aller simple | 1 — `CDG,ORY → LIM` |
| aller-retour | 2 — `CDG,ORY → LIM` (21-27 nuits), puis `LIM → CDG,ORY` |
| multi-destinations | 3 — `CDG → YUL` (3 nuits), `YUL → LIM` (20 nuits), `LIM → CDG` |

**Ce qui reste global**, parce que ça ne dépend d'aucun tronçon : `min_price`
et `max_price` (sur le total du voyage), `max_duration_hours` (sur chaque vol
pris isolément), et `baggage`.

### Pourquoi ce modèle, et pas un autre

Les onze paramètres actuels **sont exactement un voyage à deux tronçons dont
le second est le miroir du premier** : `departure_airports` et
`arrival_airports` sont les ensembles du tronçon 1, `durations` est son
`nights`, `return_weekdays` est le `weekdays` du tronçon 2, et les
destinations du tronçon 2 sont les origines du tronçon 1. Rien n'est perdu,
rien n'est inventé — l'aller-retour cesse d'être une forme privilégiée pour
devenir un cas à deux tronçons.

`CalendarCell` se généralise de la même façon : une cellule porte **un tuple
de dates, une par tronçon**. Deux dates pour un aller-retour, une seule pour
un aller simple — la « ligne au lieu d'une matrice » sort du modèle au lieu
d'être un cas spécial.

### Continuité et voyages à mâchoire ouverte

Les origines du tronçon *N* doivent être un **sous-ensemble** des destinations
du tronçon *N−1* : on repart d'où l'on est arrivé. Le sous-ensemble (et non
l'égalité) permet d'écrire « j'arrive à LIM, CUZ ou AQP, mais je ne reviens
que de LIM ».

**Limite assumée de la V1 :** la recherche appariera le **même aéroport** d'un
tronçon au suivant, comme aujourd'hui. Le modèle *exprime* un voyage à mâchoire
ouverte — arriver à LIM, repartir de CUZ — mais la V1 ne le cherchera pas. À
noter que la suppression du coût d'acheminement rend cette forme plus
défendable qu'avant : plus rien ne prétend chiffrer le trajet terrestre entre
les deux.

### Ce que la couche basse sait déjà faire

Bonne nouvelle inattendue : **la réservation est déjà générale.** `build_tfs`
prend une *liste* de `TfsLeg`, `format_segment_refs` porte trois niveaux
d'imbrication (billets → tronçons → segments), et le constructeur
self-transfer assemble déjà des itinéraires à quatre billets. L'exemple YUL est
structurellement le même objet qu'un self-transfer — N billets avec des trous —
à ceci près que le trou est *voulu* et dure trois jours au lieu d'être subi et
minimisé à deux heures.

C'est la couche de **recherche** qui est aller-retour seule, à trois niveaux :

```python
CalendarCell(date_aller, date_retour, dep, arrival, prix)   # croisement 2-D
combos = (aller, retour, durée, dep, arrival)               # 5-uplet
FlightOffer(depart_date, retour_date, nuits, from_airport, to_airport)
```

---

## 2. Le contrat d'entrée

Le fichier de recherche n'est pas une commodité de ligne de commande : c'est
l'interface avec l'API .NET, et il est versionné dès la v1.

```json
{
  "contract": "search/v1",
  "departure_window": { "from": "2027-04-28", "to": "2027-05-21" },
  "legs": [
    {
      "from": ["CDG", "ORY", "BVA", "CRL", "BRU"],
      "to": ["LIM", "CUZ", "AQP"],
      "weekdays": ["wed", "thu", "fri", "sat"],
      "nights": [21, 22, 23, 24, 25, 26, 27]
    },
    {
      "from": ["LIM", "CUZ", "AQP"],
      "to": ["CDG", "ORY", "BVA", "CRL", "BRU"],
      "weekdays": ["fri", "sat", "sun", "mon"]
    }
  ],
  "max_duration_hours": 30,
  "min_price": 200,
  "max_price": 5000,
  "baggage": "checked"
}
```

Un aller simple est un `legs` à un seul élément, sans `nights`. Le
multi-destinations est un `legs` à trois éléments ou plus. `nights` sur le
dernier tronçon est une erreur : il n'a pas de sens.

Aucune clé n'a de valeur par défaut, et une clé inconnue est une **erreur**,
pas un avertissement : sur un contrat entre deux dépôts, une clé que le
lecteur ignore est presque toujours une clé que l'écrivain croyait prise en
compte.

**Les jours sont des noms, et c'est une décision de correction.**
`date.weekday()` en Python compte lundi = 0 ; `System.DayOfWeek` en .NET compte
dimanche = 0. Un contrat transportant des entiers décalerait tous les jours
autorisés d'une case **en silence** — les deux côtés trouveraient leurs valeurs
parfaitement légales, aucune validation ne pourrait l'attraper, et le programme
rendrait simplement des résultats pour les mauvais jours. Un bug qui survit des
mois parce qu'il ne casse rien. La conversion nom → index Python vit dans une
seule table testée.

**Nommage en anglais des deux côtés.** Le contrat et l'objet de paramètres sont
en anglais. Les 38 champs français de `FlightOffer` (`prix_billet`,
`duree_min`, `escale`…) migrent vers l'anglais au sous-projet 4, porté par la
création du schéma de base : renommer est gratuit au moment où l'on définit des
colonnes, alors que ce serait un commit de pur brassage fait séparément.

---

## 3. La topologie d'intégration

**Comment l'API .NET déclenche-t-elle un run ?** La contrainte est une mesure,
pas une préférence : **un scrape dure des heures**. Rien de synchrone ne tient.

**Décision : la base de données sert de file de travaux.** Le .NET écrit une
ligne de recherche ; un worker Python long la réclame avec
`SELECT … FOR UPDATE SKIP LOCKED` ; résultats et progression s'écrivent dans la
même base, que le .NET relit pour l'interface.

*Pourquoi* : une seule pièce d'infrastructure, alors que la base arrive de
toute façon pour l'historique de prix ; `SKIP LOCKED` est une file de
production éprouvée ; la reprise après redémarrage est native ; l'état des
travaux s'inspecte en SQL.

**Écartées, et pourquoi :**

- **Le .NET engendre le process.** Le pod de l'API devrait surveiller un enfant
  vivant des heures ; un redémarrage (déploiement, éviction, OOM d'un voisin)
  tue le run sans trace. Pas de reprise, pas de contre-pression, et l'image de
  l'API devrait embarquer Python, Playwright et Firefox.
- **gRPC.** Le run durant des heures, aucun appel ne peut être synchrone : il
  faudrait un `StartSearch` rendant un identifiant puis du streaming ou du
  polling — c'est-à-dire reconstruire un système de travaux *à l'intérieur* de
  gRPC, plus la gestion de cycle de vie et de concurrence.
- **Courtier de messages** (NATS, RabbitMQ). Le plus conventionnel à l'échelle,
  mais une pièce d'infrastructure de plus à déployer, surveiller et sauvegarder
  pour une application essentiellement mono-tenant.

**Second choix sérieux**, si la base comme file montre ses limites : un **Job
Kubernetes par recherche**, créé par le .NET via l'API k8s. Isolation et limites
de ressources par run, logs vers Loki sans rien faire ; au prix du RBAC côté
.NET et du nettoyage des Jobs terminés.

**Conséquence qui débloque le reste :** dans les trois topologies, les
paramètres arrivent au process Python sous forme d'**objet sérialisé** — ligne
de base, payload de message, fichier monté — et jamais sous forme de ligne de
commande composée par le .NET. Le choix de topologie ne bloque donc pas le
sous-projet 1, mais il fixe la nature du contrat.

---

## 4. État des lieux, mesuré

Relevé sur l'arbre au 2026-10-11 : 16 276 lignes de Python, 470 tests verts.

**Ce qui marche bien, et qu'il ne faut pas casser.** L'architecture en phases
(0 hubs → 1 calendrier → 2 fast-flights ciblé → 3 self-transfer → 4 panneau)
est saine, avec la séparation acquisition/décision tenue et documentée. La
discipline de dégradation est inhabituellement bonne : dix drapeaux
d'avertissement uniques par process, un par cause, qui ne se consomment jamais
entre eux ; un jeu de valeurs d'`enrichment_stage` documenté avec la règle
« l'interface traduit, elle n'a pas à deviner ». L'injection de transport
(`fetch=`) rend le réseau testable.

**Et surtout : le cœur rend déjà des objets.** `aggregate_and_rank` retourne une
liste de `FlightOffer`. Seules les fonctions `main_*` impriment et écrivent du
CSV. L'industrialisation est donc un travail de **bords**, pas une réécriture.

**Ce qui bloque.**

| constat | mesure |
|---|---|
| Le modèle de voyage est aller-retour seul | `CalendarCell`, les combos et `FlightOffer` ne peuvent porter qu'un aller et un retour |
| `config.py` lu de deux façons incompatibles | 25 `from config import X` (figés) contre 27 `config.X` (tardifs) ; **3 fichiers de production utilisent les deux** : `main.py`, `utils.py`, `scrapers/booking_enrichment.py` |
| Le point d'entrée n'accepte aucune valeur | `main.py` compare `sys.argv[1]` à onze chaînes ; aucun `argparse`, donc aucun paramètre exprimable sans éditer un fichier |
| La sortie est du texte pour un œil humain | 260 `print()` hors tests ; progression, avertissements et résultats entrelacés |
| `FlightOffer` plié au CSV | 38 champs plats, dont 5 de présentation et 5 sérialisations maison de sous-structures — `segments_facts` contient du JSON dans une colonne CSV |
| Les phases communiquent par fichiers | `--google-only` recharge l'autre moitié depuis un CSV, ce qui rend `max_observed_discount` dénué de sens (dérive mesurée à +12 % en deux heures) |
| Les paramètres d'un seul voyage sont compilés | `START_DATE = date(2027, 4, 28)`, cinq aéroports de départ, et jusqu'aux coûts d'essence et de parking de l'auteur |

Deux constats de l'audit initial se sont révélés **faux** à la vérification, et
sont consignés pour qu'on ne les reprenne pas : `display.py` et `reporting.py`
ne se recouvrent pas, ils sont en couches (`display` fournit la console `rich`,
`reporting` compose par-dessus) ; et les `debug_*.py` ne sont pas du code mort,
leurs « références » sont leurs propres chaînes d'usage.

---

## 5. Les cinq sous-projets

### Sous-projet 1 — Modèle de voyage, contrat et paramètres

Le modèle à N tronçons, le contrat `search/v1`, l'objet de paramètres immuable
et validé, l'adaptateur de ligne de commande, les codes de sortie. Suppression
du coût d'acheminement et de `prix_total`. Consolidation du filtrage dispersé
en quatre endroits, propagation explicite, `config.py` réduit au déploiement,
suppression des quatre `debug_*.py`.

**Implémente** l'aller-retour, exprimé comme un voyage à deux tronçons.
**Exprime mais refuse**, par une erreur nommée : l'aller simple (sous-projet 2)
et le multi-destinations (sous-projet 5).

**Pourquoi en premier :** il rétrécit le modèle de données *et* fixe le
contrat. Concevoir un schéma de base qui hérite de trois colonnes mortes et
d'une forme aller-retour serait payer l'erreur deux fois.

### Sous-projets 1bis et 1ter — insérés le 2026-10-17, après le premier run réseau

Le run d'intégration du sous-projet 1 a révélé deux défauts que le découpage
d'origine ne pouvait pas prévoir, puisqu'aucun run complet n'avait eu lieu.
Ils **passent devant l'aller simple** : l'un fausse les prix que l'outil
rend, l'autre consomme 89 % des timeouts du run. Livrer une généralisation
du modèle avant de corriger des prix faux serait servir plus vite une
réponse fausse.

**1bis — Self-transfer en aller-retour par tronçon.** Spec écrite :
[2026-10-17-self-transfer-aller-retour-design.md](2026-10-17-self-transfer-aller-retour-design.md).
Chercher en aller simple pénalise sélectivement les compagnies classiques,
qui appliquent une lourde surtaxe unidirectionnelle. La méthode sélectionne
donc à rebours de l'arbitrage cherché : l'offre la moins chère sortait à
1233 € contre 550-600 € atteignables, et Plus Ultra était absent des
résultats. Le long-courrier passe en aller-retour, le court-courrier garde
ses allers simples panachés.

**1ter — Source de routes et d'horaires.** Détaillé en §9 de la spec ci-dessus.
La Phase 0 confond « quelles routes existent » (topologie, qui change aux
saisons IATA) et « combien coûtent-elles » (prix, qui change à l'heure), et
répond à la première en payant le prix de la seconde — 176 sondes tarifaires
pour découvrir une topologie, avec 52 % d'échec. Décision prise : une API
d'horaires payante dédiée, et non un scraping de FlightRadar24, dont
l'éditeur vend précisément ces données.

**1quater — Enrichissement complet et liens OTA.** Spec écrite :
[2026-10-17-enrichissement-complet-design.md](2026-10-17-enrichissement-complet-design.md).
Le dernier run n'a enrichi que 8 offres sur 55, soit 15 %, alors que
l'enrichissement est ce qui permet de CLASSER : comparer des prix remisés à
des prix affichés rend le classement faux par construction. Quatre causes —
la coupe top-25 qui écarte 30 offres, 6 chaînes de segments tronquées, 4
timeouts, et 7 offres self-transfer déjà corrigées. S'y ajoute une capacité
nouvelle : la capture des liens OTA, qui n'existent nulle part dans le DOM
et ne s'obtiennent qu'en cliquant.

**Pourquoi 1quater avant 1ter :** celui-ci porte la valeur du produit —
trouver le meilleur prix — là où la source d'horaires porte sa vitesse. Un
outil lent qui trouve les bons prix vaut mieux qu'un outil rapide qui les
rate.

**Pourquoi 1bis avant 1ter :** si la Phase 0 cesse de sonder les prix, le
constructeur self-transfer devient seul juge du coût. Il faut donc qu'il
cherche juste avant qu'on lui retire son garde-fou tarifaire.

### Sous-projet 2 — Aller simple

Le calendrier à une dimension (Google l'offre : c'est une ligne de prix par
date, pas une matrice), le tronçon unique dans la génération de combinaisons,
et le retour optionnel dans `FlightOffer`.

**Pourquoi juste après :** un modèle général dont un seul cas est implémenté
est un modèle **non vérifié**. C'est la deuxième forme qui prouve qu'il
généralise, et mieux vaut le découvrir sur un aller simple — petit et
démontrable — qu'en construisant un schéma de base dessus.

### Sous-projet 3 — Frontière appelable

`run_search(params) → RunResult` comme unique point d'appel — exactement ce que
le worker appellera. Résultat structuré. **Canal de progression structuré.**
Retrait du classement de `stdout`. Effondrement des onze modes ad hoc.

### Sous-projet 4 — Base de données

Le schéma (recherches, runs, offres, progression, historique de prix), la
boucle de worker avec `SKIP LOCKED`, l'adaptateur ligne → paramètres, le
remplacement du CSV comme médium entre phases, et la **migration des 38 champs
de `FlightOffer` vers l'anglais**.

Arrive quand **deux** formes de voyage sont réelles : son schéma est donc conçu
sur des faits et non sur une généralité supposée.

### Sous-projet 5 — Multi-destinations (reporté)

**Trop lourd pour la V1**, et ce n'est pas un paramètre : c'est une **seconde
stratégie de recherche**. Toute la vitesse de ce scraper vient de la matrice
calendaire, qui trouve les couples de dates pas chers avant de cibler
fast-flights sur le top-N. Google n'offre pas de matrice pour du
multi-destinations : il faudra inventer l'exploration.

Le modèle et le contrat l'expriment dès la v1, et le pipeline le refuse par une
erreur nommée. **On ne lui ferme pas la porte.**

**Hors périmètre des cinq :** l'API .NET et l'interface web, qui se construisent
après le sous-projet 4, ou en parallèle contre le contrat documenté en 1.

---

## 6. Arbitrages pris, avec leur raison

Ce sont eux qui se perdent le plus vite.

1. **Un voyage est une suite de tronçons**, et l'aller-retour n'est qu'un cas à
   deux tronçons. Les onze paramètres actuels s'y projettent exactement, donc
   le modèle ne perd rien.

2. **La V1 implémente l'aller-retour puis l'aller simple ; le
   multi-destinations est exprimable mais refusé.** Un refus **nommé**, pas un
   plantage : l'interface peut l'afficher comme « pas encore ».

3. **Seuls les paramètres de recherche deviennent des arguments.** Le réglage
   technique (throttle, workers, timeouts, TTL) et les drapeaux de phase
   (`USE_*`) restent du déploiement. Une interface n'a aucune raison d'exposer
   `PARALLEL_WORKERS` à un utilisateur.

4. **Le coût d'acheminement est supprimé, pas paramétré.** En choisissant ses
   aéroports de départ, l'utilisateur déclare déjà qu'ils sont à sa portée.
   *Conséquence à assumer* : le coût entrait dans `calculate_score`
   (`utils.py:252-258`), donc **les offres seront réellement reclassées** —
   BVA (110 €) et CRL (280 €), aujourd'hui séparés de 170 € dans le score,
   seront à égalité. Les classements enregistrés avant et après ne sont pas
   comparables, et aucun test ne peut le rattraper.

5. **`prix_total` est supprimé.** Les deux termes retirés, il valait exactement
   `prix_billet`. 22 de ses 24 lectures sont dans `reporting.py`, qui disparaît
   au sous-projet 3.

6. **Aucune recherche par défaut.** Les valeurs du voyage de l'auteur quittent
   le dépôt au lieu d'être rétrogradées en défauts. Un paramètre obligatoire
   manquant est une erreur, avec code de sortie non nul. Un logiciel industriel
   ne porte pas les paramètres d'un utilisateur dans son code source et ne
   devine pas ce qu'on ne lui a pas dit.

7. **Correction structurelle de `config.py`, pas correction de convention.** Les
   25 sites d'import sont en jeu dans les deux cas ; le faire structurellement
   les touche **une fois** au lieu de deux. Le double mode de lecture est le
   symptôme d'un module servant à la fois de table de valeurs et de variable
   globale mutable — les tests dépendent de sa mutabilité, le code de
   production des deux.

8. **Propagation par paramètre explicite, avec consolidation du filtrage.** Les
   critères sont aujourd'hui appliqués en quatre endroits
   (`aggregator.filter_flights_by_config`,
   `calendar_picker_scraper.filter_and_select_top_n`, et en ligne dans
   `fast_flights_scraper` et `self_transfer_builder`). Faire descendre l'objet
   est l'occasion de **réduire** le nombre de sites de lecture : les critères
   vivent une fois sur l'objet, les formes restent où elles sont parce qu'elles
   diffèrent réellement.

9. **Le sous-projet 1 embarque un chemin d'entrée.** Sans défauts et sans
   analyse d'arguments, le dépôt serait **non exécutable entre les sous-projets
   1 et 3**.

10. **Le contrat est versionné dès la v1.** Un contrat entre deux dépôts qui ne
    porte pas son numéro de version se casse en silence au premier ajout de
    champ.

11. **La progression n'est pas supprimée, elle change de canal.** Le *classement*
    quitte `stdout` — l'interface joue ce rôle. Mais parmi les 260 `print()` il
    y a la **progression**, et avec un run de plusieurs heures c'est ce dont
    l'interface aura le plus besoin : un utilisateur qui attend deux heures
    devant une page vide est un bug. Elle passe de `stdout` à des lignes de
    progression en base.

12. **Les quatre `debug_*.py` sont supprimés**, récupérables dans git. Ils lisent
    les globales de config, donc ils devraient être retouchés dans ce chantier ;
    le registre garde une décision (F4) où l'un d'eux a forcé une correction
    pendant un refactor précédent ; et leur fonction est aujourd'hui mieux
    assurée par des sondes jetables.

13. **Les jours de semaine voyagent en noms, pas en entiers** (cf. §2).

14. **Nommage en anglais, contrat compris** ; `FlightOffer` migre au
    sous-projet 4, porté par la création du schéma.

15. **Les voyages à mâchoire ouverte sont exprimables mais non cherchés en
    V1** (cf. §1).

### Frontière entre recherche et déploiement

Règle retenue : **un paramètre de recherche est ce qu'un utilisateur choisit ;
un réglage de déploiement est ce que la réalité impose.**

**Hors du contrat, avec leur raison :**

- `BAGGAGE_CABIN_COST_ONE_WAY` / `CHECKED` (20 €/35 €) — des **estimations de
  marché**, pas des choix. L'utilisateur choisit s'il emporte une soute, pas ce
  qu'elle coûte.
- `MIN_LAYOVER_HOURS_CABIN` / `CHECKED` (2,5 h / 4 h) — une **contrainte
  d'exploitation aéroportuaire** documentée dans `config.py` (« le tapis, le
  dépôt, et le couperet d'enregistrement du second billet à T−60 »), pas une
  préférence. Déjà dérivées du bagage, donc le contrat les détermine
  indirectement.
- `COST_PER_HOUR_OVER_REF`, `DURATION_REFERENCE_HOURS`, `COST_PER_EXTRA_STOP`,
  `SELF_TRANSFER_PENALTY` — **la zone la plus discutable** : ce sont de vraies
  préférences (« combien vaut une heure de trajet pour toi »). Laissées en
  déploiement par YAGNI, mais ce sont les premières candidates au contrat si
  l'interface propose un jour un curseur « privilégier le prix / la rapidité ».
- `SELF_TRANSFER_HUBS` — un court-circuit de débogage, pas un critère de
  recherche.

---

## 7. Pièges relevés, à traiter dans le sous-projet concerné

- **`calculate_score` perd deux arguments.** Ses paramètres `dep_airport` et
  `arrival_airport` ne servent **qu'aux deux recherches de coût
  d'acheminement**. Les retirer rend les deux arguments morts : la signature
  passe de sept à cinq paramètres, et la fonction cesse de dépendre de
  l'aéroport. Une suppression de fonctionnalité qui *simplifie* une signature au
  lieu d'y ajouter un objet. (Sous-projet 1.)

- **`load_flights_from_csv` doit ignorer les colonnes inconnues.** Il fait
  `FlightOffer(**row)`, donc il passe *toutes* les colonnes en arguments
  nommés. Retirer trois champs ne casse pas la lecture d'un CSV qui les
  *manque* — les défauts de dataclass couvrent ça, et un test l'épingle. Mais
  ça casse la lecture d'un CSV qui les **contient** :
  `TypeError: unexpected keyword argument 'transport_cost'`. Or tous les CSV de
  `data/` les contiennent, et `--from-csv` est un vrai flux de travail.
  (Sous-projet 1.)

- **`test_offer_persistence.py` teste le round-trip CSV**, dont la
  rétrocompatibilité des colonnes. Il n'existe aucune persistance aujourd'hui,
  et ce fichier est précisément ce qu'une base de données rendra caduc.
  (Sous-projet 4.)

- **Les cinq champs de `FlightOffer` qui empaquettent des sous-structures en
  chaînes** (`segments`, `segments_facts` qui contient du JSON,
  `segments_retour`, `booking_options`, `legs_detail`) existent parce que le CSV
  est le médium. Ils doivent redevenir des structures réelles quand la base
  arrive. (Sous-projet 4.)

- **`booking_panel.py` dépasse 1 700 lignes** et mélange le `tfs`, l'index de
  segments, les liens d'offres et le panneau. Découpe déjà différée avant ce
  chantier ; sans rapport avec l'industrialisation, à ne pas y mélanger.

---

## 8. Standard de qualité attendu

Celui déjà en vigueur dans le dépôt, et qui ne baisse pas : chaque test nouveau
prouvé par **mutation ciblée** avec restauration vérifiée au `cmp` ;
commentaires portant la **mesure** qui justifie une constante ; un drapeau
d'avertissement par cause, unique par process, qui n'en consomme aucun autre ;
validation avant toute dépense réseau ; et aucune dégradation silencieuse — si
le programme rend moins que ce qu'il pourrait, il le dit.
