# Phase 0 — Découverte automatique des hubs — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Calculer automatiquement les hubs self-transfer utiles — au lieu de les déclarer à la main — en croisant le réseau de vols directs de la destination (Wikipédia) avec les compagnies déjà vues en billet unique, puis refondre le self-transfer builder en async pour que les hubs découverts soient exploitables.

**Architecture:** Phase 0 s'insère avant le préfiltrage. Elle calcule `écart = réseau(destination) − compagnies_vues` : une compagnie qui dessert la destination en direct sans jamais apparaître dans nos résultats billet-unique est non-interlinée, donc son aéroport de départ est un hub self-transfer à fort rendement. Un second signal (les codes d'escale que Google expose dans le DOM et que fast-flights jette) pondère les candidats. Un filtre sur le prix du leg-1 tranche. Le builder passe de boucles synchrones imbriquées à trois passes séparées — collect / fetch / combine — ce qui déduplique les requêtes et rend la combinatoire testable sans réseau.

**Tech Stack:** Python 3.14, `uv`, `fast-flights[local]` v2 (monkey-patché), Playwright + playwright-stealth, `selectolax` (dépendance transitive de fast-flights), `rich`, `urllib.request` pour les API Wikimedia, `pytest` + `pytest-asyncio` (`asyncio_mode = "auto"`).

**Spec de référence:** `docs/superpowers/specs/2026-10-07-hub-discovery-design.md`

## Global Constraints

- Toutes les commandes passent par `uv run` (ex. `uv run pytest`). Jamais `python` nu.
- `requires-python = ">=3.14"`. Types natifs (`list[str]`, `str | None`), pas de `typing.List`.
- Commentaires et messages utilisateur **en français**, comme tout le projet. Noms de symboles en anglais.
- Les API Wikimedia renvoient **403 sans `User-Agent` descriptif**. Toute requête doit en porter un.
- L'appel `pageprops` doit inclure **`redirects=1`** : sans lui, les deux variantes de titre de Madrid-Barajas comptent comme deux passerelles distinctes et l'écart est faussé.
- `fast_flights_patch.py` doit rester importable **avant** `fast_flights` (cf. `main.py:3`). Il ne peut donc dépendre que de `config` / `utils`, jamais de `cache` ni de `scrapers.*`.
- Aucune dégradation silencieuse : tout signal perdu est nommé dans la sortie console.
- `pytest` est configuré avec `asyncio_mode = "auto"` — les tests `async def` ne prennent pas de décorateur.
- Pas de mock réseau. Les fonctions réseau reçoivent leur transport par injection (paramètre `fetch`) et sont testées avec des réponses JSON en dur.
- Fréquence de commit : un commit par tâche minimum, à l'étape finale de chaque tâche.

## File Structure

| Fichier | Responsabilité | État |
|---|---|---|
| `utils.py` | + `extract_layover_codes` — parsing pur d'une cellule d'escale | Modifié |
| `fast_flights_patch.py` | + `extract_layovers_from_html` et `patch_fast_flights_layovers()` — capture les codes d'escale que `parse_response` jette | Étendu (additif) |
| `cache.py` | + sérialisation de `layover_codes` dans le cache round-trip | Étendu (additif) |
| `scrapers/wiki_network.py` | **Nouveau.** Acquisition : réseau de vols directs d'un aéroport depuis Wikipédia/Wikidata. Aucune logique de décision. | Créé |
| `scrapers/hub_discovery.py` | **Nouveau.** Décision : écart, pondération, filtre prix, classement, cache, orchestration Phase 0. | Créé |
| `scrapers/self_transfer_builder.py` | Refonte de l'orchestration en collect / fetch / combine. `build_offer_from_legs` et `try_combinations` intacts. | Modifié |
| `config.py` | + bloc `PHASE 0 — HUB DISCOVERY` ; `SELF_TRANSFER_HUBS` devient un override | Modifié |
| `main.py` | + câblage Phase 0, modes `--discover-hubs` / `--force-hubs` | Modifié |
| `tests/fixtures/wikipedia_lim_destinations.html` | Extrait réel de la table LIM | Créé |
| `tests/fixtures/google_flights_layovers.html` | Fixture minimale aux formats d'escale réels | Créé |
| `tests/test_layover_extraction.py` | `extract_layover_codes` + `extract_layovers_from_html` | Créé |
| `tests/test_wiki_network.py` | Parsing table + résolution IATA (fetch injecté) | Créé |
| `tests/test_hub_discovery.py` | `normalize_carrier`, `compute_gap`, `rank_candidates`, cache | Créé |
| `tests/test_self_transfer_passes.py` | `collect_leg_queries`, `combine_offers` | Créé |

**Découpage acquisition / décision :** `wiki_network.py` ne fait que produire des `DirectRoute` — il est testable sur fixture sans toucher au projet. `hub_discovery.py` ne fait que décider — il ne connaît ni HTML ni API. Cette frontière est ce qui permet de tester la logique d'écart sans réseau.

---

## Données vérifiées le 2026-10-07 (à ne pas redécouvrir)

Ces valeurs ont été mesurées en live. Les tests du plan s'appuient dessus.

**Chaîne IATA → article → code**, 7/7 :

```
LIM → Q1142219 → Jorge Chávez International Airport
Adolfo Suárez Madrid-Barajas Airport  ─┐ (trait d'union)
Adolfo Suárez Madrid–Barajas Airport  ─┴→ Madrid–Barajas Airport → Q166276 → MAD
Josep Tarradellas Barcelona–El Prat Airport → Q56973  → BCN
Amsterdam Airport Schiphol                  → Q9694   → AMS
Charles de Gaulle Airport → Paris Charles de Gaulle Airport → Q46280 → CDG
Aeroparque Jorge Newbery                    → Q999047 → AEP
Montréal–Trudeau International Airport      → Q736627 → YUL
```

**Table LIM** : `table.wikitable` d'en-têtes `['Airlines', 'Destinations']`, 33 lignes de données, 75 liens de destination uniques, **tous** vers des articles d'aéroport. Marqueur saisonnier balisé `<b>Seasonal:</b>` (2 lignes sur 33).

**Formats de cellule d'escale vus par selectolax** (`.text()` concatène, il n'y a **pas** de `\n` — le `\n` visible via Playwright `innerText` n'existe pas ici) :

```
'Nonstop'
'1 stop2 hr 15 min AMSAmsterdam Airport Schiphol'
'1 stop1 hr 5 min MADAdolfo Suárez Madrid-Barajas Airport'
'1 stop13 hr 50 min layoverLong layover13 hr 50 min AMSAmsterdam Airport Schiphol'
'1 stop1 hr 30 min GRUSão Paulo/Guarulhos–Governor André Franco Montoro International Airport'
```

Regex retenue, validée 14/14 sur ces formats : `(?:hr|min)\s*([A-Z]{3})(?=[A-Z])`. Les variantes `\b([A-Z]{3})\b` échouent — il n'y a pas de frontière de mot entre `AMS` et `Amsterdam`.

Aucun itinéraire à 2 escales dans la capture : le format multi-escales reste **non vérifié**. La fonction doit rendre ce qu'elle trouve sans jamais lever ; le signal B n'est qu'une pondération, une escale manquée coûte un rang, pas un résultat.

---

## Task 1: `extract_layover_codes` dans `utils.py`

**Files:**
- Modify: `utils.py` (ajout en fin de fichier)
- Test: `tests/test_layover_extraction.py`

**Interfaces:**
- Consumes: rien
- Produces: `extract_layover_codes(stop_cell_text: str) -> list[str]`

Placée dans `utils.py` et non dans `hub_discovery.py` parce que `fast_flights_patch.py` (Task 2) la consomme et ne peut pas importer `scrapers.*` — il doit s'importer avant `fast_flights`.

- [ ] **Step 1: Écrire le test qui échoue**

Créer `tests/test_layover_extraction.py` :

```python
"""Extraction des codes d'escale depuis le texte des cellules Google Flights.

Les chaînes de ce fichier sont des captures RÉELLES (CDG→LIM, 2026-11-20) lues
via selectolax, qui concatène sans newline — contrairement à innerText.
"""

import pytest

from utils import extract_layover_codes


@pytest.mark.parametrize("texte, attendu", [
    # --- formats observés en production ---
    ("1 stop2 hr 15 min AMSAmsterdam Airport Schiphol", ["AMS"]),
    ("1 stop1 hr 5 min MADAdolfo Suárez Madrid-Barajas Airport", ["MAD"]),
    ("1 stop2 hr 20 min BOGEl Dorado International Airport", ["BOG"]),
    (
        "1 stop3 hr 15 min YULMontréal-Pierre Elliott Trudeau "
        "International Airport",
        ["YUL"],
    ),
    (
        "1 stop1 hr 30 min GRUSão Paulo/Guarulhos–Governor André Franco "
        "Montoro International Airport",
        ["GRU"],
    ),
    # variante « Long layover » : la durée apparaît deux fois, le code une seule
    (
        "1 stop13 hr 50 min layoverLong layover13 hr 50 min AMS"
        "Amsterdam Airport Schiphol",
        ["AMS"],
    ),
    # --- absence d'escale ---
    ("Nonstop", []),
    ("", []),
    # --- robustesse : formats non observés, ne doivent jamais lever ---
    ("2 stops", []),
    (
        "2 stops2 hr 15 min MADMadrid Airport1 hr 30 min BOGEl Dorado",
        ["MAD", "BOG"],
    ),
    ("1 stop2 hrAMSAmsterdam Airport Schiphol", ["AMS"]),
])
def test_extrait_les_codes_descale(texte, attendu):
    assert extract_layover_codes(texte) == attendu


def test_tolere_none():
    assert extract_layover_codes(None) == []
```

- [ ] **Step 2: Lancer le test pour vérifier qu'il échoue**

Run: `uv run pytest tests/test_layover_extraction.py -v`
Expected: FAIL — `ImportError: cannot import name 'extract_layover_codes' from 'utils'`

- [ ] **Step 3: Implémenter**

Ajouter en fin de `utils.py` :

```python
# Google concatène « <durée> <IATA><nom complet de l'aéroport> » dans la cellule
# d'escale. On s'ancre sur l'unité de durée à gauche et sur la majuscule du nom
# à droite : `\b([A-Z]{3})\b` ne marche PAS, il n'y a pas de frontière de mot
# entre « AMS » et « Amsterdam ». Regex validée sur 14 formats réels.
_LAYOVER_CODE_RE = re.compile(r"(?:hr|min)\s*([A-Z]{3})(?=[A-Z])")


def extract_layover_codes(stop_cell_text: str | None) -> list[str]:
    """Codes IATA des escales lus dans le texte d'une cellule `.BbR8Ec`.

    '1 stop2 hr 15 min AMSAmsterdam Airport Schiphol' → ['AMS']
    'Nonstop'                                        → []

    Ne lève jamais : un format inconnu rend une liste vide. Le signal est une
    pondération de hub, pas une donnée critique.
    """
    if not stop_cell_text:
        return []
    return _LAYOVER_CODE_RE.findall(str(stop_cell_text))
```

`re` est déjà importé en tête de `utils.py` — ne pas le réimporter.

- [ ] **Step 4: Lancer le test pour vérifier qu'il passe**

Run: `uv run pytest tests/test_layover_extraction.py -v`
Expected: PASS — 12 tests

- [ ] **Step 5: Commit**

```bash
git add utils.py tests/test_layover_extraction.py
git commit -m "feat(utils): extract_layover_codes depuis les cellules d'escale Google"
```

---

## Task 2: Capture des escales — patch fast-flights + sérialisation cache

**Files:**
- Modify: `fast_flights_patch.py` (ajout en fin de fichier, avant les appels d'import)
- Modify: `cache.py:46-71` (`_flight_obj_to_dict`, `CachedFlightObj`)
- Create: `tests/fixtures/google_flights_layovers.html`
- Test: `tests/test_layover_extraction.py` (ajouts)

**Interfaces:**
- Consumes: `utils.extract_layover_codes(str | None) -> list[str]` (Task 1)
- Produces:
  - `fast_flights_patch.extract_layovers_from_html(html: str) -> list[list[str]]` — une liste de codes par vol, dans l'ordre exact où `parse_response` produit ses `Flight`
  - `patch_fast_flights_layovers()` — monkey-patch, ajoute l'attribut `Flight.layover_codes: list[str]`
  - `cache.CachedFlightObj.layover_codes: list[str]`

**Pourquoi répliquer l'itération de `parse_response` :** `parse_response` extrait déjà `.BbR8Ec` mais n'en garde que le nombre d'arrêts, et rend des `Flight` sans HTML. Pour attacher les codes il faut re-parcourir le document dans **le même ordre**, puis zipper par index. Si les longueurs divergent (DOM Google modifié), on dégrade en listes vides plutôt que de désaligner les données.

- [ ] **Step 1: Créer la fixture**

Créer `tests/fixtures/google_flights_layovers.html`. Les textes de cellule sont des captures réelles ; la structure réplique les sélecteurs qu'utilise `parse_response` (`div[jsname="IWWDBc"]` / `div[jsname="YdtKid"]`, `ul.Rk10dc li`, `.BbR8Ec`).

```html
<!-- Fixture minimale : 2 sections, formats d'escale réels (CDG→LIM 2026-11-20).
     parse_response tronque la DERNIÈRE ligne de toute section après la première
     (slice [:-1]) — la section 2 a donc 3 li pour 2 vols exploitables. -->
<div jsname="IWWDBc">
  <ul class="Rk10dc">
    <li class="pIav2d">
      <div class="sSHqwe tPgKwe ogfYpf"><span>KLM</span></div>
      <div class="BbR8Ec"><span class="ogfYpf">1 stop</span>2 hr 15 min AMSAmsterdam Airport Schiphol</div>
      <div class="YMlIz FpEdX"><span>704</span></div>
    </li>
    <li class="pIav2d">
      <div class="sSHqwe tPgKwe ogfYpf"><span>Air Europa</span></div>
      <div class="BbR8Ec"><span class="ogfYpf">1 stop</span>1 hr 5 min MADAdolfo Suárez Madrid-Barajas Airport</div>
      <div class="YMlIz FpEdX"><span>812</span></div>
    </li>
    <li class="pIav2d">
      <div class="sSHqwe tPgKwe ogfYpf"><span>Air France</span></div>
      <div class="BbR8Ec"><span class="ogfYpf">Nonstop</span></div>
      <div class="YMlIz FpEdX"><span>980</span></div>
    </li>
  </ul>
</div>
<div jsname="YdtKid">
  <ul class="Rk10dc">
    <li class="pIav2d">
      <div class="sSHqwe tPgKwe ogfYpf"><span>Avianca</span></div>
      <div class="BbR8Ec"><span class="ogfYpf">1 stop</span>2 hr 20 min BOGEl Dorado International Airport</div>
      <div class="YMlIz FpEdX"><span>1040</span></div>
    </li>
    <li class="pIav2d">
      <div class="sSHqwe tPgKwe ogfYpf"><span>Air Canada</span></div>
      <div class="BbR8Ec"><span class="ogfYpf">1 stop</span>13 hr 50 min layoverLong layover13 hr 50 min AMSAmsterdam Airport Schiphol</div>
      <div class="YMlIz FpEdX"><span>1120</span></div>
    </li>
    <li class="pIav2d">
      <div class="sSHqwe tPgKwe ogfYpf"><span>Ligne tronquée par parse_response</span></div>
      <div class="BbR8Ec"><span class="ogfYpf">Nonstop</span></div>
      <div class="YMlIz FpEdX"><span>9999</span></div>
    </li>
  </ul>
</div>
```

- [ ] **Step 2: Écrire les tests qui échouent**

Ajouter à `tests/test_layover_extraction.py` :

```python
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def test_extract_layovers_from_html_respecte_lordre_de_parse_response():
    """Section 1 : 3 vols. Section 2 : 3 li, dernière tronquée → 2 vols.
    Total attendu : 5 entrées, dans l'ordre du document."""
    from fast_flights_patch import extract_layovers_from_html

    html = (FIXTURES / "google_flights_layovers.html").read_text(encoding="utf-8")
    assert extract_layovers_from_html(html) == [
        ["AMS"],   # KLM
        ["MAD"],   # Air Europa
        [],        # Air France, nonstop
        ["BOG"],   # Avianca
        ["AMS"],   # Air Canada, long layover
    ]


def test_extract_layovers_from_html_tolere_un_document_vide():
    from fast_flights_patch import extract_layovers_from_html

    assert extract_layovers_from_html("<div></div>") == []


def test_le_patch_attache_layover_codes_aux_flight():
    """parse_response patché doit rendre des Flight porteurs de layover_codes,
    alignés sur les vols, sans altérer les champs existants."""
    import fast_flights_patch  # applique les patches à l'import
    from fast_flights.core import parse_response

    class _FakeResponse:
        text = (FIXTURES / "google_flights_layovers.html").read_text(encoding="utf-8")
        text_markdown = ""

    result = parse_response(_FakeResponse())
    assert len(result.flights) == 5
    assert [f.layover_codes for f in result.flights] == [
        ["AMS"], ["MAD"], [], ["BOG"], ["AMS"],
    ]
    # champs existants préservés
    assert result.flights[0].name == "KLM"
    assert result.flights[0].price == "704"


def test_cache_sérialise_et_relit_layover_codes(tmp_path, monkeypatch):
    import cache

    monkeypatch.setattr(cache, "ONE_WAY_CACHE", str(tmp_path / "one_way"))
    monkeypatch.setattr(cache, "_dirs_ensured", False)

    class _Flight:
        name = "Plus Ultra"
        price = "450"
        departure = ""
        arrival = ""
        duration = "12 hr"
        stops = 1
        arrival_time_ahead = ""
        delay = ""
        is_best = False
        layover_codes = ["MAD"]

    from datetime import date

    cache.save_one_way_cache(date(2026, 11, 20), "CDG", "LIM", [_Flight()])
    relus = cache.get_one_way_cache(date(2026, 11, 20), "CDG", "LIM")
    assert relus[0].layover_codes == ["MAD"]


def test_cache_ancien_format_relu_sans_layover_codes(tmp_path, monkeypatch):
    """Les 528 fichiers de cache existants n'ont pas le champ : ils doivent se
    relire en [] et non lever."""
    import json

    import cache

    monkeypatch.setattr(cache, "ONE_WAY_CACHE", str(tmp_path / "one_way"))
    monkeypatch.setattr(cache, "_dirs_ensured", False)
    cache._ensure_cache_dirs()

    from datetime import date, datetime

    chemin = tmp_path / "one_way" / "CDG_LIM_2026-11-20.json"
    chemin.write_text(json.dumps({
        "cached_at": datetime.now().isoformat(),
        "flights": [{"name": "KLM", "price": "704", "stops": 1}],
    }), encoding="utf-8")

    relus = cache.get_one_way_cache(date(2026, 11, 20), "CDG", "LIM")
    assert relus[0].layover_codes == []
```

- [ ] **Step 3: Lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_layover_extraction.py -v`
Expected: FAIL — `ImportError: cannot import name 'extract_layovers_from_html'` sur les trois premiers, `AttributeError: 'CachedFlightObj' object has no attribute 'layover_codes'` sur les deux derniers.

- [ ] **Step 4: Implémenter le patch**

Ajouter à `fast_flights_patch.py`, **avant** le bloc d'appels en fin de fichier :

```python
# ============ Patch escales : capturer les codes IATA jetés par parse_response ============

def extract_layovers_from_html(html: str) -> list[list[str]]:
    """Codes d'escale par vol, dans l'ordre exact où `parse_response` les produit.

    Réplique volontairement l'itération de `fast_flights.core.parse_response`
    (sections `IWWDBc`/`YdtKid`, `ul.Rk10dc li`, troncature de la dernière ligne
    hors première section). Toute divergence d'ordre désalignerait les données —
    d'où la duplication explicite plutôt qu'une heuristique.
    """
    from selectolax.lexbor import LexborHTMLParser

    from utils import extract_layover_codes

    parser = LexborHTMLParser(html)
    out: list[list[str]] = []
    for i, section in enumerate(
        parser.css('div[jsname="IWWDBc"], div[jsname="YdtKid"]')
    ):
        items = section.css("ul.Rk10dc li")
        if i != 0:
            items = items[:-1]
        for item in items:
            cell = item.css_first(".BbR8Ec")
            out.append(extract_layover_codes(cell.text() if cell else ""))
    return out


def patch_fast_flights_layovers():
    """Ajoute `Flight.layover_codes: list[str]`.

    `.BbR8Ec` contient déjà « N stop<durée> <IATA><nom> » ; parse_response n'en
    retient que le nombre d'arrêts puis jette le HTML. Patch strictement
    additif : les champs existants sont inchangés. Si le comptage diverge
    (DOM Google modifié), on attache des listes vides — mieux vaut perdre le
    signal B que désaligner les escales sur les vols.
    """
    import fast_flights.core as fl_core

    _original_parse_response = fl_core.parse_response

    def parse_response_patched(r, **kwargs):
        result = _original_parse_response(r, **kwargs)
        try:
            layovers = extract_layovers_from_html(r.text)
        except Exception:
            layovers = []
        if len(layovers) != len(result.flights):
            layovers = [[] for _ in result.flights]
        for flight, codes in zip(result.flights, layovers):
            object.__setattr__(flight, "layover_codes", codes)
        return result

    fl_core.parse_response = parse_response_patched
    print("⚙️  fast-flights patché : Flight.layover_codes (escales réelles capturées)")
```

Puis ajouter l'appel sous les deux existants, en fin de fichier :

```python
patch_fast_flights_layovers()
```

`Flight` est un `@dataclass` non-frozen : `object.__setattr__` est une précaution si la dataclass devient frozen dans une future version de fast-flights.

- [ ] **Step 5: Étendre le cache**

Dans `cache.py`, ajouter une ligne à `_flight_obj_to_dict` (après `"is_best"`) :

```python
        "layover_codes": list(getattr(f, "layover_codes", []) or []),
```

Et une ligne à `CachedFlightObj.__init__` (après `self.is_best`) :

```python
        # .get() : rétrocompatible avec les fichiers de cache antérieurs au champ
        self.layover_codes = data.get("layover_codes", [])
```

- [ ] **Step 6: Lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_layover_extraction.py -v`
Expected: PASS — 17 tests

- [ ] **Step 7: Vérifier la non-régression sur le cache réel**

Run: `uv run pytest -q && uv run python -c "import fast_flights_patch; from cache import get_one_way_cache, get_round_trip_cache; from datetime import date; print('import + patches OK')"`
Expected: toute la suite passe, et le message `import + patches OK`.

- [ ] **Step 8: Commit**

```bash
git add fast_flights_patch.py cache.py tests/fixtures/google_flights_layovers.html tests/test_layover_extraction.py
git commit -m "feat(layovers): capturer les codes d'escale jetés par fast-flights + les cacher"
```

---

## Task 3: `wiki_network.parse_destinations_table`

**Files:**
- Create: `scrapers/wiki_network.py`
- Create: `tests/fixtures/wikipedia_lim_destinations.html`
- Test: `tests/test_wiki_network.py`

**Interfaces:**
- Consumes: rien
- Produces:
  - `DirectRoute` — `@dataclass(frozen=True)` avec `carrier: str`, `gateway: str`, `seasonal: bool`
  - `parse_destinations_table(html: str) -> list[tuple[str, str, bool]]` — liste plate de `(compagnie, titre_article_destination, seasonal)`. Le titre d'article, pas encore le code IATA : la résolution est la Task 4.

- [ ] **Step 1: Capturer la fixture**

Run:

```bash
uv run python - <<'PY'
import json, urllib.parse, urllib.request
from selectolax.lexbor import LexborHTMLParser

UA = "flight-scraper/0.1 (projet personnel)"
url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode({
    "action": "parse", "page": "Jorge Chávez International Airport",
    "prop": "text", "format": "json", "formatversion": "2",
})
req = urllib.request.Request(url, headers={"User-Agent": UA})
with urllib.request.urlopen(req, timeout=30) as r:
    html = json.load(r)["parse"]["text"]

p = LexborHTMLParser(html)
for t in p.css("table.wikitable"):
    entetes = [th.text(strip=True).lower() for th in t.css("tr th")][:3]
    if any("airline" in h for h in entetes) and any("destination" in h for h in entetes):
        with open("tests/fixtures/wikipedia_lim_destinations.html", "w", encoding="utf-8") as f:
            f.write(t.html)
        print(f"fixture écrite, {len(t.html)} octets, {len(t.css('tr')) - 1} lignes")
        break
else:
    raise SystemExit("table introuvable")
PY
```

Expected: `fixture écrite, ~XXXXX octets, 33 lignes` (le compte de lignes évolue avec l'article ; les tests ci-dessous ne s'appuient que sur des lignes stables).

- [ ] **Step 2: Écrire le test qui échoue**

Créer `tests/test_wiki_network.py` :

```python
"""Acquisition du réseau de vols directs depuis Wikipédia."""

from pathlib import Path

from scrapers.wiki_network import parse_destinations_table

FIXTURES = Path(__file__).parent / "fixtures"
LIM_TABLE = (FIXTURES / "wikipedia_lim_destinations.html").read_text(encoding="utf-8")


def test_extrait_les_lignes_compagnie_destination():
    lignes = parse_destinations_table(LIM_TABLE)
    assert len(lignes) > 40, "la table LIM compte 75 liens de destination"
    compagnies = {c for c, _, _ in lignes}
    assert "Plus Ultra Líneas Aéreas" in compagnies
    assert "Level" in compagnies
    assert "Air Europa" in compagnies


def test_resout_les_titres_darticle_pas_les_libelles():
    """Le libellé affiché est 'Madrid', le titre d'article est tout autre —
    c'est le titre qu'il faut, c'est lui qui résout en IATA."""
    lignes = parse_destinations_table(LIM_TABLE)
    plus_ultra = [t for c, t, _ in lignes if c == "Plus Ultra Líneas Aéreas"]
    assert len(plus_ultra) == 1
    assert "Madrid" in plus_ultra[0] and "Barajas" in plus_ultra[0]


def test_ignore_les_liens_de_citation():
    """Les <sup> de référence contiennent des <a href='#cite_note-N'> : aucun
    ne doit se retrouver pris pour une destination."""
    lignes = parse_destinations_table(LIM_TABLE)
    assert not [t for _, t, _ in lignes if t.startswith("#") or "cite_note" in t]


def test_detecte_les_destinations_saisonnieres():
    """Air Canada : Montréal–Trudeau en régulier, Toronto–Pearson après
    <b>Seasonal:</b>."""
    lignes = parse_destinations_table(LIM_TABLE)
    air_canada = {t: s for c, t, s in lignes if c == "Air Canada"}
    montreal = [t for t in air_canada if "Trudeau" in t]
    toronto = [t for t in air_canada if "Pearson" in t]
    assert montreal and air_canada[montreal[0]] is False
    assert toronto and air_canada[toronto[0]] is True


def test_table_vide_rend_une_liste_vide():
    assert parse_destinations_table("<table class='wikitable'></table>") == []
```

- [ ] **Step 3: Lancer le test pour vérifier qu'il échoue**

Run: `uv run pytest tests/test_wiki_network.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'scrapers.wiki_network'`

- [ ] **Step 4: Implémenter**

Créer `scrapers/wiki_network.py` :

```python
"""Réseau de vols directs d'un aéroport, lu depuis Wikipédia et Wikidata.

Ce module ne fait que de l'acquisition : il produit des `DirectRoute` et ne
décide rien. La logique d'écart et de classement vit dans `hub_discovery.py`.

Chaîne de résolution (vérifiée le 2026-10-07) :
    IATA  → Wikidata haswbstatement:P238=<code>  → QID
    QID   → wbgetentities sitelinks enwiki       → titre d'article
    titre → MediaWiki action=parse prop=text     → HTML de la table
    titres de destination → pageprops + P238     → codes IATA
"""

import re
from dataclasses import dataclass
from urllib.parse import unquote


@dataclass(frozen=True)
class DirectRoute:
    """Une liaison directe depuis une passerelle vers la destination étudiée."""
    carrier: str        # "Plus Ultra Líneas Aéreas"
    gateway: str        # "MAD"
    seasonal: bool


# Le marqueur saisonnier est balisé <b>Seasonal:</b> dans le HTML de la cellule
# (vérifié : 2 lignes sur 33 dans la table LIM). Tout ce qui suit est saisonnier.
_SEASONAL_SPLIT_RE = re.compile(r"<b>\s*Seasonal\s*:?\s*</b>", re.IGNORECASE)


def _titres_depuis_fragment(fragment_html: str) -> list[str]:
    """Titres d'articles des liens de destination d'un fragment de cellule.

    Ne garde que les `/wiki/...` sans `:` — exclut les `#cite_note-N` des
    références et les liens d'espace de noms (File:, Help:...).
    """
    titres = []
    for href in re.findall(r'href="([^"]+)"', fragment_html):
        if not href.startswith("/wiki/"):
            continue
        titre = unquote(href[len("/wiki/"):]).replace("_", " ")
        if ":" in titre:
            continue
        titres.append(titre)
    return titres


def parse_destinations_table(html: str) -> list[tuple[str, str, bool]]:
    """Lignes `(compagnie, titre d'article de destination, saisonnier)`.

    `html` est le fragment `<table class="wikitable">` de la section
    « Airlines and destinations ». Rend une liste plate : une entrée par
    couple (compagnie, destination).
    """
    from selectolax.lexbor import LexborHTMLParser

    table = LexborHTMLParser(html).css_first("table")
    if table is None:
        return []

    out: list[tuple[str, str, bool]] = []
    for row in table.css("tr")[1:]:
        cells = row.css("td, th")
        if len(cells) < 2:
            continue
        compagnie = cells[0].text(strip=True)
        if not compagnie:
            continue
        inner = cells[1].html or ""
        parties = _SEASONAL_SPLIT_RE.split(inner)
        for index, partie in enumerate(parties):
            saisonnier = index > 0
            for titre in _titres_depuis_fragment(partie):
                out.append((compagnie, titre, saisonnier))
    return out
```

- [ ] **Step 5: Lancer le test pour vérifier qu'il passe**

Run: `uv run pytest tests/test_wiki_network.py -v`
Expected: PASS — 5 tests

- [ ] **Step 6: Commit**

```bash
git add scrapers/wiki_network.py tests/fixtures/wikipedia_lim_destinations.html tests/test_wiki_network.py
git commit -m "feat(wiki): parser de la table 'Airlines and destinations' de Wikipédia"
```

---

## Task 4: `wiki_network` — résolution IATA et composition du réseau

**Files:**
- Modify: `scrapers/wiki_network.py`
- Test: `tests/test_wiki_network.py` (ajouts)

**Interfaces:**
- Consumes: `parse_destinations_table`, `DirectRoute` (Task 3)
- Produces:
  - `WIKI_UA: str`
  - `wiki_api_get(host: str, params: dict) -> dict` — transport par défaut
  - `resolve_airport_article(iata: str, *, fetch=wiki_api_get) -> str | None`
  - `resolve_titles_to_iata(titles: list[str], *, fetch=wiki_api_get) -> dict[str, str]`
  - `fetch_destination_network(iata: str, *, fetch=wiki_api_get) -> tuple[list[DirectRoute], int]` — le `int` est le nombre de destinations non résolues, pour l'affichage « pas de dégradation silencieuse »

`fetch` est injecté pour permettre des tests sans réseau. Transport synchrone (`urllib`) : les appelants l'envelopperont dans `asyncio.to_thread`, comme le projet fait déjà pour `get_flights`.

- [ ] **Step 1: Écrire les tests qui échouent**

Ajouter à `tests/test_wiki_network.py` :

```python
import pytest

from scrapers.wiki_network import (
    fetch_destination_network,
    resolve_airport_article,
    resolve_titles_to_iata,
)


def _fetch_factice(reponses):
    """Transport factice : rend les réponses dans l'ordre et enregistre les appels."""
    appels = []

    def fetch(host, params):
        appels.append((host, params))
        return reponses[len(appels) - 1]

    fetch.appels = appels
    return fetch


def test_resolve_airport_article_enchaine_wikidata():
    fetch = _fetch_factice([
        {"query": {"search": [{"title": "Q1142219"}]}},
        {"entities": {"Q1142219": {"sitelinks": {
            "enwiki": {"title": "Jorge Chávez International Airport"}}}}},
    ])
    assert resolve_airport_article("LIM", fetch=fetch) == (
        "Jorge Chávez International Airport"
    )
    assert fetch.appels[0][1]["srsearch"] == "haswbstatement:P238=LIM"


def test_resolve_airport_article_rend_none_si_introuvable():
    fetch = _fetch_factice([{"query": {"search": []}}])
    assert resolve_airport_article("ZZZ", fetch=fetch) is None


def test_resolve_titles_to_iata_demande_les_redirections():
    """Sans redirects=1, les deux variantes de titre de Madrid comptent pour
    deux passerelles distinctes et l'écart est faussé. Non négociable."""
    fetch = _fetch_factice([
        {"query": {
            "redirects": [
                {"from": "Adolfo Suárez Madrid-Barajas Airport",
                 "to": "Madrid–Barajas Airport"},
                {"from": "Adolfo Suárez Madrid–Barajas Airport",
                 "to": "Madrid–Barajas Airport"},
            ],
            "pages": [{"title": "Madrid–Barajas Airport",
                       "pageprops": {"wikibase_item": "Q166276"}}],
        }},
        {"entities": {"Q166276": {"claims": {"P238": [
            {"mainsnak": {"datavalue": {"value": "MAD"}}}]}}}},
    ])
    resultat = resolve_titles_to_iata([
        "Adolfo Suárez Madrid-Barajas Airport",
        "Adolfo Suárez Madrid–Barajas Airport",
    ], fetch=fetch)
    assert fetch.appels[0][1]["redirects"] == "1"
    assert resultat == {
        "Adolfo Suárez Madrid-Barajas Airport": "MAD",
        "Adolfo Suárez Madrid–Barajas Airport": "MAD",
    }


def test_resolve_titles_to_iata_ignore_les_entites_sans_p238():
    fetch = _fetch_factice([
        {"query": {"pages": [
            {"title": "Lima", "pageprops": {"wikibase_item": "Q2868"}}]}},
        {"entities": {"Q2868": {"claims": {}}}},
    ])
    assert resolve_titles_to_iata(["Lima"], fetch=fetch) == {}


def test_fetch_destination_network_compose_la_chaine():
    table = (
        '<table class="wikitable">'
        "<tr><th>Airlines</th><th>Destinations</th></tr>"
        '<tr><td>Plus Ultra Líneas Aéreas</td>'
        '<td><a href="/wiki/Madrid_Airport">Madrid</a>'
        '<sup><a href="#cite_note-1">[1]</a></sup></td></tr>'
        '<tr><td>Level</td>'
        '<td><a href="/wiki/Barcelona_Airport">Barcelona</a></td></tr>'
        "</table>"
    )
    fetch = _fetch_factice([
        {"query": {"search": [{"title": "Q1142219"}]}},
        {"entities": {"Q1142219": {"sitelinks": {"enwiki": {"title": "LIM Article"}}}}},
        {"parse": {"text": table}},
        {"query": {"pages": [
            {"title": "Madrid Airport", "pageprops": {"wikibase_item": "Q1"}},
            {"title": "Barcelona Airport", "pageprops": {"wikibase_item": "Q2"}},
        ]}},
        {"entities": {
            "Q1": {"claims": {"P238": [{"mainsnak": {"datavalue": {"value": "MAD"}}}]}},
            "Q2": {"claims": {"P238": [{"mainsnak": {"datavalue": {"value": "BCN"}}}]}},
        }},
    ])
    routes, non_resolues = fetch_destination_network("LIM", fetch=fetch)
    assert non_resolues == 0
    assert {(r.carrier, r.gateway) for r in routes} == {
        ("Plus Ultra Líneas Aéreas", "MAD"),
        ("Level", "BCN"),
    }


def test_fetch_destination_network_compte_les_non_resolues():
    table = (
        '<table class="wikitable">'
        "<tr><th>Airlines</th><th>Destinations</th></tr>"
        '<tr><td>Test Air</td><td><a href="/wiki/Une_Ville">Ville</a></td></tr>'
        "</table>"
    )
    fetch = _fetch_factice([
        {"query": {"search": [{"title": "Q1"}]}},
        {"entities": {"Q1": {"sitelinks": {"enwiki": {"title": "A"}}}}},
        {"parse": {"text": table}},
        {"query": {"pages": [{"title": "Une Ville",
                              "pageprops": {"wikibase_item": "Q9"}}]}},
        {"entities": {"Q9": {"claims": {}}}},
    ])
    routes, non_resolues = fetch_destination_network("LIM", fetch=fetch)
    assert routes == []
    assert non_resolues == 1


def test_fetch_destination_network_article_introuvable():
    fetch = _fetch_factice([{"query": {"search": []}}])
    assert fetch_destination_network("ZZZ", fetch=fetch) == ([], 0)
```

- [ ] **Step 2: Lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_wiki_network.py -v`
Expected: FAIL — `ImportError: cannot import name 'fetch_destination_network'`

- [ ] **Step 3: Implémenter**

Ajouter à `scrapers/wiki_network.py` :

```python
import json
import urllib.parse
import urllib.request

# Wikimedia renvoie 403 sans User-Agent descriptif. Vérifié le 2026-10-07.
WIKI_UA = "flight-scraper/0.1 (projet personnel; comparateur de vols)"

_WIKIDATA_HOST = "www.wikidata.org"
_BATCH_SIZE = 50          # limite de l'API pour titles= et ids=
_HTTP_TIMEOUT_S = 30


def wiki_api_get(host: str, params: dict) -> dict:
    """GET sur une API MediaWiki/Wikidata. Transport par défaut, injectable."""
    url = f"https://{host}/w/api.php?" + urllib.parse.urlencode(
        {**params, "format": "json", "formatversion": "2"}
    )
    req = urllib.request.Request(url, headers={"User-Agent": WIKI_UA})
    with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT_S) as resp:
        return json.load(resp)


def _lots(items: list, taille: int = _BATCH_SIZE):
    for debut in range(0, len(items), taille):
        yield items[debut:debut + taille]


def resolve_airport_article(iata: str, *, fetch=wiki_api_get) -> str | None:
    """Titre de l'article Wikipédia (en) de l'aéroport de code `iata`."""
    recherche = fetch(_WIKIDATA_HOST, {
        "action": "query", "list": "search",
        "srsearch": f"haswbstatement:P238={iata}", "srlimit": "1",
    })
    hits = (recherche.get("query") or {}).get("search") or []
    if not hits:
        return None
    qid = hits[0]["title"]

    entites = fetch(_WIKIDATA_HOST, {
        "action": "wbgetentities", "ids": qid,
        "props": "sitelinks", "sitefilter": "enwiki",
    })
    sitelinks = ((entites.get("entities") or {}).get(qid) or {}).get("sitelinks") or {}
    titre = (sitelinks.get("enwiki") or {}).get("title")
    return titre or None


def resolve_titles_to_iata(
    titles: list[str], *, fetch=wiki_api_get, lang: str = "en",
) -> dict[str, str]:
    """`{titre d'origine: code IATA}` pour les titres qui résolvent.

    `redirects=1` est obligatoire : les variantes de titre (trait d'union vs
    tiret demi-cadratin pour Madrid-Barajas) doivent converger, sinon une même
    passerelle compte deux fois. Les titres sans P238 sont simplement absents
    du résultat.
    """
    if not titles:
        return {}

    host = f"{lang}.wikipedia.org"
    uniques = list(dict.fromkeys(titles))
    alias: dict[str, str] = {}        # titre demandé -> titre canonique
    canonique_vers_qid: dict[str, str] = {}

    for lot in _lots(uniques):
        reponse = fetch(host, {
            "action": "query", "prop": "pageprops",
            "ppprop": "wikibase_item", "titles": "|".join(lot),
            "redirects": "1",
        })
        query = reponse.get("query") or {}
        for etape in ("normalized", "redirects"):
            for item in query.get(etape) or []:
                alias[item["from"]] = item["to"]
        for page in query.get("pages") or []:
            qid = (page.get("pageprops") or {}).get("wikibase_item")
            if qid:
                canonique_vers_qid[page["title"]] = qid

    qid_vers_iata: dict[str, str] = {}
    for lot in _lots(sorted(set(canonique_vers_qid.values()))):
        reponse = fetch(_WIKIDATA_HOST, {
            "action": "wbgetentities", "ids": "|".join(lot), "props": "claims",
        })
        for qid, entite in (reponse.get("entities") or {}).items():
            revendications = (entite.get("claims") or {}).get("P238") or []
            if not revendications:
                continue
            try:
                qid_vers_iata[qid] = revendications[0]["mainsnak"]["datavalue"]["value"]
            except (KeyError, TypeError):
                continue

    out: dict[str, str] = {}
    for titre in uniques:
        # Suivre la chaîne normalized → redirects (2 sauts suffisent en pratique)
        canonique = titre
        for _ in range(2):
            canonique = alias.get(canonique, canonique)
        iata = qid_vers_iata.get(canonique_vers_qid.get(canonique, ""))
        if iata:
            out[titre] = iata
    return out


def fetch_destination_network(
    iata: str, *, fetch=wiki_api_get, lang: str = "en",
) -> tuple[list[DirectRoute], int]:
    """`(routes directes vers `iata`, nombre de destinations non résolues)`.

    Le second membre alimente l'affichage : une destination non résolue est un
    signal perdu, il doit être visible.
    """
    article = resolve_airport_article(iata, fetch=fetch)
    if article is None:
        return [], 0

    page = fetch(f"{lang}.wikipedia.org", {
        "action": "parse", "page": article, "prop": "text",
    })
    html = (page.get("parse") or {}).get("text") or ""
    lignes = parse_destinations_table(_table_des_destinations(html))

    titres = [titre for _, titre, _ in lignes]
    titre_vers_iata = resolve_titles_to_iata(titres, fetch=fetch, lang=lang)

    routes: list[DirectRoute] = []
    non_resolues = 0
    for compagnie, titre, saisonnier in lignes:
        passerelle = titre_vers_iata.get(titre)
        if passerelle is None:
            non_resolues += 1
            continue
        if passerelle == iata:        # la destination elle-même, pas une passerelle
            continue
        routes.append(DirectRoute(
            carrier=compagnie, gateway=passerelle, seasonal=saisonnier,
        ))
    return routes, non_resolues


def _table_des_destinations(html: str) -> str:
    """Isole la `table.wikitable` d'en-têtes « Airlines » + « Destinations ».

    Un article d'aéroport en contient plusieurs (trafic annuel, classement des
    liaisons). Rend une chaîne vide si aucune ne correspond.
    """
    from selectolax.lexbor import LexborHTMLParser

    for table in LexborHTMLParser(html).css("table.wikitable"):
        entetes = [th.text(strip=True).lower() for th in table.css("tr th")][:3]
        if any("airline" in h for h in entetes) and any(
            "destination" in h for h in entetes
        ):
            return table.html or ""
    return ""
```

Note : `parse_destinations_table` accepte déjà un fragment `<table>`. `_table_des_destinations` rendant `""`, `LexborHTMLParser("").css_first("table")` vaut `None` et le parser rend `[]` — le chemin dégradé est déjà couvert par `test_table_vide_rend_une_liste_vide`.

- [ ] **Step 4: Lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_wiki_network.py -v`
Expected: PASS — 12 tests

- [ ] **Step 5: Vérification contre le réseau réel**

Run:

```bash
uv run python -c "
from scrapers.wiki_network import fetch_destination_network
routes, non_resolues = fetch_destination_network('LIM')
passerelles = sorted({r.gateway for r in routes})
print(f'{len(routes)} routes, {len(passerelles)} passerelles, {non_resolues} non résolues')
print('passerelles :', passerelles)
for r in routes:
    if r.carrier.startswith(('Plus Ultra', 'Level', 'Air Europa')):
        print(f'  {r.carrier} -> {r.gateway} (saisonnier={r.seasonal})')
"
```

Expected: MAD et BCN dans les passerelles ; les trois lignes `Plus Ultra Líneas Aéreas -> MAD`, `Level -> BCN`, `Air Europa -> MAD`. Si `non_resolues` dépasse 5, inspecter avant de continuer.

- [ ] **Step 6: Commit**

```bash
git add scrapers/wiki_network.py tests/test_wiki_network.py
git commit -m "feat(wiki): résolution batchée destination -> IATA + composition du réseau"
```

---

## Task 5: `normalize_carrier` et `compute_gap`

**Files:**
- Create: `scrapers/hub_discovery.py`
- Test: `tests/test_hub_discovery.py`

**Interfaces:**
- Consumes: `scrapers.wiki_network.DirectRoute` (Task 3)
- Produces:
  - `normalize_carrier(name: str) -> str`
  - `compute_gap(network: list[DirectRoute], seen_carriers: set[str]) -> list[DirectRoute]`
  - `seen_carriers_from_csv(path: str) -> set[str]`

- [ ] **Step 1: Écrire le test qui échoue**

Créer `tests/test_hub_discovery.py` :

```python
"""Logique de décision de Phase 0 : écart, classement, cache."""

from scrapers.hub_discovery import compute_gap, normalize_carrier
from scrapers.wiki_network import DirectRoute


def _route(carrier, gateway, seasonal=False):
    return DirectRoute(carrier=carrier, gateway=gateway, seasonal=seasonal)


def test_normalize_carrier_retire_les_suffixes_usuels():
    assert normalize_carrier("Plus Ultra Líneas Aéreas") == normalize_carrier(
        "Plus Ultra"
    )
    assert normalize_carrier("Delta Air Lines") == normalize_carrier("Delta")
    assert normalize_carrier("  LEVEL  ") == normalize_carrier("Level")


def test_normalize_carrier_ne_rapproche_pas_des_compagnies_distinctes():
    """Un faux positif ferait disparaître une compagnie de l'écart, donc
    perdrait silencieusement un hub. Pas de fuzzy matching."""
    assert normalize_carrier("Air Europa") != normalize_carrier("Air France")
    assert normalize_carrier("LATAM") != normalize_carrier("Level")


def test_compute_gap_retire_les_compagnies_deja_vues():
    reseau = [
        _route("Air France", "CDG"),
        _route("KLM", "AMS"),
        _route("Plus Ultra Líneas Aéreas", "MAD"),
        _route("Level", "BCN"),
    ]
    vues = {"Air France", "KLM"}
    ecart = compute_gap(reseau, vues)
    assert {r.gateway for r in ecart} == {"MAD", "BCN"}


def test_compute_gap_tolere_les_variantes_de_nom():
    """'Plus Ultra' vu dans nos résultats doit neutraliser
    'Plus Ultra Líneas Aéreas' du réseau."""
    reseau = [_route("Plus Ultra Líneas Aéreas", "MAD"), _route("Level", "BCN")]
    ecart = compute_gap(reseau, {"Plus Ultra"})
    assert {r.gateway for r in ecart} == {"BCN"}


def test_compute_gap_premier_run_rend_tout_le_reseau():
    """Au premier run le CSV est absent, seen est vide : on teste tout.
    Comportement sûr — on n'élimine rien par ignorance."""
    reseau = [_route("Air France", "CDG"), _route("Level", "BCN")]
    assert len(compute_gap(reseau, set())) == 2


def test_seen_carriers_from_csv_lit_la_colonne_compagnies(tmp_path):
    from scrapers.hub_discovery import seen_carriers_from_csv

    csv = tmp_path / "google_flights.csv"
    csv.write_text(
        "source,compagnies\n"
        "google_flights,\"Air France, KLM\"\n"
        "google_flights,Air Europa\n"
        "google_flights,\"Delta + LATAM\"\n",
        encoding="utf-8",
    )
    assert seen_carriers_from_csv(str(csv)) == {
        "Air France", "KLM", "Air Europa", "Delta", "LATAM",
    }


def test_seen_carriers_from_csv_absent_rend_un_set_vide(tmp_path):
    from scrapers.hub_discovery import seen_carriers_from_csv

    assert seen_carriers_from_csv(str(tmp_path / "inexistant.csv")) == set()
```

- [ ] **Step 2: Lancer le test pour vérifier qu'il échoue**

Run: `uv run pytest tests/test_hub_discovery.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'scrapers.hub_discovery'`

- [ ] **Step 3: Implémenter**

Créer `scrapers/hub_discovery.py` :

```python
"""Phase 0 — découverte automatique des hubs self-transfer.

Principe : un hub utile est un écart, pas une connaissance.

    écart = réseau(destination) − compagnies vues en billet unique

Une compagnie qui dessert la destination en direct sans jamais apparaître dans
nos résultats billet-unique est, par construction, une compagnie que Google ne
peut pas nous vendre depuis nos aéroports de départ — donc sans accord
d'interline, donc du long-courrier low-cost. Son aéroport de départ est un hub
self-transfer à fort rendement.

Ce module décide ; l'acquisition des données vit dans `wiki_network.py`.
"""

import csv
import os
import re

from scrapers.wiki_network import DirectRoute

# Suffixes purement commerciaux : « Delta » et « Delta Air Lines » sont la même
# compagnie. Liste volontairement courte — un rapprochement erroné ferait
# disparaître une compagnie de l'écart, donc perdrait un hub silencieusement.
_SUFFIXES_COMPAGNIE = (
    "lineas aereas", "líneas aéreas",
    "air lines", "airlines", "airways", "air",
)
_NON_ALPHANUM_RE = re.compile(r"[^a-z0-9]+")


def normalize_carrier(name: str) -> str:
    """Clé de comparaison d'un nom de compagnie.

    Casefold, retrait des suffixes commerciaux usuels, compactage. Aucun fuzzy
    matching : en cas de doute, ne pas rapprocher.
    """
    if not name:
        return ""
    cle = name.casefold().strip()
    for suffixe in _SUFFIXES_COMPAGNIE:
        if cle.endswith(" " + suffixe):
            cle = cle[: -len(suffixe) - 1].strip()
            break
    return _NON_ALPHANUM_RE.sub("", cle)


def compute_gap(
    network: list[DirectRoute], seen_carriers: set[str],
) -> list[DirectRoute]:
    """Routes du réseau dont la compagnie n'apparaît jamais en billet unique.

    `seen_carriers` vide (premier run, pas de CSV) → tout le réseau est rendu.
    C'est le comportement sûr : on n'élimine aucun candidat par ignorance.
    """
    vues = {normalize_carrier(c) for c in seen_carriers if c}
    return [r for r in network if normalize_carrier(r.carrier) not in vues]


def seen_carriers_from_csv(path: str) -> set[str]:
    """Compagnies déjà observées en billet unique, lues d'un CSV de résultats.

    La colonne `compagnies` contient soit « Air France, KLM » (Google), soit
    « Delta + LATAM » (self-transfer). On éclate sur les deux séparateurs.
    """
    if not os.path.exists(path):
        return set()
    out: set[str] = set()
    try:
        with open(path, "r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                brut = (row.get("compagnies") or "").replace(" + ", ",")
                for nom in brut.split(","):
                    nom = nom.strip()
                    if nom:
                        out.add(nom)
    except (OSError, csv.Error):
        return set()
    return out
```

- [ ] **Step 4: Lancer le test pour vérifier qu'il passe**

Run: `uv run pytest tests/test_hub_discovery.py -v`
Expected: PASS — 7 tests

- [ ] **Step 5: Vérifier l'écart sur les données réelles du projet**

Run:

```bash
uv run python -c "
from scrapers.hub_discovery import compute_gap, seen_carriers_from_csv
from scrapers.wiki_network import fetch_destination_network

vues = seen_carriers_from_csv('data/google_flights.csv')
print(f'{len(vues)} compagnies vues : {sorted(vues)}')
reseau, _ = fetch_destination_network('LIM')
ecart = compute_gap(reseau, vues)
passerelles = {}
for r in ecart:
    passerelles.setdefault(r.gateway, []).append(r.carrier)
for g, cs in sorted(passerelles.items()):
    print(f'  {g}: {sorted(set(cs))}')
"
```

Expected: `MAD` porte `Plus Ultra Líneas Aéreas` et `BCN` porte `Level`. C'est la validation du principe central du design.

- [ ] **Step 6: Commit**

```bash
git add scrapers/hub_discovery.py tests/test_hub_discovery.py
git commit -m "feat(hubs): calcul de l'écart réseau - compagnies vues"
```

---

## Task 6: `count_observed_layovers` et `rank_candidates`

**Files:**
- Modify: `scrapers/hub_discovery.py`
- Modify: `config.py` (ajout de `MAX_DISCOVERED_HUBS` et `HUB_MAX_LEG1_PRICE`)
- Test: `tests/test_hub_discovery.py` (ajouts)

**Interfaces:**
- Consumes: `compute_gap`, `DirectRoute` (Task 5) ; `cache.CachedFlightObj.layover_codes` (Task 2)
- Produces:
  - `HubCandidate` — `@dataclass(frozen=True)` : `gateway: str`, `gap_carriers: tuple[str, ...]`, `observed_layovers: int`, `best_leg1_price: float`, `best_leg1_from: str`
  - `count_observed_layovers() -> dict[str, int]`
  - `rank_candidates(gap, layover_counts, leg1_prices) -> list[HubCandidate]` où `leg1_prices: dict[str, tuple[float, str]]` associe une passerelle à `(prix, aéroport de départ)`

- [ ] **Step 1: Ajouter la configuration**

Ajouter à `config.py`, après le bloc `SELF-TRANSFER` :

```python
# ============ PHASE 0 — HUB DISCOVERY ============
MAX_DISCOVERED_HUBS = 6     # au-delà, Phase 3 devient trop longue
HUB_MAX_LEG1_PRICE = 150    # € A/R ; au-delà, la passerelle ne se rentabilise pas
```

- [ ] **Step 2: Écrire le test qui échoue**

Ajouter à `tests/test_hub_discovery.py` :

```python
from scrapers.hub_discovery import HubCandidate, rank_candidates


def test_rank_candidates_elimine_les_leg1_trop_chers():
    ecart = [_route("Plus Ultra", "MAD"), _route("Sky Airline", "MIA")]
    classement = rank_candidates(
        ecart,
        layover_counts={},
        leg1_prices={"MAD": (60.0, "ORY"), "MIA": (480.0, "CDG")},
        max_leg1_price=150,
        max_hubs=6,
    )
    assert [c.gateway for c in classement] == ["MAD"]


def test_rank_candidates_elimine_les_passerelles_sans_prix_leg1():
    """Pas de sonde réussie = passerelle inatteignable, on n'invente pas."""
    ecart = [_route("Plus Ultra", "MAD")]
    assert rank_candidates(
        ecart, layover_counts={}, leg1_prices={},
        max_leg1_price=150, max_hubs=6,
    ) == []


def test_rank_candidates_ordonne_par_escales_observees_puis_prix():
    ecart = [
        _route("A", "MAD"), _route("B", "BCN"), _route("C", "LIS"),
    ]
    classement = rank_candidates(
        ecart,
        layover_counts={"MAD": 12, "BCN": 0, "LIS": 0},
        leg1_prices={"MAD": (80.0, "ORY"), "BCN": (40.0, "CDG"),
                     "LIS": (90.0, "ORY")},
        max_leg1_price=150, max_hubs=6,
    )
    # MAD d'abord (12 escales observées), puis BCN et LIS à égalité sur les
    # escales, départagés par le prix du leg-1
    assert [c.gateway for c in classement] == ["MAD", "BCN", "LIS"]


def test_rank_candidates_applique_le_cap():
    ecart = [_route(f"C{i}", f"H{i}") for i in range(10)]
    prix = {f"H{i}": (float(10 + i), "CDG") for i in range(10)}
    classement = rank_candidates(
        ecart, layover_counts={}, leg1_prices=prix,
        max_leg1_price=150, max_hubs=3,
    )
    assert len(classement) == 3
    assert [c.gateway for c in classement] == ["H0", "H1", "H2"]


def test_rank_candidates_regroupe_les_compagnies_par_passerelle():
    ecart = [
        _route("Plus Ultra", "MAD"),
        _route("Iberojet", "MAD"),
        _route("Level", "BCN"),
    ]
    classement = rank_candidates(
        ecart, layover_counts={},
        leg1_prices={"MAD": (60.0, "ORY"), "BCN": (40.0, "CDG")},
        max_leg1_price=150, max_hubs=6,
    )
    par_passerelle = {c.gateway: c for c in classement}
    assert set(par_passerelle["MAD"].gap_carriers) == {"Plus Ultra", "Iberojet"}
    assert par_passerelle["MAD"].best_leg1_from == "ORY"


def test_count_observed_layovers_agrege_le_cache(tmp_path, monkeypatch):
    import json
    from datetime import datetime

    import cache
    from scrapers import hub_discovery

    monkeypatch.setattr(cache, "ROUND_TRIP_CACHE", str(tmp_path / "rt"))
    monkeypatch.setattr(cache, "_dirs_ensured", False)
    cache._ensure_cache_dirs()

    (tmp_path / "rt" / "CDG_LIM_2026-11-20_2026-12-13.json").write_text(
        json.dumps({
            "cached_at": datetime.now().isoformat(),
            "flights": [
                {"name": "KLM", "layover_codes": ["AMS"]},
                {"name": "Air Europa", "layover_codes": ["MAD"]},
                {"name": "Air France", "layover_codes": []},
                {"name": "Delta", "layover_codes": ["AMS"]},
            ],
        }), encoding="utf-8")

    assert hub_discovery.count_observed_layovers() == {"AMS": 2, "MAD": 1}


def test_count_observed_layovers_cache_absent(tmp_path, monkeypatch):
    import cache
    from scrapers import hub_discovery

    monkeypatch.setattr(cache, "ROUND_TRIP_CACHE", str(tmp_path / "vide"))
    monkeypatch.setattr(cache, "_dirs_ensured", False)
    assert hub_discovery.count_observed_layovers() == {}
```

- [ ] **Step 3: Lancer le test pour vérifier qu'il échoue**

Run: `uv run pytest tests/test_hub_discovery.py -v`
Expected: FAIL — `ImportError: cannot import name 'HubCandidate'`

- [ ] **Step 4: Implémenter**

Ajouter à `scrapers/hub_discovery.py` (et compléter les imports en tête avec `json`, `from dataclasses import dataclass`, `from collections import defaultdict`) :

```python
@dataclass(frozen=True)
class HubCandidate:
    """Une passerelle retenue, avec ce qui a motivé sa sélection."""
    gateway: str
    gap_carriers: tuple[str, ...]   # compagnies de l'écart desservies via elle
    observed_layovers: int          # signal B : escales Google observées
    best_leg1_price: float
    best_leg1_from: str


def count_observed_layovers() -> dict[str, int]:
    """Fréquence des codes d'escale présents dans le cache round-trip.

    Signal B. Vide tant que le cache n'a pas été réécrit après l'ajout de
    `layover_codes` — c'est assumé : le signal A porte la découverte, B n'est
    qu'une pondération qui s'enrichit aux runs suivants.
    """
    from cache import ROUND_TRIP_CACHE

    if not os.path.isdir(ROUND_TRIP_CACHE):
        return {}
    compteur: dict[str, int] = defaultdict(int)
    for nom in os.listdir(ROUND_TRIP_CACHE):
        if not nom.endswith(".json"):
            continue
        try:
            with open(os.path.join(ROUND_TRIP_CACHE, nom), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        for vol in data.get("flights") or []:
            for code in vol.get("layover_codes") or []:
                compteur[code] += 1
    return dict(compteur)


def rank_candidates(
    gap: list[DirectRoute],
    layover_counts: dict[str, int],
    leg1_prices: dict[str, tuple[float, str]],
    *,
    max_leg1_price: float,
    max_hubs: int,
) -> list[HubCandidate]:
    """Filtre dur puis tri lexicographique, pas de somme pondérée.

    Filtre : la passerelle doit avoir un leg-1 sondé avec succès et sous
    `max_leg1_price`. Tri : escales observées décroissantes (signal B), puis
    prix du leg-1 croissant. Cap à `max_hubs`.

    Pas de poids arbitraires : chaque critère est vérifiable séparément.
    """
    par_passerelle: dict[str, list[str]] = defaultdict(list)
    for route in gap:
        par_passerelle[route.gateway].append(route.carrier)

    candidats: list[HubCandidate] = []
    for passerelle, compagnies in par_passerelle.items():
        prix_info = leg1_prices.get(passerelle)
        if prix_info is None:
            continue
        prix, depuis = prix_info
        if prix > max_leg1_price:
            continue
        candidats.append(HubCandidate(
            gateway=passerelle,
            gap_carriers=tuple(dict.fromkeys(compagnies)),
            observed_layovers=layover_counts.get(passerelle, 0),
            best_leg1_price=prix,
            best_leg1_from=depuis,
        ))

    candidats.sort(key=lambda c: (-c.observed_layovers, c.best_leg1_price, c.gateway))
    return candidats[:max_hubs]
```

Note : les paramètres `max_leg1_price` et `max_hubs` sont explicites et non lus de `config` — c'est ce qui rend la fonction testable sans monkeypatch de module.

- [ ] **Step 5: Lancer le test pour vérifier qu'il passe**

Run: `uv run pytest tests/test_hub_discovery.py -v`
Expected: PASS — 14 tests

- [ ] **Step 6: Commit**

```bash
git add config.py scrapers/hub_discovery.py tests/test_hub_discovery.py
git commit -m "feat(hubs): pondération par escales observées + classement des candidats"
```

---

## Task 7: `probe_leg1_prices_async`

**Files:**
- Modify: `scrapers/hub_discovery.py`
- Test: `tests/test_hub_discovery.py` (ajouts)

**Interfaces:**
- Consumes: `config.PARALLEL_WORKERS`, `utils.parse_price`
- Produces: `probe_leg1_prices_async(gateways: list[str], departures: list[str], probe_date, *, search=None) -> dict[str, tuple[float, str]]`

`search` est injecté pour les tests ; par défaut, la fonction utilise `scrapers.self_transfer_builder.search_one_way` via `asyncio.to_thread`, ce qui réutilise le cache one-way existant.

- [ ] **Step 1: Écrire le test qui échoue**

Ajouter à `tests/test_hub_discovery.py` :

```python
from datetime import date

from scrapers.hub_discovery import probe_leg1_prices_async


class _VolFactice:
    def __init__(self, price):
        self.price = price
        self.name = "Test Air"


async def test_probe_leg1_retient_le_moins_cher_par_passerelle():
    appels = []

    def search(date_dep, depuis, vers, max_results):
        appels.append((date_dep, depuis, vers))
        tarifs = {("CDG", "MAD"): 120.0, ("ORY", "MAD"): 55.0,
                  ("CDG", "BCN"): 40.0, ("ORY", "BCN"): 95.0}
        prix = tarifs.get((depuis, vers))
        return [_VolFactice(f"€{prix:.0f}")] if prix else []

    resultat = await probe_leg1_prices_async(
        ["MAD", "BCN"], ["CDG", "ORY"], date(2026, 11, 20), search=search,
    )
    assert resultat == {"MAD": (55.0, "ORY"), "BCN": (40.0, "CDG")}
    assert len(appels) == 4


async def test_probe_leg1_ignore_les_passerelles_sans_vol():
    def search(date_dep, depuis, vers, max_results):
        return []

    resultat = await probe_leg1_prices_async(
        ["MAD"], ["CDG"], date(2026, 11, 20), search=search,
    )
    assert resultat == {}


async def test_probe_leg1_saute_passerelle_egale_au_depart():
    """CDG comme passerelle depuis CDG n'a pas de sens — pas de requête."""
    appels = []

    def search(date_dep, depuis, vers, max_results):
        appels.append((depuis, vers))
        return [_VolFactice("€50")]

    await probe_leg1_prices_async(
        ["CDG", "MAD"], ["CDG"], date(2026, 11, 20), search=search,
    )
    assert ("CDG", "CDG") not in appels


async def test_probe_leg1_survit_a_une_exception_de_recherche():
    def search(date_dep, depuis, vers, max_results):
        if vers == "MAD":
            raise RuntimeError("timeout simulé")
        return [_VolFactice("€40")]

    resultat = await probe_leg1_prices_async(
        ["MAD", "BCN"], ["CDG"], date(2026, 11, 20), search=search,
    )
    assert resultat == {"BCN": (40.0, "CDG")}
```

- [ ] **Step 2: Lancer le test pour vérifier qu'il échoue**

Run: `uv run pytest tests/test_hub_discovery.py -v -k probe_leg1`
Expected: FAIL — `ImportError: cannot import name 'probe_leg1_prices_async'`

- [ ] **Step 3: Implémenter**

Ajouter à `scrapers/hub_discovery.py` (et `import asyncio` en tête) :

```python
_LEG1_PROBE_RESULTS = 3     # 3 suffit pour connaître l'ordre de grandeur du prix


def _default_leg1_search(date_dep, from_ap: str, to_ap: str, max_results: int):
    """Sonde par défaut : réutilise le chemin one-way existant, donc son cache."""
    from scrapers.self_transfer_builder import search_one_way

    return search_one_way(date_dep, from_ap, to_ap, max_results)


async def probe_leg1_prices_async(
    gateways: list[str],
    departures: list[str],
    probe_date,
    *,
    search=None,
) -> dict[str, tuple[float, str]]:
    """`{passerelle: (meilleur prix leg-1, aéroport de départ correspondant)}`.

    Filtre C du design : une passerelle ne vaut que si on l'atteint à bas coût.
    Une passerelle absente du résultat est une passerelle sans vol trouvé — elle
    sera éliminée par `rank_candidates`.
    """
    from config import PARALLEL_WORKERS
    from utils import parse_price

    search = search or _default_leg1_search
    semaphore = asyncio.Semaphore(PARALLEL_WORKERS)
    meilleurs: dict[str, tuple[float, str]] = {}
    verrou = asyncio.Lock()

    async def sonde(depuis: str, passerelle: str):
        async with semaphore:
            try:
                vols = await asyncio.to_thread(
                    search, probe_date, depuis, passerelle, _LEG1_PROBE_RESULTS,
                )
            except Exception:
                return
        prix = min(
            (parse_price(getattr(v, "price", None)) for v in vols or []),
            default=float("inf"),
        )
        if prix == float("inf"):
            return
        async with verrou:
            actuel = meilleurs.get(passerelle)
            if actuel is None or prix < actuel[0]:
                meilleurs[passerelle] = (prix, depuis)

    taches = [
        sonde(depuis, passerelle)
        for passerelle in gateways
        for depuis in departures
        if passerelle != depuis
    ]
    await asyncio.gather(*taches)
    return meilleurs
```

- [ ] **Step 4: Lancer le test pour vérifier qu'il passe**

Run: `uv run pytest tests/test_hub_discovery.py -v`
Expected: PASS — 18 tests

- [ ] **Step 5: Commit**

```bash
git add scrapers/hub_discovery.py tests/test_hub_discovery.py
git commit -m "feat(hubs): sonde des prix leg-1 vers les passerelles candidates"
```

---

## Task 8: `discover_hubs_async`, cache, config et CLI

**Files:**
- Modify: `scrapers/hub_discovery.py`
- Modify: `config.py`
- Modify: `main.py`
- Test: `tests/test_hub_discovery.py` (ajouts)

**Interfaces:**
- Consumes: tout ce qui précède dans `hub_discovery`, `wiki_network.fetch_destination_network`
- Produces:
  - `HUB_DISCOVERY_FILE = "data/hub_discovery.json"`
  - `discover_hubs_async(arrival_airports: list[str], *, force_refresh: bool = False) -> list[str]`
  - `discover_hubs(arrival_airports, *, force_refresh=False) -> list[str]` — wrapper sync
  - `render_candidates_table(candidats: list[HubCandidate]) -> rich.table.Table`
  - `main.main_discover_hubs()`, `main.main_force_hubs()`

- [ ] **Step 1: Compléter la configuration**

Remplacer le bloc `PHASE 0` de `config.py` par :

```python
# ============ PHASE 0 — HUB DISCOVERY ============
USE_HUB_DISCOVERY = True
HUB_DISCOVERY_TTL_DAYS = 30   # un réseau aérien bouge en semaines, pas en heures
MAX_DISCOVERED_HUBS = 6       # au-delà, Phase 3 devient trop longue
HUB_MAX_LEG1_PRICE = 150      # € A/R ; au-delà, la passerelle ne se rentabilise pas
HUB_PROBE_DATE_OFFSET_DAYS = 30   # date témoin leg-1 = START_DATE + cet offset,
                                  # pour sonder en milieu de fenêtre, pas au bord
WIKIPEDIA_LANG = "en"         # les tables EN sont les mieux tenues
```

Et remplacer, dans le bloc `SELF-TRANSFER` :

```python
SELF_TRANSFER_HUBS = ["YUL"]
```

par :

```python
# None → hubs calculés par Phase 0. Liste non vide → override explicite, Phase 0
# sautée (utile en debug ou pour reproduire un run passé).
SELF_TRANSFER_HUBS = None
```

- [ ] **Step 2: Écrire le test qui échoue**

Ajouter à `tests/test_hub_discovery.py` :

```python
def test_cache_discovery_aller_retour(tmp_path, monkeypatch):
    from scrapers import hub_discovery

    fichier = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(fichier))

    hub_discovery._save_discovery(["MAD", "BCN"], ["LIM"])
    assert hub_discovery._load_discovery(["LIM"]) == ["MAD", "BCN"]


def test_cache_discovery_expire(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timedelta

    from scrapers import hub_discovery

    fichier = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(fichier))
    vieux = (datetime.now() - timedelta(days=60)).isoformat()
    fichier.write_text(json.dumps({
        "checked_at": vieux, "arrivals": ["LIM"], "hubs": ["MAD"],
    }), encoding="utf-8")

    assert hub_discovery._load_discovery(["LIM"]) is None


def test_cache_discovery_invalide_si_arrivees_changent(tmp_path, monkeypatch):
    """Changer ARRIVAL_AIRPORTS change le réseau, donc les hubs."""
    from scrapers import hub_discovery

    fichier = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(fichier))
    hub_discovery._save_discovery(["MAD"], ["LIM"])

    assert hub_discovery._load_discovery(["LIM", "CUZ"]) is None


def test_cache_discovery_corrompu_traite_comme_un_miss(tmp_path, monkeypatch):
    from scrapers import hub_discovery

    fichier = tmp_path / "hub_discovery.json"
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE", str(fichier))
    fichier.write_text("{ ceci n'est pas du json", encoding="utf-8")

    assert hub_discovery._load_discovery(["LIM"]) is None
```

- [ ] **Step 3: Lancer le test pour vérifier qu'il échoue**

Run: `uv run pytest tests/test_hub_discovery.py -v -k discovery`
Expected: FAIL — `AttributeError: module 'scrapers.hub_discovery' has no attribute 'HUB_DISCOVERY_FILE'`

- [ ] **Step 4: Implémenter cache et orchestration**

Ajouter à `scrapers/hub_discovery.py` (compléter les imports : `from datetime import datetime, timedelta`) :

```python
HUB_DISCOVERY_FILE = "data/hub_discovery.json"


def _load_discovery(arrival_airports: list[str]) -> list[str] | None:
    """Hubs en cache, ou None si absent / expiré / périmètre d'arrivées changé.

    Même pattern que `prefilter._load_validity` : un fichier JSON dédié avec son
    propre TTL, pas `cache.py` qui est câblé sur CACHE_TTL_HOURS (24 h).
    """
    from config import HUB_DISCOVERY_TTL_DAYS

    if not os.path.exists(HUB_DISCOVERY_FILE):
        return None
    try:
        with open(HUB_DISCOVERY_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    if sorted(data.get("arrivals") or []) != sorted(arrival_airports):
        return None
    try:
        age = datetime.now() - datetime.fromisoformat(data.get("checked_at", ""))
    except (TypeError, ValueError):
        return None
    if age >= timedelta(days=HUB_DISCOVERY_TTL_DAYS):
        return None
    hubs = data.get("hubs")
    return hubs if isinstance(hubs, list) else None


def _save_discovery(hubs: list[str], arrival_airports: list[str]) -> None:
    os.makedirs(os.path.dirname(HUB_DISCOVERY_FILE), exist_ok=True)
    payload = {
        "checked_at": datetime.now().isoformat(),
        "arrivals": sorted(arrival_airports),
        "hubs": hubs,
    }
    try:
        with open(HUB_DISCOVERY_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except OSError as e:
        print(f"⚠️  Écriture de {HUB_DISCOVERY_FILE} impossible : {e}")


def render_candidates_table(candidats: list[HubCandidate]):
    """Tableau Rich des passerelles retenues et de ce qui les a motivées."""
    from rich.table import Table

    table = Table(
        title="🛰️  Hubs découverts",
        title_style="bold cyan", header_style="bold", padding=(0, 1),
    )
    table.add_column("Hub", style="bold")
    table.add_column("Compagnies de l'écart")
    table.add_column("Escales vues", justify="right")
    table.add_column("Leg-1", justify="right")
    for c in candidats:
        table.add_row(
            c.gateway,
            ", ".join(c.gap_carriers)[:52],
            str(c.observed_layovers),
            f"{c.best_leg1_price:.0f} € depuis {c.best_leg1_from}",
        )
    return table


async def discover_hubs_async(
    arrival_airports: list[str], *, force_refresh: bool = False,
) -> list[str]:
    """Hubs self-transfer calculés pour ces aéroports d'arrivée.

    Ordre : cache → réseau Wikipédia → écart → signal B → sonde leg-1 →
    classement → cache. Tout signal perdu est annoncé.
    """
    from datetime import timedelta as _timedelta

    from rich.console import Console

    from config import (
        DEPARTURE_AIRPORTS, GOOGLE_FLIGHTS_CSV, HUB_MAX_LEG1_PRICE,
        HUB_PROBE_DATE_OFFSET_DAYS, MAX_DISCOVERED_HUBS, START_DATE,
        WIKIPEDIA_LANG,
    )
    from scrapers.wiki_network import fetch_destination_network

    console = Console()
    print("\n" + "═" * 80)
    print(f"{'🛰️  PHASE 0 — DÉCOUVERTE DES HUBS':^80}")
    print("═" * 80 + "\n")

    if not force_refresh:
        en_cache = _load_discovery(arrival_airports)
        if en_cache is not None:
            print(f"📦 Hubs en cache ({HUB_DISCOVERY_FILE}) : {en_cache}")
            return en_cache

    # 1. réseau de vols directs de chaque destination
    reseau = []
    total_non_resolues = 0
    for arrivee in arrival_airports:
        try:
            routes, non_resolues = await asyncio.to_thread(
                fetch_destination_network, arrivee, lang=WIKIPEDIA_LANG,
            )
        except Exception as e:
            print(f"⚠️  Réseau Wikipédia indisponible pour {arrivee} : "
                  f"{type(e).__name__}. Signal A perdu pour cette destination.")
            continue
        if not routes:
            print(f"⚠️  Aucune table de destinations exploitable pour {arrivee}. "
                  f"Signal A perdu pour cette destination.")
        reseau.extend(routes)
        total_non_resolues += non_resolues
    if total_non_resolues:
        print(f"⚠️  {total_non_resolues} destination(s) non résolues en code IATA "
              f"(ignorées)")
    print(f"🌐 Réseau direct : {len(reseau)} liaisons, "
          f"{len({r.gateway for r in reseau})} passerelles")

    if not reseau:
        print("❌ Aucun réseau obtenu → aucun hub calculable. Phase 3 sera sautée.")
        return []

    # 2. écart avec ce qu'on voit déjà en billet unique
    vues = seen_carriers_from_csv(GOOGLE_FLIGHTS_CSV)
    if not vues:
        print(f"ℹ️  {GOOGLE_FLIGHTS_CSV} absent ou vide → aucune compagnie connue, "
              f"tout le réseau est candidat (comportement du premier run)")
    ecart = compute_gap(reseau, vues)
    print(f"🔍 Écart : {len(ecart)} liaisons portées par des compagnies jamais "
          f"vues en billet unique ({len(vues)} compagnies connues)")

    # 3. signal B
    escales = count_observed_layovers()
    if not escales:
        print("ℹ️  Aucune escale en cache → signal B vide, le classement repose "
              "sur le prix du leg-1 (normal au premier run après la mise à jour)")

    # 4. filtre C
    date_sonde = START_DATE + _timedelta(days=HUB_PROBE_DATE_OFFSET_DAYS)
    passerelles = sorted({r.gateway for r in ecart})
    print(f"💰 Sonde leg-1 vers {len(passerelles)} passerelles "
          f"depuis {len(DEPARTURE_AIRPORTS)} départs (date témoin {date_sonde})")
    prix_leg1 = await probe_leg1_prices_async(
        passerelles, list(DEPARTURE_AIRPORTS), date_sonde,
    )

    # 5. classement
    candidats = rank_candidates(
        ecart, escales, prix_leg1,
        max_leg1_price=HUB_MAX_LEG1_PRICE, max_hubs=MAX_DISCOVERED_HUBS,
    )
    if not candidats:
        print(f"❌ Aucune passerelle sous {HUB_MAX_LEG1_PRICE} € de leg-1. "
              f"Augmente HUB_MAX_LEG1_PRICE ou vérifie les sondes.")
        return []

    console.print(render_candidates_table(candidats))
    hubs = [c.gateway for c in candidats]
    _save_discovery(hubs, arrival_airports)
    print(f"\n💾 {len(hubs)} hubs sauvés dans {HUB_DISCOVERY_FILE} : {hubs}")
    return hubs


def discover_hubs(arrival_airports: list[str], *, force_refresh: bool = False):
    """Wrapper sync, comme `prefilter_routes` / `run_calendar_picker_scraper`."""
    return asyncio.run(discover_hubs_async(arrival_airports,
                                           force_refresh=force_refresh))
```

- [ ] **Step 5: Ajouter les modes CLI**

Dans `main.py`, ajouter après `main_force_prefilter()` :

```python
def main_discover_hubs():
    """Phase 0 seule : affiche les hubs calculés et ce qui les motive."""
    from config import ARRIVAL_AIRPORTS
    from scrapers.hub_discovery import discover_hubs
    discover_hubs(list(ARRIVAL_AIRPORTS))


def main_force_hubs():
    """Recalcule les hubs en ignorant le cache."""
    from config import ARRIVAL_AIRPORTS
    from scrapers.hub_discovery import discover_hubs
    discover_hubs(list(ARRIVAL_AIRPORTS), force_refresh=True)
```

Ajouter au dispatch `if __name__ == "__main__":`, avant `elif cmd in ("-h", "--help")` :

```python
        elif cmd == "--discover-hubs":
            main_discover_hubs()
        elif cmd == "--force-hubs":
            main_force_hubs()
```

Et à `print_usage()`, après la ligne `--force-prefilter` :

```python
    print("  python main.py --discover-hubs       # Phase 0 seule : hubs calculés + justification")
    print("  python main.py --force-hubs          # Force un recalcul des hubs")
```

- [ ] **Step 6: Lancer les tests pour vérifier qu'ils passent**

Run: `uv run pytest tests/test_hub_discovery.py -v`
Expected: PASS — 22 tests

- [ ] **Step 7: Vérifier Phase 0 de bout en bout**

Run: `uv run python main.py --force-hubs`
Expected: le tableau Rich « Hubs découverts » contenant **MAD et BCN**, puis `data/hub_discovery.json` écrit. Vérifier ensuite que le cache est pris :

Run: `uv run python main.py --discover-hubs`
Expected: `📦 Hubs en cache (data/hub_discovery.json) : [...]` sans aucune requête réseau.

- [ ] **Step 8: Commit**

```bash
git add config.py main.py scrapers/hub_discovery.py tests/test_hub_discovery.py
git commit -m "feat(hubs): orchestration Phase 0 + cache 30j + modes --discover-hubs/--force-hubs"
```

---

## Task 9: `collect_leg_queries`

**Files:**
- Modify: `scrapers/self_transfer_builder.py`
- Test: `tests/test_self_transfer_passes.py`

**Interfaces:**
- Consumes: `config.SELF_TRANSFER_TEST_DAY_BEFORE`
- Produces: `collect_leg_queries(combos: list[tuple], hubs: list[str]) -> set[tuple[date, str, str]]`

`combos` est au format partagé du projet : `(date_aller, date_retour, duration, dep, arrival)`, identique à `utils.generate_combinations()`.

Les 6 requêtes par (combo, hub) reproduisent exactement celles du code actuel (`self_transfer_builder.py:228-263`) : leg1 jour J, leg1 veille, leg2, leg3, leg4 jour R, leg4 lendemain.

- [ ] **Step 1: Écrire le test qui échoue**

Créer `tests/test_self_transfer_passes.py` :

```python
"""Les trois passes du self-transfer builder : collect / fetch / combine."""

from datetime import date

from scrapers.self_transfer_builder import collect_leg_queries

COMBO_A = (date(2026, 11, 20), date(2026, 12, 13), 23, "CDG", "LIM")
COMBO_B = (date(2026, 11, 20), date(2026, 12, 13), 23, "CDG", "CUZ")
COMBO_C = (date(2026, 11, 27), date(2026, 12, 20), 23, "CDG", "LIM")


def test_six_requetes_par_combo_et_hub():
    """leg1 jour J + leg1 veille + leg2 + leg3 + leg4 jour R + leg4 lendemain."""
    requetes = collect_leg_queries([COMBO_A], ["MAD"])
    assert requetes == {
        (date(2026, 11, 20), "CDG", "MAD"),   # leg1 jour J
        (date(2026, 11, 19), "CDG", "MAD"),   # leg1 veille
        (date(2026, 11, 20), "MAD", "LIM"),   # leg2
        (date(2026, 12, 13), "LIM", "MAD"),   # leg3
        (date(2026, 12, 13), "MAD", "CDG"),   # leg4 jour R
        (date(2026, 12, 14), "MAD", "CDG"),   # leg4 lendemain
    }


def test_deduplique_les_legs_partages_entre_combos():
    """COMBO_A et COMBO_B partagent les dates et le départ : les requêtes leg1
    et leg4 sont identiques, elles ne doivent apparaître qu'une fois. C'est tout
    l'intérêt de la passe collect."""
    seules = collect_leg_queries([COMBO_A], ["MAD"])
    deux = collect_leg_queries([COMBO_A, COMBO_B], ["MAD"])
    assert len(seules) == 6
    # +2 seulement : leg2 MAD->CUZ et leg3 CUZ->MAD. Les 4 autres sont partagées.
    assert len(deux) == 8
    assert (date(2026, 11, 20), "MAD", "CUZ") in deux
    assert (date(2026, 12, 13), "CUZ", "MAD") in deux


def test_dates_distinctes_ne_sont_pas_dedupliquees():
    requetes = collect_leg_queries([COMBO_A, COMBO_C], ["MAD"])
    assert len(requetes) == 12


def test_saute_le_hub_egal_au_depart_ou_a_larrivee():
    assert collect_leg_queries([COMBO_A], ["CDG"]) == set()
    assert collect_leg_queries([COMBO_A], ["LIM"]) == set()


def test_plusieurs_hubs_multiplient_les_requetes():
    requetes = collect_leg_queries([COMBO_A], ["MAD", "BCN"])
    assert len(requetes) == 12
    assert {h for _, _, h in requetes} | {h for _, h, _ in requetes} >= {"MAD", "BCN"}


def test_sans_veille_ni_lendemain(monkeypatch):
    from scrapers import self_transfer_builder

    monkeypatch.setattr(
        self_transfer_builder, "SELF_TRANSFER_TEST_DAY_BEFORE", False
    )
    requetes = collect_leg_queries([COMBO_A], ["MAD"])
    assert len(requetes) == 4
    assert (date(2026, 11, 19), "CDG", "MAD") not in requetes
    assert (date(2026, 12, 14), "MAD", "CDG") not in requetes
```

- [ ] **Step 2: Lancer le test pour vérifier qu'il échoue**

Run: `uv run pytest tests/test_self_transfer_passes.py -v`
Expected: FAIL — `ImportError: cannot import name 'collect_leg_queries'`

- [ ] **Step 3: Implémenter**

Ajouter à `scrapers/self_transfer_builder.py`, après les imports :

```python
def collect_leg_queries(
    combos: list[tuple], hubs: list[str],
) -> set[tuple[date, str, str]]:
    """Ensemble des recherches one-way nécessaires — sans aucun appel réseau.

    Première des trois passes. Son intérêt : plusieurs combos partagent
    massivement leurs legs (même date_aller, même départ, hubs communs). En
    collectant d'abord l'ensemble des clés uniques, on ne paie chaque recherche
    qu'une fois, là où l'ancienne boucle imbriquée la réémettait par combo.

    Les 6 requêtes par (combo, hub) sont celles de l'implémentation d'origine :
    leg1 jour J, leg1 veille, leg2, leg3, leg4 jour R, leg4 lendemain.
    """
    requetes: set[tuple[date, str, str]] = set()
    for date_aller, date_retour, _duration, dep, arrival in combos:
        for hub in hubs:
            if hub == dep or hub == arrival:
                continue
            requetes.add((date_aller, dep, hub))                       # leg1 jour J
            requetes.add((date_aller, hub, arrival))                   # leg2
            requetes.add((date_retour, arrival, hub))                  # leg3
            requetes.add((date_retour, hub, dep))                      # leg4 jour R
            if SELF_TRANSFER_TEST_DAY_BEFORE:
                requetes.add((date_aller - timedelta(days=1), dep, hub))
                requetes.add((date_retour + timedelta(days=1), hub, dep))
    return requetes
```

`date`, `timedelta` et `SELF_TRANSFER_TEST_DAY_BEFORE` sont déjà importés en tête du module.

- [ ] **Step 4: Lancer le test pour vérifier qu'il passe**

Run: `uv run pytest tests/test_self_transfer_passes.py -v`
Expected: PASS — 6 tests

- [ ] **Step 5: Commit**

```bash
git add scrapers/self_transfer_builder.py tests/test_self_transfer_passes.py
git commit -m "feat(self-transfer): passe collect - ensemble des legs uniques à chercher"
```

---

## Task 10: `fetch_legs_async`

**Files:**
- Modify: `scrapers/self_transfer_builder.py`
- Test: `tests/test_self_transfer_passes.py` (ajouts)

**Interfaces:**
- Consumes: `collect_leg_queries` (Task 9), `search_one_way` (existant, inchangé), `config.PARALLEL_WORKERS`, `config.THROTTLE_MIN/MAX`, `config.SELF_TRANSFER_LEGS_PER_SEARCH`
- Produces: `fetch_legs_async(queries: set[tuple[date, str, str]], *, search=None) -> dict[tuple[date, str, str], list]`

Deuxième passe. Isolée de la combinatoire : elle ne fait que résoudre un ensemble de clés en parallèle. `search` est injectable pour les tests ; par défaut `search_one_way`, ce qui conserve le cache disque one-way existant.

- [ ] **Step 1: Écrire le test qui échoue**

Ajouter à `tests/test_self_transfer_passes.py` :

```python
from scrapers.self_transfer_builder import fetch_legs_async


class _Leg:
    """Objet Flight-like minimal. Les formats de `departure`/`arrival` sont ceux
    qu'attend `utils.parse_time_str` : '<h>:<m> <AM/PM> on <jour>, <mois> <j>'."""

    def __init__(self, name, price, departure, arrival, duration="2 hr 0 min"):
        self.name = name
        self.price = price
        self.departure = departure
        self.arrival = arrival
        self.duration = duration
        self.stops = 0


async def test_fetch_legs_une_requete_par_cle():
    appels = []

    def search(date_dep, depuis, vers, max_results):
        appels.append((date_dep, depuis, vers))
        return [_Leg("Test", "€100", "", "")]

    requetes = collect_leg_queries([COMBO_A, COMBO_B], ["MAD"])
    legs = await fetch_legs_async(requetes, search=search)

    assert len(appels) == len(requetes) == 8
    assert len(set(appels)) == len(appels), "aucune clé ne doit être demandée deux fois"
    assert set(legs) == requetes


async def test_fetch_legs_isole_les_echecs():
    """Une recherche qui lève ne doit pas faire tomber les autres."""
    def search(date_dep, depuis, vers, max_results):
        if vers == "MAD" and depuis == "CDG":
            raise RuntimeError("timeout simulé")
        return [_Leg("Test", "€100", "", "")]

    requetes = collect_leg_queries([COMBO_A], ["MAD"])
    legs = await fetch_legs_async(requetes, search=search)

    assert legs[(date(2026, 11, 20), "CDG", "MAD")] == []
    assert legs[(date(2026, 11, 20), "MAD", "LIM")] != []


async def test_fetch_legs_ensemble_vide():
    async def _jamais_appele(*a, **k):
        raise AssertionError("ne doit pas être appelé")

    assert await fetch_legs_async(set(), search=_jamais_appele) == {}


async def test_fetch_legs_normalise_none_en_liste_vide():
    def search(date_dep, depuis, vers, max_results):
        return None

    requetes = collect_leg_queries([COMBO_A], ["MAD"])
    legs = await fetch_legs_async(requetes, search=search)
    assert all(v == [] for v in legs.values())
```

- [ ] **Step 2: Lancer le test pour vérifier qu'il échoue**

Run: `uv run pytest tests/test_self_transfer_passes.py -v -k fetch_legs`
Expected: FAIL — `ImportError: cannot import name 'fetch_legs_async'`

- [ ] **Step 3: Implémenter**

Ajouter `import asyncio` en tête de `scrapers/self_transfer_builder.py`, ajouter `PARALLEL_WORKERS` au bloc d'import depuis `config`, puis ajouter après `collect_leg_queries` :

```python
async def fetch_legs_async(
    queries: set[tuple[date, str, str]], *, search=None,
) -> dict[tuple[date, str, str], list]:
    """Résout chaque clé exactement une fois, en parallèle.

    Deuxième passe. Le throttle et le cache disque restent ceux de
    `search_one_way` ; ce qui change, c'est qu'une clé n'est demandée qu'une
    fois et que les requêtes se recouvrent au lieu de s'enchaîner.

    Un échec isolé donne une liste vide pour cette clé, jamais une exception
    propagée : une combinaison manquante vaut mieux qu'un run perdu.
    """
    search = search or search_one_way
    semaphore = asyncio.Semaphore(PARALLEL_WORKERS)
    resultats: dict[tuple[date, str, str], list] = {}
    verrou = asyncio.Lock()

    async def resoudre(cle: tuple[date, str, str]):
        date_dep, depuis, vers = cle
        async with semaphore:
            try:
                vols = await asyncio.to_thread(
                    search, date_dep, depuis, vers, SELF_TRANSFER_LEGS_PER_SEARCH,
                )
            except Exception:
                vols = []
            await asyncio.sleep(random.uniform(THROTTLE_MIN, THROTTLE_MAX))
        async with verrou:
            resultats[cle] = vols or []

    await asyncio.gather(*(resoudre(cle) for cle in queries))
    return resultats
```

Le bloc d'import depuis `config` devient :

```python
from config import (
    DEPARTURE_AIRPORTS,
    MIN_PRICE, MAX_PRICE, MAX_DURATION_HOURS,
    THROTTLE_MIN, THROTTLE_MAX,
    SELF_TRANSFER_HUBS, MIN_LAYOVER_HOURS, MAX_LAYOVER_HOURS,
    SELF_TRANSFER_MAX_COMBOS, SELF_TRANSFER_LEGS_PER_SEARCH,
    SELF_TRANSFER_TEST_DAY_BEFORE, USE_CACHE,
    PARALLEL_WORKERS,
)
```

- [ ] **Step 4: Lancer le test pour vérifier qu'il passe**

Run: `uv run pytest tests/test_self_transfer_passes.py -v`
Expected: PASS — 10 tests

- [ ] **Step 5: Commit**

```bash
git add scrapers/self_transfer_builder.py tests/test_self_transfer_passes.py
git commit -m "feat(self-transfer): passe fetch async - une requête par clé unique"
```

---

## Task 11: `combine_offers`, remplacement de l'orchestration et câblage `main()`

**Files:**
- Modify: `scrapers/self_transfer_builder.py:179-319` (l'ancienne `run_self_transfer_builder` est **supprimée** dans ce même commit)
- Modify: `main.py`
- Test: `tests/test_self_transfer_passes.py` (ajouts)

**Interfaces:**
- Consumes: `collect_leg_queries` (Task 9), `fetch_legs_async` (Task 10), `build_offer_from_legs` et `try_combinations` (existants, inchangés), `discover_hubs` (Task 8)
- Produces:
  - `combine_offers(combos: list[tuple], hubs: list[str], legs: dict[tuple[date, str, str], list]) -> list[FlightOffer]`
  - `_target_combos(google_flights_results) -> list[tuple]`
  - `run_self_transfer_builder_async(google_flights_results, hubs: list[str]) -> list[FlightOffer]`
  - `run_self_transfer_builder(google_flights_results=None, hubs: list[str] | None = None) -> list[FlightOffer]`
  - `main.resolve_hubs() -> list[str]`

**Pourquoi combine et le remplacement sont dans la même tâche :** `combine_offers` reproduit la combinatoire que porte aujourd'hui l'ancienne `run_self_transfer_builder`. Les introduire séparément ferait coexister deux fois la même logique dans le fichier. Ce commit ajoute la version pure **et** retire celle qu'elle remplace.

`combine_offers` est la raison principale de la refonte : la combinatoire est aujourd'hui enchâssée entre des appels réseau, donc non testable.

- [ ] **Step 1: Écrire les tests qui échouent**

Ajouter à `tests/test_self_transfer_passes.py` :

```python
from scrapers.self_transfer_builder import combine_offers


def _legs_coherents():
    """Un enchaînement CDG→MAD→LIM / LIM→MAD→CDG avec des escales de ~6 h,
    dans la fenêtre MIN_LAYOVER_HOURS..MAX_LAYOVER_HOURS (4 h..28 h)."""
    return {
        (date(2026, 11, 20), "CDG", "MAD"): [
            _Leg("Vueling", "€45",
                 "8:00 AM on Friday, November 20",
                 "10:00 AM on Friday, November 20")],
        (date(2026, 11, 20), "MAD", "LIM"): [
            _Leg("Plus Ultra", "€450",
                 "4:00 PM on Friday, November 20",
                 "11:00 PM on Friday, November 20", "12 hr 0 min")],
        (date(2026, 12, 13), "LIM", "MAD"): [
            _Leg("Plus Ultra", "€430",
                 "1:00 AM on Sunday, December 13",
                 "8:00 AM on Sunday, December 13", "12 hr 0 min")],
        (date(2026, 12, 13), "MAD", "CDG"): [
            _Leg("Vueling", "€50",
                 "2:00 PM on Sunday, December 13",
                 "4:00 PM on Sunday, December 13")],
    }


def test_combine_offers_construit_une_offre_sans_reseau():
    offres = combine_offers([COMBO_A], ["MAD"], _legs_coherents())
    assert len(offres) == 1
    offre = offres[0]
    assert offre.source == "self_transfer_built"
    assert offre.self_transfer is True
    assert offre.from_airport == "CDG"
    assert offre.to_airport == "LIM"
    assert offre.prix_billet == 45 + 450 + 430 + 50
    assert "MAD" in offre.escale


def test_combine_offers_sans_legs_ne_produit_rien():
    assert combine_offers([COMBO_A], ["MAD"], {}) == []


def test_combine_offers_leg_manquant_au_milieu():
    """Si leg2 manque, aucune offre — pas d'exception."""
    legs = _legs_coherents()
    del legs[(date(2026, 11, 20), "MAD", "LIM")]
    assert combine_offers([COMBO_A], ["MAD"], legs) == []


def test_combine_offers_rejette_les_escales_trop_courtes():
    """MIN_LAYOVER_HOURS = 4 : une escale de 1 h doit être écartée."""
    legs = _legs_coherents()
    legs[(date(2026, 11, 20), "MAD", "LIM")] = [
        _Leg("Plus Ultra", "€450",
             "11:00 AM on Friday, November 20",
             "11:00 PM on Friday, November 20", "12 hr 0 min")]
    assert combine_offers([COMBO_A], ["MAD"], legs) == []


def test_combine_offers_garde_la_meilleure_par_combo_et_hub():
    """Deux leg2 possibles → une seule offre, celle du meilleur score."""
    legs = _legs_coherents()
    legs[(date(2026, 11, 20), "MAD", "LIM")] = [
        _Leg("Plus Ultra", "€450",
             "4:00 PM on Friday, November 20",
             "11:00 PM on Friday, November 20", "12 hr 0 min"),
        _Leg("Air Europa", "€900",
             "5:00 PM on Friday, November 20",
             "11:30 PM on Friday, November 20", "12 hr 0 min"),
    ]
    offres = combine_offers([COMBO_A], ["MAD"], legs)
    assert len(offres) == 1
    assert offres[0].prix_billet == 45 + 450 + 430 + 50


def test_combine_offers_saute_le_hub_egal_au_depart():
    assert combine_offers([COMBO_A], ["CDG"], _legs_coherents()) == []


async def test_pipeline_complet_sans_reseau():
    """collect → fetch → combine, bout en bout, transport factice."""
    legs_connus = _legs_coherents()

    def search(date_dep, depuis, vers, max_results):
        return legs_connus.get((date_dep, depuis, vers), [])

    requetes = collect_leg_queries([COMBO_A], ["MAD"])
    legs = await fetch_legs_async(requetes, search=search)
    offres = combine_offers([COMBO_A], ["MAD"], legs)

    assert len(offres) == 1
    assert offres[0].prix_billet == 45 + 450 + 430 + 50


def test_run_self_transfer_builder_sans_hub_ne_leve_pas():
    from scrapers.self_transfer_builder import run_self_transfer_builder

    assert run_self_transfer_builder([], hubs=[]) == []
```

- [ ] **Step 2: Lancer les tests pour vérifier qu'ils échouent**

Run: `uv run pytest tests/test_self_transfer_passes.py -v -k "combine or pipeline_complet or sans_hub"`
Expected: FAIL — `ImportError: cannot import name 'combine_offers'`

- [ ] **Step 3: Implémenter `combine_offers`**

Ajouter à `scrapers/self_transfer_builder.py`, après `fetch_legs_async` :

```python
def combine_offers(
    combos: list[tuple],
    hubs: list[str],
    legs: dict[tuple[date, str, str], list],
) -> list[FlightOffer]:
    """Meilleure offre self-transfer par (combo, hub) — zéro appel réseau.

    Troisième passe. Reproduit la combinatoire d'origine : 4 croisements
    (leg1 jour J / veille) × (leg4 jour R / lendemain), puis sélection au score.
    Étant pure, elle est testable — ce qui était impossible tant que les appels
    réseau étaient enchâssés dans les boucles.
    """
    resultats: list[FlightOffer] = []

    for date_aller, date_retour, duration, dep, arrival in combos:
        for hub in hubs:
            if hub == dep or hub == arrival:
                continue

            veille = date_aller - timedelta(days=1)
            lendemain = date_retour + timedelta(days=1)

            legs1_jour_j = legs.get((date_aller, dep, hub), [])
            legs1_veille = (
                legs.get((veille, dep, hub), [])
                if SELF_TRANSFER_TEST_DAY_BEFORE else []
            )
            legs2 = legs.get((date_aller, hub, arrival), [])
            legs3 = legs.get((date_retour, arrival, hub), [])
            legs4_jour_r = legs.get((date_retour, hub, dep), [])
            legs4_lendemain = (
                legs.get((lendemain, hub, dep), [])
                if SELF_TRANSFER_TEST_DAY_BEFORE else []
            )

            if not legs2 or not legs3:
                continue
            if not legs1_jour_j and not legs1_veille:
                continue
            if not legs4_jour_r and not legs4_lendemain:
                continue

            # (legs1, date du leg1) × (legs4, date du leg4)
            variantes_aller = [(legs1_jour_j, date_aller), (legs1_veille, veille)]
            variantes_retour = [(legs4_jour_r, date_retour),
                                (legs4_lendemain, lendemain)]

            candidates: list[FlightOffer] = []
            for legs1, date_leg1 in variantes_aller:
                if not legs1:
                    continue
                for legs4, date_leg4 in variantes_retour:
                    if not legs4:
                        continue
                    candidates.extend(try_combinations(
                        legs1, legs2, legs3, legs4,
                        date_leg1, date_aller, date_retour, date_leg4,
                        duration, dep, arrival, hub,
                    ))

            if candidates:
                resultats.append(min(candidates, key=lambda o: o.score))

    return resultats
```

- [ ] **Step 4: Remplacer l'orchestration**

Supprimer intégralement l'ancienne fonction `run_self_transfer_builder` (de `def run_self_transfer_builder(` jusqu'à la fin du fichier) et la remplacer par :

```python
def _target_combos(google_flights_results: list[FlightOffer] | None) -> list[tuple]:
    """Combos à explorer : les meilleurs du run Google, ou un échantillon."""
    if not google_flights_results:
        combos = generate_combinations()[:SELF_TRANSFER_MAX_COMBOS]
        print(f"📊 {len(combos)} combinaisons (échantillon)\n")
        return combos

    uniques: dict[tuple, FlightOffer] = {}
    for offer in sorted(google_flights_results, key=lambda x: x.score):
        cle = (offer.depart_date, offer.retour_date,
               offer.from_airport, offer.to_airport)
        if cle not in uniques:
            uniques[cle] = offer
            if len(uniques) >= SELF_TRANSFER_MAX_COMBOS:
                break

    combos = [
        (date.fromisoformat(depart), date.fromisoformat(retour),
         offer.nuits + 1, dep, arrival)
        for (depart, retour, dep, arrival), offer in uniques.items()
    ]
    print(f"📊 {len(combos)} meilleures combinaisons sélectionnées du run Google\n")
    return combos


async def run_self_transfer_builder_async(
    google_flights_results: list[FlightOffer] | None,
    hubs: list[str],
) -> list[FlightOffer]:
    """Trois passes : collect (pur) → fetch (réseau, parallèle) → combine (pur)."""
    print("\n" + "═" * 80)
    print(f"{'🔀 SELF-TRANSFER BUILDER':^80}")
    print("═" * 80 + "\n")

    if not hubs:
        print("⚠️  Aucun hub fourni → self-transfer sauté.")
        return []
    print(f"🛰️  Hubs : {hubs}")

    combos = _target_combos(google_flights_results)
    if not combos:
        print("⚠️  Aucun combo à explorer → self-transfer sauté.")
        return []

    requetes = collect_leg_queries(combos, hubs)
    emises_avant_dedup = len(combos) * len(hubs) * (
        6 if SELF_TRANSFER_TEST_DAY_BEFORE else 4
    )
    print(f"🔍 {len(requetes)} recherches one-way uniques "
          f"(contre {emises_avant_dedup} sans déduplication) "
          f"| {PARALLEL_WORKERS} workers\n")

    legs = await fetch_legs_async(requetes)
    trouves = sum(1 for v in legs.values() if v)
    print(f"📥 {trouves}/{len(legs)} clés avec au moins un vol")

    resultats = combine_offers(combos, hubs, legs)
    print(f"\n✅ Self-transfer builder terminé : {len(resultats)} offres construites")
    if not resultats:
        print("ℹ️  Aucune combinaison ne respecte les contraintes d'escale "
              f"({MIN_LAYOVER_HOURS}h-{MAX_LAYOVER_HOURS}h), de prix "
              f"({MIN_PRICE}-{MAX_PRICE} €) ou de durée ({MAX_DURATION_HOURS}h).")
    return resultats


def run_self_transfer_builder(
    google_flights_results: list[FlightOffer] | None = None,
    hubs: list[str] | None = None,
) -> list[FlightOffer]:
    """Wrapper sync. `hubs=None` → `SELF_TRANSFER_HUBS` s'il est défini, sinon []."""
    if hubs is None:
        hubs = list(SELF_TRANSFER_HUBS or [])
    return asyncio.run(run_self_transfer_builder_async(google_flights_results, hubs))
```

`time` et `defaultdict` ne sont plus utilisés — retirer leurs imports en tête du module. `random` reste utilisé par `fetch_legs_async`.

- [ ] **Step 5: Câbler `main.py`**

Ajouter dans `main.py`, après les imports :

```python
def resolve_hubs() -> list[str]:
    """Hubs self-transfer : override explicite de config, sinon Phase 0.

    `SELF_TRANSFER_HUBS` non vide court-circuite la découverte — utile en debug
    ou pour reproduire un run passé.
    """
    from config import ARRIVAL_AIRPORTS, SELF_TRANSFER_HUBS, USE_HUB_DISCOVERY

    if SELF_TRANSFER_HUBS:
        print(f"🛰️  Hubs forcés par config : {list(SELF_TRANSFER_HUBS)}")
        return list(SELF_TRANSFER_HUBS)
    if not USE_HUB_DISCOVERY:
        print("ℹ️  USE_HUB_DISCOVERY=False et SELF_TRANSFER_HUBS vide "
              "→ self-transfer sauté")
        return []
    from scrapers.hub_discovery import discover_hubs
    return discover_hubs(list(ARRIVAL_AIRPORTS))
```

Dans `main()`, remplacer :

```python
    self_transfer_results = run_self_transfer_builder(google_results)
```

par :

```python
    self_transfer_results = run_self_transfer_builder(google_results, hubs=resolve_hubs())
```

Dans `main_self_transfer_only()`, remplacer :

```python
    self_transfer_results = run_self_transfer_builder(google_results)
```

par :

```python
    self_transfer_results = run_self_transfer_builder(google_results, hubs=resolve_hubs())
```

- [ ] **Step 6: Lancer toute la suite**

Run: `uv run pytest -v`
Expected: PASS — l'ensemble des tests, anciens et nouveaux. Les 3 fichiers de tests préexistants (`test_calendar_cache.py`, `test_calendar_filter.py`, `test_calendar_parser.py`) doivent rester verts.

- [ ] **Step 7: Vérifier le câblage sans scraper**

Run:

```bash
uv run python -c "
import main
hubs = main.resolve_hubs()
print('hubs résolus :', hubs)
from models import load_flights_from_csv
from scrapers.self_transfer_builder import collect_leg_queries, _target_combos
google = load_flights_from_csv('data/google_flights.csv')
combos = _target_combos(google) if google else []
print(f'{len(combos)} combos, {len(collect_leg_queries(combos, hubs))} requêtes uniques')
"
```

Expected: les hubs découverts (MAD, BCN parmi eux) et un nombre de requêtes uniques nettement inférieur à `len(combos) × len(hubs) × 6`.

- [ ] **Step 8: Commit**

```bash
git add scrapers/self_transfer_builder.py main.py tests/test_self_transfer_passes.py
git commit -m "feat(self-transfer): passe combine pure + orchestration sur les hubs découverts"
```

- [ ] **Step 9: Validation end-to-end**

⚠️ `config.py` porte encore `START_DATE = date(2026, 8, 17)` / `END_DATE = date(2026, 9, 20)`, **dans le passé**. Les corriger sur une fenêtre future avant ce test, sinon il ne remontera rien.

Run: `uv run python main.py --self-transfer-only`

Expected, conformément au critère d'acceptation du spec :
- `data/hub_discovery.json` contient MAD **et** BCN ;
- aucun code d'aéroport de hub ne figure dans `config.py` (`SELF_TRANSFER_HUBS` vaut `None`) ;
- au moins une offre `source=self_transfer_built` dans `data/final_ranking.csv` ;
- Phase 3 termine en moins de 20 min sur cache froid.

Vérifier :

```bash
uv run python -c "
import csv
lignes = list(csv.DictReader(open('data/final_ranking.csv')))
st = [l for l in lignes if l['source'] == 'self_transfer_built']
print(f'{len(st)}/{len(lignes)} offres self-transfer')
for l in st[:5]:
    print(f\"  {l['from_airport']}->{l['to_airport']} {l['escale']} \"
          f\"{l['compagnies']} {l['prix_total']} €\")
"
```

- [ ] **Step 10: Commit final**

```bash
git add -A
git commit -m "feat(hubs): Phase 0 opérationnelle - hubs calculés, plus déclarés"
```

---

## Self-Review

**Couverture du spec** — chaque exigence est rattachée à une tâche :

| Exigence du spec | Tâche |
|---|---|
| Signal A : réseau via Wikidata + Wikipédia | 3, 4 |
| Signal B : escales du DOM, chaîne de persistance complète | 1, 2, 6 |
| `redirects=1` obligatoire | 4 (test dédié) |
| `User-Agent` obligatoire | 4 (constante `WIKI_UA`) |
| Marqueur `<b>Seasonal:</b>` | 3 (test dédié) |
| Pas de parsing `begins`/`ends` | — décision du spec, aucune tâche : rien à implémenter |
| Filtre C : leg-1 bon marché | 7 |
| Filtre dur puis tri lexicographique, pas de somme pondérée | 6 |
| Cap `MAX_DISCOVERED_HUBS` | 6 |
| Cache `hub_discovery.json`, TTL 30 j, pattern prefilter | 8 |
| `SELF_TRANSFER_HUBS` devient un override | 8 (config), 11 (`resolve_hubs`) |
| Patch escales additif et isolé | 2 |
| Rétrocompatibilité du cache round-trip | 2 (test dédié) |
| `extract_layover_codes` dans `utils.py` pour éviter le cycle d'import | 1 |
| Builder en collect / fetch / combine | 9 (collect), 10 (fetch), 11 (combine + remplacement) |
| `build_offer_from_legs` / `try_combinations` intacts | 11 (consommés, non modifiés) |
| Modes `--discover-hubs` / `--force-hubs` | 8 |
| Jamais de dégradation silencieuse | 4 (compte des non-résolues), 8 (messages par signal perdu), 11 (message si 0 offre) |
| Tests 1 à 7 de la section Tests du spec | 3, 1, 5, 6, 9, 10, 2+8 |
| Critère d'acceptation | 11 step 9 |

**Écart assumé avec le spec :** le spec listait un tracker Rich live pour le builder, calqué sur `ScraperTracker`. Le plan ne le prévoit pas : la passe fetch est un `asyncio.gather` sur un ensemble de clés sans structure de progression par route, et les deux trackers existants sont couplés à leur domaine. Un compteur simple (`trouvés/total` après fetch) suffit et évite ~80 lignes d'UI non testée. À reprendre si le besoin se confirme à l'usage.

**Scan des placeholders :** aucun « TBD », « TODO », « gérer les erreurs », « similaire à la tâche N ». Chaque étape de code porte son code. Les deux seules valeurs non dérivées d'une mesure — `HUB_MAX_LEG1_PRICE = 150` et `MAX_DISCOVERED_HUBS = 6` — sont signalées comme tunables et traversées par des tests paramétrés.

**Cohérence des types :** `DirectRoute(carrier, gateway, seasonal)` est produit en Task 3 et consommé sous ce nom en 4, 5, 6. `HubCandidate(gateway, gap_carriers, observed_layovers, best_leg1_price, best_leg1_from)` défini en 6, consommé en 8 (`render_candidates_table`, `discover_hubs_async`). `leg1_prices: dict[str, tuple[float, str]]` produit en 7, consommé en 6 — signature identique des deux côtés. Les clés de legs sont `tuple[date, str, str]` en 9, 10 et 11. `search(date_dep, from_ap, to_ap, max_results)` est la signature de `search_one_way` existante, respectée par les transports injectés en 7 et 10.
