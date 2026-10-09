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

Le caractère répété du champ 4 pour un tronçon à escales était **déduit du
schéma, non vérifié** à la rédaction de cette spec. Il l'est depuis :
un `tfs` portant 2 segments à l'aller et 2 au retour rend un panneau peuplé
(KLM 1269 €, Air France 1362 €), et une chaîne à 3 segments
(`AC871 + AC98 + AV49`) traverse tout le pipeline. Voir §10.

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
  s'obtient par `^Book with (.+?)(Airline)?$` — groupe **capturant**, car c'est
  `match.group(2) is not None` qui renseigne `is_airline`.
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

### 4.2.1 Le cas one-way : un seul fetch

Un tronçon one-way n'a qu'une direction, donc son segment est **déjà complet**
dans la page de résultats : l'étape d'épinglage n'a pas lieu d'être.

| Type d'offre | Billets à lire | Fetchs |
|---|---|---|
| Aller-retour classique | 1 | 2 (épinglage + panneau) |
| Self-transfer | 4 one-way (`leg1`…`leg4`) | 4 (un panneau par tronçon) |

`build_tfs(legs, *, trip)` couvre les deux formes : `trip="round-trip"` sérialise
`Trip = 1` et deux `FlightData`, `trip="one-way"` sérialise `Trip = 2` et un
seul.

Conséquence favorable, et non anticipée au départ : en self-transfer **chaque
tronçon décroche sa propre remise OTA**. Là où un aller-retour classique
bénéficie d'une remise, un self-transfer en cumule jusqu'à quatre. L'écart
mesuré de 14-15 % joue donc sur l'intégralité du prix composé, pas sur une
fraction.

### 4.3 Un quatrième patch de `fast-flights`

`fast_flights_patch.py` porte déjà trois patches indépendants (délais +
consentement + locale, `Airport.type=1`, `Flight.layover_codes`). Un quatrième
expose `Flight.segments`, extrait de `data-travelimpactmodelwebsiteurl` selon le
même patron que `layover_codes` : chaque patch garde son propre drapeau et son
propre avertissement en cas de non-correspondance, aucun ne consomme le
diagnostic d'un autre.

### 4.4 Point d'intégration : enrichissement après classement

Le panneau coûte 2 fetchs pour un aller-retour, 4 pour un self-transfer
(§4.2.1). L'appliquer à toutes les combinaisons est hors de question. On
enrichit les finalistes.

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

## 5. Ce que l'utilisateur emmène

Un bagage n'a de valeur que si le voyageur en a besoin. Pénaliser un vol sans
soute quand l'utilisateur part en cabine seule est aussi faux que de ne pas la
compter quand il en a besoin : dans les deux cas on compare des choses
différentes.

```python
BAGGAGE_REQUIREMENT = "checked"   # "cabin" | "checked"
```

| Valeur | Ce que l'utilisateur emporte | Effet |
|---|---|---|
| `"cabin"` | un bagage cabine | une soute incluse est un **excédent ignoré** ; son absence ne coûte rien |
| `"checked"` | un bagage cabine **et** une soute | l'absence de l'un ou de l'autre coûte |

`"checked"` implique le cabine : personne ne voyage avec une soute et rien en
cabine. C'est une hypothèse, elle est ici explicite.

### 5.1 L'unité de compte est le trajet simple

Les compagnies facturent le bagage **par direction**, et une offre peut
regrouper plusieurs billets :

| Type d'offre | Billets | Directions couvertes |
|---|---|---|
| Aller-retour classique | 1 | 2 — le bloc bagage dit « valables pour tout le voyage » |
| Self-transfer | 4 one-way (`leg1`…`leg4`) | 1 chacun |

Les coûts sont donc exprimés par trajet simple :

```python
BAGGAGE_CABIN_COST_ONE_WAY = 20     # € si le cabine n'est pas inclus
BAGGAGE_CHECKED_COST_ONE_WAY = 35   # € si la soute n'est pas incluse
```

La pénalité est la somme, sur toutes les directions de l'offre, du coût de ce
qui manque parmi ce que l'utilisateur emporte. Un aller-retour classique sans
soute, avec `BAGGAGE_REQUIREMENT = "checked"`, coûte donc `2 × 35 = 70 €` ; un
self-transfer dont trois tronçons sur quatre n'incluent pas la soute coûte
`3 × 35 = 105 €`.

C'est le point que le modèle initial manquait : en self-transfer, la soute se
paie sur **chaque billet**.

### 5.2 Fonction de pénalité

Pure, dans `utils.py`, testable sans réseau :

```python
def baggage_penalty(
    allowances: Sequence[tuple[BaggageAllowance, int]],
    requirement: str,
) -> float:
    """Coût du bagage manquant, sommé sur les directions.

    `allowances` associe à chaque billet le nombre de directions qu'il couvre
    (2 pour un aller-retour, 1 pour un one-way). Une franchise inconnue (-1)
    ne coûte rien : une donnée manquante ne doit pas se déguiser en donnée
    défavorable.
    """
```

## 6. Modèle de données

Ajouts à `FlightOffer` (`models.py`). Tous sérialisables en CSV, et pensés pour
l'interface web à venir, qui affichera le choix de l'OTA à l'utilisateur.

| Champ | Type | Contenu |
|---|---|---|
| `prix_reservable` | `float` | somme, sur les billets, du minimum réservable ; égale `prix_billet` si aucun panneau n'a pu être lu |
| `vendeur` | `str` | vendeur retenu ; plusieurs billets → joints par `" + "`, comme `compagnies` |
| `booking_options` | `str` | la liste complète pour l'interface (format en §6.1) |
| `baggage_penalty` | `float` | coût du bagage manquant, **déjà sommé** sur les directions |
| `baggage_detail` | `str` | une entrée par billet : `"MAD→LIM:cabine=1,soute=1"`, billets joints par `" \| "` |

`prix_billet` **conserve** le prix affiché par Google. L'écart entre les deux
reste ainsi auditable à tout moment, et c'est lui qui alimente `D_max` (§4.5).

`baggage_penalty` est stockée comme coût déjà calculé, exactement comme
`transport_cost` et `arrival_transport_cost` le sont aujourd'hui. Le score ne
reparse donc aucune chaîne.

`load_flights_from_csv` lit ces champs avec un repli (`row.get(...)`), comme
`arrival_transport_cost` aujourd'hui : les CSV antérieurs restent lisibles.

### 6.1 Sérialisation de `booking_options`

Deux niveaux de séparateur, et une paire de fonctions pures qui font l'aller et
le retour, avec un test de round-trip :

```
vendeur:prix               séparés par ";"   à l'intérieur d'un billet
billets                    séparés par " | "
```

Exemple pour un self-transfer à deux billets lus :
`"lastminute.com:647;Logitravel:681 | Kiwi.com:120;Mytrip:131"`

```python
def format_booking_options(tickets: Sequence[Sequence[BookingOption]]) -> str
def parse_booking_options_field(raw: str) -> tuple[tuple[BookingOption, ...], ...]
```

Le round-trip est testé parce qu'un séparateur mal choisi ne casse rien
visiblement : il corrompt silencieusement la liste que l'interface affichera.

## 7. Classement

`utils.calculate_score` change sur deux points, et sur deux seulement :

```python
def calculate_score(
    prix: float, duree_min: int, escales: int,
    dep_airport: str, arrival_airport: str = None,
    self_transfer: bool = False,
    baggage_penalty: float = 0.0,      # nouveau, par défaut neutre
) -> float:
```

1. `prix` reçoit `prix_reservable` au lieu de `prix_billet`.
2. `baggage_penalty` s'ajoute aux termes existants, au même titre que
   `transport_cost` ou `self_transfer_pen`.

La valeur par défaut `0.0` est ce qui rend le changement non destructeur : les
trois sites d'appel existants (`fast_flights_scraper.py:250`, `:320`,
`self_transfer_builder.py:299`) restent valides sans modification, et la
pénalité n'apparaît que là où un panneau a effectivement été lu.

Une franchise inconnue (`-1`) ne pénalise **rien** — elle est signalée à
l'affichage, pas absorbée dans le score.

## 8. Gestion des échecs

Principe directeur du projet : aucune dégradation silencieuse, et des causes
distinctes doivent rester distinguables.

| Situation | Comportement |
|---|---|
| Fetch de l'étape 1 ou 2 en échec | `prix_reservable = prix_billet`, `vendeur = ""`, avertissement nommant l'itinéraire et l'étape |
| Panneau rendu mais vide de vendeurs | avertissement distinct de l'échec réseau |
| Bloc `div.DGndNd` absent | `carry_on = checked = -1`, avertissement ; aucune pénalité |
| Texte de bagage non reconnu | `-1` et avertissement **citant le texte brut**, pour pouvoir en faire une fixture |
| Prix du panneau très éloigné du prix de l'offre | avertissement : Google a peut-être rendu un autre itinéraire |
| Itinéraire avec escale dont la chaîne est illisible | non enrichi, compté et annoncé dans le récapitulatif (`is_pinnable` rend faux sur un tronçon incomplet) |
| Blob `ds:1` présent mais illisible | aucune chaîne épinglée pour CETTE page, repli sur le premier segment déjà lu par `parse_segment_refs` ; avertissement nommant le type d'exception |
| Une chaîne du blob mal formée ou non contiguë | cette chaîne seule est écartée, `chains-dropped:k/n`, les autres chaînes de la page restent exploitables |
| Self-transfer dont un billet sur quatre échoue | **tout ou rien** : l'offre garde son prix affiché, et l'avertissement dit combien de billets sur combien ont été lus |

### 8.1 Pourquoi le tout-ou-rien, et non l'enrichissement partiel

Une version antérieure de cette spec autorisait l'enrichissement partiel d'une
offre multi-billets. C'était une erreur, découverte en écrivant
l'orchestration : une offre self-transfer **additionne** ses quatre billets. En
sommer trois et laisser le quatrième au prix affiché est impossible, parce que
l'offre ne porte que son prix **total** — le prix affiché de chaque tronçon
n'est conservé nulle part.

Sommer trois panneaux sur quatre produirait donc un `prix_reservable`
artificiellement bas, et ferait remonter l'offre en tête du classement pour une
raison fausse. Une offre non enrichie est honnête ; une offre à moitié enrichie
est un mensonge.

### 8.2 Divergence de prix : deux signaux distincts

Le prix affiché par Google correspond, dans toutes les mesures, à la ligne de
la compagnie dans le panneau — le minimum lui est donc toujours inférieur ou
égal. Deux anomalies méritent un avertissement :

- `prix_reservable > prix_billet` : structurellement impossible. Google a
  probablement rendu un **autre itinéraire** que celui qu'on a classé.
- remise supérieure à `BOOKING_PANEL_MAX_PLAUSIBLE_DISCOUNT` : les remises
  mesurées plafonnent à 15,5 %. Au-delà du seuil, le doute porte de nouveau sur
  l'identité de l'itinéraire rendu.

Dans les deux cas on avertit sans corriger : l'offre reste classée sur ce qui a
été lu, mais l'anomalie est nommée.

Les avertissements s'agrègent en un récapitulatif de fin de passe, comme le
fait déjà `fast_flights_scraper` avec son `tracker`.

## 9. Tests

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
| `booking_panel_no_checked_bag.html` | panneau CDG→BCN, Air France, tarif de base ; conditionne `checked == 0` (voir §10) |

Tests d'encodage : `build_tfs` doit reproduire une URL réelle octet pour octet.
C'est le test le plus précieux du lot, parce qu'une erreur d'un seul octet dans
le champ 16 produit une page vide sans message d'erreur.

Conventions du projet : prose française, identifiants et noms de tests en
anglais.

## 10. Périmètre et limites assumées

**Les correspondances sont épinglables — limite levée après la v1.** Cette
spec assumait « vols directs uniquement », au motif que les attributs DOM
n'exposent que le premier segment de chaque tronçon. Le motif était juste,
la conclusion fausse : la limite était dans notre EXTRACTION, pas dans le
`tfs`. `build_tfs` acceptait déjà un tronçon multi-segments (champ 4
répété), `is_pinnable` savait déjà le valider ; seule la lecture tronquait.

La couture annoncée ici comme « une extension, pas une refonte » a été
faite, et c'en était une : `parse_segment_chains` lit la chaîne complète
dans le blob `AF_initDataCallback` `key:'ds:1'` de la page de résultats,
avec pour règle d'extraction `sg[3]`→IATA de départ, `sg[6]`→IATA
d'arrivée, `sg[20]`→`[a,m,j]`, `sg[22]`→`[compagnie, numéro]` — et
`sg[15]` qui porte le transporteur **OPÉRANT**, et non — comme une version
antérieure de cette spec l'écrivait — « la liste des numéros marketing
/code-share, ignorée » : c'était l'inverse. Mesuré :
82 vols sur 83 reçoivent leur chaîne complète en passant par le scraper
réel, dont des chaînes à 3 segments.

`sg[22]` n'est pas « le transporteur opérant » : Google y mêle les deux
conventions d'un segment à l'autre (`CDG-AMS AF1340` puis `AMS-LIM KL743`
sur le même itinéraire). C'est le vol **tel que Google le nomme pour
le `tfs`** — donc exactement ce qu'il faut lui renvoyer.

**Aller ET retour, vérifié bout en bout.** La limite n'était d'abord levée
qu'à l'aller : un premier run CDG→LIM (2027-04-28 → 2027-05-21) n'enrichissait
rien, avec `return-segments:mismatch` sur les trois offres, parce que
`resolve_return_segments_async` lisait le segment retour par l'attribut DOM à
un seul segment. `parse_itinerary_rows` cherche désormais la chaîne complète
dans le blob `ds:1` de la page de retours, qui le porte bien — vérifié en
direct : `LIM-BOG AV52 + BOG-CDG AV54` y figure en entier.

Le même run rend maintenant **3 offres enrichies sur 3**, dont un prix
d'agence sur une correspondance :

| Chaîne aller | Réservable | Vendeur |
|---|---|---|
| `CDG-YUL AC871 + YUL-LIM AC88` | 733 € | Air Canada |
| `CDG-BOG AV55 + BOG-LIM AV51` | 945 € | Justfly.com |

**La clé de l'index, et ce qu'elle ne fait pas.** `parse_segment_chains`
indexe par le premier segment ET la suite des IATA d'escale (`chain_key`).
Cela sépare deux chaînes de même premier segment mais de nombre d'escales
différent, ou divergeant sur un aéroport intermédiaire au-delà du premier.

Cela ne sépare PAS la seule collision mesurée : `CDG-BCN VY8061` continuant
en `BCN-LIM LL2611` ou `BCN-LIM IB2611` — des jumelles code-share, même
chemin, même numéro, deux codes de compagnie. La garde conserve la première
en avertissant une fois.

Ce n'est pas un risque de correction, contrairement à ce qu'une version
antérieure de cette section affirmait : une chaîne intruse qui ne couvre pas
le tronçon déclaré est rejetée par `is_pinnable`. La garantie de correction
est là. Une collision coûte un épinglage **perdu**, pas un épinglage faux.

Ce qui reste hors de portée par construction : un tronçon dont la chaîne
n'apparaît pas dans le blob garde `segments` vide, `is_pinnable` rend faux,
et l'offre n'est pas enrichie — comptée et annoncée, jamais enrichie au prix
affiché en silence.

**La formulation « pas de soute incluse » a été observée** sur CDG→BCN, Air
France, tarif de base (2026-12-08) : `« 1st checked bag available for a fee »`
— capturée dans `booking_panel_no_checked_bag.html`. Elle est reconnue par un
motif distinct de celui d'inclusion (`_NO_CHECKED_RE`), qui rend `checked == 0`
plutôt que `-1` : c'est ce qui active la pénalité de soute en pratique.

**La formulation d'exclusion du cabine a été capturée sur la même page** :
`« 1 carry-on bag available for a fee »`. Elle est désormais reconnue elle
aussi (`_NO_CARRY_ON_RE`), avec la même priorité de l'inclusion sur
l'exclusion qu'en soute — un bloc qui mentionne un bagage gratuit ET un
bagage payant (p. ex. 1er gratuit, 2e payant) vaut le compte gratuit, pas
`0`. Les trois états sont désormais couverts et mesurés sur fixtures
réelles : inclus → `carry_on=1, checked=1` (`booking_panel_vendors.html`),
exclu → `carry_on=0, checked=0` (`booking_panel_no_checked_bag.html`),
formulation non reconnue → `carry_on=-1, checked=-1`. Un texte encore non
reconnu produit toujours `-1` avec un avertissement citant le texte brut.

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

## 11. Configuration

```python
USE_BOOKING_PANEL = True
BOOKING_PANEL_TOP_N = 25          # aligné sur TOP_COMBOS_PHASE2
BOOKING_PANEL_LOCALE = "en-US"    # figée : le patch force déjà en-US pour
                                  # éviter les variations régionales de format
BOOKING_PANEL_MAX_PLAUSIBLE_DISCOUNT = 0.40   # au-delà, on doute de
                                  # l'identité de l'itinéraire rendu (§8.2)

# Ce que l'utilisateur emporte (§5)
BAGGAGE_REQUIREMENT = "checked"   # "cabin" | "checked"
BAGGAGE_CABIN_COST_ONE_WAY = 20   # € par trajet simple si le cabine manque
BAGGAGE_CHECKED_COST_ONE_WAY = 35 # € par trajet simple si la soute manque
```

`BAGGAGE_REQUIREMENT` est le bouton qui garantit la comparaison à équivalence.
Le mettre à `"cabin"` ne désactive pas le bagage : il cesse de compter la soute,
dans les deux sens — ni crédit quand elle est incluse, ni pénalité quand elle
manque.

La concurrence réutilise `PARALLEL_WORKERS = 4` et le délai aléatoire
`THROTTLE_MIN`/`THROTTLE_MAX`, dont le commentaire existant — « plus = risque
blocage Google » — a été confirmé pendant la mesure : une série de requêtes
rapprochées a provoqué des échecs de rendu.

Le cache existant (`CACHE_TTL_HOURS = 24`) s'applique aux panneaux : les prix
bougent, mais une passe d'analyse ne doit pas refetcher ce qu'elle vient de
lire.
