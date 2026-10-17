# Le « gabarit appauvri » n'existe pas

Mesure du 2026-10-17, qui réfute une croyance sur laquelle reposaient le
profil Firefox préparé, la détection `_session_inoperante`, la reprise des
panneaux et l'inquiétude sur la qualité de l'enrichissement.

## Ce que le projet croyait

Deux gabarits de panneau de réservation existeraient :

- un **pauvre**, marqué par `div.UUyzUc`, servant ~4 vendeurs ;
- un **riche**, parenté sous `.AnvSgb` / `.VUq8W`, servant ~13 vendeurs,
  dont les tarifs OTA intéressants.

Le pauvre serait un tirage à ~20 %, d'où la reprise. Et une session
Google valide serait nécessaire pour obtenir le riche, d'où le profil
préparé et toute la machinerie de copie privée.

Source : une sonde du 2026-10-10 ayant relevé 4, 13, 13, 13, 13 vendeurs
sur **une seule url**.

## Ce que la mesure dit

Dix lectures réussies, trois itinéraires, avec ET sans le profil :

| Itinéraire | `div.UUyzUc` | `.AnvSgb` | `.VUq8W` | `div.gN1nAc` |
|---|---|---|---|---|
| CDG→LIM via BOG (Avianca) | 1 ×5 | 0 | 0 | 1, stable |
| CDG→LIM via YUL (Air Canada) | 1 ×3 | 0 | 0 | 2, stable |
| ORY→LIM via MAD (Air Europa) | 1 ×2 | 0 | 0 | 4, stable |

Trois conclusions :

1. **`div.UUyzUc` est présent sur TOUTES les pages.** Il ne marque donc
   aucun gabarit. `_session_inoperante()` rend `True` à chaque lecture —
   d'où les 161 « panneaux appauvris » pour 161 lectures du run, et
   l'étiquette `degraded:` sur 100 % des offres enrichies. C'est un
   voyant collé en position allumée, dans l'autre sens que celui que
   `_warn_session_inoperante` avait été réécrit pour éteindre.

2. **Le nombre de vendeurs est une propriété de l'ITINÉRAIRE**, stable
   d'une relecture à l'autre. Avianca via BOG : 1 revendeur. Air Canada
   via YUL : 2. Air Europa via MAD : 4. Il n'y a pas de « 4 au lieu de
   13 » : il y a le nombre d'agences qui revendent ce vol-là.

3. **Aucune trace du gabarit riche.** `.AnvSgb` et `.VUq8W` : zéro
   occurrence sur dix lectures. Aucune capture du dépôt n'en porte non
   plus — la fixture « riche » des tests est fabriquée par substitution
   du marqueur sur une capture pauvre.

Le profil ne change rien au compte : les mêmes itinéraires rendent les
mêmes nombres en anonyme. Cela recoupe la mesure du propriétaire du même
jour avec `google_session.py --from-firefox` : « la session n'apporte
RIEN de plus que l'anonymat ».

## Ce que cela change

- L'enrichissement lit déjà **tous** les vendeurs que Google propose. Sa
  qualité n'est pas dégradée ; seule sa COUVERTURE l'est (38 offres sur
  75 non épinglables).
- Le signal `panneau:appauvri`, le message `profil:absent` (« ~4 vendeurs
  au lieu de ~13 ») et la reprise associée reposent sur une prémisse
  fausse. La reprise est déjà retirée ; les deux messages restent à
  trancher.
- La machinerie du profil préparé (copie privée, liste de refus,
  `_copie_de_travail`) n'achète rien de mesurable sur le compte de
  vendeurs. Elle reste utile pour le consentement RGPD et la stabilité,
  mais pas pour la raison qui l'a motivée.

## Limite de cette mesure

Trois itinéraires, dix lectures, une seule journée. Le marqueur est
unanime (10/10), mais si Google a modifié son balisage depuis le
2026-10-10, la sonde d'alors pouvait être juste à sa date. Dans les deux
cas, il n'existe aujourd'hui aucun gabarit riche atteignable.
