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

- **Correspondances : limite levée** (branche `feat/pinnable-connections`).
  Une version antérieure de ce document affirmait qu'une correspondance n'était
  pas épinglable ; c'était faux, et la limite était dans notre extraction, pas
  dans le `tfs`. `parse_segment_chains` lit maintenant la chaîne complète dans
  le blob `ds:1`, la sérialisation a ses trois niveaux, et `tickets_for_offer`
  lit toutes les entrées. Mesuré : 82 vols sur 83 reçoivent leur chaîne en
  passant par le scraper réel, un `tfs` à 2+2 segments rend un panneau peuplé
  (KLM 1269 €, Air France 1362 €).
  L'inconnu « lequel des deux numéros de code-share le `tfs` attend » est
  tranché : ni l'un ni l'autre par convention fixe — Google mêle marketing et
  opérateur d'un segment à l'autre (`CDG-AMS AF1340` puis `AMS-LIM KL743`), et
  `sg[22]` porte le vol tel qu'il le nomme lui-même. `sg[15]`, la liste des
  numéros code-share, est ignorée.
- **Jamais obtenu : un run `main.py` ininterrompu rendant un prix d'agence sur
  une correspondance.** Les pièces sont vérifiées séparément (chaînes extraites
  par le scraper réel, `tfs` multi-segments acceptée par Google), jamais bout en
  bout en une seule exécution — un `Timeout 12000ms` intermittent au rendu
  coupait le run, alors qu'un appel isolé rendait ses 83 vols aussitôt après.
  C'est la vérification qui manque, pas une panne identifiée.
- **Conséquence mesurée sur CDG→LIM** : le seul direct est AF500, qui classe
  9e au score (1137 € contre 898 €) et que `TOP_FLIGHTS_PER_COMBO = 3` coupe ;
  les retours passent par Bogotá ou Montréal. Les correspondances étant
  désormais épinglables, l'enrichissement n'y est plus structurellement
  bloqué — mais la valeur reste sur le chemin **self-transfer**, où chaque
  tronçon est un one-way direct.
- **La liste de vendeurs dépend de la session** : 4 en anonyme contre 13 en
  session connectée. Le minimum a coïncidé 3 fois sur 3 (571/571, 646/647,
  et le contrôle live à 647), mais ce n'est pas une preuve. Le minimum capturé
  est traité comme une borne supérieure du prix atteignable.
- **Les variantes tarifaires par vendeur** (bouton « View options ») sont hors
  périmètre : un clic par vendeur serait prohibitif.

## Mineures connues, non bloquantes

- `reporting.py` n'a de tests que sur les colonnes de prix de `_render_top_score`.
  Une permutation ailleurs dans la table de 19 colonnes passerait inaperçue.
- La présence du blob `ds:1` est détectée par une regex sur `key: 'ds:1'`. Si
  Google reformule cette syntaxe sans retirer le blob, la page serait classée
  « bénigne » en silence (aucun avertissement) au lieu de « format dérivé ».
  Limite inhérente à une détection par regex, inchangée par les fixes de cette
  branche — mais le silence est ici du mauvais côté : c'est le seul chemin de
  dégradation de `parse_segment_chains` qui n'avertit pas.
- Le `raise ValueError("blob ds:1 absent")` d'`_extract_ds1_payload` est du code
  mort quand on passe par `parse_segment_chains`, qui pré-filtre ce cas. Gardé
  pour que la fonction reste correcte appelée seule (tests, futurs appelants).
- `baggage_detail` n'a pas de parseur inverse, contrairement à `booking_options` ;
  l'interface web devra le parser contre une convention tenue par deux
  littéraux de chaîne dans des modules différents.
- `is_airline` est capté et persisté mais jamais utilisé pour le contrôle
  d'identité que la spec §8.2 rend possible : l'écart entre le prix affiché et
  la ligne de la compagnie serait un test « Google a-t-il rendu un autre
  itinéraire ? » plus net que le seuil de remise actuel.

## Corrections non relues indépendamment

Arrivées après l'unique re-revue de vague prévue par la méthode, vérifiées par
le contrôleur mais pas par un relecteur tiers :
- la contradiction d'affichage de `prix_total` (vérifié : le bandeau choisit
  bien Plus Ultra à 621 € contre LEVEL à 700 €) ;
- la validation du segment retour (vérifié sur le cas réel LIM→BOG : 1 fetch au
  lieu de 2, cause nommée, prix affiché conservé) ;
- le fix round 2 de `feat/pinnable-connections` (`1fde291`) : la descente de
  l'arbre JSON passée dans le `try` qui l'entourait déjà. Relevée par la
  re-revue du round 1, corrigée par le contrôleur sans troisième revue, le
  diff tenant en trois lignes. Vérifié que le test ajouté échoue sans le fix
  (`RecursionError` traverse `parse_segment_chains`) et passe avec.
