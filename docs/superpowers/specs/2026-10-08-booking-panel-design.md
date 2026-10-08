# Phase 4 — Panneau de réservation : prix réservable et conditions de bagage

**Date** : 2026-10-08
**Statut** : design validé, prêt pour le plan d'implémentation

## 1. Le problème

Le prix que Google Flights affiche dans le calendrier et dans la liste de
résultats n'est pas le prix le moins cher réservable. Pour un même itinéraire,
les agences en ligne (OTA) vendent moins cher que la compagnie.

Trois mesures indépendantes sur MAD↔LIM Plus Ultra, étalées sur deux jours :

| Prix affiché | Minimum réservable | Écart |
|---|---|---|
| 676 € | 571 € (lastminute) | 15,5 % |
| 756 € | 647 € (lastminute) | 14,4 % |
| 756 € | 647 € (lastminute) | 14,4 % |

Les prix absolus ont bougé de +12 % entre la première et la deuxième mesure,
mais le ratio de remise est resté stable. La remise est une propriété du
marché, pas un artefact de mesure.

Conséquence : le classement actuel est faussé. Un itinéraire dont la remise
OTA est forte peut être relégué derrière un itinéraire dont la remise est
nulle. Nous avons observé les deux cas — Plus Ultra remise à 15,5 %, LEVEL
à 0 %.

**Décision produit** : le classement utilise le minimum réservable.

## 2. Le bagage appartient au vol, pas au vendeur

Une hypothèse initiale — modéliser un tarif OTA probablement sans bagage par
une pénalité `OTA_FARE_PENALTY` — a été **réfutée** par l'observation. La page
de réservation porte un bloc de conditions de bagage **au-dessus** de la liste
des vendeurs, et Google y écrit explicitement :

> 1 bagage à main gratuit · 1er bagage enregistré gratuit
> Conditions de bagage valables pour **tout le voyage**.

Les conditions sont donc rattachées à l'itinéraire. Elles ne dépendent pas du
canal de vente. Pénaliser un tarif OTA pour un bagage absent serait une
invention.

Le bon modèle est l'inverse, et il se loge dans le coût généralisé que
`utils.calculate_score` applique déjà (`prix + durée + escales + transport sol
+ self-transfer`, tout en euros) : **on ajoute le prix d'une soute aux
itinéraires qui ne l'incluent pas**, au lieu d'enlever quelque chose à ceux qui
l'incluent. Comparer 571 € soute incluse à 560 € sans soute est faux ; les
rendre comparables est le travail du score.

Cas d'usage qui a motivé la correction : Plus Ultra inclut une soute là où
beaucoup de concurrents la facturent. À 571 €, l'itinéraire est donc *plus*
intéressant que son prix seul ne le suggère.

## 3. Ce qui a été mesuré

Toute l'architecture repose sur des faits vérifiés, pas sur des suppositions.

| Fait | Comment il a été établi |
|---|---|
| La page de réservation est adressable par URL | `tfs` synthétisé → 4 vendeurs + bloc bagage rendus |
| Le schéma `tfs` est entièrement décodé | encodeur reproduisant une URL réelle **octet pour octet** (176 / 177 octets, une seule divergence corrigée) |
| Les aéroports acceptent la forme IATA | `Airport{type=1, "MAD"}` fonctionne ; c'est la forme que `fast_flights_patch` produit déjà |
| Le numéro de vol est **obligatoire** | compagnie sans numéro → page vide ; ni compagnie ni numéro → page vide |
| Les numéros de vol sont déjà dans le HTML téléchargé | attribut `data-travelimpactmodelwebsiteurl` |
| Un `tfs` à aller épinglé rend la liste des retours | retour `LIM-MAD-PU-302-20270521` extrait du même attribut |
| Le minimum ne dépend pas de la longueur de la liste | 4 vendeurs en session anonyme vs 13 en session connectée : minimum identique deux fois (571/571, puis 646/647) |

### 3.1 Schéma `tfs`

```
Info {
   1: varint  = 28                 # constante observée
   2: varint  = 2                  # constante observée
   3: repeated FlightData          # un par tronçon (aller, retour)
   8: repeated Passenger           # 1 = adulte
   9: Seat                         # 1 = economy
  14: varint  = 1                  # constante observée
  16: { 1: varint = -1 }           # pas de prix maximum ; -1 signé sur 64 bits,
                                   # soit 10 octets de varint (ff×9 + 01)
  19: Trip                         # 1 = aller-retour
}

FlightData {
   2: string  date                 # "2027-04-28"
   4: repeated Segment             # épingle le vol ; absent → recherche
  13: Airport from
  14: Airport to
}

Segment {
   1: string  from_iata            # "MAD"
   2: string  date                 # "2027-04-28"
   3: string  to_iata              # "LIM"
   5: string  carrier_iata         # "PU"
   6: string  flight_number        # "301"
}

Airport {
   1: varint  type                 # 1 = code IATA, 2 = identifiant Knowledge-Graph
   2: string  code                 # "MAD"  ou  "/m/056_y"
}
```

Le champ 16 valant `-1` est le piège : encodé sur 9 octets (int64 max) au lieu
de 10, la page de réservation se charge mais ne résout aucun itinéraire et reste
vide — sans message d'erreur.

Le caractère répété du champ 4 pour un tronçon à escales est **déduit du
schéma, non vérifié** : tous les cas observés sont des vols directs. Voir §9.

### 3.2 Ancres DOM

| Ancre | Contenu |
|---|---|
| `div.UUyzUc > div.gN1nAc` | une ligne par vendeur |
| `div.AovMJd` | libellé du vendeur, **préfixe de locale et tag compagnie concaténés** |
| `div.DGndNd` | bloc de conditions de bagage, au niveau de l'itinéraire |
| `[data-travelimpactmodelwebsiteurl]` | `…?itinerary=MAD-LIM-PU-301-20270428` |
| `li.pIav2d` | lignes d'itinéraire ; leur présence distingue une page de résultats d'une page de réservation |

L'attribut `data-travelimpactmodelwebsiteurl` existe pour le calculateur
d'émissions carbone de Google. Il contient accessoirement les cinq champs dont
le `Segment` a besoin : origine, destination, compagnie, numéro, date.

Deux pièges de parsing, constatés sur les fixtures :

- `div.AovMJd` rend `"Book with Plus UltraAirline"` — le préfixe de locale et le
  tag `Airline` sont dans le même nœud texte, sans séparateur. Le nom du vendeur
  s'obtient par `^Book with (.+?)(?:Airline)?$`, et la présence du suffixe est
  ce qui renseigne `is_airline`.
- La ligne 0 du panneau est la compagnie, et c'est **la plus chère** (676 €
  contre 571 € pour lastminute). Un parseur qui prendrait la première ligne
  passerait tous les tests de structure en donnant un prix faux. La fixture est
  construite pour piéger cette erreur.

## 4. Architecture

### 4.1 Un module, deux responsabilités séparées

`scrapers/booking_panel.py` — acquisition et analyse, aucune décision. Même
séparation que `wiki_network.py` (acquisition) et `hub_discovery.py`
(décision).

Structures de données, toutes immuables :

```python
@dataclass(frozen=True)
class SegmentRef:
    from_iata: str       # "MAD"
    to_iata: str         # "LIM"
    carrier: str         # "PU"
    number: str          # "301"  (str : les zéros de tête sont signifiants)
    date: str            # "2027-04-28"  (ISO, converti depuis "20270428")

@dataclass(frozen=True)
class TfsLeg:
    date: str
    from_iata: str
    to_iata: str
    segments: tuple[SegmentRef, ...] = ()   # vide = tronçon non épinglé

@dataclass(frozen=True)
class BookingOption:
    vendor: str          # "lastminute.com"
    price: float         # 647.0
    is_airline: bool     # vrai pour la ligne de la compagnie elle-même

@dataclass(frozen=True)
class BaggageAllowance:
    carry_on: int        # -1 = inconnu
    checked: int         # -1 = inconnu
    raw: str             # texte brut de div.DGndNd, pour l'affichage et l'audit

@dataclass(frozen=True)
class BookingPanel:
    options: tuple[BookingOption, ...]
    baggage: BaggageAllowance
```

Fonctions pures, testables sans réseau :

- `build_tfs(legs, *, trip) -> str` — encodeur protobuf, renvoie le base64
  URL-safe. `legs` est une séquence de `TfsLeg`.
- `parse_segment_refs(row_html) -> tuple[SegmentRef, ...]` — les segments d'**un**
  itinéraire, lus dans ses attributs `data-travelimpactmodelwebsiteurl`.
- `parse_booking_options(html) -> tuple[BookingOption, ...]`
- `parse_baggage(html) -> BaggageAllowance`

Fonction d'acquisition, isolée :

- `fetch_booking_panel_async(legs, *, locale) -> BookingPanel | None`

`parse_segment_refs` est l'**unique** implémentation de cette extraction. Le
patch de `fast_flights_patch.py` (§4.3) l'appelle et attache son résultat à
`Flight.segments` ; il ne la réécrit pas. C'est la même frontière que pour les
escales, où `utils.extract_layover_codes` porte la logique et
`fast_flights_patch.extract_layovers_from_html` ne fait que l'appliquer.

### 4.2 La chaîne en deux fetchs

| Étape | Entrée | Sortie |
|---|---|---|
| 0 | HTML de résultats, **déjà téléchargé** par le scraper | segment aller |
| 1 | `tfs` aller épinglé → `/travel/flights/search` | segment retour |
| 2 | `tfs` complet → `/travel/flights/booking` | vendeurs + bloc bagage |

Deux fetchs adressables par URL, zéro interaction DOM. C'est le point qui rend
le dispositif robuste : le parcours alternatif — cliquer l'aller, cliquer le
retour, lire le panneau — a été mesuré à 8 réussites sur 9, et la tentative
d'ouvrir « View options » s'est fait intercepter par les overlays Google à
chaque essai.

Quand plusieurs retours sont proposés, **on retient le moins cher**. C'est
cohérent avec le prix que Google affiche sur la ligne aller, qui suppose déjà
le meilleur retour compatible. Pour une compagnie sans accord interligne
exploitant une rotation unique — Plus Ultra MAD↔LIM, vols 301 et 302 — il n'y a
de toute façon qu'un retour par jour.

### 4.3 Un quatrième patch de `fast-flights`

`fast_flights_patch.py` porte déjà trois patches indépendants (délais +
consentement + locale, `Airport.type=1`, `Flight.layover_codes`). Un quatrième
expose `Flight.segments`, extrait de `data-travelimpactmodelwebsiteurl` selon le
même patron que `layover_codes` : chaque patch garde son propre drapeau et son
propre avertissement en cas de non-correspondance, aucun ne consomme le
diagnostic d'un autre.

### 4.4 Point d'intégration : enrichissement après classement

Le panneau coûte deux fetchs par itinéraire. L'appliquer à toutes les
combinaisons est hors de question. On enrichit les finalistes.

| Étape | Base de prix | Rôle |
|---|---|---|
| 1 | prix affiché par Google | coupe aux `BOOKING_PANEL_TOP_N` premiers |
| 2 | minimum réservable | ordre final |

**Seules les offres enrichies sont affichées.** Mélanger dans un même tableau
des prix affichés et des prix réservables rendrait le classement malhonnête :
une offre non enrichie paraîtrait chère sans raison.

### 4.5 Garde-fou : la coupe a-t-elle pu exclure un gagnant ?

La coupe se fait sur le prix affiché, l'ordre final sur le prix réservable. Une
offre juste sous la coupe pourrait donc, en principe, remonter.

À chaque exécution, soit `D_max` la plus forte remise effectivement observée
parmi les offres enrichies. Soit l'offre de rang `N+1`, la mieux classée des
non enrichies. Si

```
score_affiché(offre N+1) − prix_billet(offre N+1) × D_max  <  min(score_réservable des enrichies)
```

alors cette offre aurait pu entrer dans le classement, et on **avertit en le
nommant**. On ne corrige pas automatiquement : élargir la coupe est une décision
de l'utilisateur, pas un effet de bord silencieux.

`D_max` est mesuré, pas supposé. Les trois mesures connues donnent 14,4 % à
15,5 %, mais la formule n'y est pas câblée.

## 5. Modèle de données

Ajouts à `FlightOffer` (`models.py`). Tous sérialisables en CSV, et pensés pour
l'interface web à venir, qui affichera le choix de l'OTA à l'utilisateur.

| Champ | Type | Contenu |
|---|---|---|
| `prix_reservable` | `float` | minimum sur les vendeurs ; égal à `prix_billet` si le panneau est inaccessible |
| `vendeur` | `str` | qui propose ce minimum ; `""` si inconnu |
| `booking_options` | `str` | `"lastminute.com:647\|Logitravel:681\|Gotogate:701"` — la liste complète pour l'interface |
| `bagage_cabine` | `int` | nombre de bagages cabine inclus ; `-1` = inconnu |
| `bagage_soute` | `int` | nombre de bagages en soute inclus ; `-1` = inconnu |

`prix_billet` **conserve** le prix affiché par Google. L'écart entre les deux
reste ainsi auditable à tout moment, et c'est lui qui alimente `D_max`.

`load_flights_from_csv` lit ces champs avec un repli (`row.get(...)`), comme
`arrival_transport_cost` aujourd'hui : les CSV antérieurs restent lisibles.

## 6. Classement

`utils.calculate_score` reçoit le prix réservable à la place du prix affiché,
et un terme de bagage :

```python
baggage_penalty = BAGGAGE_CHECKED_COST if bagage_soute == 0 else 0
```

`bagage_soute == -1` (inconnu) ne pénalise **rien** : une donnée manquante ne
doit pas se déguiser en donnée défavorable. L'inconnu est signalé à
l'affichage, pas absorbé dans le score.

## 7. Gestion des échecs

Principe directeur du projet : aucune dégradation silencieuse, et des causes
distinctes doivent rester distinguables.

| Situation | Comportement |
|---|---|
| Fetch de l'étape 1 ou 2 en échec | `prix_reservable = prix_billet`, `vendeur = ""`, avertissement nommant l'itinéraire et l'étape |
| Panneau rendu mais vide de vendeurs | avertissement distinct de l'échec réseau |
| Bloc `div.DGndNd` absent | `bagage_cabine = bagage_soute = -1`, avertissement |
| Texte de bagage non reconnu | `-1` et avertissement **citant le texte brut**, pour pouvoir en faire une fixture |
| Prix du panneau très éloigné du prix de l'offre | avertissement : Google a peut-être rendu un autre itinéraire |
| Itinéraire avec escale (hors périmètre v1) | non enrichi, compté et annoncé dans le récapitulatif |

Les avertissements s'agrègent en un récapitulatif de fin de passe, comme le
fait déjà `fast_flights_scraper` avec son `tracker`.

## 8. Tests

Le projet possède déjà `tests/fixtures/` avec des fixtures HTML réelles
(`google_flights_layovers.html`, `wikipedia_lim_destinations.html`). Phase 4
suit ce patron : parseurs purs, fixtures capturées, aucun réseau en test.

Fixtures, extraites de captures réelles et **déjà commitées** — fragments
minimaux annotés, selon la convention de `google_flights_layovers.html` :

| Fichier | Ce qu'il couvre |
|---|---|
| `booking_panel_vendors.html` | 4 vendeurs en-US + bloc bagage ; ligne 0 = compagnie, la plus chère |
| `google_flights_segments.html` | 3 itinéraires, dont 1 direct complet (`CDG-LIM-AF-500`) et 2 à escale incomplets ; attribut répété 3× par ligne, donc déduplication requise |
| `booking_return_options.html` | liste de retours à aller épinglé, segment `LIM-MAD-PU-302-20270521` |

Une quatrième reste **à capturer** : une page de réservation **sans** soute
incluse (voir §9). Elle conditionne le parsing de `bagage_soute == 0`.

Tests d'encodage : `build_tfs` doit reproduire une URL réelle octet pour octet.
C'est le test le plus précieux du lot, parce qu'une erreur d'un seul octet dans
le champ 16 produit une page vide sans message d'erreur.

Conventions du projet : prose française, identifiants et noms de tests en
anglais.

## 9. Périmètre et limites assumées

**Vols directs uniquement en v1.** Les attributs DOM n'exposent que le premier
segment de chaque tronçon. Les itinéraires avec escale ne sont donc pas
synthétisables par cette voie. Ce n'est pas une amputation arbitraire : les
compagnies qui ont motivé le projet — Plus Ultra, LEVEL, Condor — sont
précisément des long-courriers directs depuis MAD/BCN.

La couture vers les escales est identifiée : le JSON embarqué dans la page de
résultats contient la chaîne complète des vols (les tronçons BOG→LIM `AV 49`,
`AV 51`, `AV 103` y figurent, alors qu'ils sont absents des attributs). Le
projet sait déjà parser le JSON RPC de Google — `calendar_picker_scraper.py`
contient `strip_xssi_prefix`. C'est une extension, pas une refonte.

**La formulation « pas de soute incluse » n'a pas été observée.** Tous les cas
mesurés incluent une soute. Le parseur ne doit donc pas inventer de motif : ce
qu'il ne reconnaît pas devient `-1` avec un avertissement citant le texte brut.
La première tâche d'implémentation capture une fixture sur un itinéraire qui
facture la soute.

**La liste de vendeurs dépend de la session.** Une session anonyme en rend 4,
une session connectée 13. Le minimum a coïncidé deux fois sur deux (571/571 et
646/647), ce qui suggère que le sous-ensemble contient le vrai minimum — mais
`n = 2` n'est pas une preuve. Le minimum capturé est traité comme une **borne
supérieure du prix réellement atteignable** : l'utilisateur ne paiera jamais
plus que ce qu'on affiche.

**Les variantes tarifaires par vendeur sont hors périmètre.** Le bouton
« View options » de chaque ligne porte `aria-expanded="false"` : il déplie des
sous-options. Un clic par vendeur, multiplié par le nombre de vendeurs et de
finalistes, est prohibitif. S'il existe derrière ce dépliant un tarif sans
bagage moins cher, nous le laissons sur la table — sciemment.

## 10. Configuration

```python
USE_BOOKING_PANEL = True
BOOKING_PANEL_TOP_N = 25        # aligné sur TOP_COMBOS_PHASE2
BOOKING_PANEL_LOCALE = "en-US"  # figée : le patch force déjà en-US pour
                                # éviter les variations régionales de format
BAGGAGE_CHECKED_COST = 70       # coût d'une soute A/R long-courrier, en euros
```

La concurrence réutilise `PARALLEL_WORKERS = 4` et le délai aléatoire
`THROTTLE_MIN`/`THROTTLE_MAX`, dont le commentaire existant — « plus = risque
blocage Google » — a été confirmé pendant la mesure : une série de requêtes
rapprochées a provoqué des échecs de rendu.

Le cache existant (`CACHE_TTL_HOURS = 24`) s'applique aux panneaux : les prix
bougent, mais une passe d'analyse ne doit pas refetcher ce qu'elle vient de
lire.
