# Faits de segment — registre d'exécution, décisions et items différés

Registre d'exécution de `docs/superpowers/plans/2026-10-09-segment-facts.md`,
versé ici parce que ces décisions ne vivent nulle part ailleurs : le plan dit ce
qu'il fallait faire, les commits disent ce qui a été fait, et seul ce document
dit **ce qui a été arbitré en route et pourquoi**.

Sept tâches, une revue par tâche, six rounds de correction, une revue large de
branche et une vague unique. 346 tests au départ, 448 à l'arrivée.

Les lignes `Ruling:` sont des décisions prises par le contrôleur au nom du
propriétaire du projet — chacune avec son motif et son coût si elle est
fausse. Les lignes `minor (deferred)` sont des constats que les revues ont
levés et qu'on a délibérément laissés passer ; la revue finale les a triés, et
ceux qu'elle jugeait bloquants ont été corrigés.

**Quatre défauts majeurs venaient du plan, pas des implémentations** :
le recoupement DOM calé sur le mauvais nœud, une garde `is_pinnable`
tautologique, un jeu de valeurs documenté inatteignable, et deux pièces jamais
câblées l'une à l'autre. Trois ont été trouvés parce qu'un implémenteur a dit
« ton code est faux ici ». Le cinquième et le plus grave — `_hm` rejetant
l'encodage réel des heures de Google — a été trouvé par la revue de branche, en
mesurant sur une capture que le dépôt portait depuis le début.

---

# SDD ledger — plan: docs/superpowers/plans/2026-10-09-segment-facts.md

Spec: docs/superpowers/specs/2026-10-09-segment-facts-design.md (lue, autorité
liante ; le plan en est l'argument).
Isolation : dépôt normal, branche `feat/segment-facts`, pas de worktree lié.
Pas `main`, donc exécution autorisée. BASE de branche : merge-base avec main.

## Scan de pré-vol

### Paires de tâches partageant un fichier ou une interface

| Paires | Produit → consommé | Constat |
| --- | --- | --- |
| T1 ↔ T4 | `utils.py` : `min_layover_minutes` / `derive_layover_minutes` | OK. Deux fonctions distinctes ; le plancher FILTRE, la dérivation MESURE. Aucune interaction. |
| T2 → T3 | `SegmentFacts`, `_at`, `_facts_from_chain_node` | OK, ordre correct. T3 consomme les trois. T3 utilise aussi le kwarg `co2_grams=` du helper que T2 réécrit — défini en T2. |
| T2 → T5 | `SegmentFacts` | OK. `format_segment_facts` sérialise le type de T2. |
| T3 → T5 | `ChainIndex`, `parse_segment_index` | OK. `extract_segment_facts_from_html` les consomme. |
| T4 ↔ T5 | `fast_flights_patch.py` : drapeaux de module | OK sur les noms (`_layover_disagreement_warned` vs `_facts_*_warned`). **MAIS voir F1.** |
| T5 → T6 | `models.py` : champs voisins | OK. `segments_retour` s'ajoute après `segments_facts` ; voisinage de diff, pas de dépendance. |
| T6 → T7 | `booking_enrichment.py` : `apply_panels` et `enrich_offer_async` | **Chevauchement réel** : les deux modifient le `replace(...)` final d'`apply_panels` (T6 `booking_url=`, T7 `enrichment_stage=`) et les sorties d'`enrich_offer_async`. Exécution séquentielle, mais T7 doit ne pas écraser T6 → porté dans le brief de T7. |
| T6 ↔ T7 | `models.py` | OK. `enrichment_stage` après `segments_retour`. |

### Cohérence interne de chaque tâche

| Tâche | Constat |
| --- | --- |
| T1 | OK. Test → implémentation → câblage → docstrings, self-consistant. |
| T2 | **F2** : le test du nœud court affirme `legroom is None`, mais le helper pose `node[14]` dès `length > 14`, et la MESURE dit `[14]` présent 17/17 contre `[31]` 16/17. Le test contredit à la fois le helper et le réel. |
| T3 | OK. L'étape 3 renomme un corps de fonction ; instructions explicites. |
| T4 | **F1** : produit `extract_dom_layover_minutes` et `reconcile_layover_minutes`, testées en isolation — et AUCUNE tâche ne les appelle. Le recoupement de la spec §4.4 serait décoratif. |
| T5 | **F3** : ajoute le champ, les sérialiseurs et le cache, mais rien ne PEUPLE `FlightOffer.segments_facts`. Les sites de construction sont `scrapers/fast_flights_scraper.py:228-234` et `scrapers/self_transfer_builder.py:274-277`, qu'aucune tâche ne touche. La colonne resterait vide à tout jamais. |
| T6 | OK. `format_segment_refs` est bien joignable depuis `booking_enrichment.py`. |
| T7 | OK. Helpers `offer(**overrides)` et `PANEL` existants, vérifiés. |

### Rulings

Ruling: F1 — le recoupement d'escale est câblé dans `extract_segment_facts_from_html` (T5), seul endroit qui tient à la fois le HTML de la ligne et les faits dérivés. Une étape et un test s'ajoutent à T5. — Pourquoi : la spec §4.4 demande un garde-fou, pas deux fonctions mortes. — Coût si faux : un changement de formulation du texte d'escale côté Google passe inaperçu, et on perd le contrôle croisé qui aurait attrapé plus tôt l'attribution d'un retour au mauvais tronçon.

Ruling: F2 — le test du nœud court n'affirme plus que `legroom is None` ; il affirme `legroom == "30 in"` et `co2_grams is None`, conformément aux taux de présence mesurés (`[14]` 17/17, `[31]` 16/17). — Pourquoi : la mesure est l'autorité, et un test faux fait « corriger » du code juste. — Coût si faux : un implémenteur modifie `_facts_from_chain_node` pour satisfaire une assertion erronée.

Ruling: F3 — une étape s'ajoute à T5 pour peupler `segments_facts` aux deux sites de construction d'offre, avec le même `getattr(f, ..., {})` défensif que `segments` utilise déjà pour les objets de cache antérieurs. — Pourquoi : sans elle la tâche livre une colonne vide tout en passant sa revue. — Coût si faux : la frise n'a aucune donnée, et le défaut se découvre au sous-projet 4 au lieu d'ici.

Ruling: F4 — `debug_self_transfer.py:80-83` importe `MIN_LAYOVER_HOURS`, que la
tâche 1 supprime ; mon scan de pré-vol l'avait raté en ne regardant que les
fichiers nommés par le plan. Le script passe à `min_layover_minutes()`, porté
dans le brief de la tâche 1 comme résolution d'ambiguïté. — Pourquoi : laisser
un `ImportError` dans un script de diagnostic est exactement le genre de casse
qu'on ne découvre qu'au moment où on en a besoin. — Coût si faux : le script de
debug lève à l'import ; aucune conséquence sur le pipeline.

## Exécution

BASE de branche (merge-base main) : voir `git merge-base main HEAD`.
Task 1: dispatched (implémenteur haiku, BASE a87db9d) — plancher d'escale selon
le bagage. Résolutions portées dans le dispatch : les deux assertions existantes
ne changent pas (config « checked » → 240 min inchangé), `MIN_LAYOVER_HOURS`
supprimé sans alias, `debug_self_transfer.py` mis à jour (F4), `MAX_LAYOVER_HOURS`
intouché.
Task 1: implémentée (commit 160d392, 348 tests verts, TDD vérifié en échec
  puis en succès). 5 fichiers : config.py, utils.py, self_transfer_builder.py,
  test_self_transfer_passes.py, debug_self_transfer.py (F4).
Task 1: revue dispatchée (relecteur sonnet, a87db9d..160d392, paquet
  review-a87db9d..160d392.diff). Les quatre résolutions du dispatch sont
  portées au relecteur comme exigences, dont la mise à jour de
  debug_self_transfer.py que le brief ne connaissait pas.
Task 1: ⚠️ résolu par le contrôleur — « preuve d'échec non vérifiée ». Vérifié :
  `git show a87db9d:utils.py` ne contient aucun `def min_layover_minutes`, donc
  l'ImportError était le SEUL échec possible. Le rouge est déterminé par le
  code, pas par la déclaration du rapport. Pas un manque.
Task 1: minor (deferred): utils.py — une valeur de BAGGAGE_REQUIREMENT inconnue
  retombe EN SILENCE sur le plancher cabine, c'est-à-dire le plus court, donc le
  plus risqué. `compute_baggage_penalty` (utils.py:157-160) LÈVE un ValueError
  sur exactement la même entrée. Incohérence avec un pattern voisin, et du
  mauvais côté. Classé Minor par le relecteur car la spec ne définit que deux
  valeurs — à TRIER PAR LA REVUE FINALE, d'autant que les tâches 5 et 6
  réutilisent ce motif de lecture de config et pourraient en copier la
  mauvaise moitié.
Task 1: minor (deferred): le rapport d'implémentation cite un commit f7a18aa
  alors que HEAD est 160d392, et nomme un import `max_layover_minutes` qui
  n'existe pas. Le code est juste, le rapport faux — à savoir, puisque le
  rapport est la mémoire persistante des rounds de correction.
Task 1: minor (deferred): formulation maladroite des deux docstrings
  réécrites (plan-mandated, cosmétique).
Task 1: complete (commits a87db9d..160d392, review clean)
Task 2: dispatched (implémenteur sonnet, BASE 160d392) — SegmentFacts et la
  lecture bornée du nœud.
Task 2: implémentée (commits 321d692 helper seul, puis 1bdfaab ; 354 tests
  verts en 0,59 s). Trois doutes remontés par l'implémenteur :
  (a) les 6 tests n'ont échoué que par ImportError, donc aucun n'a été vu
      échouer pour sa raison propre — porté au relecteur comme risque nommé ;
  (b) le commentaire « trois causes / trois drapeaux » compte maintenant
      quatre drapeaux : le diff a rendu son propre commentaire faux ;
  (c) booking_panel.py gagne 122 lignes, non restructuré (conforme au brief).
Task 2: revue dispatchée (relecteur sonnet, 160d392..1bdfaab).
Task 2: revue — spec ✅, qualité « needs fixes ». 1 Important : le test
  « warn once » n'appelle la fonction qu'une seule fois, donc il passerait
  contre une implémentation qui avertit à CHAQUE appel. Risque A confirmé sur
  1 test des 6 ; les 5 autres ont des dents, vérifié par lecture.

Ruling: j'embarque trois Minor dans le round de correction au lieu de les
différer, alors que le processus réserve la boucle aux Important. — Pourquoi :
la boucle est déjà ouverte sur le même fichier, le coût marginal est nul, et
les trois portent sur la MÊME contrainte globale que l'Important (un test doit
avoir des dents). Deux ont une conséquence en aval : `dep_date` et `arr_date`
valent la même chose dans le helper, donc une inversion des index 20/21
passerait inaperçue — et c'est de leur différence que la tâche 5 tire le
décalage de jour affiché ; `carrier_name == "AV"` ne prouve pas qu'on lit un
champ de nom. Le troisième ajoute le cas `isinstance(carrier, str)`, seule
branche de `_operating_from` que rien n'exerce. — Coût si faux : un round de
correction légèrement plus long que le minimum procédural.

Ruling: j'embarque aussi la correction du commentaire périmé (Minor, risque B)
dans le même round. — Pourquoi : le diff a rendu faux un commentaire qui
documente la discipline d'avertissement, et les tâches 3 et 5 ajoutent encore
des drapeaux à ce même bloc — un décompte faux égare précisément les deux
implémenteurs qui vont y toucher. — Coût si faux : rien, c'est une ligne de
commentaire.

Task 2: minor (deferred): `isinstance(x, int)` accepte `bool`. Négligeable,
  aucune donnée Google ne rend un booléen sur ces index.
Task 2: fix round 1/5 dispatché (implémenteur d'origine repris).
Task 2: fix round 1/5 — correctif rendu (commit 431cad3). L'implémenteur a
  démontré chaque test renforcé par MUTATION de l'implémentation (garde et
  drapeau retirés, index 20/21 inversés, carrier_name lu dans flight[0], cas
  isinstance retiré), chacune donnant « 1 failed, 5 passed », mutations
  restaurées. C'est la preuve que l'ImportError ne pouvait pas donner.
  Fichier de tests à 66 passed, suite complète à 354.
Task 2: re-revue ciblée dispatchée (relecteur sonnet, 1bdfaab..431cad3), avec
  consigne de vérifier la restauration des mutations et qu'aucun défaut du
  helper ne masque une mutation.
Task 2: fix round 1/5 (5 addressed, 0 open ; commits 1bdfaab..431cad3).
  Re-revue : aucune casse nouvelle, aucune observation hors périmètre.
  Mutations confirmées restaurées — le diff ne touche booking_panel.py que
  dans le bloc de commentaire.
Task 2: complete (commits 160d392..431cad3, review clean)
Task 3: dispatched (implémenteur sonnet, BASE 431cad3) — ChainIndex et
  l'isolation des faits. Interfaces portées : les 13 champs de SegmentFacts,
  les helpers de la tâche 2, et le fait que le bloc de drapeaux dit
  maintenant « Quatre » — la tâche 3 en ajoute un cinquième.
Task 3: implémentée (commit ebbac5a, 358 tests verts). Preuves par mutation
  fournies et restaurations vérifiées : isolation des faits (seul son test
  tombe), unité du CO₂ (× 1000 → 3 tests tombent, donc l'unité est épinglée
  en trois endroits).
  Deux points remontés, portés au relecteur comme éléments à juger :
  (a) ÉCART AU BRIEF assumé — le `try` des faits est placé APRÈS le contrôle
      de collision, pour qu'une chaîne doublon écartée ne déclenche pas
      d'avertissement de faits ;
  (b) les messages d'avertissement disent toujours « parse_segment_chains : »
      alors que la fonction émettrice s'appelle désormais
      `parse_segment_index` — l'implémenteur a lu l'interdiction de toucher
      la SIGNATURE comme une interdiction de toucher au texte.
Task 3: revue dispatchée (relecteur sonnet, 431cad3..ebbac5a).
Task 3: revue — spec ✅, qualité approuvée, 0 Critical, 0 Important.
  Item A (écart au brief) jugé CORRECT sans réserve : le `try` des faits reste
  son propre `try` et reste avant `refs[key] = segments`, donc « les faits ne
  coûtent jamais une identité » tient ; et ne pas avertir sur un doublon évite
  de consommer le drapeau unique pour une donnée jetée.
  Item B (texte d'avertissement nommant parse_segment_chains) jugé Minor et
  plan-mandated.

Task 3: minor (deferred): les avertissements disent « parse_segment_chains : »
  alors que l'émetteur est `parse_segment_index` — le fichier emploie deux noms
  pour une fonction. Reformuler toucherait des tests qui filtrent sur le texte.
Task 3: minor (deferred): aucun test n'impose « parcouru une seule fois ». Le
  test compare deux dicts, donc il passerait si le passe-plat réimplémentait la
  descente. Un espion sur `_walk_chains` donnerait des dents à l'exigence.
Task 3: minor (deferred): DÉFAUT DE MON PLAN — le test d'unité du CO₂ ne lit
  PAS le DOM. Le div « 671 kg CO2e » est décoratif et l'assertion code 671 en
  dur. Le test garde sa valeur (la mutation ×1000 le fait tomber, en trois
  endroits), mais son NOM promet un recoupement qu'il ne fait pas. À trier :
  resserrer le nom plutôt qu'élargir le test — la tâche 5 fera le vrai
  recoupement DOM dans `_with_layovers`.
Task 3: minor (deferred): aucun test ne couvre le « une fois par process » de
  `_chain_facts_warned`, ni qu'il ne consomme pas les autres drapeaux.
Task 3: minor (deferred): import `chain_key` mort dans un test ; docstring de
  `parse_segment_index` encore celle de l'ancienne fonction, sans mention des
  faits.

Ruling: je NE rouvre PAS de boucle pour ces six Minor, alors que celui sur le
« une fois par process » est de la même classe que l'Important de la tâche 2.
— Pourquoi : le processus réserve la boucle aux Critical/Important, et aucune
n'est ouverte ici — en ouvrir une sur mon seul jugement serait pré-juger sous
un autre nom. Le bon levier est préventif, pas rétroactif : la tâche 5 ajoute
DEUX drapeaux de plus, et je porte dans son dispatch l'exigence d'un test de
« une fois par process » par drapeau, pour que le manque ne se réplique pas.
— Coût si faux : trois drapeaux livrés sans test de leur unicité, à rattraper
par la revue finale qui a cette liste sous les yeux.

Task 3: complete (commits 431cad3..ebbac5a, review clean)
Task 4: dispatched (implémenteur sonnet, BASE ebbac5a) — escales dérivées et
  recoupement DOM.
Task 4: implémentée (commit 42ec235, 369 tests verts : 358 + 11). 8 mutations
  (9 avec une variante), chacune faisant tomber son test visé ; restauration
  vérifiée par `cmp` avant commit. Le test « une fois par process » demandé en
  préventif a été écrit et il a des dents (il tombe sous la mutation « drapeau
  posé mais avertit quand même »). `import re` ajouté à fast_flights_patch.py,
  absent jusque-là. Aucun commentaire de décompte de drapeaux dans ce module,
  donc rien à recaler.
  Contrainte d'interface remontée, À PORTER DANS LE DISPATCH DE LA TÂCHE 5 :
  `extract_dom_layover_minutes` ne lit que la PREMIÈRE cellule `.BbR8Ec` du
  HTML reçu — il faut lui passer le HTML d'UNE SEULE ligne. `_with_layovers`
  le fait déjà (il reçoit `item.html`), mais ce n'est écrit nulle part.
Task 4: revue dispatchée (relecteur sonnet, ebbac5a..42ec235).
Task 4: revue — spec ✅, qualité approuvée, 0 Critical, 0 Important. Le
  relecteur a vérifié lui-même qu'aucune mutation n'a fui et que chaque
  mutation revendiquée ferait tomber son test. Contrat « une seule ligne »
  jugé acceptable (idiome identique à `extract_layovers_from_html`), une
  garde serait même nuisible — sommer plusieurs cellules masquerait une
  erreur de câblage.

Task 4: minor — TRANCHÉ PAR LA MESURE, pas par le jugement. Le relecteur
  signalait qu'une escale « 45 min layover » (sans `hr`) ne matcherait pas.
  Mesuré sur la capture réelle : 24 occurrences de « min layover », dont
  **0 autonome** — toutes précédées de « hr N ». La regex capte 36
  occurrences, 7 durées distinctes : 95, 110, 135, 185, 280, 420, 1500 min.
  La plus courte fait 1 h 35. Limite connue, pas lacune observée ; et si la
  forme apparaissait, `reconcile` garde la dérivée, donc perte du contrôle
  croisé, jamais valeur fausse.

Task 4: minor (deferred): ce que la mesure ci-dessus a fait voir, et qui
  compte plus que le point d'origine — si Google reformule entièrement le
  texte d'escale, `extract_dom_layover_minutes` rend `[]` sur TOUTES les
  lignes et le contrôle croisé meurt partout EN SILENCE, sans aucun
  avertissement. Un garde-fou qui disparaît sans le dire est précisément ce
  que « aucune dégradation silencieuse » interdit. Piste pour la revue
  finale : avertir une fois quand une page portant des lignes à escale rend
  zéro durée DOM.
Task 4: minor (deferred): le contrat « une seule ligne » n'est pas dans la
  docstring d'`extract_dom_layover_minutes` — PORTÉ DANS LE DISPATCH DE LA
  TÂCHE 5 comme exigence, puisque c'est son unique appelant.
Task 4: minor (deferred): pas de test pour la branche « ligne sans cellule
  .BbR8Ec » (rend []). Divulgué par l'implémenteur, hors brief.
Task 4: minor (deferred): les 4 tests de `derive_layover_minutes` vivent dans
  test_layover_extraction.py alors que la fonction est dans `utils`.

Task 4: complete (commits ebbac5a..42ec235, review clean)
Task 5: dispatched (implémenteur sonnet, BASE 42ec235) — sérialisation JSON,
  câblage du recoupement (ruling F1), peuplement des offres (ruling F3), cache.
Task 5: implémentée (commit c6a6032, 386 tests), statut DONE_WITH_CONCERNS.
  5b et 5c câblées, cache en place, deux drapeaux avec leur test « une fois
  par process », 9 mutations vérifiées par cmp.

Ruling: DÉFAUT DE MON PLAN, confirmé par mesure — `_DOM_LAYOVER_RE` (tâche 4)
exige le mot « layover » dans le texte plat de `.BbR8Ec`, où il est ABSENT des
correspondances normales. Mesuré : la regex matche **4 lignes sur 18**,
exactement celles portant le badge « Long layover ». Sur les 14 autres — donc
toutes les correspondances ordinaires — le recoupement DOM était mort.
  Cause de mon erreur : j'avais grepé le HTML ENTIER, où les aria-labels
  contiennent « layover », au lieu de la cellule que le code lit. Même erreur
  que sur le test CO₂ : reproduire la FORME de ma mesure sans sa MÉCANIQUE.
  Troisième occurrence de cette erreur sur cette branche.
  Correction retenue, mesurée à 18/18 : lire l'`aria-label` de `div.sSHqwe`
  dans `.BbR8Ec`, au motif « Layover (N of M) is a X hr Y min layover at … ».
  Elle est strictement meilleure que le texte plat : elle porte l'indice
  EXPLICITE (N of M), donc plus aucune devinette d'alignement avec les
  segments ; elle ne double-compte pas le badge « Long layover » (le texte
  plat rendait [1500, 1500] pour UNE escale) ; et elle garde l'exigence du mot
  « layover », qui empêche de capter la durée totale du vol.
  Routage : corrigé dans le round 1 de la tâche 5 plutôt qu'en réouvrant la
  tâche 4, déjà close — c'est là que le code est câblé et que le doute a été
  levé. — Coût si faux : le recoupement reste décoratif sur 78 % des lignes,
  et le garde-fou du ruling F1 ne garde rien.

Task 5: fix round 1/5 dispatché (implémenteur d'origine repris).
Task 5: fix round 1/5 rendu (commit bd1b62e). 390 tests verts. Source du
  recoupement passée à l'aria-label, tests de la tâche 4 refaits à la vraie
  forme, test de correspondance ordinaire ajouté (le cas 0/14), drapeau
  `_dom_layover_missing_warned` ajouté avec son test « une fois par process ».
  4 mutations, restaurations vérifiées par cmp.
Task 5: VÉRIFICATION DU CONTRÔLEUR — l'implémenteur doutait que ses fixtures
  reflètent le réel plutôt que ma description. Aucune fixture ne peut répondre
  à ça, donc j'ai fait tourner SA fonction sur la capture réelle de 18 lignes :
  **18/18 concordent** avec la mesure que j'avais faite indépendamment
  (280, 95, [], 1500, 420, 95, 185, 110, 135, …). La structure décrite est la
  structure réelle ; les fixtures ne sont pas inventées. Doute clos par la
  mesure, pas par l'autorité.
Task 5: revue de tâche dispatchée (relecteur opus, 42ec235..bd1b62e — toute la
  tâche, le round de correction ayant précédé la revue comme le processus le
  prévoit pour un doute de correction).
Task 5: revue (opus) — spec ✅ sauf l'exigence 5 (usage de M) ❌. 2 Important,
  12 Minor. Le relecteur a vérifié 5b et 5c PAR EXÉCUTION contre les fixtures
  réelles, et a corroboré la correction aria-label par une preuve qu'il n'a pas
  écrite : google_flights_chains.html, committée à la tâche 0 (9d69413),
  contient déjà `aria-label="Layover (1 of 1) is a 2 hr 15 min layover at
  Amsterdam Airport Schiphol…"` dans un `div.sSHqwe`.
Task 5: ⚠️ résolu par le contrôleur — sortie de suite propre. 390 tests, et les
  9 occurrences du marqueur ⚠️ sont toutes des avertissements que des tests
  déclenchent et vérifient exprès. Aucun ne vient du chemin des faits.

Ruling: Important 1 — je retiens la correction FORTE, pas celle de surveillance.
Le relecteur propose au choix de capturer M pour avertir sur `len(found) != M`,
ou de caler les durées par N. Je choisis le calage : surveiller ne dit qu'après
coup qu'on s'est désaligné, alors que la conséquence mesurée est un
`layover_after_min` FAUX stocké sans un mot (quand la dérivée est None, le DOM
devient la valeur retenue — le relecteur l'a vérifié par exécution, 280 rendu
depuis le DOM seul). `extract_dom_layover_minutes` rendra une liste de longueur
M, indexée par N, avec None aux positions illisibles ; `reconcile` traite déjà
None correctement. L'avertissement demandé par l'exigence 5 se déclenche alors
sur un trou précis, pas sur un silence total. — Coût si faux : un changement de
type de retour à répercuter sur les tests de la tâche 4 (assertions actuelles
`[135]`, `[1500]`, `[]` : inchangées sur une escale).

Ruling: Important 2 — je NE le dégrade PAS en Minor, bien que le relecteur m'y
autorise explicitement (il a vérifié par exécution que le comportement est
correct aujourd'hui). — Pourquoi : c'est le même piège « une valeur par défaut
survit à la mutation » que la tâche 2, appliqué à la seconde moitié du
recoupement §4.4 — lequel existe par le ruling F1, pris précisément parce que
ces fonctions étaient mortes. Un garde-fou sans test est la façon dont il meurt
une seconde fois. Un test, round déjà ouvert. — Coût si faux : un test de plus.

Ruling: j'embarque 4 Minor dans le round (3, 5, 6, 10) et je diffère les 8
autres. — Pourquoi : #3 est un commentaire périmé au-dessus du regex réécrit,
nommant des chaînes que le nouveau regex refuse exprès — « exactement le genre
de défaut que ce round existait pour réparer », dit le relecteur ; #5 est une
RÉGRESSION DE COUVERTURE introduite par ce diff (`_OTHER_WARNED_FLAGS` non
étendu, donc le test de désaccord préexistant ne vérifie plus les drapeaux de
faits, et `_SEVEN_MINUS` est un 6-uplet nommé sept) ; #6 est l'absence de
round-trip CSV sur la seule colonne que cette tâche existe à livrer ; #10 fait
qu'un consommateur d'affichage rendrait « aucune escale » précisément à la
correspondance qui porte le risque self-transfer — un commentaire suffit.
— Coût si faux : un round un peu plus long.

Task 5: minor (deferred): #4 `_ref_from_identity_key` perd `operating` en
  silence sur une clé non conforme ; paire asymétrique avec `identity_key`.
Task 5: minor (deferred): #7 DÉFAUT DE MON PLAN — chaque réponse est parsée
  DEUX fois (`extract_segments_from_html` et `extract_segment_facts_from_html`
  construisent chacun leur parseur et leur index). Ma prose disait « en
  réutilisant l'index déjà construit », mon code le reconstruisait ;
  l'implémenteur a suivi le code. Coût + risque de divergence. À TRIER PAR LA
  REVUE FINALE.
Task 5: minor (deferred): #8 import dupliqué du même module dans une fonction ;
  #9 `global` déclaré en milieu de corps ; #11 booking_panel.py à 1303 lignes,
  non signalé par le rapport ; #12 six tests sans mutation nommée (le relecteur
  a vérifié qu'ils tomberaient tous).
Task 5: fix round 2/5 dispatché (implémenteur d'origine repris).
Task 5: fix round 2/5 rendu. 395 tests verts. I1 : liste de longueur M indexée
  par N, None aux labels illisibles, avertissement sur trou précis ; les
  assertions de la tâche 4 n'ont pas bougé. I2 : 3 tests couvrent le chemin
  câblé et tombent tous les 3 sous `from_dom=None`. Minors 5, 6, 10 faits (#3
  l'était déjà au round 1). Mutations I1/I2/I5 vérifiées, restaurations par cmp.
  Doute remonté, jugé CORRECT par le contrôleur : un label dont l'indice
  (N of M) est lui-même illisible est ignoré (position None) faute de pouvoir
  le caler — deviner une position serait pire, et le trou s'annonce quand même.
Task 5: re-revue ciblée dispatchée (relecteur sonnet, bd1b62e..HEAD).
Task 5: fix round 2/5 (6 addressed, 0 open ; commits bd1b62e..6281754).
  Re-revue : alignement vérifié (escale N à l'indice N-1, position None arrivant
  à `reconcile` comme ABSENCE et non comme zéro falsy), assertions de la tâche 4
  confirmées intouchées, implémentation non mutée, doute de l'implémenteur jugé
  correct (le trou s'annonce dans tous les cas tracés).
Task 5: minor (deferred): casse nouvelle Minor — un `N` en doublon fait gagner
  le dernier label, donc un doublon à durée illisible écrase une lecture valide
  par None. Effet CONSERVATEUR : recoupement perdu + avertissement, jamais de
  valeur fausse stockée. Acceptable.
Task 5: complete (commits 42ec235..6281754, 2 fix rounds, review clean)
Task 6: dispatched (implémenteur sonnet, BASE 6281754) — retour épinglé
  persisté et un lien de réservation par billet.
Task 6: implémentée (commit 2b07a95, 411 tests verts, 11 mutations vérifiées),
  statut DONE_WITH_CONCERNS.
  DÉFAUT DE MON PLAN trouvé par l'implémenteur, et c'est le plus sérieux de la
  branche après celui du recoupement : mon `offer_booking_urls` dérivait les
  extrémités du tronçon DES SEGMENTS, puis appelait `is_pinnable` dessus — garde
  vraie par construction, donc inopérante. Mon propre test
  `test_a_partially_known_connection_gets_no_link` échouait contre mon code : un
  lien était rendu vers CDG→AMS pour une offre CDG→LIM, soit un AUTRE
  itinéraire. C'est exactement la classe d'erreur que tout ce projet existe pour
  éviter, et mon auto-relecture de plan ne l'a pas vue alors que j'avais écrit
  le test ET le code qui se contredisent.
  Correctif de l'implémenteur, À FAIRE JUGER PAR LA REVUE : extrémités prises
  sur l'offre pour l'aller et le retour ; pour le self-transfer, garde par
  chaîne (contiguë, partant et revenant à `from_airport`). Il a aussi ajouté la
  garde `is_pinnable` au retour connu dans `tickets_for_offer`, absente du brief.
  TENSION À RÉCONCILIER : `tickets_for_offer` porte un commentaire existant
  disant que les extrémités viennent des segments « jamais des champs globaux
  de l'offre, qui décrivent le VOYAGE entier et non ce tronçon précis ». La
  convention inverse est donc déjà écrite dans ce module.
Task 6: revue dispatchée (relecteur opus — jugement de conception sur trois
  gardes qui interagissent).
Task 6: revue (opus) — spec ❌, qualité « needs fixes ». 3 Important, 8 Minor.
  Le changement de conception de l'implémenteur est jugé CORRECT et bien
  diagnostiqué : le relecteur a vérifié indépendamment que `is_pinnable` sur un
  tronçon à extrémités dérivées se réduit à `if not leg.segments` — un no-op —
  et que les deux écrivains de production valident contre les extrémités de
  l'OFFRE. Mais `load_flights_from_csv` reconstruit les deux champs SANS
  revalidation, donc la garde n'est pas redondante : la conserver est juste.
Task 6: ⚠️ résolus par le contrôleur — (a) suite à 411 tests, 6 avertissements
  distincts tous attendus par des tests, sortie propre ; (b) le défaut Important
  1 reproduit indépendamment : 2 liens rendus pour une chaîne CDG→MAD→CDG sur
  une offre classée CDG→LIM ; (c) l'omission de lien dans la branche
  `if not panels` est consignée ci-dessous comme demandé par le brief.
Task 6: deferred (brief §9) : la branche `if not panels:` d'`apply_panels` ne
  reçoit PAS de lien — décision du plan, pour ne pas mêler enrichissement et
  lien de repli dans une tâche. Une offre non enrichie garde donc son
  `booking_url` tel quel.
Task 6: deferred : une offre self-transfer ne porte qu'UN `booking_url` (le
  premier des quatre) ; `offer_booking_urls` les rend tous. La maquette dit
  « répétez pour chaque billet », donc le sous-projet 4 aura besoin des quatre —
  `FlightOffer` ne peut pas les porter aujourd'hui.

Ruling: les 3 Important entrent en boucle, et je classe l'Important 3 comme le
plus grave des trois bien que le relecteur l'ait listé en dernier. — Pourquoi :
c'est un PRIX FAUX, pas un lien faux. `tickets_for_offer` garde les extrémités
dérivées pour l'aller, donc une offre dont `segments` ne couvre que CDG-AMS
d'un CDG→LIM classé se fait tarifer par `apply_panels` sur l'itinéraire
CDG→AMS, tandis qu'`offer_booking_urls` refuse correctement le lien.
L'utilisateur lit un prix enrichi appartenant à un autre vol, sans bouton et
sans avertissement — dégradation silencieuse, et c'est le classement lui-même
qui est faussé. Le correctif est la ligne déjà appliquée au retour, et le
relecteur a vérifié qu'aucun test existant ne bouge (fixture MAD→LIM,
OUT_LEG MAD→LIM). — Coût si faux : une ligne à revoir.

Ruling: j'embarque 2 Minor (la moitié « legacy » sans dents du test CSV, et
`import config` à remonter au niveau module) et je diffère les 6 autres. Je
diffère en particulier le passage de `locale` en paramètre d'`apply_panels` :
réel, mais ça toucherait la SIGNATURE de la fonction juste avant que la tâche 7
en modifie le corps — coordination payée pour aucun gain de comportement.
— Coût si faux : deux sources pour la locale subsistent, aujourd'hui
indivergeables puisque main.py passe la même valeur.

Task 6: minor (deferred): `offer` non typé sur la fonction critique
  (`booking_panel.py` n'a pas `from __future__ import annotations`) ; deux
  sources de vérité pour la locale ; couche (`offer_booking_urls` décide dans
  un module d'acquisition, placement imposé par le brief) ; `IndexError`
  préexistant sur un champ `segments` malformé (`tickets_for_offer` lève de
  même, donc pas une régression) ; booking_panel.py à 1384 lignes — la
  prochaine addition devrait déclencher un découpage ; 3 tests sans mutation,
  dont un non-régression qui n'a rien à faire tomber (accepté, divulgué).
Task 6: fix round 1/5 dispatché (implémenteur d'origine repris).
Task 6: fix round 1/5 rendu (commit 0de2adb). 414 tests verts. A : extrémités
  de l'aller prises dans l'offre, un aller partiel rend () donc `not-pinnable`
  est annoncé, aucun fetch, prix affiché conservé. B : la garde self-transfer
  exige l'atteinte de `to_airport`, avec un test sur une chaîne contiguë fermée
  sur CDG qui saute LIM. C : les deux docstrings énoncent la vraie règle.
  Mineurs 1 et 2 faits. 4 mutations, restaurations vérifiées par cmp.
Task 6: minor (deferred) — constat honnête de l'implémenteur, et il généralise :
  les lignes `row.get("X", "")` de `load_flights_from_csv` sont REDONDANTES pour
  tout champ dont la dataclass a `""` par défaut — `FlightOffer(**row)` applique
  le défaut quand la clé manque. Le motif est répété pour `segments`,
  `segments_facts` et `segments_retour`, et aucun test ne peut lui donner de
  dents puisque le retirer ne change rien d'observable. Convention inoffensive,
  mais à trier par la revue finale : trois lignes qui ressemblent à une
  protection sans en être une.
Task 6: re-revue ciblée dispatchée (relecteur sonnet, 2b07a95..0de2adb).
Task 6: fix round 1/5 (5 addressed, 0 open ; commits 2b07a95..0de2adb).
  Re-revue : aucune casse nouvelle. Vérifié qu'un vrai self-transfer
  CDG→MAD→LIM→MAD→CDG rend toujours ses 4 liens (la garde d'atteinte
  n'exclut rien de légitime), que le correctif A dégrade HONNÊTEMENT
  (() de billets → `not-pinnable` annoncé, aucun fetch, prix affiché
  conservé), et que le nouveau test self-transfer échoue bien sur la seule
  condition d'atteinte et non sur une condition antérieure.
  Minor 1 jugé réellement traité : l'assertion creuse a été SUPPRIMÉE, pas
  déplacée ; la ligne défensive reste non testable, ce qui est l'état honnête.

Ruling: l'observation hors périmètre de la re-revue entre dans la TÂCHE 7,
pas au registre. Mesuré par moi : sur une offre CDG→LIM self-transfer dont la
chaîne est « CDG-MAD | MAD-CDG », le chemin LIEN rend 0 lien et le chemin PRIX
construit 2 billets tarifables. `self_transfer_segments_field` ne vérifie
`is_pinnable` que tronçon par tronçon, jamais la chaîne entière — en production
l'appelant passe des paires explicites dep→hub→arrival→hub→dep, donc la chaîne
est juste par construction, mais le champ est aussi reconstruit depuis un CSV
SANS revalidation. — Pourquoi la tâche 7 et pas le registre : c'est la même
classe que l'Important A, du côté prix, donc un PRIX FAUX — la conséquence que
j'ai classée la plus grave ; la tâche 7 touche déjà `apply_panels` et
`enrich_offer_async`, et son sujet EST de porter la raison pour laquelle une
offre n'est pas enrichie, ce dont « la chaîne n'atteint pas la destination » est
un cas ; et la garde existe déjà dans `offer_booking_urls` — il s'agit de la
partager, pas de l'inventer. La différer ferait une vague de correction de plus
sur du code enfoui trois tâches plus bas. — Coût si faux : la tâche 7 porte un
objet de plus que son brief, et sa revue devra le juger comme tel.

Task 6: complete (commits 6281754..0de2adb, 1 fix round, review clean)
Task 7: dispatched (implémenteur sonnet, BASE 0de2adb) — enrichment_stage, plus
  la symétrie de garde issue du ruling ci-dessus.
Task 7: implémentée (commit 3d11258, 428 tests verts : 414 + 14), statut
  DONE_WITH_CONCERNS. Garde extraite en `self_transfer_legs` dans
  booking_panel.py, appelée par `offer_booking_urls` ET `tickets_for_offer` —
  partagée, pas dupliquée. Une mutation survivante a été détectée et corrigée
  par l'implémenteur lui-même (son cas « ne part pas de l'origine » était déjà
  attrapé par la fermeture ; remplacé par BCN→CDG→LIM→CDG, qui tombe seul).
Task 7: TROUVAILLE de la garde partagée — elle a refusé les chaînes de NEUF
  tests existants, dont des fixtures internement incohérentes (ex. chaîne
  CDG-MAD + MAD-LIM sur une offre déclarée MAD→LIM : la chaîne part de CDG,
  l'offre dit MAD). Ces tests validaient donc un comportement sur des offres
  que la production ne peut pas produire — même famille que les nœuds à 23
  champs de la tâche 2. L'implémenteur a changé les ENTRÉES, aucune assertion,
  et me le signale pour jugement : porté au relecteur.
Task 7: RUN RÉEL (par l'implémenteur, `main.py --google-only`) — 14 offres,
  toutes `enrichment_stage="ok"`, `booking_url` en `/booking` partout,
  `segments_retour` peuplé partout, `segments_facts` peuplé sauf sur 3 offres.
  Aucune offre self-transfer dans ce run, donc la garde partagée n'y est pas
  éprouvée. Les deux CSV de `data/` ont été restaurés par git checkout.
Task 7: revue dispatchée (relecteur opus — garde partagée sur deux chemins
  d'appel, plus neuf fixtures modifiées à juger).
Task 7: revue (opus) — spec ❌, qualité « needs fixes ». 2 Important, 8 Minor.
  Mon arbitrage de périmètre (fondre la garde dans cette tâche) jugé SAIN : les
  deux moitiés sont la précondition l'une de l'autre — la garde sans
  `enrichment_stage` serait un refus SILENCIEUX, et `not-pinnable` n'aurait rien
  de neuf à annoncer. Le défaut est l'empaquetage (un seul commit), pas le
  périmètre.
  Doute 1 (neuf fixtures changées) : AUCUN test affaibli, vérifié un par un ;
  cinq sont devenues PLUS fidèles à la production. Une seule assertion a perdu
  ses dents (Minor 3).
  Doute 2 : la garde n'est pas trop stricte — un self-transfer à un billet est
  une contradiction dans les termes. L'échafaudage est acceptable mais évitable.
  Mutations re-dérivées à la main par le relecteur : chacune isole bien ce
  qu'elle prétend ; la survivante que l'implémenteur avait trouvée lui-même est
  confirmée, et son remplacement l'isole.

Ruling: Important 1 entre en boucle — une dégradation nommée tamponnée « ok ».
Quand `result.stage != "ok"` mais que le panneau existe (cas `rows-dropped` :
une ligne vendeur perdue, peut-être la moins chère), le panneau est retenu, le
décompte colle, la sortie nominale passe, et `apply_panels` écrit « ok »
littéral — le paramètre `stage` qu'il vient de recevoir est IGNORÉ dans cette
branche. — Pourquoi bloquant : `enrichment_stage` est désormais le seul canal
vers l'interface, donc c'est la dégradation silencieuse que le champ existait
pour supprimer, recréée un étage plus haut. — Coût si faux : une offre au prix
possiblement trop haut se présente comme lue avec succès.

Ruling: Important 2 entre en boucle — QUATRIÈME DÉFAUT DE MON PLAN. L'étape 3
de mon brief fait documenter `panel:no-vendors`, `return-segments:mismatch`,
`pin:exception:…` ; l'étape 5 impose l'agrégation qui rend ces trois étiquettes
inatteignables (chacune `continue` sans ajouter de panneau → l'offre finit sur
`partial:N/M`). Mes deux étapes se contredisent, et c'est le commentaire qui
perd. Jeu réel : `""`, `"ok"`, `not-pinnable:…`, `partial:…` — exactement ce
que le run live a observé. — Pourquoi bloquant : ce commentaire est le CONTRAT
contre lequel le sous-projet 4 sera écrit ; un auteur d'interface coderait trois
traductions qui n'arrivent jamais et aucune pour les deux qui arrivent
toujours. — Coût si faux : un commentaire à réécrire.

Ruling: j'embarque 5 Minor (1 helper mort, 2 clause de garde sans test avec son
cas concret fourni, 3 assertion sans dents — 4e occurrence de cette famille,
5 dates toutes à D1 dans un test nommé « real », 7 assertion décorative) et je
diffère les 3 autres. Je diffère le Minor 4 (`LOOP_LEG`/CDG→CDG) : l'offre est
impossible en production, mais c'est de l'échafaudage sans conséquence de
comportement et y toucher brasse des constantes partagées du fichier async.
Je diffère le Minor 8 (commit unique) : non réparable sans réécrire l'histoire.
— Coût si faux : un round un peu plus long.

Task 7: minor (deferred): #4 `LOOP_LEG` invente une offre CDG→CDG que la
  production ne peut pas émettre ; la forme à deux billets déjà en usage
  prouverait la même chose. #8 un seul commit mêle l'extraction de la garde
  (avec ses neuf éditions de fixtures) et le champ — un bisect ne peut pas les
  séparer.
Task 7: minor (deferred) À FAIRE PAR LE CONTRÔLEUR: #6 l'évidence du run réel
  sur `segments_facts` est inconcluante ET sa cause annoncée est FAUSSE. Le
  relecteur démontre par le code que les 3 offres sans faits viennent très
  probablement du cache DISQUE (`data/cache/round_trip/`), pas d'une absence de
  chaîne — `fast_flights_scraper.py:237-239` le dit explicitement. Je dois
  refaire un run avec ces entrées de cache retirées avant la revue finale, et
  ne pas porter la revendication de l'implémenteur en avant.
Task 7: fix round 1/5 dispatché (implémenteur d'origine repris).

Task 7: Minor 6 RÉSOLU PAR LE CONTRÔLEUR, par la mesure. La tâche 5 (cache) a
  atterri à 10h52. `CDG_LIM_2027-04-29_2027-05-21.json` a été écrite à 00h10 —
  par mes propres runs de la nuit, AVANT le changement — et ne porte la clé
  `segment_facts` sur aucun de ses 83 vols. `BRU_LIM_2027-04-28`, écrite à
  11h54, la porte sur 113/113. Donc : le chemin d'écriture du cache est
  CORRECT, et les 3 offres sans faits du run de l'implémenteur venaient d'une
  entrée au schéma périmé. Sa cause annoncée (« CDG sans chaîne ») était fausse ;
  l'hypothèse du relecteur (cache disque) était juste.

Task 7: OBSERVATION NOUVELLE, à porter à la revue finale — la couverture des
  faits au niveau VOL BRUT est de 29/113 sur BRU→LIM, selon un motif DISPERSÉ
  (`XX..X......XX.XXXX...X...`) et non un préfixe. Ce n'est donc pas « seule la
  première section porte des chaînes ».
  Hypothèse la plus probable, non encore vérifiée : le blob `ds:1` ne porte des
  chaînes que pour les itinéraires que Google rend effectivement dans sa liste
  principale, alors que `fast_flights` rend bien plus de vols (113 ici contre
  ~18-20 lignes affichées mesurées ailleurs).
  Pourquoi ce n'est probablement PAS un problème produit : le pipeline
  n'enrichit que les 25 finalistes au score, et le run de l'implémenteur avait
  `segments_facts` peuplé sur 11 offres sur 14 — les 3 manquantes étant
  expliquées par l'entrée périmée ci-dessus. Donc couverture apparemment
  complète AU NIVEAU DES OFFRES, qui est le seul niveau où la frise sera lue.
  À CONFIRMER par mon propre run cache vidé avant la revue de branche : c'est
  une inférence, pas encore une mesure.

Task 7: fix round 1/5 rendu (commit d4de3e7, 431 tests). Important 1 traité
  (`stage or "ok"`, étiquette agrégée `degraded:N/M billets`, `warnings == ()`
  ajouté au test « ok »). Important 2 traité (jveu réel documenté : "", ok,
  degraded:…, partial:…, not-pinnable:…, et mention que les causes par billet
  vivent dans `warnings`). Mineurs 1, 3, 5, 7 faits. Doute 3 retiré par
  l'implémenteur.

Ruling: j'approuve l'exclusion des avertissements bagage et divergence de prix
de l'agrégation. — Pourquoi : ils qualifient une lecture RÉUSSIE, et les
agréger rendrait `degraded` quasi systématique, donc sans valeur informative —
un champ qui dit « dégradé » presque toujours ne dit plus rien. Documenté dans
le code et le rapport. — Coût si faux : une dégradation de second ordre reste
dans `warnings` au lieu du champ.

Ruling: la clause `all(is_pinnable(l) for l in legs)` de `self_transfer_legs`
est RETIRÉE. Vérifié par moi dans le code : la fonction construit chaque
tronçon avec `from_iata=t[0][0].from_iata, to_iata=t[0][-1].to_iata`, donc
`is_pinnable` y compare une valeur à elle-même — vide par construction, ce que
confirment les 431 tests restant verts sans elle. — Pourquoi la retirer plutôt
que la garder « par prudence » : c'est EXACTEMENT le défaut que ce même
implémenteur m'a signalé à la tâche 6, où je dérivais les extrémités puis les
validais avec `is_pinnable` ; garder la clause serait reproduire sciemment le
défaut qu'il m'a appris. Et une garde qui ne peut pas échouer induit en erreur
le prochain lecteur, qui croira la propriété vérifiée. Les vraies gardes sont
les cinq autres, toutes mutables donc testables. — Coût si faux : si un
appelant futur passait des tronçons à extrémités NON dérivées, la clause aurait
mordu ; le commentaire laissé en place explique pourquoi elle a été retirée.

Ruling: j'approuve l'élargissement de périmètre de l'implémenteur — l'ajout du
contrôle `intact` (trou DANS un billet). — Pourquoi : il l'a découvert en
écrivant le test du relecteur, qui visait `is_pinnable` et a révélé autre
chose ; le test était ROUGE sur le code existant, donc un billet discontinu
(`CDG-MAD` puis `BCN-LIM`) passait au tarif ET au lien. Un test rouge sur le
code existant est une preuve. — Coût si faux : une garde de plus, testée.

Task 7: fix round 2/5 dispatché (une seule décision : retrait de la clause
  vide, avec mutation INVERSE demandée — rétablir la clause et vérifier que 0
  test ne change, pour justifier le retrait par la mesure et non par
  l'argument).
Task 7: fix round 2/5 rendu (commit a942e96). Mutation INVERSE concluante :
  clause rétablie → 431 tests, aucun ne change. Le retrait ne perd rien, prouvé
  par la mesure. Commentaire sur `intact` conservé.
Task 7: re-revue ciblée dispatchée (relecteur sonnet, 3d11258..a942e96 — elle
  couvre les DEUX rounds en une seule passe, puisque le round 2 ne portait que
  sur une décision que l'implémenteur m'avait posée et que la re-revue du round
  1 n'avait pas encore eu lieu).
Task 7: re-revue des rounds 1+2 — tous les constats et les DEUX rulings
  traités, aucune casse. Vérifié : `degraded:N/M billets` est UNE étiquette
  (une seule f-string), atteignable (chemin tracé depuis `result.stage != "ok"`
  avec panneau non nul), « ok » inatteignable dès qu'un billet est dégradé, et
  `stage or "ok"` ne lit JAMAIS `offer.enrichment_stage` donc aucune étiquette
  périmée ne peut fuir. Les cinq clauses de garde restantes sont chacune
  atteignable et couverte par un test nommé. `intact` couvre bien le cinquième
  cas du relecteur.
Task 7: complete (commits 0de2adb..a942e96, 2 fix rounds, review clean)

TOUTES LES SEPT TÂCHES SONT COMPLÈTES. 431 tests verts (346 au départ).
Reste : vérification du contrôleur par run sur données fraîches, puis revue
large de branche.

## Vérification du contrôleur — run sur données fraîches, cache DÉSACTIVÉ

CDG→LIM, 3 combinaisons, `USE_CACHE = False` pour qu'aucune donnée ne vienne
d'un schéma périmé. 0 cache / 3 réseau confirmé dans la sortie.

Résultat : 2 offres au classement final, et sur les DEUX —
  `segments_facts` peuplé (771 et 722 caractères de JSON),
  `segments_retour` peuplé,
  `booking_url` pointant sur `/booking`,
  `enrichment_stage = "ok"`.
→ La couverture des faits AU NIVEAU DES OFFRES est donc complète sur données
fraîches. L'inférence notée plus haut est confirmée PAR LA MESURE. La
couverture de 29/113 au niveau vol brut n'est pas un problème produit : seules
les offres finalistes portent la frise.

La troisième combinaison a produit `not-pinnable:CDG→LIM 2027-04-30`, refusée
correctement, et absente du CSV final puisque seules les offres enrichies y
sont rendues (cohérent avec l'item différé sur FINAL_RANKING_CSV).

### Deux signaux nouveaux, pour la revue finale

1. **Le recoupement d'escale A FIRÉ sur données réelles** :
   « escale : 280 min dérivée des heures contre 515 min annoncées par le DOM —
   la dérivée est retenue ». Le garde-fou du ruling F1 fonctionne donc en
   production, et il signale un écart de 235 minutes — pas un arrondi. Reste à
   savoir laquelle des deux sources se trompe ; c'est précisément ce que ce
   recoupement existe pour rendre visible, et il l'a rendu visible dès le
   premier run complet.

2. **`price-above-displayed` n'est plus explicable par le cache.** Ce matin
   l'écart 945 € réservable contre 898 € affiché avait deux explications
   possibles, dont « le prix affiché vient du cache ». Le cache est désactivé
   ici, donc cette explication est ÉCARTÉE : Google affiche réellement 898 € et
   son panneau ne propose pas mieux que 945 €. La prémisse du projet — les prix
   d'agence sont PLUS BAS, mesurée à 14-15 % sur MAD→LIM — ne tient donc pas
   sur cet itinéraire-ci, où le réservable est 5 % plus HAUT. À porter à la
   revue finale et au registre produit : le signe de l'écart n'est pas
   garanti, et l'interface doit savoir l'afficher dans les deux sens.

## Revue large de branche (opus) — NON MERGEABLE

1 Critical, 5 Important, 7 Minor, et un triage complet des 41 entrées du
registre. Le bloqueur n'était PAS dans le registre.

C1 — `_hm` rejette l'encodage réel de Google. VÉRIFIÉ PAR MOI sur
`tests/fixtures/google_flights_chains.html`, la capture committée à la tâche 0 :
6/38 valeurs d'heure rejetées (15 %), 6/19 segments sans heure affichable
(31 %). Google omet les zéros de fin et code l'heure 0 par None — `[8]` vaut
08:00, `[None, 45]` vaut 00:45. Contrôle INDÉPENDANT refait par moi
(« départ + sg[11] == arrivée » au décalage horaire entier près) : 19 cohérents,
0 incohérents. L'hypothèse est mesurée, pas supposée.
Conséquence en chaîne, et c'est elle qui rend le défaut grave : quand une heure
voisine tombe pile, `derive_layover_minutes` rend None, donc
`reconcile_layover_minutes` retombe sur le DOM SANS avertir (par conception —
« ce n'est pas un désaccord »). Donc 22 % des `layover_after_min` viennent en
silence de la source que §4.4 déclare explicitement ne pas croire — sur une
branche dont le propre run a mesuré ces deux sources en désaccord de 235
minutes. C'est la réponse à ma question « quelque chose en aval peut-il stocker
une valeur fausse » : oui, et c'est ce chemin.
QUATRIÈME OCCURRENCE de mon erreur récurrente, et le relecteur la nomme : la
§2.2 de ma spec mesurait la PRÉSENCE des champs, et `_hm` l'a lue comme une
garantie de FORME. J'ai mesuré lesquels étaient remplis, jamais quelle forme
ils prenaient.

Ruling: la vague de correction contient C1, I1, I3, I5, le correctif du `N` en
doublon, les trois « must fix » du registre, et les correctifs de documentation.
— Pourquoi : tous sont dans les fichiers que C1 touche déjà ou tiennent en une
ligne, et le processus prévoit UNE vague puis UNE re-revue ciblée.

Ruling: I2 (double parsage de chaque réponse) est DIFFÉRÉ au premier commit du
sous-projet 2, avec le découpage de fichier. — Pourquoi : le risque qu'il
atténue est aujourd'hui NUL — le relecteur a vérifié ligne à ligne que les deux
itérations sont identiques — et le coût n'est pas visible par l'utilisateur. Un
refactor structurel au moment de fusionner est exactement le brassage contre
lequel le relecteur met lui-même en garde pour le découpage. — Coût si faux :
226 parsages par ligne au lieu de 113 sur une réponse de 113 vols, et deux
copies à garder en phase jusqu'au sous-projet 2.

Ruling: le DÉCOUPAGE de `booking_panel.py` (1415 lignes) est différé au
sous-projet 2, aux deux coutures que le relecteur nomme —
`scrapers/segment_index.py` (~480 lignes, seul bloc avec sa propre discipline
de drapeaux) et `scrapers/offer_links.py` (~150 lignes, qui résout au passage
le `offer` non typé et la question de couche). — Pourquoi : mon propre seuil
(« la prochaine addition devrait déclencher un découpage ») a bien sauté, mais
600 lignes déplacées touchant cinq fichiers de test pendant une fenêtre de
fusion cachent une régression. — Coût si faux : un fichier de 1415 lignes de
plus dans le sous-projet 2.

Ruling: le relecteur juge mon ruling a942e96 « bon diagnostic, mauvais remède »,
et il a raison. Supprimer la clause était juste (elle était morte telle
qu'écrite), mais ce qu'elle VISAIT — « ces segments décrivent un voyage
praticable » — n'est pas vide : c'est la contiguïté, et `_is_contiguous` existe
déjà. Replier la contiguïté dans `is_pinnable` la fait mordre aux SIX sites
d'appel au lieu d'un. La mutation inverse prouvait que la clause était morte ;
elle ne prouvait pas que la garde était inutile, et j'ai traité le second comme
découlant du premier. Corrigé dans la vague (I1).

Ruling: I4 (biais de classement quand le réservable > l'affiché) est documenté
maintenant, et la DÉCISION DE POLITIQUE remonte à l'utilisateur. — Pourquoi :
une offre qui échoue à l'enrichissement garde le prix AFFICHÉ, donc quand le
réservable est plus haut, ne pas mesurer FLATTE l'offre — le pipeline classerait
un 898 € non mesuré au-dessus d'un 945 € mesuré, pour le même itinéraire, et
celui qu'il classe premier n'a ni prix réservable ni lien. Le signe du biais
suit désormais le signe de la remise, que je viens de mesurer comme dépendant
de la route. Ce n'est pas à moi de trancher comment classer. — Coût si faux :
le classement garde un biais dont le sens n'est pas garanti.

Task FINAL: vague de correction unique dispatchée (implémenteur sonnet).

## Re-revue de la vague — MERGEABLE

Tous les constats traités, les cinq divulgations acceptées, aucune casse
nouvelle, aucun élément hors périmètre dans le diff. C1 vérifié par le
contrôleur sur la vraie capture : 0/38 valeurs rejetées (6/38 avant), 0/19
segments sans heure (6/19 avant), contrôle indépendant toujours à 19/19.
448 tests.

Résidus parqués, tous mineurs, aucun bloquant (il n'y a pas de seconde vague) :
- `_layover_disagueement_count` est écrit et testé mais jamais imprimé : un
  opérateur ne voit pas la taille de la queue des désaccords. Une ligne de fin
  de run la fermerait.
- le test d'I1 appelle `is_pinnable` directement plutôt que par l'appelant
  aller-retour que le constat nommait — adéquat puisque le correctif est dans
  la fonction partagée, mais moins proche de l'usage.
- le drapeau `missing` (des trois issus du découpage) n'a pas son propre test
  « une fois par process » dans ce diff ; les deux autres l'ont.
- la colonne « Présent » du tableau §2 de la spec dit encore 17/17 là où la
  preuve dit 19/19.
- `_hm` accepte `[None, None]` comme 00:00 et les booléens comme entiers.
- l'ancien nom du test CO₂ survit dans le document de plan, archive historique.
