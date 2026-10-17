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

## Ce qu'il reste à faire

1. **Repréparer le profil** (connexion Google interactive). C'est la
   seule action qui peut rétablir les 13 vendeurs — donc les tarifs OTA
   qui sont l'objet du projet : eDreams à 471 € contre 676 € en prix
   compagnie sur Plus Ultra.
2. **Rejouer un run** et comparer : `panneaux_appauvris()` doit chuter,
   et le nombre de vendeurs par panneau monter.
3. **Rouvrir la décision sur la reprise du gabarit.** Elle a été retirée
   le 2026-10-17 sur la foi de « zéro récupération sur 40 lectures » —
   une mesure prise dans ce même régime cassé. Avec une session valide,
   l'hypothèse du tirage à ~20 % redevient non testée. La sonde du
   2026-10-10 avait relevé 4, 13, 13, 13, 13 **avec** session : ce
   premier 4 est le seul indice en faveur du tirage, et il est mince.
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
