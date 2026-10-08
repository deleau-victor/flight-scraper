# Panneau de réservation — items différés et arbitrages

Extrait du registre d'exécution, conservé parce que ces décisions ne vivent
nulle part ailleurs. La branche `feat/booking-panel` a été fusionnée après
12 tâches, une revue par tâche, une revue large de branche, une vague de
correction et un run à blanc live.

## Non implémenté, demande une décision

- **Cache des panneaux** — la §11 de la spec le prévoit (« une passe d'analyse
  ne doit pas refetcher ce qu'elle vient de lire ») et il ne l'est pas. Enjeu
  réel : les offres self-transfer se combinent depuis un même pool de tronçons,
  donc le même `tfs` one-way est refetché plusieurs fois parmi les finalistes.
  Un memo par `tfs` dans `enrich_offers_async` suffirait. Soit l'implémenter,
  soit amender la spec pour dire qu'il a été abandonné et pourquoi.
- **`FINAL_RANKING_CSV` ne contient plus que les finalistes** (≤ 25 lignes),
  puisque seules les offres enrichies sont rendues. Correct pour l'affichage
  (spec §4.4), mais la spec ne dit rien de l'artefact persisté. Rien ne relit
  ce fichier aujourd'hui, donc aucune casse — mais c'est une perte pour une
  archive personnelle et pour l'interface web prévue.
- **Provenance des offres** — sur `--google-only` et `--self-transfer-only`, un
  côté est scrapé en direct et l'autre rechargé du CSV, donc `max_observed_discount`
  mélange remise réelle et dérive temporelle. Le chiffre devient bruyant, jamais
  un prix ou un classement faux, et le message de `coupe-top-N` n'affirme aucune
  cause. Le corriger exigerait de faire circuler la provenance à travers
  `FlightOffer` et les deux scrapers.

## Limites assumées de la v1

- **Correspondances : extraction inachevée, pas limite de Google.** Une version
  antérieure de ce document affirmait qu'une correspondance n'était pas
  épinglable. C'est faux : le `tfs` accepte plusieurs segments par tronçon, une
  URL de réservation réelle le prouve (`CDG→AMS AF1240` puis `AMS→LIM KL743`),
  `build_tfs()` sait déjà produire cette forme et `is_pinnable()` valide déjà un
  tronçon à deux segments. Ce qui manque : `parse_segment_refs` lit un attribut
  qui ne porte qu'un segment alors que le JSON embarqué porte la chaîne entière,
  `outbound_segments_field` tronque à `[0]`, la sérialisation n'a que deux
  niveaux de séparateur là où il en faut trois, et `tickets_for_offer` ne lit
  que la première entrée. Inconnu restant à mesurer : lequel des deux numéros de
  code-share le `tfs` attend.
- **Conséquence mesurée sur CDG→LIM** : l'enrichissement ne s'y déclenchera
  presque jamais. Le seul direct est AF500, qui classe 9e au score (1137 €
  contre 898 €) et que `TOP_FLIGHTS_PER_COMBO = 3` coupe ; les retours passent
  par Bogotá ou Montréal. La valeur est sur le chemin **self-transfer**, où
  chaque tronçon est un one-way direct.
- **La liste de vendeurs dépend de la session** : 4 en anonyme contre 13 en
  session connectée. Le minimum a coïncidé 3 fois sur 3 (571/571, 646/647,
  et le contrôle live à 647), mais ce n'est pas une preuve. Le minimum capturé
  est traité comme une borne supérieure du prix atteignable.
- **Les variantes tarifaires par vendeur** (bouton « View options ») sont hors
  périmètre : un clic par vendeur serait prohibitif.

## Mineures connues, non bloquantes

- `reporting.py` n'a de tests que sur les colonnes de prix de `_render_top_score`.
  Une permutation ailleurs dans la table de 19 colonnes passerait inaperçue.
- `is_pinnable` accepte déjà un tronçon multi-segments — c'est une bonne chose,
  et c'est le reste de la chaîne qui doit le rejoindre (voir ci-dessus). Les
  sérialiseurs, eux, tronquent au premier segment.
- `baggage_detail` n'a pas de parseur inverse, contrairement à `booking_options` ;
  l'interface web devra le parser contre une convention tenue par deux
  littéraux de chaîne dans des modules différents.
- `is_airline` est capté et persisté mais jamais utilisé pour le contrôle
  d'identité que la spec §8.2 rend possible : l'écart entre le prix affiché et
  la ligne de la compagnie serait un test « Google a-t-il rendu un autre
  itinéraire ? » plus net que le seuil de remise actuel.

## Deux corrections non relues indépendamment

Arrivées après l'unique re-revue de vague prévue par la méthode, vérifiées par
le contrôleur mais pas par un relecteur tiers :
- la contradiction d'affichage de `prix_total` (vérifié : le bandeau choisit
  bien Plus Ultra à 621 € contre LEVEL à 700 €) ;
- la validation du segment retour (vérifié sur le cas réel LIM→BOG : 1 fetch au
  lieu de 2, cause nommée, prix affiché conservé).
