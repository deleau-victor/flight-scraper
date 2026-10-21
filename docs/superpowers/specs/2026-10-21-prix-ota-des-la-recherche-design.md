# Le prix OTA dès la recherche

> **Cette spec a d'abord conclu l'inverse.** Sa première version
> affirmait qu'un simple paramètre d'URL suffisait. C'était faux, et le
> contrôle de constructibilité l'a établi avant toute ligne de code. La
> réfutation est conservée en bas : une erreur de méthode se réapprend
> moins vite quand on l'efface.

## Ce qui est établi

Le scraper lit le **prix compagnie** sur chaque ligne de chaque
recherche. Pour Plus Ultra MAD↔LIM, il lit 676 € là où le prix
réservable est 571 €.

La cause n'est **pas** un paramètre manquant. C'est une **interaction**
entre deux facteurs, de la même forme que celle découverte le
2026-10-10 pour le panneau (« loggé × non-automatisé »).

Mesuré le 2026-10-21, même itinéraire, même minute :

| Client | jeton `EgQIABABIgA` (production) | jeton `EgYIACACKAkiAA` |
|---|---|---|
| **Chromium anonyme** (transport des recherches) | 676 € | **676 €** |
| **Firefox + profil connecté** (transport du panneau) | 676 € | **571 €** |

Les deux facteurs sont nécessaires. Le jeton seul ne fait rien — pire,
en anonyme il ramène le nombre de vols de 157 à 11 sans améliorer un
seul prix. La session seule ne fait rien non plus : sept cycles avec
session vérifiée vivante, 14 pages, prix inchangé.

### Le prix ainsi obtenu est le meilleur prix réservable

Vérifié contre le panneau, au centime :

| Itinéraire | recherche (connecté + jeton) | minimum du panneau | gabarit |
|---|---|---|---|
| MAD→LIM PU301/302 | 571 € | 571 € (11 vendeurs) | riche (`AnvSgb`+`VUq8W`) |
| CDG→LIM AC871/88 | 701 € | 701 € (12 vendeurs) | riche |

Le panneau à 11 vendeurs porte eDreams à 573 € et lastminute à 571 € :
le minimum du gabarit **riche** est bien 571 €. Les 471 € consignés le
2026-10-10 concernent un autre couple de dates (30/04–21/05), pas une
strate inatteignable.

### Portée

Le jeton est portable d'une recherche à l'autre — vérifié sur trois
itinéraires différents de celui qui l'a produit. Dans le client
connecté, son effet sur le prix le plus bas : MAD→LIM 560 → 548 €,
CDG→LIM 733 → 701 €, ORY→LIM 1108 → **701 €** (−37 %).

Sur ORY→LIM, le moins cher devient une offre « Correspondance
autonome » : un self-transfer que **Google construit lui-même** et que
nous ne voyons jamais.

## Intention

Que `prix_billet` porte le **meilleur prix réservable** dès la
recherche. Le classement devient honnête sans enrichissement, les
coupes trient sur le bon nombre, et les offres aujourd'hui écartées sur
un prix compagnie — Plus Ultra en tête — reviennent dans la course.

**Le propriétaire a tranché l'arbitrage** : si c'est ce qui donne les
meilleurs prix, on le prend, et on travaille à ne pas atteindre le
bridage plutôt qu'à l'éviter en renonçant.

## Le budget de charge, chiffré

C'est la contrainte structurante, elle a donc sa place ici et non en
annexe.

| | chargements sur le compte connecté, par run |
|---|---|
| aujourd'hui (panneaux seuls, avec mémo) | **93** |
| après bascule (136 recherches + ~30 panneaux) | **166** |
| seuil de bridage observé le 2026-10-18 | ≈ 2 500 / jour |
| marge | **≈ 15 runs complets par jour** |

Les 2 500 du 2026-10-18 venaient de quatre runs **avec reprises à trois
tentatives** — 636 chargements chacun — plus une campagne de sondes.
Pas d'un usage normal.

Détail des 136 recherches : 2 calendrier, 29 phase 2 Google, 105
tronçons self-transfer.

## Objectifs

1. **Les recherches passent par le transport connecté, avec le jeton**,
   et le prix lu est le prix réservable.
2. **Chaque prix sait d'où il vient.** Une entrée de cache porte la
   sorte de prix qu'elle contient. Sans ce marqueur, un run dégradé
   remplit le cache de prix compagnie indiscernables des autres.
3. **Le run surveille sa propre charge** et la rapporte, avec un budget
   explicite.
4. **La lecture de panneau se réduit aux offres affichées** — vendeur,
   franchise bagage, liens. Décision du propriétaire.
5. **Les offres « Correspondance autonome »** deviennent une source à
   part entière. Décision du propriétaire.

## Deux décisions de plus, prises par le propriétaire

Soulevées par le contrôle de constructibilité, et tranchées avant le
plan.

### Le total d'un self-transfer est le total RÉELLEMENT ACHETABLE

Chaque tronçon garde son meilleur prix OTA, et `prix_billet` en est la
somme — même si les trois viennent d'agences différentes. C'est le prix
le plus bas atteignable, et le détail de l'offre nomme déjà chaque
vendeur.

Contrepartie assumée : **c'est trois achats, pas un.** Le rapport doit
le dire aussi clairement qu'il dit déjà « à réserver en 2 billets
séparés ». Un total qu'on croit payer d'un coup et qui demande trois
transactions chez trois agences serait une promesse trahie.

Conséquences à vérifier par le constructeur : le plafond de bruit
`30 < prix < SELF_TRANSFER_LEG_PRICE_CEILING` et le modèle de pénalité
bagage (`BAGGAGE_*_COST_ONE_WAY`, « par trajet simple ») ont été réglés
sur des prix compagnie. Décrivent-ils encore ce qu'on somme ?

### Le doute d'identité se refonde sur le panneau

Aujourd'hui, `price_divergence_warning` doute quand la remise dépasse
40 % — son but déclaré est de soupçonner que **Google a rendu un autre
itinéraire que celui classé**, pas que le prix est bas. Quand
`prix_billet` portera déjà le prix OTA, la remise vaudra ~0 par
construction et la règle ne se déclenchera plus jamais.

`prix_reservable` est donc **conservé** comme minimum du panneau, et le
doute se reformule : on s'inquiète quand le minimum du panneau s'écarte
du prix de recherche. C'est exactement l'audit d'équivalence de
l'objectif 2 — le même mécanisme sert à surveiller le régime de prix
**et** l'identité de l'itinéraire, sans un chargement de plus.

Note pour le constructeur : la constante
`BOOKING_PANEL_MAX_PLAUSIBLE_DISCOUNT` et son commentaire (« les
remises mesurées plafonnent à 15,5 % ») sont contredits par les −37 %
mesurés sur ORY→LIM. Elle demande une décision dans un sens ou l'autre,
pas d'être laissée en place sans être lue.

## Non-objectifs

- Le **filet de résolution** des chaînes tronquées : sous-projet
  suivant.
- Le **rangement du cache** (`rt_` dans un dossier `one_way`) : après.
- **Décoder** le jeton. On connaît son effet, pas sa grammaire.
- Retirer les coupes de `search_leg`. Une fois l'entrée corrigée, elles
  trient sur le bon nombre.
- La capture des **liens OTA** : sa couture est incohérente et son coût
  réel (un chargement par offre) demande une décision distincte, déjà
  consignée en mémoire projet.

## Anti-objectifs

- **Remélanger deux sortes de prix dans la même colonne.** Le cache
  actuel en contient déjà deux sans marqueur. En ajouter une troisième
  en silence aggraverait le mal qu'on soigne.
- **Dégrader en silence.** Si la session meurt en cours de run, les
  prix redeviennent des prix compagnie **sans rien casser**. Une hausse
  silencieuse de 100 € sur chaque ligne ressemble à une hausse du
  marché. C'est le risque principal de ce projet.
- **Faire exploser la charge sans le voir.** 166 chargements par run
  sont tenables ; 636 l'étaient aussi jusqu'à ce que quatre runs se
  suivent.

## Contraintes

- **Durée de vie de la session : ~30 minutes d'usage observées.** Un run
  complet dure autant ou plus. **C'est l'inconnue critique de ce
  projet** : si la session meurt au milieu, la moitié des prix bascule
  sans avertissement. À mesurer avant de concevoir le reste.
- **Verrou de locale du panneau** : `parse_booking_options` n'accepte
  que `en-US`. Les recherches tolèrent `hl=fr`.
- **Deux transports distincts** aujourd'hui : Chromium anonyme pour les
  recherches (`fast_flights_patch`), Firefox à profil pour le panneau
  (`booking_panel.fetch_html_async`). Les réunir est le cœur du
  travail — et `launch_persistent_context` prend un **verrou exclusif**
  sur le profil, d'où la copie privée par contexte déjà en place.
- **`CACHE_VERSION` passe à 2.** Le sens de `prix_billet` change ; les
  entrées actuelles se reliraient comme des prix OTA. Le propriétaire a
  explicitement accepté de perdre le cache.
- **Le jeton de production est `EgQIABABIgA`**, déjà présent dans
  `fast_flights/core.py:30`. Il s'agit de le **remplacer**, pas
  d'ajouter un paramètre.

## Ce qui est laissé au constructeur

- **Comment réunir les deux transports** sans perdre ce que chacun
  porte : consentement RGPD, furtif, copie de profil, verrou exclusif.
- **Comment attendre** que les prix OTA soient arrivés. `.IrPQJb`
  bascule à t+1,5 s mais les prix arrivent parfois à t+4–6 s : le
  marqueur ne suffit pas. Scruter la stabilité du prix minimum est une
  piste, avec un plafond.
- **Comment détecter la bascule de régime en cours de run** et quoi en
  faire : avertir, interrompre, ou marquer les lignes concernées.
- **La forme du marqueur de sorte de prix** dans les entrées de cache.
- **Le traitement du risque des offres « Correspondance autonome »** :
  elles arrivent par `flight_to_offer` avec `self_transfer=False`, donc
  sans la pénalité de 80 €, sans les planchers d'escale et absentes du
  panneau self-transfer. Laisser cela tel quel les ferait devancer nos
  propres constructions équivalentes sans que l'utilisateur sache que
  les billets sont séparés.

## Ce qu'il faut mesurer avant de planifier

1. **La durée de vie réelle de la session** sous charge de run : est-ce
   le temps ou le nombre de chargements qui l'use ?
2. **Une capture HTML d'une page de recherche au régime riche**,
   committée en fixture. Aucune n'existe : toutes les fixtures datent
   du 2026-10-08/09, avant cette découverte. Sans elle, le mécanisme
   d'attente et le parsing ne peuvent se développer que contre le site
   vivant — ce que la contrainte de charge interdit.

## Comment on saura que c'est réussi

1. `prix_billet` de Plus Ultra MAD→LIM vaut **571 €**, pas 676 €.
2. Le meilleur prix du classement baisse, et des offres aujourd'hui
   coupées apparaissent.
3. Le run rapporte sa charge et la sorte de prix de chaque ligne.
4. Une session qui meurt en cours de run **le dit** au lieu de laisser
   les prix remonter.

---

## La réfutation, conservée

La première version de cette spec affirmait : « Nos URL de recherche ne
portent aucun `tfu`, donc Google sert l'onglet des prix compagnie. Avec
le jeton, la même URL rend les prix des agences. »

Trois prémisses fausses, toutes trouvées par le contrôle :

1. **Les recherches de production portent déjà un jeton** —
   `tfu=EgQIABABIgA`, dans `fast_flights/core.py:30`. La colonne « sans
   tfu » de la première version décrivait une URL nue que la production
   n'émet jamais.
2. **Les mesures ont été prises dans le mauvais client.** Les
   recherches passent par Chromium anonyme ; toutes mes sondes
   utilisaient Firefox + profil connecté, le transport du *panneau*.
3. **Le jeton seul ne fait rien.** Dans le transport de production, les
   deux jetons rendent 676 €. Le mien y est même nuisible : 157 vols
   deviennent 11, sans un prix de mieux. Il aurait été déployé.

La leçon est celle que le registre du 2026-10-10 énonce déjà, et que
j'ai enfreinte une troisième fois cette semaine : **on ne peut pas
éliminer un facteur en le testant dans un régime où la sortie est
saturée par un autre.** Ici deux variables avaient bougé entre la
mesure et la réalité — le jeton et le client — et une seule était
regardée.
