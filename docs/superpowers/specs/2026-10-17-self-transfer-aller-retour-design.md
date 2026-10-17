# Self-transfer : chercher en aller-retour par tronçon

**Date** : 2026-10-17
**Statut** : spec validée, plan à écrire
**Prédécesseur** : [sous-projet 1 — modèle de voyage](2026-10-17-search-request-design.md)
**Successeur** : la source de routes et d'horaires, décrite en §9

---

## 1. Le défaut, prouvé et chiffré

Le run d'intégration du 2026-10-17 a construit douze offres self-transfer.
La moins chère demandait **1233 €**, là où le propriétaire a établi qu'un
Paris→Lima via Madrid avec Plus Ultra descend couramment à **550-600 €**.

Huit des douze offres passent par Barcelone en Vueling + LEVEL. Les quatre
autres passent par Madrid, mais sur le tronçon MAD→LIM elles retiennent
**Air France + Avianca** — et non Plus Ultra, qui n'apparaît nulle part
dans les résultats.

**La cause n'est pas un bug de calcul, c'est la méthode de recherche.** Le
constructeur interroge Google en **aller simple** sur chacun des quatre
tronçons. Or :

- les compagnies low-cost (Vueling, LEVEL, Ryanair) tarifent strictement par
  segment : un aller simple y coûte la moitié d'un aller-retour ;
- les compagnies classiques (Iberia, Air Europa, Plus Ultra, LATAM, Avianca)
  appliquent une surtaxe unidirectionnelle lourde : un aller simple y coûte
  de 60 à 90 % de l'aller-retour complet.

Chercher en aller simple **pénalise donc sélectivement les compagnies
classiques**, qui tombent dans le classement et sortent du top retenu par
`SELF_TRANSFER_LEGS_PER_SEARCH`. La méthode sélectionne systématiquement à
rebours de l'arbitrage recherché : le vol qui justifie tout ce projet —
Plus Ultra sur MAD→LIM — est écarté par la façon même dont on le cherche.

Le tronçon court le montre à l'envers : CDG→MAD en aller simple chez Iberia
ne coûte que 84 € dans ce même run. C'est le long-courrier qui saigne.

### Ce que ce sous-projet ne corrige pas

Le panneau de réservation ne rendait que quatre vendeurs au lieu de treize
pendant ce run. La cause en a été trouvée et corrigée séparément (`9fcb98d`,
l'empreinte de version `compatibility.ini` empêchait Firefox d'ouvrir le
profil). Ce n'est donc pas un sujet de ce sous-projet, mais c'en est un
**préalable de mesure** : sans les tarifs OTA, le gain des aller-retours
n'est pas observable.

---

## 2. Objectif et critère d'acceptation

Faire que le constructeur self-transfer trouve les tarifs que les compagnies
classiques réservent aux aller-retours.

**Critère d'acceptation**, vérifiable sur `data/self_transfer.csv` au
prochain run complet :

> Au moins une offre self-transfer via MAD sous **700 €**, avec **Plus Ultra
> présent** dans les résultats MAD→LIM.

Le seuil est volontairement au-dessus des 550-600 € constatés : il laisse de
la marge aux dates de la fenêtre de recherche, qui ne sont pas celles où le
propriétaire a fait son constat. La présence de Plus Ultra est le critère
structurel — c'est le symptôme le plus net du biais actuel, puisque la
compagnie est aujourd'hui **totalement absente** des résultats.

---

## 3. Décision : l'aller-retour sur le long-courrier seulement

Le voyage CDG→MAD→LIM comporte quatre tronçons. Deux régimes de tarification
les traversent, et ils n'appellent pas le même traitement.

| Tronçon | Régime | Décision |
|---|---|---|
| dep↔hub (CDG↔MAD) | court-courrier, souvent low-cost | **allers simples panachés** |
| hub↔destination (MAD↔LIM) | long-courrier, compagnies classiques | **un aller-retour** |

**Pourquoi ne pas passer les deux en aller-retour.** Sur le court-courrier,
la liberté de panacher rapporte : partir avec Vueling à 40 € et revenir avec
Iberia à 50 € fait 90 €, là où le meilleur aller-retour mono-compagnie peut
demander 110 €. La surtaxe unidirectionnelle y est faible parce que les
low-cost y dominent. Le gain de l'aller-retour n'y est donc pas acquis,
pendant que la perte de panachage, elle, est certaine.

Sur le long-courrier c'est l'inverse : la remise aller-retour écrase
largement ce que le panachage rapporterait, et c'est là que les compagnies
classiques disparaissent aujourd'hui.

### Correction d'une idée reçue

L'intuition initiale était que l'aller-retour **diviserait par deux** le coût
réseau — quatre recherches devenant deux. **C'est l'inverse**, et la mesure
le montre :

| | clés de recherche uniques |
|---|---|
| allers simples, aujourd'hui | 54 |
| tout en aller-retour | 90 |
| long-courrier seul en A/R | **75** |

Ces 75 sont des **clés de recherche**. Le coût total en requêtes est plus
élevé, parce que chaque aller-retour retenu demande en plus une résolution
de son retour : le compte complet est en §5.4.

La raison est la déduplication. Une clé d'aller simple `(date, A, B)` se
partage entre tous les combos ayant cette date et ces aéroports — c'est ce
qui fait tomber 270 recherches brutes à 54. Une clé d'aller-retour
`(aller, retour, A, B)` **couple deux dates**, donc elle ne se partage que
si les deux coïncident, ce qui est rare.

Le modèle de calcul reproduit exactement les 54 du run réel, ce qui valide
les 75.

**Le gain est ailleurs, et il reste décisif** : le prix, et le nombre de
billets à réserver — trois au lieu de quatre, donc moins de frais et moins
d'exposition à l'annulation. Pas la vitesse.

---

## 4. La forme du voyage ne change pas

Point important pour borner l'ampleur du travail : le voyage reste
**quatre tronçons**, avec les mêmes escales, les mêmes contraintes de
correspondance au hub, les mêmes durées. Ce qui change est l'**unité de
tarification** : trois billets au lieu de quatre, le long-courrier devenant
un seul contrat.

`build_offer_from_legs` garde donc sa structure et ses deux contrôles de
correspondance. `self_transfer_legs`, qui sait déjà formater N billets pour
l'épinglage, n'a besoin d'aucun modèle nouveau. L'essentiel du travail est
dans la forme de la clé de recherche et dans l'appariement aller/retour.

---

## 5. Architecture

### 5.1 `LegQuery` — le type de requête de tronçon

Nouveau module `self_transfer_query.py`, sans import du dépôt, pour qu'aucun
cycle ne soit possible.

```python
@dataclass(frozen=True)
class LegQuery:
    depart: date
    retour: date | None       # None = aller simple
    origine: str
    destination: str

    @property
    def est_aller_retour(self) -> bool:
        return self.retour is not None

    @property
    def cle_cache(self) -> str:
        if self.retour is None:
            return f"ow:{self.depart}:{self.origine}:{self.destination}"
        return (f"rt:{self.depart}:{self.retour}:"
                f"{self.origine}:{self.destination}")
```

**Pourquoi un type et pas un tuple élargi.** Trois raisons tenant à ce dépôt
précisément :

1. Le sous-projet 1 vient de construire `LegSpec` et `TripCandidate` ; un
   type de requête de tronçon s'y accorde, là où un tuple à quatre places
   jure et où un champ sentinelle `None` est exactement ce dont on est sorti.
2. Le multi-destination doit rester possible. Un trajet à N segments
   produira des `LegQuery` ; un tuple devrait muter encore.
3. **Le cache.** Une clé dérivée *dans* le type empêche structurellement un
   aller simple CDG→MAD du 28 avril et un aller-retour CDG↔MAD partant le
   28 avril de se percuter dans le même fichier. Ni le tuple élargi ni les
   deux collections séparées ne l'empêchent : avec eux, le préfixe est porté
   par l'appelant, donc par quatre sites qu'il faut garder en phase.

### 5.2 `collect_leg_queries` — cinq requêtes au lieu de six

Par couple (combo, hub), la collecte émet désormais :

| | requête |
|---|---|
| leg1, jour J | `LegQuery(J, None, dep, hub)` |
| leg1, veille | `LegQuery(J-1, None, dep, hub)` |
| leg4, jour R | `LegQuery(R, None, hub, dep)` |
| leg4, lendemain | `LegQuery(R+1, None, hub, dep)` |
| long-courrier | `LegQuery(J, R, hub, arrivée)` |

Les variantes veille et lendemain restent conditionnées à
`SELF_TRANSFER_TEST_DAY_BEFORE`, comme aujourd'hui : elles existent pour
capter la nuit au hub, souvent bien moins chère.

Le type rend un `set[LegQuery]`, et la déduplication reste gratuite puisque
le dataclass est gelé donc hachable.

### 5.3 `search_leg` — remplace `search_one_way`

Prend un `LegQuery`, appelle `get_flights` avec une ou deux `FlightData`
selon `est_aller_retour`, et passe `trip="one-way"` ou `"round-trip"` en
conséquence. L'aller simple devient un cas particulier plutôt qu'une
fonction à part.

`SELF_TRANSFER_LEG_PRICE_CEILING` reste un filtre de bruit et non un critère
utilisateur. Il devient ambigu sur un aller-retour, puisqu'il plafonnait un
segment : **on le laisse à 5000 € et on le documente**. À ce niveau il
n'écarte que des aberrations dans les deux régimes, et le descendre
risquerait d'écarter des aller-retours légitimes.

### 5.4 La résolution du retour — le point dur

**Une recherche aller-retour ne rend pas des paires appariées.** Elle rend
des itinéraires **aller**, chacun étiqueté du prix **total** de
l'aller-retour. Le retour n'est pas encore choisi, donc ses horaires sont
inconnus. C'est écrit noir sur blanc dans la docstring de
`resolve_return_segments_async` :

> « Une page de résultats n'expose que les segments de l'aller. »

Or ces horaires sont nécessaires : sans eux, pas de correspondance
calculable au hub au retour (leg3→leg4), ni de durée totale — et
`max_duration_hours` est un critère utilisateur qui doit s'appliquer avant
le classement, pas après.

**Ce dépôt a déjà résolu ce problème** pour le scraper principal.
`resolve_return_segments_async` épingle l'aller seul et laisse Google
énumérer les retours, en retenant le moins cher. Le motif est établi, il
s'agit de le réemployer.

**Chaque résolution coûte une requête.** À huit options par clé, ce serait
360 requêtes supplémentaires : exclu. On borne donc à **K = 2** les options
aller-retour complétées par clé, les deux moins chères.

| | requêtes |
|---|---|
| allers simples court-courrier | 30 |
| aller-retours long-courrier | 45 |
| résolutions de retour (K=2) | 90 |
| **total** | **165** (contre 54 aujourd'hui) |

Soit environ 4 minutes pour la phase 3 contre 1,5 aujourd'hui, à cinq
workers et ~1,6 s par recherche amortie.

**Pourquoi K = 2 et pas 1.** Avec une seule option complétée, si son horaire
ne connecte avec aucun leg1 disponible, le couple (combo, hub) est perdu
sans recours — et perdu *silencieusement*, pour une raison d'horaire qu'on
ne saurait même pas distinguer d'une absence de vol. Deux options donnent
une vraie chance de connecter sans payer l'exhaustivité.

**Pourquoi pas K adaptatif** (compléter la suivante seulement si aucune
combinaison n'est sortie) : le coût devient imprévisible et la logique
nettement plus délicate à tester, pour un gain qui n'est pas établi.

---

## 6. Construction des offres

`try_combinations` croise désormais **leg1 × long-courrier × leg4** au lieu
de quatre tronçons indépendants, puisque leg2 et leg3 arrivent appariés d'un
même billet. Le produit passe de 8⁴ = 4096 à 8 × 2 × 8 = 128 par couple
(combo, hub) — moins de combinaisons explorées, mais correctement tarifées.

`build_offer_from_legs` garde ses deux contrôles de correspondance
(`layover_aller` entre leg1 et leg2, `layover_retour` entre leg3 et leg4) et
son plancher `min_layover_minutes(request.baggage)`. Une seule chose change :

```python
prix_total_billet = (parse_price(leg1.price)
                     + parse_price(long_courrier.price)   # le total A/R
                     + parse_price(leg4.price))
```

La somme passe de quatre prix à trois. Le prix du long-courrier est celui de
l'aller-retour complet, qu'il ne faut surtout pas compter deux fois.

**Effet de bord à accepter** : le long-courrier n'offre plus huit itinéraires
mais deux, donc moins de latitude pour satisfaire la correspondance au hub.
C'est le prix de la justesse tarifaire, et il est assumé.

---

## 7. Cache, pannes, tests

### Cache

La résolution du retour est un appel réseau comme un autre, donc elle se met
en cache sous sa propre famille :

```
rtr:{aller}:{retour}:{origine}:{destination}:{numeros_de_vol_aller}
```

où `numeros_de_vol_aller` vaut
`"-".join(f"{s.carrier}{s.number}" for s in segments)`, dans l'ordre de
l'itinéraire — soit `IB3400-PU301` pour un aller à une escale.

`SegmentRef` porte bien `carrier` et `number` séparément
(`booking_panel.py:43`), et `Flight.segments` est posé par
`fast_flights_patch.extract_segments_from_html` (`fast_flights_patch.py:452`).
Aucune information nouvelle n'est donc à extraire : le patch existe déjà et
ses segments servent déjà à construire les `tfs`.

**L'identifiant du vol aller fait partie de la clé** : les retours offerts en
dépendent, et une clé qui l'omettrait rendrait les retours d'un autre
itinéraire. C'est le même piège de collision que `LegQuery.cle_cache` évite
entre aller simple et aller-retour, et il mérite le même soin.

`cache.py` gagne `get_leg_cache(query)` / `save_leg_cache(query, vols)` qui
remplacent le couple `*_one_way_*`. Un seul répertoire, trois préfixes
(`ow:`, `rt:`, `rtr:`), aucune collision possible.

### Pannes

| étiquette | sens | effet |
|---|---|---|
| `retour:irresolu` | une option A/R n'a pas pu être complétée | cette option est retirée, l'autre vit |
| `retour:aucun` | les deux options ont échoué | le couple (combo, hub) tombe |

Deux étiquettes distinctes, parce qu'il faut pouvoir distinguer « pas de
vol » de « pas lu ». Convention du dépôt : un avertissement par cause,
compté et non répété, jamais consommé par un autre.

Une résolution qui échoue ne doit **jamais** emporter le couple entier tant
qu'une option survit — c'est la leçon de l'échec partiel du run du
2026-10-17, où deux succès faisaient perdre cinquante-trois offres.

### Tests

`search_leg` reçoit sa fonction de recherche en paramètre, comme
`fetch_legs_async` reçoit déjà `search`. Se testent alors sans aucun réseau :
la forme des clés, la déduplication, le bornage à K, l'appariement
aller/retour, la somme à trois prix, les deux étiquettes de panne, et le
non-chevauchement des trois préfixes de cache.

Reste un seul chemin non couvrable : l'appel `get_flights` lui-même. Il sera
vérifié au run d'intégration, et le registre doit le dire.

---

## 8. Hors périmètre

**La Phase 0 n'est pas touchée.** Ses 176 sondes et ses 91 timeouts restent
tels quels. Le prochain run sera donc **plus lent** qu'aujourd'hui, pas plus
rapide : +111 requêtes en phase 3 sans compensation ailleurs. L'amélioration
attendue est sur le **prix**, et il faut le dire pour que personne ne lise la
durée comme une régression.

**`google_session.py` n'est pas migré.** Il teste Chromium + `storage_state`
et conclut « ne branche pas le pipeline dessus », alors que le pipeline
utilise Firefox + profil persistant. C'est un piège réel, consigné au
registre, mais c'est une décision à part : le migrer ou le supprimer.

---

## 9. Le sous-projet suivant : la source des routes et des horaires

### Le problème

La Phase 0 a produit **91 des 102 timeouts** du run, soit 89 %. Elle sonde
les prix leg-1 vers 44 passerelles depuis 4 ou 5 départs — 176 appels
réseau, avec un taux d'échec de 52 %.

### Le diagnostic, qui est architectural

La Phase 0 **confond deux questions de natures différentes** :

| question | nature | rythme de changement |
|---|---|---|
| quelles routes existent, et qui les opère ? | **topologie** | saisons IATA |
| combien coûtent-elles ? | **prix** | à l'heure |

Elle répond à la première en payant le prix de la seconde : 176 sondes
tarifaires pour découvrir une topologie. Les séparer est un gain
d'architecture et pas seulement de temps — la topologie se met en cache des
semaines, pendant que les prix restent frais. La sonde leg-1 n'existe que
parce qu'on n'avait aucune source de routes.

### La décision prise

**Une API d'horaires payante et dédiée.** Candidates relevées le
2026-10-17 : [AeroDataBox](https://www.saashub.com/alternatives/post-aerodatabox-2024-10-20-the-power-of-affordable-flight-api-for-businesses-top-10-options)
(~5 $/mois, conçue pour les horaires) ou l'[API FR24 officielle](https://www.flightradar24.com/blog/b2b/how-to-get-started-with-the-flightradar24-api/)
(~9 $/mois, 30 000 crédits). Contrat stable, pas de rendu JS, pas de risque
juridique, pas de blocage. Une clé d'API se gère proprement en déploiement
k3s, et le projet a vocation à être une vitrine publique — ce qui pèse dans
le choix.

### Ce qui a été écarté, et pourquoi

**Scraper la page FR24** (`/data/airports/<iata>/routes`) a été envisagé
sérieusement et mesuré :

- `robots.txt` ne l'interdit pas au `User-agent: *` — seuls `/mobile/`,
  `/auth/`, `/account/` et quelques autres le sont ;
- mais **la liste des routes n'est pas dans le HTML servi** : 647 Ko
  rendus, un seul lien de route. Elle est construite en JS, donc il
  faudrait Playwright ;
- et surtout **FR24 vend ces données** via `fr24api.flightradar24.com`.
  Prendre ce qu'un éditeur commercialise n'est pas la même chose que
  contourner une interface gratuite, et ils ont les moyens de le défendre.

### Le bénéfice secondaire, repéré par le propriétaire

Les pages de routes portent la **régularité hebdomadaire** : sur MAD→LIM,
Plus Ultra n'opère pas le mardi, LATAM ajoute un vol le dimanche, Iberia en
fait deux par jour et Air Europa un. Cette information permettrait d'écarter
des dates candidates **avant tout appel réseau**. Le contrat `search/v1`
porte déjà des `weekdays` par tronçon, donc la place est faite dans le
modèle.

### Ce qui reste ouvert pour ce sous-projet

1. **Le ranking des hubs sans prix.** La Phase 0 classe aujourd'hui les
   passerelles sur un prix leg-1. Sans sonde tarifaire, sur quoi les
   classe-t-on ? Hypothèse à valider : sur le nombre d'opérateurs de
   l'écart et la fréquence, en laissant le constructeur self-transfer juger
   le coût réel — ce qu'il saura faire correctement **une fois ce
   sous-projet-ci terminé**. C'est ce qui impose l'ordre.
2. **Le taux de timeout de 52 % n'est pas un problème de source.** La
   Phase 0 tourne après les ~75 requêtes des phases 1 et 2 : c'est un
   profil de limitation de débit, et il affecte aussi les autres phases.
   Changer de source le contourne ici sans le résoudre ailleurs. À traiter
   séparément — temporisation, reprise, plafond.
3. **La durée de vie du cache de topologie.** Les saisons IATA changent deux
   fois l'an, donc un cache de plusieurs semaines est défendable. Reste à
   décider ce qui l'invalide.

### Ordre, et pourquoi il est contraint

**Ce sous-projet-ci d'abord, la source d'horaires ensuite.** Si la Phase 0
cesse de sonder les prix, le constructeur self-transfer devient seul juge du
coût. Il faut donc qu'il cherche juste — c'est-à-dire en aller-retour —
**avant** qu'on lui retire son garde-fou tarifaire.

---

## 10. Mesure de référence — run du 2026-10-17, session réparée

Ce run est l'**avant** auquel comparer. Il tourne avec le profil Firefox
réparé, donc avec les tarifs OTA accessibles, et sans aucun changement de
stratégie de recherche. Il isole ainsi ce que l'aller-retour devra apporter.

Sortie conservée : `data/exemples/resultat_run_avant_aller_retour.txt`.

| | |
|---|---|
| panneaux lus | **19/25** (contre 11/25 puis 2/25 aux runs précédents) |
| remise OTA appliquée | 15 offres, jusqu'à 3,4 % (704 € → 682 €) |
| vendeurs vus | BudgetAir, Expedia, Flightnetwork, Gotogate, LEVEL, Trip.com |
| meilleur billet unique | **682 €** — Avianca via Bogotá, CDG→LIM |
| meilleur self-transfer | **1209 €** — via Barcelone, ORY→LIM |
| Plus Ultra dans le self-transfer | **absent** |

### Ce que ces chiffres établissent

**Le self-transfer est aujourd'hui 77 % PLUS CHER que le billet unique.**
La fonctionnalité ne sous-performe pas : dans son état actuel elle ne
produit rien d'utilisable. Aucune de ses vingt-quatre offres ne mérite
d'être regardée tant que l'Avianca direct est à 682 €.

**Et le coût est concentré là où la spec intervient.** Décomposition d'une
offre représentative :

| | |
|---|---|
| court-courrier (leg1 + leg4) | 121 € |
| **long-courrier (leg2 + leg3)** | **1142 €** |

Le long-courrier porte **90 % du prix**, et c'est exactement la partie
achetée en deux allers simples — 563 € + 579 € pour un BCN↔LIM que
l'aller-retour devrait ramener bien plus bas. Le choix de §3 (aller-retour
sur le long-courrier seulement, allers simples panachés sur le
court-courrier) vise donc 90 % du coût en ne touchant qu'un tronçon sur
deux. Le court-courrier à 121 € ne vaut pas qu'on lui retire son panachage.

### Ce qui n'est pas expliqué par la méthode de recherche

La remise OTA plafonne à **3,4 %**, loin des 17 % mesurés le 2026-10-10
(571 € contre 676 € affichés). Deux lectures possibles — les tarifs ont
changé en une semaine, ou le panneau riche n'a été servi que sur une partie
des dix-neuf lectures. Le compteur de panneaux appauvris, ajouté dans
`e85a567`, répondra au prochain run. À surveiller, sans en tirer de
conclusion pour l'instant.

---

## 11. Mesure après — run du 2026-10-17, stratégie aller-retour en place

> **⚠️ Cette mesure est ANTÉRIEURE à la passe de correction de la revue de
> branche (`9217d5f`) et doit être refaite.** Le run a tourné avec les
> quatre défauts critiques en place. Deux d'entre eux l'invalident
> partiellement :
>
> - **C1 et C2** faussaient le contrôle de correspondance au retour —
>   l'« heure d'arrivée » valait l'heure de départ, et le décalage de jour
>   était perdu. Les quatorze offres produites ont donc été validées par un
>   contrôle d'escale faux : certaines peuvent être physiquement
>   impossibles, et d'autres ont pu être rejetées à tort.
> - **C3** supprimait tout enrichissement OTA sur les offres
>   self-transfer, ce qui explique qu'aucune ne porte de prix réservable.
>
> Ce qui RESTE crédible : les prix affichés viennent de la recherche A/R
> elle-même, qui était correcte. La chute du long-courrier de 1142 € à
> 524 € ne dépend d'aucun des quatre défauts, et c'est la mesure centrale.
> Ce qui est à refaire : la faisabilité des offres, et la mesure de la
> remise OTA.


Sortie conservée : `data/exemples/resultat_run_apres_aller_retour.txt`.

| | avant | après |
|---|---|---|
| meilleur self-transfer | 1209 € | **662 €** (−45 %) |
| dont long-courrier | 1142 € (2 allers simples) | **524 €** (1 A/R, −54 %) |
| dont court-courrier | 121 € | 138 € |
| meilleur billet unique | 704 € | 704 € |
| verdict | self-transfer **77 % plus cher** | **self-transfer gagne** |
| hub dominant | BCN (8/12, low-cost) | **MAD (10/14, classiques)** |
| offres self-transfer | 24 | 14 |

### La thèse est confirmée au chiffre près

Le long-courrier portait 90 % du coût, et c'est lui qui s'effondre. Le hub
bascule de Barcelone vers Madrid, et les compagnies classiques — Iberia sur
le court-courrier, Avianca sur le long — remplacent Vueling et LEVEL.
L'offre gagnante se décompose en 83 € (ORY→MAD, Iberia) + 524 € (MAD↔LIM
aller-retour, Avianca) + 55 € (MAD→ORY, Transavia).

### Le critère d'acceptation n'est tenu qu'à moitié

**Prix : tenu.** 662 € via MAD, sous le seuil de 700 €.

**Plus Ultra : non tenu.** Zéro occurrence dans tout le run.

Le critère confondait un SYMPTÔME avec sa CAUSE. « Plus Ultra présent »
servait de témoin que les compagnies classiques cessent d'être écartées —
et elles le sont bien, puisqu'Iberia et Avianca dominent désormais. Mais
Plus Ultra n'est pas garanti d'être la moins chère : elle l'était sur les
dates que le propriétaire avait testées, pas sur cette fenêtre. Un critère
qui nomme un ACTEUR plutôt qu'une PROPRIÉTÉ peut échouer alors que
l'objectif est atteint. « Au moins une compagnie classique en tête du
long-courrier » aurait été le bon énoncé, et c'est celui qu'il faudra
retenir pour les sous-projets suivants.

### Le coût, qui est réel et non prévu par la spec

**62 % des requêtes long-courrier ne donnent rien.** Sur 45 requêtes A/R :

| cause | nombre |
|---|---|
| `retour:aucun — aucun itinéraire aller` | 17 |
| `retour:aucun — aucune option complétée sur 2` | 11 |
| `retour:irresolu — TimeoutError` | 22 |

Les 17 premières sont des recherches A/R revenues vides ; les autres sont
des résolutions de retour qui expirent sur le même plafond de 12 s que la
Phase 0. La couverture tombe donc de 24 à 14 offres — la stratégie trouve
de bien meilleurs prix sur moins de combinaisons.

**L'enrichissement OTA recule : 8/25 panneaux contre 19/25.** Huit gabarits
appauvris comptés par le compteur ajouté dans `e85a567`, qui fait
exactement son travail : il dit que la session tient et que c'est la
lecture qui souffre. La cause n'est pas établie ; la pression réseau
supplémentaire — 105 recherches contre 84 — en est une hypothèse
plausible, à confirmer ou écarter au prochain run.

**Le coût réseau est plus élevé que prévu : 105 recherches et non 75.** Le
modèle de la §3 supposait 15 combos sur 3 hubs ; le run en a produit
davantage. La direction était juste, l'ordre de grandeur sous-estimé d'un
tiers.

### Ce que cela ouvre

Les timeouts de résolution sont le même problème de débit que les 91
timeouts de la Phase 0, et ils appellent le même traitement —
temporisation, reprise, plafond. C'est consigné en §9 point 2 comme une
question ouverte du sous-projet suivant ; ce run la rend plus pressante,
puisqu'elle coûte désormais 62 % de la couverture self-transfer.
