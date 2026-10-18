# Le volume bride le compte — un TROISIÈME facteur

Soir du 2026-10-18, après quatre runs complets dans la journée.

## Le symptôme

Le 3e run : **159 panneaux appauvris sur 159 lectures**, 477 reprises,
zéro récupération, meilleur prix remonté de 600 € à 652 €. Signature
identique à celle d'une session morte.

Mais le propriétaire est **connecté dans son propre navigateur**, non
automatisé, et n'y voit plus que **2 à 4 vendeurs** au lieu de 13.

C'est le fait décisif. La règle établie le 2026-10-10 —

| loggé | `navigator.webdriver` | vendeurs |
|---|---|---|
| oui | True | 4 |
| non | False | 4 |
| oui | False | **13** |

— ne tient plus pour ce compte. Les deux facteurs sont réunis dans son
navigateur personnel, et le gabarit reste pauvre. **Il existe donc un
troisième facteur, et la mesure disponible désigne le VOLUME.**

## La charge du jour

| | |
|---|---|
| lectures de panneau par run | 145 à 159 |
| reprises « appauvri » au 3e run | 477, soit 3,0 par lecture |
| chargements du 3e run | **636 pour 159 nécessaires** |
| estimation sur quatre runs | **≈ 2 500 chargements de panneau** |

Depuis une seule session, en une journée, sur un point d'accès unique.

## Ma part de responsabilité

La reprise du gabarit pauvre a été rétablie le matin même, sur une
mesure juste : ORY→MAD rendait 3 vendeurs puis 10 à la seconde lecture.
Le tirage existe.

Mais elle n'avait **aucun coupe-circuit**. Quand le gabarit pauvre cesse
d'être un tirage pour devenir le régime, la reprise triple la charge sur
un compte déjà en difficulté — une boucle de rétroaction. Les 477
reprises du 3e run sont du pur gaspillage, et elles ont pu contribuer au
symptôme qu'elles subissaient.

Corrigé : `SEUIL_FUSIBLE_APPAUVRI = 5`. Cinq lectures consécutives
sorties pauvres malgré leurs reprises, et l'on cesse de rejouer pour le
reste du process. À 20 % de tirage, cela ne peut pas arriver par hasard.

## Ce qui reste à établir

Une seule observation, un seul compte, une seule journée. Deux lectures
restent ouvertes :

1. **Bridage lié au volume** — le plus cohérent avec les faits, et le
   seul qui explique le navigateur personnel.
2. **Changement de déploiement chez Google** — possible, mais la
   coïncidence avec 2 500 chargements serait remarquable.

Le contrôle est outillé pour trancher sans risque :

```
uv run python check_profil.py --panneau
```

**Une seule page chargée.** Il rend les trois facteurs : session,
automatisation, et compte de vendeurs sur un itinéraire tiré du dernier
classement — donc jamais périmé. Son verdict nomme le bridage par
volume comme cause probable quand les deux premiers facteurs sont bons
et le panneau pauvre.

Protocole convenu avec le propriétaire : **laisser reposer quelques
heures, puis ce contrôle seul** avant tout nouveau run complet. Si les
13 vendeurs reviennent, c'était temporaire.

## Ce que cet épisode enseigne

Un mécanisme de reprise conçu pour un régime devient nuisible dans un
autre, et il n'a aucun moyen de s'en apercevoir si on ne le lui donne
pas. Le fusible n'est pas une optimisation : c'est la condition pour
qu'une reprise reste défendable.
