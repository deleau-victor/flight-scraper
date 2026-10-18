# Deux phénomènes distincts, confondus toute la journée

**À lire d'abord.** Ce document couvre deux causes indépendantes qui
produisaient le même symptôme — un panneau à 2-4 vendeurs :

1. **Un bridage réel par le volume**, observé dans le navigateur
   PERSONNEL du propriétaire pendant ~3 heures après ≈ 2 500
   chargements. Transitoire, levé seul. C'est la section ci-dessous.
2. **Des copies de profil incohérentes**, prises sous un Firefox vivant
   trois fois dans la journée. C'est ce qui a faussé tous les
   diagnostics côté scraper, y compris les « sessions expirées ».

Les confondre a coûté la journée. Le premier se reconnaît à ce qu'il
touche AUSSI le navigateur personnel ; le second non.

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

## TRANCHÉ : le bridage est TEMPORAIRE, ~3 heures

Après environ trois heures sans aucune requête, le propriétaire a
retrouvé **l'intégralité des OTA** dans son navigateur.

Cela écarte l'hypothèse d'un changement de déploiement chez Google et
confirme le bridage lié au volume. Ce n'est pas une restriction de
compte : c'est une limitation transitoire, qui se lève d'elle-même.

Ordre de grandeur à retenir : **≈ 2 500 chargements de panneau en une
journée déclenchent le bridage ; ≈ 3 heures de repos le lèvent.** Une
seule observation, donc un ordre de grandeur et non un seuil.

Note : la copie de session du scraper, elle, était toujours expirée au
rétablissement. Les deux problèmes sont indépendants — le navigateur du
propriétaire et `ff-profil` ne partagent rien après la copie.

## La charge est gonflée de 41 % par des doublons

Mesuré sur le classement du 3e run :

| | |
|---|---|
| offres au classement | 81 |
| lectures de panneau demandées | **159** |
| URL **distinctes** | **93** |
| doublons | **66, soit 41 % de la charge** |

Certaines URL sont demandées quatre fois. C'est structurel : les offres
self-transfer se combinent depuis un même pool de tronçons, donc le même
`tfs` revient parmi plusieurs offres.

La §11 de la spec du panneau le prévoyait — « une passe d'analyse ne
doit pas refetcher ce qu'elle vient de lire » — et le registre du
2026-10-08 le liste comme non implémenté, avec exactement ce motif. Son
coût est maintenant chiffré, et son risque s'est matérialisé.

Un mémo par `tfs` dans la passe d'enrichissement ramènerait 159 lectures
à 93. Combiné au fusible, le pire cas passe de 636 chargements à une
centaine — un facteur six.

## Le contrôle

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

## Toutes les copies de profil du jour étaient douteuses

Vérifié au contrôle de 14:00 : **Firefox tournait pendant la copie**, et
son `cookies.sqlite-wal` portait 557 Ko d'écritures non reportées que la
copie n'a pas prises.

La procédure du registre du 2026-10-10 dit « FERME-le entièrement », et
elle a été violée trois fois dans la journée — à chaque fois juste après
avoir vérifié les OTA dans le navigateur, donc au pire moment. Chacun
des diagnostics qui ont suivi s'appuyait sur une copie dont la
cohérence n'était pas garantie.

C'est aussi l'explication la plus simple des « sessions qui expirent en
quelques heures » observées toute la journée.

**Une procédure qu'on peut violer en silence finit par l'être.** Le
garde-fou appartient à l'outil, pas à la mémoire du propriétaire :
`copier_profil.py` refuse de copier tant que Firefox tourne ou que le
journal n'est pas vide, et nomme le remède dans les deux cas.

**TRANCHÉ : c'était la copie.** Firefox tué, copie refaite sous le
garde-fou (« journal vide — copie cohérente »), contrôle immédiat :

```
session vivante, navigateur non détecté, 12 vendeurs — le gabarit riche est servi
```

Le bridage ne vise donc PAS le client automatisé : une copie cohérente
retrouve les 12 vendeurs sur le même itinéraire, dans le même contexte
headless, à la même minute où la copie précédente en rendait 2.

**Et un détail qui compte : le propriétaire avait fermé Firefox à la
main, et un `pkill` a quand même été nécessaire.** Fermer la fenêtre ne
tue pas le processus, qui garde `cookies.sqlite` ouvert. « Ferme
Firefox » n'était donc pas une instruction suffisante, même suivie de
bonne foi — c'est précisément ce que `pgrep` vérifie et ce qu'aucune
discipline humaine ne pouvait garantir.

## Ce que cet épisode enseigne

Un mécanisme de reprise conçu pour un régime devient nuisible dans un
autre, et il n'a aucun moyen de s'en apercevoir si on ne le lui donne
pas. Le fusible n'est pas une optimisation : c'est la condition pour
qu'une reprise reste défendable.
