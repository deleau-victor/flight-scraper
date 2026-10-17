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
| tests | 470 | **554** |
| `config.py` | 127 lignes, ~50 constantes dont 11 de recherche | 106 lignes, 43 constantes, **toutes de déploiement** |
| paramètres d'un run | compilés dans `config.py` | contrat JSON + drapeaux de surcharge |
| champs de `FlightOffer` | 38 | 35 |
| sites recopiant les critères de filtrage | 4 | **1** (les prédicats de l'objet) |

**44 mutations appliquées, 42 attrapées.** Les deux qui ne le sont pas sont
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

## Trous de couverture assumés

Deux mutations ne sont attrapées par aucun test, et les deux pour la même
raison structurelle :

- `search_one_way` est **toujours remplacée par injection** dans les tests
  (`search = search or search_one_way`), donc son plafond de prix par tronçon
  n'est jamais exercé.
- `process_combo` n'est appelée que depuis l'orchestrateur réseau, donc le
  passage de la requête jusqu'à ses prédicats n'est jamais exercé.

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
