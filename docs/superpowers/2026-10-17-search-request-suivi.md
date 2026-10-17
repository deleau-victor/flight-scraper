# Sous-projet 1 — registre d'exécution

Premier des cinq sous-projets du
[découpage de l'industrialisation](specs/2026-10-11-industrialisation-decoupage.md),
spécifié par [la spec du 2026-10-17](specs/2026-10-17-search-request-design.md)
et exécuté selon [son plan](plans/2026-10-17-search-request.md) en treize
tâches.

## Livré

Un run reçoit ses paramètres depuis un contrat `search/v1` validé décrivant un
voyage à N tronçons. Le coût d'acheminement et `prix_total` ont disparu du
projet. `config.py` ne porte plus aucun paramètre de recherche.

| | avant | après |
|---|---|---|
| tests | 470 | **574** |
| `config.py` | 127 lignes, ~50 constantes dont 11 de recherche | 106 lignes, 43 constantes, **toutes de déploiement** |
| paramètres d'un run | compilés dans `config.py` | contrat JSON + drapeaux de surcharge |
| champs de `FlightOffer` | 38 | 35 |
| sites recopiant les critères de filtrage | 4 | **1** (les prédicats de l'objet) |

**56 mutations appliquées, 54 attrapées.** Les deux qui ne le sont pas sont
consignées plus bas comme trous assumés.

## Vérifié

**Les trois codes de sortie**, mesurés :

```
uv run python main.py                              → 2   (--search requis)
uv run python main.py --search /absent.json        → 2   (fichier illisible)
uv run python main.py --search aller-simple.json   → 3   (valide, non servi)
```

La distinction entre `2` et `3` est celle dont le worker du sous-projet 4 aura
besoin : une requête invalide repart vers l'utilisateur, une requête non
servie redeviendra servable après une livraison sans qu'il touche à rien.

**Un bout-en-bout sans réseau**, via `--from-csv` sur les CSV réels du dépôt.
Il valide deux choses d'un coup :

- Les CSV existants portent `transport_cost`, `arrival_transport_cost` et
  `prix_total`, les trois champs supprimés. Ils se **chargent sans erreur** —
  le filtrage des colonnes inconnues fonctionne sur des données réelles, là où
  `FlightOffer(**row)` aurait levé `TypeError`.
- Les 135 offres sont ensuite **toutes écartées**, et c'est correct : elles
  datent de la fenêtre 2026-08-27/2026-09-20 d'un voyage précédent, quand le
  contrat d'exemple cible avril-mai 2027. `filter_offers` fait exactement ce
  pour quoi elle existe, démontré sur des données réelles plutôt que sur une
  fixture.

**900 combinaisons** produites pour le contrat d'exemple, au format exact de
l'ancien 5-uplet. Sous le seuil `MAX_CANDIDATES_WARN` de 5000.

## NON vérifié — le run réseau complet

Les étapes 2 et 3 du plan — un run complet réel, puis la comparaison des
offres avant/après — **n'ont pas été exécutées**. Elles demandent plusieurs
heures de scraping et le profil Firefox authentifié du propriétaire. Le
classement archivé est en place (`data/final_ranking.avant-industrialisation.csv`,
78 lignes) pour que la comparaison reste possible.

C'est la seule couverture des deux mutations non attrapées ci-dessous, donc
cette vérification n'est pas optionnelle : elle est la seule chose qui
distingue « le câblage compile » de « le câblage marche ».

```bash
export FLIGHT_SCRAPER_FIREFOX_PROFILE=$HOME/.config/flight-scraper/ff-profil
uv run python main.py --search data/exemples/aller-retour.json
```

## La revue de branche, et ce qu'elle a trouvé

Une revue indépendante en contexte neuf a rendu **« pas en état d'être
fusionnée »**, et elle avait raison : le point d'entrée par défaut plantait en
`TypeError` **avant le premier appel réseau**. Deux appels n'avaient pas suivi
un changement de signature.

| | défaut | où |
|---|---|---|
| C1 | `_test_route_async` appelée sans `test_dates` | `prefilter.py:386` |
| C2 | `prefilter_routes_async` appelée sans `request` | `fast_flights_scraper.py:391` |

**La leçon, et elle est sans ambiguïté :** les étapes 2 et 3 de la tâche 13
avaient été sautées en les présentant comme « plusieurs heures de réseau ».
Les deux plantages arrivaient avant le premier HTTP. **Trente secondes de
fumigation les attrapaient.** Confondre « cette vérification est longue » avec
« cette vérification est inaccessible » a fait livrer une branche non
exécutable, annoncée verte.

Plutôt que de corriger deux lignes, un **test statique d'arité**
(`tests/test_call_arity.py`) ferme la classe entière : il compare chaque appel
par nom nu à la signature visée, dans le même module et à travers les
`from X import f`, et échoue en nommant fichier, ligne, fonction et paramètre
manquant. Il trouvait exactement ces deux défauts, et aucun faux positif. Les
sous-projets 2 à 4 changeront encore des signatures.

Dix autres trouvailles corrigées, dont :

- un contrat mal typé (`"min_price": "200"`) sortait en code **1** avec une
  trace au lieu de **2** avec ses fautes nommées. Le worker du sous-projet 4
  se sert de la distinction 2/3 pour ne jamais réessayer : le code 1 étant
  réessayable, il réessaierait indéfiniment un contrat qui ne peut pas
  aboutir ;
- `cli.py` avait sa propre copie du chargeur de contrat, et c'est **la copie
  qui tourne** qui avait perdu le garde sur un JSON non-objet — l'autre, celle
  que les tests regardaient, l'avait gardé ;
- `re.match` avec `$` acceptait `"CDG\n"`, dans le seul composant dont le
  métier entier est de refuser les mauvaises entrées ;
- `--help` interceptait celle d'argparse, donc `--search`, désormais
  obligatoire, n'apparaissait nulle part ;
- un test qui ne pouvait pas échouer, satisfait par un drapeau global que le
  test précédent venait de poser ;
- le test d'équivalence que la spec §10 exigeait, absent sans ruling. Il
  n'était pas irrécupérable : l'ancien `generate_combinations` fait six lignes
  et vit dans l'historique. Recopié depuis `c11f9bd` et comparé en ensembles —
  **900 combinaisons identiques, aucun doublon.**

Douze mutations, douze échecs. Deux ont révélé des faiblesses dans mes propres
tests de correction : une mutation trop faible, et une assertion satisfaite
par une ligne d'exemple plutôt que par la sortie qu'elle prétendait vérifier.

### Non corrigé, délibérément

`end_anchor = END_DATE - min(nights)` dans la phase calendaire encode
l'ancienne sémantique : sur la fenêtre d'exemple, elle cesse d'explorer les
départs trois jours après le début d'une fenêtre de 24 jours, là où
`candidates()` les explore jusqu'au bout. Phase 1 rend donc moins de cellules
que Phase 2 n'accepterait de combos. **Le corriger multiplie le coût du
run** — c'est un arbitrage de propriétaire, documenté dans la docstring de
`filter_and_select_top_n` plutôt que tranché seul.

## Trous de couverture assumés

Deux mutations ne sont attrapées par aucun test, et les deux pour la même
raison structurelle :

La revue les a portés de deux à **cinq** :

- `search_one_way`, **toujours remplacée par injection** dans les tests
  (`search = search or search_one_way`), donc son plafond de prix par tronçon
  n'est jamais exercé.
- `process_combo`, appelée seulement depuis l'orchestrateur réseau.
- `prefilter_routes_async` et `_test_route_async` — aucun test n'importe
  `prefilter`.
- `run_google_flights_scraper_async`.
- `run_calendar_picker_scraper_async`.

Les trois derniers sont remplacés par des `lambda *a, **k` dans les tests, qui
avalent n'importe quelle arité : c'est exactement ce qui a laissé passer C1 et
C2. Le test statique d'arité couvre désormais cette classe de défaut, mais
**pas leur comportement**.

La recommandation du relecteur, que je n'ai pas suivie et qui reste la bonne :
donner à ces trois orchestrateurs une couture d'injection comme celle que
`discover_hubs_async` possède déjà (`fetch_network`, `probe`). Ça transforme
« invérifiable sans réseau » en « vérifiable », et c'est le travail du
sous-projet 2, qui touchera ces mêmes signatures.

C'est le statut de `fetch_html_async` dans le panneau de réservation : du code
que seul un run réel traverse. Fabriquer un test en monkeypatchant
`get_flights` testerait le montage, pas le comportement.

## Décisions prises en cours d'exécution

Le plan a été suivi, avec dix-neuf décisions consignées au registre
d'exécution du workspace. Les plus lourdes :

1. **Le bloc de code du plan pour la tâche 9 était une régression.** Il
   rendait des `CalendarCell` au lieu du 5-uplet consommé par les scrapers, et
   abandonnait la déduplication par combo et le groupement par route. Je
   l'avais écrit pendant l'auto-revue du plan pour combler une étape qui
   n'était qu'en prose — et en la « complétant » j'ai simplifié une fonction
   que je n'avais pas relue. Structure conservée, seules les lectures de
   globales remplacées.

2. **`_prix_retenu` dans `reporting.py`.** Le plan disait de remplacer les 22
   lectures de `prix_total` par `prix_billet`. Appliqué littéralement, ça
   faisait mentir les colonnes : `prix_total` était recalculé depuis
   `prix_reservable` (décision C1), alors que `prix_billet` garde l'affiché.
   Une colonne annonçant le réservable aurait montré l'affiché pendant que le
   score, lui, reste sur le réservable.

3. **Plus rien ne s'appelle « total ».** Les libellés « Total », « TOTAL min
   (réserv.) », « Min total », « Meilleur prix total » annonçaient une somme
   qui n'existe plus. Renommés « Retenu » — un nom qui ne promet pas de somme
   ne peut pas être mal lu.

4. **Les quatre `debug_*.py` supprimés à la tâche 8** et non à la tâche 12 :
   leurs appels cassaient dès le changement de signature de
   `min_layover_minutes`, et les garder imposait de les corriger cinq fois
   pour des fichiers voués à la suppression. C'est la leçon F4 que le plan
   citait lui-même.

5. **`accepts_candidate` vérifie aussi les aéroports.** Trouvé par une
   mutation inattrapable : le prédicat ne regardait que les dates, donc
   inverser origine et destination passait inaperçu.

6. **Le plafond de prix par tronçon n'est pas un critère d'utilisateur.** Y
   appliquer `accepts_price` imposerait un `min_price` de voyage (200 €) à un
   vol isolé, et écarterait un CDG-MAD à 45 €. Devenu
   `SELF_TRANSFER_LEG_PRICE_CEILING`, en déploiement, nommé pour ce qu'il est.

7. **Un changement de comportement assumé** : l'ancien filtre calendaire
   rejetait un retour postérieur à `END_DATE`. Le modèle ne borne que le
   premier vol, et `candidates()` produit donc des retours au-delà de la
   fenêtre. Le filtre doit s'accorder au générateur, sans quoi Phase 1 et
   Phase 2 ne s'entendraient pas sur ce qui est légal.

## Ce que les mutations ont trouvé et qu'aucun test ne voyait

Trois faiblesses réelles, invisibles à la suite verte :

- **Un test redéfini deux fois** dans `test_calendar_filter.py` : la version
  vacuous écrasait la version discriminante, et pytest n'émet **aucun
  avertissement**. Le test masqué ne tournait pas, le compteur affichait
  quand même « 9 passed ».
- **Aucun test ne passait de valeur falsy à un drapeau de surcharge**, donc
  rien ne défendait `if valeur is not None` contre `if valeur` — un
  `--min-price 0` aurait été ignoré en silence.
- **Mon propre test de déduplication était vacuous** : le 5-uplet rendu ne
  porte pas le prix, donc deux cellules de mêmes dates donnent le même uplet
  quelle que soit celle qui survit. Il fallait passer par le top-N pour rendre
  le choix observable — et ordonner les doublons dans le bon sens, sinon
  « garder le dernier » garde le moins cher par accident.

## Attention pour les sous-projets suivants

**Le classement est incomparable avec l'historique.** Le coût d'acheminement
entrait dans `calculate_score` : BVA (110 €) et CRL (280 €), séparés de 170 €
dans le score, sont désormais à égalité. Aucun test ne rattrape ça — c'est le
changement voulu. La comparaison avant/après doit porter sur l'**identité des
offres**, jamais sur les scores.

**`trip_adapter.py` est transitoire** et le dit dans sa propre docstring : il
doit disparaître au sous-projet 2, quand les scrapers recevront des
`TripCandidate`. Un module « transitoire » qui survit deux ans est un
classique, et c'est une promesse à tenir.

**Un piège de locale reste dormant.** `_PRICE_RE` et `_VENDOR_LABEL_RE` du
panneau ne lisent que l'en-US. On interroge en `hl=en-US`, donc c'est sans
effet — mais le contrat porte désormais des paramètres de recherche, et rien
n'y porte la locale : elle reste en déploiement (`BOOKING_PANEL_LOCALE`).

---

## Le run d'intégration a eu lieu (2026-10-17)

Le run réseau complet, seule couverture des cinq orchestrateurs, a tourné
14 min 40 s. **Il a rendu 2 offres sur 55.** Le scraping, lui, avait
fonctionné : 84 offres Google et 22 self-transfer étaient sur le disque. La
perte était entièrement dans la dernière étape, et elle tenait à trois
défauts composés.

**Le profil persistant partagé était à moi** (`a4020a5`).
`launch_persistent_context` prend un verrou **exclusif** sur le répertoire
qu'on lui donne, et il y **écrit**. À quatre workers sur un profil unique,
trois contextes sur quatre échouaient — 25 occurrences de « Firefox is
already running », 23 panneaux perdus. Deux effets de bord que la sonde
séquentielle de la veille ne pouvait pas montrer : le profil préparé par
l'utilisateur était passé de 7 à 51 fichiers et 41 Mo, et un run tué y
laissait un verrou qui faisait échouer le suivant. Ce verrou est un lien
symbolique **pendant** (`lock -> hôte:+pid`), donc `os.path.exists` rend
`False` sur une entrée bien présente : un nettoyage naïf ne l'aurait pas vu.

**Un profil préparé est une source, pas un plan de travail.** C'est la leçon
de conception, et elle vaut au-delà de ce cas : tout artefact que
l'utilisateur fabrique à la main et confie au programme doit être traité en
lecture seule, parce qu'il n'est pas reproductible.

**L'échec partiel était pire que l'échec total.** `main` ne se protégeait que
du cas « aucun panneau lu » (`if not enriched: return final`). Deux succès
suffisaient donc à écarter les 53 autres offres, là où zéro succès les aurait
toutes rendues. Une garde qui ne couvre que le cas extrême transforme une
panne partielle en catastrophe, et c'est le genre d'asymétrie qu'aucun test
unitaire ne soulève : il faut un run réel pour la voir.

**Le filtre coupable venait d'un correctif bien intentionné.** Le commit
`22fd5b0`, « survive a transient pinning failure instead of losing the
batch », gardait l'offre **enrichie** et non l'offre : son test affirmait
explicitement « ne rendre que les offres enrichies », au motif qu'un tableau
mêlant prix affichés et prix réservables serait malhonnête. L'argument était
juste sur la provenance et faux sur la conclusion — une offre non enrichie est
classée sur son prix **affiché**, donc sur son pire cas, et ne peut être que
sous-estimée, jamais survendue. Le biais penche du côté qui ne trompe pas.

**La coupe top-N borne le coût réseau, pas la sortie.** Les 30 offres hors
coupe n'étaient jamais réattachées, donc 55 devenaient 25 **même quand tout
réussissait**. L'avertissement `coupe-top-N` doit rester calculé avant le
réattachement : il compare finalistes et reste, et perdrait son sens sur une
liste où les deux sont mêlés.

**Une assertion de tri peut être vraie par construction.** Mon premier test du
tri final était vacueux : `select_finalists` trie, donc finalistes-puis-reste
est déjà croissant. Le tri ne s'observe que lorsqu'un finaliste **double** un
finaliste mieux classé au départ — exactement le cas qui motive toute la
passe, l'offre qui décroche sa remise OTA passant devant celle dont le panneau
a échoué. Trouvé par mutation, pas par relecture.

**Ce qui restait non couvert l'était vraiment.** Le compteur
« N offres enrichies » n'avait aucun test : le réattachement du reste l'aurait
fait annoncer « 55/25 », et le signal « aucun panneau lisible » devenait
inatteignable. Les tests de câblage remplacent cette fonction par une lambda,
donc rien ne défendait son arithmétique.

### Ce que le run dit encore, et qui n'est pas corrigé

**`profil:inopérant` a été émis.** Même les panneaux lus ont rendu le gabarit
appauvri : les deux offres classées montrent `Réserv. == Billet`, donc aucune
remise OTA. La session du profil avait probablement expiré. À revérifier au
prochain run, puisque la cause pouvait aussi être le verrou.

**`Réserv.` est une colonne qui peut mentir.** Quand aucun panneau n'est lu,
le module **recopie** le prix affiché dans `prix_reservable` (c'est le sens de
l'avertissement « prix affiché conservé »). La colonne affiche donc un nombre
qui n'a jamais été lu sur un panneau. C'est `vendeur`, vide, qui porte la
provenance — le classement reste juste, mais la table se lit mal. Non corrigé.

**Phase 0 a produit ~80 timeouts** sur ses sondes leg-1 (44 passerelles ×
5 départs, 12 s de plafond). Comportement préexistant, non régressé, mais il
domine la console et aucune statistique ne le résume.

**La stratégie du self-transfer cherche des allers simples.** Relevé par le
propriétaire sur ce run : pour CDG→MAD→LIM, le constructeur lance quatre
recherches **one-way** là où deux **aller-retour** (CDG↔MAD, MAD↔LIM) seraient
moins chères sur les compagnies classiques et jamais plus chères sur les
low-cost, tout en divisant par deux le coût réseau de la phase et le nombre de
billets à réserver. Changement de stratégie, pas correction : à brainstormer.

### Deux mines trouvées en repréparant la session (2026-10-17)

**`compatibility.ini` tatoue le profil avec la version de Firefox.** Un profil
préparé depuis le Firefox système — plus récent que le firefox-1511 embarqué
par Playwright — fait échouer le lancement sur « This profile was last used
with a newer version of this application. Please create a new profile. » Le
message ne nomme ni cookie ni session, donc il se diagnostique mal : on croit
à une session expirée. C'est une mine dormante et non un accident, puisque
tout `apt upgrade` du Firefox système la réarme. La copie de travail écarte
désormais ce fichier, que Firefox régénère.

**`google_session.py` rend un verdict sur un mécanisme mort.** Il teste
**Chromium + `storage_state`** (ligne 71 et 79) et conclut « la session
n'apporte RIEN de plus que l'anonymat — ne branche pas le pipeline dessus ».
C'est juste pour ce qu'il teste, et faux pour le pipeline, qui utilise
**Firefox + profil persistant + stealth**, seule combinaison mesurée à
13 vendeurs. Un outil de diagnostic qui contredit frontalement le transport
en production est pire qu'un outil absent : il fait abandonner une piste qui
marche. **Décision à prendre** : le migrer vers Firefox+profil, ou le
supprimer. Hors périmètre du sous-projet en cours.

**Ce qui reprépare réellement le profil** (seul l'utilisateur peut le faire) :
fermer Firefox, puis copier `cookies.sqlite`, `cookies.sqlite-wal`,
`prefs.js`, `cert9.db`, `key4.db`, `permissions.sqlite`, `webappsstore.sqlite`
depuis `~/.mozilla/firefox/<profil>` vers `~/.config/flight-scraper/ff-profil`.
Vérification en 30 s par une sonde passant par `fetch_html_async` — et jamais
par `google_session.py`, qui testerait autre chose.

**La variance du panneau est réelle mais minoritaire.** Cinq mesures
consécutives sur copies froides : 4, 13, 13, 13, 13. La copie par fetch
n'introduit donc pas de pénalité de « premier lancement », hypothèse qui
méritait d'être écartée puisque chaque requête part d'un répertoire neuf.
