# Run du 2026-10-18, session vivante — et le cache comme plafond

Premier run avec une session Google valide depuis la correction du profil.

## Ce que la session a changé

| | session morte (17/10) | session vivante (18/10) |
|---|---|---|
| étiquettes des enrichies | 100 % `degraded:` | **34 `ok`**, 3 `degraded:` |
| panneaux appauvris | 161 / 161 lectures | **3 / 41** |
| vendeurs retenus | Air Europa, Iberia, Air Canada… (compagnies) | **Flightnetwork 12, BudgetAir 11, Expedia 5, Booking.com, Trip.com, Mytrip** |
| meilleur prix | 652 € | **631 €** |
| offres moins chères via OTA | — | **32, pour 1 023 € cumulés** (32 € en moyenne, jusqu'à 65 €) |

Les vendeurs du run en session morte étaient des compagnies ; ceux de la
session vivante sont les agences. C'est précisément le second bloc décrit
au 2026-10-10, celui qui porte les tarifs intéressants.

## Le plafond restant : 38 offres sur 75, dont 32 self-transfer

Les 38 non enrichies portent toutes `not-pinnable`, et leurs segments
sont **vides** — pas incomplets, absents. `is_pinnable` exige que les
segments couvrent le tronçon de bout en bout, sans trou.

Mesure des entrées MAD→LIM 2027 du cache, par forme :

| segments lus / attendus | cache | lecture fraîche du 18/10 |
|---|---|---|
| 3 / 3 (deux escales) | **0** | **18 sur 40** |
| 2 / 2 (une escale) | 1314 | 12 |
| 1 / 3 | 724 tronqués | 10 |
| 1 / 2 | 334 tronqués | 0 |

**Le cache ne contient aucune chaîne à trois segments.** Ces entrées
précèdent le correctif d'appariement : tout itinéraire à deux escales y
est tronqué, donc non épinglable, donc non enrichissable. Une lecture
fraîche, elle, en résout 18 sur 40.

Le plancher du run affichait pourtant « aucune erreur de chaîne » : le
compteur s'incrémente dans `extract_segments_from_html`, qui ne tourne
pas quand tout vient du cache. Un compteur muet n'est pas un compteur à
zéro — à retenir.

## Les deux leviers, dans l'ordre

1. **Purger le cache des tronçons long-courrier.** Gratuit en code,
   coûteux en réseau (105 recherches). C'est le plus gros gain
   disponible : il débloque les itinéraires à deux escales.
2. **Le filet de résolution de la spec §4.** Pour les ~25 % qui résistent
   même en lecture fraîche (10 sur 40 ci-dessus). C'est un sous-projet.
