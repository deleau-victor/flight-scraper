# Panneau de réservation — Plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Classer les vols sur le prix réellement réservable chez les agences en ligne plutôt que sur le prix affiché par Google, en comparant à franchise bagage équivalente.

**Architecture:** Un `tfs` protobuf synthétisé rend la page de réservation adressable par URL : deux fetchs pour un aller-retour, un par tronçon pour un one-way, sans aucune interaction DOM. `scrapers/booking_panel.py` acquiert et analyse ; `scrapers/booking_enrichment.py` décide. L'enrichissement est une passe post-classement sur les finalistes, et seules les offres enrichies sont affichées.

**Tech Stack:** Python 3.14, `uv`, pytest (`asyncio_mode = "auto"`), Playwright + playwright-stealth, selectolax/lexbor, `fast-flights` v2 monkey-patché.

**Spec:** `docs/superpowers/specs/2026-10-08-booking-panel-design.md`

## Global Constraints

- Prose française, **identifiants et noms de tests en anglais**.
- Aucune bibliothèque de mock. Injection de transport : une fonction asynchrone qui fait du réseau reçoit son fetcher en paramètre, avec un défaut réel.
- **Aucune dégradation silencieuse.** Des causes distinctes doivent rester distinguables : chaque mode d'échec a son propre avertissement et son propre drapeau.
- Une donnée manquante ne se déguise jamais en donnée défavorable : franchise inconnue (`-1`) ⇒ pénalité nulle, et avertissement.
- Les parseurs sont purs et testés sur fixtures réelles. Aucun test ne touche le réseau.
- `prix_billet` conserve toujours le prix affiché par Google : l'écart doit rester auditable.
- Aucun test vide ni tautologique. Un test doit échouer si on retire le code qu'il prétend couvrir — le vérifier en mutant le code.
- `BOOKING_PANEL_LOCALE = "en-US"` est figée. Les parseurs ne gèrent **que** les libellés en-US.
- Concurrence : réutiliser `PARALLEL_WORKERS = 4` et le délai aléatoire `THROTTLE_MIN`/`THROTTLE_MAX`. Ne pas introduire de nouvelle constante de parallélisme.
- Python 3.14 : utiliser `X | None`, jamais `Optional[X]`.
- **Test de mutation : committer d'abord, muter ensuite.** Les étapes de
  vérification emploient `git checkout <fichier>` pour annuler la mutation —
  ce qui ne marche que sur un fichier déjà suivi par git. Quand la tâche
  **crée** le fichier à muter, faire le commit avant de muter, puis
  `git checkout` restaure proprement. Si une commande `sed` ne correspond pas
  au texte exact, faire l'édition équivalente à la main : c'est l'échec des
  tests qui est la preuve attendue, pas la commande.

---

## Structure des fichiers

### À créer

| Fichier | Responsabilité |
|---|---|
| `scrapers/booking_panel.py` | Encoder le `tfs`, analyser le panneau, le récupérer. **Aucune décision de classement.** |
| `scrapers/booking_enrichment.py` | Décider : coupe au top-N, orchestration, garde-fou, agrégation des avertissements. |
| `tests/test_booking_tfs.py` | Encodeur `tfs`, avec les chaînes exactes vérifiées en production. |
| `tests/test_booking_parsers.py` | `parse_segment_refs`, `parse_booking_options`, `parse_baggage`, sérialisation. |
| `tests/test_baggage_penalty.py` | `compute_baggage_penalty`, la fonction pure du besoin bagage. |
| `tests/test_booking_enrichment.py` | Coupe, garde-fou, application d'un panneau à une offre. |

La séparation acquisition / décision reprend celle de `wiki_network.py`
(acquisition) et `hub_discovery.py` (décision), déjà en place.

### À modifier

| Fichier | Changement |
|---|---|
| `fast_flights_patch.py` | 4ᵉ patch : `Flight.segments`, avec ses propres drapeaux d'avertissement. |
| `utils.py` | `compute_baggage_penalty`, et `calculate_score` reçoit `baggage_penalty: float = 0.0`. |
| `models.py` | 5 champs sur `FlightOffer` + conversions au rechargement CSV. |
| `cache.py` | Sérialiser `segments` sur les vols cachés, avec repli rétrocompatible. |
| `config.py` | 6 constantes nouvelles. |
| `reporting.py` | Colonnes « Réserv. », « Vendeur », « Bag. ». |
| `main.py` | Câbler la passe d'enrichissement. |
| `scrapers/self_transfer_builder.py` | Exposer les tronçons de l'offre pour permettre l'enrichissement par billet. |

### Fixtures déjà commitées

| Fichier | Couvre |
|---|---|
| `tests/fixtures/booking_panel_vendors.html` | 4 vendeurs en-US + bloc bagage ; ligne 0 = compagnie, **la plus chère** |
| `tests/fixtures/google_flights_segments.html` | 3 itinéraires : 1 direct complet, 2 à escale incomplets ; attribut répété 3× par ligne |
| `tests/fixtures/booking_return_options.html` | Liste de retours à aller épinglé |

---

## Task 1: Encodeur `tfs`

**Files:**
- Create: `scrapers/booking_panel.py`
- Test: `tests/test_booking_tfs.py`

**Interfaces:**
- Consumes: rien.
- Produces: `SegmentRef(from_iata, to_iata, carrier, number, date)`,
  `TfsLeg(date, from_iata, to_iata, segments=())`,
  `build_tfs(legs: Sequence[TfsLeg], *, trip: str) -> str`.
  `trip` vaut `"round-trip"` ou `"one-way"`.

**Contexte indispensable.** Google n'expose pas de schéma. Celui-ci a été
reconstitué en décodant une URL réelle, puis validé en réencodant la même URL
octet pour octet. Le piège : le champ 16 porte `-1` (« pas de prix maximum »)
encodé en varint **signé sur 64 bits**, soit 10 octets (`ff`×9 + `01`). Encodé
sur 9 octets (int64 max), la page de réservation se charge, reste vide, et
**n'affiche aucune erreur**. C'est le bug le plus coûteux à diagnostiquer de
tout le module : d'où un test dédié.

- [ ] **Step 1: Écrire les tests qui échouent**

```python
"""Encodeur tfs : les chaînes attendues ont été vérifiées en production."""
import base64

import pytest

from scrapers.booking_panel import SegmentRef, TfsLeg, build_tfs

D1, D2 = "2027-04-28", "2027-05-21"

# Ces trois chaînes ont atteint Google le 2026-10-08 :
#   ROUND_TRIP  -> page de réservation, 4 vendeurs, bloc bagage présent
#   HALF_PINNED -> liste des retours, segment LIM-MAD-PU-302-20270521
#   ONE_WAY     -> même encodage, Trip=2
ROUND_TRIP = (
    "CBwQAho_EgoyMDI3LTA0LTI4Ih8KA01BRBIKMjAyNy0wNC0yOBoDTElNKgJQVTIDMzAxagcIARID"
    "TUFEcgcIARIDTElNGj8SCjIwMjctMDUtMjEiHwoDTElNEgoyMDI3LTA1LTIxGgNNQUQqAlBVMgMz"
    "MDJqBwgBEgNMSU1yBwgBEgNNQURAAUgBcAGCAQsI____________AZgBAQ"
)
HALF_PINNED = (
    "CBwQAho_EgoyMDI3LTA0LTI4Ih8KA01BRBIKMjAyNy0wNC0yOBoDTElNKgJQVTIDMzAxagcIARID"
    "TUFEcgcIARIDTElNGh4SCjIwMjctMDUtMjFqBwgBEgNMSU1yBwgBEgNNQURAAUgBcAGCAQsI____"
    "________AZgBAQ"
)
ONE_WAY = (
    "CBwQAho_EgoyMDI3LTA0LTI4Ih8KA01BRBIKMjAyNy0wNC0yOBoDTElNKgJQVTIDMzAxagcIARID"
    "TUFEcgcIARIDTElNQAFIAXABggELCP___________wGYAQI"
)

OUT_SEG = SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                     number="301", date=D1)
RET_SEG = SegmentRef(from_iata="LIM", to_iata="MAD", carrier="PU",
                     number="302", date=D2)


def test_build_tfs_round_trip_matches_verified_string():
    legs = [
        TfsLeg(date=D1, from_iata="MAD", to_iata="LIM", segments=(OUT_SEG,)),
        TfsLeg(date=D2, from_iata="LIM", to_iata="MAD", segments=(RET_SEG,)),
    ]
    assert build_tfs(legs, trip="round-trip") == ROUND_TRIP


def test_build_tfs_half_pinned_leaves_return_unpinned():
    """Un tronçon sans segment produit une recherche, pas une réservation.

    C'est ce tfs qui sert à découvrir le numéro de vol du retour.
    """
    legs = [
        TfsLeg(date=D1, from_iata="MAD", to_iata="LIM", segments=(OUT_SEG,)),
        TfsLeg(date=D2, from_iata="LIM", to_iata="MAD"),
    ]
    assert build_tfs(legs, trip="round-trip") == HALF_PINNED


def test_build_tfs_one_way_sets_trip_code_2():
    legs = [TfsLeg(date=D1, from_iata="MAD", to_iata="LIM", segments=(OUT_SEG,))]
    assert build_tfs(legs, trip="one-way") == ONE_WAY


def test_build_tfs_round_trip_and_one_way_differ():
    """Garde-fou : si trip était ignoré, les deux tests ci-dessus passeraient
    encore tant que les chaînes attendues seraient elles-mêmes égales."""
    assert ROUND_TRIP != ONE_WAY


def test_no_max_price_varint_is_ten_bytes():
    """Le piège. Sur 9 octets, Google rend une page vide SANS erreur.

    On décode le champ 16 depuis la sortie réelle de build_tfs, sans
    réimplémenter l'encodeur.
    """
    legs = [TfsLeg(date=D1, from_iata="MAD", to_iata="LIM", segments=(OUT_SEG,))]
    raw = base64.urlsafe_b64decode(
        build_tfs(legs, trip="one-way") + "=" * (-len(build_tfs(legs, trip="one-way")) % 4)
    )
    start = raw.index(b"\x82\x01")          # tag du champ 16
    length = raw[start + 2]
    payload = raw[start + 3:start + 3 + length]
    assert payload[0] == 0x08               # champ 1 du sous-message
    assert payload[1:] == b"\xff" * 9 + b"\x01"
    assert len(payload[1:]) == 10


def test_build_tfs_rejects_unknown_trip():
    legs = [TfsLeg(date=D1, from_iata="MAD", to_iata="LIM")]
    with pytest.raises(ValueError, match="trip"):
        build_tfs(legs, trip="multi-city")


def test_build_tfs_rejects_empty_legs():
    with pytest.raises(ValueError, match="tronçon"):
        build_tfs([], trip="one-way")
```

- [ ] **Step 2: Lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_booking_tfs.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'scrapers.booking_panel'`

- [ ] **Step 3: Écrire l'implémentation**

```python
"""Panneau de réservation Google Flights : prix réservable et franchise bagage.

Acquisition et analyse uniquement — aucune décision de classement. Le module
de décision est `scrapers/booking_enrichment.py`, comme `hub_discovery.py`
décide sur ce que `wiki_network.py` acquiert.

Le schéma protobuf du paramètre `tfs` n'est pas documenté par Google. Il a été
reconstitué en décodant une URL de réservation réelle, puis validé en la
réencodant octet pour octet :

    Info {  1: varint = 28          2: varint = 2
            3: repeated FlightData  8: repeated Passenger (1 = adulte)
            9: Seat (1 = economy)  14: varint = 1
           16: { 1: varint = -1 }  19: Trip (1 = A/R, 2 = one-way) }

    FlightData {  2: date  4: repeated Segment  13: Airport from  14: Airport to }
    Segment    {  1: from  2: date  3: to  5: carrier  6: flight_number }
    Airport    {  1: type (1 = IATA)  2: code }

Un `FlightData` sans `Segment` décrit une recherche ; avec, il épingle un vol
précis. C'est ce qui permet de découvrir le numéro de vol du retour en
n'épinglant que l'aller.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class SegmentRef:
    """Un vol nommé. `number` est une chaîne : un zéro de tête est signifiant."""
    from_iata: str
    to_iata: str
    carrier: str
    number: str
    date: str                      # ISO, « 2027-04-28 »


@dataclass(frozen=True)
class TfsLeg:
    """Un tronçon. `segments` vide = tronçon non épinglé (recherche)."""
    date: str
    from_iata: str
    to_iata: str
    segments: tuple[SegmentRef, ...] = ()


_TRIP_CODES = {"round-trip": 1, "one-way": 2}

# « Pas de prix maximum » : -1 signé sur 64 bits. Encodé sur 9 octets (int64
# max) au lieu de 10, la page de réservation se charge, reste VIDE, et ne dit
# rien. Cf. test_no_max_price_varint_is_ten_bytes.
_NO_MAX_PRICE = (1 << 64) - 1


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _tag(field: int, wire: int) -> bytes:
    return _varint((field << 3) | wire)


def _vfield(field: int, value: int) -> bytes:
    return _tag(field, 0) + _varint(value)


def _sfield(field: int, payload: bytes | str) -> bytes:
    raw = payload.encode() if isinstance(payload, str) else payload
    return _tag(field, 2) + _varint(len(raw)) + raw


def _encode_segment(seg: SegmentRef) -> bytes:
    return (
        _sfield(1, seg.from_iata)
        + _sfield(2, seg.date)
        + _sfield(3, seg.to_iata)
        + _sfield(5, seg.carrier)
        + _sfield(6, seg.number)
    )


def _encode_airport(iata: str) -> bytes:
    # type=1 : code IATA. type=2 attendrait un identifiant Knowledge-Graph
    # (« /m/056_y »), qui désigne la VILLE et non l'aéroport — inutilisable ici.
    return _vfield(1, 1) + _sfield(2, iata)


def _encode_leg(leg: TfsLeg) -> bytes:
    out = _sfield(2, leg.date)
    for seg in leg.segments:
        out += _sfield(4, _encode_segment(seg))
    return (
        out
        + _sfield(13, _encode_airport(leg.from_iata))
        + _sfield(14, _encode_airport(leg.to_iata))
    )


def build_tfs(legs: Sequence[TfsLeg], *, trip: str) -> str:
    """Encode le paramètre `tfs` d'une URL Google Flights (base64 URL-safe)."""
    if trip not in _TRIP_CODES:
        raise ValueError(
            f"trip inconnu : {trip!r} (attendu l'un de {sorted(_TRIP_CODES)})"
        )
    if not legs:
        raise ValueError("au moins un tronçon est requis")

    out = _vfield(1, 28) + _vfield(2, 2)
    for leg in legs:
        out += _sfield(3, _encode_leg(leg))
    out += _vfield(8, 1)                                # 1 adulte
    out += _vfield(9, 1)                                # economy
    out += _vfield(14, 1)
    out += _sfield(16, _vfield(1, _NO_MAX_PRICE))
    out += _vfield(19, _TRIP_CODES[trip])
    return base64.urlsafe_b64encode(out).decode().rstrip("=")
```

- [ ] **Step 4: Lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_booking_tfs.py -v`
Expected: PASS, 7 tests

- [ ] **Step 5: Vérifier que les tests ne sont pas vides**

Muter le code et confirmer que les tests échouent :

```bash
# Le piège du champ 16 : passer à 9 octets
sed -i 's/_NO_MAX_PRICE = (1 << 64) - 1/_NO_MAX_PRICE = (1 << 63) - 1/' scrapers/booking_panel.py
uv run pytest tests/test_booking_tfs.py -q   # doit ÉCHOUER
git checkout scrapers/booking_panel.py

# Le code de trip
sed -i 's/"one-way": 2/"one-way": 1/' scrapers/booking_panel.py
uv run pytest tests/test_booking_tfs.py -q   # doit ÉCHOUER
git checkout scrapers/booking_panel.py
```

Si l'un des deux ne fait pas échouer les tests, le test correspondant est vide : le corriger avant de committer.

- [ ] **Step 6: Commit**

```bash
git add scrapers/booking_panel.py tests/test_booking_tfs.py
git commit -m "feat(booking): encodeur tfs validé contre des URL réelles"
```

---

## Task 2: Lire les segments depuis la page de résultats

**Files:**
- Modify: `scrapers/booking_panel.py`
- Modify: `fast_flights_patch.py`
- Test: `tests/test_booking_parsers.py`

**Interfaces:**
- Consumes: `SegmentRef` (Task 1).
- Produces: `parse_segment_refs(row_html: str) -> tuple[SegmentRef, ...]` dans
  `booking_panel`, et `Flight.segments: tuple[SegmentRef, ...]` attaché par
  `fast_flights_patch.patch_fast_flights_segments()`.

**Contexte indispensable.** Google publie, pour son calculateur d'émissions
carbone, un attribut qui contient exactement les cinq champs dont `Segment` a
besoin :

```html
data-travelimpactmodelwebsiteurl="…/lookup/flight?itinerary=MAD-LIM-PU-301-20270428"
```

Deux faits mesurés, que les tests doivent verrouiller :

1. **L'attribut est répété ~3 fois par ligne, avec la même valeur.** Le parseur
   doit dédupliquer en **préservant l'ordre** — l'ordre des segments est l'ordre
   du voyage.
2. **Seul le premier segment de chaque tronçon est exposé.** Une ligne « 1 stop »
   ne donne que son premier vol. C'est la limite assumée de la v1 : les
   itinéraires à escale ne sont pas synthétisables par cette voie.

**Interdiction de duplication.** `parse_segment_refs` est l'**unique**
implémentation de cette extraction. Le patch l'appelle. Même frontière que
`utils.extract_layover_codes` (la logique) et
`fast_flights_patch.extract_layovers_from_html` (l'application).

- [ ] **Step 1: Écrire les tests qui échouent**

```python
"""Parseurs du panneau et des segments, sur fixtures réelles."""
from pathlib import Path

from selectolax.lexbor import LexborHTMLParser

from scrapers.booking_panel import SegmentRef, parse_segment_refs

FIXTURES = Path(__file__).parent / "fixtures"


def _rows(name):
    html = (FIXTURES / name).read_text(encoding="utf-8")
    return [n.html or "" for n in LexborHTMLParser(html).css("li.pIav2d")]


def test_parse_segment_refs_reads_a_nonstop_itinerary():
    """La 3e ligne de la fixture est « Nonstop » : son segment est complet."""
    rows = _rows("google_flights_segments.html")
    assert parse_segment_refs(rows[2]) == (
        SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                   number="500", date="2026-11-20"),
    )


def test_parse_segment_refs_deduplicates_the_repeated_attribute():
    """L'attribut apparaît 3 fois par ligne avec la même valeur."""
    rows = _rows("google_flights_segments.html")
    row = rows[0]
    assert row.count("data-travelimpactmodelwebsiteurl") >= 3
    assert len(parse_segment_refs(row)) == 1


def test_parse_segment_refs_exposes_only_the_first_leg_of_a_connection():
    """Limite assumée v1 : une ligne à escale est incomplète par construction.

    La ligne 0 est un CDG→LIM via AMS ; seul CDG→AMS est exposé.
    """
    rows = _rows("google_flights_segments.html")
    segs = parse_segment_refs(rows[0])
    assert segs == (
        SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                   number="1340", date="2026-11-20"),
    )
    assert segs[0].to_iata != "LIM"


def test_parse_segment_refs_converts_the_date_to_iso():
    rows = _rows("google_flights_segments.html")
    assert parse_segment_refs(rows[2])[0].date == "2026-11-20"


def test_parse_segment_refs_returns_empty_without_the_attribute():
    assert parse_segment_refs("<li class='pIav2d'><div>pas d attribut</div></li>") == ()


def test_parse_segment_refs_reads_a_return_leg():
    """La fixture de retours porte le segment découvert par l'épinglage."""
    rows = _rows("booking_return_options.html")
    assert parse_segment_refs(rows[0]) == (
        SegmentRef(from_iata="LIM", to_iata="MAD", carrier="PU",
                   number="302", date="2027-05-21"),
    )
```

- [ ] **Step 2: Lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_booking_parsers.py -v`
Expected: FAIL — `ImportError: cannot import name 'parse_segment_refs'`

- [ ] **Step 3: Écrire `parse_segment_refs`**

À ajouter dans `scrapers/booking_panel.py` :

```python
import re

from selectolax.lexbor import LexborHTMLParser

# « …/lookup/flight?itinerary=MAD-LIM-PU-301-20270428 »
# Le code compagnie peut contenir un chiffre (« U2 », « 4Y ») : [A-Z0-9]{2}.
_ITINERARY_RE = re.compile(
    r"itinerary=([A-Z]{3})-([A-Z]{3})-([A-Z0-9]{2})-(\d{1,4})-(\d{8})"
)


def parse_segment_refs(row_html: str) -> tuple[SegmentRef, ...]:
    """Segments d'UN itinéraire, lus dans ses attributs d'émissions carbone.

    Google répète l'attribut plusieurs fois par ligne avec la même valeur : on
    déduplique en préservant l'ordre, qui est celui du voyage.

    Seul le premier segment de chaque tronçon est exposé par Google. Une ligne
    à escale est donc incomplète — limite assumée de la v1, et c'est au
    consommateur de la détecter (cf. `is_pinnable`).
    """
    parser = LexborHTMLParser(row_html)
    seen: dict[tuple[str, ...], SegmentRef] = {}
    for node in parser.css("[data-travelimpactmodelwebsiteurl]"):
        url = node.attributes.get("data-travelimpactmodelwebsiteurl") or ""
        match = _ITINERARY_RE.search(url)
        if match is None:
            continue
        frm, to, carrier, number, yyyymmdd = match.groups()
        key = match.groups()
        if key in seen:
            continue
        seen[key] = SegmentRef(
            from_iata=frm,
            to_iata=to,
            carrier=carrier,
            number=number,
            date=f"{yyyymmdd[:4]}-{yyyymmdd[4:6]}-{yyyymmdd[6:]}",
        )
    return tuple(seen.values())
```

- [ ] **Step 4: Lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_booking_parsers.py -v`
Expected: PASS, 6 tests (les 3 tests d'`extract_segments_from_html` arrivent à l'étape 5)

- [ ] **Step 5: Écrire le test du 4ᵉ patch**

À ajouter dans `tests/test_booking_parsers.py` :

```python
from fast_flights_patch import extract_segments_from_html


def test_extract_segments_follows_parse_response_iteration():
    """Même itération que parse_response : sinon les segments se désalignent
    des vols, et on attribuerait le vol d'un itinéraire à un autre."""
    html = (FIXTURES / "google_flights_segments.html").read_text(encoding="utf-8")
    per_flight = extract_segments_from_html(html)
    assert len(per_flight) == 3
    assert per_flight[2] == (
        SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                   number="500", date="2026-11-20"),
    )


def test_extract_segments_truncates_sections_after_the_first():
    """parse_response tronque la dernière ligne de toute section après la
    première.

    La fixture des escales a 2 sections de 3 `li` : la section 0 est gardée
    entière (3), la section 1 perd sa dernière ligne (2). Total 5, et non 6.
    Un parseur qui ne tronquerait pas renverrait 6 et désalignerait tout.
    """
    html = (FIXTURES / "google_flights_layovers.html").read_text(encoding="utf-8")
    assert len(extract_segments_from_html(html)) == 5


def test_extract_segments_yields_empty_tuples_without_the_attribute():
    """La fixture des escales ne porte pas d'attribut d'émissions : on doit
    obtenir une entrée par vol, chacune vide — pas une liste vide."""
    html = (FIXTURES / "google_flights_layovers.html").read_text(encoding="utf-8")
    per_flight = extract_segments_from_html(html)
    assert len(per_flight) == 5
    assert all(segs == () for segs in per_flight)
```

- [ ] **Step 6: Lancer ces deux tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_booking_parsers.py -k extract_segments -v`
Expected: FAIL — `ImportError: cannot import name 'extract_segments_from_html'`

Les comptages de ces tests ont été vérifiés contre les fixtures : 3 pour
`google_flights_segments.html` (une seule section, non tronquée), 5 pour
`google_flights_layovers.html` (3 + 2 après troncature).

- [ ] **Step 7: Écrire le 4ᵉ patch**

À ajouter dans `fast_flights_patch.py`, après `patch_fast_flights_layovers` :

```python
# ============ Patch segments : numéros de vol pour construire le tfs ============

def extract_segments_from_html(html: str) -> list[tuple]:
    """Segments par vol, dans l'ordre exact où `parse_response` les produit.

    Réplique volontairement l'itération de `fast_flights.core.parse_response`
    (sections `IWWDBc`/`YdtKid`, `ul.Rk10dc li`, troncature de la dernière
    ligne hors première section), pour la même raison que
    `extract_layovers_from_html` : toute divergence d'ordre attribuerait le vol
    d'un itinéraire à un autre.

    La logique d'extraction elle-même vit dans `booking_panel.parse_segment_refs`
    et n'est pas dupliquée ici.
    """
    from selectolax.lexbor import LexborHTMLParser

    from scrapers.booking_panel import parse_segment_refs

    parser = LexborHTMLParser(html)
    out: list[tuple] = []
    for i, section in enumerate(
        parser.css('div[jsname="IWWDBc"], div[jsname="YdtKid"]')
    ):
        items = section.css("ul.Rk10dc li")
        if i != 0:
            items = items[:-1]
        for item in items:
            out.append(parse_segment_refs(item.html or ""))
    return out


# Drapeaux propres à ce patch : un avertissement de segments ne doit jamais
# consommer celui des escales, et réciproquement.
_segment_exception_warned = False
_segment_mismatch_warned = False


def patch_fast_flights_segments():
    """Ajoute `Flight.segments: tuple[SegmentRef, ...]`.

    Strictement additif. En cas de divergence de comptage, on attache des
    tuples vides : mieux vaut perdre la capacité d'épingler le vol que
    d'épingler le mauvais.
    """
    import fast_flights.core as fl_core

    _previous_parse_response = fl_core.parse_response

    def parse_response_patched(r, **kwargs):
        global _segment_exception_warned, _segment_mismatch_warned
        result = _previous_parse_response(r, **kwargs)
        try:
            segments = extract_segments_from_html(r.text)
        except Exception as e:
            segments = [() for _ in result.flights]
            if not _segment_exception_warned:
                _segment_exception_warned = True
                print(
                    f"⚠️  extract_segments_from_html a levé une exception "
                    f"({type(e).__name__}: {e}) : segments non capturés, "
                    f"segments=() pour tous les vols — le panneau de "
                    f"réservation sera inaccessible (avertissement unique par process)."
                )
        else:
            if len(segments) != len(result.flights):
                if not _segment_mismatch_warned:
                    _segment_mismatch_warned = True
                    print(
                        f"⚠️  Décompte de segments ({len(segments)}) ≠ nombre de "
                        f"vols ({len(result.flights)}) : le DOM Google a "
                        f"probablement changé — segments=() pour tous les vols "
                        f"de cette réponse (avertissement unique par process)."
                    )
                segments = [() for _ in result.flights]
        for flight, segs in zip(result.flights, segments):
            object.__setattr__(flight, "segments", segs)
        return result

    fl_core.parse_response = parse_response_patched
    print("⚙️  fast-flights patché : Flight.segments (numéros de vol capturés)")
```

Et ajouter l'appel en bas du fichier, après les trois existants :

```python
patch_fast_flights_segments()
```

- [ ] **Step 8: Lancer toute la suite**

Run: `uv run pytest -q`
Expected: PASS — 141 tests existants + 9 nouveaux = 150

- [ ] **Step 9: Vérifier que les tests ne sont pas vides**

```bash
# Retirer la déduplication
sed -i 's/        if key in seen:\n            continue//' scrapers/booking_panel.py
# (si sed multi-ligne échoue, retirer les deux lignes à la main)
uv run pytest tests/test_booking_parsers.py -q   # doit ÉCHOUER
git checkout scrapers/booking_panel.py

# Retirer la troncature de section
sed -i 's/            items = items\[:-1\]/            pass/' fast_flights_patch.py
uv run pytest tests/test_booking_parsers.py -q   # doit ÉCHOUER
git checkout fast_flights_patch.py
```

- [ ] **Step 10: Commit**

```bash
git add scrapers/booking_panel.py fast_flights_patch.py tests/test_booking_parsers.py
git commit -m "feat(booking): capture des numéros de vol depuis la page de résultats"
```

---

## Task 3: Lire la liste des vendeurs

**Files:**
- Modify: `scrapers/booking_panel.py`
- Test: `tests/test_booking_parsers.py`

**Interfaces:**
- Consumes: rien des tâches précédentes.
- Produces: `BookingOption(vendor: str, price: float, is_airline: bool)` et
  `parse_booking_options(html: str) -> tuple[BookingOption, ...]`.

**Deux pièges mesurés, et les tests existent pour eux.**

1. `div.AovMJd` rend `"Book with Plus UltraAirline"` — le préfixe de locale et
   le tag `Airline` sont **dans le même nœud texte, sans séparateur**. Le nom du
   vendeur s'obtient par `^Book with (.+?)(Airline)?$` — groupe **capturant**,
   car c'est `match.group(2) is not None` qui renseigne `is_airline`.
2. **La ligne 0 est la compagnie, et c'est la plus chère** (676 € contre 571 €
   pour lastminute). Un parseur qui renverrait la première ligne au lieu du
   minimum passerait tous les tests de structure en donnant un prix faux. La
   fixture est construite pour piéger cette erreur.

Les prix en-US emploient la virgule comme séparateur de milliers (`€1,036`).

- [ ] **Step 1: Écrire les tests qui échouent**

À ajouter dans `tests/test_booking_parsers.py` :

```python
from scrapers.booking_panel import BookingOption, parse_booking_options


def _panel_html():
    return (FIXTURES / "booking_panel_vendors.html").read_text(encoding="utf-8")


def test_parse_booking_options_reads_every_vendor_in_order():
    assert parse_booking_options(_panel_html()) == (
        BookingOption(vendor="Plus Ultra", price=676.0, is_airline=True),
        BookingOption(vendor="lastminute.com", price=571.0, is_airline=False),
        BookingOption(vendor="Logitravel", price=601.0, is_airline=False),
        BookingOption(vendor="Gotogate", price=621.0, is_airline=False),
    )


def test_parse_booking_options_strips_the_airline_tag_from_the_name():
    """« Book with Plus UltraAirline » : préfixe et tag collés au nom."""
    first = parse_booking_options(_panel_html())[0]
    assert first.vendor == "Plus Ultra"
    assert "Airline" not in first.vendor
    assert first.is_airline is True


def test_parse_booking_options_flags_only_the_airline_row():
    options = parse_booking_options(_panel_html())
    assert [o.is_airline for o in options] == [True, False, False, False]


def test_the_cheapest_vendor_is_not_the_first_row():
    """Le piège de la fixture : prendre la ligne 0 donnerait 676 au lieu de 571.

    Ce test ne vérifie pas le parseur mais la FIXTURE : il garantit qu'elle
    continue de piéger l'erreur. S'il devient faux, la fixture a perdu sa
    valeur et il faut en capturer une autre.
    """
    options = parse_booking_options(_panel_html())
    assert min(o.price for o in options) == 571.0
    assert options[0].price == 676.0


def test_parse_booking_options_returns_empty_without_the_container():
    assert parse_booking_options("<div>aucun panneau ici</div>") == ()


def test_parse_booking_options_handles_thousands_separator():
    """Les prix en-US s'écrivent « €1,036 »."""
    html = (
        '<div class="UUyzUc"><div class="gN1nAc">'
        '<div class="AovMJd">Book with Iberia</div>€1,036Continue'
        "</div></div>"
    )
    assert parse_booking_options(html) == (
        BookingOption(vendor="Iberia", price=1036.0, is_airline=False),
    )
```

- [ ] **Step 2: Lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_booking_parsers.py -k booking_options -v`
Expected: FAIL — `ImportError: cannot import name 'BookingOption'`

- [ ] **Step 3: Écrire l'implémentation**

À ajouter dans `scrapers/booking_panel.py` :

```python
@dataclass(frozen=True)
class BookingOption:
    """Une ligne du panneau : qui vend, à quel prix."""
    vendor: str
    price: float
    is_airline: bool


# `div.AovMJd` colle le préfixe de locale, le nom et le tag « Airline » dans un
# seul nœud texte : « Book with Plus UltraAirline ». Le `.+?` non gourmand
# laisse le groupe optionnel capter le tag quand il est là.
_VENDOR_LABEL_RE = re.compile(r"^Book with (.+?)(Airline)?$")

# Les prix en-US portent une virgule de milliers : « €1,036 ».
_PRICE_RE = re.compile(r"€\s?([\d,]+)")


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def parse_booking_options(html: str) -> tuple[BookingOption, ...]:
    """Les vendeurs du panneau, dans l'ordre où Google les classe.

    L'ordre est conservé parce qu'il porte une information (Google le
    documente sous « How options are ranked »), mais le prix retenu par le
    classement est le MINIMUM, pas le premier : la première ligne est la
    compagnie, et c'est généralement la plus chère.
    """
    container = LexborHTMLParser(html).css_first("div.UUyzUc")
    if container is None:
        return ()

    options: list[BookingOption] = []
    for row in container.css("div.gN1nAc"):
        label_node = row.css_first("div.AovMJd")
        if label_node is None:
            continue
        label = _collapse(label_node.text())
        match = _VENDOR_LABEL_RE.match(label)
        if match is None:
            continue
        price_match = _PRICE_RE.search(_collapse(row.text()))
        if price_match is None:
            continue
        options.append(BookingOption(
            vendor=match.group(1).strip(),
            price=float(price_match.group(1).replace(",", "")),
            is_airline=match.group(2) is not None,
        ))
    return tuple(options)
```

- [ ] **Step 4: Lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_booking_parsers.py -v`
Expected: PASS

- [ ] **Step 5: Vérifier que les tests ne sont pas vides**

```bash
# Ne plus retirer le tag Airline du nom
sed -i 's/r"\^Book with (.+?)(Airline)?\$"/r"^Book with (.+)()$"/' scrapers/booking_panel.py
uv run pytest tests/test_booking_parsers.py -q   # doit ÉCHOUER
git checkout scrapers/booking_panel.py

# Ne plus retirer la virgule de milliers
sed -i 's/\.replace(",", "")//' scrapers/booking_panel.py
uv run pytest tests/test_booking_parsers.py -q   # doit ÉCHOUER
git checkout scrapers/booking_panel.py
```

- [ ] **Step 6: Commit**

```bash
git add scrapers/booking_panel.py tests/test_booking_parsers.py
git commit -m "feat(booking): lecture de la liste des vendeurs du panneau"
```

---

## Task 4: Lire la franchise bagage

**Files:**
- Modify: `scrapers/booking_panel.py`
- Test: `tests/test_booking_parsers.py`

**Interfaces:**
- Consumes: rien.
- Produces: `BAGGAGE_UNKNOWN = -1`,
  `BaggageAllowance(carry_on: int, checked: int, raw: str)` et
  `parse_baggage(html: str) -> BaggageAllowance`.

**Contexte indispensable.** Le bloc `div.DGndNd` rend, en en-US :

```
1 free carry-on1st checked bag freeBaggage conditions apply to your entire
trip. Bag fees may be higher at the airport.
```

« valables pour tout le voyage » : la franchise appartient à l'itinéraire, pas
au vendeur. C'est le fait qui a invalidé l'idée d'une pénalité sur les tarifs
OTA.

**La formulation d'une soute NON incluse n'a jamais été observée.** Tous les
cas mesurés en incluent une. Le parseur ne doit donc **rien inventer** : ce
qu'il ne reconnaît pas vaut `-1`. Une franchise à `0` ne sera produite que
lorsqu'on saura reconnaître positivement une formulation d'exclusion — c'est
l'objet de la Task 12. Conséquence voulue : jusque-là, un vol sans soute est
traité comme inconnu, donc **non pénalisé**. Conservateur dans le bon sens : on
ne pénalise jamais à tort.

`parse_baggage` est **pure et ne journalise rien**. C'est l'appelant qui
avertit, en citant `raw`.

- [ ] **Step 1: Écrire les tests qui échouent**

À ajouter dans `tests/test_booking_parsers.py` :

```python
from scrapers.booking_panel import BaggageAllowance, parse_baggage


def test_parse_baggage_reads_an_included_carry_on_and_checked_bag():
    allowance = parse_baggage(_panel_html())
    assert allowance.carry_on == 1
    assert allowance.checked == 1


def test_parse_baggage_keeps_the_raw_text_for_display_and_audit():
    """`raw` sert à l'affichage ET à l'avertissement quand le texte change :
    sans lui, un changement de formulation côté Google serait indiagnosticable.
    """
    allowance = parse_baggage(_panel_html())
    assert "free carry-on" in allowance.raw
    assert "entire trip" in allowance.raw


def test_parse_baggage_returns_unknown_without_the_block():
    assert parse_baggage("<div>pas de bloc bagage</div>") == BaggageAllowance(
        carry_on=-1, checked=-1, raw=""
    )


def test_parse_baggage_returns_unknown_on_unrecognised_wording():
    """Une formulation inconnue vaut -1, jamais 0.

    0 signifierait « exclu », donc pénalisable : l'inventer serait inventer un
    coût. Le texte brut est conservé pour pouvoir en faire une fixture.
    """
    html = '<div class="DGndNd">Baggage policy varies by fare</div>'
    allowance = parse_baggage(html)
    assert allowance.carry_on == -1
    assert allowance.checked == -1
    assert allowance.raw == "Baggage policy varies by fare"


def test_parse_baggage_reads_a_carry_on_without_a_checked_bag():
    """Franchise partielle : le cabine est reconnu, la soute reste inconnue."""
    html = '<div class="DGndNd">1 free carry-on</div>'
    allowance = parse_baggage(html)
    assert allowance.carry_on == 1
    assert allowance.checked == -1


def test_parse_baggage_reads_a_higher_ordinal_as_more_free_bags():
    """« 2nd checked bag free » implique deux soutes gratuites."""
    html = '<div class="DGndNd">1 free carry-on2nd checked bag free</div>'
    assert parse_baggage(html).checked == 2
```

- [ ] **Step 2: Lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_booking_parsers.py -k baggage -v`
Expected: FAIL — `ImportError: cannot import name 'BaggageAllowance'`

- [ ] **Step 3: Écrire l'implémentation**

À ajouter dans `scrapers/booking_panel.py` :

```python
#: Valeur d'une franchise non déterminée. Distincte de 0, qui signifie
#: « explicitement exclu » et donc pénalisable.
BAGGAGE_UNKNOWN = -1


@dataclass(frozen=True)
class BaggageAllowance:
    """Franchise de l'ITINÉRAIRE — Google écrit « valables pour tout le voyage ».

    `-1` (BAGGAGE_UNKNOWN) = non déterminé, et donc jamais pénalisé.
    """
    carry_on: int
    checked: int
    raw: str


# « 1 free carry-on » : un cardinal.
_CARRY_ON_RE = re.compile(r"(\d+) free carry-on", re.IGNORECASE)
# « 1st checked bag free » : un ordinal. Le plus haut ordinal déclaré gratuit
# est le nombre de soutes incluses.
_CHECKED_RE = re.compile(r"(\d+)(?:st|nd|rd|th) checked bag free", re.IGNORECASE)


def parse_baggage(html: str) -> BaggageAllowance:
    """Franchise lue dans `div.DGndNd`.

    Fonction pure : elle ne journalise rien. Quand elle rend `-1`, l'appelant
    doit avertir en citant `raw` — sans quoi un changement de formulation côté
    Google passerait inaperçu.
    """
    node = LexborHTMLParser(html).css_first("div.DGndNd")
    if node is None:
        return BaggageAllowance(
            carry_on=BAGGAGE_UNKNOWN, checked=BAGGAGE_UNKNOWN, raw=""
        )

    raw = _collapse(node.text())
    carry_on = _CARRY_ON_RE.search(raw)
    checked = _CHECKED_RE.search(raw)
    return BaggageAllowance(
        carry_on=int(carry_on.group(1)) if carry_on else BAGGAGE_UNKNOWN,
        checked=int(checked.group(1)) if checked else BAGGAGE_UNKNOWN,
        raw=raw,
    )
```

- [ ] **Step 4: Lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_booking_parsers.py -v`
Expected: PASS

- [ ] **Step 5: Vérifier que les tests ne sont pas vides**

```bash
# Faire de l'inconnu un zéro : c'est l'erreur que la spec interdit
sed -i 's/BAGGAGE_UNKNOWN = -1/BAGGAGE_UNKNOWN = 0/' scrapers/booking_panel.py
uv run pytest tests/test_booking_parsers.py -q   # doit ÉCHOUER
git checkout scrapers/booking_panel.py
```

- [ ] **Step 6: Commit**

```bash
git add scrapers/booking_panel.py tests/test_booking_parsers.py
git commit -m "feat(booking): lecture de la franchise bagage de l'itinéraire"
```

---

## Task 5: Pénalité bagage selon ce que l'utilisateur emporte

**Files:**
- Modify: `utils.py`
- Modify: `config.py`
- Test: `tests/test_baggage_penalty.py`

**Interfaces:**
- Consumes: `BaggageAllowance`, `BAGGAGE_UNKNOWN` (Task 4).
- Produces:
  `compute_baggage_penalty(allowances: Sequence[tuple[BaggageAllowance, int]], requirement: str) -> float`.
  Chaque élément associe la franchise d'un billet au nombre de **directions**
  qu'il couvre : 2 pour un aller-retour, 1 pour un one-way.

**Pourquoi ce paramètre existe.** Un bagage n'a de valeur que si le voyageur en
a besoin. Pénaliser un vol sans soute quand l'utilisateur part en cabine seule
est aussi faux que de ne pas la compter quand il en a besoin.

| `BAGGAGE_REQUIREMENT` | Ce qu'il emporte | Effet sur la soute |
|---|---|---|
| `"cabin"` | un bagage cabine | **ignorée** : ni crédit si incluse, ni pénalité si absente |
| `"checked"` | cabine **et** soute | son absence coûte |

**L'unité est le trajet simple**, parce que les compagnies facturent par
direction et qu'une offre peut regrouper plusieurs billets. Une offre
self-transfer est composée de **quatre** billets one-way (`leg1`…`leg4`) : si la
soute manque sur trois d'entre eux, elle se paie trois fois. C'est le biais que
le modèle initial manquait.

**Lecture de la configuration.** Ce qui rend la constante monkeypatchable est
l'**accès par attribut** `config.X`, et non l'emplacement de l'import :
`config.BAGGAGE_X` est résolu à chaque appel, que `import config` soit en tête
du module ou dans le corps. Le motif à fuir est `from config import X`, qui lie
le nom **une fois** à l'import — avec lui,
`monkeypatch.setattr(config, "X", ...)` n'aurait aucun effet et le test serait
inerte alors qu'il semblerait passer.

L'import reste dans le corps de la fonction pour une autre raison : `utils.py`
est importé par `config`-dépendants et un import circulaire guette. C'est le
motif déjà employé par `main.resolve_hubs`.

- [ ] **Step 1: Écrire les tests qui échouent**

```python
"""Pénalité bagage : comparer à franchise équivalente."""
import pytest

import config
from scrapers.booking_panel import BaggageAllowance
from utils import compute_baggage_penalty

INCLUDED = BaggageAllowance(carry_on=1, checked=1, raw="1 free carry-on1st checked bag free")
NO_CHECKED = BaggageAllowance(carry_on=1, checked=0, raw="no checked bag")
UNKNOWN = BaggageAllowance(carry_on=-1, checked=-1, raw="")
NO_CABIN = BaggageAllowance(carry_on=0, checked=1, raw="no carry-on")


@pytest.fixture(autouse=True)
def fixed_costs(monkeypatch):
    """Coûts figés : les tests ne doivent pas dépendre du réglage courant."""
    monkeypatch.setattr(config, "BAGGAGE_CABIN_COST_ONE_WAY", 20)
    monkeypatch.setattr(config, "BAGGAGE_CHECKED_COST_ONE_WAY", 35)


def test_included_baggage_costs_nothing():
    assert compute_baggage_penalty([(INCLUDED, 2)], "checked") == 0.0


def test_missing_checked_bag_costs_once_per_direction():
    """Un A/R classique couvre 2 directions : 2 × 35."""
    assert compute_baggage_penalty([(NO_CHECKED, 2)], "checked") == 70.0


def test_self_transfer_pays_the_checked_bag_on_every_ticket():
    """Quatre billets one-way, trois sans soute : 3 × 35.

    C'est le biais que le modèle initial manquait.
    """
    allowances = [(NO_CHECKED, 1), (NO_CHECKED, 1), (INCLUDED, 1), (NO_CHECKED, 1)]
    assert compute_baggage_penalty(allowances, "checked") == 105.0


def test_cabin_only_ignores_a_missing_checked_bag():
    """L'utilisateur n'en veut pas : son absence ne coûte rien."""
    assert compute_baggage_penalty([(NO_CHECKED, 2)], "cabin") == 0.0


def test_cabin_only_ignores_an_included_checked_bag():
    """Symétrie : une soute incluse est un excédent, pas un avantage.

    Sans ce test, une implémentation qui CRÉDITERAIT la soute incluse passerait
    le test précédent.
    """
    assert compute_baggage_penalty([(INCLUDED, 2)], "cabin") == 0.0
    assert (
        compute_baggage_penalty([(INCLUDED, 2)], "cabin")
        == compute_baggage_penalty([(NO_CHECKED, 2)], "cabin")
    )


def test_missing_cabin_bag_costs_in_both_modes():
    """Le cabine compte toujours : « checked » implique le cabine."""
    assert compute_baggage_penalty([(NO_CABIN, 2)], "cabin") == 40.0
    assert compute_baggage_penalty([(NO_CABIN, 2)], "checked") == 40.0


def test_unknown_allowance_costs_nothing():
    """Une donnée manquante ne se déguise pas en donnée défavorable."""
    assert compute_baggage_penalty([(UNKNOWN, 2)], "checked") == 0.0


def test_empty_allowances_cost_nothing():
    assert compute_baggage_penalty([], "checked") == 0.0


def test_unknown_requirement_is_rejected():
    """Une faute de frappe dans la config doit crier, pas être silencieuse."""
    with pytest.raises(ValueError, match="BAGGAGE_REQUIREMENT"):
        compute_baggage_penalty([(INCLUDED, 2)], "hold")


def test_costs_are_read_from_config_at_call_time(monkeypatch):
    """Si les constantes étaient liées à l'import, ce test serait inerte."""
    monkeypatch.setattr(config, "BAGGAGE_CHECKED_COST_ONE_WAY", 50)
    assert compute_baggage_penalty([(NO_CHECKED, 2)], "checked") == 100.0
```

- [ ] **Step 2: Lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_baggage_penalty.py -v`
Expected: FAIL — `ImportError: cannot import name 'compute_baggage_penalty'`

- [ ] **Step 3: Ajouter les constantes dans `config.py`**

À placer juste après `SELF_TRANSFER_PENALTY = 80` :

```python
# ─── Bagages : comparer à franchise équivalente ───
# Ce que l'utilisateur emporte. En "cabin", la soute cesse de compter dans les
# deux sens : ni crédit quand elle est incluse, ni pénalité quand elle manque.
BAGGAGE_REQUIREMENT = "checked"      # "cabin" | "checked"
# Coûts PAR TRAJET SIMPLE : les compagnies facturent par direction, et une
# offre self-transfer regroupe quatre billets one-way.
BAGGAGE_CABIN_COST_ONE_WAY = 20
BAGGAGE_CHECKED_COST_ONE_WAY = 35
```

- [ ] **Step 4: Écrire `compute_baggage_penalty` dans `utils.py`**

À placer juste avant `calculate_score` :

```python
#: Ce que chaque valeur de BAGGAGE_REQUIREMENT implique d'emporter.
#: « checked » inclut le cabine : personne ne voyage avec une soute et rien en
#: cabine. L'hypothèse est ici explicite plutôt que tacite.
_BAGGAGE_REQUIREMENTS = {
    "cabin": frozenset({"cabin"}),
    "checked": frozenset({"cabin", "checked"}),
}


def compute_baggage_penalty(allowances, requirement: str) -> float:
    """Coût du bagage manquant, sommé sur les directions de l'offre.

    `allowances` associe à chaque billet le nombre de directions qu'il couvre :
    2 pour un aller-retour, 1 pour un one-way. Une offre self-transfer en
    compte quatre — si la soute manque sur plusieurs billets, elle se paie
    plusieurs fois.

    Une franchise inconnue (`BAGGAGE_UNKNOWN`, soit `-1`) ne coûte rien, et
    c'est une conséquence directe des comparaisons ci-dessous : on ne pénalise
    que sur l'égalité à `0`, c'est-à-dire sur une exclusion POSITIVEMENT
    reconnue. `-1` n'étant pas `0`, l'inconnu ne contribue rien sans qu'aucune
    branche n'ait à le dire. Ne pas remplacer ces `== 0` par des `!= 1` ou des
    tests de fausseté : `-1` deviendrait pénalisable, et une donnée manquante
    se déguiserait en donnée défavorable.

    Les coûts sont lus dans `config` À L'APPEL, et non liés à l'import : sans
    ça, `monkeypatch.setattr(config, ...)` n'aurait aucun effet.
    """
    import config

    needed = _BAGGAGE_REQUIREMENTS.get(requirement)
    if needed is None:
        raise ValueError(
            f"BAGGAGE_REQUIREMENT inconnu : {requirement!r} "
            f"(attendu l'un de {sorted(_BAGGAGE_REQUIREMENTS)})"
        )

    total = 0.0
    for allowance, directions in allowances:
        if "cabin" in needed and allowance.carry_on == 0:
            total += directions * config.BAGGAGE_CABIN_COST_ONE_WAY
        if "checked" in needed and allowance.checked == 0:
            total += directions * config.BAGGAGE_CHECKED_COST_ONE_WAY
    return total
```

Et un test de plus, qui verrouille précisément ce point :

```python
def test_only_a_positive_exclusion_is_penalised():
    """Le cœur du contrat : on pénalise sur « == 0 », pas sur « pas inclus ».

    Une implémentation en `!= 1` passerait tous les tests précédents et
    pénaliserait l'inconnu — exactement ce que la spec interdit.
    """
    unknown_checked = BaggageAllowance(carry_on=1, checked=-1, raw="")
    assert compute_baggage_penalty([(unknown_checked, 2)], "checked") == 0.0
    assert compute_baggage_penalty([(NO_CHECKED, 2)], "checked") == 70.0
```

- [ ] **Step 5: Lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_baggage_penalty.py -v`
Expected: PASS, 11 tests

- [ ] **Step 6: Vérifier que les tests ne sont pas vides**

```bash
# Faire compter la soute en mode cabine
sed -i 's/"cabin": frozenset({"cabin"}),/"cabin": frozenset({"cabin", "checked"}),/' utils.py
uv run pytest tests/test_baggage_penalty.py -q   # doit ÉCHOUER
git checkout utils.py

# Ignorer le nombre de directions
sed -i 's/total += directions \* config.BAGGAGE_CHECKED_COST_ONE_WAY/total += config.BAGGAGE_CHECKED_COST_ONE_WAY/' utils.py
uv run pytest tests/test_baggage_penalty.py -q   # doit ÉCHOUER
git checkout utils.py
```

- [ ] **Step 7: Commit**

```bash
git add utils.py config.py tests/test_baggage_penalty.py
git commit -m "feat(baggage): pénalité selon ce que l'utilisateur emporte, par direction"
```

---

## Task 6: Sérialisation et persistance

**Files:**
- Modify: `scrapers/booking_panel.py`
- Modify: `models.py`
- Test: `tests/test_booking_parsers.py`

**Interfaces:**
- Consumes: `BookingOption` (Task 3).
- Produces:
  `format_booking_options(tickets: Sequence[Sequence[BookingOption]]) -> str`,
  `parse_booking_options_field(raw: str) -> tuple[tuple[BookingOption, ...], ...]`,
  `format_segment_refs(tickets: Sequence[Sequence[SegmentRef]]) -> str`,
  `parse_segment_refs_field(raw: str) -> tuple[tuple[SegmentRef, ...], ...]`,
  et 6 champs sur `FlightOffer` : `segments: str`, `prix_reservable: float`,
  `vendeur: str`, `booking_options: str`, `baggage_penalty: float`,
  `baggage_detail: str`.

**Format.** Deux niveaux de séparateur, parce qu'une offre self-transfer porte
plusieurs billets, chacun avec sa propre liste de vendeurs :

```
*Plus Ultra:676;lastminute.com:571 | Kiwi.com:120;Mytrip:131
└─ billet 1 (A/R principal) ──────┘ └─ billet 2 (tronçon) ──┘
 ↑ l'astérisque marque la ligne de la compagnie (is_airline)
```

Les prix du panneau sont des euros entiers — le parseur de Task 3 ne capte que
des chiffres, sans décimales — donc `:.0f` est sans perte.

**Le champ `segments`, et pourquoi il est indispensable.** Le patch de Task 2
attache les segments aux objets `Flight` de `fast-flights`, mais ceux-ci sont
jetés dès que l'offre est construite. Sans les porter sur `FlightOffer`,
l'enrichissement (Task 9) n'aurait rien pour reconstruire le `tfs`.

On réutilise **le format de Google lui-même** — `MAD-LIM-PU-301-20270428` — ce
qui évite d'inventer une grammaire de plus :

```
MAD-LIM-PU-301-20270428,LIM-MAD-PU-302-20270521     1 billet, 2 tronçons (A/R)
CDG-MAD-VY-8472-20270428 | MAD-LIM-PU-301-20270428  2 billets, 1 tronçon chacun
└── virgule = tronçon du même billet ; « | » = billet distinct
```

Un `SegmentRef` porte déjà son origine, sa destination et sa date : un tronçon
épinglable se reconstruit donc entièrement depuis son segment, sans stocker le
`TfsLeg`. C'est précisément ce que `is_pinnable` vérifie.

**Contrainte v1 assumée :** un tronçon = exactement un segment, parce que la
v1 ne traite que les vols directs. Deux segments dans un même tronçon se
reliraient comme deux tronçons, et l'enrichissement compterait les bagages de
travers — d'où le test qui verrouille ce point.

**Pourquoi tester le round-trip.** Un séparateur mal choisi ne casse rien de
visible : il corrompt silencieusement la liste que l'interface web affichera.
Et sans l'astérisque, `is_airline` se perdrait à la relecture, ce qui ferait
passer la ligne de la compagnie pour une OTA.

- [ ] **Step 1: Écrire les tests qui échouent**

À ajouter dans `tests/test_booking_parsers.py` :

```python
from scrapers.booking_panel import (
    SegmentRef, format_booking_options, format_segment_refs,
    parse_booking_options_field, parse_segment_refs_field,
)


def test_format_booking_options_separates_tickets_and_vendors():
    tickets = [
        (BookingOption(vendor="Plus Ultra", price=676.0, is_airline=True),
         BookingOption(vendor="lastminute.com", price=571.0, is_airline=False)),
        (BookingOption(vendor="Kiwi.com", price=120.0, is_airline=False),),
    ]
    assert format_booking_options(tickets) == (
        "*Plus Ultra:676;lastminute.com:571 | Kiwi.com:120"
    )


def test_booking_options_field_round_trips():
    """Un séparateur mal choisi corrompt la liste sans rien casser de visible."""
    tickets = (
        (BookingOption(vendor="Plus Ultra", price=676.0, is_airline=True),
         BookingOption(vendor="lastminute.com", price=571.0, is_airline=False)),
        (BookingOption(vendor="Gotogate", price=621.0, is_airline=False),),
    )
    assert parse_booking_options_field(format_booking_options(tickets)) == tickets


def test_booking_options_field_round_trips_the_airline_flag():
    """Sans l'astérisque, la compagnie se relirait comme une OTA."""
    tickets = ((BookingOption(vendor="Iberia", price=1036.0, is_airline=True),),)
    restored = parse_booking_options_field(format_booking_options(tickets))
    assert restored[0][0].is_airline is True


def test_booking_options_field_round_trips_a_real_panel():
    """Round-trip sur les 4 vendeurs de la fixture, pas sur un cas fabriqué."""
    tickets = (parse_booking_options(_panel_html()),)
    assert parse_booking_options_field(format_booking_options(tickets)) == tickets


def test_parse_booking_options_field_handles_empty():
    assert parse_booking_options_field("") == ()


def test_format_booking_options_handles_no_tickets():
    assert format_booking_options([]) == ""


# ─── champ `segments` ───

OUT_SEG = SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                     number="301", date="2027-04-28")
RET_SEG = SegmentRef(from_iata="LIM", to_iata="MAD", carrier="PU",
                     number="302", date="2027-05-21")
VY_SEG = SegmentRef(from_iata="CDG", to_iata="MAD", carrier="VY",
                    number="8472", date="2027-04-28")


def test_format_segment_refs_uses_google_own_format():
    # Reutiliser le format de Google evite d inventer une grammaire de plus.
    assert format_segment_refs([(OUT_SEG, RET_SEG)]) == (
        "MAD-LIM-PU-301-20270428,LIM-MAD-PU-302-20270521"
    )


def test_format_segment_refs_separates_distinct_tickets():
    # Une offre self-transfer porte un billet par troncon.
    assert format_segment_refs([(VY_SEG,), (OUT_SEG,)]) == (
        "CDG-MAD-VY-8472-20270428 | MAD-LIM-PU-301-20270428"
    )


def test_segment_refs_field_round_trips():
    tickets = ((OUT_SEG, RET_SEG),)
    assert parse_segment_refs_field(format_segment_refs(tickets)) == tickets


def test_two_tickets_do_not_collapse_into_one():
    # L ambiguite qui compte : 2 segments peuvent etre « 1 billet, 2 troncons »
    # ou « 2 billets ». Sans separateur distinct, l enrichissement compterait
    # un seul bagage la ou il y en a deux a payer.
    one = parse_segment_refs_field(format_segment_refs([(VY_SEG, OUT_SEG)]))
    two = parse_segment_refs_field(format_segment_refs([(VY_SEG,), (OUT_SEG,)]))
    assert len(one) == 1
    assert len(two) == 2


def test_parse_segment_refs_field_handles_empty():
    assert parse_segment_refs_field("") == ()
```

Et dans un nouveau fichier `tests/test_offer_persistence.py` :

```python
"""Les 6 champs du panneau survivent à un aller-retour CSV."""
from models import FlightOffer, load_flights_from_csv, save_flights_to_csv


def _offer(**overrides):
    base = dict(
        source="google_flights", depart_date="2027-04-28", depart_jour="Wed",
        retour_date="2027-05-21", retour_jour="Fri", nuits=23,
        from_airport="MAD", to_airport="LIM",
        prix_billet=676.0, transport_cost=0, arrival_transport_cost=0,
        prix_total=676.0, prix_str="€676", compagnies="Plus Ultra",
        escale="Nonstop", duree_min=730, duree_fmt="12h10", nb_escales=0,
    )
    base.update(overrides)
    return FlightOffer(**base)


def test_panel_fields_survive_a_csv_round_trip(tmp_path):
    path = tmp_path / "offers.csv"
    offer = _offer(
        prix_reservable=571.0,
        vendeur="lastminute.com",
        booking_options="*Plus Ultra:676;lastminute.com:571",
        baggage_penalty=70.0,
        baggage_detail="MAD→LIM:cabine=1,soute=0",
    )
    save_flights_to_csv([offer], str(path))
    (reloaded,) = load_flights_from_csv(str(path))

    assert reloaded.prix_reservable == 571.0
    assert reloaded.vendeur == "lastminute.com"
    assert reloaded.booking_options == "*Plus Ultra:676;lastminute.com:571"
    assert reloaded.baggage_penalty == 70.0
    assert reloaded.baggage_detail == "MAD→LIM:cabine=1,soute=0"


def test_panel_fields_are_floats_not_strings_after_reload(tmp_path):
    """Sans conversion, prix_reservable reviendrait en str et toute comparaison
    de prix lèverait TypeError au classement."""
    path = tmp_path / "offers.csv"
    save_flights_to_csv([_offer(prix_reservable=571.0, baggage_penalty=70.0)], str(path))
    (reloaded,) = load_flights_from_csv(str(path))
    assert isinstance(reloaded.prix_reservable, float)
    assert isinstance(reloaded.baggage_penalty, float)


def test_a_csv_written_before_these_columns_still_loads(tmp_path):
    """Rétrocompatibilité : les CSV antérieurs doivent rester lisibles, comme
    pour `arrival_transport_cost` à son introduction."""
    path = tmp_path / "legacy.csv"
    path.write_text(
        "source,depart_date,depart_jour,retour_date,retour_jour,nuits,"
        "from_airport,to_airport,prix_billet,transport_cost,"
        "arrival_transport_cost,prix_total,prix_str,compagnies,escale,"
        "duree_min,duree_fmt,nb_escales,depart_h,arrivee_h,j_plus,is_best,"
        "self_transfer,booking_url,tendance,legs_detail,score\n"
        "google_flights,2027-04-28,Wed,2027-05-21,Fri,23,MAD,LIM,676.0,0,0,"
        "676.0,€676,Plus Ultra,Nonstop,730,12h10,0,,,,False,False,,,,676.0\n",
        encoding="utf-8",
    )
    (reloaded,) = load_flights_from_csv(str(path))
    assert reloaded.prix_reservable == 0.0
    assert reloaded.vendeur == ""
    assert reloaded.baggage_penalty == 0.0
```

- [ ] **Step 2: Lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_booking_parsers.py tests/test_offer_persistence.py -v`
Expected: FAIL — `ImportError: cannot import name 'format_booking_options'` puis
`TypeError: FlightOffer.__init__() got an unexpected keyword argument 'prix_reservable'`

- [ ] **Step 3: Écrire la sérialisation dans `scrapers/booking_panel.py`**

```python
#: Marque la ligne de la compagnie dans `booking_options`. Sans elle,
#: `is_airline` se perdrait à la relecture et la compagnie passerait pour une OTA.
_AIRLINE_MARK = "*"
_VENDOR_SEP = ";"
_TICKET_SEP = " | "


def format_booking_options(tickets: Sequence[Sequence[BookingOption]]) -> str:
    """Sérialise les vendeurs de plusieurs billets en un champ CSV.

    Les prix du panneau sont des euros entiers (le parseur ne capte pas de
    décimales), donc `:.0f` est sans perte.
    """
    def one(option: BookingOption) -> str:
        mark = _AIRLINE_MARK if option.is_airline else ""
        return f"{mark}{option.vendor}:{option.price:.0f}"

    return _TICKET_SEP.join(
        _VENDOR_SEP.join(one(option) for option in ticket) for ticket in tickets
    )


def parse_booking_options_field(raw: str) -> tuple[tuple[BookingOption, ...], ...]:
    """Inverse de `format_booking_options`. Testé en round-trip."""
    if not raw:
        return ()

    tickets: list[tuple[BookingOption, ...]] = []
    for chunk in raw.split(_TICKET_SEP):
        options: list[BookingOption] = []
        for item in chunk.split(_VENDOR_SEP):
            if not item:
                continue
            # rpartition : le prix est à droite, et un nom de vendeur pourrait
            # théoriquement contenir « : ».
            vendor, _, price = item.rpartition(":")
            is_airline = vendor.startswith(_AIRLINE_MARK)
            options.append(BookingOption(
                vendor=vendor[len(_AIRLINE_MARK):] if is_airline else vendor,
                price=float(price),
                is_airline=is_airline,
            ))
        tickets.append(tuple(options))
    return tuple(tickets)


_LEG_SEP = ","


def format_segment_refs(tickets: Sequence[Sequence[SegmentRef]]) -> str:
    """Sérialise les segments en reprenant le format de Google.

    Un tronçon porte exactement UN segment : la v1 ne traite que les vols
    directs. Deux segments dans un même tronçon se reliraient comme deux
    tronçons, et l'enrichissement compterait les bagages de travers.
    """
    return _TICKET_SEP.join(
        _LEG_SEP.join(
            f"{s.from_iata}-{s.to_iata}-{s.carrier}-{s.number}"
            f"-{s.date.replace('-', '')}"
            for s in ticket
        )
        for ticket in tickets
    )


def parse_segment_refs_field(raw: str) -> tuple[tuple[SegmentRef, ...], ...]:
    """Inverse de `format_segment_refs`. Testé en round-trip."""
    if not raw:
        return ()

    tickets: list[tuple[SegmentRef, ...]] = []
    for chunk in raw.split(_TICKET_SEP):
        segments: list[SegmentRef] = []
        for item in chunk.split(_LEG_SEP):
            if not item:
                continue
            frm, to, carrier, number, yyyymmdd = item.split("-")
            segments.append(SegmentRef(
                from_iata=frm, to_iata=to, carrier=carrier, number=number,
                date=f"{yyyymmdd[:4]}-{yyyymmdd[4:6]}-{yyyymmdd[6:]}",
            ))
        tickets.append(tuple(segments))
    return tuple(tickets)
```

- [ ] **Step 4: Ajouter les champs dans `models.py`**

Dans `FlightOffer`, juste avant `score: float = 0.0` :

```python
    # ─── Panneau de réservation (Phase 4) ───
    # `prix_billet` conserve TOUJOURS le prix affiché par Google : l'écart avec
    # `prix_reservable` est ce qui rend la remise OTA auditable, et il alimente
    # le garde-fou de la coupe au top-N.
    # `segments` porte de quoi reconstruire le tfs : le patch attache les
    # segments aux objets Flight, mais ceux-ci sont jetés à la construction de
    # l'offre. Sans ce champ, l'enrichissement n'aurait rien à épingler.
    segments: str = ""
    prix_reservable: float = 0.0
    vendeur: str = ""
    booking_options: str = ""
    baggage_penalty: float = 0.0
    baggage_detail: str = ""
```

Et dans `load_flights_from_csv`, juste après la ligne
`row["arrival_transport_cost"] = int(row.get("arrival_transport_cost", 0))` :

```python
            # `or 0.0` couvre deux cas distincts : colonne absente (CSV
            # antérieur à Phase 4) et colonne présente mais vide.
            row["prix_reservable"] = float(row.get("prix_reservable") or 0.0)
            row["baggage_penalty"] = float(row.get("baggage_penalty") or 0.0)
            row["vendeur"] = row.get("vendeur", "")
            row["booking_options"] = row.get("booking_options", "")
            row["baggage_detail"] = row.get("baggage_detail", "")
            row["segments"] = row.get("segments", "")
```

- [ ] **Step 5: Lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_booking_parsers.py tests/test_offer_persistence.py -v`
Expected: PASS

- [ ] **Step 6: Lancer toute la suite**

Run: `uv run pytest -q`
Expected: PASS — aucune régression. `save_flights_to_csv` déduit ses colonnes de
`asdict(flights[0]).keys()`, donc les nouveaux champs sont écrits sans
modification.

- [ ] **Step 7: Vérifier que les tests ne sont pas vides**

```bash
# Retirer la marque de compagnie
sed -i 's/_AIRLINE_MARK = "\*"/_AIRLINE_MARK = ""/' scrapers/booking_panel.py
uv run pytest tests/test_booking_parsers.py -q   # doit ÉCHOUER
git checkout scrapers/booking_panel.py

# Retirer la conversion en float
sed -i 's/row\["prix_reservable"\] = float(row.get("prix_reservable") or 0.0)/row["prix_reservable"] = row.get("prix_reservable", 0.0)/' models.py
uv run pytest tests/test_offer_persistence.py -q   # doit ÉCHOUER
git checkout models.py
```

- [ ] **Step 8: Commit**

```bash
git add scrapers/booking_panel.py models.py tests/test_booking_parsers.py tests/test_offer_persistence.py
git commit -m "feat(booking): sérialisation des vendeurs et persistance CSV"
```

---

## Task 7: Brancher la pénalité sur le score

**Files:**
- Modify: `utils.py:127-145`
- Test: `tests/test_score_baggage.py`

**Interfaces:**
- Consumes: `compute_baggage_penalty` (Task 5).
- Produces: `calculate_score(..., baggage_penalty: float = 0.0)`.

**Contrainte de non-régression.** Trois sites d'appel existent déjà :
`scrapers/fast_flights_scraper.py:250`, `scrapers/fast_flights_scraper.py:320`,
`scrapers/self_transfer_builder.py:299`. Le paramètre a une valeur par défaut
neutre **précisément** pour qu'aucun n'ait à changer dans cette tâche : la
pénalité n'apparaît que là où un panneau a été lu. Ne pas les modifier ici.

- [ ] **Step 1: Écrire les tests qui échouent**

```python
"""La pénalité bagage entre dans le score comme un coût parmi les autres."""
from utils import calculate_score


def test_baggage_penalty_adds_to_the_score():
    without = calculate_score(571, 730, 0, "MAD", "LIM")
    with_bag = calculate_score(571, 730, 0, "MAD", "LIM", baggage_penalty=70.0)
    assert with_bag - without == 70.0


def test_baggage_penalty_defaults_to_neutral():
    """Les 3 sites d'appel existants n'ont pas à changer."""
    assert (
        calculate_score(571, 730, 0, "MAD", "LIM")
        == calculate_score(571, 730, 0, "MAD", "LIM", baggage_penalty=0.0)
    )


def test_baggage_penalty_does_not_disturb_an_infinite_price():
    """Un prix infini court-circuite avant tout calcul de coût."""
    assert calculate_score(
        float("inf"), 730, 0, "MAD", "LIM", baggage_penalty=70.0
    ) == float("inf")


def test_a_cheaper_flight_without_baggage_can_lose_to_a_dearer_one_with_it():
    """Le cas qui justifie toute la Phase 4.

    571 € soute incluse contre 560 € sans soute : à franchise équivalente, le
    second coûte en réalité 630 €. Comparer les prix nus les classerait à
    l'envers.
    """
    with_bag = calculate_score(571, 730, 0, "MAD", "LIM", baggage_penalty=0.0)
    without_bag = calculate_score(560, 730, 0, "MAD", "LIM", baggage_penalty=70.0)
    assert with_bag < without_bag
```

- [ ] **Step 2: Lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_score_baggage.py -v`
Expected: FAIL — `TypeError: calculate_score() got an unexpected keyword argument 'baggage_penalty'`

- [ ] **Step 3: Modifier `calculate_score` dans `utils.py`**

Remplacer la signature et le `return` :

```python
def calculate_score(
    prix: float, duree_min: int, escales: int,
    dep_airport: str, arrival_airport: str = None,
    self_transfer: bool = False,
    baggage_penalty: float = 0.0,
) -> float:
    """Coût généralisé, tout en euros.

    `prix` reçoit le prix RÉSERVABLE dès qu'un panneau a été lu, sinon le prix
    affiché par Google. `baggage_penalty` est déjà sommée sur les directions de
    l'offre par `compute_baggage_penalty` — ici c'est un coût de plus, au même
    titre que `transport_cost`. Sa valeur par défaut neutre est ce qui permet
    aux sites d'appel antérieurs à Phase 4 de rester inchangés.
    """
    if prix == float('inf'):
        return float('inf')

    duree_h = duree_min / 60

    duree_penalty = max(0, (duree_h - DURATION_REFERENCE_HOURS) * COST_PER_HOUR_OVER_REF)
    escale_penalty = max(0, escales - 1) * COST_PER_EXTRA_STOP
    transport_cost = get_transport_cost(dep_airport)
    arrival_cost = get_arrival_transport_cost(arrival_airport) if arrival_airport else 0
    self_transfer_pen = SELF_TRANSFER_PENALTY if self_transfer else 0

    return (
        prix + duree_penalty + escale_penalty +
        transport_cost + arrival_cost + self_transfer_pen +
        baggage_penalty
    )
```

- [ ] **Step 4: Lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_score_baggage.py -v`
Expected: PASS, 4 tests

- [ ] **Step 5: Lancer toute la suite**

Run: `uv run pytest -q`
Expected: PASS — aucune régression sur les 3 sites d'appel existants.

- [ ] **Step 6: Vérifier que le test n'est pas vide**

```bash
# Ne plus ajouter la pénalité
sed -i 's/        baggage_penalty$/        0.0  # mutation/' utils.py
uv run pytest tests/test_score_baggage.py -q   # doit ÉCHOUER
git checkout utils.py
```

- [ ] **Step 7: Commit**

```bash
git add utils.py tests/test_score_baggage.py
git commit -m "feat(score): la pénalité bagage entre dans le coût généralisé"
```

---

## Task 8: Récupérer le panneau

**Files:**
- Modify: `scrapers/booking_panel.py`
- Test: `tests/test_booking_fetch.py`

**Interfaces:**
- Consumes: `build_tfs`, `TfsLeg`, `SegmentRef` (Task 1), `parse_segment_refs`
  (Task 2), `parse_booking_options` (Task 3), `parse_baggage` (Task 4).
- Produces :
  - `is_pinnable(leg: TfsLeg) -> bool`
  - `ItineraryRow(price: float, segments: tuple[SegmentRef, ...])`
  - `parse_itinerary_rows(html: str) -> tuple[ItineraryRow, ...]`
  - `BookingPanel(options: tuple[BookingOption, ...], baggage: BaggageAllowance)`
  - `PanelResult(panel: BookingPanel | None, stage: str)`
  - `async resolve_return_segments_async(legs, *, locale, fetch) -> tuple[SegmentRef, ...] | None`
  - `async fetch_panel_async(legs, *, trip, locale, fetch) -> PanelResult`
  - `async fetch_html_async(url: str, ready: str) -> str` (le transport réel)
  - `booking_url(tfs, *, locale) -> str`, `search_url(tfs, *, locale) -> str`

**Injection de transport.** `fetch` est une `Callable[[str, str], Awaitable[str]]`
qui reçoit `(url, selecteur_attendu)` et rend le HTML. Le défaut est
`fetch_html_async`, qui fait du vrai réseau. **Aucun test de cette tâche ne
touche le réseau** : ils injectent une fonction qui rend les fixtures.

**Pourquoi `stage` existe.** Pendant la mesure, le parcours par clics échouait
1 fois sur 9 et ne disait pas où. Un `None` muet rend un échec indiagnosticable.
`stage` nomme l'étape : `"ok"`, `"return-segments:empty"`,
`"panel:no-vendors"`, `"panel:exception:TimeoutError"`. L'orchestrateur
(Task 9) les agrège.

**Pourquoi `is_pinnable`.** Google n'expose que le premier segment de chaque
tronçon. Épingler un tronçon à escale produirait **un itinéraire différent de
celui qu'on a classé** — donc un prix qui ne correspond à rien. La v1 refuse
ces offres au lieu de les enrichir faussement.

**Le panneau met du temps à se peupler** : mesuré jusqu'à 12 s après que
l'URL soit devenue `/booking`. D'où l'attente sur un sélecteur, jamais un
`sleep` fixe — c'est ce changement qui avait fait passer la fiabilité de la
mesure de 2/9 à 8/9.

- [ ] **Step 1: Écrire les tests qui échouent**

```python
"""Récupération du panneau, transport injecté — aucun réseau."""
from pathlib import Path

import pytest

from scrapers.booking_panel import (
    BaggageAllowance, BookingOption, ItineraryRow, PanelResult, SegmentRef,
    TfsLeg, booking_url, fetch_panel_async, is_pinnable, parse_itinerary_rows,
    resolve_return_segments_async, search_url,
)

FIXTURES = Path(__file__).parent / "fixtures"
D1, D2 = "2027-04-28", "2027-05-21"

OUT_SEG = SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                     number="301", date=D1)
RET_SEG = SegmentRef(from_iata="LIM", to_iata="MAD", carrier="PU",
                     number="302", date=D2)
OUT_LEG = TfsLeg(date=D1, from_iata="MAD", to_iata="LIM", segments=(OUT_SEG,))
RET_LEG_BARE = TfsLeg(date=D2, from_iata="LIM", to_iata="MAD")


def _fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def _fetcher(*pages):
    """Rend chaque page à tour de rôle, et enregistre les URL demandées."""
    calls = []

    async def fetch(url, ready):
        calls.append((url, ready))
        return pages[len(calls) - 1]

    fetch.calls = calls
    return fetch


# ─── is_pinnable ───

def test_is_pinnable_accepts_a_nonstop_leg():
    assert is_pinnable(OUT_LEG) is True


def test_is_pinnable_rejects_a_leg_without_segments():
    assert is_pinnable(RET_LEG_BARE) is False


def test_is_pinnable_rejects_a_leg_whose_segments_stop_short():
    """Google n'expose que le 1er segment d'un tronçon à escale : épingler
    CDG→AMS au lieu de CDG→LIM donnerait le prix d'un AUTRE voyage."""
    partial = TfsLeg(
        date=D1, from_iata="CDG", to_iata="LIM",
        segments=(SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                             number="1340", date=D1),),
    )
    assert is_pinnable(partial) is False


# ─── URL ───

def test_booking_url_carries_the_tfs_and_the_pinned_locale():
    url = booking_url("ABC", locale="en-US")
    assert url.startswith("https://www.google.com/travel/flights/booking?")
    assert "tfs=ABC" in url
    assert "hl=en-US" in url
    assert "curr=EUR" in url


def test_search_and_booking_urls_target_different_endpoints():
    assert "/search?" in search_url("ABC", locale="en-US")
    assert "/booking?" in booking_url("ABC", locale="en-US")


# ─── parse_itinerary_rows ───

def test_parse_itinerary_rows_reads_prices_and_segments():
    rows = parse_itinerary_rows(_fixture("google_flights_segments.html"))
    assert [r.price for r in rows] == [704.0, 706.0, 789.0]
    assert rows[2].segments == (
        SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                   number="500", date="2026-11-20"),
    )


def test_parse_itinerary_rows_is_empty_without_rows():
    assert parse_itinerary_rows("<div>rien</div>") == ()


# ─── resolve_return_segments_async ───

async def test_resolve_return_segments_reads_the_pinned_return():
    fetch = _fetcher(_fixture("booking_return_options.html"))
    segments = await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US", fetch=fetch
    )
    assert segments == (RET_SEG,)


async def test_resolve_return_segments_queries_the_search_endpoint():
    """L'étape d'épinglage interroge /search, pas /booking : un tfs à tronçon
    nu sur /booking rend une page vide."""
    fetch = _fetcher(_fixture("booking_return_options.html"))
    await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US", fetch=fetch
    )
    (url, _ready), = fetch.calls
    assert "/search?" in url


async def test_resolve_return_segments_picks_the_cheapest_row():
    """Quand plusieurs retours existent, on retient le moins cher.

    Le moins cher est volontairement au MILIEU : prendre la ligne 0
    renverrait 900 et le test échouerait.
    """
    html = """
    <div jsname="IWWDBc"><ul class="Rk10dc">
      <li class="pIav2d"><div class="YMlIz FpEdX">€900</div>
        <div data-travelimpactmodelwebsiteurl="x?itinerary=LIM-MAD-PU-900-20270521"></div></li>
      <li class="pIav2d"><div class="YMlIz FpEdX">€400</div>
        <div data-travelimpactmodelwebsiteurl="x?itinerary=LIM-MAD-PU-400-20270521"></div></li>
      <li class="pIav2d"><div class="YMlIz FpEdX">€700</div>
        <div data-travelimpactmodelwebsiteurl="x?itinerary=LIM-MAD-PU-700-20270521"></div></li>
    </ul></div>
    """
    segments = await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US", fetch=_fetcher(html)
    )
    assert segments[0].number == "400"


async def test_resolve_return_segments_returns_none_when_no_row():
    segments = await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US", fetch=_fetcher("<div></div>")
    )
    assert segments is None


# ─── fetch_panel_async ───

async def test_fetch_panel_reads_vendors_and_baggage():
    result = await fetch_panel_async(
        [OUT_LEG, TfsLeg(date=D2, from_iata="LIM", to_iata="MAD", segments=(RET_SEG,))],
        trip="round-trip", locale="en-US",
        fetch=_fetcher(_fixture("booking_panel_vendors.html")),
    )
    assert result.stage == "ok"
    assert result.panel.options[1] == BookingOption(
        vendor="lastminute.com", price=571.0, is_airline=False
    )
    assert result.panel.baggage == BaggageAllowance(
        carry_on=1, checked=1, raw=result.panel.baggage.raw
    )


async def test_fetch_panel_names_the_stage_when_no_vendor_is_rendered():
    """Un None muet rendrait l'échec indiagnosticable."""
    result = await fetch_panel_async(
        [OUT_LEG], trip="one-way", locale="en-US", fetch=_fetcher("<div></div>")
    )
    assert result.panel is None
    assert result.stage == "panel:no-vendors"


async def test_fetch_panel_names_the_exception_type():
    async def exploding(url, ready):
        raise TimeoutError("panneau jamais peuplé")

    result = await fetch_panel_async(
        [OUT_LEG], trip="one-way", locale="en-US", fetch=exploding
    )
    assert result.panel is None
    assert result.stage == "panel:exception:TimeoutError"


async def test_fetch_panel_distinguishes_its_two_failure_modes():
    """« aucun vendeur » et « exception » sont des causes distinctes : les
    confondre masquerait un changement de DOM derrière un problème réseau."""
    empty = await fetch_panel_async(
        [OUT_LEG], trip="one-way", locale="en-US", fetch=_fetcher("<div></div>")
    )

    async def exploding(url, ready):
        raise TimeoutError("boom")

    crashed = await fetch_panel_async(
        [OUT_LEG], trip="one-way", locale="en-US", fetch=exploding
    )
    assert empty.stage != crashed.stage


async def test_fetch_panel_queries_the_booking_endpoint():
    fetch = _fetcher(_fixture("booking_panel_vendors.html"))
    await fetch_panel_async([OUT_LEG], trip="one-way", locale="en-US", fetch=fetch)
    (url, ready), = fetch.calls
    assert "/booking?" in url
    assert "gN1nAc" in ready
```

- [ ] **Step 2: Lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_booking_fetch.py -v`
Expected: FAIL — `ImportError: cannot import name 'is_pinnable'`

- [ ] **Step 3: Écrire l'implémentation**

À ajouter dans `scrapers/booking_panel.py` :

```python
import asyncio
from collections.abc import Awaitable, Callable

_BOOKING_ENDPOINT = "https://www.google.com/travel/flights/booking"
_SEARCH_ENDPOINT = "https://www.google.com/travel/flights/search"

#: Le panneau est peuplé quand au moins une ligne vendeur existe. Mesuré
#: jusqu'à 12 s après l'arrivée sur /booking : attendre ce sélecteur plutôt
#: que dormir est ce qui avait fait passer la fiabilité de 2/9 à 8/9.
PANEL_READY = "div.UUyzUc div.gN1nAc"
ROWS_READY = "li.pIav2d"


def _url(endpoint: str, tfs: str, *, locale: str) -> str:
    return f"{endpoint}?tfs={tfs}&hl={locale}&gl=FR&curr=EUR"


def booking_url(tfs: str, *, locale: str) -> str:
    return _url(_BOOKING_ENDPOINT, tfs, locale=locale)


def search_url(tfs: str, *, locale: str) -> str:
    return _url(_SEARCH_ENDPOINT, tfs, locale=locale)


def is_pinnable(leg: TfsLeg) -> bool:
    """Vrai si les segments couvrent le tronçon de bout en bout.

    Google n'expose que le premier segment de chaque tronçon : un tronçon à
    escale est donc décrit partiellement. L'épingler produirait un itinéraire
    DIFFÉRENT de celui qu'on a classé, et donc un prix sans rapport. La v1
    refuse ces offres plutôt que de les enrichir faussement.
    """
    if not leg.segments:
        return False
    return (
        leg.segments[0].from_iata == leg.from_iata
        and leg.segments[-1].to_iata == leg.to_iata
    )


@dataclass(frozen=True)
class ItineraryRow:
    """Une ligne de résultats : son prix affiché et ses segments connus."""
    price: float
    segments: tuple[SegmentRef, ...]


def parse_itinerary_rows(html: str) -> tuple[ItineraryRow, ...]:
    """Lignes d'une page de résultats, avec prix et segments.

    Sert à choisir le retour le moins cher après épinglage de l'aller.
    """
    rows: list[ItineraryRow] = []
    for node in LexborHTMLParser(html).css("li.pIav2d"):
        price_node = node.css_first(".YMlIz.FpEdX")
        if price_node is None:
            continue
        match = _PRICE_RE.search(_collapse(price_node.text()))
        if match is None:
            continue
        rows.append(ItineraryRow(
            price=float(match.group(1).replace(",", "")),
            segments=parse_segment_refs(node.html or ""),
        ))
    return tuple(rows)


@dataclass(frozen=True)
class BookingPanel:
    options: tuple[BookingOption, ...]
    baggage: BaggageAllowance

    @property
    def cheapest(self) -> BookingOption:
        """La ligne la moins chère — PAS la première, qui est la compagnie."""
        return min(self.options, key=lambda option: option.price)


@dataclass(frozen=True)
class PanelResult:
    """`stage` nomme l'étape atteinte : « ok » ou la cause de l'échec.

    Un `None` muet rendrait un échec indiagnosticable — c'est exactement le
    problème qu'avait le parcours par clics, qui échouait 1 fois sur 9 sans
    jamais dire où.
    """
    panel: BookingPanel | None
    stage: str


Fetcher = Callable[[str, str], Awaitable[str]]


async def fetch_html_async(url: str, ready: str) -> str:
    """Transport réel : charge `url` et rend le HTML dès que `ready` apparaît.

    Reprend la configuration anti-détection de `fast_flights_patch` : flag
    AutomationControlled, playwright-stealth, cookies de consentement RGPD.
    """
    from playwright.async_api import async_playwright
    from playwright_stealth import Stealth

    from fast_flights_patch import REALISTIC_UA

    stealth = Stealth()
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            args=["--disable-blink-features=AutomationControlled"],
        )
        try:
            context = await browser.new_context(
                locale="en-US", timezone_id="Europe/Paris",
                user_agent=REALISTIC_UA,
            )
            await stealth.apply_stealth_async(context)
            await context.add_cookies([
                {"name": "CONSENT",
                 "value": "YES+cb.20210720-07-p0.en+FX+410",
                 "domain": ".google.com", "path": "/"},
                {"name": "SOCS",
                 "value": "CAESEwgDEgk0ODE3Nzk3MjQaAmVuIAEaBgiA_LyaBg",
                 "domain": ".google.com", "path": "/"},
            ])
            page = await context.new_page()
            await page.goto(url, timeout=45000)
            await page.locator(ready).first.wait_for(timeout=30000)
            return await page.content()
        finally:
            await browser.close()


async def resolve_return_segments_async(
    legs: Sequence[TfsLeg], *, locale: str, fetch: Fetcher = fetch_html_async,
) -> tuple[SegmentRef, ...] | None:
    """Découvre les segments du retour en n'épinglant que l'aller.

    Une page de résultats n'expose que les segments de l'aller. Un `tfs` dont
    seul l'aller porte un `Segment` rend la liste des retours — c'est ainsi
    qu'on obtient le numéro de vol du retour sans aucun clic.

    Quand plusieurs retours existent, on retient le moins cher : c'est déjà
    l'hypothèse du prix que Google affiche sur la ligne aller.
    """
    tfs = build_tfs(legs, trip="round-trip")
    html = await fetch(search_url(tfs, locale=locale), ROWS_READY)
    rows = [row for row in parse_itinerary_rows(html) if row.segments]
    if not rows:
        return None
    return min(rows, key=lambda row: row.price).segments


async def fetch_panel_async(
    legs: Sequence[TfsLeg], *, trip: str, locale: str,
    fetch: Fetcher = fetch_html_async,
) -> PanelResult:
    """Lit le panneau de réservation d'un itinéraire entièrement épinglé."""
    tfs = build_tfs(legs, trip=trip)
    try:
        html = await fetch(booking_url(tfs, locale=locale), PANEL_READY)
    except Exception as e:
        return PanelResult(panel=None, stage=f"panel:exception:{type(e).__name__}")

    options = parse_booking_options(html)
    if not options:
        return PanelResult(panel=None, stage="panel:no-vendors")
    return PanelResult(
        panel=BookingPanel(options=options, baggage=parse_baggage(html)),
        stage="ok",
    )
```

- [ ] **Step 4: Lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_booking_fetch.py -v`
Expected: PASS, 16 tests

- [ ] **Step 5: Vérifier qu'aucun test ne touche le réseau**

```bash
# Couper le réseau du processus de test n'est pas portable : on vérifie plutôt
# que le transport réel n'est jamais atteint.
grep -n "fetch_html_async" tests/test_booking_fetch.py
# Attendu : AUCUNE occurrence. Chaque appel passe fetch=... explicitement.
```

- [ ] **Step 6: Vérifier que les tests ne sont pas vides**

```bash
# Prendre la première ligne au lieu de la moins chère
sed -i 's/return min(rows, key=lambda row: row.price).segments/return rows[0].segments/' scrapers/booking_panel.py
uv run pytest tests/test_booking_fetch.py -q   # doit ÉCHOUER
git checkout scrapers/booking_panel.py

# Confondre les deux modes d'échec
sed -i 's/stage="panel:no-vendors"/stage="panel:exception:TimeoutError"/' scrapers/booking_panel.py
uv run pytest tests/test_booking_fetch.py -q   # doit ÉCHOUER
git checkout scrapers/booking_panel.py

# Accepter un tronçon à escale
sed -i 's/        and leg.segments\[-1\].to_iata == leg.to_iata/        and True/' scrapers/booking_panel.py
uv run pytest tests/test_booking_fetch.py -q   # doit ÉCHOUER
git checkout scrapers/booking_panel.py
```

- [ ] **Step 7: Commit**

```bash
git add scrapers/booking_panel.py tests/test_booking_fetch.py
git commit -m "feat(booking): récupération du panneau en deux fetchs adressables"
```

---

## Task 9: Décisions pures de l'enrichissement

**Files:**
- Create: `scrapers/booking_enrichment.py`
- Test: `tests/test_booking_enrichment.py`

**Interfaces:**
- Consumes: `TfsLeg`, `SegmentRef`, `is_pinnable`, `format_segment_refs`,
  `parse_segment_refs_field`, `BookingPanel`, `BaggageAllowance`,
  `format_booking_options` (Tasks 1-8) ; `compute_baggage_penalty` (Task 5) ;
  `calculate_score` (Task 7).
- Produces :
  - `Ticket(legs: tuple[TfsLeg, ...], trip: str, directions: int)`
  - `outbound_segments_field(leg: TfsLeg) -> str`
  - `self_transfer_segments_field(legs: Sequence[TfsLeg]) -> str`
  - `tickets_for_offer(offer: FlightOffer) -> tuple[Ticket, ...]`
  - `select_finalists(offers, top_n) -> tuple[list[FlightOffer], list[FlightOffer]]`
  - `max_observed_discount(offers: Sequence[FlightOffer]) -> float`
  - `cut_may_have_excluded(finalists, rest, discount) -> FlightOffer | None`
  - `apply_panels(offer, panels: Sequence[BookingPanel], requirement) -> FlightOffer`

**Ce que l'offre connaît, et ce qu'elle ignore.** Une page de résultats
n'expose que les segments de l'**aller**. Au moment où l'offre est construite,
le numéro de vol du retour n'existe donc nulle part : il ne sera découvert qu'à
l'étape d'épinglage, pendant l'enrichissement (Task 10). D'où deux formes
distinctes, et non une fonction générique :

| Type d'offre | `offer.segments` contient | Épinglage nécessaire |
|---|---|---|
| Aller-retour classique | l'aller seul | oui, pour découvrir le retour |
| Self-transfer | les 4 tronçons one-way | non, chacun est complet |

**Où vérifier l'épinglabilité.** Google n'expose que le premier segment de
chaque tronçon. Un CDG→LIM via AMS ne livre que `CDG-AMS-AF-1340`. Sérialisé
tel quel puis relu, ce segment décrirait un tronçon CDG→AMS parfaitement
cohérent — et `is_pinnable` le validerait à tort, parce qu'il aurait perdu la
mémoire de la vraie destination.

La vérification doit donc avoir lieu **à la sérialisation**, seul endroit où
les vrais points extrêmes sont encore connus. Les deux fonctions rendent `""`
dès qu'un tronçon n'est pas épinglable. Un `offer.segments` vide signifie alors
exactement « non enrichissable », et `tickets_for_offer` n'a rien à revalider.

**Le garde-fou de la coupe.** La coupe se fait sur le prix affiché, l'ordre
final sur le prix réservable. Une offre juste sous la coupe pourrait donc
remonter. `D_max` est la plus forte remise **effectivement observée** dans ce
run, pas une valeur câblée. Les mesures connues donnent 14,4 % à 15,5 %.

- [ ] **Step 1: Écrire les tests qui échouent**

```python
"""Décisions pures de l'enrichissement — aucun réseau."""
from models import FlightOffer
from scrapers.booking_enrichment import (
    Ticket, apply_panels, cut_may_have_excluded, max_observed_discount,
    outbound_segments_field, select_finalists, self_transfer_segments_field,
    tickets_for_offer,
)
from scrapers.booking_panel import (
    BaggageAllowance, BookingOption, BookingPanel, SegmentRef, TfsLeg,
)

D1, D2 = "2027-04-28", "2027-05-21"
OUT_SEG = SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                     number="301", date=D1)
RET_SEG = SegmentRef(from_iata="LIM", to_iata="MAD", carrier="PU",
                     number="302", date=D2)
OUT_LEG = TfsLeg(date=D1, from_iata="MAD", to_iata="LIM", segments=(OUT_SEG,))
RET_LEG = TfsLeg(date=D2, from_iata="LIM", to_iata="MAD", segments=(RET_SEG,))

INCLUDED = BaggageAllowance(carry_on=1, checked=1, raw="1 free carry-on1st checked bag free")
NO_CHECKED = BaggageAllowance(carry_on=1, checked=0, raw="no checked bag")

PANEL = BookingPanel(
    options=(
        BookingOption(vendor="Plus Ultra", price=676.0, is_airline=True),
        BookingOption(vendor="lastminute.com", price=571.0, is_airline=False),
    ),
    baggage=INCLUDED,
)


def offer(**overrides):
    base = dict(
        source="google_flights", depart_date=D1, depart_jour="Wed",
        retour_date=D2, retour_jour="Fri", nuits=23,
        from_airport="MAD", to_airport="LIM",
        prix_billet=676.0, transport_cost=0, arrival_transport_cost=0,
        prix_total=676.0, prix_str="€676", compagnies="Plus Ultra",
        escale="Nonstop", duree_min=730, duree_fmt="12h10", nb_escales=0,
        score=676.0,
    )
    base.update(overrides)
    return FlightOffer(**base)


# ─── sérialisation gardée ───

PARTIAL_LEG = TfsLeg(
    date=D1, from_iata="CDG", to_iata="LIM",
    segments=(SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                         number="1340", date=D1),),
)
VY_OUT = TfsLeg(date=D1, from_iata="CDG", to_iata="MAD",
                segments=(SegmentRef(from_iata="CDG", to_iata="MAD", carrier="VY",
                                     number="8472", date=D1),))
VY_BACK = TfsLeg(date=D2, from_iata="MAD", to_iata="CDG",
                 segments=(SegmentRef(from_iata="MAD", to_iata="CDG", carrier="VY",
                                      number="8473", date=D2),))


def test_outbound_segments_field_serialises_a_nonstop_leg():
    assert outbound_segments_field(OUT_LEG) == "MAD-LIM-PU-301-20270428"


def test_outbound_segments_field_is_empty_when_the_leg_stops_short():
    # Le coeur du probleme : un CDG->LIM via AMS ne livre que CDG-AMS.
    # Serialise, ce segment se relirait comme un troncon CDG->AMS coherent, et
    # is_pinnable le validerait a tort. On refuse donc ICI, la ou la vraie
    # destination est encore connue.
    assert outbound_segments_field(PARTIAL_LEG) == ""


def test_outbound_segments_field_is_empty_without_any_segment():
    assert outbound_segments_field(TfsLeg(date=D1, from_iata="MAD", to_iata="LIM")) == ""


def test_self_transfer_segments_field_makes_one_ticket_per_leg():
    assert self_transfer_segments_field([VY_OUT, OUT_LEG, RET_LEG, VY_BACK]) == (
        "CDG-MAD-VY-8472-20270428 | MAD-LIM-PU-301-20270428"
        " | LIM-MAD-PU-302-20270521 | MAD-CDG-VY-8473-20270521"
    )


def test_self_transfer_segments_field_rejects_everything_if_one_leg_fails():
    # Enrichir une partie seulement donnerait un prix qui ne correspond a
    # aucun voyage reel.
    assert self_transfer_segments_field([VY_OUT, PARTIAL_LEG]) == ""


# ─── décomposition en billets ───

def test_a_round_trip_offer_yields_one_ticket_with_the_return_left_bare():
    # L offre ne connait que son aller : le retour est construit depuis ses
    # propres champs, non epingle, pour que Task 10 le decouvre.
    tickets = tickets_for_offer(offer(segments=outbound_segments_field(OUT_LEG)))
    assert len(tickets) == 1
    assert tickets[0].trip == "round-trip"
    assert tickets[0].directions == 2
    assert tickets[0].legs[0].segments == (OUT_SEG,)
    assert tickets[0].legs[1].segments == ()
    assert tickets[0].legs[1].from_iata == "LIM"
    assert tickets[0].legs[1].to_iata == "MAD"
    assert tickets[0].legs[1].date == D2


def test_a_self_transfer_offer_yields_four_fully_pinned_one_way_tickets():
    # Quatre billets d une direction chacun : c est ce qui fait payer la soute
    # quatre fois. Et aucun n a besoin d epinglage, chacun etant complet.
    field = self_transfer_segments_field([VY_OUT, OUT_LEG, RET_LEG, VY_BACK])
    tickets = tickets_for_offer(offer(segments=field, self_transfer=True))
    assert len(tickets) == 4
    assert [t.trip for t in tickets] == ["one-way"] * 4
    assert [t.directions for t in tickets] == [1, 1, 1, 1]
    assert all(t.legs[0].segments for t in tickets)


def test_tickets_for_offer_is_empty_without_segments():
    assert tickets_for_offer(offer(segments="")) == ()


# ─── coupe au top-N ───

def test_select_finalists_cuts_on_score():
    offers = [offer(score=s, prix_billet=s) for s in (900, 700, 800, 600)]
    finalists, rest = select_finalists(offers, top_n=2)
    assert [o.score for o in finalists] == [600, 700]
    assert [o.score for o in rest] == [800, 900]


def test_select_finalists_handles_fewer_offers_than_the_cut():
    finalists, rest = select_finalists([offer(score=600)], top_n=25)
    assert len(finalists) == 1
    assert rest == []


# ─── D_max et garde-fou ───

def test_max_observed_discount_is_measured_not_assumed():
    offers = [
        offer(prix_billet=676.0, prix_reservable=571.0),   # 15,5 %
        offer(prix_billet=700.0, prix_reservable=700.0),   # 0 %
    ]
    assert round(max_observed_discount(offers), 3) == round((676 - 571) / 676, 3)


def test_max_observed_discount_ignores_unenriched_offers():
    """prix_reservable à 0 signifie « pas de panneau lu », pas « gratuit »."""
    assert max_observed_discount([offer(prix_billet=676.0, prix_reservable=0.0)]) == 0.0


def test_cut_names_the_offer_that_could_have_won():
    """Le rang N+1 à 650 € affiché, remisé de 15,5 %, tombe à 549 € — sous les
    571 € du meilleur enrichi. Il faut le dire, pas le taire."""
    finalists = [offer(score=571.0, prix_reservable=571.0, prix_billet=676.0)]
    rest = [offer(score=650.0, prix_billet=650.0, compagnies="LEVEL")]
    excluded = cut_may_have_excluded(finalists, rest, discount=0.155)
    assert excluded is not None
    assert excluded.compagnies == "LEVEL"


def test_cut_stays_silent_when_no_offer_could_have_won():
    finalists = [offer(score=571.0, prix_reservable=571.0, prix_billet=676.0)]
    rest = [offer(score=1200.0, prix_billet=1200.0)]
    assert cut_may_have_excluded(finalists, rest, discount=0.155) is None


def test_cut_is_silent_without_any_remaining_offer():
    finalists = [offer(score=571.0, prix_reservable=571.0)]
    assert cut_may_have_excluded(finalists, [], discount=0.155) is None


# ─── application d'un panneau ───

def test_apply_panels_takes_the_cheapest_vendor_not_the_first_row():
    """Le piège mesuré : la ligne 0 est la compagnie, à 676 € contre 571 €."""
    enriched = apply_panels(offer(), [PANEL], requirement="checked")
    assert enriched.prix_reservable == 571.0
    assert enriched.vendeur == "lastminute.com"


def test_apply_panels_keeps_the_displayed_price_auditable():
    enriched = apply_panels(offer(prix_billet=676.0), [PANEL], requirement="checked")
    assert enriched.prix_billet == 676.0
    assert enriched.prix_reservable == 571.0


def test_apply_panels_sums_the_price_over_several_tickets():
    """Un self-transfer paie chaque billet — et décroche une remise sur chacun."""
    cheap = BookingPanel(
        options=(BookingOption(vendor="Kiwi.com", price=120.0, is_airline=False),),
        baggage=INCLUDED,
    )
    enriched = apply_panels(offer(), [PANEL, cheap], requirement="checked")
    assert enriched.prix_reservable == 691.0
    assert enriched.vendeur == "lastminute.com + Kiwi.com"


def test_apply_panels_rescoring_uses_the_bookable_price():
    enriched = apply_panels(offer(score=676.0), [PANEL], requirement="checked")
    assert enriched.score < 676.0


def test_apply_panels_charges_the_missing_bag_once_per_direction(monkeypatch):
    import config
    monkeypatch.setattr(config, "BAGGAGE_CHECKED_COST_ONE_WAY", 35)
    panel = BookingPanel(options=PANEL.options, baggage=NO_CHECKED)
    enriched = apply_panels(offer(), [panel], requirement="checked")
    assert enriched.baggage_penalty == 70.0


def test_apply_panels_ignores_the_bag_in_cabin_mode(monkeypatch):
    import config
    monkeypatch.setattr(config, "BAGGAGE_CHECKED_COST_ONE_WAY", 35)
    panel = BookingPanel(options=PANEL.options, baggage=NO_CHECKED)
    enriched = apply_panels(offer(), [panel], requirement="cabin")
    assert enriched.baggage_penalty == 0.0


def test_apply_panels_records_the_vendor_list_for_the_interface():
    enriched = apply_panels(offer(), [PANEL], requirement="checked")
    assert enriched.booking_options == "*Plus Ultra:676;lastminute.com:571"


def test_apply_panels_records_the_baggage_detail_per_ticket():
    enriched = apply_panels(offer(), [PANEL], requirement="checked")
    assert enriched.baggage_detail == "cabine=1,soute=1"


def test_apply_panels_without_any_panel_leaves_the_offer_untouched():
    """Aucun panneau lu : on garde le prix affiché, et on ne pénalise rien."""
    original = offer()
    enriched = apply_panels(original, [], requirement="checked")
    assert enriched.prix_reservable == original.prix_billet
    assert enriched.vendeur == ""
    assert enriched.baggage_penalty == 0.0
```

- [ ] **Step 2: Lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_booking_enrichment.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'scrapers.booking_enrichment'`

- [ ] **Step 3: Écrire l'implémentation**

```python
"""Décisions de l'enrichissement : quoi enrichir, et qu'en conclure.

`booking_panel.py` acquiert et analyse ; ce module décide. Même séparation que
`wiki_network.py` (acquisition) et `hub_discovery.py` (décision).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from models import FlightOffer
from scrapers.booking_panel import (
    BookingPanel, SegmentRef, TfsLeg, format_booking_options,
    format_segment_refs, is_pinnable, parse_segment_refs_field,
)
from utils import calculate_score, compute_baggage_penalty


@dataclass(frozen=True)
class Ticket:
    """Un billet : ce qui s'achète d'un bloc, avec UNE franchise bagage.

    `directions` est le nombre de trajets simples couverts — 2 pour un
    aller-retour, 1 pour un one-way. C'est l'unité de facturation du bagage.
    """
    legs: tuple[TfsLeg, ...]
    trip: str
    directions: int


def outbound_segments_field(leg: TfsLeg) -> str:
    """Sérialise l'aller d'une offre aller-retour, ou rend `""`.

    La vérification a lieu ICI parce que c'est le dernier endroit où les vrais
    points extrêmes du tronçon sont connus. Google n'expose que le premier
    segment : un CDG→LIM via AMS ne livre que `CDG-AMS`. Une fois sérialisé,
    ce segment décrirait un tronçon CDG→AMS parfaitement cohérent, et
    `is_pinnable` le validerait à tort.

    Le retour n'est pas sérialisé : il n'est pas encore connu. Une page de
    résultats n'expose que les segments de l'aller.
    """
    if not is_pinnable(leg):
        return ""
    return format_segment_refs([[leg.segments[0]]])


def self_transfer_segments_field(legs: Sequence[TfsLeg]) -> str:
    """Sérialise les tronçons d'une offre self-transfer : un billet chacun.

    Tout ou rien : enrichir une partie seulement donnerait un prix qui ne
    correspond à aucun voyage réel.
    """
    if not all(is_pinnable(leg) for leg in legs):
        return ""
    return format_segment_refs([[leg.segments[0]] for leg in legs])


def tickets_for_offer(offer: FlightOffer) -> tuple[Ticket, ...]:
    """Décompose une offre en billets.

    `offer.segments` vide signifie « non enrichissable » — la garde a été posée
    à la sérialisation, il n'y a rien à revalider.

    Pour un aller-retour classique, le tronçon retour est construit depuis les
    champs de l'offre et laissé **non épinglé** : son numéro de vol n'est pas
    encore connu, et c'est l'étape d'épinglage de Task 10 qui le découvrira.
    """
    per_ticket = parse_segment_refs_field(offer.segments)
    if not per_ticket:
        return ()

    def leg_of(segment: SegmentRef) -> TfsLeg:
        return TfsLeg(
            date=segment.date, from_iata=segment.from_iata,
            to_iata=segment.to_iata, segments=(segment,),
        )

    if offer.self_transfer:
        return tuple(
            Ticket(legs=(leg_of(segments[0]),), trip="one-way", directions=1)
            for segments in per_ticket
        )

    outbound = leg_of(per_ticket[0][0])
    bare_return = TfsLeg(
        date=offer.retour_date,
        from_iata=offer.to_airport,
        to_iata=offer.from_airport,
    )
    return (Ticket(legs=(outbound, bare_return), trip="round-trip", directions=2),)


def select_finalists(
    offers: Sequence[FlightOffer], top_n: int,
) -> tuple[list[FlightOffer], list[FlightOffer]]:
    """Coupe au top-N sur le score affiché. Rend (finalistes, reste)."""
    ordered = sorted(offers, key=lambda o: o.score)
    return ordered[:top_n], ordered[top_n:]


def max_observed_discount(offers: Sequence[FlightOffer]) -> float:
    """Plus forte remise effectivement constatée dans ce run.

    Mesurée, jamais câblée. `prix_reservable == 0` signifie « aucun panneau
    lu », pas « gratuit » : ces offres sont écartées du calcul.
    """
    ratios = [
        (o.prix_billet - o.prix_reservable) / o.prix_billet
        for o in offers
        if o.prix_reservable > 0 and o.prix_billet > 0
    ]
    return max([r for r in ratios if r > 0], default=0.0)


def cut_may_have_excluded(
    finalists: Sequence[FlightOffer],
    rest: Sequence[FlightOffer],
    discount: float,
) -> FlightOffer | None:
    """L'offre la mieux classée hors coupe aurait-elle pu gagner ?

    La coupe se fait sur le prix affiché, l'ordre final sur le prix
    réservable : une offre juste sous la coupe pourrait remonter. On le
    signale, on ne corrige pas — élargir la coupe est une décision de
    l'utilisateur, pas un effet de bord silencieux.
    """
    if not rest or not finalists:
        return None
    best = min(o.score for o in finalists)
    candidate = min(rest, key=lambda o: o.score)
    if candidate.score - candidate.prix_billet * discount < best:
        return candidate
    return None


def apply_panels(
    offer: FlightOffer,
    panels: Sequence[BookingPanel],
    requirement: str,
) -> FlightOffer:
    """Applique les panneaux lus à une offre, et la reclasse.

    Sans aucun panneau, l'offre garde son prix affiché et ne reçoit aucune
    pénalité : une lecture manquée ne doit pas dégrader une offre.
    """
    if not panels:
        return replace(offer, prix_reservable=offer.prix_billet)

    tickets = tickets_for_offer(offer)
    # Un billet peut avoir échoué : on apparie les panneaux lus aux billets
    # dans l'ordre, et les directions manquantes ne pèsent rien.
    directions = [t.directions for t in tickets] or [2] * len(panels)

    bookable = sum(panel.cheapest.price for panel in panels)
    vendors = " + ".join(panel.cheapest.vendor for panel in panels)
    penalty = compute_baggage_penalty(
        [(panel.baggage, directions[i] if i < len(directions) else 1)
         for i, panel in enumerate(panels)],
        requirement,
    )
    detail = " | ".join(
        f"cabine={panel.baggage.carry_on},soute={panel.baggage.checked}"
        for panel in panels
    )

    return replace(
        offer,
        prix_reservable=bookable,
        vendeur=vendors,
        booking_options=format_booking_options([p.options for p in panels]),
        baggage_penalty=penalty,
        baggage_detail=detail,
        score=calculate_score(
            bookable, offer.duree_min, offer.nb_escales,
            offer.from_airport, offer.to_airport,
            self_transfer=offer.self_transfer,
            baggage_penalty=penalty,
        ),
    )
```

- [ ] **Step 4: Lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_booking_enrichment.py -v`
Expected: PASS, 24 tests

- [ ] **Step 5: Vérifier que les tests ne sont pas vides**

```bash
# Accepter un tronçon non épinglable
sed -i 's/    if not is_pinnable(leg):/    if False:/' scrapers/booking_enrichment.py
uv run pytest tests/test_booking_enrichment.py -q   # doit ÉCHOUER
git checkout scrapers/booking_enrichment.py

# Prendre la première ligne du panneau au lieu de la moins chère
sed -i 's/panel.cheapest.price for panel in panels/panel.options[0].price for panel in panels/' scrapers/booking_enrichment.py
uv run pytest tests/test_booking_enrichment.py -q   # doit ÉCHOUER
git checkout scrapers/booking_enrichment.py

# Rendre le garde-fou muet
sed -i 's/    if candidate.score - candidate.prix_billet \* discount < best:/    if False:/' scrapers/booking_enrichment.py
uv run pytest tests/test_booking_enrichment.py -q   # doit ÉCHOUER
git checkout scrapers/booking_enrichment.py
```

- [ ] **Step 6: Commit**

```bash
git add scrapers/booking_enrichment.py tests/test_booking_enrichment.py
git commit -m "feat(booking): décisions pures de l'enrichissement et garde-fou de la coupe"
```

---

## Task 10: Orchestration asynchrone

**Files:**
- Modify: `scrapers/booking_enrichment.py`
- Test: `tests/test_booking_enrichment_async.py`

**Interfaces:**
- Consumes: `tickets_for_offer`, `apply_panels`, `select_finalists`,
  `max_observed_discount`, `cut_may_have_excluded` (Task 9) ;
  `resolve_return_segments_async`, `fetch_panel_async` (Task 8).
- Produces :
  - `async enrich_offer_async(offer, *, locale, requirement, fetch) -> tuple[FlightOffer, tuple[str, ...]]`
  - `async enrich_offers_async(offers, *, top_n, locale, requirement, fetch) -> tuple[list[FlightOffer], list[str]]`
  - `baggage_unknown_warning(offer, panels) -> str | None`
  - `price_divergence_warning(offer) -> str | None`

**La règle du tout-ou-rien, et pourquoi elle n'est pas négociable.** Une offre
self-transfer additionne quatre billets. Si un seul panneau échoue et qu'on
somme les trois autres, `prix_reservable` devient **artificiellement bas** et
l'offre remonte en tête du classement pour une mauvaise raison. L'offre ne
porte que son prix total, pas le prix affiché de chaque tronçon : il n'y a donc
aucun moyen de compléter proprement.

Donc : si **un** billet échoue, l'offre garde son prix affiché, et
l'avertissement dit combien de billets sur combien ont été lus. Une offre
non enrichie est honnête ; une offre à moitié enrichie est un mensonge.

**L'épinglage n'a lieu que pour un aller-retour**, dont le retour arrive non
épinglé de `tickets_for_offer`. Les billets one-way d'un self-transfer sont
déjà complets : un seul fetch chacun.

**Concurrence** : `PARALLEL_WORKERS` et le délai aléatoire
`THROTTLE_MIN`/`THROTTLE_MAX`, réutilisés tels quels. Pendant la mesure, une
série de requêtes rapprochées a provoqué des échecs de rendu — le commentaire
« plus = risque blocage Google » dans `config.py` est confirmé.

**Deux avertissements que seule cette couche peut émettre.** `parse_baggage`
est pure et ne journalise rien : c'est donc ici qu'on signale une franchise
inconnue, **en citant le texte brut**, sans quoi un changement de formulation
côté Google passerait inaperçu et la pénalité de soute cesserait
silencieusement de s'appliquer.

Et une divergence de prix (§8.2 de la spec) : le prix affiché correspond, dans
toutes les mesures, à la ligne de la compagnie — le minimum lui est donc
toujours inférieur ou égal. Un `prix_reservable` **supérieur** au prix affiché
est structurellement impossible et trahit un autre itinéraire ; une remise
au-delà de `BOOKING_PANEL_MAX_PLAUSIBLE_DISCOUNT` (0,40, là où les mesures
plafonnent à 0,155) inspire le même doute. On avertit sans corriger.

- [ ] **Step 1: Écrire les tests qui échouent**

```python
"""Orchestration de l'enrichissement — transport injecté, aucun réseau."""
from pathlib import Path

from models import FlightOffer
from scrapers.booking_enrichment import (
    enrich_offer_async, enrich_offers_async, outbound_segments_field,
    self_transfer_segments_field,
)
from scrapers.booking_panel import SegmentRef, TfsLeg

FIXTURES = Path(__file__).parent / "fixtures"
D1, D2 = "2027-04-28", "2027-05-21"

OUT_LEG = TfsLeg(
    date=D1, from_iata="MAD", to_iata="LIM",
    segments=(SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                         number="301", date=D1),),
)
VY_LEG = TfsLeg(
    date=D1, from_iata="CDG", to_iata="MAD",
    segments=(SegmentRef(from_iata="CDG", to_iata="MAD", carrier="VY",
                         number="8472", date=D1),),
)
PANEL_HTML = (FIXTURES / "booking_panel_vendors.html").read_text(encoding="utf-8")
RETURN_HTML = (FIXTURES / "booking_return_options.html").read_text(encoding="utf-8")


def offer(**overrides):
    base = dict(
        source="google_flights", depart_date=D1, depart_jour="Wed",
        retour_date=D2, retour_jour="Fri", nuits=23,
        from_airport="MAD", to_airport="LIM",
        prix_billet=676.0, transport_cost=0, arrival_transport_cost=0,
        prix_total=676.0, prix_str="€676", compagnies="Plus Ultra",
        escale="Nonstop", duree_min=730, duree_fmt="12h10", nb_escales=0,
        score=676.0,
    )
    base.update(overrides)
    return FlightOffer(**base)


def _router(mapping, default=None):
    """Rend une page selon l'endpoint demandé, et compte les appels."""
    calls = []

    async def fetch(url, ready):
        calls.append(url)
        for fragment, page in mapping.items():
            if fragment in url:
                return page
        if default is None:
            raise AssertionError(f"URL inattendue : {url}")
        return default

    fetch.calls = calls
    return fetch


async def test_a_round_trip_offer_takes_two_fetches():
    """Épinglage puis panneau : deux fetchs, zéro clic."""
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    enriched, warnings = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
    )
    assert len(fetch.calls) == 2
    assert "/search?" in fetch.calls[0]
    assert "/booking?" in fetch.calls[1]
    assert enriched.prix_reservable == 571.0
    assert warnings == ()


async def test_a_one_way_ticket_takes_a_single_fetch():
    """Un one-way est déjà complet : pas d'étape d'épinglage."""
    fetch = _router({"/booking?": PANEL_HTML})
    enriched, warnings = await enrich_offer_async(
        offer(segments=self_transfer_segments_field([VY_LEG]), self_transfer=True),
        locale="en-US", requirement="checked", fetch=fetch,
    )
    assert len(fetch.calls) == 1
    assert "/booking?" in fetch.calls[0]
    assert enriched.prix_reservable == 571.0
    assert warnings == ()


async def test_a_self_transfer_fetches_one_panel_per_ticket():
    fetch = _router({"/booking?": PANEL_HTML})
    enriched, _ = await enrich_offer_async(
        offer(segments=self_transfer_segments_field([VY_LEG, OUT_LEG]),
              self_transfer=True),
        locale="en-US", requirement="checked", fetch=fetch,
    )
    assert len(fetch.calls) == 2
    assert enriched.prix_reservable == 1142.0      # 571 + 571
    assert enriched.vendeur == "lastminute.com + lastminute.com"


async def test_a_partially_read_self_transfer_keeps_the_displayed_price():
    """LA règle qui compte. Sommer 3 panneaux sur 4 rendrait l'offre
    artificiellement moins chère et la ferait remonter à tort."""
    seen = {"n": 0}

    async def fetch(url, ready):
        seen["n"] += 1
        if seen["n"] == 2:
            raise TimeoutError("second billet illisible")
        return PANEL_HTML

    original = offer(
        segments=self_transfer_segments_field([VY_LEG, OUT_LEG]),
        self_transfer=True, prix_billet=900.0,
    )
    enriched, warnings = await enrich_offer_async(
        original, locale="en-US", requirement="checked", fetch=fetch
    )
    assert enriched.prix_reservable == 900.0
    assert enriched.vendeur == ""
    assert any("1/2" in w for w in warnings)


async def test_a_non_pinnable_offer_is_not_fetched_at_all():
    fetch = _router({}, default="<div></div>")
    enriched, warnings = await enrich_offer_async(
        offer(segments=""), locale="en-US", requirement="checked", fetch=fetch
    )
    assert fetch.calls == []
    assert enriched.prix_reservable == 676.0
    assert any("not-pinnable" in w for w in warnings)


async def test_a_failed_pinning_step_is_named_distinctly():
    """« retour introuvable » n'est pas « panneau vide » : confondre les deux
    masquerait un changement de DOM derrière un problème réseau."""
    fetch = _router({"/search?": "<div></div>", "/booking?": PANEL_HTML})
    _, warnings = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
    )
    assert any("return-segments" in w for w in warnings)


async def test_enrich_offers_only_touches_the_finalists():
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    offers = [
        offer(segments=outbound_segments_field(OUT_LEG), score=s, prix_billet=s)
        for s in (600.0, 700.0, 800.0)
    ]
    enriched, _ = await enrich_offers_async(
        offers, top_n=2, locale="en-US", requirement="checked", fetch=fetch
    )
    assert len(enriched) == 2
    assert len(fetch.calls) == 4          # 2 offres × 2 fetchs


async def test_enrich_offers_returns_only_enriched_offers():
    """Mélanger prix affichés et prix réservables dans un même tableau rendrait
    le classement malhonnête : une offre non enrichie paraîtrait chère."""
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    offers = [
        offer(segments=outbound_segments_field(OUT_LEG), score=600.0, prix_billet=600.0),
        offer(segments="", score=610.0, prix_billet=610.0),
    ]
    enriched, _ = await enrich_offers_async(
        offers, top_n=2, locale="en-US", requirement="checked", fetch=fetch
    )
    assert all(o.vendeur for o in enriched)


async def test_enrich_offers_warns_when_the_cut_may_have_excluded_a_winner():
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    offers = [
        offer(segments=outbound_segments_field(OUT_LEG), score=676.0, prix_billet=676.0),
        offer(segments=outbound_segments_field(OUT_LEG), score=650.0,
              prix_billet=650.0, compagnies="LEVEL"),
    ]
    _, warnings = await enrich_offers_async(
        offers, top_n=1, locale="en-US", requirement="checked", fetch=fetch
    )
    assert any("LEVEL" in w for w in warnings)


# ─── avertissements que seule cette couche peut émettre ───

def test_baggage_unknown_warning_quotes_the_raw_text():
    # Sans le texte brut, un changement de formulation cote Google rendrait la
    # penalite de soute silencieusement inoperante.
    from scrapers.booking_enrichment import baggage_unknown_warning
    from scrapers.booking_panel import (
        BaggageAllowance, BookingOption, BookingPanel,
    )

    panel = BookingPanel(
        options=(BookingOption(vendor="X", price=1.0, is_airline=False),),
        baggage=BaggageAllowance(carry_on=-1, checked=-1,
                                 raw="Baggage policy varies by fare"),
    )
    warning = baggage_unknown_warning(offer(), [panel])
    assert warning is not None
    assert "Baggage policy varies by fare" in warning


def test_baggage_unknown_warning_is_silent_on_a_known_allowance():
    from scrapers.booking_enrichment import baggage_unknown_warning
    from scrapers.booking_panel import (
        BaggageAllowance, BookingOption, BookingPanel,
    )

    panel = BookingPanel(
        options=(BookingOption(vendor="X", price=1.0, is_airline=False),),
        baggage=BaggageAllowance(carry_on=1, checked=1, raw="1 free carry-on"),
    )
    assert baggage_unknown_warning(offer(), [panel]) is None


def test_price_divergence_warns_when_bookable_exceeds_displayed():
    # Structurellement impossible : Google a rendu un AUTRE itineraire.
    from scrapers.booking_enrichment import price_divergence_warning

    warning = price_divergence_warning(
        offer(prix_billet=676.0, prix_reservable=900.0))
    assert warning is not None
    assert "900" in warning


def test_price_divergence_warns_on_an_implausible_discount():
    from scrapers.booking_enrichment import price_divergence_warning

    assert price_divergence_warning(
        offer(prix_billet=676.0, prix_reservable=100.0)) is not None


def test_price_divergence_is_silent_on_a_measured_discount():
    # 15,5 % est la remise la plus forte reellement mesuree : elle ne doit
    # surtout pas declencher d avertissement.
    from scrapers.booking_enrichment import price_divergence_warning

    assert price_divergence_warning(
        offer(prix_billet=676.0, prix_reservable=571.0)) is None


def test_price_divergence_is_silent_without_enrichment():
    from scrapers.booking_enrichment import price_divergence_warning

    assert price_divergence_warning(
        offer(prix_billet=676.0, prix_reservable=0.0)) is None


async def test_enrich_offer_reports_an_unknown_allowance():
    from scrapers.booking_panel import PANEL_READY  # noqa: F401

    html = PANEL_HTML.replace("1st checked bag free", "Baggage policy varies")
    fetch = _router({"/search?": RETURN_HTML, "/booking?": html})
    _, warnings = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
    )
    assert any("Baggage policy varies" in w for w in warnings)


async def test_enrich_offers_is_sorted_on_the_bookable_score():
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    offers = [
        offer(segments=outbound_segments_field(OUT_LEG), score=s, prix_billet=s)
        for s in (700.0, 600.0)
    ]
    enriched, _ = await enrich_offers_async(
        offers, top_n=2, locale="en-US", requirement="checked", fetch=fetch
    )
    assert [o.score for o in enriched] == sorted(o.score for o in enriched)
```

- [ ] **Step 2: Lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_booking_enrichment_async.py -v`
Expected: FAIL — `ImportError: cannot import name 'enrich_offer_async'`

- [ ] **Step 3: Écrire l'implémentation**

À ajouter dans `scrapers/booking_enrichment.py` :

```python
import asyncio
import random
from dataclasses import replace

from config import PARALLEL_WORKERS, THROTTLE_MAX, THROTTLE_MIN
from scrapers.booking_panel import (
    fetch_html_async, fetch_panel_async, resolve_return_segments_async,
)


async def enrich_offer_async(
    offer: FlightOffer, *, locale: str, requirement: str,
    fetch=fetch_html_async,
) -> tuple[FlightOffer, tuple[str, ...]]:
    """Lit tous les billets d'une offre, ou aucun.

    Tout-ou-rien : sommer une partie des billets rendrait `prix_reservable`
    artificiellement bas et ferait remonter l'offre à tort. L'offre ne porte
    que son prix total, donc il n'existe aucun moyen de compléter proprement.
    """
    tickets = tickets_for_offer(offer)
    if not tickets:
        return (
            replace(offer, prix_reservable=offer.prix_billet),
            (f"not-pinnable:{offer.from_airport}→{offer.to_airport}"
             f" {offer.depart_date}",),
        )

    panels, warnings = [], []
    for ticket in tickets:
        legs = ticket.legs
        # Épinglage : seul un aller-retour arrive avec un retour non épinglé.
        if ticket.trip == "round-trip" and not legs[-1].segments:
            segments = await resolve_return_segments_async(
                legs, locale=locale, fetch=fetch
            )
            if segments is None:
                warnings.append(
                    f"return-segments:empty {offer.from_airport}→"
                    f"{offer.to_airport} {offer.depart_date}"
                )
                continue
            legs = legs[:-1] + (replace(legs[-1], segments=segments),)

        result = await fetch_panel_async(
            legs, trip=ticket.trip, locale=locale, fetch=fetch
        )
        if result.panel is None:
            warnings.append(
                f"{result.stage} {offer.from_airport}→{offer.to_airport} "
                f"{offer.depart_date}"
            )
            continue
        panels.append(result.panel)

    if len(panels) != len(tickets):
        warnings.append(
            f"partial:{len(panels)}/{len(tickets)} billets lus — prix affiché "
            f"conservé pour {offer.from_airport}→{offer.to_airport} "
            f"{offer.depart_date}"
        )
        return replace(offer, prix_reservable=offer.prix_billet), tuple(warnings)

    enriched = apply_panels(offer, panels, requirement)
    for warning in (baggage_unknown_warning(enriched, panels),
                    price_divergence_warning(enriched)):
        if warning is not None:
            warnings.append(warning)
    return enriched, tuple(warnings)


def baggage_unknown_warning(
    offer: FlightOffer, panels: Sequence[BookingPanel],
) -> str | None:
    """Signale une franchise non déterminée, EN CITANT LE TEXTE BRUT.

    `parse_baggage` est pure et ne journalise rien : c'est donc ici que le
    signal doit sortir. Sans le texte brut, un changement de formulation côté
    Google rendrait la pénalité de soute silencieusement inopérante — et c'est
    exactement le genre de panne qu'on ne découvrirait jamais.
    """
    from scrapers.booking_panel import BAGGAGE_UNKNOWN

    unknown = [
        panel.baggage for panel in panels
        if BAGGAGE_UNKNOWN in (panel.baggage.carry_on, panel.baggage.checked)
    ]
    if not unknown:
        return None
    return (
        f"baggage-unknown {offer.from_airport}→{offer.to_airport} "
        f"{offer.depart_date} : franchise non reconnue, aucune pénalité "
        f"appliquée. Texte brut : {unknown[0].raw!r}"
    )


def price_divergence_warning(offer: FlightOffer) -> str | None:
    """Signale un prix réservable incompatible avec le prix affiché.

    Le prix affiché par Google correspond, dans toutes les mesures, à la ligne
    de la compagnie dans le panneau : le minimum lui est donc toujours
    inférieur ou égal. Un dépassement est structurellement impossible et trahit
    un AUTRE itinéraire. Une remise au-delà du seuil inspire le même doute :
    les remises mesurées plafonnent à 15,5 %.

    On avertit sans corriger — l'offre reste classée sur ce qui a été lu.
    """
    import config

    if offer.prix_reservable <= 0 or offer.prix_billet <= 0:
        return None
    if offer.prix_reservable > offer.prix_billet:
        return (
            f"price-above-displayed {offer.from_airport}→{offer.to_airport} "
            f"{offer.depart_date} : réservable {offer.prix_reservable:.0f} € > "
            f"affiché {offer.prix_billet:.0f} € — Google a probablement rendu "
            f"un autre itinéraire que celui classé"
        )
    discount = (offer.prix_billet - offer.prix_reservable) / offer.prix_billet
    if discount > config.BOOKING_PANEL_MAX_PLAUSIBLE_DISCOUNT:
        return (
            f"price-implausible {offer.from_airport}→{offer.to_airport} "
            f"{offer.depart_date} : remise de {discount * 100:.0f} % "
            f"({offer.prix_billet:.0f} € → {offer.prix_reservable:.0f} €), "
            f"au-delà du seuil de "
            f"{config.BOOKING_PANEL_MAX_PLAUSIBLE_DISCOUNT * 100:.0f} % — "
            f"itinéraire rendu douteux"
        )
    return None


async def enrich_offers_async(
    offers: Sequence[FlightOffer], *, top_n: int, locale: str,
    requirement: str, fetch=fetch_html_async,
) -> tuple[list[FlightOffer], list[str]]:
    """Enrichit les finalistes et les reclasse sur le prix réservable.

    Ne rend QUE les offres enrichies : mélanger des prix affichés et des prix
    réservables dans un même tableau rendrait le classement malhonnête.
    """
    finalists, rest = select_finalists(offers, top_n)
    semaphore = asyncio.Semaphore(PARALLEL_WORKERS)
    warnings: list[str] = []

    async def one(offer: FlightOffer):
        async with semaphore:
            # Même temporisation que les autres scrapers : « plus = risque
            # blocage Google », confirmé pendant la mesure.
            await asyncio.sleep(random.uniform(THROTTLE_MIN, THROTTLE_MAX))
            return await enrich_offer_async(
                offer, locale=locale, requirement=requirement, fetch=fetch
            )

    results = await asyncio.gather(*(one(offer) for offer in finalists))
    enriched = []
    for offer, offer_warnings in results:
        warnings.extend(offer_warnings)
        if offer.vendeur:
            enriched.append(offer)

    discount = max_observed_discount(enriched)
    excluded = cut_may_have_excluded(enriched, rest, discount)
    if excluded is not None:
        warnings.append(
            f"coupe-top-{top_n} : {excluded.compagnies} "
            f"({excluded.prix_billet:.0f} € affichés, "
            f"{excluded.depart_date}) aurait pu entrer au classement avec la "
            f"remise maximale observée de {discount * 100:.1f} % — "
            f"élargir BOOKING_PANEL_TOP_N pour en être sûr"
        )

    enriched.sort(key=lambda o: o.score)
    return enriched, warnings
```

- [ ] **Step 4: Lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_booking_enrichment_async.py -v`
Expected: PASS, 17 tests

- [ ] **Step 5: Vérifier que les tests ne sont pas vides**

```bash
# Accepter un enrichissement partiel : le mensonge que la règle interdit
sed -i 's/    if len(panels) != len(tickets):/    if False:/' scrapers/booking_enrichment.py
uv run pytest tests/test_booking_enrichment_async.py -q   # doit ÉCHOUER
git checkout scrapers/booking_enrichment.py

# Rendre aussi les offres non enrichies
sed -i 's/        if offer.vendeur:/        if True:/' scrapers/booking_enrichment.py
uv run pytest tests/test_booking_enrichment_async.py -q   # doit ÉCHOUER
git checkout scrapers/booking_enrichment.py
```

- [ ] **Step 6: Commit**

```bash
git add scrapers/booking_enrichment.py tests/test_booking_enrichment_async.py
git commit -m "feat(booking): orchestration de l'enrichissement, tout-ou-rien par offre"
```

---

## Task 11: Câblage

**Files:**
- Modify: `config.py`
- Modify: `scrapers/fast_flights_scraper.py:225-251`
- Modify: `scrapers/self_transfer_builder.py` (`build_offer_from_legs`)
- Modify: `cache.py:57` et `cache.py:74`
- Modify: `main.py:86-90` **et** `main.py:103-105`
- Modify: `reporting.py:139-150`
- Test: `tests/test_booking_wiring.py`

**Interfaces:**
- Consumes: `outbound_segments_field`, `self_transfer_segments_field` (Task 9),
  `enrich_offers_async` (Task 10).
- Produces: aucun nouveau symbole public.

**Deux sites d'appel dans `main.py`, pas un.** `main()` (ligne 86) et
`main_legacy()` (ligne 103) construisent tous deux le classement final. À la
phase précédente, un plan n'avait patché que 2 des 3 sites de `resolve_hubs()`
et `main_legacy()` était resté cassé définitivement. **Patcher les deux.**

**Le cache doit porter les segments**, sinon un run servi par le cache perdrait
la capacité d'enrichir. Même repli rétrocompatible que `layover_codes` :
`data.get("segments", [])`.

- [ ] **Step 1: Écrire les tests qui échouent**

```python
"""Câblage : les segments arrivent sur l'offre, et le cache les conserve."""
from datetime import date

from scrapers.fast_flights_scraper import build_offer


class FakeFlight:
    """Objet minimal au contrat de `fast_flights.Flight`, segments compris."""
    def __init__(self, segments=()):
        self.name = "Plus Ultra"
        self.price = "€676"
        self.duration = "12 hr 10 min"
        self.stops = 0
        self.departure = "11:00 AM"
        self.arrival = "4:10 PM"
        self.arrival_time_ahead = ""
        self.is_best = False
        self.layover_codes = []
        self.segments = segments


def test_build_offer_carries_a_nonstop_segment():
    from scrapers.booking_panel import SegmentRef

    flight = FakeFlight(segments=(
        SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                   number="301", date="2027-04-28"),
    ))
    offer = build_offer(
        flight, date(2027, 4, 28), date(2027, 5, 21), 24, "MAD", "LIM", "",
    )
    assert offer.segments == "MAD-LIM-PU-301-20270428"


def test_build_offer_leaves_segments_empty_for_a_connection():
    """Google n'expose que le 1er segment : un MAD→LIM via BOG n'est pas
    épinglable, et l'offre doit le dire par un champ vide."""
    from scrapers.booking_panel import SegmentRef

    flight = FakeFlight(segments=(
        SegmentRef(from_iata="MAD", to_iata="BOG", carrier="AV",
                   number="47", date="2027-04-28"),
    ))
    offer = build_offer(
        flight, date(2027, 4, 28), date(2027, 5, 21), 24, "MAD", "LIM", "",
    )
    assert offer.segments == ""


def test_build_offer_tolerates_a_flight_without_segments():
    """Un objet servi par un cache antérieur à Phase 4 n'a pas l'attribut."""
    flight = FakeFlight()
    del flight.segments
    offer = build_offer(
        flight, date(2027, 4, 28), date(2027, 5, 21), 24, "MAD", "LIM", "",
    )
    assert offer.segments == ""


def test_cached_flight_round_trips_its_segments(tmp_path, monkeypatch):
    """Sans ça, un run servi par le cache perdrait la capacité d'enrichir."""
    import cache
    from scrapers.booking_panel import SegmentRef

    monkeypatch.setattr(cache, "CACHE_DIR", str(tmp_path))
    flight = FakeFlight(segments=(
        SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                   number="301", date="2027-04-28"),
    ))
    serialised = cache._serialize_flight(flight)
    assert serialised["segments"] == ["MAD-LIM-PU-301-20270428"]

    restored = cache.CachedFlightObj(serialised)
    assert restored.segments[0].number == "301"


def test_cached_flight_without_segments_loads_as_empty():
    """Rétrocompatibilité : les caches antérieurs restent lisibles."""
    import cache

    restored = cache.CachedFlightObj({"name": "Plus Ultra", "price": "€676"})
    assert restored.segments == ()
```

- [ ] **Step 2: Lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_booking_wiring.py -v`
Expected: FAIL — `AssertionError: assert '' == 'MAD-LIM-PU-301-20270428'`

Note : si `cache._serialize_flight` porte un autre nom, lire `cache.py:50-60`
et adapter **le test**, pas le code.

- [ ] **Step 3: Ajouter les constantes dans `config.py`**

À placer après le bloc bagage de Task 5 :

```python
# ─── Panneau de réservation (Phase 4) ───
USE_BOOKING_PANEL = True
BOOKING_PANEL_TOP_N = 25          # aligné sur TOP_COMBOS_PHASE2
BOOKING_PANEL_LOCALE = "en-US"    # figée : les parseurs ne gèrent que l'en-US,
                                  # et le patch force déjà cette locale pour
                                  # éviter les variations régionales de format
# Au-delà de ce seuil, on doute de l'identité de l'itinéraire rendu plutôt
# que de croire à l'aubaine : les remises mesurées plafonnent à 15,5 %.
BOOKING_PANEL_MAX_PLAUSIBLE_DISCOUNT = 0.40
```

- [ ] **Step 4: Porter les segments sur l'offre Google**

Dans `scrapers/fast_flights_scraper.py`, dans `build_offer`, juste avant le
`return FlightOffer(` :

```python
    # `getattr` : un objet servi par un cache antérieur à Phase 4 n'a pas
    # l'attribut. Le champ vide signifie « non enrichissable », ce qui est la
    # bonne réponse dans ce cas.
    from scrapers.booking_enrichment import outbound_segments_field
    from scrapers.booking_panel import TfsLeg

    segments_field = outbound_segments_field(TfsLeg(
        date=date_aller.isoformat(), from_iata=dep, to_iata=arrival,
        segments=tuple(getattr(f, "segments", ()) or ()),
    ))
```

puis ajouter dans l'appel à `FlightOffer(` :

```python
        segments=segments_field,
```

- [ ] **Step 5: Porter les segments sur l'offre self-transfer**

Dans `scrapers/self_transfer_builder.py`, dans `build_offer_from_legs`, juste
avant le `return FlightOffer(` :

```python
        # Quatre billets one-way : chacun porte sa propre franchise bagage, et
        # chacun décroche sa propre remise OTA.
        from scrapers.booking_enrichment import self_transfer_segments_field
        from scrapers.booking_panel import TfsLeg

        segments_field = self_transfer_segments_field([
            TfsLeg(date=leg_date.isoformat(), from_iata=frm, to_iata=to,
                   segments=tuple(getattr(leg, "segments", ()) or ()))
            for leg, leg_date, frm, to in (
                (leg1, date_aller_leg1, dep, hub),
                (leg2, date_aller_leg2, hub, arrival),
                (leg3, date_retour_leg3, arrival, hub),
                (leg4, date_retour_leg4, hub, dep),
            )
        ])
```

puis ajouter dans l'appel à `FlightOffer(` :

```python
            segments=segments_field,
```

- [ ] **Step 6: Faire voyager les segments dans le cache**

Dans `cache.py`, à la sérialisation (près de la ligne 57, à côté de
`layover_codes`) :

```python
        # Format de Google, le même que dans `FlightOffer.segments` : une
        # grammaire de moins à maintenir.
        "segments": [
            f"{s.from_iata}-{s.to_iata}-{s.carrier}-{s.number}"
            f"-{s.date.replace('-', '')}"
            for s in (getattr(f, "segments", ()) or ())
        ],
```

et dans `CachedFlightObj.__init__` (près de la ligne 74) :

```python
        # .get() : rétrocompatible avec les caches antérieurs au champ
        from scrapers.booking_panel import parse_segment_refs_field

        raw_segments = data.get("segments", [])
        self.segments = (
            parse_segment_refs_field(",".join(raw_segments))[0]
            if raw_segments else ()
        )
```

- [ ] **Step 7: Câbler la passe dans `main.py` — LES DEUX sites**

Ajouter l'import en tête :

```python
from config import BOOKING_PANEL_LOCALE, BOOKING_PANEL_TOP_N, USE_BOOKING_PANEL
```

puis cette fonction, après `resolve_hubs()` :

```python
def enrich_with_booking_panels(final: list) -> list:
    """Reclasse les finalistes sur le prix réservable.

    Rend `final` inchangé si la passe est désactivée ou n'a rien enrichi :
    mieux vaut un classement sur les prix affichés qu'un tableau vide.
    """
    if not USE_BOOKING_PANEL:
        return final

    import asyncio

    import config
    from scrapers.booking_enrichment import enrich_offers_async

    enriched, warnings = asyncio.run(enrich_offers_async(
        final,
        top_n=BOOKING_PANEL_TOP_N,
        locale=BOOKING_PANEL_LOCALE,
        requirement=config.BAGGAGE_REQUIREMENT,
    ))
    for warning in warnings:
        print(f"⚠️  {warning}")
    if not enriched:
        print("⚠️  Aucun panneau de réservation lisible → classement sur les "
              "prix affichés par Google (remise OTA non appliquée).")
        return final
    print(f"💳 {len(enriched)}/{min(len(final), BOOKING_PANEL_TOP_N)} offres "
          f"enrichies du prix réservable")
    return enriched
```

Puis, **dans `main()` ET dans `main_legacy()`**, insérer l'appel entre
`aggregate_and_rank` et `save_flights_to_csv(final, FINAL_RANKING_CSV)` :

```python
    final = aggregate_and_rank(google_results, self_transfer_results)
    final = enrich_with_booking_panels(final)
    save_flights_to_csv(final, FINAL_RANKING_CSV)
```

**Vérifier qu'aucun site n'a été oublié :**

```bash
grep -n "aggregate_and_rank" main.py
# Chaque occurrence doit être suivie d'un appel à enrich_with_booking_panels.
```

- [ ] **Step 8: Ajouter les colonnes d'affichage**

Dans `reporting.py`, après `table.add_column("Billet", ...)` :

```python
    table.add_column("Réserv.", justify="right", style="bold green")
    table.add_column("Vendeur", justify="left", style="cyan")
    table.add_column("Bag.", justify="center")
```

et dans la boucle qui remplit les lignes, aux positions correspondantes :

```python
        # Une franchise inconnue s'affiche « ? » et non « 0 » : l'inconnu ne
        # doit pas se lire comme une exclusion.
        bag = "?" if not f.baggage_detail else (
            "🧳" if "soute=1" in f.baggage_detail else "—"
        )
        f"{f.prix_reservable:.0f}" if f.prix_reservable else "—",
        f.vendeur or "—",
        bag,
```

- [ ] **Step 9: Lancer toute la suite**

Run: `uv run pytest -q`
Expected: PASS — aucune régression.

- [ ] **Step 10: Vérification manuelle du bout en bout**

```bash
# Un run réel, limité, avec la passe active
uv run python main.py 2>&1 | tail -40
```

Attendu : la ligne `💳 N/M offres enrichies du prix réservable`, et dans le
tableau final des valeurs de « Réserv. » **inférieures ou égales** à « Billet »
pour les offres enrichies. Un « Réserv. » supérieur au « Billet » signalerait
que Google a rendu un autre itinéraire que celui classé.

Si `START_DATE` / `END_DATE` sont dans le passé, aucun vol ne sortira : les
mettre à jour avant ce test.

- [ ] **Step 11: Commit**

```bash
git add config.py scrapers/fast_flights_scraper.py scrapers/self_transfer_builder.py cache.py main.py reporting.py tests/test_booking_wiring.py
git commit -m "feat(booking): câblage de la passe d'enrichissement dans les deux pipelines"
```

---

## Task 12: Capturer la formulation d'une soute non incluse

**Files:**
- Create: `tests/fixtures/booking_panel_no_checked_bag.html`
- Modify: `scrapers/booking_panel.py` (motif d'exclusion)
- Test: `tests/test_booking_parsers.py`

**Interfaces:**
- Consumes: `parse_baggage` (Task 4).
- Produces: aucun nouveau symbole.

**Pourquoi cette tâche est la dernière, et pourquoi son échec ne bloque rien.**
Tous les itinéraires mesurés incluent une soute : la formulation d'une soute
**non** incluse n'a jamais été observée. Jusqu'ici, un vol sans soute se lit
donc comme « inconnu » et n'est pas pénalisé — conservateur et sûr, mais la
pénalité ne se déclenche jamais.

Si la capture échoue (Google limite les requêtes, ou tous les candidats
incluent finalement la soute), **livrer les 11 tâches précédentes telles
quelles** et noter la limite. Ne pas inventer de motif : un motif deviné qui ne
correspond pas produirait soit une pénalité fantôme, soit un silence.

- [ ] **Step 1: Capturer la page**

Candidats, du plus au moins probable : un court-courrier à bas coût en tarif de
base — Ryanair, Wizz Air, Vueling, Transavia — où la soute est presque toujours
payante. Par exemple `CDG → MAD` ou `CDG → BCN` à 2 mois.

```bash
cat > /tmp/capture_no_bag.py <<'EOF'
import asyncio, re, sys
sys.path.insert(0, '/home/vdeleau/Sources/Repos/flight-scraper')
from scrapers.booking_panel import (
    SegmentRef, TfsLeg, booking_url, build_tfs, fetch_html_async,
    parse_baggage, parse_booking_options, PANEL_READY, ROWS_READY,
    parse_itinerary_rows,
)

DATE = '2027-01-14'        # à ajuster : ~2 mois dans le futur
ROUTES = [('CDG', 'MAD'), ('CDG', 'BCN'), ('ORY', 'BCN')]

async def main():
    for dep, arr in ROUTES:
        search = build_tfs(
            [TfsLeg(date=DATE, from_iata=dep, to_iata=arr)], trip='one-way')
        html = await fetch_html_async(
            f'https://www.google.com/travel/flights/search?tfs={search}'
            '&hl=en-US&gl=FR&curr=EUR', ROWS_READY)
        for row in parse_itinerary_rows(html)[:6]:
            if not row.segments:
                continue
            seg = row.segments[0]
            if seg.from_iata != dep or seg.to_iata != arr:
                continue        # escale : non épinglable
            leg = TfsLeg(date=DATE, from_iata=dep, to_iata=arr, segments=(seg,))
            panel_html = await fetch_html_async(
                booking_url(build_tfs([leg], trip='one-way'), locale='en-US'),
                PANEL_READY)
            allowance = parse_baggage(panel_html)
            print(f'{dep}->{arr} {seg.carrier}{seg.number} '
                  f'cabine={allowance.carry_on} soute={allowance.checked}')
            print(f'   brut : {allowance.raw[:150]}')
            if allowance.checked != 1:
                open('/tmp/no_bag.html', 'w', encoding='utf-8').write(panel_html)
                print('   >>> CANDIDAT SAUVEGARDÉ dans /tmp/no_bag.html')
                return
            await asyncio.sleep(4)

asyncio.run(main())
EOF
uv run python /tmp/capture_no_bag.py
```

Chercher dans la sortie une ligne dont `soute` **n'est pas** `1`, et lire son
texte brut : c'est la formulation cherchée.

- [ ] **Step 2: Extraire la fixture minimale**

```bash
uv run python - <<'EOF'
import re
from selectolax.lexbor import LexborHTMLParser
src = open('/tmp/no_bag.html', encoding='utf-8').read()
p = LexborHTMLParser(src)
bag, vend = p.css_first('div.DGndNd'), p.css_first('div.UUyzUc')
def node_html(node):
    for sel in ('script', 'style', 'noscript'):
        for n in node.css(sel):
            n.decompose()
    h = re.sub(r'\s(jsaction|jsdata|data-ved|jscontroller|jsmodel|jsshadow'
               r'|jslog|data-idom-class|data-p|soy-skip|jsslot)="[^"]*"', '',
               node.html or '')
    return re.sub(r'\n\s*\n+', '\n', h)
header = (
    '<!-- Fixture minimale : panneau de reservation d un itineraire dont la\n'
    '     soute n est PAS incluse, locale en-US.\n'
    '     Formulation exacte a verrouiller : voir le test\n'
    '     test_parse_baggage_recognises_an_excluded_checked_bag. -->\n')
open('tests/fixtures/booking_panel_no_checked_bag.html', 'w',
     encoding='utf-8').write(header + node_html(bag) + '\n' + node_html(vend) + '\n')
print('fixture ecrite')
print('texte du bloc bagage :', re.sub(r'\s+', ' ', bag.text()).strip())
EOF
```

- [ ] **Step 3: Écrire le test, avec la formulation réellement observée**

À ajouter dans `tests/test_booking_parsers.py`. Remplacer `<FORMULATION>` par
le texte imprimé à l'étape 2 :

```python
def test_parse_baggage_recognises_an_excluded_checked_bag():
    """La formulation d'exclusion, capturée sur une vraie page.

    Avant cette fixture, un vol sans soute se lisait « inconnu » et n'était
    jamais pénalisé. Ce test est ce qui active la pénalité.
    """
    html = (FIXTURES / "booking_panel_no_checked_bag.html").read_text(encoding="utf-8")
    allowance = parse_baggage(html)
    assert allowance.checked == 0
    assert "<FORMULATION>" in allowance.raw


def test_an_excluded_bag_is_not_the_same_as_an_unknown_one():
    """0 et -1 doivent rester distincts : l'un se paie, l'autre s'ignore."""
    excluded = parse_baggage(
        (FIXTURES / "booking_panel_no_checked_bag.html").read_text(encoding="utf-8")
    )
    unknown = parse_baggage('<div class="DGndNd">Baggage policy varies</div>')
    assert excluded.checked == 0
    assert unknown.checked == -1
```

- [ ] **Step 4: Lancer le test pour vérifier qu'il échoue**

Run: `uv run pytest tests/test_booking_parsers.py -k excluded -v`
Expected: FAIL — `assert -1 == 0`

- [ ] **Step 5: Ajouter le motif d'exclusion**

Dans `scrapers/booking_panel.py`, après `_CHECKED_RE`, ajouter un motif
construit **sur le texte observé** — par exemple, si la page dit
`No checked bag` :

```python
# Motif d'EXCLUSION, capturé sur une vraie page (cf.
# booking_panel_no_checked_bag.html). Il doit être distinct du motif
# d'inclusion : « 0 » se paie, « -1 » s'ignore, et les confondre reviendrait
# soit à inventer un coût, soit à taire une donnée.
_NO_CHECKED_RE = re.compile(r"no checked bag", re.IGNORECASE)
```

et dans `parse_baggage`, remplacer le calcul de `checked` :

```python
    if checked:
        checked_count = int(checked.group(1))
    elif _NO_CHECKED_RE.search(raw):
        checked_count = 0
    else:
        checked_count = BAGGAGE_UNKNOWN
```

puis utiliser `checked_count` dans le `BaggageAllowance` rendu.

- [ ] **Step 6: Lancer toute la suite**

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 7: Mettre la spec à jour**

La §10 de `docs/superpowers/specs/2026-10-08-booking-panel-design.md` affirme
que la formulation n'a jamais été observée. Remplacer ce paragraphe par la
formulation désormais connue, et retirer la fixture de la liste des
« à capturer ».

- [ ] **Step 8: Commit**

```bash
git add tests/fixtures/booking_panel_no_checked_bag.html scrapers/booking_panel.py tests/test_booking_parsers.py docs/superpowers/specs/2026-10-08-booking-panel-design.md
git commit -m "feat(baggage): reconnaître une soute explicitement exclue"
```

**Si la capture échoue :** committer uniquement une note dans la spec disant
que la formulation reste inconnue, que la pénalité de soute est donc inactive
en pratique, et que la tâche reste à faire. Les 11 tâches précédentes sont
livrables sans celle-ci.
