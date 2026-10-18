# Run du 2026-10-18 après purge du cache — 97 % d'enrichissement

Troisième run de la journée. Session Google valide, cache des tronçons
long-courrier purgé.

## Le résultat

| | session morte | session vivante | + cache purgé |
|---|---|---|---|
| offres enrichies | 37 / 75 (49 %) | 37 / 75 (49 %) | **71 / 73 (97 %)** |
| self-transfer enrichies | 0 / 34 | 2 / 34 | **37 / 37** |
| meilleur prix | 652 € | 631 € | **600 €** |
| offres moins chères via OTA | — | 32, pour 1 023 € | **66, pour 1 940 €** |
| panneaux appauvris | 161 / 161 | 3 / 41 | 2 / 145 |

Les deux leviers étaient indépendants et se cumulent : la session donne
accès aux agences, la purge rend les offres épinglables. Aucune des deux
seule ne suffisait — avec la session mais le cache périmé, la couverture
restait à 49 %.

Le meilleur prix du run : **600 € chez Booking.com + Kiwi.com +
Booking.com** contre 652 € affichés, sur un ORY→LIM self-transfer via
MAD à 20 nuits.

## Les 2 offres restantes

`not-pinnable:CDG→LIM 2027-04-28` et `2027-05-01`, toutes deux avec des
segments **vides**. Le run a connu deux expirations pendant le scrape
Google (`❌ CDG→LIM 2027-05-01: TimeoutError` et `❌ ORY→LIM
2027-04-28`), dont une correspond exactement. Ces offres viennent de
pages jamais lues, pas de chaînes mal résolues.

## Le plancher avait un numérateur sans dénominateur

Le run a affiché :

```
📉 plancher : 780 chaîne(s) absente, 3308 chaîne(s) ambigue, 31 reprise(s) appauvri
```

à côté de 97 % d'offres enrichies. Les deux sont vrais : le compteur
dénombre des **lignes de vol analysées** sur toutes les pages du run —
28 pages Google, 105 recherches de tronçon, 145 panneaux, soit plusieurs
milliers de lignes — et la plupart ne concourent jamais au classement.

Mais un numérateur seul se lit comme une catastrophe. C'est le même
piège que le voyant binaire que ce projet a déjà payé deux fois. Le
rapport porte désormais la part :

```
📉 plancher : 780 chaîne(s) absente sur 11420 (6 %),
              3308 chaîne(s) ambigue sur 11420 (28 %), 31 reprise(s) appauvri
```

## Ce qu'il reste

- **Les 28 % de chaînes ambiguës** restent le vrai gisement, même si
  elles ne coûtent plus que 2 offres sur 73 aujourd'hui. Le filet de
  résolution de la spec §4 les adresse — à ouvrir en sous-projet si la
  couverture redescend.
- **La fraîcheur du cache est un risque silencieux**, exactement comme
  l'était celle du profil. Un cache écrit avant un correctif
  d'appariement reste tronqué pour toujours : rien ne le réexamine. À
  envisager : une empreinte de version dans les entrées.
