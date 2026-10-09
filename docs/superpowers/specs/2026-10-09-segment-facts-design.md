# Faits de segment — ce que le pipeline doit produire pour l'interface

> Sous-projet **1 sur 4** de l'interface web. Les trois autres en dépendent.

**Objet.** Le prototype Interlinea affiche, pour chaque segment d'un vol, une
frise avec heures, durées, appareil et transporteur opérant. Le pipeline ne
capture aucune de ces données. Cette spec décrit ce qu'il faut extraire, où, et
à quelles conditions — sans toucher au chemin d'épinglage, qui vient de coûter
deux rounds de correction et cinq runs live.

**Source de vérité produit.** La maquette
(`4ea614ff-d64a-48a8-8b94-016ad0e0efab`, fichier `Interlinea Prototype.dc.html`,
lisible via l'outil DesignSync après `/design-login`). Le document `indus.md` à
la racine du dépôt est **périmé et sans valeur** — décision du 2026-10-09 ; là où
il contredit la maquette, la maquette gagne.

---

## 1. Périmètre

Dans ce sous-projet :

- enrichir l'extraction du blob `ds:1` des dix champs mesurés ci-dessous ;
- lire le transporteur **opérant** ;
- recouper les durées d'escale par deux sources ;
- persister les **segments du retour**, aujourd'hui résolus puis jetés ;
- peupler **`booking_url`**, qui a `""` pour défaut et n'est jamais renseigné ;
- faire dépendre le **plancher d'escale** de ce que l'utilisateur emporte
  (§5.3), au lieu d'un nombre unique ;
- corriger deux énoncés que la maquette porte et qui sont faux.

Hors de ce sous-projet, et pourquoi :

| Hors périmètre | Raison |
| --- | --- |
| Contrat gRPC `SearchSpec`/`SearchEvent` | sous-projet 2 ; on écrirait un contrat pour des données pas encore extraites |
| File globale, Postgres, authentification | sous-projet 3 |
| Les six écrans React | sous-projet 4 |
| Migration du stockage vers Postgres/Redis | « à terme » (décision du 2026-10-09) ; recommandation en §10 |
| Génération de `story` | éditorial, donc au-dessus du pipeline (§8) |

---

## 2. Les mesures qui fondent cette spec

Tout ce qui suit a été mesuré le 2026-10-09 sur une capture réelle de
`CDG→LIM` (2027-04-28 → 2027-05-21), 9 chaînes, 17 segments. Rien n'y est déduit
d'un schéma : c'est la leçon de la limite « vols directs uniquement », qui était
une déduction correcte tirée d'une prémisse fausse.

### 2.1 Le nœud de segment porte 33 champs, pas 23

`_is_chain_segment` ne teste que `len(node) > 22`. Les longueurs observées sont
**26 ou 33**. Un nœud de 26 champs passe donc le filtre et n'a pas d'index 30 ni
31 : lire le CO₂ sans garde lève `IndexError`. C'est arrivé pendant la mesure.

### 2.2 Taux de présence, par index

| Index | Contenu | Présent | Rempli | Lecture |
| --- | --- | --- | --- | --- |
| `[3]` / `[6]` | IATA départ / arrivée | 17/17 | 17/17 | fiable |
| `[4]` / `[5]` | noms complets d'aéroports | 17/17 | 17/17 | fiable |
| `[8]` / `[10]` | heure départ / arrivée, `[h, m]` — **zéros de fin omis, heure 0 = `None`** : `[8]` = 08:00, `[None, 45]` = 00:45 (19/19 cohérents avec `[11]`) | 17/17 | 17/17 | fiable si `_hm` lit ces formes |
| `[11]` | durée du segment, minutes | 17/17 | 17/17 | fiable |
| `[14]` / `[30]` | espace aux jambes, `'30 in'` / `'30 inches'` | 17/17 · 16/17 | 16/17 | souvent |
| `[15]` | transporteur **opérant** | 17/17 | **5/17** | c'est son sens |
| `[17]` | appareil, `'Boeing 787'` | 17/17 | 15/17 | souvent |
| `[20]` / `[21]` | date départ / arrivée, `[a, m, j]` | 17/17 | 17/17 | fiable |
| `[22]` | `[compagnie, numéro, None, nom]` | 17/17 | 17/17 | fiable |
| `[31]` | CO₂e, **grammes** | 16/17 | 16/17 | dépend de la longueur |

`[15]` n'est rempli que 5 fois sur 17 parce que c'est exactement sa définition :
il ne porte l'opérant que lorsqu'il diffère du commercial.

### 2.3 `sg[15]` est le transporteur opérant

Une version antérieure de la spec du panneau de réservation affirmait :
« `sg[15]`, liste des numéros marketing/code-share, ignorée ». **C'est
l'inverse.** Mesuré en comparant champ par champ un segment code-share et un
segment qui ne l'est pas :

```
idx  CDG-BCN VY8061 (code-share)      CDG-BOG AV55
 15  [['LL','5161',None,'LEVEL']]     None
 22  ['VY','8061',None,'Vueling']     ['AV','55',None,'Avianca']
 17  ''                               'Boeing 787'
```

`sg[22]` porte le vol **commercial** — celui que Google nomme pour le `tfs`,
donc bien celui qu'il faut lui renvoyer. `sg[15]` porte l'**opérant**. La
conclusion pratique n'avait pas changé ; sa raison, si.

### 2.4 `sg[31]` est le CO₂e en grammes

Vérifié en sommant les segments de chaque chaîne et en comparant au `N kg CO2e`
annoncé par le DOM pour la même ligne : **8 concordances sur 8, à ±0 kg**.

```
CDG-BOG AV55 + BOG-LIM AV51       671 kg vs 671 kg
CDG-YUL AC871 + YUL-LIM AC88      724 kg vs 724 kg
CDG-GRU LA8067 + GRU-LIM LA8122   812 kg vs 812 kg
CDG-MAD AF1800 + MAD-LIM UX175    562 kg vs 562 kg
```

Rien dans le blob ne documente l'unité. Ce recoupement est la seule chose qui
l'établit, d'où le test de §9 qui la verrouille.

### 2.5 Le DOM ne sait pas rattacher l'opérant à un segment

`Operated by …` vit dans un `<span>` **sans classe**, et sur 18 lignes, 4 le
portent — jamais en 1:1 avec les segments, parce que l'attribut DOM dont on
tirerait la correspondance n'expose lui-même que le premier segment. Le DOM est
donc écarté comme source de l'opérant. Il reste utile pour une seule chose : le
recoupement des escales (§4.4).

---

## 3. Modèle de données : deux types

### 3.1 `SegmentRef` ne change pas

```python
@dataclass(frozen=True)
class SegmentRef:
    from_iata: str
    to_iata: str
    carrier: str
    number: str
    date: str          # ISO, « 2027-04-28 »
```

C'est **l'identité tfs**. Elle est sérialisée en `MAD-LIM-PU-301-20270428`, cinq
valeurs jointes par `-`, dans un format à trois niveaux (`" | "` billets, `","`
tronçons, `"+"` segments). Elle est consommée par `build_tfs`, `is_pinnable` et
le cache.

**Ne rien y ajouter.** Y faire entrer `Airbus A320` ou `08:55` imposerait de
l'échappement sur le chemin exact qui porte l'épinglage. Le bénéfice serait
cosmétique ; le risque est une offre classée sur le mauvais prix.

### 3.2 `SegmentFacts`, nouveau, à côté

```python
@dataclass(frozen=True)
class SegmentFacts:
    """Ce qu'on AFFICHE d'un segment. Jamais ce qu'on renvoie à Google.

    Tous les champs sont optionnels, et la dégradation est PAR CHAMP : mesuré,
    `sg[17]` vaut '' sur un segment code-share et 'Boeing 787' sur le segment
    voisin. Une frise qui exigerait l'appareil pour s'afficher serait vide sur
    tout le code-share.
    """
    dep_time: tuple[int, int] | None = None      # sg[8]   [10, 10] → 10:10
    arr_time: tuple[int, int] | None = None      # sg[10]
    dep_date: str | None = None                  # sg[20], ISO
    arr_date: str | None = None                  # sg[21], ISO → décalage de jour
    duration_min: int | None = None              # sg[11]
    aircraft: str | None = None                  # sg[17], '' lu comme None
    operating: SegmentRef | None = None          # sg[15][0], ou None
    carrier_name: str | None = None              # sg[22][3], « Vueling »
    from_airport: str | None = None              # sg[4]
    to_airport: str | None = None                # sg[5]
    legroom: str | None = None                   # sg[14], « 30 in »
    co2_grams: int | None = None                 # sg[31]
```

Trois propriétés imposées par la mesure :

1. **Tout est nullable** (§2.2).
2. **Les faits sont indexés par l'identité**, dans une structure parallèle. Ils
   n'existent donc **que** si la chaîne a été trouvée dans le blob. Un vol dont
   seul l'attribut DOM a parlé garde son identité et n'a aucun fait.
3. **L'absence de fait n'est pas une erreur.** C'est le cas normal pour
   `operating` (12 segments sur 17) et pour `co2_grams` sur un nœud court.

### 3.3 Persistance

Une nouvelle colonne CSV, `segments_facts`, en **JSON**. Pas le format `-` :
aucun échappement à inventer, et le CSV est transitoire — le stockage
relationnel arrive plus tard (§10).

Le JSON est indexé par la clé d'identité sérialisée, pour que la relecture
retrouve ses faits sans dépendre de l'ordre :

```json
{"CDG-BOG-AV-55-20270428": {"dep_time": [8, 55], "aircraft": "Boeing 787",
                            "co2_grams": 502379, "operating": null}}
```

---

## 4. Extraction

### 4.1 Un seul point de lecture

`_segment_from_chain_node(node)` est aujourd'hui le seul endroit qui touche le
nœud. Il rend désormais un couple `(SegmentRef, SegmentFacts)`. Aucun autre
module ne lit le nœud par index.

### 4.2 Accès borné par la longueur

```python
def _at(node: list, index: int) -> object | None:
    """Rend None au-delà de la fin du nœud.

    Mesuré : les longueurs observées sont 26 ou 33, et `_is_chain_segment` ne
    teste que `len > 22`. Lire sg[31] sans cette garde lève IndexError sur un
    nœud court — constaté pendant la mesure, pas supposé.
    """
    return node[index] if index < len(node) else None
```

### 4.3 Les faits ne doivent jamais coûter un épinglage

C'est la contrainte dure de cette spec. L'extraction des faits vit dans son
**propre `try`**, à l'intérieur de la boucle par segment déjà en place :

```python
ref = _identity_from_chain_node(node)       # peut lever → la chaîne est écartée
try:
    facts = _facts_from_chain_node(node)
except Exception:
    facts = SegmentFacts()                  # vides, jamais absentes
    _warn_once_facts()
```

L'identité est porteuse ; les faits sont décoratifs. Qu'un appareil mal formé
fasse perdre une chaîne — donc un prix d'agence — serait une régression directe
du travail du 2026-10-09.

### 4.4 Escales : deux sources, une qui arbitre

L'escale se **dérive** : `arr_time` du segment *n* contre `dep_time` du segment
*n+1*, avec le report de date par `arr_date`/`dep_date`. Le DOM porte en plus
`N hr M min layover` en clair (42 occurrences sur la capture).

En cas de désaccord : avertissement une fois, et **on garde la valeur dérivée**.
Elle vient de la même source que tout le reste, là où le texte du DOM dépend de
la locale — et la locale du panneau est figée à `en-US` précisément parce que les
parseurs n'en gèrent qu'une.

Ce recoupement existe pour sa valeur de garde-fou : c'est la classe de contrôle
qui aurait attrapé plus tôt l'attribution d'un retour `LIM→BOG` à un tronçon
déclaré `LIM→CDG`.

### 4.5 Transporteur opérant

`sg[15]` est une liste de listes. On prend **la première entrée** et on avertit
une fois si elle en porte plusieurs — idiome déjà en place dans ce module. La
forme d'une entrée est `[compagnie, numéro, None, nom]`, identique à `sg[22]`,
donc elle se lit avec le même code et se range dans un `SegmentRef`.

---

## 5. Rendre l'offre actionnable : retour, lien, plancher d'escale

### 5.1 Persister le retour

`resolve_return_segments_async` résout les segments du retour pendant
l'enrichissement, puis les jette : le champ `segments` d'un aller-retour ne porte
que l'aller. Conséquence directe sur l'écran de résultat — le lien
reconstructible mène à la page de **résultats** avec l'aller épinglé, pas à la
page de réservation.

Ils sont désormais persistés, dans le même champ, au niveau « tronçon » que le
format porte déjà (`","`). Aucun changement de format : le troisième niveau
existe depuis les correspondances épinglables.

### 5.2 Peupler `booking_url`

`FlightOffer.booking_url` existe, a `""` pour valeur par défaut et n'est écrit
nulle part. Tout est là pour le reconstruire :
`build_tfs(legs, trip=…)` puis `booking_url(tfs, locale=…)`.

Deux cas, et la différence doit être visible dans l'interface :

| Cas | Lien produit |
| --- | --- |
| Aller **et** retour épinglés | page de **réservation**, vendeurs listés |
| Aller seul épinglé | page de **résultats**, retours à choisir |
| Self-transfer | **un lien par billet** — la maquette le dit déjà : « répétez pour chaque billet » |

### 5.3 Le plancher d'escale dépend du bagage

Une version antérieure de cette spec faisait passer `MIN_LAYOVER_HOURS` de 4 à
2,5, au motif que la maquette annonce « au moins 2 h 30 ». Mauvais raisonnement :
j'alignais le code sur une copie au lieu de regarder ce que l'escale doit
absorber.

**Ce qui suit est un raisonnement sur les opérations au sol, pas une mesure** —
contrairement au reste de cette spec, et il faut que ça reste distinguable.

En self-transfer, les deux billets sont des contrats séparés : aucun
enregistrement de bout en bout, aucune valise transférée. Avec un bagage en
soute, le temps au sol doit donc contenir une chaîne d'opérations obligatoires :

| Étape | Ordre de grandeur |
| --- | --- |
| débarquer et rejoindre l'immigration | 15 min |
| immigration, si elle sépare les deux vols | 30 min |
| récupérer la valise au tapis | 30 min |
| rejoindre les départs, éventuellement un autre terminal | 20 min |
| **couperet** : enregistrement du 2ᵉ billet, international | **T − 60 min** |

Soit environ **2 h 35 sans le moindre retard**. Un plancher à 2 h 30 ne laisse
donc pas une marge insuffisante : il n'en laisse **aucune**, et la correspondance
est déjà perdue si le premier vol arrive avec vingt minutes de retard.

Sans bagage en soute, la chaîne tombe : pas de tapis, pas de dépôt,
enregistrement en ligne. 2 h 30 redevient raisonnable.

D'où deux valeurs plutôt qu'une, pilotées par un paramètre qui existe déjà :

```python
# config.py — remplace MIN_LAYOVER_HOURS
MIN_LAYOVER_HOURS_CABIN = 2.5      # ni tapis ni dépôt : seul le couperet compte
MIN_LAYOVER_HOURS_CHECKED = 4      # tapis + dépôt + couperet, avec une marge
MAX_LAYOVER_HOURS = 28             # inchangé
```

```python
# utils.py, à côté de compute_baggage_penalty — qui lit déjà config à l'appel
def min_layover_minutes() -> int:
    """Plancher d'escale en self-transfer, selon ce que l'utilisateur emporte.

    Lu par attribut (`config.X`) et non par `from config import X` : le second
    FIGE le nom à l'import, ce qui empêcherait tout réglage par requête — et
    c'est précisément ce que le multi-utilisateur demandera.
    """
    if config.BAGGAGE_REQUIREMENT == "checked":
        return int(config.MIN_LAYOVER_HOURS_CHECKED * 60)
    return int(config.MIN_LAYOVER_HOURS_CABIN * 60)
```

Le garde-fou de `self_transfer_builder.py:230-232` appelle cette fonction. C'est
son unique point d'application, donc le changement est circonscrit.

**Propriété à noter : avec la configuration en place (`BAGGAGE_REQUIREMENT =
"checked"`), le plancher reste 4 h.** Ce changement ne modifie donc aucune offre
aujourd'hui ; il détend seulement le mode cabine, et les attentes des tests
existants (« une escale de 1 h doit être écartée », « 4 h..28 h ») restent
vraies telles quelles.

**Copie de la maquette à corriger.** « Nous ne retenons que des correspondances
d'au moins 2 h 30 » devient conditionnel : 4 h avec une valise en soute, 2 h 30
sans. C'est plus honnête, et c'est accessoirement un argument — la règle montre
que le produit sait *pourquoi* le temps au sol compte, au lieu d'afficher un
seuil arbitraire.

---

## 6. Ce que ça débloque dans la maquette

| Champ de la maquette | Source |
| --- | --- |
| `e.time`, `e.plus` | `dep_time`/`arr_time`, décalage par `arr_date − dep_date` |
| `e.durLabel` | `duration_min` |
| `e.aircraft` | `aircraft` |
| `e.op` | `operating` |
| `e.airline` | `carrier_name` |
| `e.city`, `e.code` | `from_airport`/`to_airport`, `from_iata`/`to_iata` |
| `e.isLay`, durée d'escale | dérivée (§4.4) |
| `Ouvrir sur Google Flights ↗` | `booking_url` (§5.2) |
| `o.tickets`, `t.vendor`, `t.price` | déjà produit par `booking_options` |

---

## 7. Deux énoncés faux à corriger

### 7.1 « les prix d'agence ne sont pas encore lus pour ce type de vol »

Présent deux fois dans la maquette (carte de résultat et écran de détail). Faux
depuis le 2026-10-09 : les correspondances sont enrichies, mesuré à 3 offres
sur 3, dont `CDG-BOG AV55 + BOG-LIM AV51` à 945 € chez Justfly.com.

Le cas résiduel existe toujours, mais il a changé de nature : ce n'est plus **un
type de vol**, c'est **cette offre-là** — sa chaîne n'était pas dans le blob, ou
le panneau a échoué. Le pipeline doit donc exposer **la raison**, pas laisser
l'interface l'inventer.

Les treize étiquettes d'échec existent déjà en interne (`panel:no-vendors`,
`return-segments:mismatch`, `pin:exception:…`…) mais ne sont pas attachées à
l'offre. Elles le deviennent : un champ `enrichment_stage` sur `FlightOffer`,
porté tel quel, que l'interface traduit. C'était un item différé du registre
(« la provenance n'est pas tracée à travers `FlightOffer` ») ; c'est l'interface
qui en crée le besoin.

### 7.2 `wBag: 60`

La maquette offre un curseur unique à 60 €. Le pipeline a **deux** coûts, et
**par direction** : `BAGGAGE_CABIN_COST_ONE_WAY = 20`,
`BAGGAGE_CHECKED_COST_ONE_WAY = 35`. Aucune combinaison ne fait 60.

Le curseur devient donc **deux** valeurs, et la maquette les expose comme elle
expose déjà les trois autres pondérations. Le libellé doit dire « par
direction » : sur un self-transfer à quatre billets, l'écart entre 35 € et 70 €
se multiplie par quatre.

À ne pas confondre avec `BAGGAGE_REQUIREMENT`, qui est l'étape 5 du formulaire
(« Qu'emportez-vous ? », cabine ou soute). Ce sont deux choses distinctes : ce
que l'utilisateur **emporte** décide quelle pénalité s'applique, et les deux
coûts décident **combien** elle vaut. L'une est une intention de voyage, l'autre
une pondération du classement.

---

## 8. Ce que le pipeline n'a pas à produire

`story` (« Plus Ultra via Madrid, que les comparateurs ne vous montraient pas »)
est une phrase. Le pipeline expose les **faits** qui la composent — self-transfer
oui/non, ville de correspondance, nombre de billets — et la phrase se construit
au-dessus.

C'est l'application du principe déjà approuvé pour l'architecture : « tout le
formatage vit en C#/React, pas dans le contrat ». Même raison pour `o.saving` :
le pipeline expose `prix` et `prix_reservable`, le **signe** de leur différence
est l'affaire de l'interface — y compris quand il est négatif, cas mesuré le
2026-10-09 (945 € réservable contre 898 € affiché). Le signe n'est **pas
garanti** : mesuré dépendant de la route, et reproduit avec le cache
désactivé, ce qui exclut l'explication par un prix affiché non contemporain
du panneau.

---

## 9. Tests

Cinq tests, chacun attaché à une mesure de §2 — plus un correctif de fixture.

1. **Fixture sous-représentative.** `_chain_segment` construit des nœuds à
   **23** champs ; le réel en a 26 ou 33. Elle gagne les dix champs mesurés,
   **et** une variante courte à 26 champs, sinon toute la suite valide une forme
   que Google n'envoie jamais.
2. **Nœud court.** Un nœud de 26 champs rend `co2_grams = None`, sans lever.
   `legroom` se lit à `sg[14]`, présent sur les 26 champs comme sur les 33
   (§2.2, 17/17) : il n'est **pas** `None` sur un nœud court.
3. **Les faits ne coûtent pas l'identité.** Un `sg[8]` malformé laisse la chaîne
   intacte, avec des faits vides et un avertissement — c'est la contrainte §4.3,
   et sans ce test elle n'est qu'une intention.
4. **Unité du CO₂.** La somme des `co2_grams` d'une chaîne égale le `kg CO2e`
   du DOM, aux arrondis près. Verrouille la seule chose qui établit l'unité.
5. **Recoupement des escales.** Valeur dérivée contre texte du DOM : égales sur
   le cas nominal ; sur désaccord, la dérivée gagne et l'avertissement sort.

Chaque nouveau test doit être vérifié **en échec** avant le correctif. Trois
tests tautologiques ont été écrits sur ce projet et attrapés en relecture ; la
vérification en échec est ce qui les aurait attrapés tout seuls.

### Avertissements

Un drapeau par cause, une fois par process, selon la discipline en place — cinq
drapeaux indépendants existent déjà et ne doivent pas se consommer entre eux.
Trois s'ajoutent : lecture de faits en échec, `sg[15]` à plusieurs entrées,
désaccord d'escale.

---

## 10. Reporté : le stockage

Décidé le 2026-10-09 : les caches et fichiers d'état sont **partagés, fusionnés
par clé**. L'écriture ligne à ligne remplace la réécriture de fichier entier, ce
qui supprime la corruption constatée — un scan restreint à une route avait effacé
la validité des quatorze autres.

Le passage à Postgres et/ou Redis est « à terme ». Recommandation, pour quand ce
sera le moment :

| Donnée | Magasin | Pourquoi |
| --- | --- | --- |
| Trois caches de scrape (`CACHE_TTL_HOURS = 24`) | **Redis** | le TTL existe déjà dans la config ; c'est la fonction de Redis |
| Validité des routes (`ROUTE_VALIDITY_TTL_DAYS = 7`) | **Redis** | même raison |
| Découverte de hubs (`HUB_DISCOVERY_TTL_DAYS`) | **Redis** | même raison |
| Scans, offres, comptes | **Postgres** | ce que l'utilisateur interroge et doit retrouver |

Tension à signaler : l'architecture approuvée décrit `scraper-py` comme **sans
état**. Y brancher Redis reste compatible — le service ne garde rien en local et
reste redémarrable — mais ce n'est plus « sans dépendance d'état ». À trancher
dans le sous-projet 2, où le contrat se décide.

---

## 11. Journal des décisions

| Date | Décision |
| --- | --- |
| 2026-10-09 | **Pas de mode démo** : l'authentification est obligatoire, un visiteur non authentifié n'a rien. La vitrine LinkedIn passe par le dépôt, des captures ou une vidéo. Remplace la direction antérieure « démo pour les anonymes ». |
| 2026-10-09 | **Caches partagés, fusionnés par clé.** |
| 2026-10-09 | **Les pondérations du score sont réglables par l'utilisateur**, comme la maquette. Gratuit : le score est une fonction pure de faits persistés, donc re-pondérer ne redemande aucun scraping. |
| 2026-10-09 | **Budget maximum et durée de vol maximum conservés**, côté utilisateur. |
| 2026-10-09 | **Coûts d'acheminement conservés** — la maquette les porte (`transport: 40`). |
| 2026-10-09 | **Le plancher d'escale dépend du bagage** : 2 h 30 en cabine seule, 4 h avec une soute (§5.3). Remplace une version antérieure de cette spec qui abaissait le plancher unique à 2 h 30 — elle alignait le code sur une copie de maquette au lieu de regarder la chaîne d'opérations au sol, dont le couperet d'enregistrement à T−60 consomme déjà l'essentiel. Sans effet sur la configuration en place, qui reste à 4 h. |
| 2026-10-09 | **`indus.md` est périmé et sans valeur.** La maquette fait foi. |
| 2026-10-09 | **Appareil et transporteur opérant retenus** après mesure, ainsi que CO₂ et espace aux jambes — « gratuits à prendre, ça pourrait servir ». |
