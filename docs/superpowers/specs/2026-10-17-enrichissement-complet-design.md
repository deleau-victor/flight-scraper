# Enrichissement complet et liens OTA

**Date** : 2026-10-17
**Statut** : spec validée, plan à écrire
**Prédécesseur** : [sous-projet 1bis — self-transfer en aller-retour](2026-10-17-self-transfer-aller-retour-design.md)
**Place dans le découpage** : sous-projet **1quater**, devant la source
d'horaires (1ter) — celui-ci porte la valeur du produit, l'autre sa vitesse.

---

## 1. Le problème

**L'enrichissement est la valeur du projet.** Un prix affiché sans son tarif
OTA est le prix que tout le monde voit ; le tarif réservable est ce que
l'outil existe pour trouver. Mesuré le 2026-10-17 sur Plus Ultra MAD→LIM :
**676 € en prix compagnie contre 471 € chez eDreams**, soit 30 % d'écart.

Or le dernier run n'a enrichi que **8 offres sur 55**, soit **15 %**.

Et ce n'est pas un défaut de confort : l'enrichissement sert à **classer**.
Comparer des prix remisés à des prix affichés produit un classement faux par
construction — une offre chère en apparence peut gagner après remise, et une
offre en tête peut la perdre.

### Les quatre causes, mesurées

| cause | offres perdues sur 55 | nature |
|---|---|---|
| **coupe `BOOKING_PANEL_TOP_N = 25`** | **30** | conception |
| chaîne de segments tronquée | 6 | parsing |
| timeouts de panneau | 4 | débit |
| offres self-transfer inépinglables | 7 | corrigé en `9217d5f` |

---

## 2. Objectif et critères d'acceptation

**100 % d'enrichissement sur tout ce qui concourt au classement**, et les
liens OTA de tous les vendeurs de toutes les offres.

Trois critères, vérifiables sur la sortie d'un run :

1. **Aucune offre ne concourt sans avoir été enrichie.** Toute offre entrant
   au classement a vu son panneau, ou porte une étiquette nommant pourquoi
   elle ne l'a pas vu.
2. **Le plancher est rapporté.** Le compte des offres non enrichies est
   affiché avec sa cause, par cause. Une offre perdue en silence est un
   échec du critère, même si le taux global est bon.
3. **Les liens OTA sont capturés** pour TOUS les vendeurs de TOUTES les
   offres — ce qui est le même ensemble que « celles du classement »,
   puisque la coupe disparaît (§3) — horodatés, et leur absence ne retire
   jamais une offre.

### Ce qui n'est PAS un critère

Un taux de 100 % strict. Google ne sert pas de panneau pour tout, et
certaines offres resteront inenrichissables. L'objectif porte sur ce qui est
**atteignable** ; ce qui ne l'est pas doit être compté, nommé et visible.

---

## 3. La coupe top-N disparaît

`BOOKING_PANEL_TOP_N = 25` écarte 30 offres sur 55, qui concourent pourtant
au classement avec leur prix affiché.

**Aucune coupe fondée sur le prix affiché n'est sûre.** La remise mesurée va
de **3,4 %** (dernier run) à **30 %** (Plus Ultra). Tant qu'on ne l'a pas
lue, on ne sait pas laquelle s'applique : une coupe à 10 %, 20 % ou même
30 % du meilleur prix affiché peut écarter l'offre gagnante. C'est le cas
exact que le propriétaire a observé et que le projet existe pour trouver.

`cut_may_have_excluded` — l'avertissement qui signale ce risque sans le
corriger — devient sans objet et disparaît avec la coupe.

**Coût** : environ 110 lectures de panneau au lieu de 50. Aucune
déduplication à espérer : l'agrégation a déjà retiré les doublons, et le
panneau dépend de l'itinéraire COMPLET, aller et retour.

---

## 4. La chaîne de segments : l'appariement cesse de dépendre d'un libellé

### Le défaut, et sa cause exacte

515 vols à une escale ont leur chaîne tronquée au premier segment. Tous ont
`layover_codes = []`.

La cause est dans la docstring d'`extract_layover_codes` :

> *« Ne lève jamais : un format inconnu rend une liste vide. Le signal est
> une pondération de hub, pas une donnée critique. »*

```python
_LAYOVER_CODE_RE = re.compile(r"(?:hr|min)\s*([A-Z]{3})(?=[A-Z])")
```

Elle exige `hr` ou `min` immédiatement avant le code, et une majuscule
immédiatement après. Testé :

| cellule | lu |
|---|---|
| `1 stop2 hr 15 min AMSAmsterdam Airport Schiphol` | `['AMS']` |
| `1 stop12 hr EZE` | `[]` — rien après le code |
| `1 stopOvernight layover EZEBuenos Aires` | `[]` — pas de `hr`/`min` |

**Un signal doux est devenu une dépendance dure sans que son contrat
change.** Écrite pour pondérer des hubs — où une escale manquée ne coûte
rien — cette fonction sert de clé d'appariement, où un `[]` coûte
l'enrichissement entier d'une offre.

La chaîne de conséquences : `[]` → `chain_key(premier, [])` ne correspond à
rien → repli sur le premier segment → `is_pinnable` refuse (à juste titre, un
`MAD-EZE` ne couvre pas un MAD→LIM) → `outbound_segments_field` rend `""` →
offre inenrichissable.

### La correction : trois temps, du plus sûr au plus coûteux

1. **Premier segment unique dans le blob** → on prend la chaîne. Aucun
   texte lu, aucun appel réseau. Cas majoritaire.
2. **Plusieurs chaînes partagent le premier segment** → on départage sur les
   escales lues, comme aujourd'hui. Cette ambiguïté est réelle et
   documentée : `CDG-BCN VY8061` continue tantôt en `BCN-LIM LL2611`,
   tantôt en `BCN-LIM IB2611`. Si les escales manquent, l'ambiguïté est
   **nommée** (`chaine:ambigue`) au lieu de produire un silence.
3. **Ambiguïté non résolue, ou chaîne absente** → une requête de résolution,
   sur le modèle de `resolve_long_haul_async`. C'est le filet, et il ne se
   déclenche que sur le reste.

### Les escales deviennent une SORTIE, pas une entrée

Une fois la chaîne connue, `MAD-BOG + BOG-LIM` dit que l'escale est BOG —
sans regex, sans dépendre d'un libellé que Google change sans préavis. Leur
durée vient de `derive_layover_minutes` sur les `SegmentFacts`, qui tient
compte des DATES : un vol arrivant à 23h40 et repartant à 6h15 fait 6h35 au
sol, là où une soustraction d'heures seules rendrait −17h25.

**La donnée d'escale reste capturée et devient plus fiable.** Le dépôt a
déjà pris ce parti ailleurs — son log dit « 110 min dérivée des heures contre
465 min annoncées par le DOM, la dérivée est retenue ».

`extract_layover_codes` garde son contrat « ne lève jamais, rend `[]` », qui
redevient honnête puisqu'elle n'est plus critique.

---

## 5. La reprise, fondée sur une mesure

Cinq sondes consécutives sur le même profil, même URL : **4, 13, 13, 13, 13
vendeurs**. Un gabarit appauvri n'est donc pas un état mais un **tirage**, et
il se rejoue.

Deux politiques, parce que les deux pannes ne se ressemblent pas :

| panne | détection | reprise |
|---|---|---|
| gabarit appauvri | `div.UUyzUc` présent | rechargement, jusqu'à 3 tentatives |
| timeout | `TimeoutError` sur `wait_for` | temporisation CROISSANTE, jusqu'à 3 tentatives |

**La temporisation doit croître**, et ce n'est pas un détail. Les 4 timeouts
du dernier run sont arrivés APRÈS environ 195 appels de phase 3 : plus on
reprend vite, plus on charge, plus on provoque de reprises. Une reprise
immédiate transformerait une panne de débit en effondrement.

**La reprise change la nature du budget.** Une lecture coûte aujourd'hui une
requête et réussit à environ 70 % ; avec reprise elle coûte entre une et
trois requêtes et réussit bien plus haut. On ne paie la reprise que sur ce
qui a échoué, donc le coût moyen reste proche de un.

---

## 6. Les liens OTA

### Ce que la sonde a établi le 2026-10-17

**Le lien n'existe nulle part avant le clic** : zéro `href`, zéro
`data-url`, zéro `action` dans les lignes de vendeur. Il est construit par
JavaScript au clic et ouvert dans un onglet.

La chaîne se résout en deux sauts :

```
https://www.google.com/travel/clk/f?t=<jeton>
      ↓
https://www.plusultra.com/es-es/booking/select/
      ?adt1&adt2&chd1&chd2&currency&departure1&departure2&destination1…
```

Le jeton `t=` est **lié à la session de la page** : rejoué à froid, il rend
un 404 — vérifié par le propriétaire. **Le lien utile est le second saut**,
et c'est un vrai lien profond : passagers, devise, dates, aéroports.

### Le mécanisme

Ce dépôt n'a aujourd'hui **aucun clic** : tout est en lecture de HTML. Il
faut donc une capacité nouvelle, et son économie tient dans une observation :
la passe d'enrichissement **ouvre déjà le panneau**. Capturer les liens dans
la MÊME visite ne coûte pas un chargement de page, seulement les clics.

Pour chaque ligne de vendeur : cliquer, intercepter la navigation, laisser
la redirection Google se dérouler, **interrompre avant d'entrer chez
l'OTA**, enregistrer l'URL finale, fermer l'onglet.

**Périmètre retenu : tous les vendeurs de toutes les offres.** Environ 715
clics, 15 à 25 minutes de surcoût. Exhaustif, aucune décision à prendre
offre par offre, et rien à regretter — ce qui compte puisque le propriétaire
a explicitement demandé l'intégralité des OTA, un vendeur proche en prix
pouvant être préférable pour sa réputation.

### Un lien manquant n'est jamais bloquant

Si la capture échoue, l'offre garde son prix et son classement ; elle perd
son raccourci. Les liens sont additifs, et aucune panne de clic ne doit
coûter une offre. Étiquette dédiée : `lien:irrecuperable`.

### La péremption, inconnue et assumée

**On ne sait pas combien de temps un lien capturé reste valide.** S'il porte
une expiration, un lien stocké pourrait pourrir avant que l'utilisateur
clique. Décision : **horodater chaque lien** et laisser l'interface dire
« capturé il y a N heures ». On ne prétend rien sur sa validité tant qu'on ne
l'a pas mesurée, et on ne bloque pas le sous-projet dessus.

La mesure demande d'attendre plusieurs heures entre capture et rappel : elle
mérite sa propre sonde, hors de ce sous-projet.

---

## 7. Pannes, étiquettes, tests

### Étiquettes nouvelles

| étiquette | sens |
|---|---|
| `chaine:ambigue` | plusieurs chaînes partagent le premier segment, escales illisibles |
| `panneau:repris` | combien de reprises ont été nécessaires, agrégé |
| `lien:irrecuperable` | le clic n'a pas produit de lien |

Convention du dépôt : une étiquette par cause, comptée et non répétée,
jamais consommée par une autre. Le compteur de fin de passe — ajouté en
`e85a567` — s'étend à chaque cause, **pour que le plancher soit rapporté et
non rangé avec les succès**.

### Tests

**Le clic n'est pas testable sans navigateur.** La parade est celle que le
dépôt emploie déjà pour le réseau : la fonction de capture est **injectée**,
donc toute la logique autour se teste sans Playwright — bornage, association
vendeur/lien, horodatage, dégradation à l'échec, et le fait qu'un lien
manquant ne retire pas l'offre.

Se testent aussi sans réseau : les trois temps de l'appariement de chaîne,
la dérivation des escales depuis la chaîne, les deux politiques de reprise
avec leur temporisation, et le comptage par cause.

Chemins non couvrables, à vérifier au run d'intégration : le clic lui-même,
et le comportement réel de Google sous reprise.

---

## 8. Hors périmètre

- **La source d'horaires payante** (sous-projet 1ter) et les 91 timeouts de
  la Phase 0. Ils partagent la cause de débit traitée ici en §5, mais leur
  correction appartient à l'autre sous-projet.
- **Les itinéraires à deux escales et plus.** Leurs chaînes sont toutes
  tronquées, mais `calculate_score` les écarte avant l'enrichissement :
  les 90 offres du dernier run ont toutes exactement une escale. Corriger
  leur capture ne gagnerait rien tant qu'ils ne concourent pas. À rouvrir si
  le classement cesse de les pénaliser.
- **`google_session.py`**, qui teste un mécanisme abandonné et en tire une
  conclusion sur le pipeline. Consigné au registre, décision à part.

---

## 9. Ce que ce sous-projet apprend, et qui dépasse son périmètre

Trois défauts trouvés le même jour partagent une forme : **du code qui dit
une chose et en fait une autre, parce que son usage a changé sous lui.**

- `extract_layover_codes` se déclare « pas une donnée critique » et sert de
  clé d'appariement.
- `profil:inopérant` affirmait une cause unique sur un signal qui ne pouvait
  pas l'établir, et prescrivait un remède coûteux.
- `google_session.py` conclut « ne branche pas le pipeline dessus » en
  testant un transport que le pipeline a remplacé.

La règle à retenir : **quand une fonction change d'usage, son contrat doit
être relu.** Un commentaire qui décrit l'usage d'hier est pire qu'une absence
de commentaire, parce qu'on s'y fie.
