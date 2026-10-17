# Self-transfer en aller-retour — plan d'implémentation

> **Pour les exécutants agentiques :** SOUS-COMPÉTENCE REQUISE : utiliser
> superpowers:subagent-driven-development (recommandé) ou
> superpowers:executing-plans pour implémenter tâche par tâche. Les étapes
> utilisent la syntaxe case à cocher (`- [ ]`).

**Goal :** Faire que le constructeur self-transfer achète le long-courrier en
aller-retour, pour retrouver les tarifs que les compagnies classiques
réservent à l'A/R et que la recherche en aller simple écarte.

**Architecture :** Un type `LegQuery` remplace le tuple `(date, from, to)` et
porte sa propre clé de cache, ce qui rend impossible la collision entre un
aller simple et un aller-retour de mêmes dates. Le long-courrier devient une
seule requête A/R dont le retour est résolu paresseusement (K=2 options), en
réemployant le mécanisme d'épinglage déjà présent pour le scraper principal.
La forme du voyage ne change pas : toujours quatre tronçons, mais trois
billets.

**Tech Stack :** Python 3.14, `uv`, pytest (`asyncio_mode = "auto"`),
fast-flights, selectolax. Aucune bibliothèque de mock : injection de
transport et `monkeypatch`.

**Spec :** [docs/superpowers/specs/2026-10-17-self-transfer-aller-retour-design.md](../specs/2026-10-17-self-transfer-aller-retour-design.md)

## Global Constraints

- **Français** pour les docstrings, commentaires et messages ; noms de
  symboles en français quand ils sont nouveaux, à l'anglaise quand ils
  prolongent l'existant.
- **TDD strict** : aucun code de production sans un test qu'on a vu échouer.
  Chaque correction est prouvée par une mutation ciblée.
- **Aucun mock** : les fonctions réseau reçoivent leur transport en
  paramètre, comme `fetch_legs_async(queries, *, search=None)` le fait déjà.
- **`SELF_TRANSFER_LEG_PRICE_CEILING = 5000`** reste inchangé et devient
  documenté comme filtre de bruit, pas comme critère utilisateur.
- **`SELF_TRANSFER_LEGS_PER_SEARCH = 8`** reste le nombre d'options par
  recherche ; **K = 2** est le nombre d'options A/R dont le retour est résolu.
- **Un avertissement par cause**, compté et non répété, jamais consommé par
  un autre — convention du dépôt.
- Le classement final ne doit **jamais** perdre une offre parce qu'une étape
  facultative a échoué (leçon du run du 2026-10-17).

## Review Focus

Cinq classes d'entrée que la spec implique sans qu'aucune tâche ne les
exerce naturellement. Chacune reçoit son test dans la tâche propriétaire.

1. **Une recherche A/R qui ne rend aucun itinéraire** — le couple (combo,
   hub) doit tomber proprement sous `retour:aucun`, sans exception ni perte
   des autres couples. *(Tâche 6)*
2. **Un horaire de retour avec espace fine insécable** (U+202F entre l'heure
   et AM/PM) — `strptime` échoue sur une espace littérale, donc chaque
   correspondance de retour rendrait `None` et toutes les offres seraient
   jetées en silence. *(Tâche 5)*
3. **Une ligne de retour sans horaire lisible** — la ligne doit être écartée
   individuellement, les autres restant exploitables. *(Tâche 5)*
4. **Une collision de cache entre `ow:` et `rt:`** de mêmes aéroports et même
   date de départ — doit être structurellement impossible. *(Tâche 1)*
5. **Un retour qui arrive APRÈS le départ de leg4** — correspondance
   négative, l'offre doit être écartée et non construite avec une durée
   absurde. *(Tâche 9)*

---

### Task 1 : `LegQuery`, le type de requête de tronçon

**Files:**
- Create: `self_transfer_query.py`
- Test: `tests/test_self_transfer_query.py`

**Interfaces:**
- Consumes: rien (module sans import du dépôt, pour qu'aucun cycle ne soit
  possible — même règle que `search_request.py`)
- Produces: `LegQuery(depart: date, retour: date | None, origine: str,
  destination: str)`, gelé et hachable ; `.est_aller_retour -> bool` ;
  `.cle_cache -> str`

- [ ] **Step 1 : écrire les tests qui échouent**

```python
"""Une requête de tronçon : aller simple ou aller-retour, sans ambiguïté."""

from datetime import date

import pytest

from self_transfer_query import LegQuery


def test_un_aller_simple_n_a_pas_de_retour():
    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    assert q.est_aller_retour is False


def test_un_aller_retour_porte_ses_deux_dates():
    q = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")
    assert q.est_aller_retour is True
    assert q.retour == date(2027, 5, 21)


def test_les_cles_de_cache_des_deux_familles_ne_peuvent_pas_se_percuter():
    """Review Focus n°4.

    Mêmes aéroports, même date de départ : sans préfixe porté par le TYPE,
    un aller simple CDG→MAD du 28 avril et un aller-retour CDG↔MAD partant
    le 28 avril écriraient dans le même fichier. Le cache rendrait alors un
    prix d'aller-retour pour un aller simple — une erreur silencieuse qui
    fausserait tous les totaux sans rien casser.
    """
    simple = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    retour = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "CDG", "MAD")
    assert simple.cle_cache != retour.cle_cache
    assert simple.cle_cache.startswith("ow:")
    assert retour.cle_cache.startswith("rt:")


def test_deux_aller_retours_de_retours_differents_ont_des_cles_differentes():
    """Le couplage des deux dates est précisément ce qui distingue une clé
    A/R : l'oublier ferait servir le prix d'un séjour de 21 nuits pour un
    séjour de 24."""
    a = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")
    b = LegQuery(date(2027, 4, 28), date(2027, 5, 24), "MAD", "LIM")
    assert a.cle_cache != b.cle_cache


def test_la_requete_est_hachable_donc_deduplicable():
    """`collect_leg_queries` rend un `set` : sans hachabilité, la
    déduplication — qui fait tomber 540 recherches à 75 — disparaît."""
    a = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    b = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    assert a == b
    assert len({a, b}) == 1


def test_la_requete_est_immuable():
    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    with pytest.raises(Exception):
        q.origine = "ORY"
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_self_transfer_query.py -q`
Expected : FAIL avec `ModuleNotFoundError: No module named 'self_transfer_query'`

- [ ] **Step 3 : écrire l'implémentation minimale**

```python
"""La requête d'un tronçon : aller simple ou aller-retour.

Aucun import du dépôt, délibérément : ce module est consommé par
`self_transfer_builder` et par `cache`, donc tout import entrant créerait un
cycle. Même règle que `search_request.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class LegQuery:
    """Un tronçon à chercher.

    `retour is None` signifie aller simple. Le type existe pour que cette
    distinction soit NOMMÉE plutôt que devinée d'une sentinelle à chaque
    site d'appel : la clé de cache en dérive ici, donc aucun appelant ne
    peut l'oublier.
    """

    depart: date
    retour: date | None
    origine: str
    destination: str

    @property
    def est_aller_retour(self) -> bool:
        return self.retour is not None

    @property
    def cle_cache(self) -> str:
        """Préfixée par famille, donc sans collision possible.

        Un aller simple CDG→MAD du 28 avril et un aller-retour CDG↔MAD
        partant le 28 avril partagent dates et aéroports : sans le préfixe,
        ils écriraient dans le même fichier et le cache rendrait un prix
        d'A/R pour un aller simple. Le préfixe est porté par le TYPE et non
        par l'appelant, donc il n'y a pas quatre sites à garder en phase.
        """
        if self.retour is None:
            return f"ow:{self.depart.isoformat()}:{self.origine}:{self.destination}"
        return (f"rt:{self.depart.isoformat()}:{self.retour.isoformat()}:"
                f"{self.origine}:{self.destination}")
```

- [ ] **Step 4 : lancer les tests pour les voir passer**

Run : `uv run pytest tests/test_self_transfer_query.py -q`
Expected : PASS, 6 tests

- [ ] **Step 5 : prouver par mutation**

```bash
# Le préfixe disparaît → la collision redevient possible
python3 -c "
import pathlib
p=pathlib.Path('self_transfer_query.py'); s=p.read_text(encoding='utf-8')
p.write_text(s.replace('f\"ow:{self.depart.isoformat()}','f\"{self.depart.isoformat()}',1),encoding='utf-8')"
uv run pytest tests/test_self_transfer_query.py -q   # DOIT échouer
git checkout self_transfer_query.py
```
Expected : `test_les_cles_de_cache_des_deux_familles_ne_peuvent_pas_se_percuter` échoue

- [ ] **Step 6 : commit**

```bash
git add self_transfer_query.py tests/test_self_transfer_query.py
git commit -m "feat(self-transfer): LegQuery, le type de requête de tronçon"
```

---

### Task 2 : le cache indexé par `LegQuery`

**Files:**
- Modify: `cache.py` — ajouter `get_leg_cache` / `save_leg_cache` à côté de
  `_one_way_key` (ligne 33), `get_one_way_cache` (166), `save_one_way_cache` (186)
- Test: `tests/test_cache_leg_query.py`

**Interfaces:**
- Consumes: `LegQuery` de la tâche 1
- Produces: `get_leg_cache(query: LegQuery) -> list | None`,
  `save_leg_cache(query: LegQuery, flights: list) -> None`

Les fonctions `get_one_way_cache` / `save_one_way_cache` **restent en place**
jusqu'à la tâche 4, qui les retire une fois leur dernier appelant migré.
Les supprimer ici casserait `search_one_way` avant que son remplaçant existe.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
from datetime import date

from cache import get_leg_cache, save_leg_cache
from self_transfer_query import LegQuery


def _isole(tmp_path, monkeypatch):
    """Le cache écrit sur disque : chaque test a le sien."""
    import cache
    monkeypatch.setattr(cache, "ONE_WAY_CACHE", str(tmp_path / "ow"))


def test_un_aller_simple_se_relit_tel_qu_ecrit(tmp_path, monkeypatch):
    _isole(tmp_path, monkeypatch)
    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    save_leg_cache(q, [{"price": "€84"}])
    assert get_leg_cache(q) == [{"price": "€84"}]


def test_un_aller_retour_n_ecrase_pas_l_aller_simple(tmp_path, monkeypatch):
    """Review Focus n°4, vérifié sur le DISQUE et non sur la seule chaîne.

    La tâche 1 prouve que les clés diffèrent ; ici on prouve que les deux
    familles cohabitent réellement dans le même répertoire.
    """
    _isole(tmp_path, monkeypatch)
    simple = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    retour = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "CDG", "MAD")

    save_leg_cache(simple, [{"price": "€84"}])
    save_leg_cache(retour, [{"price": "€210"}])

    assert get_leg_cache(simple) == [{"price": "€84"}]
    assert get_leg_cache(retour) == [{"price": "€210"}]


def test_une_cle_jamais_ecrite_rend_none(tmp_path, monkeypatch):
    _isole(tmp_path, monkeypatch)
    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    assert get_leg_cache(q) is None


def test_une_liste_vide_est_un_resultat_et_non_une_absence(tmp_path, monkeypatch):
    """« Aucun vol » est une information qui coûte une requête : la
    recacher évite de la repayer à chaque run. `None` et `[]` doivent donc
    rester distincts."""
    _isole(tmp_path, monkeypatch)
    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    save_leg_cache(q, [])
    assert get_leg_cache(q) == []
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_cache_leg_query.py -q`
Expected : FAIL avec `ImportError: cannot import name 'get_leg_cache' from 'cache'`

- [ ] **Step 3 : écrire l'implémentation**

Ajouter dans `cache.py`, juste après `save_one_way_cache` :

```python
def _chemin_leg(query) -> str:
    """Fichier d'une requête de tronçon.

    La clé vient du TYPE (`LegQuery.cle_cache`) et non d'une composition
    locale : c'est ce qui garantit qu'un aller simple et un aller-retour de
    mêmes dates ne peuvent pas se percuter. Les `:` sont remplacés parce
    qu'ils ne sont pas portables en nom de fichier.
    """
    return f"{ONE_WAY_CACHE}/{query.cle_cache.replace(':', '_')}.json"


def get_leg_cache(query):
    """Vols en cache pour cette requête, ou `None` si jamais écrite.

    `None` et `[]` sont DISTINCTS : « aucun vol » est un résultat qui a
    coûté une requête, et le recacher évite de la repayer.
    """
    _ensure_cache_dirs()
    filepath = _chemin_leg(query)
    if not os.path.exists(filepath):
        return None
    with open(filepath, encoding="utf-8") as f:
        data = json.load(f)
    if not _is_cache_valid(data.get("cached_at", "")):
        return None
    return data.get("flights", [])


def save_leg_cache(query, flights: list) -> None:
    _ensure_cache_dirs()
    with open(_chemin_leg(query), "w", encoding="utf-8") as f:
        json.dump({"cached_at": datetime.now().isoformat(),
                   "flights": flights}, f, default=str)
```

- [ ] **Step 4 : lancer les tests pour les voir passer**

Run : `uv run pytest tests/test_cache_leg_query.py -q`
Expected : PASS, 4 tests

- [ ] **Step 5 : lancer la suite entière**

Run : `uv run pytest tests/ -q`
Expected : PASS, aucune régression (les fonctions `*_one_way_*` sont intactes)

- [ ] **Step 6 : commit**

```bash
git add cache.py tests/test_cache_leg_query.py
git commit -m "feat(cache): indexation par LegQuery, sans collision entre familles"
```

---

### Task 3 : `collect_leg_queries` rend des `LegQuery`

**Files:**
- Modify: `scrapers/self_transfer_builder.py:26-52` (`collect_leg_queries`)
- Test: `tests/test_self_transfer_builder.py`

**Interfaces:**
- Consumes: `LegQuery` (tâche 1)
- Produces: `collect_leg_queries(combos, hubs) -> set[LegQuery]` — cinq
  requêtes par (combo, hub) : quatre allers simples court-courrier et **une**
  requête A/R long-courrier

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_le_long_courrier_devient_une_seule_requete_aller_retour():
    """Le cœur du sous-projet.

    Avant : deux allers simples `(J, hub→arr)` et `(R, arr→hub)`, chacun au
    plein tarif unidirectionnel. Après : une requête A/R, qui porte le prix
    que les compagnies classiques réservent au voyage complet.
    """
    from datetime import date
    from scrapers.self_transfer_builder import collect_leg_queries
    from self_transfer_query import LegQuery

    combos = [(date(2027, 4, 28), date(2027, 5, 21), 23, "CDG", "LIM")]
    queries = collect_leg_queries(combos, ["MAD"])

    long_courrier = [q for q in queries if q.est_aller_retour]
    assert long_courrier == [
        LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")
    ]
    # Et AUCUN aller simple sur le long-courrier.
    assert not [q for q in queries
                if not q.est_aller_retour and q.origine == "MAD"
                and q.destination == "LIM"]


def test_le_court_courrier_reste_en_allers_simples_panaches():
    """121 € sur l'offre mesurée, contre 1142 € pour le long-courrier : le
    panachage y rapporte plus qu'une remise A/R incertaine."""
    from datetime import date
    from scrapers.self_transfer_builder import collect_leg_queries
    from self_transfer_query import LegQuery

    combos = [(date(2027, 4, 28), date(2027, 5, 21), 23, "CDG", "LIM")]
    queries = collect_leg_queries(combos, ["MAD"])

    assert LegQuery(date(2027, 4, 28), None, "CDG", "MAD") in queries
    assert LegQuery(date(2027, 5, 21), None, "MAD", "CDG") in queries


def test_les_variantes_veille_et_lendemain_survivent():
    """Elles captent la nuit au hub, souvent bien moins chère : l'offre
    mesurée à 1233 € passait par une escale de 14 h à Barcelone."""
    from datetime import date
    from scrapers.self_transfer_builder import collect_leg_queries
    from self_transfer_query import LegQuery

    combos = [(date(2027, 4, 28), date(2027, 5, 21), 23, "CDG", "LIM")]
    queries = collect_leg_queries(combos, ["MAD"])

    assert LegQuery(date(2027, 4, 27), None, "CDG", "MAD") in queries
    assert LegQuery(date(2027, 5, 22), None, "MAD", "CDG") in queries


def test_cinq_requetes_par_couple_combo_hub():
    """Six avant, cinq après : les deux allers simples long-courrier
    fusionnent en une requête A/R."""
    from datetime import date
    from scrapers.self_transfer_builder import collect_leg_queries

    combos = [(date(2027, 4, 28), date(2027, 5, 21), 23, "CDG", "LIM")]
    assert len(collect_leg_queries(combos, ["MAD"])) == 5


def test_un_hub_egal_au_depart_ou_a_l_arrivee_est_ignore():
    from datetime import date
    from scrapers.self_transfer_builder import collect_leg_queries

    combos = [(date(2027, 4, 28), date(2027, 5, 21), 23, "CDG", "LIM")]
    assert collect_leg_queries(combos, ["CDG"]) == set()
    assert collect_leg_queries(combos, ["LIM"]) == set()
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_self_transfer_builder.py -q -k "long_courrier or court_courrier or variantes or cinq_requetes"`
Expected : FAIL — `collect_leg_queries` rend encore des tuples, donc
`q.est_aller_retour` lève `AttributeError: 'tuple' object has no attribute`

- [ ] **Step 3 : écrire l'implémentation**

Remplacer le corps de `collect_leg_queries` :

```python
def collect_leg_queries(
    combos: list[tuple], hubs: list[str],
) -> set[LegQuery]:
    """Ensemble des recherches nécessaires — sans aucun appel réseau.

    Première des trois passes. Plusieurs combos partagent massivement leurs
    tronçons court-courrier, donc collecter d'abord les clés uniques évite
    de payer deux fois la même recherche.

    **Cinq requêtes par (combo, hub) et non six** : le long-courrier, qui
    demandait deux allers simples, devient un seul aller-retour. Mesuré le
    2026-10-17, c'est 90 % du prix d'une offre self-transfer (1142 € sur
    1263), et la partie que la tarification unidirectionnelle punit le plus
    durement. Le court-courrier, à 121 €, garde ses allers simples : le
    panachage y rapporte davantage qu'une remise A/R incertaine.

    Attention au compte : une clé A/R couple DEUX dates, donc elle
    déduplique bien moins qu'un aller simple. Sur les combos du run du
    2026-10-17 : 54 clés deviennent 75.
    """
    queries: set[LegQuery] = set()
    for date_aller, date_retour, _duration, dep, arrival in combos:
        for hub in hubs:
            if hub == dep or hub == arrival:
                continue
            # Court-courrier : allers simples, panachables entre eux.
            queries.add(LegQuery(date_aller, None, dep, hub))
            queries.add(LegQuery(date_retour, None, hub, dep))
            # Long-courrier : UN aller-retour.
            queries.add(LegQuery(date_aller, date_retour, hub, arrival))
            if SELF_TRANSFER_TEST_DAY_BEFORE:
                queries.add(
                    LegQuery(date_aller - timedelta(days=1), None, dep, hub))
                queries.add(
                    LegQuery(date_retour + timedelta(days=1), None, hub, dep))
    return queries
```

Ajouter en tête de `scrapers/self_transfer_builder.py`, après
`from models import FlightOffer` :

```python
from self_transfer_query import LegQuery
```

- [ ] **Step 4 : lancer les tests pour les voir passer**

Run : `uv run pytest tests/test_self_transfer_builder.py -q -k "long_courrier or court_courrier or variantes or cinq_requetes or hub_egal"`
Expected : PASS, 5 tests

- [ ] **Step 5 : prouver par mutation**

```bash
python3 -c "
import pathlib
p=pathlib.Path('scrapers/self_transfer_builder.py'); s=p.read_text(encoding='utf-8')
p.write_text(s.replace('queries.add(LegQuery(date_aller, date_retour, hub, arrival))','queries.add(LegQuery(date_aller, None, hub, arrival))',1),encoding='utf-8')"
uv run pytest tests/test_self_transfer_builder.py -q   # DOIT échouer
git checkout scrapers/self_transfer_builder.py
```
Expected : `test_le_long_courrier_devient_une_seule_requete_aller_retour` échoue

- [ ] **Step 6 : commit**

```bash
git add scrapers/self_transfer_builder.py tests/test_self_transfer_builder.py
git commit -m "feat(self-transfer): le long-courrier devient une requête A/R"
```

---

### Task 4 : `search_leg`, aller simple ou aller-retour

**Files:**
- Modify: `scrapers/self_transfer_builder.py:177-216` — `search_one_way`
  devient `search_leg`
- Modify: `cache.py` — retirer `get_one_way_cache` / `save_one_way_cache` /
  `_one_way_key`, dont ce changement supprime le dernier appelant
- Test: `tests/test_self_transfer_builder.py`

**Interfaces:**
- Consumes: `LegQuery` (tâche 1), `get_leg_cache` / `save_leg_cache` (tâche 2)
- Produces: `search_leg(query: LegQuery, max_results: int) -> list`

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_un_aller_simple_appelle_get_flights_avec_un_seul_tronçon(monkeypatch):
    from datetime import date
    from scrapers import self_transfer_builder as stb
    from self_transfer_query import LegQuery

    vus = {}

    def faux_get_flights(**kwargs):
        vus.update(kwargs)
        class R:
            flights = []
        return R()

    monkeypatch.setattr(stb, "get_flights", faux_get_flights)
    monkeypatch.setattr(stb, "USE_CACHE", False)

    stb.search_leg(LegQuery(date(2027, 4, 28), None, "CDG", "MAD"), 8)

    assert vus["trip"] == "one-way"
    assert len(vus["flight_data"]) == 1
    assert vus["flight_data"][0].date == "2027-04-28"


def test_un_aller_retour_appelle_get_flights_avec_deux_tronçons(monkeypatch):
    """Les deux `FlightData` et `trip="round-trip"` : c'est ce qui fait
    apparaître le tarif A/R que l'aller simple cachait."""
    from datetime import date
    from scrapers import self_transfer_builder as stb
    from self_transfer_query import LegQuery

    vus = {}

    def faux_get_flights(**kwargs):
        vus.update(kwargs)
        class R:
            flights = []
        return R()

    monkeypatch.setattr(stb, "get_flights", faux_get_flights)
    monkeypatch.setattr(stb, "USE_CACHE", False)

    stb.search_leg(LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM"), 8)

    assert vus["trip"] == "round-trip"
    assert len(vus["flight_data"]) == 2
    aller, retour = vus["flight_data"]
    assert (aller.date, aller.from_airport, aller.to_airport) == (
        "2027-04-28", "MAD", "LIM")
    assert (retour.date, retour.from_airport, retour.to_airport) == (
        "2027-05-21", "LIM", "MAD")


def test_le_plafond_de_prix_ecarte_les_aberrations_dans_les_deux_regimes():
    """`SELF_TRANSFER_LEG_PRICE_CEILING` reste un filtre de BRUIT et non un
    critère utilisateur. Il plafonnait un segment et plafonne désormais
    aussi un aller-retour : à 5000 €, il n'écarte que des aberrations dans
    les deux cas, et le descendre écarterait des A/R légitimes."""
    from datetime import date
    from scrapers import self_transfer_builder as stb
    from self_transfer_query import LegQuery

    class Vol:
        def __init__(self, p):
            self.price = p

    def faux_get_flights(**kwargs):
        class R:
            flights = [Vol("€20"), Vol("€600"), Vol("€9000")]
        return R()

    import pytest
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(stb, "get_flights", faux_get_flights)
    monkeypatch.setattr(stb, "USE_CACHE", False)
    try:
        out = stb.search_leg(
            LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM"), 8)
        assert [v.price for v in out] == ["€600"]
    finally:
        monkeypatch.undo()


def test_le_cache_est_consulte_avant_le_reseau(tmp_path, monkeypatch):
    from datetime import date
    import cache
    from scrapers import self_transfer_builder as stb
    from self_transfer_query import LegQuery

    monkeypatch.setattr(cache, "ONE_WAY_CACHE", str(tmp_path / "ow"))
    monkeypatch.setattr(stb, "USE_CACHE", True)

    def interdit(**kwargs):
        raise AssertionError("le réseau ne devait pas être appelé")

    monkeypatch.setattr(stb, "get_flights", interdit)

    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    cache.save_leg_cache(q, [{"price": "€84"}])
    assert stb.search_leg(q, 8) == [{"price": "€84"}]
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_self_transfer_builder.py -q -k "search_leg or aller_simple_appelle or aller_retour_appelle or plafond or cache_est_consulte"`
Expected : FAIL avec `AttributeError: module 'scrapers.self_transfer_builder' has no attribute 'search_leg'`

- [ ] **Step 3 : écrire l'implémentation**

Remplacer `search_one_way` par :

```python
def search_leg(query: LegQuery, max_results: int) -> list:
    """Cherche les vols d'un tronçon, aller simple ou aller-retour.

    L'aller simple devient un CAS PARTICULIER plutôt qu'une fonction à
    part : une seule `FlightData` et `trip="one-way"` au lieu de deux et
    `"round-trip"`. Tout le reste — cache, plafond, tri, troncature — est
    commun, donc il n'y a pas deux chemins à garder en phase.

    Pour un aller-retour, `result.flights` rend les itinéraires ALLER,
    chacun étiqueté du prix TOTAL du voyage. Le retour n'est pas encore
    choisi : c'est `resolve_long_haul_async` (tâche 6) qui le découvre.
    """
    if USE_CACHE:
        cached = get_leg_cache(query)
        if cached is not None:
            return cached[:max_results]

    trajets = [FlightData(date=query.depart.isoformat(),
                          from_airport=query.origine,
                          to_airport=query.destination)]
    if query.est_aller_retour:
        trajets.append(FlightData(date=query.retour.isoformat(),
                                  from_airport=query.destination,
                                  to_airport=query.origine))

    try:
        result = get_flights(
            flight_data=trajets,
            trip="round-trip" if query.est_aller_retour else "one-way",
            seat="economy",
            passengers=Passengers(adults=1),
            fetch_mode="local",
        )
        if not result.flights:
            if USE_CACHE:
                save_leg_cache(query, [])
            return []

        # Plafond de BRUIT et non critère utilisateur : il écarte les
        # aberrations de parsing, pas les offres chères. À 5000 € il joue le
        # même rôle sur un segment et sur un aller-retour complet.
        valid = [
            f for f in result.flights
            if 30 < parse_price(f.price) < SELF_TRANSFER_LEG_PRICE_CEILING
        ]
        valid.sort(key=lambda f: parse_price(f.price))
        result_list = valid[:max_results * 2]   # cache un peu plus

        if USE_CACHE:
            save_leg_cache(query, result_list)
        return result_list[:max_results]
    except Exception as e:
        sens = "⇄" if query.est_aller_retour else "→"
        print(f"      ⚠️  {query.origine}{sens}{query.destination} "
              f"{query.depart}: {type(e).__name__}: {str(e)[:60]}")
        return []
```

Mettre à jour l'import en tête du fichier :

```python
from cache import get_leg_cache, save_leg_cache
```

Puis retirer de `cache.py` les trois symboles devenus sans appelant :
`_one_way_key` (ligne 33), `get_one_way_cache` (166), `save_one_way_cache` (186).

- [ ] **Step 4 : lancer les tests pour les voir passer**

Run : `uv run pytest tests/ -q`
Expected : PASS — si un test échoue sur `get_one_way_cache`, c'est qu'il
testait la fonction retirée : le convertir à `get_leg_cache`, ne pas le
supprimer (sa garantie reste valable).

- [ ] **Step 5 : prouver par mutation**

```bash
python3 -c "
import pathlib
p=pathlib.Path('scrapers/self_transfer_builder.py'); s=p.read_text(encoding='utf-8')
p.write_text(s.replace('trip=\"round-trip\" if query.est_aller_retour else \"one-way\"','trip=\"one-way\"',1),encoding='utf-8')"
uv run pytest tests/ -q   # DOIT échouer
git checkout scrapers/self_transfer_builder.py
```
Expected : `test_un_aller_retour_appelle_get_flights_avec_deux_tronçons` échoue

- [ ] **Step 6 : commit**

```bash
git add scrapers/self_transfer_builder.py cache.py tests/
git commit -m "feat(self-transfer): search_leg traite l'aller simple comme un cas particulier"
```

---

### Task 5 : les lignes d'itinéraire portent leurs horaires

**Files:**
- Modify: `scrapers/booking_panel.py:1251-1261` (`ItineraryRow`) et
  `parse_itinerary_rows` (1263)
- Test: `tests/test_booking_panel_itinerary_times.py`
- Fixture: `tests/fixtures/return_rows_with_times.html` (synthétique, créée
  à l'étape 1 — aucune capture authentifiée n'entre au dépôt)

**Interfaces:**
- Consumes: rien
- Produces: `ItineraryRow(price: float | None, segments: tuple[SegmentRef, ...],
  heure_depart: str | None, heure_arrivee: str | None)` — les heures au
  format nu `"7:05 AM"`, espace NORMALISÉE

**Pourquoi cette tâche existe.** Sondé sur une page réelle le 2026-10-17 :
les lignes `li.pIav2d` portent bien les horaires, mais `ItineraryRow` ne les
expose pas. Sans l'heure d'arrivée du retour, la correspondance au hub
(leg3→leg4) n'est pas calculable et toute la stratégie A/R s'effondre.

- [ ] **Step 1 : créer la fixture et écrire les tests qui échouent**

Créer `tests/fixtures/return_rows_with_times.html` :

```html
<!doctype html><html><body><ul>
<li class="pIav2d"><div>7:05&#8239;AM – 5:05&#8239;PM</div><div>€733</div></li>
<li class="pIav2d"><div>1:40&#8239;PM – 9:20&#8239;PM</div><div>€812</div></li>
<li class="pIav2d"><div>horaire illisible</div><div>€900</div></li>
</ul></body></html>
```

`&#8239;` est l'espace fine insécable U+202F : c'est exactement ce que Google
sert, et une fixture avec une espace ordinaire ne prouverait rien.

```python
"""Les lignes de retour doivent livrer leurs horaires, normalisés."""

import pathlib

from scrapers.booking_panel import parse_itinerary_rows

FIXTURE = (pathlib.Path(__file__).parent / "fixtures"
           / "return_rows_with_times.html").read_text(encoding="utf-8")


def test_une_ligne_livre_son_heure_de_depart_et_d_arrivee():
    rows = parse_itinerary_rows(FIXTURE)
    assert rows[0].heure_depart == "7:05 AM"
    assert rows[0].heure_arrivee == "5:05 PM"


def test_l_espace_fine_insecable_est_normalisee():
    """Review Focus n°2.

    Google sépare l'heure de AM/PM par U+202F (espace fine insécable).
    `strptime`, avec une espace littérale dans son format, échoue dessus —
    et `parse_time_str` rendrait alors `None` pour CHAQUE retour, donc
    `calculate_layover_minutes` rendrait `None`, donc
    `build_offer_from_legs` écarterait toutes les offres. En silence.
    """
    rows = parse_itinerary_rows(FIXTURE)
    assert " " not in rows[0].heure_depart
    assert rows[0].heure_depart == "7:05 AM"       # espace ORDINAIRE
    # Et la normalisation doit survivre à un aller-retour par strptime.
    from datetime import datetime
    assert datetime.strptime(f"{rows[0].heure_depart} May 21 2027",
                             "%I:%M %p %b %d %Y")


def test_une_ligne_sans_horaire_lisible_rend_none_sans_casser_les_autres():
    """Review Focus n°3. Une ligne abîmée ne doit pas emporter la page."""
    rows = parse_itinerary_rows(FIXTURE)
    assert len(rows) == 3
    assert rows[2].heure_depart is None
    assert rows[2].heure_arrivee is None
    assert rows[0].heure_depart == "7:05 AM"       # les autres sont intactes


def test_le_prix_reste_lu_comme_avant():
    """Garantie préexistante que l'ajout ne doit pas perdre."""
    rows = parse_itinerary_rows(FIXTURE)
    assert rows[0].price == 733.0
    assert rows[1].price == 812.0
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_booking_panel_itinerary_times.py -q`
Expected : FAIL avec `AttributeError: 'ItineraryRow' object has no attribute 'heure_depart'`

- [ ] **Step 3 : écrire l'implémentation**

Dans `scrapers/booking_panel.py`, ajouter près des autres motifs :

```python
#: Une heure telle que Google la sert. `\s*` est OBLIGATOIRE et non
#: cosmétique : l'espace avant AM/PM est U+202F (espace fine insécable), que
#: `\s` couvre mais qu'une espace littérale ne couvre pas. Mesuré le
#: 2026-10-17 sur une page de retours réelle.
_HEURE_RE = re.compile(r"\d{1,2}:\d{2}\s*(?:AM|PM)")
```

Étendre le dataclass :

```python
@dataclass(frozen=True)
class ItineraryRow:
    """Une ligne de résultats : prix, segments et horaires.

    `heure_depart` / `heure_arrivee` sont les deux premiers horaires de la
    ligne, dans l'ordre où Google les écrit, NORMALISÉS à l'espace
    ordinaire pour que `strptime` les accepte. `None` quand la ligne n'en
    porte pas deux de lisibles : c'est une donnée absente, pas une donnée
    défavorable, et l'appelant décide de son importance.
    """
    price: float | None
    segments: tuple[SegmentRef, ...]
    heure_depart: str | None = None
    heure_arrivee: str | None = None
```

Et, dans `parse_itinerary_rows`, pour chaque ligne :

```python
        heures = [
            # U+202F → espace ordinaire : `strptime` attend la seconde.
            " ".join(h.split())
            for h in _HEURE_RE.findall(noeud.text() or "")
        ]
        depart = heures[0] if len(heures) >= 2 else None
        arrivee = heures[1] if len(heures) >= 2 else None
```

puis passer `heure_depart=depart, heure_arrivee=arrivee` à la construction de
`ItineraryRow`.

- [ ] **Step 4 : lancer les tests pour les voir passer**

Run : `uv run pytest tests/ -q`
Expected : PASS — les deux champs ont des valeurs par défaut, donc aucun
appelant existant d'`ItineraryRow` ne casse.

- [ ] **Step 5 : prouver par mutation**

```bash
# `\s*` devient une espace littérale : U+202F n'est plus reconnue
python3 -c "
import pathlib
p=pathlib.Path('scrapers/booking_panel.py'); s=p.read_text(encoding='utf-8')
p.write_text(s.replace(r'\d{1,2}:\d{2}\s*(?:AM|PM)', r'\d{1,2}:\d{2} (?:AM|PM)',1),encoding='utf-8')"
uv run pytest tests/test_booking_panel_itinerary_times.py -q   # DOIT échouer
git checkout scrapers/booking_panel.py
```
Expected : `test_l_espace_fine_insecable_est_normalisee` échoue

- [ ] **Step 6 : commit**

```bash
git add scrapers/booking_panel.py tests/test_booking_panel_itinerary_times.py tests/fixtures/return_rows_with_times.html
git commit -m "feat(panneau): les lignes d'itinéraire livrent leurs horaires normalisés"
```

---

### Task 6 : résoudre le retour du long-courrier, borné à K=2

**Files:**
- Create: `scrapers/long_haul.py`
- Test: `tests/test_long_haul.py`

**Interfaces:**
- Consumes: `LegQuery` (tâche 1), `ItineraryRow` avec horaires (tâche 5),
  `resolve_return_segments_async` et `TfsLeg` de `booking_panel`
- Produces:
  - `RetourResolu(name, price, departure, arrival, duration, segments)` —
    imite les attributs d'un `Flight` fast-flights, pour que
    `build_offer_from_legs` n'ait pas à distinguer
  - `OptionLongCourrier(aller, retour: RetourResolu, prix_total: float)`
  - `async resolve_long_haul_async(query, options, *, k=2, resoudre, date_retour) -> tuple[list[OptionLongCourrier], list[str]]`
    — rend les options complétées **et** les avertissements

**Pourquoi K=2.** Chaque résolution coûte une requête. À huit options par
clé ce serait 360 requêtes de plus : exclu. Avec une seule option, si son
horaire ne connecte avec aucun leg1, le couple (combo, hub) est perdu
*silencieusement*, pour une raison d'horaire indiscernable d'une absence de
vol. Deux options donnent une vraie chance de connecter.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
"""Le retour d'un aller-retour long-courrier, résolu et borné."""

from datetime import date

import pytest

from scrapers.long_haul import OptionLongCourrier, resolve_long_haul_async
from self_transfer_query import LegQuery

REQUETE = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")


class VolAller:
    """Imite un `Flight` fast-flights."""
    def __init__(self, prix, nom="Plus Ultra"):
        self.price = prix
        self.name = nom
        self.departure = "11:00 AM on Wed, Apr 28"
        self.arrival = "5:35 PM on Wed, Apr 28"
        self.duration = "12 hr 35 min"
        self.segments = ()


def _resolveur(reponses):
    """Doublure du résolveur réseau : rend des lignes déjà parsées."""
    async def resoudre(query, aller):
        return reponses.pop(0)
    return resoudre


class Ligne:
    def __init__(self, heure_depart, heure_arrivee, nom="Plus Ultra"):
        self.heure_depart = heure_depart
        self.heure_arrivee = heure_arrivee
        self.segments = ()
        self.name = nom


async def test_seules_k_options_sont_completees():
    """Le budget réseau est la contrainte dure : huit options complétées
    coûteraient 360 requêtes de plus sur un run."""
    options = [VolAller("€600"), VolAller("€650"), VolAller("€700")]
    appels = []

    async def resoudre(query, aller):
        appels.append(aller.price)
        return Ligne("1:40 PM", "9:20 PM")

    completees, _ = await resolve_long_haul_async(
        REQUETE, options, k=2, resoudre=resoudre,
        date_retour=date(2027, 5, 21))

    assert len(completees) == 2
    assert appels == ["€600", "€650"]      # les DEUX moins chères


async def test_le_prix_total_vient_de_l_aller_retour_et_non_du_tronçon():
    """Une recherche A/R étiquette chaque itinéraire aller du prix TOTAL.
    Le compter une seule fois est tout l'objet du sous-projet : l'additionner
    au retour doublerait le long-courrier."""
    completees, _ = await resolve_long_haul_async(
        REQUETE, [VolAller("€600")], k=2,
        resoudre=lambda q, a: _async(Ligne("1:40 PM", "9:20 PM")),
        date_retour=date(2027, 5, 21))

    assert completees[0].prix_total == 600.0
    # Le tronçon retour ne porte AUCUN prix propre, sans quoi
    # `build_offer_from_legs` l'ajouterait au total.
    assert completees[0].retour.price == "€0"


async def test_les_horaires_du_retour_recoivent_leur_date():
    """`parse_time_str` coupe sur « on » : une heure nue rend None, donc
    toutes les correspondances de retour seraient rejetées en silence."""
    completees, _ = await resolve_long_haul_async(
        REQUETE, [VolAller("€600")], k=2,
        resoudre=lambda q, a: _async(Ligne("1:40 PM", "9:20 PM")),
        date_retour=date(2027, 5, 21))

    assert completees[0].retour.departure == "1:40 PM on Fri, May 21"
    assert completees[0].retour.arrival == "9:20 PM on Fri, May 21"
    # Et le format doit réellement traverser le parseur du dépôt.
    from utils import parse_time_str
    assert parse_time_str(completees[0].retour.arrival) is not None


async def test_une_resolution_qui_echoue_retire_son_option_et_pas_les_autres():
    """Leçon du run du 2026-10-17 : une étape facultative qui échoue ne doit
    jamais emporter ce qui a réussi."""
    async def resoudre(query, aller):
        if aller.price == "€600":
            raise RuntimeError("timeout")
        return Ligne("1:40 PM", "9:20 PM")

    completees, avertissements = await resolve_long_haul_async(
        REQUETE, [VolAller("€600"), VolAller("€650")], k=2,
        resoudre=resoudre, date_retour=date(2027, 5, 21))

    assert len(completees) == 1
    assert completees[0].prix_total == 650.0
    assert any(w.startswith("retour:irresolu") for w in avertissements)


async def test_aucune_option_resolue_est_signale_distinctement():
    """Review Focus n°1. « Pas de vol » et « pas lu » appellent des actions
    différentes : une seule étiquette les confondrait."""
    async def resoudre(query, aller):
        raise RuntimeError("timeout")

    completees, avertissements = await resolve_long_haul_async(
        REQUETE, [VolAller("€600"), VolAller("€650")], k=2,
        resoudre=resoudre, date_retour=date(2027, 5, 21))

    assert completees == []
    assert any(w.startswith("retour:aucun") for w in avertissements)


async def test_une_liste_d_options_vide_ne_leve_pas():
    """Review Focus n°1, autre entrée : une recherche A/R sans itinéraire."""
    completees, avertissements = await resolve_long_haul_async(
        REQUETE, [], k=2,
        resoudre=lambda q, a: _async(Ligne("1:40 PM", "9:20 PM")),
        date_retour=date(2027, 5, 21))

    assert completees == []
    assert any(w.startswith("retour:aucun") for w in avertissements)


async def test_une_ligne_sans_horaire_est_ecartee():
    """Review Focus n°3 au niveau de l'option : sans horaire, la
    correspondance au hub n'est pas calculable, donc l'option est inutile."""
    completees, avertissements = await resolve_long_haul_async(
        REQUETE, [VolAller("€600")], k=2,
        resoudre=lambda q, a: _async(Ligne(None, None)),
        date_retour=date(2027, 5, 21))

    assert completees == []
    assert any("retour:" in w for w in avertissements)


async def _async(valeur):
    return valeur
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_long_haul.py -q`
Expected : FAIL avec `ModuleNotFoundError: No module named 'scrapers.long_haul'`

- [ ] **Step 3 : écrire l'implémentation**

```python
"""Le long-courrier d'une offre self-transfer, acheté en aller-retour.

Une recherche A/R ne rend PAS des paires appariées : elle rend des
itinéraires ALLER, chacun étiqueté du prix TOTAL du voyage. Le retour n'est
pas encore choisi, donc ses horaires sont inconnus — et sans eux, la
correspondance au hub au retour (leg3→leg4) n'est pas calculable.

Ce module résout ce retour, en réemployant le mécanisme d'épinglage déjà
présent pour le scraper principal : on épingle l'aller, Google énumère les
retours.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from utils import parse_price


@dataclass(frozen=True)
class RetourResolu:
    """Le tronçon retour, dans la forme qu'attend `build_offer_from_legs`.

    Imite les attributs d'un `Flight` fast-flights pour que la construction
    d'offre n'ait pas à distinguer d'où vient chaque tronçon.

    `price` vaut toujours `"€0"` : le prix du voyage long-courrier est porté
    PAR L'ALLER (c'est le total de l'aller-retour). L'ajouter ici le
    compterait deux fois, ce qui est exactement le défaut que ce
    sous-projet corrige.
    """
    name: str
    price: str
    departure: str
    arrival: str
    duration: str
    segments: tuple


@dataclass(frozen=True)
class OptionLongCourrier:
    aller: object
    retour: RetourResolu
    prix_total: float


def _horaire_date(heure: str, jour: date) -> str:
    """Recolle sa date à une heure nue.

    `parse_time_str` coupe sur « on » et parse `"%I:%M %p %b %d %Y"` : une
    heure sans date rend `None`, donc `calculate_layover_minutes` rendrait
    `None`, donc TOUTES les offres seraient écartées. En silence.
    """
    return f"{heure} on {jour.strftime('%a, %b %d')}"


async def resolve_long_haul_async(
    query, options, *, k: int = 2, resoudre, date_retour: date,
) -> tuple[list[OptionLongCourrier], list[str]]:
    """Complète les `k` options les moins chères de leur retour.

    Chaque résolution coûte une requête. À huit options par clé ce serait
    360 requêtes de plus sur un run : d'où le bornage. Avec k=1, une option
    dont l'horaire ne connecte avec aucun leg1 ferait perdre le couple
    (combo, hub) silencieusement, pour une raison indiscernable d'une
    absence de vol.

    Rend `(options complétées, avertissements)`. Une résolution qui échoue
    retire SON option et laisse les autres vivre.
    """
    avertissements: list[str] = []
    route = f"{query.origine}⇄{query.destination} {query.depart}"

    if not options:
        return [], [f"retour:aucun {route} — aucun itinéraire aller"]

    completees: list[OptionLongCourrier] = []
    for aller in options[:k]:
        try:
            ligne = await resoudre(query, aller)
        except Exception as exc:
            avertissements.append(
                f"retour:irresolu {route} ({type(exc).__name__})")
            continue
        if ligne is None or not ligne.heure_depart or not ligne.heure_arrivee:
            avertissements.append(
                f"retour:irresolu {route} — horaires illisibles")
            continue
        completees.append(OptionLongCourrier(
            aller=aller,
            retour=RetourResolu(
                name=getattr(ligne, "name", "") or getattr(aller, "name", ""),
                price="€0",
                departure=_horaire_date(ligne.heure_depart, date_retour),
                arrival=_horaire_date(ligne.heure_arrivee, date_retour),
                duration="",
                segments=tuple(getattr(ligne, "segments", ()) or ()),
            ),
            prix_total=parse_price(aller.price),
        ))

    if not completees:
        avertissements.append(
            f"retour:aucun {route} — aucune option complétée sur {len(options[:k])}")
    return completees, avertissements
```

- [ ] **Step 4 : lancer les tests pour les voir passer**

Run : `uv run pytest tests/test_long_haul.py -q`
Expected : PASS, 7 tests

- [ ] **Step 5 : prouver par mutation**

```bash
# Le retour reçoit le prix de l'aller → le long-courrier est compté deux fois
python3 -c "
import pathlib
p=pathlib.Path('scrapers/long_haul.py'); s=p.read_text(encoding='utf-8')
p.write_text(s.replace('price=\"€0\",','price=aller.price,',1),encoding='utf-8')"
uv run pytest tests/test_long_haul.py -q   # DOIT échouer
git checkout scrapers/long_haul.py

# La date n'est plus recollée → parse_time_str rend None partout
python3 -c "
import pathlib
p=pathlib.Path('scrapers/long_haul.py'); s=p.read_text(encoding='utf-8')
p.write_text(s.replace('return f\"{heure} on {jour.strftime(\'%a, %b %d\')}\"','return heure',1),encoding='utf-8')"
uv run pytest tests/test_long_haul.py -q   # DOIT échouer
git checkout scrapers/long_haul.py
```
Expected : `test_le_prix_total_vient_de_l_aller_retour_et_non_du_tronçon` puis
`test_les_horaires_du_retour_recoivent_leur_date` échouent

- [ ] **Step 6 : commit**

```bash
git add scrapers/long_haul.py tests/test_long_haul.py
git commit -m "feat(self-transfer): résolution du retour long-courrier, bornée à K=2"
```

---

### Task 7 : `fetch_legs_async` travaille sur des `LegQuery`

**Files:**
- Modify: `scrapers/self_transfer_builder.py:54-108` (`fetch_legs_async`)
- Test: `tests/test_self_transfer_builder.py`

**Interfaces:**
- Consumes: `LegQuery` (tâche 1), `search_leg` (tâche 4),
  `resolve_long_haul_async` (tâche 6)
- Produces: `fetch_legs_async(queries: set[LegQuery], *, search=None,
  resoudre=None) -> tuple[dict[LegQuery, list], list[str]]` — les valeurs
  sont des `list` de vols pour les allers simples et des
  `list[OptionLongCourrier]` pour les aller-retours
- Produces: `cle_retour(query: LegQuery, aller) -> str` dans
  `self_transfer_query.py`, et `get_return_cache(cle) / save_return_cache(cle,
  donnees)` dans `cache.py`

- [ ] **Step 1 : écrire les tests qui échouent**

```python
async def test_chaque_requete_est_resolue_exactement_une_fois():
    from datetime import date
    from scrapers.self_transfer_builder import fetch_legs_async
    from self_transfer_query import LegQuery

    appels = []

    def search(query, max_results):
        appels.append(query)
        return [{"price": "€84"}]

    queries = {
        LegQuery(date(2027, 4, 28), None, "CDG", "MAD"),
        LegQuery(date(2027, 5, 21), None, "MAD", "CDG"),
    }
    legs, _ = await fetch_legs_async(queries, search=search)

    assert len(appels) == 2
    assert set(legs) == queries


async def test_un_aller_retour_passe_par_la_resolution_du_retour():
    """Le long-courrier ne peut pas être consommé brut : ses options n'ont
    pas d'horaire de retour."""
    from datetime import date
    from scrapers.self_transfer_builder import fetch_legs_async
    from scrapers.long_haul import OptionLongCourrier, RetourResolu
    from self_transfer_query import LegQuery

    class Vol:
        price = "€600"
        name = "Plus Ultra"

    async def resoudre(query, options, *, k, date_retour):
        return [OptionLongCourrier(
            aller=Vol(),
            retour=RetourResolu("Plus Ultra", "€0",
                                "1:40 PM on Fri, May 21",
                                "9:20 PM on Fri, May 21", "", ()),
            prix_total=600.0,
        )], []

    q = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")
    legs, _ = await fetch_legs_async(
        {q}, search=lambda query, n: [Vol()], resoudre=resoudre)

    assert isinstance(legs[q][0], OptionLongCourrier)
    assert legs[q][0].prix_total == 600.0


async def test_un_echec_isole_rend_une_liste_vide_et_pas_une_exception():
    """Une combinaison manquante vaut mieux qu'un run perdu."""
    from datetime import date
    from scrapers.self_transfer_builder import fetch_legs_async
    from self_transfer_query import LegQuery

    def search(query, max_results):
        if query.origine == "CRL":
            raise RuntimeError("timeout")
        return [{"price": "€84"}]

    bonne = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    mauvaise = LegQuery(date(2027, 4, 28), None, "CRL", "MAD")
    legs, _ = await fetch_legs_async({bonne, mauvaise}, search=search)

    assert legs[mauvaise] == []
    assert legs[bonne] == [{"price": "€84"}]


async def test_les_avertissements_du_retour_remontent():
    """Sans remontée, `retour:irresolu` resterait invisible et on ne
    saurait pas distinguer « pas de vol » de « pas lu »."""
    from datetime import date
    from scrapers.self_transfer_builder import fetch_legs_async
    from self_transfer_query import LegQuery

    class Vol:
        price = "€600"
        name = "Plus Ultra"

    async def resoudre(query, options, *, k, date_retour):
        return [], ["retour:aucun MAD⇄LIM 2027-04-28 — aucune option complétée sur 2"]

    q = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")
    _, avertissements = await fetch_legs_async(
        {q}, search=lambda query, n: [Vol()], resoudre=resoudre)

    assert any(w.startswith("retour:aucun") for w in avertissements)
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_self_transfer_builder.py -q -k "resolue_exactement or passe_par_la_resolution or echec_isole or avertissements_du_retour"`
Expected : FAIL — `fetch_legs_async` déballe encore `date_dep, from_ap, to_ap = key`,
donc `ValueError: not enough values to unpack`

- [ ] **Step 3 : écrire l'implémentation**

```python
async def fetch_legs_async(
    queries: set[LegQuery], *, search=None, resoudre=None,
) -> tuple[dict[LegQuery, list], list[str]]:
    """Résout chaque requête exactement une fois, en parallèle.

    Deuxième passe. Les allers simples rendent des vols bruts ; les
    aller-retours rendent des `OptionLongCourrier`, parce que leurs options
    ne sont pas consommables telles quelles — il leur manque l'horaire du
    retour, que `resolve_long_haul_async` découvre.

    Un échec isolé donne une liste vide pour cette requête, jamais une
    exception propagée : une combinaison manquante vaut mieux qu'un run
    perdu.
    """
    search = search or search_leg
    resoudre = resoudre or _resoudre_long_courrier
    semaphore = asyncio.Semaphore(PARALLEL_WORKERS)
    results: dict[LegQuery, list] = {}
    avertissements: list[str] = []
    errors: list[str] = []
    lock = asyncio.Lock()

    async def resolve(query: LegQuery):
        # Le try englobe TOUT le corps, pas seulement l'appel réseau : une
        # exception dans le throttle ou dans l'écriture sous verrou
        # s'échapperait vers `asyncio.gather` et perdrait toutes les clés
        # déjà résolues, pas seulement celle-ci.
        try:
            async with semaphore:
                vols = await asyncio.to_thread(
                    search, query, SELF_TRANSFER_LEGS_PER_SEARCH)
                await asyncio.sleep(random.uniform(THROTTLE_MIN, THROTTLE_MAX))
            if query.est_aller_retour:
                options, warns = await resoudre(
                    query, vols or [], k=2, date_retour=query.retour)
                async with lock:
                    results[query] = options
                    avertissements.extend(warns)
            else:
                async with lock:
                    results[query] = vols or []
        except Exception as exc:
            sens = "⇄" if query.est_aller_retour else "→"
            async with lock:
                results[query] = []
                errors.append(
                    f"{query.origine}{sens}{query.destination} "
                    f"{query.depart} ({exc!r})")

    await asyncio.gather(*(resolve(q) for q in queries))

    # Agrégé, pas un message par clé : un balayage sur un scraper connu pour
    # ses timeouts en produirait des dizaines.
    if errors:
        apercu = ", ".join(sorted(errors)[:10])
        reste = f" … (+{len(errors) - 10})" if len(errors) > 10 else ""
        print(f"⚠️  {len(errors)} recherche(s) en erreur, "
              f"ignorée(s) : {apercu}{reste}")

    return results, avertissements
```

Ajouter, juste au-dessus, l'adaptateur réseau par défaut :

```python
async def _resoudre_long_courrier(query, options, *, k, date_retour):
    """Résolveur réel : épingle l'aller et lit les retours offerts.

    Isolé dans sa propre fonction pour que `fetch_legs_async` reste
    testable sans réseau — même couture que le paramètre `search`.
    """
    from scrapers.booking_panel import (
        ROWS_READY, TfsLeg, build_tfs, fetch_html_async,
        parse_itinerary_rows, search_url,
    )
    from scrapers.long_haul import resolve_long_haul_async

    async def une(query_, aller):
        legs = [
            TfsLeg(date=query_.depart.isoformat(),
                   from_iata=query_.origine, to_iata=query_.destination,
                   segments=tuple(getattr(aller, "segments", ()) or ())),
            TfsLeg(date=query_.retour.isoformat(),
                   from_iata=query_.destination, to_iata=query_.origine,
                   segments=()),
        ]
        html = await fetch_html_async(
            search_url(build_tfs(legs, trip="round-trip"), locale="en-US"),
            ROWS_READY)
        lignes = [r for r in parse_itinerary_rows(html) if r.heure_depart]
        if not lignes:
            return None
        # Le moins cher, comme `resolve_return_segments_async` : c'est déjà
        # l'hypothèse du prix que Google affiche sur la ligne aller.
        return min(lignes, key=lambda r: r.price if r.price is not None else 0)

    return await resolve_long_haul_async(
        query, options, k=k, resoudre=une, date_retour=date_retour)
```

- [ ] **Step 3bis : le cache des retours résolus**

Sans lui, chaque run repaie quatre-vingt-dix résolutions — la partie
coûteuse de tout le sous-projet. Écrire d'abord ces tests :

```python
def test_deux_allers_differents_ne_partagent_pas_leur_cache_de_retour():
    """Les retours offerts DÉPENDENT de l'aller épinglé : une clé qui
    omettrait le vol aller rendrait les retours d'un autre itinéraire,
    avec des horaires faux et donc une correspondance calculée sur rien."""
    from datetime import date
    from scrapers.booking_panel import SegmentRef
    from self_transfer_query import LegQuery, cle_retour

    q = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")

    class Aller:
        def __init__(self, *segs):
            self.segments = segs

    a = Aller(SegmentRef("MAD", "LIM", "PU", "301", "2027-04-28"))
    b = Aller(SegmentRef("MAD", "LIM", "IB", "6651", "2027-04-28"))

    assert cle_retour(q, a) != cle_retour(q, b)
    assert cle_retour(q, a).startswith("rtr:")
    assert "PU301" in cle_retour(q, a)


def test_un_aller_a_escale_porte_ses_deux_numeros_dans_l_ordre():
    from datetime import date
    from scrapers.booking_panel import SegmentRef
    from self_transfer_query import LegQuery, cle_retour

    q = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")

    class Aller:
        segments = (SegmentRef("MAD", "BOG", "AV", "11", "2027-04-28"),
                    SegmentRef("BOG", "LIM", "AV", "52", "2027-04-28"))

    assert cle_retour(q, Aller()).endswith("AV11-AV52")


def test_un_aller_sans_segment_reste_cachable():
    """Un vol dont les segments n'ont pas été capturés ne doit pas faire
    lever la construction de clé : il partage alors le sort des autres
    sans segment, ce qui est une dégradation acceptable — jamais une
    exception au milieu d'un run."""
    from datetime import date
    from self_transfer_query import LegQuery, cle_retour

    q = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")

    class Aller:
        segments = ()

    assert cle_retour(q, Aller()).endswith(":")
```

Run : `uv run pytest tests/test_self_transfer_query.py -q`
Expected : FAIL avec `ImportError: cannot import name 'cle_retour'`

Ajouter dans `self_transfer_query.py` :

```python
def cle_retour(query: LegQuery, aller) -> str:
    """Clé de cache des retours offerts pour un aller donné.

    Le vol ALLER fait partie de la clé, et ce n'est pas optionnel : les
    retours que Google propose dépendent de l'aller épinglé. Une clé qui
    l'omettrait servirait les retours d'un autre itinéraire — avec des
    horaires faux, donc une correspondance au hub calculée sur rien, et
    aucun moyen de s'en apercevoir.

    Même piège de collision que `cle_cache` entre aller simple et
    aller-retour, et même parade : la clé est dérivée ici, pas composée
    par l'appelant.
    """
    numeros = "-".join(
        f"{s.carrier}{s.number}"
        for s in (getattr(aller, "segments", ()) or ())
    )
    return (f"rtr:{query.depart.isoformat()}:{query.retour.isoformat()}:"
            f"{query.origine}:{query.destination}:{numeros}")
```

Et dans `cache.py`, à côté de `get_leg_cache` :

```python
def get_return_cache(cle: str):
    """Retour résolu en cache, ou `None`. Mêmes règles que `get_leg_cache`."""
    _ensure_cache_dirs()
    filepath = f"{ONE_WAY_CACHE}/{cle.replace(':', '_')}.json"
    if not os.path.exists(filepath):
        return None
    with open(filepath, encoding="utf-8") as f:
        data = json.load(f)
    if not _is_cache_valid(data.get("cached_at", "")):
        return None
    return data.get("retour")


def save_return_cache(cle: str, donnees) -> None:
    _ensure_cache_dirs()
    filepath = f"{ONE_WAY_CACHE}/{cle.replace(':', '_')}.json"
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump({"cached_at": datetime.now().isoformat(),
                   "retour": donnees}, f, default=str)
```

Enfin, dans `_resoudre_long_courrier`, envelopper `une()` :

```python
    async def une(query_, aller):
        from cache import get_return_cache, save_return_cache
        from self_transfer_query import cle_retour

        cle = cle_retour(query_, aller)
        if USE_CACHE:
            cache_hit = get_return_cache(cle)
            if cache_hit is not None:
                return _Ligne(**cache_hit) if cache_hit else None

        legs = [
            TfsLeg(date=query_.depart.isoformat(),
                   from_iata=query_.origine, to_iata=query_.destination,
                   segments=tuple(getattr(aller, "segments", ()) or ())),
            TfsLeg(date=query_.retour.isoformat(),
                   from_iata=query_.destination, to_iata=query_.origine,
                   segments=()),
        ]
        html = await fetch_html_async(
            search_url(build_tfs(legs, trip="round-trip"), locale="en-US"),
            ROWS_READY)
        lignes = [r for r in parse_itinerary_rows(html) if r.heure_depart]
        if not lignes:
            if USE_CACHE:
                save_return_cache(cle, {})
            return None
        meilleure = min(
            lignes, key=lambda r: r.price if r.price is not None else 0)
        donnees = {"heure_depart": meilleure.heure_depart,
                   "heure_arrivee": meilleure.heure_arrivee,
                   "name": ""}
        if USE_CACHE:
            save_return_cache(cle, donnees)
        return _Ligne(**donnees)
```

avec, au niveau module de `scrapers/self_transfer_builder.py` :

```python
@dataclass(frozen=True)
class _Ligne:
    """La forme minimale qu'attend `resolve_long_haul_async`, relisible
    depuis le cache. Un `ItineraryRow` complet n'est pas sérialisable tel
    quel (ses `SegmentRef` sont des objets), et seuls les horaires sont
    nécessaires au calcul de correspondance."""
    heure_depart: str | None
    heure_arrivee: str | None
    name: str = ""
    segments: tuple = ()
```

et `from dataclasses import dataclass` en tête du fichier.

Run : `uv run pytest tests/test_self_transfer_query.py -q`
Expected : PASS, 9 tests

- [ ] **Step 3ter : prouver le cache par mutation**

```bash
# La clé perd le vol aller → deux allers différents se percutent
python3 -c "
import pathlib
p=pathlib.Path('self_transfer_query.py'); s=p.read_text(encoding='utf-8')
p.write_text(s.replace('f\"{query.origine}:{query.destination}:{numeros}\"','f\"{query.origine}:{query.destination}:\"',1),encoding='utf-8')"
uv run pytest tests/test_self_transfer_query.py -q   # DOIT échouer
git checkout self_transfer_query.py
```
Expected : `test_deux_allers_differents_ne_partagent_pas_leur_cache_de_retour` échoue

- [ ] **Step 4 : lancer les tests pour les voir passer**

Run : `uv run pytest tests/test_self_transfer_builder.py -q`
Expected : PASS — les tests qui appelaient `fetch_legs_async` et
recevaient un seul dict doivent déballer le couple `(legs, avertissements)`.
Les adapter, ne pas les supprimer.

- [ ] **Step 5 : prouver par mutation**

```bash
# Les avertissements du retour cessent de remonter
python3 -c "
import pathlib
p=pathlib.Path('scrapers/self_transfer_builder.py'); s=p.read_text(encoding='utf-8')
p.write_text(s.replace('                    avertissements.extend(warns)','                    pass',1),encoding='utf-8')"
uv run pytest tests/test_self_transfer_builder.py -q   # DOIT échouer
git checkout scrapers/self_transfer_builder.py
```
Expected : `test_les_avertissements_du_retour_remontent` échoue

- [ ] **Step 6 : commit**

```bash
git add scrapers/self_transfer_builder.py tests/test_self_transfer_builder.py
git commit -m "feat(self-transfer): fetch_legs_async résout aussi le retour long-courrier"
```

---

### Task 8 : trois billets au lieu de quatre

**Files:**
- Modify: `scrapers/booking_enrichment.py:60-69` (`self_transfer_segments_field`)
- Test: `tests/test_booking_enrichment_async.py`

**Interfaces:**
- Consumes: `TfsLeg`, `format_segment_refs` (existants)
- Produces: `self_transfer_segments_field(billets: Sequence[Sequence[TfsLeg]]) -> str`
  — prend désormais des **groupes** de tronçons, un groupe par billet

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_le_long_courrier_forme_un_seul_billet():
    """Trois billets et non quatre : leg2 et leg3 sont un aller-retour, donc
    un seul contrat. C'est ce qui divise par deux les frais de réservation
    et l'exposition à l'annulation."""
    from scrapers.booking_enrichment import self_transfer_segments_field
    from scrapers.booking_panel import SegmentRef, TfsLeg

    def leg(frm, to, jour, vol):
        return TfsLeg(date=jour, from_iata=frm, to_iata=to,
                      segments=(SegmentRef(frm, to, vol[:2], vol[2:], jour),))

    champ = self_transfer_segments_field([
        [leg("CDG", "MAD", "2027-04-28", "IB572")],                  # billet 1
        [leg("MAD", "LIM", "2027-04-28", "PU301"),
         leg("LIM", "MAD", "2027-05-21", "PU302")],                  # billet 2
        [leg("MAD", "CDG", "2027-05-21", "IB573")],                  # billet 3
    ])

    from scrapers.booking_panel import parse_segment_refs_field
    billets = parse_segment_refs_field(champ)
    assert len(billets) == 3
    assert len(billets[1]) == 2          # le long-courrier porte deux tronçons


def test_un_tronçon_non_epinglable_annule_tout_le_champ():
    """Garantie préexistante : enrichir une partie seulement donnerait un
    prix qui ne correspond à aucun voyage réel."""
    from scrapers.booking_enrichment import self_transfer_segments_field
    from scrapers.booking_panel import TfsLeg

    muet = TfsLeg(date="2027-04-28", from_iata="CDG", to_iata="MAD",
                  segments=())
    assert self_transfer_segments_field([[muet]]) == ""
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_booking_enrichment_async.py -q -k "seul_billet or non_epinglable"`
Expected : FAIL — `is_pinnable(leg)` reçoit une liste, donc `AttributeError`

- [ ] **Step 3 : écrire l'implémentation**

```python
def self_transfer_segments_field(billets: Sequence[Sequence[TfsLeg]]) -> str:
    """Sérialise les BILLETS d'une offre self-transfer.

    Prend des groupes de tronçons et non des tronçons plats : depuis que le
    long-courrier s'achète en aller-retour, leg2 et leg3 sont un seul
    contrat. Un voyage via hub compte donc trois billets — court-courrier
    aller, long-courrier A/R, court-courrier retour — et non quatre.

    Tout ou rien : enrichir une partie seulement donnerait un prix qui ne
    correspond à aucun voyage réel. Chaque tronçon garde TOUS ses segments,
    pour la même raison qu'`outbound_segments_field`.
    """
    plats = [leg for billet in billets for leg in billet]
    if not all(is_pinnable(leg) for leg in plats):
        return ""
    return format_segment_refs([list(billet) for billet in billets])
```

- [ ] **Step 4 : lancer les tests pour les voir passer**

Run : `uv run pytest tests/ -q`
Expected : FAIL sur `build_offer_from_legs`, qui passe encore une liste
plate — c'est la tâche 9 qui l'adapte. Vérifier que les échecs se limitent
à ce site, puis passer à la tâche 9 sans commiter un arbre rouge.

- [ ] **Step 5 : adapter l'appelant dans le même commit**

Dans `build_offer_from_legs`, remplacer la construction de `segments_field`
par la forme groupée (le code complet est à la tâche 9, étape 3). Relancer :

Run : `uv run pytest tests/ -q`
Expected : PASS

- [ ] **Step 6 : commit**

```bash
git add scrapers/booking_enrichment.py scrapers/self_transfer_builder.py tests/
git commit -m "feat(self-transfer): trois billets, le long-courrier n'en formant qu'un"
```

---

### Task 9 : `build_offer_from_legs` additionne trois prix

**Files:**
- Modify: `scrapers/self_transfer_builder.py:218-335`
- Test: `tests/test_self_transfer_builder.py`

**Interfaces:**
- Consumes: `OptionLongCourrier` (tâche 6),
  `self_transfer_segments_field` groupé (tâche 8)
- Produces: `build_offer_from_legs(leg1, long_courrier: OptionLongCourrier,
  leg4, date_aller_leg1, date_retour_leg4, duration, dep, arrival, hub,
  request) -> FlightOffer | None`

La signature perd `leg2`, `leg3`, `date_aller_leg2` et `date_retour_leg3` :
tous viennent désormais de `long_courrier` et de `query.depart` / `.retour`.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def _option(prix_total=600.0):
    from scrapers.long_haul import OptionLongCourrier, RetourResolu

    class Aller:
        price = f"€{prix_total:.0f}"
        name = "Plus Ultra"
        departure = "11:00 AM on Wed, Apr 28"
        arrival = "5:35 PM on Wed, Apr 28"
        duration = "12 hr 35 min"
        segments = ()

    return OptionLongCourrier(
        aller=Aller(),
        retour=RetourResolu("Plus Ultra", "€0",
                            "1:40 PM on Fri, May 21",
                            "9:20 PM on Fri, May 21", "", ()),
        prix_total=prix_total,
    )


def _court(prix, depart, arrivee, nom="Iberia"):
    class Vol:
        price = f"€{prix}"
        name = nom
        duration = "2 hr 10 min"
        segments = ()
    Vol.departure = depart
    Vol.arrival = arrivee
    return Vol()


def test_le_total_additionne_trois_prix_et_non_quatre():
    """Le cœur du correctif. Le long-courrier porte un prix d'ALLER-RETOUR :
    l'additionner avec un prix de retour le compterait deux fois."""
    from datetime import date
    from scrapers.self_transfer_builder import build_offer_from_legs
    from search_request import LegSpec, SearchRequest

    requete = SearchRequest(
        departure_from=date(2027, 4, 1), departure_to=date(2027, 6, 1),
        legs=(LegSpec(("CDG",), ("LIM",), ("wed",), (23,)),
              LegSpec(("LIM",), ("CDG",), ("fri",))),
        max_duration_hours=40, min_price=100, max_price=5000,
        baggage="cabin",
    )
    offre = build_offer_from_legs(
        _court(84, "6:00 AM on Wed, Apr 28", "8:10 AM on Wed, Apr 28"),
        _option(600.0),
        _court(90, "11:00 PM on Fri, May 21", "1:10 AM on Sat, May 22"),
        date(2027, 4, 28), date(2027, 5, 21),
        23, "CDG", "LIM", "MAD", requete,
    )
    assert offre is not None
    assert offre.prix_billet == 84 + 600 + 90       # et non 84+600+0+90+…


def test_une_correspondance_de_retour_impossible_ecarte_l_offre():
    """Review Focus n°5 : le retour arrive APRÈS le départ de leg4.

    `calculate_layover_minutes` rend `None` sur un delta négatif, et
    l'offre doit être écartée — jamais construite avec une durée absurde.
    """
    from datetime import date
    from scrapers.self_transfer_builder import build_offer_from_legs
    from search_request import LegSpec, SearchRequest

    requete = SearchRequest(
        departure_from=date(2027, 4, 1), departure_to=date(2027, 6, 1),
        legs=(LegSpec(("CDG",), ("LIM",), ("wed",), (23,)),
              LegSpec(("LIM",), ("CDG",), ("fri",))),
        max_duration_hours=40, min_price=100, max_price=5000,
        baggage="cabin",
    )
    offre = build_offer_from_legs(
        _court(84, "6:00 AM on Wed, Apr 28", "8:10 AM on Wed, Apr 28"),
        _option(600.0),                       # retour arrive 9:20 PM le 21
        _court(90, "8:00 AM on Fri, May 21",  # mais leg4 part 8:00 AM
               "10:10 AM on Fri, May 21"),
        date(2027, 4, 28), date(2027, 5, 21),
        23, "CDG", "LIM", "MAD", requete,
    )
    assert offre is None
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_self_transfer_builder.py -q -k "trois_prix or correspondance_de_retour"`
Expected : FAIL avec `TypeError: build_offer_from_legs() missing N required
positional arguments`

- [ ] **Step 3 : écrire l'implémentation**

Dans `build_offer_from_legs`, remplacer la signature et les trois endroits
qui dépendent de leg2/leg3 :

```python
def build_offer_from_legs(
    leg1, long_courrier, leg4,
    date_aller_leg1: date, date_retour_leg4: date,
    duration: int, dep: str, arrival: str, hub: str,
    request,
) -> FlightOffer | None:
    """Construit une offre à partir de trois BILLETS.

    Le voyage garde ses quatre tronçons — l'aller et le retour du
    long-courrier sont `long_courrier.aller` et `long_courrier.retour` —
    mais il ne s'achète plus qu'en trois contrats. `long_courrier.prix_total`
    est le prix de l'ALLER-RETOUR : y ajouter un prix de retour le
    compterait deux fois, ce qui est exactement le défaut corrigé ici.
    """
    try:
        leg2 = long_courrier.aller
        leg3 = long_courrier.retour
        date_aller_leg2 = date_aller_leg1          # même jour que l'arrivée au hub
        date_retour_leg3 = date_retour_leg4
```

(le reste du corps est inchangé jusqu'au calcul du prix)

```python
        prix_total_billet = (parse_price(leg1.price)
                             + long_courrier.prix_total
                             + parse_price(leg4.price))
```

et, pour les billets :

```python
        segments_field = self_transfer_segments_field([
            [TfsLeg(date=date_aller_leg1.isoformat(), from_iata=dep,
                    to_iata=hub,
                    segments=tuple(getattr(leg1, "segments", ()) or ()))],
            [TfsLeg(date=date_aller_leg2.isoformat(), from_iata=hub,
                    to_iata=arrival,
                    segments=tuple(getattr(leg2, "segments", ()) or ())),
             TfsLeg(date=date_retour_leg3.isoformat(), from_iata=arrival,
                    to_iata=hub,
                    segments=tuple(getattr(leg3, "segments", ()) or ()))],
            [TfsLeg(date=date_retour_leg4.isoformat(), from_iata=hub,
                    to_iata=dep,
                    segments=tuple(getattr(leg4, "segments", ()) or ()))],
        ])
```

Enfin, dans `legs_detail`, remplacer le prix du leg3 — qui vaut `€0` — par
une mention du contrat :

```python
            f"Retour leg3 ({date_retour_leg3.isoformat()}): {arrival}→{hub} "
            f"({leg3.name}, inclus dans l'A/R) "
```

- [ ] **Step 4 : lancer les tests pour les voir passer**

Run : `uv run pytest tests/ -q`
Expected : PASS

- [ ] **Step 5 : prouver par mutation**

```bash
python3 -c "
import pathlib
p=pathlib.Path('scrapers/self_transfer_builder.py'); s=p.read_text(encoding='utf-8')
p.write_text(s.replace('+ long_courrier.prix_total','+ long_courrier.prix_total + parse_price(leg3.price)',1),encoding='utf-8')"
uv run pytest tests/test_self_transfer_builder.py -q   # DOIT échouer
git checkout scrapers/self_transfer_builder.py
```
Expected : `test_le_total_additionne_trois_prix_et_non_quatre` échoue

- [ ] **Step 6 : commit**

```bash
git add scrapers/self_transfer_builder.py tests/test_self_transfer_builder.py
git commit -m "feat(self-transfer): le total additionne trois billets"
```

---

### Task 10 : `combine_offers` croise trois tronçons

**Files:**
- Modify: `scrapers/self_transfer_builder.py:110-175` (`combine_offers`) et
  `336-356` (`try_combinations`)
- Test: `tests/test_self_transfer_builder.py`

**Interfaces:**
- Consumes: `OptionLongCourrier` (tâche 6), `build_offer_from_legs` (tâche 9)
- Produces: `combine_offers(combos, hubs, legs: dict[LegQuery, list],
  request) -> list[FlightOffer]` ; `try_combinations(legs1, long_courriers,
  legs4, leg1_date, leg4_date, duration, dep, arrival, hub, request)`

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_le_croisement_porte_sur_trois_troncons_et_non_quatre():
    """8 × 2 × 8 = 128 combinaisons par (combo, hub), contre 8⁴ = 4096 :
    moins de combinaisons explorées, mais correctement tarifées."""
    from datetime import date
    from scrapers.self_transfer_builder import try_combinations
    from search_request import LegSpec, SearchRequest

    requete = SearchRequest(
        departure_from=date(2027, 4, 1), departure_to=date(2027, 6, 1),
        legs=(LegSpec(("CDG",), ("LIM",), ("wed",), (23,)),
              LegSpec(("LIM",), ("CDG",), ("fri",))),
        max_duration_hours=40, min_price=100, max_price=5000,
        baggage="cabin",
    )
    offres = try_combinations(
        [_court(84, "6:00 AM on Wed, Apr 28", "8:10 AM on Wed, Apr 28")],
        [_option(600.0), _option(650.0)],
        [_court(90, "11:00 PM on Fri, May 21", "1:10 AM on Sat, May 22")],
        date(2027, 4, 28), date(2027, 5, 21),
        23, "CDG", "LIM", "MAD", requete,
    )
    assert len(offres) == 2                 # 1 × 2 × 1
    assert sorted(o.prix_billet for o in offres) == [774.0, 824.0]


def test_un_long_courrier_absent_fait_tomber_le_couple_proprement():
    """Review Focus n°1 au niveau de la combinaison : aucune exception, et
    les autres hubs restent explorés."""
    from datetime import date
    from scrapers.self_transfer_builder import combine_offers
    from self_transfer_query import LegQuery
    from search_request import LegSpec, SearchRequest

    requete = SearchRequest(
        departure_from=date(2027, 4, 1), departure_to=date(2027, 6, 1),
        legs=(LegSpec(("CDG",), ("LIM",), ("wed",), (23,)),
              LegSpec(("LIM",), ("CDG",), ("fri",))),
        max_duration_hours=40, min_price=100, max_price=5000,
        baggage="cabin",
    )
    combos = [(date(2027, 4, 28), date(2027, 5, 21), 23, "CDG", "LIM")]
    legs = {
        LegQuery(date(2027, 4, 28), None, "CDG", "MAD"):
            [_court(84, "6:00 AM on Wed, Apr 28", "8:10 AM on Wed, Apr 28")],
        LegQuery(date(2027, 5, 21), None, "MAD", "CDG"):
            [_court(90, "11:00 PM on Fri, May 21", "1:10 AM on Sat, May 22")],
        LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM"): [],
    }
    assert combine_offers(combos, ["MAD"], legs, requete) == []
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_self_transfer_builder.py -q -k "croisement_porte or long_courrier_absent"`
Expected : FAIL avec `TypeError: try_combinations() takes N positional arguments`

- [ ] **Step 3 : écrire l'implémentation**

```python
def try_combinations(
    legs1_list, long_courriers, legs4_list,
    leg1_date, leg4_date, duration, dep, arrival, hub, request,
) -> list[FlightOffer]:
    """Croise leg1 × long-courrier × leg4.

    Trois boucles et non quatre : leg2 et leg3 arrivent APPARIÉS d'un même
    billet, donc ils ne se croisent plus entre eux. Le produit passe de
    8⁴ = 4096 à 8 × 2 × 8 = 128 par couple (combo, hub) — moins de
    combinaisons explorées, mais correctement tarifées.
    """
    valid_offers = []
    for l1 in legs1_list:
        for lc in long_courriers:
            for l4 in legs4_list:
                offer = build_offer_from_legs(
                    l1, lc, l4, leg1_date, leg4_date,
                    duration, dep, arrival, hub, request,
                )
                if offer:
                    valid_offers.append(offer)
    return valid_offers
```

Et dans `combine_offers`, remplacer la lecture des quatre tronçons :

```python
            legs1_same_day = legs.get(LegQuery(date_aller, None, dep, hub), [])
            legs1_day_before = (
                legs.get(LegQuery(day_before, None, dep, hub), [])
                if SELF_TRANSFER_TEST_DAY_BEFORE else []
            )
            long_courriers = legs.get(
                LegQuery(date_aller, date_retour, hub, arrival), [])
            legs4_same_day = legs.get(LegQuery(date_retour, None, hub, dep), [])
            legs4_day_after = (
                legs.get(LegQuery(day_after, None, hub, dep), [])
                if SELF_TRANSFER_TEST_DAY_BEFORE else []
            )

            if not long_courriers:
                continue
```

puis l'appel :

```python
                    candidates.extend(try_combinations(
                        legs1, long_courriers, legs4,
                        leg1_date, leg4_date,
                        duration, dep, arrival, hub, request,
                    ))
```

- [ ] **Step 4 : lancer les tests pour les voir passer**

Run : `uv run pytest tests/ -q`
Expected : PASS

- [ ] **Step 5 : prouver par mutation**

```bash
python3 -c "
import pathlib
p=pathlib.Path('scrapers/self_transfer_builder.py'); s=p.read_text(encoding='utf-8')
p.write_text(s.replace('            if not long_courriers:\n                continue','            pass',1),encoding='utf-8')"
uv run pytest tests/test_self_transfer_builder.py -q   # DOIT échouer
git checkout scrapers/self_transfer_builder.py
```
Expected : `test_un_long_courrier_absent_fait_tomber_le_couple_proprement` échoue

- [ ] **Step 6 : commit**

```bash
git add scrapers/self_transfer_builder.py tests/test_self_transfer_builder.py
git commit -m "feat(self-transfer): le croisement porte sur trois tronçons"
```

---

### Task 11 : câblage de l'orchestrateur et vérification de bout en bout

**Files:**
- Modify: `scrapers/self_transfer_builder.py:386-432`
  (`run_self_transfer_builder_async`)
- Test: `tests/test_self_transfer_builder.py`, `tests/test_call_arity.py`

**Interfaces:**
- Consumes: tout ce qui précède
- Produces: rien de nouveau — cette tâche relie et vérifie

**Pourquoi elle existe.** La revue du sous-projet 1 a trouvé deux appels qui
n'avaient pas suivi un changement de signature, et les deux faisaient planter
le point d'entrée AVANT le premier appel réseau. Ce plan change sept
signatures : `test_call_arity.py` doit rester vert, et une fumigation doit
prouver que le programme démarre.

- [ ] **Step 1 : écrire le test qui échoue**

```python
async def test_l_orchestrateur_annonce_le_bon_compte_de_requetes():
    """Le message disait « recherches one-way uniques » et multipliait par
    6. Il y en a cinq par (combo, hub) désormais, et toutes ne sont pas des
    allers simples : un message faux ici ferait croire à une régression de
    coût qui n'existe pas, ou en cacherait une qui existe."""
    from datetime import date
    from scrapers import self_transfer_builder as stb
    from search_request import LegSpec, SearchRequest

    requete = SearchRequest(
        departure_from=date(2027, 4, 1), departure_to=date(2027, 6, 1),
        legs=(LegSpec(("CDG",), ("LIM",), ("wed",), (23,)),
              LegSpec(("LIM",), ("CDG",), ("fri",))),
        max_duration_hours=40, min_price=100, max_price=5000,
        baggage="cabin",
    )

    import pytest
    mp = pytest.MonkeyPatch()
    mp.setattr(stb, "_target_combos",
               lambda r, q: [(date(2027, 4, 28), date(2027, 5, 21),
                              23, "CDG", "LIM")])

    async def faux_fetch(queries, **kwargs):
        return {q: [] for q in queries}, []
    mp.setattr(stb, "fetch_legs_async", faux_fetch)
    try:
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            await stb.run_self_transfer_builder_async(None, requete, ["MAD"])
        texte = buf.getvalue()
        assert "5 recherches" in texte, texte
        assert "one-way" not in texte, texte
    finally:
        mp.undo()
```

- [ ] **Step 2 : lancer le test pour le voir échouer**

Run : `uv run pytest tests/test_self_transfer_builder.py -q -k "bon_compte_de_requetes"`
Expected : FAIL — le message dit encore « recherches one-way uniques » et
`fetch_legs_async` rend maintenant un couple que l'orchestrateur ne déballe pas

- [ ] **Step 3 : écrire l'implémentation**

Dans `run_self_transfer_builder_async` :

```python
    queries = collect_leg_queries(combos, hubs)
    emises_avant_dedup = len(combos) * len(hubs) * (
        5 if SELF_TRANSFER_TEST_DAY_BEFORE else 3
    )
    ar = sum(1 for q in queries if q.est_aller_retour)
    print(f"🔍 {len(queries)} recherches uniques "
          f"({ar} aller-retour long-courrier, {len(queries) - ar} allers "
          f"simples court-courrier) contre {emises_avant_dedup} sans "
          f"déduplication | {PARALLEL_WORKERS} workers\n")

    legs, avertissements_retour = await fetch_legs_async(queries)
    for a in avertissements_retour:
        print(f"⚠️  {a}")
    found = sum(1 for v in legs.values() if v)
    print(f"📥 {found}/{len(queries)} clés avec au moins un vol")
```

- [ ] **Step 4 : lancer la suite entière**

Run : `uv run pytest tests/ -q`
Expected : PASS, et `tests/test_call_arity.py` vert — il attraperait tout
appel resté sur une ancienne signature

- [ ] **Step 5 : fumigation sans réseau**

```bash
uv run python main.py --search data/exemples/aller-retour.json --cache-stats
uv run python -c "
import ast, pathlib
for f in ('scrapers/self_transfer_builder.py','scrapers/long_haul.py','self_transfer_query.py'):
    ast.parse(pathlib.Path(f).read_text(encoding='utf-8'))
print('les trois modules compilent')
"
```
Expected : le programme démarre et affiche ses statistiques de cache, les
trois modules compilent

- [ ] **Step 6 : commit**

```bash
git add scrapers/self_transfer_builder.py tests/test_self_transfer_builder.py
git commit -m "feat(self-transfer): câblage de l'orchestrateur en aller-retour"
```

---

### Task 12 : run d'intégration et vérification du critère

**Files:**
- Modify: `docs/superpowers/specs/2026-10-17-self-transfer-aller-retour-design.md`
  (section 10, pour y ajouter l'après)

**Interfaces:**
- Consumes: tout
- Produces: le verdict sur le critère d'acceptation

**Cette tâche demande le propriétaire** : elle a besoin de son profil Firefox
et de plusieurs minutes de réseau. Elle ne peut pas être automatisée.

- [ ] **Step 1 : lancer le run complet**

```bash
export FLIGHT_SCRAPER_FIREFOX_PROFILE=$HOME/.config/flight-scraper/ff-profil
uv run python main.py --search data/exemples/aller-retour.json \
  2>&1 | tee data/exemples/resultat_run_apres_aller_retour.txt
```
Expected : la phase 3 annonce ~75 recherches uniques et prend ~4 min

- [ ] **Step 2 : vérifier le critère d'acceptation**

```bash
uv run python -c "
import csv
r = list(csv.DictReader(open('data/self_transfer.csv', encoding='utf-8')))
mad = [x for x in r if 'MAD' in x['escale']]
print(f'{len(r)} offres self-transfer, dont {len(mad)} via MAD')
if mad:
    best = min(float(x[\"prix_billet\"]) for x in mad)
    print(f'meilleure via MAD : {best:.0f} €   (critère : < 700)')
pu = [x for x in r if 'Plus Ultra' in x['compagnies']]
print(f'Plus Ultra présent : {bool(pu)}   (critère : True)')
"
```
Expected : au moins une offre via MAD sous 700 €, et Plus Ultra présent

- [ ] **Step 3 : comparer à la mesure de référence**

```bash
uv run python -c "
import csv
r = list(csv.DictReader(open('data/final_ranking.csv', encoding='utf-8')))
st = [x for x in r if x['self_transfer'] == 'True']
gf = [x for x in r if x['self_transfer'] == 'False']
print(f'self-transfer : {min(float(x[\"prix_billet\"]) for x in st):.0f} €  (avant : 1209)')
print(f'billet unique : {min(float(x[\"prix_billet\"]) for x in gf):.0f} €  (avant : 704)')
"
```
Expected : le self-transfer descend nettement sous 1209 €

- [ ] **Step 4 : consigner le résultat**

Ajouter une section « 11. Mesure après » à la spec, avec les mêmes
rubriques que la section 10, et le verdict sur le critère.

- [ ] **Step 5 : commit**

```bash
git add docs/superpowers/specs/2026-10-17-self-transfer-aller-retour-design.md \
        data/exemples/resultat_run_apres_aller_retour.txt
git commit -m "docs(spec): la mesure d'après, et le verdict sur le critère"
```
