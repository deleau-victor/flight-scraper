# Faits de segment — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** extraire et persister les faits d'affichage de chaque segment (heures, durée, appareil, transporteur opérant, CO₂, escales) sans toucher au chemin d'épinglage, et rendre chaque offre actionnable par un lien de réservation exact.

**Architecture:** deux types côte à côte. `SegmentRef` reste l'identité tfs, inchangée, sérialisée dans son format à trois niveaux. Un nouveau `SegmentFacts` porte l'affichage, tous champs optionnels, sérialisé en JSON dans une colonne à part. L'extraction des faits est isolée dans son propre `try` pour qu'elle ne puisse jamais faire perdre une chaîne — donc un prix d'agence.

**Tech Stack:** Python 3.14, `uv`, pytest (`asyncio_mode = "auto"`), selectolax/lexbor, aucune bibliothèque de mock — l'injection de dépendance et `monkeypatch` suffisent.

**Spec:** `docs/superpowers/specs/2026-10-09-segment-facts-design.md`

## Global Constraints

- **Prose française, identifiants et noms de tests en anglais.** Convention du projet.
- **Aucune dégradation silencieuse.** Toute dégradation s'annonce. Un drapeau par cause, `global`, averti **une seule fois par process**, et les drapeaux ne se consomment jamais entre eux. Huit existent déjà dans `scrapers/booking_panel.py` et `fast_flights_patch.py` ; trois s'ajoutent ici.
- **`SegmentRef` ne change pas.** Ni ses champs, ni son format sérialisé `MAD-LIM-PU-301-20270428`.
- **Les faits ne doivent jamais coûter une identité.** Une levée pendant la lecture des faits rend `SegmentFacts()` vide ; elle n'écarte jamais la chaîne.
- **Tous les champs de `SegmentFacts` sont optionnels**, avec `None` par défaut. La dégradation est par champ, jamais en bloc.
- **`config` se lit par attribut à l'appel** (`import config` dans la fonction, puis `config.X`), jamais par `from config import X` au niveau module : le second fige le nom à l'import et rendrait tout réglage par requête impossible.
- **Commiter avant de muter.** Une tâche qui crée un fichier puis le modifie commite entre les deux ; ne jamais `git checkout` un fichier que la tâche elle-même vient de créer.
- **Chaque test nouveau est vérifié EN ÉCHEC avant son correctif.** Trois tests tautologiques ont été écrits sur ce projet et attrapés en relecture.
- La suite complète tourne en ~0,6 s pour **346 tests** au départ de ce plan. `uv run pytest -q` doit rester vert à chaque commit. Les attentes des étapes sont exprimées en **nombre de tests ajoutés**, pas en total absolu : un total devient faux dès qu'une tâche change d'ordre ou gagne un cas, et un implémenteur qui le voit faux doute du bon fichier.
- Vider `__pycache__` avant toute mesure et avant d'en conclure quoi que ce soit : `find . -name __pycache__ -type d -not -path './.venv/*' -exec rm -rf {} +`. Dans toute commande destructive, des chemins explicites, **jamais de glob** — zsh a `NOMATCH` actif et un motif sans correspondance avorte la commande entière.

## Review Focus

Cinq classes d'entrée que la spec implique sans qu'aucune tâche les exerce naturellement, les plus susceptibles de mordre d'abord. Chacune a son test assigné à la tâche qui possède le code.

1. **Vol de nuit** : `arr_time` plus petit que `dep_time` avec `arr_date` au lendemain. Une escale dérivée qui ignore les dates rend une valeur négative, et `calculate_layover_minutes` rend déjà `None` sur un négatif — l'escale disparaîtrait au lieu d'être juste. → Tâche 4, étape 1.
2. **CSV antérieur** relu sans la colonne `segments_facts` : `load_flights_from_csv` doit rendre une offre valide, pas lever `KeyError`. L'utilisateur a des CSV existants et `main_from_csv` les relit. → Tâche 5, étape 7.
3. **Offre non épinglable** (`segments == ""`) : `booking_url` doit rester `""`. Construire un `tfs` sans segment produirait un lien vers une recherche vide, c'est-à-dire un bouton qui mène nulle part en prétendant le contraire. → Tâche 6, étape 7.
4. **`sg[15]` mal formé** : `[[]]`, `[['LL']]`, ou une chaîne au lieu d'une liste. `operating` doit dégrader à `None`. Mesuré seulement sur des entrées bien formées, donc non couvert par l'observation. → Tâche 2, étape 7.
5. **Faits et identités désynchronisés** : une clé dans le JSON des faits sans identité correspondante, ou l'inverse. La relecture doit ignorer l'orpheline, jamais lever. → Tâche 5, étape 9.

---

## Structure des fichiers

| Fichier | Responsabilité, après ce plan |
| --- | --- |
| `config.py` | **Modifié** : `MIN_LAYOVER_HOURS` remplacé par `MIN_LAYOVER_HOURS_CABIN` et `MIN_LAYOVER_HOURS_CHECKED` |
| `utils.py` | **Modifié** : `min_layover_minutes()`, `derive_layover_minutes()` |
| `scrapers/booking_panel.py` | **Modifié** : `SegmentFacts`, `_at`, `_facts_from_chain_node`, `ChainIndex`, `parse_segment_index`, `format_segment_facts`, `parse_segment_facts_field`, `offer_booking_url` |
| `scrapers/booking_enrichment.py` | **Modifié** : le retour épinglé entre dans `tickets_for_offer`, `enrichment_stage` est posé |
| `scrapers/self_transfer_builder.py` | **Modifié** : le plancher d'escale passe par `min_layover_minutes()` |
| `fast_flights_patch.py` | **Modifié** : les faits s'attachent aux objets `Flight`, et le texte d'escale du DOM est lu |
| `models.py` | **Modifié** : `segments_facts`, `segments_retour`, `enrichment_stage` sur `FlightOffer` |
| `cache.py` | **Modifié** : les faits traversent le cache — sans ça la frise est vide sur un run en cache, soit la majorité des runs |
| `tests/fixtures/google_flights_chains.html` | **Modifié** : nœuds à 33 champs, plus un nœud court à 26 |

---

## Task 1: Le plancher d'escale dépend du bagage

**Files:**
- Modify: `config.py:66`
- Modify: `utils.py` (après `compute_baggage_penalty`)
- Modify: `scrapers/self_transfer_builder.py:12` et `:230-232`
- Test: `tests/test_self_transfer_passes.py`

**Interfaces:**
- Consumes: rien.
- Produces: `utils.min_layover_minutes() -> int`. Établit le motif « `import config` dans la fonction, puis `config.X` » que les tâches 5 et 6 réutilisent.

Contexte : en self-transfer les deux billets sont des contrats séparés, donc aucune valise n'est transférée. Avec une soute, le temps au sol doit contenir le tapis, le dépôt et le couperet d'enregistrement à T−60 — environ 2 h 35 sans le moindre retard. Sans soute, la chaîne tombe. Voir §5.3 de la spec.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_self_transfer_passes.py
def test_the_layover_floor_follows_what_the_traveller_carries(monkeypatch):
    """Avec une soute il faut récupérer la valise et la redéposer avant le
    couperet d'enregistrement du second billet ; sans soute, rien de tout ça.

    Un plancher unique traiterait les deux cas comme un seul, et le plus
    exigeant déciderait pour l'autre."""
    import config
    from utils import min_layover_minutes

    monkeypatch.setattr(config, "BAGGAGE_REQUIREMENT", "checked")
    assert min_layover_minutes() == 240

    monkeypatch.setattr(config, "BAGGAGE_REQUIREMENT", "cabin")
    assert min_layover_minutes() == 150


def test_the_layover_floor_is_read_at_call_time(monkeypatch):
    """Lu par attribut et non figé à l'import : sans ça le multi-utilisateur
    ne pourrait pas le régler par requête, et ce test ne passerait pas."""
    import config
    from utils import min_layover_minutes

    monkeypatch.setattr(config, "BAGGAGE_REQUIREMENT", "cabin")
    monkeypatch.setattr(config, "MIN_LAYOVER_HOURS_CABIN", 3.0)
    assert min_layover_minutes() == 180
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_self_transfer_passes.py -q -k layover_floor`
Expected: FAIL avec `ImportError: cannot import name 'min_layover_minutes'`

- [ ] **Step 3: Replace the single floor in config**

Dans `config.py`, remplacer la ligne `MIN_LAYOVER_HOURS = 4` par :

```python
# Deux planchers, parce que le temps au sol d'un self-transfer ne contient pas
# les mêmes opérations selon ce qu'on emporte (cf. spec §5.3) : avec une soute
# il faut le tapis, le dépôt, et le couperet d'enregistrement du second billet
# à T−60 — soit ~2 h 35 sans le moindre retard. Sans soute, rien que le
# couperet.
MIN_LAYOVER_HOURS_CABIN = 2.5
MIN_LAYOVER_HOURS_CHECKED = 4
```

`MAX_LAYOVER_HOURS = 28` reste inchangé.

- [ ] **Step 4: Add the accessor**

Dans `utils.py`, juste après `compute_baggage_penalty` :

```python
def min_layover_minutes() -> int:
    """Plancher d'escale en self-transfer, selon ce que l'utilisateur emporte.

    `import config` ici et lecture par attribut, exactement comme
    `compute_baggage_penalty` : `from config import X` au niveau module
    FIGERAIT le nom à l'import, et `monkeypatch.setattr(config, ...)`
    n'aurait plus aucun effet — ni le réglage par requête que le
    multi-utilisateur demandera.
    """
    import config

    hours = (
        config.MIN_LAYOVER_HOURS_CHECKED
        if config.BAGGAGE_REQUIREMENT == "checked"
        else config.MIN_LAYOVER_HOURS_CABIN
    )
    return int(hours * 60)
```

- [ ] **Step 5: Run test to verify it passes**

Run: `uv run pytest tests/test_self_transfer_passes.py -q -k layover_floor`
Expected: PASS, 2 tests

- [ ] **Step 6: Wire the builder to the accessor**

Dans `scrapers/self_transfer_builder.py`, retirer `MIN_LAYOVER_HOURS` de l'import `from config import (...)` ligne 12 — **garder** `MAX_LAYOVER_HOURS` — et ajouter `min_layover_minutes` à l'import `from utils import (...)`.

Puis remplacer les deux gardes des lignes 230-232 :

```python
        floor = min_layover_minutes()
        if not (floor <= layover_aller <= MAX_LAYOVER_HOURS * 60):
            return None
        if not (floor <= layover_retour <= MAX_LAYOVER_HOURS * 60):
            return None
```

Et à la ligne ~410, dans le message récapitulatif, remplacer
`f"({MIN_LAYOVER_HOURS}h-{MAX_LAYOVER_HOURS}h), de prix "` par
`f"({min_layover_minutes() / 60:g}h-{MAX_LAYOVER_HOURS}h), de prix "`.

- [ ] **Step 7: Verify the whole suite, including the existing expectations**

Run: `uv run pytest -q`
Expected: PASS — la suite entière, verte, **2 tests de plus** qu'avant cette tâche.

La configuration en place vaut `BAGGAGE_REQUIREMENT = "checked"`, donc le plancher reste 240 min : les deux tests existants qui l'énoncent (`tests/test_self_transfer_passes.py:184` « 4 h..28 h » et `:229` « une escale de 1 h doit être écartée ») restent vrais **sans modification**. S'ils échouent, c'est que l'accesseur ne lit pas la bonne valeur par défaut — pas que les tests sont périmés.

- [ ] **Step 8: Update the two test docstrings that name the old constant**

Les docstrings de `tests/test_self_transfer_passes.py:184` et `:229` nomment `MIN_LAYOVER_HOURS`, qui n'existe plus. Remplacer la mention par `min_layover_minutes()` et préciser « 240 min en mode soute, la configuration en place ». Ne changer **aucune assertion**.

- [ ] **Step 9: Commit**

```bash
git add config.py utils.py scrapers/self_transfer_builder.py tests/test_self_transfer_passes.py
git commit -m "feat(escale): le plancher dépend de ce que l'utilisateur emporte"
```

---

## Task 2: `SegmentFacts` et la lecture du nœud

**Files:**
- Modify: `scrapers/booking_panel.py` (après `SegmentRef`, et `_segment_from_chain_node`)
- Test: `tests/test_booking_parsers.py`

**Interfaces:**
- Consumes: rien.
- Produces:
  - `SegmentFacts` — dataclass gelée, douze champs tous `None` par défaut.
  - `_at(node: list, index: int) -> object | None`
  - `_facts_from_chain_node(node: list) -> SegmentFacts`
  - `_segment_from_chain_node(node: list) -> SegmentRef` — **signature inchangée**, pour ne pas toucher aux appelants dans cette tâche.

- [ ] **Step 1: Grow the test helper to the real shape**

Le helper `_chain_segment` de `tests/test_booking_parsers.py:170` construit des nœuds à **23** champs. Mesuré sur capture réelle : les nœuds en portent **33**, ou **26**. La fixture sous-représente donc le réel de dix champs, dont l'appareil et le CO₂ — toute la suite validerait une forme que Google n'envoie jamais.

Remplacer le helper par :

```python
def _chain_segment(frm, to, carrier, number, ymd, *,
                   dep_time=(8, 55), arr_time=(13, 5), duration=670,
                   aircraft="Boeing 787", operating=None, legroom="30 in",
                   co2_grams=502379, length=33):
    """Un segment de chaîne synthétique, à la forme RÉELLE.

    `length` existe parce que les nœuds mesurés font 33 champs ou 26 : un
    nœud court passe le filtre `_is_chain_segment` (qui n'exige que
    `len > 22`) et n'a ni index 30 ni 31. Construire uniquement des nœuds
    longs ferait passer les tests sur une forme que Google n'envoie pas.
    """
    node = [None] * length
    node[3], node[6] = frm, to
    node[4], node[5] = f"{frm} International", f"{to} International"
    node[8], node[10] = list(dep_time), list(arr_time)
    node[11] = duration
    if length > 14:
        node[14] = legroom
    node[15] = operating
    if length > 17:
        node[17] = aircraft
    node[20] = [int(ymd[:4]), int(ymd[4:6]), int(ymd[6:])]
    node[21] = [int(ymd[:4]), int(ymd[4:6]), int(ymd[6:])]
    node[22] = [carrier, number, None, carrier]
    if length > 31:
        node[30] = legroom.replace("in", "inches")
        node[31] = co2_grams
    return node
```

- [ ] **Step 2: Run the suite to confirm the helper change breaks nothing**

Run: `uv run pytest -q`
Expected: PASS — la suite entière, verte, **au même compte** qu'avant. Le helper ne touche que des index que rien ne lit encore ; si un test échoue, c'est qu'il dépendait de la longueur 23, ce qui est précisément le défaut à corriger.

- [ ] **Step 3: Commit the fixture correction alone**

```bash
git add tests/test_booking_parsers.py
git commit -m "test(fixtures): des nœuds de segment à la forme réelle, 33 ou 26 champs"
```

- [ ] **Step 4: Write the failing tests for the facts**

```python
# tests/test_booking_parsers.py
def test_segment_facts_read_every_measured_field():
    """Les douze champs mesurés sur capture réelle (spec §2.2)."""
    from scrapers.booking_panel import _facts_from_chain_node

    node = _chain_segment("CDG", "BOG", "AV", "55", "20270428")
    facts = _facts_from_chain_node(node)
    assert facts.dep_time == (8, 55)
    assert facts.arr_time == (13, 5)
    assert facts.dep_date == "2027-04-28"
    assert facts.arr_date == "2027-04-28"
    assert facts.duration_min == 670
    assert facts.aircraft == "Boeing 787"
    assert facts.carrier_name == "AV"
    assert facts.from_airport == "CDG International"
    assert facts.to_airport == "BOG International"
    assert facts.legroom == "30 in"
    assert facts.co2_grams == 502379
    assert facts.operating is None


def test_segment_facts_tolerate_a_short_node():
    """Mesuré : 1 segment sur 17 porte 26 champs, et passe le filtre
    `len > 22`. Lire sg[31] sans garde lève IndexError — constaté pendant la
    mesure, pas supposé.

    Les taux de présence mesurés commandent les assertions : `[14]` est
    présent 17/17, donc l'espace aux jambes SURVIT sur un nœud court ; seuls
    `[30]` et `[31]` manquent (16/17). Affirmer `legroom is None` ici serait
    faux, et ferait « corriger » du code juste."""
    from scrapers.booking_panel import _facts_from_chain_node

    facts = _facts_from_chain_node(
        _chain_segment("CDG", "BOG", "AV", "55", "20270428", length=26)
    )
    assert facts.co2_grams is None          # [31] absent du nœud court
    assert facts.legroom == "30 in"         # [14] présent, mesuré 17/17
    assert facts.dep_time == (8, 55)        # le cœur reste lisible


def test_segment_facts_read_an_empty_aircraft_as_unknown():
    """Mesuré sur le segment code-share CDG-BCN VY8061 : sg[17] vaut ''.
    La chaîne vide est une absence, pas un nom d'appareil — sans quoi la
    frise afficherait une ligne vide là où elle doit ne rien afficher."""
    from scrapers.booking_panel import _facts_from_chain_node

    node = _chain_segment("CDG", "BCN", "VY", "8061", "20270428", aircraft="")
    assert _facts_from_chain_node(node).aircraft is None


def test_segment_facts_read_the_operating_carrier():
    """sg[15] porte l'OPÉRANT : mesuré `[['LL','5161',None,'LEVEL']]` sur un
    CDG-BCN VY8061 commercialisé par Vueling. sg[22] porte le commercial.
    Une version antérieure de la spec affirmait l'inverse."""
    from scrapers.booking_panel import SegmentRef, _facts_from_chain_node

    node = _chain_segment(
        "CDG", "BCN", "VY", "8061", "20270428",
        operating=[["LL", "5161", None, "LEVEL"]],
    )
    facts = _facts_from_chain_node(node)
    assert facts.operating == SegmentRef(
        from_iata="CDG", to_iata="BCN", carrier="LL", number="5161",
        date="2027-04-28",
    )
```

- [ ] **Step 5: Run tests to verify they fail**

Run: `uv run pytest tests/test_booking_parsers.py -q -k segment_facts`
Expected: FAIL avec `ImportError: cannot import name '_facts_from_chain_node'`

- [ ] **Step 6: Implement the type and the reader**

Dans `scrapers/booking_panel.py`, juste après la définition de `SegmentRef` :

```python
@dataclass(frozen=True)
class SegmentFacts:
    """Ce qu'on AFFICHE d'un segment. Jamais ce qu'on renvoie à Google.

    Séparé de `SegmentRef` délibérément : celui-ci est l'identité tfs, il
    traverse un format sérialisé à trois niveaux et porte l'épinglage. Y
    faire entrer « Airbus A320 » imposerait de l'échappement sur le chemin
    critique du prix réservable, pour un bénéfice d'affichage.

    Tous les champs sont optionnels, et la dégradation est PAR CHAMP :
    mesuré, `sg[17]` vaut '' sur un segment code-share et 'Boeing 787' sur
    son voisin. Une frise qui exigerait l'appareil serait vide sur tout le
    code-share.
    """
    dep_time: tuple[int, int] | None = None
    arr_time: tuple[int, int] | None = None
    dep_date: str | None = None
    arr_date: str | None = None
    duration_min: int | None = None
    aircraft: str | None = None
    operating: SegmentRef | None = None
    carrier_name: str | None = None
    from_airport: str | None = None
    to_airport: str | None = None
    legroom: str | None = None
    co2_grams: int | None = None
    # L'escale QUI SUIT ce segment, en minutes. Nulle sur le dernier segment
    # d'une chaîne. Elle n'est PAS lue dans le nœud — elle n'y est pas : elle
    # est dérivée des heures de deux segments voisins puis recoupée avec le
    # texte du DOM (tâche 5). Elle vit ici plutôt que dans une seconde
    # structure pour que tout ce qui décrit un segment reste indexé par ce
    # segment.
    layover_after_min: int | None = None
```

Puis, juste avant `_segment_from_chain_node` :

```python
def _at(node: list, index: int) -> object | None:
    """Rend None au-delà de la fin du nœud.

    Mesuré : les longueurs observées sont 26 ou 33, et `_is_chain_segment`
    n'exige que `len > 22`. Lire sg[31] sans cette garde lève IndexError sur
    un nœud court — constaté pendant la mesure.
    """
    return node[index] if index < len(node) else None


def _hm(value: object) -> tuple[int, int] | None:
    """`[10, 10]` → `(10, 10)`. Toute autre forme → None."""
    if isinstance(value, list) and len(value) == 2:
        if all(isinstance(v, int) for v in value):
            return (value[0], value[1])
    return None


def _ymd(value: object) -> str | None:
    """`[2027, 4, 28]` → « 2027-04-28 ». Toute autre forme → None."""
    if isinstance(value, list) and len(value) == 3:
        if all(isinstance(v, int) for v in value):
            return f"{value[0]:04d}-{value[1]:02d}-{value[2]:02d}"
    return None


def _operating_from(node: list, date: str | None) -> SegmentRef | None:
    """Transporteur opérant, lu dans sg[15].

    C'est une LISTE de listes : on prend la première entrée et on avertit une
    fois s'il y en a plusieurs, plutôt que de choisir en silence. `None` est
    le cas normal — mesuré, 12 segments sur 17 — parce que sg[15] n'est
    rempli que lorsque l'opérant diffère du commercial.
    """
    global _chain_operating_warned

    entries = _at(node, 15)
    if not isinstance(entries, list) or not entries:
        return None
    if len(entries) > 1 and not _chain_operating_warned:
        _chain_operating_warned = True
        print(
            f"⚠️  _operating_from : sg[15] porte {len(entries)} transporteurs "
            f"opérants, la première entrée est retenue "
            f"(avertissement unique par process)."
        )
    first = entries[0]
    if not isinstance(first, list) or len(first) < 2:
        return None
    carrier, number = first[0], first[1]
    if not isinstance(carrier, str) or carrier == "":
        return None
    return SegmentRef(
        from_iata=node[3], to_iata=node[6], carrier=carrier,
        number=str(number), date=date or "",
    )


def _facts_from_chain_node(node: list) -> SegmentFacts:
    """Faits d'affichage d'un segment. Peut lever ; l'appelant isole.

    Aucun de ces champs n'est porteur : `parse_segment_index` rend
    `SegmentFacts()` vide si cette fonction échoue, et garde l'identité.
    """
    dep_date = _ymd(_at(node, 20))
    aircraft = _at(node, 17)
    flight = _at(node, 22)
    name = flight[3] if isinstance(flight, list) and len(flight) > 3 else None
    co2 = _at(node, 31)
    legroom = _at(node, 14)
    return SegmentFacts(
        dep_time=_hm(_at(node, 8)),
        arr_time=_hm(_at(node, 10)),
        dep_date=dep_date,
        arr_date=_ymd(_at(node, 21)),
        duration_min=_at(node, 11) if isinstance(_at(node, 11), int) else None,
        aircraft=aircraft if isinstance(aircraft, str) and aircraft else None,
        operating=_operating_from(node, dep_date),
        carrier_name=name if isinstance(name, str) and name else None,
        from_airport=_at(node, 4) if isinstance(_at(node, 4), str) else None,
        to_airport=_at(node, 5) if isinstance(_at(node, 5), str) else None,
        legroom=legroom if isinstance(legroom, str) and legroom else None,
        co2_grams=co2 if isinstance(co2, int) else None,
    )
```

Et déclarer le drapeau à côté des trois existants (`_chain_blob_warned`, `_chain_dropped_warned`, `_chain_collision_warned`) :

```python
_chain_operating_warned = False
```

- [ ] **Step 7: Write the failing test for a malformed `sg[15]`** *(Review Focus 4)*

```python
def test_segment_facts_degrade_a_malformed_operating_carrier():
    """sg[15] n'est mesuré que bien formé. Une entrée vide, à un seul
    élément, ou pas une liste du tout, doit rendre `operating = None` — pas
    lever, parce qu'une levée ici ferait perdre toute la chaîne au niveau
    supérieur, donc un prix d'agence pour un nom de compagnie."""
    from scrapers.booking_panel import _facts_from_chain_node

    for broken in ([[]], [["LL"]], "LEVEL", [None], [["", "5161"]]):
        node = _chain_segment("CDG", "BCN", "VY", "8061", "20270428",
                              operating=broken)
        assert _facts_from_chain_node(node).operating is None, broken


def test_segment_facts_warn_once_on_several_operating_carriers(monkeypatch, capsys):
    """Plusieurs opérants : on retient le premier, mais on le DIT. Choisir en
    silence masquerait un changement de forme côté Google."""
    import scrapers.booking_panel as booking_panel
    from scrapers.booking_panel import _facts_from_chain_node

    monkeypatch.setattr(booking_panel, "_chain_operating_warned", False)
    node = _chain_segment(
        "CDG", "BCN", "VY", "8061", "20270428",
        operating=[["LL", "5161", None, "LEVEL"], ["IB", "2611", None, "Iberia"]],
    )
    assert _facts_from_chain_node(node).operating.carrier == "LL"
    out = capsys.readouterr().out
    assert "2 transporteurs" in out
    assert "chains-dropped" not in out        # les drapeaux restent distincts
```

- [ ] **Step 8: Run the whole facts suite**

Run: `uv run pytest tests/test_booking_parsers.py -q -k segment_facts`
Expected: PASS, 6 tests dans ce filtre. Les deux tests de l'étape 7 doivent avoir échoué avant l'étape 6 — les relancer sur le code d'avant si le doute subsiste.

- [ ] **Step 9: Commit**

```bash
git add scrapers/booking_panel.py tests/test_booking_parsers.py
git commit -m "feat(segments): SegmentFacts, lecture bornée des 33 champs du nœud"
```

---

## Task 3: L'index des chaînes porte les faits, sans jamais perdre une identité

**Files:**
- Modify: `scrapers/booking_panel.py` (`parse_segment_chains`)
- Test: `tests/test_booking_parsers.py`

**Interfaces:**
- Consumes: `SegmentFacts`, `_facts_from_chain_node` (tâche 2).
- Produces:
  - `ChainIndex` — dataclass gelée : `refs: dict[Key, tuple[SegmentRef, ...]]`, `facts: dict[Key, tuple[SegmentFacts, ...]]`, où `Key = tuple[str, str, str, str, tuple[str, ...]]`.
  - `parse_segment_index(html: str) -> ChainIndex`
  - `parse_segment_chains(html: str) -> dict[Key, tuple[SegmentRef, ...]]` — **conservée**, devient un mince appel à `parse_segment_index(...).refs`.

Pourquoi conserver `parse_segment_chains` : ses deux appelants (`fast_flights_patch.extract_segments_from_html`, `booking_panel.parse_itinerary_rows`) et une quinzaine de tests s'appuient sur sa signature. La garder intacte fait de cette tâche un ajout pur, et le blob n'est parcouru qu'une fois.

- [ ] **Step 1: Write the failing test**

```python
def test_parse_segment_index_returns_facts_alongside_identities():
    """Les faits sont indexés par la MÊME clé que les identités, pour que la
    frise retrouve les siens sans dépendre de l'ordre."""
    from scrapers.booking_panel import chain_key, parse_segment_index

    chain = [
        _chain_segment("CDG", "BOG", "AV", "55", "20270428"),
        _chain_segment("BOG", "LIM", "AV", "51", "20270428",
                       duration=185, aircraft="Airbus A320", co2_grams=168962),
    ]
    index = parse_segment_index(_chain_blob_html([chain]))
    key = ("CDG", "BOG", "AV", "55", ("BOG",))
    assert [s.number for s in index.refs[key]] == ["55", "51"]
    assert [f.aircraft for f in index.facts[key]] == ["Boeing 787", "Airbus A320"]
    assert index.facts[key][1].co2_grams == 168962


def test_parse_segment_chains_still_returns_identities_only():
    """L'ancienne signature est conservée : quinze tests et deux appelants en
    dépendent, et le blob ne doit être parcouru qu'une fois."""
    from scrapers.booking_panel import parse_segment_chains, parse_segment_index

    html = _chain_blob_html([[_chain_segment("CDG", "LIM", "AF", "500", "20270428")]])
    assert parse_segment_chains(html) == parse_segment_index(html).refs
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_booking_parsers.py -q -k parse_segment_index`
Expected: FAIL avec `ImportError: cannot import name 'parse_segment_index'`

- [ ] **Step 3: Implement `ChainIndex` and the split**

Dans `scrapers/booking_panel.py`, avant `parse_segment_chains` :

```python
@dataclass(frozen=True)
class ChainIndex:
    """Identités et faits d'une page, indexés par la même clé.

    Deux dictionnaires plutôt qu'un seul de couples : les identités ont des
    consommateurs qui n'ont que faire des faits (`build_tfs`, `is_pinnable`,
    le cache), et les faire voyager ensemble obligerait chacun à déballer ce
    qu'il ignore.
    """
    refs: dict[tuple[str, str, str, str, tuple[str, ...]],
               tuple[SegmentRef, ...]]
    facts: dict[tuple[str, str, str, str, tuple[str, ...]],
                tuple[SegmentFacts, ...]]
```

Renommer le corps existant de `parse_segment_chains` en `parse_segment_index`, en changeant **trois choses** et rien d'autre :

1. les deux dictionnaires au lieu d'un : `refs` et `facts` ;
2. dans la boucle par chaîne, après le calcul de `segments` (les identités), lire les faits **dans leur propre `try`** :

```python
        # Les faits ne doivent JAMAIS coûter une identité : une levée ici est
        # une perte d'affichage, alors qu'écarter la chaîne serait une perte
        # de prix d'agence. Ce `try` est la contrainte dure de la spec (§4.3),
        # et le test de l'étape 5 est ce qui la rend vraie plutôt
        # qu'intentionnelle.
        try:
            facts_for_chain = tuple(_facts_from_chain_node(n) for n in chain)
        except Exception:
            facts_for_chain = tuple(SegmentFacts() for _ in chain)
            if not _chain_facts_warned:
                _chain_facts_warned = True
                print(
                    f"⚠️  parse_segment_index : lecture des faits en échec pour "
                    f"{key} — identité conservée, faits vides, la frise "
                    f"dégradera champ par champ "
                    f"(avertissement unique par process)."
                )
```

3. l'écriture finale : `refs[key] = segments` et `facts[key] = facts_for_chain`, puis `return ChainIndex(refs=refs, facts=facts)`.

Ajouter `_chain_facts_warned` à la liste des `global` de la fonction, et le déclarer à `False` à côté des autres drapeaux.

Enfin, remplacer `parse_segment_chains` par :

```python
def parse_segment_chains(
    html: str,
) -> dict[tuple[str, str, str, str, tuple[str, ...]], tuple[SegmentRef, ...]]:
    """Identités seules. Conservée pour ses appelants, qui n'ont pas besoin
    des faits : `fast_flights_patch.extract_segments_from_html` et
    `parse_itinerary_rows` n'épinglent que des identités."""
    return parse_segment_index(html).refs
```

- [ ] **Step 4: Run the whole suite**

Run: `uv run pytest -q`
Expected: PASS — **2 tests de plus** que l'état d'arrivée de la tâche 2. Les quinze tests existants de `parse_segment_chains` doivent passer **inchangés** — s'il faut en toucher un, c'est que la signature a bougé, ce que cette tâche interdit.

- [ ] **Step 5: Write the failing test for the hard constraint**

```python
def test_a_failure_to_read_facts_never_costs_an_identity(monkeypatch, capsys):
    """La contrainte dure de la spec (§4.3). Sans ce test, elle n'est qu'une
    intention dans un commentaire.

    Un appareil mal formé qui ferait écarter la chaîne annulerait le travail
    sur les correspondances épinglables : plus de chaîne, donc plus
    d'épinglage, donc plus de prix d'agence — pour un nom d'avion."""
    import scrapers.booking_panel as booking_panel
    from scrapers.booking_panel import parse_segment_index

    def _exploding_facts(node):
        raise ValueError("forme inattendue")

    monkeypatch.setattr(booking_panel, "_chain_facts_warned", False)
    monkeypatch.setattr(booking_panel, "_facts_from_chain_node", _exploding_facts)
    chain = [_chain_segment("CDG", "LIM", "AF", "500", "20270428")]
    index = parse_segment_index(_chain_blob_html([chain]))

    key = ("CDG", "LIM", "AF", "500", ())
    assert [s.number for s in index.refs[key]] == ["500"]    # l'identité vit
    assert index.facts[key] == (booking_panel.SegmentFacts(),)
    out = capsys.readouterr().out
    assert "lecture des faits en échec" in out
    assert "chains-dropped" not in out


def test_the_co2_unit_is_grams_checked_against_the_dom():
    """Rien dans le blob ne documente l'unité de sg[31]. Ce qui l'établit,
    c'est la concordance avec le « N kg CO2e » que le DOM annonce pour la
    même ligne — mesuré 8 fois sur 8, à ±0 kg.

    Sans ce test, une lecture en kilogrammes passerait la revue et la frise
    afficherait « 502 379 kg » sur un Paris-Bogotá."""
    from scrapers.booking_panel import parse_segment_index

    chain = [
        _chain_segment("CDG", "BOG", "AV", "55", "20270428", co2_grams=502379),
        _chain_segment("BOG", "LIM", "AV", "51", "20270428", co2_grams=168962),
    ]
    html = (
        '<li class="pIav2d">'
        '<div class="BbR8Ec">1 stop4 hr 40 min layover BOG</div>'
        '<div>671 kg CO2e</div>'
        '<a data-travelimpactmodelwebsiteurl="'
        'https://www.travelimpactmodel.org/lookup/flight?itinerary='
        'CDG-BOG-AV-55-20270428">x</a></li>'
        + _chain_blob_html([chain])
    )
    index = parse_segment_index(html)
    key = ("CDG", "BOG", "AV", "55", ("BOG",))
    total_kg = round(sum(f.co2_grams for f in index.facts[key]) / 1000)
    assert total_kg == 671
```

- [ ] **Step 6: Run both, then the suite**

Run: `uv run pytest tests/test_booking_parsers.py -q -k "facts_never_costs or co2_unit"`
Expected: PASS, 2 tests.

Puis vérifier qu'il échoue sans la protection : déplacer temporairement l'appel `_facts_from_chain_node` hors de son `try`, relancer, constater l'échec, remettre. C'est la vérification en échec exigée par les contraintes globales.

- [ ] **Step 7: Commit**

```bash
git add scrapers/booking_panel.py tests/test_booking_parsers.py
git commit -m "feat(segments): l'index porte les faits, une levée ne coûte jamais l'identité"
```

---

## Task 4: Escales dérivées, recoupées par le DOM

**Files:**
- Modify: `utils.py` (après `calculate_layover_minutes`)
- Modify: `fast_flights_patch.py` (après `extract_layovers_from_html`)
- Test: `tests/test_layover_extraction.py`

**Interfaces:**
- Consumes: `SegmentFacts` (tâche 2).
- Produces:
  - `utils.derive_layover_minutes(before: SegmentFacts, after: SegmentFacts) -> int | None`
  - `fast_flights_patch.extract_dom_layover_minutes(row_html: str) -> list[int]`

- [ ] **Step 1: Write the failing tests, night flight included** *(Review Focus 1)*

```python
# tests/test_layover_extraction.py
def test_derive_layover_from_two_segments():
    """13:05 → 17:45 le même jour : 4 h 40."""
    from scrapers.booking_panel import SegmentFacts
    from utils import derive_layover_minutes

    before = SegmentFacts(arr_time=(13, 5), arr_date="2027-04-28")
    after = SegmentFacts(dep_time=(17, 45), dep_date="2027-04-28")
    assert derive_layover_minutes(before, after) == 280


def test_derive_layover_across_midnight():
    """Un vol de nuit : arrivée 23:40, départ 06:15 le LENDEMAIN.

    Sans les dates, la soustraction rend −1045 min, et
    `calculate_layover_minutes` rend déjà None sur un négatif : l'escale
    disparaîtrait au lieu d'être juste. C'est la raison d'être de `arr_date`
    et `dep_date` dans `SegmentFacts`."""
    from scrapers.booking_panel import SegmentFacts
    from utils import derive_layover_minutes

    before = SegmentFacts(arr_time=(23, 40), arr_date="2027-04-28")
    after = SegmentFacts(dep_time=(6, 15), dep_date="2027-04-29")
    assert derive_layover_minutes(before, after) == 395


def test_derive_layover_returns_none_without_the_data():
    """Un champ manquant rend None, pas 0 : une escale inconnue n'est pas
    une escale nulle, et les confondre ferait passer un enchaînement
    impossible pour une correspondance serrée."""
    from scrapers.booking_panel import SegmentFacts
    from utils import derive_layover_minutes

    assert derive_layover_minutes(SegmentFacts(), SegmentFacts()) is None
    assert derive_layover_minutes(
        SegmentFacts(arr_time=(13, 5), arr_date="2027-04-28"), SegmentFacts()
    ) is None


def test_derive_layover_returns_none_when_the_order_is_impossible():
    """Départ avant l'arrivée du vol précédent : la chaîne décrit un trajet
    que personne ne prend. None, pas un négatif."""
    from scrapers.booking_panel import SegmentFacts
    from utils import derive_layover_minutes

    before = SegmentFacts(arr_time=(13, 5), arr_date="2027-04-29")
    after = SegmentFacts(dep_time=(6, 15), dep_date="2027-04-28")
    assert derive_layover_minutes(before, after) is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_layover_extraction.py -q -k derive_layover`
Expected: FAIL avec `ImportError: cannot import name 'derive_layover_minutes'`

- [ ] **Step 3: Implement the derivation**

Dans `utils.py`, après `calculate_layover_minutes` :

```python
def derive_layover_minutes(before, after) -> int | None:
    """Minutes au sol entre deux segments, dates comprises.

    `before` et `after` sont des `SegmentFacts`. Les DATES comptent : un vol
    de nuit arrive à 23:40 et repart à 06:15 le lendemain, soit 6 h 35 au
    sol. Une soustraction d'heures seules rendrait −17 h 25, et
    `calculate_layover_minutes` — qui ne voit que des heures — rend déjà None
    sur un négatif : l'escale disparaîtrait au lieu d'être juste.

    Rend None dès qu'une donnée manque ou que l'ordre est impossible. None
    signifie « inconnue », jamais « nulle » : les confondre ferait passer un
    enchaînement irréalisable pour une correspondance serrée.
    """
    from datetime import datetime

    if not all((before.arr_date, before.arr_time, after.dep_date, after.dep_time)):
        return None
    try:
        arr = datetime.fromisoformat(
            f"{before.arr_date}T{before.arr_time[0]:02d}:{before.arr_time[1]:02d}"
        )
        dep = datetime.fromisoformat(
            f"{after.dep_date}T{after.dep_time[0]:02d}:{after.dep_time[1]:02d}"
        )
    except (ValueError, TypeError):
        return None
    minutes = int((dep - arr).total_seconds() / 60)
    return minutes if minutes >= 0 else None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_layover_extraction.py -q -k derive_layover`
Expected: PASS, 4 tests

- [ ] **Step 5: Write the failing test for the DOM cross-check**

```python
def test_extract_dom_layover_minutes_reads_the_plain_text():
    """Mesuré : 42 occurrences de « N hr M min layover » sur une capture
    réelle. Deuxième source indépendante de la même grandeur, donc un
    contrôle gratuit."""
    from fast_flights_patch import extract_dom_layover_minutes

    html = (
        '<li><div class="BbR8Ec">1 stop2 hr 15 min layover BOG</div></li>'
    )
    assert extract_dom_layover_minutes(html) == [135]


def test_extract_dom_layover_minutes_reads_whole_hours():
    """« 25 hr layover » : pas de minutes du tout dans le texte."""
    from fast_flights_patch import extract_dom_layover_minutes

    html = '<li><div class="BbR8Ec">1 stop25 hr layover YUL</div></li>'
    assert extract_dom_layover_minutes(html) == [1500]


def test_extract_dom_layover_minutes_is_empty_on_a_nonstop():
    from fast_flights_patch import extract_dom_layover_minutes

    assert extract_dom_layover_minutes(
        '<li><div class="BbR8Ec">Nonstop</div></li>'
    ) == []
```

- [ ] **Step 6: Run tests to verify they fail**

Run: `uv run pytest tests/test_layover_extraction.py -q -k dom_layover`
Expected: FAIL avec `ImportError: cannot import name 'extract_dom_layover_minutes'`

- [ ] **Step 7: Implement the DOM reader**

Dans `fast_flights_patch.py`, après `extract_layovers_from_html` :

```python
#: « 2 hr 15 min layover », « 25 hr layover » — les minutes sont optionnelles.
_DOM_LAYOVER_RE = re.compile(
    r"(\d+)\s*hr(?:\s*(\d+)\s*min)?\s*layover", re.IGNORECASE
)


def extract_dom_layover_minutes(row_html: str) -> list[int]:
    """Durées d'escale annoncées en clair par le DOM, en minutes.

    Deuxième source pour une grandeur que `utils.derive_layover_minutes`
    calcule déjà depuis les heures. Elle ne sert pas à produire la valeur
    retenue : elle sert à CONTRÔLER celle qu'on produit. C'est la classe de
    garde-fou qui aurait attrapé plus tôt l'attribution d'un retour LIM→BOG
    à un tronçon déclaré LIM→CDG.
    """
    from selectolax.lexbor import LexborHTMLParser

    cell = LexborHTMLParser(row_html).css_first(".BbR8Ec")
    if cell is None:
        return []
    out = []
    for hours, minutes in _DOM_LAYOVER_RE.findall(cell.text() or ""):
        out.append(int(hours) * 60 + (int(minutes) if minutes else 0))
    return out
```

- [ ] **Step 8: Write the failing test for the disagreement rule**

```python
def test_layover_disagreement_keeps_the_derived_value(monkeypatch, capsys):
    """Deux sources, une qui arbitre. On garde la DÉRIVÉE : elle vient de la
    même source que tout le reste, là où le texte du DOM dépend de la locale
    — et la locale du panneau est figée à en-US précisément parce que les
    parseurs n'en gèrent qu'une.

    Le désaccord s'annonce : il signalerait un changement de forme côté
    Google avant qu'il ne fausse un classement."""
    import fast_flights_patch as patch
    from fast_flights_patch import reconcile_layover_minutes

    monkeypatch.setattr(patch, "_layover_disagreement_warned", False)
    assert reconcile_layover_minutes(derived=280, from_dom=135) == 280
    out = capsys.readouterr().out
    assert "escale" in out and "280" in out and "135" in out


def test_layover_agreement_is_silent(monkeypatch, capsys):
    import fast_flights_patch as patch
    from fast_flights_patch import reconcile_layover_minutes

    monkeypatch.setattr(patch, "_layover_disagreement_warned", False)
    assert reconcile_layover_minutes(derived=135, from_dom=135) == 135
    assert capsys.readouterr().out == ""


def test_layover_falls_back_to_the_dom_when_derivation_failed(monkeypatch, capsys):
    """Dérivée absente (un champ manquait) : le DOM vaut mieux que rien, et
    ce n'est pas un désaccord — donc pas d'avertissement."""
    import fast_flights_patch as patch
    from fast_flights_patch import reconcile_layover_minutes

    monkeypatch.setattr(patch, "_layover_disagreement_warned", False)
    assert reconcile_layover_minutes(derived=None, from_dom=135) == 135
    assert capsys.readouterr().out == ""
```

- [ ] **Step 9: Implement the reconciliation**

Dans `fast_flights_patch.py`, après `extract_dom_layover_minutes` :

```python
_layover_disagreement_warned = False


def reconcile_layover_minutes(*, derived: int | None, from_dom: int | None) -> int | None:
    """Arbitre entre les deux sources d'une durée d'escale.

    La dérivée gagne quand les deux existent et diffèrent. Le DOM sert de
    repli quand la dérivation a manqué de données — ce n'est pas un
    désaccord, donc pas un avertissement.
    """
    global _layover_disagreement_warned

    if derived is None:
        return from_dom
    if from_dom is not None and derived != from_dom:
        if not _layover_disagreement_warned:
            _layover_disagreement_warned = True
            print(
                f"⚠️  escale : {derived} min dérivée des heures contre "
                f"{from_dom} min annoncées par le DOM — la dérivée est "
                f"retenue (avertissement unique par process)."
            )
    return derived
```

- [ ] **Step 10: Run the suite**

Run: `uv run pytest -q`
Expected: PASS — **10 tests de plus** que l'état d'arrivée de la tâche 3

- [ ] **Step 11: Commit**

```bash
git add utils.py fast_flights_patch.py tests/test_layover_extraction.py
git commit -m "feat(escales): durée dérivée des heures, recoupée par le DOM"
```

---

## Task 5: Sérialiser les faits, et les faire traverser le cache

**Files:**
- Modify: `scrapers/booking_panel.py` (après `format_segment_refs`)
- Modify: `models.py` (champ `segments_facts` + relecture CSV)
- Modify: `fast_flights_patch.py` (`extract_segments_from_html`, `patch_fast_flights_segments`)
- Modify: `cache.py`
- Test: `tests/test_booking_parsers.py`, `tests/test_booking_wiring.py`

**Interfaces:**
- Consumes: `SegmentFacts`, `ChainIndex`, `parse_segment_index` (tâches 2-3).
- Produces:
  - `format_segment_facts(facts_by_identity: dict[str, SegmentFacts]) -> str` — JSON
  - `parse_segment_facts_field(raw: str) -> dict[str, SegmentFacts]`
  - `identity_key(ref: SegmentRef) -> str` — `« CDG-BOG-AV-55-20270428 »`, le même texte que `format_segment_refs` produit par segment
  - `FlightOffer.segments_facts: str = ""`

Pourquoi le cache entre dans cette tâche : le second run live mesuré était à **3 cache / 0 réseau**. Si les faits ne traversent pas le cache, la frise est vide sur la majorité des scans — ce qui ferait croire à un défaut d'extraction alors que l'extraction a réussi la première fois.

- [ ] **Step 1: Write the failing round-trip test**

```python
def test_segment_facts_survive_a_round_trip_through_the_field():
    """JSON, et pas le format « - » : un nom d'appareil contient des espaces
    et un numéro, et le format à trois niveaux joint ses valeurs par « - ».
    L'échappement nécessaire tomberait sur le chemin de l'épinglage."""
    from scrapers.booking_panel import (
        SegmentFacts, SegmentRef, format_segment_facts,
        identity_key, parse_segment_facts_field,
    )

    ref = SegmentRef(from_iata="CDG", to_iata="BCN", carrier="VY",
                     number="8061", date="2027-04-28")
    facts = SegmentFacts(
        dep_time=(10, 10), arr_time=(12, 5), dep_date="2027-04-28",
        arr_date="2027-04-28", duration_min=115, aircraft=None,
        operating=SegmentRef(from_iata="CDG", to_iata="BCN", carrier="LL",
                             number="5161", date="2027-04-28"),
        carrier_name="Vueling", from_airport="Paris-CDG",
        to_airport="Barcelona-El Prat", legroom="29 in", co2_grams=82958,
    )
    assert identity_key(ref) == "CDG-BCN-VY-8061-20270428"
    raw = format_segment_facts({identity_key(ref): facts})
    assert parse_segment_facts_field(raw) == {"CDG-BCN-VY-8061-20270428": facts}


def test_an_empty_facts_field_reads_as_no_facts():
    """Un CSV antérieur à ce plan n'a pas la colonne ; une offre non
    enrichie l'a vide. Les deux valent « aucun fait », pas une erreur."""
    from scrapers.booking_panel import parse_segment_facts_field

    assert parse_segment_facts_field("") == {}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_booking_parsers.py -q -k segment_facts_survive`
Expected: FAIL avec `ImportError: cannot import name 'format_segment_facts'`

- [ ] **Step 3: Implement the serialisation**

Dans `scrapers/booking_panel.py`, après `format_segment_refs` :

```python
def identity_key(ref: SegmentRef) -> str:
    """Texte d'identité d'un segment, celui-là même que `format_segment_refs`
    écrit pour chaque segment. Sert de clé aux faits, pour que la relecture
    les retrouve sans dépendre de l'ordre."""
    return (
        f"{ref.from_iata}-{ref.to_iata}-{ref.carrier}-{ref.number}"
        f"-{ref.date.replace('-', '')}"
    )


def format_segment_facts(facts_by_identity: dict[str, SegmentFacts]) -> str:
    """Sérialise les faits en JSON, indexés par identité.

    JSON et non le format « - » du champ `segments` : un appareil
    (« Boeing 737MAX 8 ») porte des espaces et des chiffres, et le format à
    trois niveaux joint ses valeurs par « - ». L'échappement qu'il faudrait
    inventer tomberait sur le chemin de l'épinglage, qui porte le prix
    réservable.
    """
    if not facts_by_identity:
        return ""

    def one(f: SegmentFacts) -> dict:
        return {
            "dep_time": list(f.dep_time) if f.dep_time else None,
            "arr_time": list(f.arr_time) if f.arr_time else None,
            "dep_date": f.dep_date,
            "arr_date": f.arr_date,
            "duration_min": f.duration_min,
            "aircraft": f.aircraft,
            "operating": identity_key(f.operating) if f.operating else None,
            "carrier_name": f.carrier_name,
            "from_airport": f.from_airport,
            "to_airport": f.to_airport,
            "legroom": f.legroom,
            "co2_grams": f.co2_grams,
            "layover_after_min": f.layover_after_min,
        }

    return json.dumps(
        {k: one(v) for k, v in facts_by_identity.items()},
        ensure_ascii=False, separators=(",", ":"),
    )


def _ref_from_identity_key(key: str) -> SegmentRef | None:
    """Inverse d'`identity_key`. None sur une forme inattendue."""
    parts = key.split("-")
    if len(parts) != 5 or len(parts[4]) != 8:
        return None
    frm, to, carrier, number, ymd = parts
    return SegmentRef(
        from_iata=frm, to_iata=to, carrier=carrier, number=number,
        date=f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}",
    )


def parse_segment_facts_field(raw: str) -> dict[str, SegmentFacts]:
    """Inverse de `format_segment_facts`.

    Une entrée illisible est ignorée, jamais fatale : les faits sont
    décoratifs, et une colonne abîmée ne doit pas empêcher de relire une
    offre dont l'identité, elle, est intacte.
    """
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    if not isinstance(payload, dict):
        return {}

    out: dict[str, SegmentFacts] = {}
    for key, d in payload.items():
        if not isinstance(d, dict):
            continue
        dep, arr = d.get("dep_time"), d.get("arr_time")
        op = d.get("operating")
        out[key] = SegmentFacts(
            dep_time=tuple(dep) if isinstance(dep, list) and len(dep) == 2 else None,
            arr_time=tuple(arr) if isinstance(arr, list) and len(arr) == 2 else None,
            dep_date=d.get("dep_date"),
            arr_date=d.get("arr_date"),
            duration_min=d.get("duration_min"),
            aircraft=d.get("aircraft"),
            operating=_ref_from_identity_key(op) if isinstance(op, str) else None,
            carrier_name=d.get("carrier_name"),
            from_airport=d.get("from_airport"),
            to_airport=d.get("to_airport"),
            legroom=d.get("legroom"),
            co2_grams=d.get("co2_grams"),
            layover_after_min=d.get("layover_after_min"),
        )
    return out
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_booking_parsers.py -q -k segment_facts_survive`
Expected: PASS, 2 tests

- [ ] **Step 5: Attach the facts to the `Flight` objects**

Dans `fast_flights_patch.py`, `extract_segments_from_html` rend aujourd'hui une liste de tuples d'identités. Ajouter une fonction sœur qui rend les faits par ligne, en réutilisant l'index déjà construit :

```python
def extract_segment_facts_from_html(html: str) -> list[dict]:
    """Faits d'affichage par vol, dans le même ordre que
    `extract_segments_from_html`.

    Réplique volontairement son itération (sections IWWDBc/YdtKid, ul.Rk10dc
    li, troncature de la dernière ligne hors première section) : toute
    divergence d'ordre attribuerait les faits d'un itinéraire à un autre, ce
    qui est exactement la classe d'erreur que ce projet existe à éviter.
    """
    from selectolax.lexbor import LexborHTMLParser

    from scrapers.booking_panel import (
        chain_key, identity_key, parse_segment_index, parse_segment_refs,
    )
    from utils import extract_layover_codes

    index = parse_segment_index(html)
    parser = LexborHTMLParser(html)
    out: list[dict] = []
    for i, section in enumerate(
        parser.css('div[jsname="IWWDBc"], div[jsname="YdtKid"]')
    ):
        items = section.css("ul.Rk10dc li")
        if i != 0:
            items = items[:-1]
        for item in items:
            first_segments = parse_segment_refs(item.html or "")
            if not first_segments:
                out.append({})
                continue
            cell = item.css_first(".BbR8Ec")
            key = chain_key(
                first_segments[0],
                extract_layover_codes(cell.text() if cell else ""),
            )
            refs = index.refs.get(key)
            facts = index.facts.get(key)
            if refs is None or facts is None:
                out.append({})
                continue
            facts = _with_layovers(facts, item.html or "")
            out.append({identity_key(r): f for r, f in zip(refs, facts)})
    return out


def _with_layovers(facts: tuple, row_html: str) -> tuple:
    """Pose `layover_after_min` sur chaque segment sauf le dernier.

    C'est ICI que le recoupement de la spec §4.4 a lieu, et nulle part
    ailleurs : c'est le seul endroit qui tient à la fois les faits — donc les
    heures, donc la dérivée — et le HTML de la ligne, donc le texte du DOM.
    Les deux fonctions de la tâche 4 seraient du code mort sans cet appel.
    """
    from dataclasses import replace as dc_replace

    from utils import derive_layover_minutes

    if not facts:
        return ()
    dom = extract_dom_layover_minutes(row_html)
    out = []
    for i, f in enumerate(facts[:-1]):
        out.append(dc_replace(
            f,
            layover_after_min=reconcile_layover_minutes(
                derived=derive_layover_minutes(f, facts[i + 1]),
                from_dom=dom[i] if i < len(dom) else None,
            ),
        ))
    return tuple(out) + (facts[-1],)
```

Puis, dans `patch_fast_flights_segments`, poser `flight.segment_facts` avec la **même discipline de décompte** que `flight.segments`. Déclarer d'abord les deux drapeaux à côté de `_segment_exception_warned` / `_segment_mismatch_warned` :

```python
_facts_exception_warned = False
_facts_mismatch_warned = False
```

Puis, dans `parse_response_patched`, ajouter aux `global` existants
`_facts_exception_warned, _facts_mismatch_warned`, et insérer juste avant la
boucle `for flight, segs in zip(...)` :

```python
        try:
            facts = extract_segment_facts_from_html(r.text)
        except Exception as e:
            facts = [{} for _ in result.flights]
            if not _facts_exception_warned:
                _facts_exception_warned = True
                print(
                    f"⚠️  extract_segment_facts_from_html a levé "
                    f"({type(e).__name__}: {e}) : faits non capturés pour "
                    f"cette réponse. Les SEGMENTS, eux, restent intacts — "
                    f"l'épinglage et le prix réservable ne sont pas affectés "
                    f"(avertissement unique par process)."
                )
        else:
            if len(facts) != len(result.flights):
                if not _facts_mismatch_warned:
                    _facts_mismatch_warned = True
                    print(
                        f"⚠️  Décompte de faits ({len(facts)}) ≠ nombre de "
                        f"vols ({len(result.flights)}) : faits vides pour tous "
                        f"les vols de cette réponse. Attacher des faits "
                        f"décalés attribuerait l'appareil d'un itinéraire à un "
                        f"autre (avertissement unique par process)."
                    )
                facts = [{} for _ in result.flights]
```

et remplacer la boucle finale par :

```python
        for flight, segs, segment_facts in zip(
            result.flights, segments, facts
        ):
            object.__setattr__(flight, "segments", segs)
            object.__setattr__(flight, "segment_facts", segment_facts)
```

- [ ] **Step 5b: Write the failing test for the wired cross-check** *(Ruling F1)*

```python
# tests/test_layover_extraction.py
from tests.test_booking_parsers import _chain_blob_html, _chain_segment


def test_the_layovers_are_wired_onto_the_facts():
    """Le recoupement de la spec §4.4 doit AVOIR LIEU, pas seulement
    exister. Sans cet appel, `derive_layover_minutes` et
    `reconcile_layover_minutes` sont deux fonctions testées et jamais
    appelées — le garde-fou serait décoratif.

    13:05 → 17:45 fait 280 min, et le DOM annonce la même chose : accord,
    donc silence. Le dernier segment n'a pas d'escale après lui."""
    from fast_flights_patch import extract_segment_facts_from_html

    chain = [
        _chain_segment("CDG", "BOG", "AV", "55", "20270428",
                       dep_time=(8, 55), arr_time=(13, 5)),
        _chain_segment("BOG", "LIM", "AV", "51", "20270428",
                       dep_time=(17, 45), arr_time=(20, 50), duration=185),
    ]
    html = (
        '<div jsname="IWWDBc"><ul class="Rk10dc"><li>'
        '<div class="BbR8Ec">1 stop4 hr 40 min layover BOG</div>'
        '<a data-travelimpactmodelwebsiteurl="'
        'https://www.travelimpactmodel.org/lookup/flight?itinerary='
        'CDG-BOG-AV-55-20270428">x</a>'
        '</li></ul></div>'
        + _chain_blob_html([chain])
    )
    (per_flight,) = extract_segment_facts_from_html(html)
    assert per_flight["CDG-BOG-AV-55-20270428"].layover_after_min == 280
    assert per_flight["BOG-LIM-AV-51-20270428"].layover_after_min is None
```

Les helpers `_chain_segment` et `_chain_blob_html` vivent dans
`tests/test_booking_parsers.py`. Les importer directement comme ci-dessus
suffit ; **ne pas** les déplacer vers un `conftest.py`, ce n'est pas le
travail de cette tâche. Le signaler dans le rapport comme dette mineure.

Run: `uv run pytest tests/test_layover_extraction.py -q -k wired`
Expected: FAIL — `layover_after_min` vaut None partout avant le câblage.

- [ ] **Step 5c: Populate `segments_facts` on the offers** *(Ruling F3)*

Sans cette étape, le champ, les sérialiseurs et le cache existent et la
colonne reste **vide à tout jamais** : la tâche passerait sa revue en ne
livrant rien. Deux sites construisent une offre.

Dans `scrapers/fast_flights_scraper.py`, à côté du calcul de
`segments_field` (ligne ~231) :

```python
    from scrapers.booking_panel import format_segment_facts

    # Même `getattr` défensif que pour `segments` juste au-dessus, et pour la
    # même raison : un objet servi par un cache antérieur à ce plan n'a pas
    # l'attribut. Dictionnaire vide = aucun fait, ce qui est exact.
    facts_field = format_segment_facts(getattr(f, "segment_facts", {}) or {})
```

puis `segments_facts=facts_field,` dans le `FlightOffer(...)` rendu.

Dans `scrapers/self_transfer_builder.py`, à côté de `segments_field`
(ligne ~277), fusionner les faits des quatre tronçons — leurs identités sont
distinctes, donc la fusion ne perd rien :

```python
        from scrapers.booking_panel import format_segment_facts

        merged_facts = {}
        for leg in (leg1, leg2, leg3, leg4):
            merged_facts.update(getattr(leg, "segment_facts", {}) or {})
        facts_field = format_segment_facts(merged_facts)
```

puis `segments_facts=facts_field,` dans le `FlightOffer(...)` rendu.

- [ ] **Step 6: Carry the facts through the cache**

Dans `cache.py`, importer les deux fonctions depuis `scrapers.booking_panel` à côté de l'import existant de `parse_segment_refs_field`, puis ajouter la clé dans `_flight_obj_to_dict` :

```python
        # Les faits traversent le cache : MESURÉ, un run complet peut être à
        # 3 cache / 0 réseau. Sans cette clé, la frise serait vide sur la
        # majorité des scans, et ce vide ressemblerait à un défaut
        # d'extraction alors que l'extraction avait réussi la première fois.
        "segment_facts": format_segment_facts(
            getattr(f, "segment_facts", {}) or {}
        ),
```

et la relire dans `CachedFlightObj.__init__`, à côté de `self.segments` :

```python
        self.segment_facts = parse_segment_facts_field(
            data.get("segment_facts", "")
        )
```

Le `.get(..., "")` couvre les entrées de cache écrites avant ce plan : elles
rendent `{}`, donc aucun fait, ce qui est exact — elles n'en portaient pas.

- [ ] **Step 7: Write the failing test for an older CSV** *(Review Focus 2)*

```python
# tests/test_booking_wiring.py
def test_an_older_csv_without_the_facts_column_still_loads(tmp_path):
    """L'utilisateur a des CSV écrits avant ce plan, et `main_from_csv` les
    relit. Une colonne absente doit valoir « aucun fait », pas KeyError —
    sinon ce plan casse des données existantes pour un champ décoratif."""
    import csv

    from models import FlightOffer, load_flights_from_csv, save_flights_to_csv

    path = tmp_path / "ancien.csv"
    offer = FlightOffer(
        source="GF", depart_date="2027-04-28", depart_jour="mer",
        retour_date="2027-05-21", retour_jour="ven", nuits=23,
        from_airport="CDG", to_airport="LIM", prix_billet=898.0,
        transport_cost=155, arrival_transport_cost=0, prix_total=1053.0,
        prix_str="898 €", compagnies="Avianca", escale="BOG", duree_min=1130,
        duree_fmt="18h50", nb_escales=1,
    )
    save_flights_to_csv([offer], str(path))

    # On retire la colonne, comme le ferait un CSV antérieur
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    for row in rows:
        row.pop("segments_facts", None)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    (reloaded,) = load_flights_from_csv(str(path))
    assert reloaded.segments_facts == ""
```

- [ ] **Step 8: Add the field and its defensive reload**

Dans `models.py`, après `segments: str = ""` :

```python
    # Faits d'affichage, en JSON et indexés par identité de segment — pas
    # dans `segments`, dont le format joint ses valeurs par « - » et porte
    # l'épinglage (cf. spec §3.3).
    segments_facts: str = ""
```

Et dans `load_flights_from_csv`, à côté des autres `.get` :

```python
            row["segments_facts"] = row.get("segments_facts", "")
```

- [ ] **Step 9: Write the failing test for desynchronised facts** *(Review Focus 5)*

```python
def test_facts_without_a_matching_identity_are_ignored():
    """Une clé de faits sans identité correspondante — un CSV édité à la
    main, un format Google qui bouge — doit être ignorée, jamais fatale.
    Et l'inverse : une identité sans faits reste épinglable, puisque c'est
    l'identité qui porte le prix."""
    from scrapers.booking_panel import (
        SegmentRef, identity_key, parse_segment_facts_field,
    )

    orphan = parse_segment_facts_field(
        '{"XXX-YYY-ZZ-1-20270428":{"aircraft":"Boeing 787"}}'
    )
    assert "XXX-YYY-ZZ-1-20270428" in orphan      # lue, pas rejetée

    ref = SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                     number="500", date="2027-04-28")
    assert orphan.get(identity_key(ref)) is None  # rien d'inventé


def test_a_corrupt_facts_field_reads_as_no_facts():
    from scrapers.booking_panel import parse_segment_facts_field

    assert parse_segment_facts_field("{pas du json") == {}
    assert parse_segment_facts_field("[1,2,3]") == {}
```

- [ ] **Step 10: Run the whole suite**

Run: `uv run pytest -q`
Expected: PASS — **5 tests de plus** que l'état d'arrivée de la tâche 4

- [ ] **Step 11: Commit**

```bash
git add scrapers/booking_panel.py models.py fast_flights_patch.py cache.py tests/test_booking_parsers.py tests/test_booking_wiring.py
git commit -m "feat(segments): faits sérialisés en JSON, et portés par le cache"
```

---

## Task 6: Le retour épinglé, et un lien par offre

**Files:**
- Modify: `scrapers/booking_panel.py` (`offer_booking_url`)
- Modify: `scrapers/booking_enrichment.py` (`tickets_for_offer`, `enrich_offer_async`)
- Modify: `models.py` (`segments_retour`)
- Test: `tests/test_booking_wiring.py`, `tests/test_booking_enrichment.py`

**Interfaces:**
- Consumes: `build_tfs`, `booking_url`, `search_url`, `is_pinnable`, `parse_segment_refs_field` (existants).
- Produces:
  - `FlightOffer.segments_retour: str = ""`
  - `offer_booking_urls(offer: FlightOffer, *, locale: str) -> tuple[str, ...]` — un lien par billet
  - `offer_booking_url(offer: FlightOffer, *, locale: str) -> str` — le premier, ou `""`

Contexte : `resolve_return_segments_async` découvre les segments du retour pendant l'enrichissement puis les jette — le champ `segments` d'un aller-retour ne porte que l'aller. Et `tickets_for_offer` construit alors un `bare_return` sans segments (`scrapers/booking_enrichment.py:103-107`). Conséquence : le lien reconstructible mène à la page de résultats, pas à la réservation.

- [ ] **Step 1: Write the failing test for the pinned return**

```python
def test_a_pinned_return_reaches_the_booking_page():
    """Aller ET retour épinglés : le lien doit mener à la RÉSERVATION, pas à
    une page de résultats où l'utilisateur doit rechoisir son retour."""
    from models import FlightOffer
    from scrapers.booking_panel import offer_booking_url

    offer = FlightOffer(
        source="GF", depart_date="2027-04-28", depart_jour="mer",
        retour_date="2027-05-21", retour_jour="ven", nuits=23,
        from_airport="CDG", to_airport="LIM", prix_billet=898.0,
        transport_cost=155, arrival_transport_cost=0, prix_total=1053.0,
        prix_str="898 €", compagnies="Avianca", escale="BOG", duree_min=1130,
        duree_fmt="18h50", nb_escales=1,
        segments="CDG-BOG-AV-55-20270428+BOG-LIM-AV-51-20270428",
        segments_retour="LIM-BOG-AV-52-20270521+BOG-CDG-AV-54-20270521",
    )
    url = offer_booking_url(offer, locale="en-US")
    assert "/travel/flights/booking" in url


def test_an_outbound_only_offer_reaches_the_results_page():
    """Sans retour épinglé, on ne PEUT pas pointer la réservation : le lien
    mène aux résultats avec l'aller épinglé, ce qui est exactement l'état de
    connaissance qu'on a. Mentir sur la destination du bouton serait pire
    que de l'annoncer pour ce qu'il est."""
    from models import FlightOffer
    from scrapers.booking_panel import offer_booking_url

    offer = FlightOffer(
        source="GF", depart_date="2027-04-28", depart_jour="mer",
        retour_date="2027-05-21", retour_jour="ven", nuits=23,
        from_airport="CDG", to_airport="LIM", prix_billet=898.0,
        transport_cost=155, arrival_transport_cost=0, prix_total=1053.0,
        prix_str="898 €", compagnies="Avianca", escale="BOG", duree_min=1130,
        duree_fmt="18h50", nb_escales=1,
        segments="CDG-BOG-AV-55-20270428+BOG-LIM-AV-51-20270428",
    )
    url = offer_booking_url(offer, locale="en-US")
    assert "/travel/flights/search" in url
    assert "/booking" not in url
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_booking_wiring.py -q -k booking_page`
Expected: FAIL avec `TypeError: FlightOffer.__init__() got an unexpected keyword argument 'segments_retour'`

- [ ] **Step 3: Add the field**

Dans `models.py`, après `segments_facts` :

```python
    # Les segments du RETOUR, découverts par `resolve_return_segments_async`
    # pendant l'enrichissement. Sans ce champ ils étaient jetés, et le lien
    # reconstructible ne pouvait mener qu'à la page de résultats.
    segments_retour: str = ""
```

Et dans `load_flights_from_csv` : `row["segments_retour"] = row.get("segments_retour", "")`.

- [ ] **Step 4: Implement the link builder**

Dans `scrapers/booking_panel.py`, après `search_url` :

```python
def offer_booking_url(offer, *, locale: str) -> str:
    """Lien Google Flights d'une offre. `""` si rien n'est épinglable.

    Trois cas, et la différence est visible par l'utilisateur :
      - aller ET retour épinglés  → page de RÉSERVATION, vendeurs listés
      - aller seul épinglé        → page de RÉSULTATS, retours à choisir
      - rien d'épinglable         → `""`, pas de bouton

    Une offre self-transfer demande un lien PAR BILLET : un seul lien ne
    peut pas décrire quatre réservations distinctes. `offer_booking_urls`
    ci-dessous les rend tous ; cette fonction rend le premier, pour les
    appelants qui n'en veulent qu'un.
    """
    urls = offer_booking_urls(offer, locale=locale)
    return urls[0] if urls else ""


def offer_booking_urls(offer, *, locale: str) -> tuple[str, ...]:
    """Un lien par billet. Vide si rien n'est épinglable."""
    out_tickets = parse_segment_refs_field(offer.segments)
    if not out_tickets:
        return ()

    def leg_of(segments: tuple[SegmentRef, ...]) -> TfsLeg:
        return TfsLeg(
            date=segments[0].date, from_iata=segments[0].from_iata,
            to_iata=segments[-1].to_iata, segments=segments,
        )

    if offer.self_transfer:
        urls = []
        for legs in out_tickets:
            leg = leg_of(legs[0])
            if not is_pinnable(leg):
                return ()
            urls.append(booking_url(build_tfs([leg], trip="one-way"),
                                    locale=locale))
        return tuple(urls)

    outbound = leg_of(out_tickets[0][0])
    if not is_pinnable(outbound):
        return ()

    ret_tickets = parse_segment_refs_field(offer.segments_retour)
    if ret_tickets:
        inbound = leg_of(ret_tickets[0][0])
        if is_pinnable(inbound):
            return (booking_url(
                build_tfs([outbound, inbound], trip="round-trip"),
                locale=locale,
            ),)

    # Retour inconnu : on épingle l'aller et on laisse Google proposer les
    # retours. C'est l'état de connaissance réel, et le dire est plus utile
    # qu'un lien de réservation qui ne résoudrait rien.
    bare_return = TfsLeg(
        date=offer.retour_date, from_iata=offer.to_airport,
        to_iata=offer.from_airport,
    )
    return (search_url(
        build_tfs([outbound, bare_return], trip="round-trip"), locale=locale,
    ),)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_booking_wiring.py -q -k booking_page`
Expected: PASS, 2 tests

- [ ] **Step 6: Write the failing test for the self-transfer case**

```python
def test_a_self_transfer_offer_gets_one_link_per_ticket():
    """Quatre billets, quatre réservations : la maquette le dit déjà
    (« répétez pour chaque billet »). Un lien unique prétendrait qu'un seul
    achat suffit."""
    from models import FlightOffer
    from scrapers.booking_panel import offer_booking_urls

    offer = FlightOffer(
        source="ST", depart_date="2027-04-28", depart_jour="mer",
        retour_date="2027-05-21", retour_jour="ven", nuits=23,
        from_airport="CDG", to_airport="LIM", prix_billet=740.0,
        transport_cost=155, arrival_transport_cost=0, prix_total=895.0,
        prix_str="740 €", compagnies="Vueling + Plus Ultra", escale="MAD",
        duree_min=1400, duree_fmt="23h20", nb_escales=1, self_transfer=True,
        segments=(
            "CDG-MAD-VY-8001-20270428 | MAD-LIM-PU-301-20270428 | "
            "LIM-MAD-PU-302-20270521 | MAD-CDG-VY-8004-20270521"
        ),
    )
    urls = offer_booking_urls(offer, locale="en-US")
    assert len(urls) == 4
    assert all("/travel/flights/booking" in u for u in urls)
```

- [ ] **Step 7: Write the failing test for an unpinnable offer** *(Review Focus 3)*

```python
def test_an_unpinnable_offer_gets_no_link_at_all():
    """`segments` vide : construire un tfs sans segment produirait un lien
    vers une recherche vide — un bouton qui mène nulle part en prétendant le
    contraire. `""` est la réponse honnête, et l'interface n'affiche alors
    aucun bouton."""
    from models import FlightOffer
    from scrapers.booking_panel import offer_booking_url, offer_booking_urls

    offer = FlightOffer(
        source="GF", depart_date="2027-04-28", depart_jour="mer",
        retour_date="2027-05-21", retour_jour="ven", nuits=23,
        from_airport="CDG", to_airport="LIM", prix_billet=898.0,
        transport_cost=155, arrival_transport_cost=0, prix_total=1053.0,
        prix_str="898 €", compagnies="Avianca", escale="BOG", duree_min=1130,
        duree_fmt="18h50", nb_escales=1,
    )
    assert offer_booking_urls(offer, locale="en-US") == ()
    assert offer_booking_url(offer, locale="en-US") == ""


def test_a_partially_known_connection_gets_no_link():
    """Un tronçon CDG→LIM dont on n'a que `CDG-AMS` ne couvre pas le
    voyage : `is_pinnable` le refuse, donc pas de lien. C'est la même garde
    qui empêche d'enrichir au prix d'un autre itinéraire."""
    from models import FlightOffer
    from scrapers.booking_panel import offer_booking_urls

    offer = FlightOffer(
        source="GF", depart_date="2027-04-28", depart_jour="mer",
        retour_date="2027-05-21", retour_jour="ven", nuits=23,
        from_airport="CDG", to_airport="LIM", prix_billet=898.0,
        transport_cost=155, arrival_transport_cost=0, prix_total=1053.0,
        prix_str="898 €", compagnies="KLM", escale="AMS", duree_min=1130,
        duree_fmt="18h50", nb_escales=1,
        segments="CDG-AMS-AF-1340-20270428",
    )
    assert offer_booking_urls(offer, locale="en-US") == ()
```

- [ ] **Step 8: Persist the resolved return, and use it**

Dans `scrapers/booking_enrichment.py`, `enrich_offer_async` résout déjà le retour et l'assigne à une variable **locale** (`legs = legs[:-1] + (replace(legs[-1], segments=segments),)`, juste après la garde `is_pinnable`). Il suffit de le capturer.

Déclarer l'accumulateur avant la boucle `for ticket in tickets:` :

```python
    panels, warnings = [], []
    # Le retour résolu était jeté avec la variable locale `legs`. Le garder est
    # ce qui sépare un lien vers la RÉSERVATION d'un lien vers une page de
    # résultats — et il ne coûte rien de plus : le fetch a déjà eu lieu.
    resolved_return = ""
```

puis, immédiatement après la ligne `legs = legs[:-1] + (replace(legs[-1], segments=segments),)` :

```python
            resolved_return = format_segment_refs([[legs[-1]]])
```

et enfin, dans la dernière ligne de la fonction, remplacer

```python
    enriched = apply_panels(offer, panels, requirement)
```

par

```python
    enriched = apply_panels(
        replace(offer, segments_retour=resolved_return or offer.segments_retour),
        panels, requirement,
    )
```

Le `or offer.segments_retour` conserve un retour déjà connu d'un run antérieur relu depuis le CSV, au lieu de l'effacer parce que ce run-ci n'a pas eu à le résoudre.

Puis, dans `tickets_for_offer`, remplacer le `bare_return` par le retour épinglé **quand il est connu** :

```python
    outbound = leg_of(per_ticket[0][0])
    ret_tickets = parse_segment_refs_field(offer.segments_retour)
    inbound = (
        leg_of(ret_tickets[0][0]) if ret_tickets
        # Retour encore inconnu : non épinglé, et c'est l'étape d'épinglage
        # qui le découvrira. Le laisser nu est correct ; l'inventer ne le
        # serait pas.
        else TfsLeg(date=offer.retour_date, from_iata=offer.to_airport,
                    to_iata=offer.from_airport)
    )
    return (Ticket(legs=(outbound, inbound), trip="round-trip", directions=2),)
```

- [ ] **Step 9: Populate `booking_url` where the offer is finalised**

Dans `apply_panels`, le `replace(...)` du chemin nominal reçoit le lien. La locale se lit par attribut à l'appel, comme `compute_baggage_penalty` lit ses coûts :

```python
    import config

    # `offer` porte déjà `segments_retour` à ce stade : l'appelant le lui a
    # posé juste avant (étape 8). Calculer le lien ICI plutôt que dans
    # l'appelant garantit qu'il décrit l'offre telle qu'elle sera rendue.
    link = offer_booking_url(offer, locale=config.BOOKING_PANEL_LOCALE)
```

et ajouter `booking_url=link` aux arguments du `replace(...)` final.

La branche `if not panels:` ne reçoit **pas** de lien : une offre non enrichie n'a pas forcément de retour épinglé, et `offer_booking_urls` rendrait alors un lien vers la page de résultats. C'est défendable, mais ça mélangerait deux décisions dans une tâche — l'enrichissement et le lien de repli. Laisser `booking_url` inchangé dans cette branche, et le noter dans le registre de suivi.

- [ ] **Step 10: Run the whole suite**

Run: `uv run pytest -q`
Expected: PASS — **5 tests de plus** que l'état d'arrivée de la tâche 5

- [ ] **Step 11: Commit**

```bash
git add scrapers/booking_panel.py scrapers/booking_enrichment.py models.py tests/test_booking_wiring.py tests/test_booking_enrichment.py
git commit -m "feat(offre): retour épinglé persisté, et un lien de réservation par billet"
```

---

## Task 7: `enrichment_stage` — la raison, portée par l'offre

**Files:**
- Modify: `models.py`
- Modify: `scrapers/booking_enrichment.py` (`enrich_offer_async`, `apply_panels`)
- Test: `tests/test_booking_enrichment.py`

**Interfaces:**
- Consumes: `PanelResult.stage` (existant), `apply_panels` (existant).
- Produces: `FlightOffer.enrichment_stage: str = ""`

Contexte : la maquette dit « les prix d'agence ne sont pas encore lus pour **ce type de vol** ». Faux depuis le 2026-10-09 — les correspondances sont enrichies. Le cas résiduel n'est plus un type de vol mais **cette offre-là** : sa chaîne n'était pas dans le blob, ou le panneau a échoué. Les treize étiquettes existent déjà (`panel:no-vendors`, `return-segments:mismatch`, `pin:exception:…`) mais ne sortent pas de l'enrichissement.

- [ ] **Step 1: Write the failing tests**

Le fichier `tests/test_booking_enrichment.py` porte déjà un fabricant d'offre
`offer(**overrides)` (ligne 32) et une constante `PANEL`. Les réutiliser tels
quels — ils acceptent déjà les surcharges par mot-clé, donc aucun helper à
modifier.

```python
def test_an_enriched_offer_says_so():
    """« ok » est une valeur, pas une absence : l'interface doit pouvoir
    distinguer « lu avec succès » de « pas encore tenté »."""
    enriched = apply_panels(
        offer(segments="MAD-LIM-PU-301-20270428"), [PANEL],
        requirement="checked",
    )
    assert enriched.enrichment_stage == "ok"


def test_an_offer_without_panels_carries_the_reason_not_a_blank():
    """Sans panneau, l'offre garde son prix affiché — et DIT pourquoi.
    Laisser le champ vide obligerait l'interface à inventer une explication,
    et c'est exactement ce qu'elle a fait de travers : « ce type de vol »
    au lieu de « cette offre-là »."""
    enriched = apply_panels(
        offer(), [], requirement="checked", stage="panel:no-vendors",
    )
    assert enriched.enrichment_stage == "panel:no-vendors"
    assert enriched.prix_reservable == enriched.prix_billet


def test_an_untried_offer_keeps_an_empty_stage():
    """Vide signifie « enrichissement jamais tenté », par exemple une offre
    coupée au top-N. C'est distinct d'un échec nommé, et l'interface doit
    pouvoir ne rien dire plutôt que d'annoncer une raison inventée."""
    assert offer().enrichment_stage == ""


def test_the_stage_survives_a_csv_round_trip(tmp_path):
    """L'interface web lira ce champ depuis la base ; aujourd'hui le CSV en
    est le seul porteur, et un champ qui ne survit pas à l'écriture ne sert
    à rien."""
    from models import load_flights_from_csv, save_flights_to_csv

    path = tmp_path / "ranking.csv"
    save_flights_to_csv(
        [offer(enrichment_stage="return-segments:mismatch")], str(path)
    )
    (reloaded,) = load_flights_from_csv(str(path))
    assert reloaded.enrichment_stage == "return-segments:mismatch"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_booking_enrichment.py -q -k enrichment_stage`
Expected: FAIL avec `AttributeError: 'FlightOffer' object has no attribute 'enrichment_stage'`

- [ ] **Step 3: Add the field**

Dans `models.py`, après `segments_retour` :

```python
    # Pourquoi cette offre est, ou n'est pas, enrichie. « ok », ou l'une des
    # étiquettes d'échec de l'enrichissement (`panel:no-vendors`,
    # `return-segments:mismatch`, `pin:exception:…`). L'interface traduit ;
    # elle n'a pas à deviner. Vide = enrichissement jamais tenté.
    enrichment_stage: str = ""
```

Et dans `load_flights_from_csv` : `row["enrichment_stage"] = row.get("enrichment_stage", "")`.

- [ ] **Step 4: Thread the stage through `apply_panels`**

Ajouter un paramètre `stage: str = ""` à `apply_panels`, et le poser sur l'offre rendue dans les deux branches :

```python
    if not panels:
        return replace(
            offer, prix_reservable=offer.prix_billet,
            enrichment_stage=stage or offer.enrichment_stage,
        )
```

et `enrichment_stage="ok"` dans le `replace(...)` du chemin nominal.

- [ ] **Step 5: Pass the real stage from the caller**

`enrich_offer_async` calcule déjà les étiquettes pour ses avertissements, mais elles meurent dans la liste `warnings`. Les faire voyager aussi.

Les trois sorties de la fonction reçoivent leur étiquette. Pour la sortie « non épinglable » (début de fonction) :

```python
    tickets = tickets_for_offer(offer)
    if not tickets:
        stage = (
            f"not-pinnable:{offer.from_airport}→{offer.to_airport}"
            f" {offer.depart_date}"
        )
        return (
            replace(offer, prix_reservable=offer.prix_billet,
                    enrichment_stage=stage),
            (stage,),
        )
```

Pour la sortie « tout-ou-rien » (`len(panels) != len(tickets)`), l'étiquette est
le `partial:` déjà construit — le capturer au lieu de l'empiler seulement :

```python
    if len(panels) != len(tickets):
        stage = (
            f"partial:{len(panels)}/{len(tickets)} billets lus — prix affiché "
            f"conservé pour {offer.from_airport}→{offer.to_airport} "
            f"{offer.depart_date}"
        )
        warnings.append(stage)
        return (
            replace(offer, prix_reservable=offer.prix_billet,
                    enrichment_stage=stage),
            tuple(warnings),
        )
```

Le chemin nominal n'a rien à passer : `apply_panels` pose `"ok"` lui-même
quand il reçoit des panneaux.

**Ne pas tenter de concaténer plusieurs étiquettes.** Une offre self-transfer
dont deux billets échouent pour des raisons différentes porte la raison
*agrégée* (`partial:2/4`), pas la liste des causes — celles-ci restent dans
`warnings`, qui est leur canal. Un champ unique qui porterait parfois une
raison et parfois trois obligerait l'interface à parser du texte libre.

- [ ] **Step 6: Run tests to verify they pass**

Run: `uv run pytest tests/test_booking_enrichment.py -q -k "stage or says_so or untried"`
Expected: PASS, 4 tests

- [ ] **Step 7: Run the whole suite**

Run: `uv run pytest -q`
Expected: PASS — **4 tests de plus** que l'état d'arrivée de la tâche 6

- [ ] **Step 8: Verify end to end on a real run**

```bash
find . -name __pycache__ -type d -not -path './.venv/*' -exec rm -rf {} +
uv run python main.py --google-only
```

Attendu dans `data/final_ranking.csv` : les colonnes `segments_facts`, `segments_retour` et `enrichment_stage` peuplées, et pour au moins une offre enrichie un `booking_url` contenant `/travel/flights/booking`.

Cette étape est la seule qui juge vraiment : sur ce projet, **chaque** défaut sérieux a été trouvé par un run réel et aucun par relecture. Avant de conclure quoi que ce soit du résultat, vider `__pycache__` — un cache périmé a déjà fait mesurer deux fois des valeurs contradictoires.

Si le run échoue sur un `Timeout 12000ms` au rendu : c'est `fast_flights_patch.GOTO_TIMEOUT_MS` / `WAIT_FOR_TIMEOUT_MS`, pas `config.CALENDAR_*_TIMEOUT_MS`. Le re-patch est idempotent — `patch_fast_flights_timeout(goto_timeout_ms=35000, wait_timeout_ms=35000)`.

- [ ] **Step 9: Commit**

```bash
git add models.py scrapers/booking_enrichment.py tests/test_booking_enrichment.py
git commit -m "feat(offre): enrichment_stage porte la raison, l'interface ne la devine plus"
```

---

## Ce que la spec demande et qu'aucune tâche n'implémente

La §7.2 de la spec — « `wBag: 60` devient deux valeurs » — n'a **pas** de tâche
ici, et c'est correct : les deux coûts existent déjà dans `config.py`
(`BAGGAGE_CABIN_COST_ONE_WAY = 20`, `BAGGAGE_CHECKED_COST_ONE_WAY = 35`), et
`compute_baggage_penalty` les lit déjà séparément. Le curseur unique est un
défaut de la **maquette**, pas du pipeline : la correction appartient au
sous-projet 4. Rien à faire côté Python, et un relecteur qui cherche la tâche
ne doit pas conclure à un oubli.

Même raison pour la §8 : `story` et le signe de `o.saving` sont explicitement
hors du pipeline. Les faits qui les composent (`self_transfer`, `escale`,
`prix_billet`, `prix_reservable`) existent déjà tous.

## Après les sept tâches

Mettre à jour `docs/architecture-pipeline.md` §10 (le modèle de données) et §14.4 : l'item 2 (« il n'y a pas de lien par vendeur ») reste vrai, mais l'item 3 (« `booking_url` n'est jamais peuplé ») et l'item 4 (« `baggage_detail` n'a pas de parseur inverse » — toujours vrai, mais `segments_facts` en a un, désormais) demandent une relecture. Et retirer du registre de suivi l'item différé « la provenance n'est pas tracée à travers `FlightOffer` », que la tâche 7 réalise.
