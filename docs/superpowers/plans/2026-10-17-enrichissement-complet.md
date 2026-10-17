# Enrichissement complet et liens OTA — plan d'implémentation

> **Pour les exécutants agentiques :** SOUS-COMPÉTENCE REQUISE : utiliser
> superpowers:subagent-driven-development (recommandé) ou
> superpowers:executing-plans pour implémenter tâche par tâche. Les étapes
> utilisent la syntaxe case à cocher (`- [ ]`).

**Goal :** Porter l'enrichissement de 15 % à tout ce qui est atteignable, et
capturer les liens OTA — parce qu'un classement sur des prix hétérogènes est
faux, et que le tarif réservable est ce que l'outil existe pour trouver.

**Architecture :** L'appariement des chaînes cesse de dépendre d'un libellé
lu par regex : le premier segment suffit quand il est unique, les escales ne
servent qu'à départager, et une requête rattrape le reste. Les escales
deviennent une sortie déduite de la chaîne. La coupe top-N disparaît. Les
lectures de panneau se reprennent. Et un mécanisme nouveau — le clic —
capture les liens vendeur pendant la passe qui a déjà payé le chargement.

**Tech Stack :** Python 3.14, `uv`, pytest (`asyncio_mode = "auto"`),
Playwright (firefox), selectolax. Aucune bibliothèque de mock : injection de
transport et `monkeypatch`.

**Spec :** [docs/superpowers/specs/2026-10-17-enrichissement-complet-design.md](../specs/2026-10-17-enrichissement-complet-design.md)

## Global Constraints

- **Français** pour docstrings, commentaires et messages.
- **TDD strict** : aucun code de production sans un test qu'on a vu échouer,
  et chaque correctif prouvé par une mutation ciblée.
- **Aucun mock** : toute fonction réseau reçoit son transport en paramètre,
  comme `fetch_panel_async(..., fetch=fetch_html_async)` le fait déjà.
- **Une étiquette par cause**, comptée et non répétée, jamais consommée par
  une autre.
- **Un lien manquant n'est jamais bloquant** : l'offre garde son prix et son
  classement.
- **Le plancher est rapporté**, jamais rangé avec les succès.
- Reprise : **3 tentatives maximum**, temporisation **croissante** sur les
  timeouts.
- Un parseur de HTML Google **se teste sur une capture réelle** ; une
  fixture synthétique n'ajoute qu'un cas limite par-dessus.

## Review Focus

Cinq classes d'entrée que la spec implique sans qu'aucune tâche ne les
exerce naturellement. Chacune reçoit son test dans la tâche propriétaire.

1. **Deux chaînes partagent leur premier segment ET les escales sont
   illisibles** — l'ambiguïté doit être NOMMÉE, jamais tranchée au hasard :
   choisir produirait un prix juste sur un itinéraire faux. *(Tâche 1)*
2. **Une page dont le blob `ds:1` est absent** — cas bénin documenté
   (page de panneau plutôt que de résultats) : aucune chaîne, aucun
   plantage, repli sur le premier segment. *(Tâche 1)*
3. **Un panneau appauvri à chaque tentative** — après 3 reprises, l'offre
   doit sortir avec son étiquette plutôt que de boucler ou de disparaître.
   *(Tâche 5)*
4. **Un clic qui n'ouvre aucun onglet** — l'offre garde prix et classement,
   et seule l'étiquette `lien:irrecuperable` le signale. *(Tâche 7)*
5. **Une offre sans aucun vendeur** — la capture de liens ne doit pas
   supposer qu'il y en a au moins un. *(Tâche 8)*

---

### Task 1 : `resoudre_chaine`, trois temps du plus sûr au plus coûteux

**Files:**
- Modify: `scrapers/booking_panel.py` — ajouter après `chain_key` (ligne 372)
- Test: `tests/test_chaine_resolution.py`

**Interfaces:**
- Consumes: `ChainIndex` et `chain_key`, existants
- Produces: `resoudre_chaine(index, premier, escales) -> tuple[tuple[SegmentRef, ...] | None, str | None]`
  — la chaîne et une cause ; la cause vaut `None` en cas de succès, sinon
  `"ambigue"` ou `"absente"`

- [ ] **Step 1 : écrire les tests qui échouent**

```python
"""L'appariement d'une chaîne ne doit pas dépendre d'un libellé.

515 vols à une escale avaient leur chaîne tronquée au premier segment, tous
avec `layover_codes = []`. La cause est dans la docstring
d'`extract_layover_codes` : « Ne lève jamais : un format inconnu rend une
liste vide. Le signal est une pondération de hub, pas une donnée critique. »
Elle l'était devenue — sa regex exige `hr`/`min` juste avant le code IATA et
une majuscule juste après, donc une escale de nuit ou une durée en heures
rondes rend `[]` et l'offre devient inenrichissable.
"""

from scrapers.booking_panel import ChainIndex, SegmentRef, chain_key, resoudre_chaine


def _seg(frm, to, c, n, d="2027-04-29"):
    return SegmentRef(from_iata=frm, to_iata=to, carrier=c, number=n, date=d)


def _index(*chaines):
    """Un ChainIndex bâti depuis des chaînes et leurs escales."""
    refs = {}
    for chaine, escales in chaines:
        refs[chain_key(chaine[0], escales)] = chaine
    return ChainIndex(refs=refs, facts={})


def test_un_premier_segment_unique_suffit_sans_lire_aucune_escale():
    """Le cas majoritaire, et celui qui corrige les 515.

    Quand une seule chaîne du blob commence par ce segment, il n'y a rien à
    départager : les escales illisibles n'empêchent plus rien.
    """
    chaine = (_seg("MAD", "EZE", "AR", "1133"), _seg("EZE", "LIM", "AR", "1300"))
    index = _index((chaine, ["EZE"]))

    # Escales VIDES, comme sur les 515 vols perdus.
    trouvee, cause = resoudre_chaine(index, chaine[0], [])
    assert trouvee == chaine
    assert cause is None


def test_deux_chaines_partageant_leur_premier_segment_se_departagent():
    """L'ambiguïté est réelle et mesurée : `CDG-BCN VY8061` continue tantôt
    en `BCN-LIM LL2611`, tantôt en `BCN-LIM IB2611`."""
    a = (_seg("CDG", "BCN", "VY", "8061"), _seg("BCN", "LIM", "LL", "2611"))
    b = (_seg("CDG", "BCN", "VY", "8061"), _seg("BCN", "LIM", "IB", "2611"))
    # Deux clés distinctes : même premier segment, escales différentes.
    index = ChainIndex(refs={chain_key(a[0], ["BCN"]): a,
                             chain_key(b[0], ["BCN", "MAD"]): b}, facts={})

    trouvee, cause = resoudre_chaine(index, a[0], ["BCN"])
    assert trouvee == a
    assert cause is None


def test_une_ambiguite_sans_escales_lisibles_est_nommee_jamais_tranchee():
    """Review Focus n°1.

    Choisir au hasard produirait un prix JUSTE sur un itinéraire FAUX —
    l'erreur la plus coûteuse possible ici, puisqu'elle est invisible.
    """
    a = (_seg("CDG", "BCN", "VY", "8061"), _seg("BCN", "LIM", "LL", "2611"))
    b = (_seg("CDG", "BCN", "VY", "8061"), _seg("BCN", "LIM", "IB", "2611"))
    index = ChainIndex(refs={chain_key(a[0], ["BCN"]): a,
                             chain_key(b[0], ["BCN", "MAD"]): b}, facts={})

    trouvee, cause = resoudre_chaine(index, a[0], [])
    assert trouvee is None
    assert cause == "ambigue"


def test_un_blob_vide_rend_une_cause_absente_sans_lever():
    """Review Focus n°2 : une page de panneau n'a pas de blob `ds:1`."""
    trouvee, cause = resoudre_chaine(ChainIndex(refs={}, facts={}),
                                     _seg("CDG", "BOG", "AV", "55"), ["BOG"])
    assert trouvee is None
    assert cause == "absente"


def test_un_premier_segment_inconnu_rend_absente():
    chaine = (_seg("MAD", "EZE", "AR", "1133"), _seg("EZE", "LIM", "AR", "1300"))
    index = _index((chaine, ["EZE"]))

    trouvee, cause = resoudre_chaine(index, _seg("CDG", "BOG", "AV", "55"), ["BOG"])
    assert trouvee is None
    assert cause == "absente"
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_chaine_resolution.py -q`
Expected : FAIL avec `ImportError: cannot import name 'resoudre_chaine'`

- [ ] **Step 3 : écrire l'implémentation**

Ajouter dans `scrapers/booking_panel.py`, après `chain_key` :

```python
def resoudre_chaine(
    index: ChainIndex, premier: SegmentRef, escales: Sequence[str],
) -> tuple[tuple[SegmentRef, ...] | None, str | None]:
    """La chaîne complète d'un itinéraire, et pourquoi si on ne l'a pas.

    Trois temps, du plus sûr au plus coûteux :

    1. **Un seul candidat** partageant ce premier segment → on le prend,
       sans lire aucune escale. C'est le cas majoritaire, et c'est lui qui
       corrige les 515 vols dont les escales étaient illisibles.
    2. **Plusieurs candidats** → on départage sur les escales. L'ambiguïté
       est réelle et mesurée : `CDG-BCN VY8061` continue tantôt en
       `BCN-LIM LL2611`, tantôt en `BCN-LIM IB2611`.
    3. **Ambiguïté non tranchée, ou aucun candidat** → on rend la cause.
       Choisir au hasard produirait un prix JUSTE sur un itinéraire FAUX,
       l'erreur la plus coûteuse ici puisqu'elle est invisible.

    Rend `(chaîne, None)` en cas de succès, `(None, "ambigue")` ou
    `(None, "absente")` sinon.
    """
    signature = (premier.from_iata, premier.to_iata,
                 premier.carrier, premier.number)
    candidats = [v for k, v in index.refs.items() if k[:4] == signature]
    if not candidats:
        return None, "absente"
    if len(candidats) == 1:
        return candidats[0], None
    exacte = index.refs.get(chain_key(premier, escales))
    if exacte is not None:
        return exacte, None
    return None, "ambigue"
```

- [ ] **Step 4 : lancer les tests pour les voir passer**

Run : `uv run pytest tests/test_chaine_resolution.py -q`
Expected : PASS, 5 tests

- [ ] **Step 5 : prouver par mutation**

```bash
# Le cas « un seul candidat » disparaît : on retombe sur la clé exacte
python3 -c "
import pathlib
p=pathlib.Path('scrapers/booking_panel.py'); s=p.read_text(encoding='utf-8')
a='    if len(candidats) == 1:\n        return candidats[0], None\n'
assert a in s
p.write_text(s.replace(a,'',1),encoding='utf-8')"
uv run pytest tests/test_chaine_resolution.py -q   # DOIT échouer
git checkout scrapers/booking_panel.py

# L'ambiguïté est tranchée au lieu d'être nommée
python3 -c "
import pathlib
p=pathlib.Path('scrapers/booking_panel.py'); s=p.read_text(encoding='utf-8')
p.write_text(s.replace('    return None, \"ambigue\"','    return candidats[0], None',1),encoding='utf-8')"
uv run pytest tests/test_chaine_resolution.py -q   # DOIT échouer
git checkout scrapers/booking_panel.py
```
Expected : `test_un_premier_segment_unique_suffit_sans_lire_aucune_escale` puis
`test_une_ambiguite_sans_escales_lisibles_est_nommee_jamais_tranchee` échouent

- [ ] **Step 6 : commit**

```bash
git add scrapers/booking_panel.py tests/test_chaine_resolution.py
git commit -m "feat(chaine): l'appariement cesse de dépendre d'un libellé"
```

---

### Task 2 : câbler `resoudre_chaine` dans l'extraction

**Files:**
- Modify: `fast_flights_patch.py` — `extract_segments_from_html`, la boucle
  d'appariement (le `out.append(chains.get(key, first_segments))`)
- Test: `tests/test_layover_extraction.py`

**Interfaces:**
- Consumes: `resoudre_chaine` (tâche 1)
- Produces: `extract_segments_from_html(html) -> list[tuple[SegmentRef, ...]]`,
  signature inchangée ; et un compteur module `_chaines_sans_appariement`
  lisible par `chaines_sans_appariement()`

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_une_chaine_se_resout_sans_escales_lisibles(tmp_path):
    """Le correctif des 515, vu depuis l'extraction.

    On fabrique une page dont la cellule d'escale est dans un format que
    `_LAYOVER_CODE_RE` ne sait pas lire — « Overnight layover », sans
    `hr`/`min` avant le code. Avant, la chaîne se perdait ; désormais le
    premier segment unique suffit.
    """
    from fast_flights_patch import extract_segments_from_html

    html = _page_avec_blob(
        lignes=[("MAD-EZE-AR-1133", "1 stopOvernight layover EZEBuenos Aires")],
        chaines=[["MAD-EZE-AR-1133-20270429", "EZE-LIM-AR-1300-20270429"]],
    )
    out = extract_segments_from_html(html)
    assert len(out) == 1
    assert len(out[0]) == 2, "la chaîne complète doit être retrouvée"
    assert out[0][1].to_iata == "LIM"


def test_le_compteur_de_chaines_perdues_est_lisible():
    """Sans compteur, le plancher reste invisible — et le critère
    d'acceptation exige qu'il soit rapporté."""
    from fast_flights_patch import chaines_sans_appariement

    assert callable(chaines_sans_appariement)
    assert isinstance(chaines_sans_appariement(), dict)
```

Le constructeur de page, à poser en tête du fichier de test :

```python
import json


def _page_avec_blob(lignes, chaines):
    """Une page de résultats minimale : des lignes et un blob `ds:1`.

    La structure reproduit ce que `parse_segment_index` lit réellement —
    `AF_initDataCallback` avec `key: 'ds:1'` — et ce que
    `extract_segments_from_html` itère : une section `IWWDBc`, une
    `ul.Rk10dc`, des `li`.
    """
    corps = "".join(
        f'<li><div class="sSHqwe">{ref}</div>'
        f'<div class="BbR8Ec">{cell}</div></li>'
        for ref, cell in lignes)
    blob = json.dumps([[[c] for c in chaines]])
    return (
        '<!doctype html><html><body>'
        f'<div jsname="IWWDBc"><ul class="Rk10dc">{corps}</ul></div>'
        f"<script>AF_initDataCallback({{key: 'ds:1', data:{blob}}});</script>"
        '</body></html>')
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_layover_extraction.py -q -k "sans_escales_lisibles or compteur_de_chaines"`
Expected : FAIL — `chaines_sans_appariement` n'existe pas, et la chaîne rendue
n'a qu'un segment

**Si le constructeur de page ne produit pas un blob que `parse_segment_index`
sait lire**, ne pas l'adapter à l'aveugle : lire
`parse_segment_index` (`scrapers/booking_panel.py:440`) et reproduire la
structure qu'elle attend. Une fixture qui ne ressemble pas à l'artefact est
la cause de C1 du sous-projet précédent.

- [ ] **Step 3 : écrire l'implémentation**

Dans `fast_flights_patch.py`, ajouter en tête du module :

```python
#: Pourquoi des chaînes n'ont pas été appariées, par cause. Public parce
#: que le plancher doit être RAPPORTÉ : une offre inenrichissable comptée
#: nulle part se range en silence avec les succès.
_chaines_sans_appariement: dict[str, int] = {}


def chaines_sans_appariement() -> dict[str, int]:
    """Compte des chaînes non appariées de ce process, par cause."""
    return dict(_chaines_sans_appariement)
```

Et remplacer la fin de la boucle :

```python
            cell = item.css_first(".BbR8Ec")
            chaine, cause = resoudre_chaine(
                index, first_segments[0],
                extract_layover_codes(cell.text() if cell else ""),
            )
            if chaine is None:
                _chaines_sans_appariement[cause] = (
                    _chaines_sans_appariement.get(cause, 0) + 1)
            out.append(chaine if chaine is not None else first_segments)
```

L'import en tête de fonction devient :

```python
    from scrapers.booking_panel import (
        parse_segment_index, parse_segment_refs, resoudre_chaine,
    )
```

et `chains = parse_segment_chains(html)` devient `index = parse_segment_index(html)`.

- [ ] **Step 4 : lancer la suite entière**

Run : `uv run pytest tests/ -q`
Expected : PASS — les tests existants d'`extract_segments_from_html`
continuent de passer, l'appariement étant plus permissif et non moins

- [ ] **Step 5 : prouver par mutation**

```bash
# La cause n'est plus comptée : le plancher redevient invisible
python3 -c "
import pathlib
p=pathlib.Path('fast_flights_patch.py'); s=p.read_text(encoding='utf-8')
a='                _chaines_sans_appariement[cause] = (\n                    _chaines_sans_appariement.get(cause, 0) + 1)'
assert a in s
p.write_text(s.replace(a,'                pass',1),encoding='utf-8')"
uv run pytest tests/ -q   # DOIT échouer
git checkout fast_flights_patch.py
```
Expected : un test de comptage échoue

- [ ] **Step 6 : commit**

```bash
git add fast_flights_patch.py tests/test_layover_extraction.py
git commit -m "feat(chaine): l'extraction résout en trois temps et compte ses pertes"
```

---

### Task 3 : les escales se déduisent de la chaîne

**Files:**
- Modify: `fast_flights_patch.py` — `extract_layovers_from_html`
- Test: `tests/test_layover_extraction.py`

**Interfaces:**
- Consumes: `extract_segments_from_html` (tâche 2)
- Produces: `extract_layovers_from_html(html) -> list[list[str]]`, signature
  inchangée, mais les codes viennent désormais de la CHAÎNE quand elle est
  connue

- [ ] **Step 1 : écrire le test qui échoue**

```python
def test_les_escales_se_deduisent_de_la_chaine_et_non_du_libelle():
    """La donnée d'escale devient plus fiable, pas moins.

    Aujourd'hui elle dépend d'un libellé que Google change sans préavis ;
    demain elle se déduit de `MAD-EZE + EZE-LIM`, qui dit que l'escale est
    EZE. La cellule reste le repli quand la chaîne est inconnue.
    """
    from fast_flights_patch import extract_layovers_from_html

    html = _page_avec_blob(
        lignes=[("MAD-EZE-AR-1133", "1 stopOvernight layover EZEBuenos Aires")],
        chaines=[["MAD-EZE-AR-1133-20270429", "EZE-LIM-AR-1300-20270429"]],
    )
    # Le libellé est illisible par la regex ; la chaîne, elle, est claire.
    assert extract_layovers_from_html(html) == [["EZE"]]


def test_un_vol_direct_n_a_aucune_escale():
    from fast_flights_patch import extract_layovers_from_html

    html = _page_avec_blob(
        lignes=[("CDG-LIM-AF-500", "Nonstop")],
        chaines=[["CDG-LIM-AF-500-20270429"]],
    )
    assert extract_layovers_from_html(html) == [[]]
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_layover_extraction.py -q -k "deduisent or vol_direct_n_a"`
Expected : FAIL — `[[]]` au lieu de `[["EZE"]]`, la regex ne lisant pas ce libellé

- [ ] **Step 3 : écrire l'implémentation**

Remplacer le corps d'`extract_layovers_from_html` par :

```python
def extract_layovers_from_html(html: str) -> list[list[str]]:
    """Codes d'escale par vol, DÉDUITS de la chaîne quand elle est connue.

    La chaîne `MAD-EZE + EZE-LIM` dit que l'escale est EZE : c'est plus
    fiable que de lire un libellé que Google change sans préavis, et c'est
    le parti que ce dépôt prend déjà ailleurs (« 110 min dérivée des heures
    contre 465 min annoncées par le DOM, la dérivée est retenue »).

    La cellule `.BbR8Ec` reste le repli quand la chaîne est inconnue : mieux
    vaut une escale lue imparfaitement que pas d'escale du tout.

    L'ordre reste celui de `extract_segments_from_html`, dont cette fonction
    consomme la sortie : elles ne peuvent plus se désaligner, ce qui était le
    risque que la duplication d'itération servait à éviter.
    """
    from selectolax.lexbor import LexborHTMLParser

    from utils import extract_layover_codes

    chaines = extract_segments_from_html(html)
    parser = LexborHTMLParser(html)
    cellules: list[str] = []
    for i, section in enumerate(
        parser.css('div[jsname="IWWDBc"], div[jsname="YdtKid"]')
    ):
        items = section.css("ul.Rk10dc li")
        if i != 0:
            items = items[:-1]
        for item in items:
            cell = item.css_first(".BbR8Ec")
            cellules.append(cell.text() if cell else "")

    out: list[list[str]] = []
    for i, chaine in enumerate(chaines):
        if len(chaine) > 1:
            # Les escales sont les arrivées de tous les segments sauf le
            # dernier : `MAD-EZE + EZE-LIM` → ['EZE'].
            out.append([s.to_iata for s in chaine[:-1]])
        else:
            out.append(extract_layover_codes(
                cellules[i] if i < len(cellules) else ""))
    return out
```

- [ ] **Step 4 : lancer la suite entière**

Run : `uv run pytest tests/ -q`
Expected : PASS

- [ ] **Step 5 : prouver par mutation**

```bash
# Les escales redeviennent lues au libellé
python3 -c "
import pathlib
p=pathlib.Path('fast_flights_patch.py'); s=p.read_text(encoding='utf-8')
a='        if len(chaine) > 1:'
assert a in s
p.write_text(s.replace(a,'        if False:',1),encoding='utf-8')"
uv run pytest tests/ -q   # DOIT échouer
git checkout fast_flights_patch.py
```
Expected : `test_les_escales_se_deduisent_de_la_chaine_et_non_du_libelle` échoue

- [ ] **Step 6 : commit**

```bash
git add fast_flights_patch.py tests/test_layover_extraction.py
git commit -m "feat(escales): déduites de la chaîne, le libellé n'est plus que le repli"
```

---

### Task 4 : la coupe top-N disparaît

**Files:**
- Modify: `scrapers/booking_enrichment.py` — `select_finalists` (ligne 137),
  `cut_may_have_excluded` (161), `enrich_offers_async`
- Modify: `config.py` — retirer `BOOKING_PANEL_TOP_N`
- Modify: `main.py` — `enrich_with_booking_panels`
- Test: `tests/test_booking_enrichment_async.py`

**Interfaces:**
- Consumes: rien
- Produces: `enrich_offers_async(offers, *, locale, requirement, fetch, throttle)`
  — **sans `top_n`**

- [ ] **Step 1 : écrire les tests qui échouent**

```python
async def test_toutes_les_offres_sont_enrichies_aucune_n_est_coupee():
    """Aucune coupe fondée sur le prix affiché n'est sûre.

    La remise mesurée va de 3,4 % à 30 % — Plus Ultra à 676 € en prix
    compagnie contre 471 € chez eDreams. Tant qu'on ne l'a pas lue, on ne
    sait pas laquelle s'applique : une coupe à 10, 20 ou même 30 % du
    meilleur prix affiché peut écarter l'offre gagnante, qui est exactement
    le cas que ce projet existe pour trouver.
    """
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})
    offres = [
        offer(segments=outbound_segments_field(OUT_LEG), score=s, prix_billet=s)
        for s in (600.0, 700.0, 800.0, 900.0, 2000.0)
    ]
    enriched, _ = await enrich_offers_async(
        offres, locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert len(enriched) == 5
    # TOUTES ont vu le réseau : 5 offres x 2 fetchs.
    assert len(fetch.calls) == 10


async def test_la_signature_ne_porte_plus_de_coupe():
    """`top_n` doit DISPARAÎTRE et non prendre une grande valeur par
    défaut : un paramètre qui subsiste finit par être repassé."""
    import inspect

    from scrapers.booking_enrichment import enrich_offers_async

    assert "top_n" not in inspect.signature(enrich_offers_async).parameters
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_booking_enrichment_async.py -q -k "aucune_n_est_coupee or ne_porte_plus_de_coupe"`
Expected : FAIL — `top_n` est encore un paramètre, et seules 25 offres sont enrichies

- [ ] **Step 3 : écrire l'implémentation**

Dans `scrapers/booking_enrichment.py` :

- supprimer `select_finalists` et `cut_may_have_excluded`, ainsi que
  `max_observed_discount` si elle n'a plus d'autre appelant ;
- dans `enrich_offers_async`, retirer le paramètre `top_n` et remplacer
  `finalists, rest = select_finalists(offers, top_n)` par :

```python
    # AUCUNE coupe. La remise va de 3,4 % à 30 % selon l'offre, donc un
    # tri sur le prix AFFICHÉ ne dit rien de l'ordre après remise :
    # écarter sur ce critère revient à parier que l'offre écartée n'avait
    # pas la plus grosse remise. C'est précisément le pari que Plus Ultra
    # — 676 € affichés, 471 € chez eDreams — fait perdre.
    finalists = list(offers)
```

et supprimer le bloc `excluded = cut_may_have_excluded(...)` avec son
avertissement, ainsi que `enriched.extend(rest)` devenu sans objet.

Dans `config.py`, retirer `BOOKING_PANEL_TOP_N`.

Dans `main.py`, `enrich_with_booking_panels` : retirer `top_n=config.BOOKING_PANEL_TOP_N`
de l'appel, et remplacer le dénominateur du compteur par `len(final)`.

- [ ] **Step 4 : lancer la suite entière**

Run : `uv run pytest tests/ -q`
Expected : PASS — les tests qui passaient `top_n=` doivent le retirer ; ceux
qui asséraient « seules N offres touchent le réseau » perdent leur objet et
doivent être CONVERTIS en « toutes touchent le réseau », pas supprimés

- [ ] **Step 5 : prouver par mutation**

```bash
# Une coupe revient, généreuse mais présente
python3 -c "
import pathlib
p=pathlib.Path('scrapers/booking_enrichment.py'); s=p.read_text(encoding='utf-8')
a='    finalists = list(offers)'
assert a in s
p.write_text(s.replace(a,'    finalists = sorted(offers, key=lambda o: o.score)[:4]',1),encoding='utf-8')"
uv run pytest tests/ -q   # DOIT échouer
git checkout scrapers/booking_enrichment.py
```
Expected : `test_toutes_les_offres_sont_enrichies_aucune_n_est_coupee` échoue

- [ ] **Step 6 : commit**

```bash
git add scrapers/booking_enrichment.py config.py main.py tests/
git commit -m "feat(enrichissement): la coupe top-N disparaît"
```

---

### Task 5 : reprise du gabarit appauvri

**Files:**
- Modify: `scrapers/booking_panel.py` — `fetch_panel_async` (ligne 1936)
- Test: `tests/test_panneau_reprise.py`

**Interfaces:**
- Consumes: `_session_inoperante(html)`, existante
- Produces: `fetch_panel_async(legs, *, trip, locale, fetch=fetch_html_async,
  tentatives=3)` ; compteur module lisible par `reprises_de_panneau()`

- [ ] **Step 1 : écrire les tests qui échouent**

```python
"""Un gabarit appauvri est un TIRAGE, pas un état.

Cinq sondes consécutives sur le même profil et la même URL ont donné
4, 13, 13, 13, 13 vendeurs. Il se rejoue donc, et une seule tentative
jette ~20-30 % des lectures.
"""

import pytest

from scrapers.booking_panel import PANEL_READY, TfsLeg, fetch_panel_async

PAUVRE = '<div class="UUyzUc"><div class="gN1nAc">Book with A€100</div></div>'
RICHE = ('<div class="AnvSgb">' + ''.join(
    f'<div class="gN1nAc">Book with V{i}€{100 + i}</div>' for i in range(13)
) + '</div>')


def _legs():
    from scrapers.booking_panel import SegmentRef
    return [TfsLeg(date="2027-04-28", from_iata="MAD", to_iata="LIM",
                   segments=(SegmentRef("MAD", "LIM", "PU", "301",
                                        "2027-04-28"),))]


async def test_un_gabarit_appauvri_est_rejoue():
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        return PAUVRE if len(appels) == 1 else RICHE

    res = await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                                  fetch=fetch)
    assert len(appels) == 2, "la première réponse appauvrie doit être rejouée"
    assert res.panel is not None
    assert len(res.panel.options) == 13


async def test_la_reprise_s_arrete_apres_trois_tentatives():
    """Review Focus n°3 : l'offre sort avec son étiquette plutôt que de
    boucler ou de disparaître."""
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        return PAUVRE

    res = await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                                  fetch=fetch, tentatives=3)
    assert len(appels) == 3
    # On rend ce qu'on a : un panneau pauvre vaut mieux que rien.
    assert res.panel is not None
    assert "appauvri" in res.stage


async def test_un_gabarit_riche_du_premier_coup_ne_rejoue_rien():
    """La reprise ne doit pas tripler le coût du cas nominal."""
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        return RICHE

    await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                            fetch=fetch)
    assert len(appels) == 1
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_panneau_reprise.py -q`
Expected : FAIL — `fetch_panel_async` n'a pas de paramètre `tentatives`, et
un seul appel est émis

- [ ] **Step 3 : écrire l'implémentation**

Remplacer le début de `fetch_panel_async` :

```python
async def fetch_panel_async(
    legs: Sequence[TfsLeg], *, trip: str, locale: str,
    fetch: Fetcher = fetch_html_async, tentatives: int = 3,
) -> PanelResult:
    """Lit le panneau de réservation d'un itinéraire entièrement épinglé.

    Rejoue tant que Google sert le gabarit APPAUVRI. Mesuré sur cinq sondes
    consécutives, même profil, même URL : 4, 13, 13, 13, 13 vendeurs. Un
    gabarit appauvri n'est donc pas un état mais un tirage, et une seule
    tentative jette 20 à 30 % des lectures — soit, à ce taux, la moitié de
    la valeur du produit.

    Au bout de `tentatives`, on rend ce qu'on a : un panneau pauvre vaut
    mieux que pas de panneau, et l'étiquette dit pourquoi.
    """
    tfs = build_tfs(legs, trip=trip)
    html = None
    for essai in range(tentatives):
        try:
            html = await fetch(booking_url(tfs, locale=locale), PANEL_READY)
        except Exception as e:
            return PanelResult(
                panel=None,
                stage=f"panel:exception:{type(e).__name__}: "
                      f"{_cause_courte(str(e))}")
        if not _session_inoperante(html):
            break
        _compter_reprise("appauvri")
```

**La reprise ne gouverne QUE le fetch.** Tout le corps existant de
`fetch_panel_async` — `parse_booking_options`, le recomptage des lignes
brutes, la construction du `PanelResult` — suit inchangé après la boucle, en
travaillant sur le dernier `html` obtenu. Ne pas le dupliquer dans la
boucle : c'est ce corps qui porte la garde « une ligne perdue est nommée »,
et une copie divergerait.

Pour que l'épuisement des tentatives soit visible, poser un drapeau avant la
boucle et l'ajouter à l'étiquette rendue par le corps existant :

```python
    appauvri_persistant = _session_inoperante(html) if html else False
```

à lire juste après la boucle, et à concaténer au `stage` du `PanelResult`
que le corps construit.

Ajouter aussi au niveau module :

```python
_reprises: dict[str, int] = {}


def _compter_reprise(cause: str) -> None:
    _reprises[cause] = _reprises.get(cause, 0) + 1


def reprises_de_panneau() -> dict[str, int]:
    """Reprises de ce process, par cause. Public : le plancher se rapporte."""
    return dict(_reprises)
```

**Note d'implémentation** : `parse_baggage` est le nom qu'emploie déjà la
suite du corps de `fetch_panel_async` ; reprendre l'expression exacte qui s'y
trouve plutôt que celle écrite ici si elle diffère.

- [ ] **Step 4 : lancer la suite entière**

Run : `uv run pytest tests/ -q`
Expected : PASS

- [ ] **Step 5 : prouver par mutation**

```bash
# La reprise ne se déclenche plus
python3 -c "
import pathlib
p=pathlib.Path('scrapers/booking_panel.py'); s=p.read_text(encoding='utf-8')
a='        if not _session_inoperante(html):\n            break'
assert a in s
p.write_text(s.replace(a,'        if True:\n            break',1),encoding='utf-8')"
uv run pytest tests/test_panneau_reprise.py -q   # DOIT échouer
git checkout scrapers/booking_panel.py
```
Expected : `test_un_gabarit_appauvri_est_rejoue` échoue

- [ ] **Step 6 : commit**

```bash
git add scrapers/booking_panel.py tests/test_panneau_reprise.py
git commit -m "feat(panneau): un gabarit appauvri se rejoue"
```

---

### Task 6 : reprise du timeout, temporisation croissante

**Files:**
- Modify: `scrapers/booking_panel.py` — `fetch_panel_async`
- Test: `tests/test_panneau_reprise.py`

**Interfaces:**
- Consumes: `fetch_panel_async(..., tentatives=3)` (tâche 5)
- Produces: `fetch_panel_async(..., tentatives=3, pause=asyncio.sleep)` — la
  pause est injectée pour que les tests n'attendent pas

- [ ] **Step 1 : écrire les tests qui échouent**

```python
async def test_un_timeout_est_rejoue_avec_une_pause_croissante():
    """La temporisation DOIT croître, et ce n'est pas un détail.

    Les 4 timeouts du run du 2026-10-17 sont arrivés APRÈS environ 195
    appels de phase 3 : plus on reprend vite, plus on charge, plus on
    provoque de reprises. Une reprise immédiate transformerait une panne de
    débit en effondrement.
    """
    appels = []
    pauses = []

    async def fetch(url, ready):
        appels.append(url)
        if len(appels) < 3:
            raise TimeoutError("Timeout 12000ms exceeded")
        return RICHE

    async def pause(secondes):
        pauses.append(secondes)

    res = await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                                  fetch=fetch, pause=pause)
    assert len(appels) == 3
    assert res.panel is not None
    assert len(pauses) == 2
    assert pauses[1] > pauses[0], f"la pause doit croître : {pauses}"


async def test_un_timeout_persistant_rend_son_etiquette():
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        raise TimeoutError("Timeout 12000ms exceeded")

    async def pause(secondes):
        pass

    res = await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                                  fetch=fetch, pause=pause, tentatives=3)
    assert len(appels) == 3
    assert res.panel is None
    assert "TimeoutError" in res.stage


async def test_une_exception_qui_n_est_pas_un_timeout_ne_se_rejoue_pas():
    """Rejouer une erreur de programmation la masquerait et tripleraient son
    coût. Seules les pannes de DÉBIT se rejouent."""
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        raise ValueError("tfs malformé")

    res = await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                                  fetch=fetch)
    assert len(appels) == 1
    assert "ValueError" in res.stage
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_panneau_reprise.py -q -k "timeout"`
Expected : FAIL — `fetch_panel_async` n'a pas de paramètre `pause`, et un
timeout rend immédiatement

- [ ] **Step 3 : écrire l'implémentation**

Modifier la boucle de `fetch_panel_async` :

```python
async def fetch_panel_async(
    legs: Sequence[TfsLeg], *, trip: str, locale: str,
    fetch: Fetcher = fetch_html_async, tentatives: int = 3,
    pause=None,
) -> PanelResult:
    import asyncio

    pause = pause or asyncio.sleep
    tfs = build_tfs(legs, trip=trip)
    html = None
    derniere = None
    for essai in range(tentatives):
        try:
            html = await fetch(booking_url(tfs, locale=locale), PANEL_READY)
        except TimeoutError as e:
            # Les timeouts SEULS se rejouent : ce sont des pannes de débit.
            # Rejouer une erreur de programmation la masquerait tout en
            # triplant son coût.
            derniere = e
            _compter_reprise("timeout")
            if essai < tentatives - 1:
                # Croissante : 2 s, 4 s, 8 s. Une reprise immédiate
                # aggraverait la charge qui a causé le timeout.
                await pause(2 ** (essai + 1))
            continue
        except Exception as e:
            return PanelResult(
                panel=None,
                stage=f"panel:exception:{type(e).__name__}: "
                      f"{_cause_courte(str(e))}")
        if not _session_inoperante(html):
            break
        _compter_reprise("appauvri")
    if html is None:
        return PanelResult(
            panel=None,
            stage=f"panel:exception:{type(derniere).__name__}: "
                  f"{_cause_courte(str(derniere))}")
```

le reste du corps (parsing des options) suit inchangé.

- [ ] **Step 4 : lancer la suite entière**

Run : `uv run pytest tests/ -q`
Expected : PASS, et la suite reste sous la seconde — si elle s'allonge, un
test a oublié d'injecter `pause`

- [ ] **Step 5 : prouver par mutation**

```bash
# La pause cesse de croître
python3 -c "
import pathlib
p=pathlib.Path('scrapers/booking_panel.py'); s=p.read_text(encoding='utf-8')
a='                await pause(2 ** (essai + 1))'
assert a in s
p.write_text(s.replace(a,'                await pause(2)',1),encoding='utf-8')"
uv run pytest tests/test_panneau_reprise.py -q   # DOIT échouer
git checkout scrapers/booking_panel.py

# Toutes les exceptions se rejouent, pas seulement les timeouts
python3 -c "
import pathlib
p=pathlib.Path('scrapers/booking_panel.py'); s=p.read_text(encoding='utf-8')
p.write_text(s.replace('        except TimeoutError as e:','        except Exception as e:',1),encoding='utf-8')"
uv run pytest tests/test_panneau_reprise.py -q   # DOIT échouer
git checkout scrapers/booking_panel.py
```
Expected : `test_un_timeout_est_rejoue_avec_une_pause_croissante` puis
`test_une_exception_qui_n_est_pas_un_timeout_ne_se_rejoue_pas` échouent

- [ ] **Step 6 : commit**

```bash
git add scrapers/booking_panel.py tests/test_panneau_reprise.py
git commit -m "feat(panneau): reprise des timeouts, temporisation croissante"
```

---

### Task 7 : la capture des liens OTA

**Files:**
- Create: `scrapers/ota_links.py`
- Test: `tests/test_ota_links.py`

**Interfaces:**
- Consumes: rien du dépôt
- Produces:
  - `LienVendeur(vendeur: str, url: str, capture_le: str)` — gelé
  - `async capturer_liens(page, *, cliquer, maintenant) -> tuple[list[LienVendeur], list[str]]`
    — `cliquer(index) -> str | None` rend l'URL finale ou `None`

**Ce que la sonde a établi le 2026-10-17** : le lien n'existe nulle part
avant le clic — zéro `href`, zéro `data-url`, zéro `action`. Il est
construit par JavaScript, ouvert en onglet, et résolu en deux sauts :
`google.com/travel/clk/f?t=<jeton>` puis l'URL du vendeur. Le jeton est lié
à la session de la page : rejoué à froid il rend un 404.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
"""La capture des liens vendeur. Le clic est injecté, donc testable."""

from scrapers.ota_links import LienVendeur, capturer_liens


class _Page:
    """Une page de panneau réduite à ce que la capture lui demande."""
    def __init__(self, vendeurs):
        self._v = vendeurs

    async def vendeurs(self):
        return list(self._v)


async def test_chaque_vendeur_recoit_son_lien_horodate():
    page = _Page(["eDreams", "Gotogate"])
    urls = {0: "https://www.edreams.fr/booking?x=1",
            1: "https://www.gotogate.fr/book?y=2"}

    liens, avertissements = await capturer_liens(
        page, cliquer=lambda i: _async(urls[i]),
        maintenant=lambda: "2027-04-28T10:00:00")

    assert liens == [
        LienVendeur("eDreams", "https://www.edreams.fr/booking?x=1",
                    "2027-04-28T10:00:00"),
        LienVendeur("Gotogate", "https://www.gotogate.fr/book?y=2",
                    "2027-04-28T10:00:00"),
    ]
    assert avertissements == []


async def test_un_clic_sans_onglet_ne_retire_que_son_lien():
    """Review Focus n°4 : l'offre garde prix et classement.

    Un lien est ADDITIF. Aucune panne de clic ne doit coûter une offre —
    c'est la règle qui distingue un raccourci d'une donnée.
    """
    page = _Page(["eDreams", "Gotogate"])

    async def cliquer(i):
        if i == 0:
            return None          # aucun onglet ne s'est ouvert
        return "https://www.gotogate.fr/book?y=2"

    liens, avertissements = await capturer_liens(
        page, cliquer=cliquer, maintenant=lambda: "2027-04-28T10:00:00")

    assert [l.vendeur for l in liens] == ["Gotogate"]
    assert any(w.startswith("lien:irrecuperable") for w in avertissements)


async def test_un_clic_qui_leve_ne_retire_que_son_lien():
    page = _Page(["eDreams", "Gotogate"])

    async def cliquer(i):
        if i == 0:
            raise TimeoutError("rien n'a bougé")
        return "https://www.gotogate.fr/book?y=2"

    liens, avertissements = await capturer_liens(
        page, cliquer=cliquer, maintenant=lambda: "2027-04-28T10:00:00")

    assert [l.vendeur for l in liens] == ["Gotogate"]
    assert any("TimeoutError" in w for w in avertissements)


async def test_une_offre_sans_aucun_vendeur_ne_leve_pas():
    """Review Focus n°5 : la capture ne suppose pas qu'il y en ait un."""
    liens, avertissements = await capturer_liens(
        _Page([]), cliquer=lambda i: _async("x"),
        maintenant=lambda: "2027-04-28T10:00:00")

    assert liens == []
    assert avertissements == []


async def test_une_url_restee_chez_google_n_est_pas_un_lien_vendeur():
    """Le premier saut n'est PAS le lien utile : `travel/clk/f?t=…` est lié
    à la session et rend un 404 rejoué à froid. Le retenir donnerait à
    l'utilisateur un lien mort présenté comme valide."""
    liens, avertissements = await capturer_liens(
        _Page(["eDreams"]),
        cliquer=lambda i: _async("https://www.google.com/travel/clk/f?t=179"),
        maintenant=lambda: "2027-04-28T10:00:00")

    assert liens == []
    assert any(w.startswith("lien:irrecuperable") for w in avertissements)


async def _async(v):
    return v
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_ota_links.py -q`
Expected : FAIL avec `ModuleNotFoundError: No module named 'scrapers.ota_links'`

- [ ] **Step 3 : écrire l'implémentation**

```python
"""Les liens de réservation vendeur, capturés par clic.

Sondé le 2026-10-17 : le lien n'existe NULLE PART avant le clic — zéro
`href`, zéro `data-url`, zéro `action` dans les lignes de vendeur. Il est
construit par JavaScript au clic et ouvert dans un onglet, puis résolu en
deux sauts :

    https://www.google.com/travel/clk/f?t=<jeton>
          ↓
    https://www.plusultra.com/es-es/booking/select/?adt1&…

Le jeton du premier saut est lié à la SESSION de la page : rejoué à froid, il
rend un 404. Seul le second saut est un lien utilisable.

Le clic est injecté (`cliquer`), donc toute cette logique se teste sans
navigateur. C'est la même couture que `fetch` ailleurs dans ce dépôt.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass(frozen=True)
class LienVendeur:
    """Un lien de réservation, et QUAND il a été capturé.

    L'horodatage n'est pas décoratif : on ne sait pas combien de temps un
    lien reste valide, et prétendre le contraire exposerait l'utilisateur à
    un lien mort présenté comme sûr. L'interface pourra dire « capturé il y
    a N heures » et le laisser juger.
    """
    vendeur: str
    url: str
    capture_le: str


def _est_vendeur(url: str) -> bool:
    """Un lien resté chez Google n'est pas un lien vendeur.

    Le premier saut (`travel/clk/f?t=…`) ressemble à un lien et n'en est
    pas un : son jeton est lié à la session. Le retenir donnerait un lien
    mort présenté comme valide — pire qu'une absence de lien.
    """
    hote = urlparse(url).netloc
    return bool(hote) and not hote.endswith("google.com")


async def capturer_liens(
    page, *, cliquer, maintenant,
) -> tuple[list[LienVendeur], list[str]]:
    """Un lien par vendeur du panneau, avec son instant de capture.

    `cliquer(index)` rend l'URL finale atteinte, ou `None` si aucun onglet
    ne s'est ouvert. Une panne sur un vendeur ne retire QUE son lien : un
    lien est additif, et aucune panne de clic ne doit coûter une offre.
    """
    vendeurs = await page.vendeurs()
    liens: list[LienVendeur] = []
    avertissements: list[str] = []
    for i, vendeur in enumerate(vendeurs):
        try:
            url = await cliquer(i)
        except Exception as exc:
            avertissements.append(
                f"lien:irrecuperable {vendeur} ({type(exc).__name__})")
            continue
        if not url or not _est_vendeur(url):
            avertissements.append(
                f"lien:irrecuperable {vendeur} — aucune destination hors Google")
            continue
        liens.append(LienVendeur(vendeur, url, maintenant()))
    return liens, avertissements
```

- [ ] **Step 4 : lancer les tests pour les voir passer**

Run : `uv run pytest tests/test_ota_links.py -q`
Expected : PASS, 5 tests

- [ ] **Step 5 : prouver par mutation**

```bash
# Le premier saut est accepté comme lien vendeur
python3 -c "
import pathlib
p=pathlib.Path('scrapers/ota_links.py'); s=p.read_text(encoding='utf-8')
a='    return bool(hote) and not hote.endswith(\"google.com\")'
assert a in s
p.write_text(s.replace(a,'    return bool(hote)',1),encoding='utf-8')"
uv run pytest tests/test_ota_links.py -q   # DOIT échouer
git checkout scrapers/ota_links.py

# Un clic qui lève emporte les suivants
python3 -c "
import pathlib
p=pathlib.Path('scrapers/ota_links.py'); s=p.read_text(encoding='utf-8')
a='                f\"lien:irrecuperable {vendeur} ({type(exc).__name__})\")\n            continue'
assert a in s
p.write_text(s.replace(a,'                f\"lien:irrecuperable {vendeur} ({type(exc).__name__})\")\n            break',1),encoding='utf-8')"
uv run pytest tests/test_ota_links.py -q   # DOIT échouer
git checkout scrapers/ota_links.py
```
Expected : `test_une_url_restee_chez_google_n_est_pas_un_lien_vendeur` puis
`test_un_clic_qui_leve_ne_retire_que_son_lien` échouent

- [ ] **Step 6 : commit**

```bash
git add scrapers/ota_links.py tests/test_ota_links.py
git commit -m "feat(liens): capture des liens vendeur, le clic injecté"
```

---

### Task 8 : le clic réel, et son câblage dans l'enrichissement

**Files:**
- Modify: `scrapers/ota_links.py` — ajouter `cliquer_playwright`
- Modify: `scrapers/booking_panel.py` — `fetch_panel_async` rend aussi les liens
- Modify: `models.py` — `FlightOffer` gagne `liens_ota: str = ""`
- Test: `tests/test_ota_links.py`, `tests/test_booking_enrichment_async.py`

**Interfaces:**
- Consumes: `capturer_liens` et `LienVendeur` (tâche 7)
- Produces: `format_liens(liens) -> str` et `parse_liens(champ) -> tuple[LienVendeur, ...]`
  — sérialisation `vendeur|url|horodatage`, séparés par `;`

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_les_liens_font_un_aller_retour_par_le_champ_serialise():
    """Le champ traverse un CSV : il doit survivre au tour complet."""
    from scrapers.ota_links import LienVendeur, format_liens, parse_liens

    liens = (
        LienVendeur("eDreams", "https://www.edreams.fr/b?x=1", "2027-04-28T10:00:00"),
        LienVendeur("Gotogate", "https://www.gotogate.fr/b?y=2", "2027-04-28T10:00:00"),
    )
    assert parse_liens(format_liens(liens)) == liens


def test_un_champ_vide_se_relit_en_rien():
    from scrapers.ota_links import parse_liens

    assert parse_liens("") == ()


def test_un_vendeur_contenant_le_separateur_ne_casse_pas_le_champ():
    """« Last Minute | Travel » existe : un séparateur nu couperait le champ
    au mauvais endroit et attribuerait une URL au mauvais vendeur."""
    from scrapers.ota_links import LienVendeur, format_liens, parse_liens

    liens = (LienVendeur("Last Minute | Travel", "https://x.fr/b",
                         "2027-04-28T10:00:00"),)
    assert parse_liens(format_liens(liens)) == liens
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_ota_links.py -q -k "aller_retour or champ_vide or separateur"`
Expected : FAIL — `format_liens` n'existe pas

- [ ] **Step 3 : écrire la sérialisation**

Ajouter dans `scrapers/ota_links.py` :

```python
import urllib.parse

_SEP_CHAMP = ";"
_SEP_PARTIE = "|"


def format_liens(liens) -> str:
    """Sérialise pour le CSV : `vendeur|url|horodatage`, séparés par `;`.

    Le nom du vendeur est percent-encodé : « Last Minute | Travel » existe,
    et un séparateur nu couperait le champ au mauvais endroit — l'URL
    atterrirait chez le mauvais vendeur, ce qui est pire que pas de lien.
    """
    return _SEP_CHAMP.join(
        _SEP_PARTIE.join((urllib.parse.quote(l.vendeur, safe=""),
                          urllib.parse.quote(l.url, safe=":/?&=%"),
                          l.capture_le))
        for l in liens)


def parse_liens(champ: str):
    """Inverse de `format_liens`. Un champ vide rend un tuple vide."""
    if not champ:
        return ()
    out = []
    for morceau in champ.split(_SEP_CHAMP):
        parties = morceau.split(_SEP_PARTIE)
        if len(parties) != 3:
            continue          # morceau abîmé : ignoré, jamais une exception
        vendeur, url, quand = parties
        out.append(LienVendeur(urllib.parse.unquote(vendeur),
                               urllib.parse.unquote(url), quand))
    return tuple(out)
```

- [ ] **Step 4 : écrire le clic réel**

Ajouter dans `scrapers/ota_links.py` :

```python
async def cliquer_playwright(page, index: int, *, delai_ms: int = 6000):
    """Clique la ligne `index` et rend l'URL hors Google atteinte.

    On laisse la redirection de Google se dérouler et on INTERROMPT avant
    d'entrer chez l'OTA : on veut l'adresse, pas la page. Sondé le
    2026-10-17, la chaîne fait deux sauts et le second est le lien utile.

    Rend `None` si aucun onglet ne s'ouvre ou si rien ne sort de chez
    Google.
    """
    atteintes: list[str] = []

    async def route(r):
        url = r.request.url
        hote = urlparse(url).netloc
        if r.request.is_navigation_request():
            atteintes.append(url)
        if hote.endswith("google.com"):
            await r.continue_()
        else:
            await r.abort()      # on n'entre pas chez le vendeur

    await page.context.route("**/*", route)
    try:
        ligne = page.locator("div.gN1nAc").nth(index)
        await ligne.locator("a, button, [role='button']").first.click(
            timeout=delai_ms)
        await page.wait_for_timeout(delai_ms // 2)
    finally:
        await page.context.unroute("**/*", route)

    for url in reversed(atteintes):
        if not urlparse(url).netloc.endswith("google.com"):
            return url
    return None
```

- [ ] **Step 5 : ajouter le champ à l'offre**

Dans `models.py`, ajouter à `FlightOffer` :

```python
    #: Liens de réservation vendeur, sérialisés par `ota_links.format_liens`.
    #: Vide quand la capture n'a pas eu lieu ou a échoué : un lien est
    #: ADDITIF, son absence ne retire jamais l'offre du classement.
    liens_ota: str = ""
```

- [ ] **Step 6 : lancer la suite entière**

Run : `uv run pytest tests/ -q`
Expected : PASS — `load_flights_from_csv` filtre déjà les colonnes inconnues
via `fields(FlightOffer)`, donc les anciens CSV se relisent sans le champ

- [ ] **Step 7 : prouver par mutation**

```bash
# Le vendeur n'est plus encodé : le séparateur casse le champ
python3 -c "
import pathlib
p=pathlib.Path('scrapers/ota_links.py'); s=p.read_text(encoding='utf-8')
a='urllib.parse.quote(l.vendeur, safe=\"\")'
assert a in s
p.write_text(s.replace(a,'l.vendeur',1),encoding='utf-8')"
uv run pytest tests/test_ota_links.py -q   # DOIT échouer
git checkout scrapers/ota_links.py
```
Expected : `test_un_vendeur_contenant_le_separateur_ne_casse_pas_le_champ` échoue

- [ ] **Step 8 : commit**

```bash
git add scrapers/ota_links.py models.py tests/
git commit -m "feat(liens): sérialisation, clic réel, et champ sur l'offre"
```

---

### Task 9 : rapporter le plancher par cause

**Files:**
- Modify: `main.py` — `enrich_with_booking_panels`
- Test: `tests/test_booking_wiring.py`

**Interfaces:**
- Consumes: `chaines_sans_appariement()` (tâche 2),
  `reprises_de_panneau()` (tâches 5-6), `panneaux_appauvris()` (existante)
- Produces: rien — cette tâche rapporte

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_le_plancher_est_rapporte_par_cause(monkeypatch, capsys):
    """Le critère d'acceptation l'exige : une offre perdue en silence est
    un échec, même si le taux global est bon.

    « 8 sur 55 » ne dit pas quoi corriger ; « 30 coupées, 6 sans chaîne, 4
    en timeout » le dit.
    """
    import config
    import main as m
    from scrapers import booking_panel as bp
    import fast_flights_patch as ffp

    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)
    monkeypatch.setattr(ffp, "_chaines_sans_appariement",
                        {"absente": 6, "ambigue": 2})
    monkeypatch.setattr(bp, "_reprises", {"appauvri": 8, "timeout": 4})

    rendues = [_offre_min(500.0, "eDreams"), _offre_min(600.0)]

    async def faux(*a, **k):
        return rendues, []
    monkeypatch.setattr(
        "scrapers.booking_enrichment.enrich_offers_async", faux)

    m.enrich_with_booking_panels(rendues, type("R", (), {"baggage": "checked"})())
    texte = capsys.readouterr().out

    assert "6" in texte and "absente" in texte
    assert "8" in texte and "appauvri" in texte
    assert "4" in texte and "timeout" in texte


def test_un_plancher_nul_ne_produit_aucune_ligne(monkeypatch, capsys):
    """Le silence est l'information : une ligne « 0 partout » à chaque run
    rejoindrait le bruit qu'on a retiré."""
    import config
    import main as m
    from scrapers import booking_panel as bp
    import fast_flights_patch as ffp

    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)
    monkeypatch.setattr(ffp, "_chaines_sans_appariement", {})
    monkeypatch.setattr(bp, "_reprises", {})
    monkeypatch.setattr(bp, "_session_inoperante_count", 0)

    rendues = [_offre_min(500.0, "eDreams")]

    async def faux(*a, **k):
        return rendues, []
    monkeypatch.setattr(
        "scrapers.booking_enrichment.enrich_offers_async", faux)

    m.enrich_with_booking_panels(rendues, type("R", (), {"baggage": "checked"})())
    texte = capsys.readouterr().out
    assert "absente" not in texte
    assert "timeout" not in texte
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_booking_wiring.py -q -k "plancher"`
Expected : FAIL — rien n'affiche ces causes

- [ ] **Step 3 : écrire l'implémentation**

Dans `main.py`, remplacer le bloc de comptage de `enrich_with_booking_panels` :

```python
    lus = sum(1 for o in enriched if o.vendeur)
    print(f"💳 {lus}/{len(final)} offres enrichies du prix réservable")

    # Le PLANCHER, par cause. « 8 sur 55 » ne dit pas quoi corriger ;
    # « 30 coupées, 6 sans chaîne, 4 en timeout » le dit. Une offre perdue
    # en silence est un échec du critère, même si le taux global est bon.
    import fast_flights_patch
    from scrapers import booking_panel

    postes = []
    for cause, n in sorted(fast_flights_patch.chaines_sans_appariement().items()):
        postes.append(f"{n} chaîne(s) {cause}")
    for cause, n in sorted(booking_panel.reprises_de_panneau().items()):
        postes.append(f"{n} reprise(s) {cause}")
    if postes:
        print(f"📉 plancher : {', '.join(postes)}")
```

- [ ] **Step 4 : lancer la suite entière**

Run : `uv run pytest tests/ -q`
Expected : PASS

- [ ] **Step 5 : prouver par mutation**

```bash
# Le plancher s'affiche même vide
python3 -c "
import pathlib
p=pathlib.Path('main.py'); s=p.read_text(encoding='utf-8')
a='    if postes:'
assert a in s
p.write_text(s.replace(a,'    if True:',1),encoding='utf-8')"
uv run pytest tests/ -q   # DOIT échouer
git checkout main.py
```
Expected : `test_un_plancher_nul_ne_produit_aucune_ligne` échoue

- [ ] **Step 6 : commit**

```bash
git add main.py tests/test_booking_wiring.py
git commit -m "feat(rapport): le plancher d'enrichissement est rapporté par cause"
```

---

### Task 10 : câblage de la capture et vérification de bout en bout

**Files:**
- Modify: `scrapers/booking_enrichment.py` — `enrich_offer_async` câble la capture
- Test: `tests/test_booking_enrichment_async.py`, `tests/test_call_arity.py`

**Interfaces:**
- Consumes: tout ce qui précède
- Produces: rien de nouveau — cette tâche relie et vérifie

- [ ] **Step 1 : écrire le test qui échoue**

```python
async def test_une_offre_enrichie_porte_ses_liens_vendeur():
    """Le câblage : la capture a lieu pendant l'enrichissement, qui a DÉJÀ
    payé le chargement du panneau. La faire ailleurs le paierait deux fois.
    """
    from scrapers.ota_links import parse_liens

    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})

    async def capturer(vendeurs):
        from scrapers.ota_links import LienVendeur
        return [LienVendeur(v, f"https://{v.lower()}.fr/b", "2027-04-28T10:00:00")
                for v in vendeurs], []

    enrichie, _ = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle, capturer=capturer,
    )
    liens = parse_liens(enrichie.liens_ota)
    assert liens, "l'offre doit porter ses liens"
    assert all(l.capture_le for l in liens), "chaque lien est horodaté"


async def test_une_capture_qui_echoue_ne_retire_pas_l_offre():
    """Un lien est ADDITIF : l'offre garde prix, vendeur et classement."""
    fetch = _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})

    async def capturer(vendeurs):
        raise RuntimeError("le navigateur a fermé")

    enrichie, avertissements = await enrich_offer_async(
        offer(segments=outbound_segments_field(OUT_LEG)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle, capturer=capturer,
    )
    assert enrichie.prix_reservable > 0, "le prix survit"
    assert enrichie.liens_ota == ""
    assert any("lien:" in w for w in avertissements)
```

- [ ] **Step 2 : lancer les tests pour les voir échouer**

Run : `uv run pytest tests/test_booking_enrichment_async.py -q -k "liens_vendeur or capture_qui_echoue"`
Expected : FAIL — `enrich_offer_async` n'a pas de paramètre `capturer`

- [ ] **Step 3 : écrire l'implémentation**

Dans `enrich_offer_async`, ajouter le paramètre `capturer=None` et, après la
lecture réussie du panneau :

`enrich_offer_async` travaille sur une LISTE `panels`, un par billet (voir
`scrapers/booking_enrichment.py:242`). Les vendeurs à capturer sont ceux de
tous les billets, dédupliqués en gardant l'ordre :

```python
    liens_champ = ""
    if capturer is not None and panels:
        from scrapers.ota_links import format_liens
        vendeurs = list(dict.fromkeys(
            o.vendeur for panel in panels for o in panel.options))
        try:
            liens, warns = await capturer(vendeurs)
            liens_champ = format_liens(liens)
            warnings.extend(warns)
        except Exception as exc:
            # Un lien est ADDITIF : sa perte ne doit jamais coûter l'offre.
            warnings.append(f"lien:irrecuperable ({type(exc).__name__})")
```

puis passer `liens_ota=liens_champ` à la construction de l'offre enrichie.

**La couture injectée est `capturer(vendeurs) -> (liens, avertissements)`**,
et non `capturer_liens` directement : celle-ci a besoin d'une page vivante,
que `enrich_offer_async` n'a pas. L'appelant réel construit l'adaptateur en
fermant sur sa page ; les tests en passent un trivial. C'est la même
séparation que `search`/`_resoudre_long_courrier` ailleurs dans ce dépôt.

- [ ] **Step 4 : lancer la suite entière**

Run : `uv run pytest tests/ -q`
Expected : PASS, et `tests/test_call_arity.py` vert — il attraperait tout
appel resté sur une ancienne signature, et ce sous-projet en change cinq

- [ ] **Step 5 : fumigation sans réseau**

```bash
uv run python main.py --search data/exemples/aller-retour.json --cache-stats
uv run python -c "
import ast, pathlib
for f in ('scrapers/ota_links.py','scrapers/booking_panel.py',
          'scrapers/booking_enrichment.py','fast_flights_patch.py','main.py'):
    ast.parse(pathlib.Path(f).read_text(encoding='utf-8'))
print('les cinq modules compilent')
"
```
Expected : le programme démarre, les cinq modules compilent

- [ ] **Step 6 : commit**

```bash
git add scrapers/booking_enrichment.py tests/
git commit -m "feat(liens): la capture a lieu pendant l'enrichissement"
```

---

### Task 11 : run d'intégration et vérification des critères

**Files:**
- Modify: `docs/superpowers/specs/2026-10-17-enrichissement-complet-design.md`

**Cette tâche demande le propriétaire** : elle a besoin de son profil Firefox
et de vingt à quarante minutes de réseau. Elle ne peut pas être automatisée.

- [ ] **Step 1 : lancer le run complet**

```bash
export FLIGHT_SCRAPER_FIREFOX_PROFILE=$HOME/.config/flight-scraper/ff-profil
uv run python main.py --search data/exemples/aller-retour.json \
  2>&1 | tee data/exemples/resultat_run_enrichissement.txt
```
Expected : la passe panneau annonce autant de lectures que d'offres, et le
run dure sensiblement plus longtemps — les liens coûtent 15 à 25 min

- [ ] **Step 2 : vérifier les trois critères**

```bash
uv run python -c "
import csv
from scrapers.ota_links import parse_liens
r = list(csv.DictReader(open('data/final_ranking.csv', encoding='utf-8')))
enrichies = [x for x in r if x['vendeur']]
print(f'critère 1 — enrichies : {len(enrichies)}/{len(r)}')
avec = [x for x in r if parse_liens(x.get('liens_ota',''))]
print(f'critère 3 — avec liens : {len(avec)}/{len(r)}')
if avec:
    l = parse_liens(avec[0]['liens_ota'])[0]
    print(f'   exemple : {l.vendeur} → {l.url[:48]}… (capturé {l.capture_le})')
"
grep -E '📉 plancher' data/exemples/resultat_run_enrichissement.txt
```
Expected : critère 1 nettement au-dessus de 8/55 ; critère 2 satisfait si la
ligne `📉 plancher` est présente et nomme ses causes ; critère 3 non nul

- [ ] **Step 3 : consigner le résultat**

Ajouter une section « 10. Mesure après » à la spec, avec le taux
d'enrichissement, le plancher par cause, le taux de liens capturés, et la
durée du run.

- [ ] **Step 4 : commit**

```bash
git add docs/superpowers/specs/2026-10-17-enrichissement-complet-design.md \
        data/exemples/resultat_run_enrichissement.txt
git commit -m "docs(spec): la mesure d'après, et le verdict sur les trois critères"
```
