# Le run du 2026-10-17 s'est fait sur une session Google EXPIRÉE

**Ce document a d'abord conclu l'inverse.** Il affirmait que le « gabarit
riche » n'existait pas. Cette conclusion était tirée d'une mesure
conduite dans le régime exact où elle ne pouvait rien établir. La version
corrigée suit ; la première est conservée en bas, parce qu'une erreur de
méthode s'oublie moins vite quand on la relit.

## La mesure

Vérification prescrite par le registre du 2026-10-10 — visiter
`myaccount.google.com` et regarder l'URL finale :

```
URL finale : accounts.google.com/v3/signin/accountchooser
→ session EXPIRÉE
navigator.webdriver = False   (furtif de production : fonctionne)
```

La table d'interaction du 2026-10-10 :

| loggé | `navigator.webdriver` | lignes de vendeur |
|---|---|---|
| oui | True | 4 |
| non | False | **4** ← nous sommes ici |
| oui | False | **13** |

Un seul facteur est cassé, et c'est la session. Le furtif, lui, est
correct : `apply_stealth_async(context)` met bien `navigator.webdriver` à
`False` dans le transport de production.

## Ce que cela explique

Tout le profil du run du 2026-10-17 :

- **161 panneaux « appauvris » sur 161 lectures.** Pas un voyant collé :
  une description exacte. Sans session, Google sert le gabarit à 4
  vendeurs, toujours.
- **100 % des offres enrichies étiquetées `degraded:`.** Idem.
- **1 à 4 vendeurs par itinéraire**, stables d'une relecture à l'autre —
  déterminisme attendu d'un régime sans session, pas propriété de
  l'itinéraire.
- **Zéro récupération sur 40 lectures rejouées.** Rejouer ne reconnecte
  personne.

Et cela recoupe la mesure du propriétaire du même jour avec
`google_session.py --from-firefox` : « la session n'apporte RIEN de plus
que l'anonymat ». Lue à l'époque comme « la session est inutile », elle
disait en fait « la session est morte ».

## Confirmation du 2026-10-18

Profil repréparé, `check_profil.py` rend « session VIVANTE et navigateur
non détecté ». Même sonde, six lectures :

| itinéraire | essai 1 | essai 2 |
|---|---|---|
| ORY→LIM via MAD | `UUyzUc`, **3 vendeurs** | `.AnvSgb`+`.VUq8W`, **10 vendeurs** |
| CDG→LIM via YUL | **11 vendeurs** | **12 vendeurs** |
| CDG→LIM via BOG | 1 vendeur | 2 vendeurs |

Trois choses sont établies :

1. **Le gabarit riche existe**, avec 10 à 12 lignes — cohérent avec les
   « ~13 » du 2026-10-10. La réfutation d'hier était entièrement un
   artefact de la session morte.
2. **Le tirage est réel et il se rattrape** : ORY→MAD passe de 3 à 10
   vendeurs à la seconde lecture. La reprise, retirée la veille, a donc
   été **rétablie** — une seule lecture aurait coûté sept vendeurs sur
   cet itinéraire.
3. Le taux de tirage pauvre est plus élevé que les ~20 % annoncés (3 sur
   6 ici), mais l'échantillon est trop petit pour en tirer un chiffre.

## Ce qu'il reste à faire

1. **Repréparer le profil** (connexion Google interactive). C'est la
   seule action qui peut rétablir les 13 vendeurs — donc les tarifs OTA
   qui sont l'objet du projet : eDreams à 471 € contre 676 € en prix
   compagnie sur Plus Ultra.
2. **Rejouer un run** et comparer : `panneaux_appauvris()` doit chuter,
   et le nombre de vendeurs par panneau monter.
3. ~~Rouvrir la décision sur la reprise du gabarit.~~ **Fait le
   2026-10-18 : rétablie**, sur la mesure ci-dessus.
4. **Ne pas retirer** `_session_inoperante` ni le message `profil:absent`
   sur la foi de la mesure d'aujourd'hui : ils décrivaient correctement
   ce qui se passait.

## La faute de méthode, conservée

La première version de ce document concluait : « le gabarit riche
n'existe pas, `div.UUyzUc` est sur toutes les pages, le nombre de
vendeurs est une propriété de l'itinéraire ». Dix lectures, trois
itinéraires, marqueur unanime.

Le registre du 2026-10-10 porte exactement l'avertissement qui
l'invalide, écrit après une erreur du même genre :

> **On ne peut pas éliminer un facteur en le testant dans un régime où la
> sortie est saturée par un autre.** Une observation qui ÉLIMINE une piste
> exige plus de rigueur qu'une observation qui la suggère : elle supprime
> du travail futur, donc rien dans les mesures suivantes ne peut la
> rouvrir.

La sonde n'avait pas vérifié la session avant de conclure — alors que le
registre donnait la commande de vérification, trois lignes plus bas que
la table d'interaction. Dix lectures dans un régime invalide ne valent
pas une lecture dans le bon.
