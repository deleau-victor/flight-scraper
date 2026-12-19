# Filet de résolution des chaînes de segments — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Récupérer les offres abandonnées faute de chaîne de segments épinglable, par une requête de résolution bornée, au lieu de les perdre en silence.

**Architecture :** Le troisième temps de la spec §4. Quand `tickets_for_offer`
rend `()`, l'offre est aujourd'hui abandonnée avec l'étiquette
`not-pinnable`. On y insère un filet : une requête qui épingle le premier
segment connu et laisse Google énumérer les continuations, puis retient
celle qui atteint la destination. Même forme que `resolve_long_haul_async` —
résolveur injecté, bornage explicite, isolation par élément — et le même
refus de deviner : plusieurs continuations possibles valent un refus nommé,
jamais un choix.

**Un seul point d'accroche couvre les DEUX déclencheurs de §4.**
`extract_segments_from_html` (`fast_flights_patch.py:1229`) replie sur le
premier segment dès que `resoudre_chaine` rend `None`, pour n'importe quelle
cause — chaîne absente comme ambiguïté non départagée. La chaîne tronquée
descend ensuite, `is_pinnable` la refuse, et les deux cas arrivent au même
`if not tickets:`. Le filet n'a donc pas à distinguer la cause en amont, et
le premier segment lui est toujours disponible : c'est précisément ce que le
repli a laissé dans `offer.segments`.

**Tech Stack :** Python 3.14, `uv`, pytest (`asyncio_mode = "auto"`), aucune
bibliothèque de mock (injection de dépendance + `monkeypatch`).

**Spec :** `docs/superpowers/specs/2026-10-17-enrichissement-complet-design.md` §4
(« La correction : trois temps », troisième temps).

## Mesure qui justifie ce plan

Run du 2026-11-06, `data/final_ranking.csv` :

| | |
|---|---|
| offres au classement | 122 |
| offres tentées à l'enrichissement | 60 (les 62 autres sont hors coupe T9, par conception) |
| issues | 51 `ok`, 6 `not-pinnable`, 2 `degraded`, 1 `partial` |
| **perdues faute de chaîne** | **6 sur 60 = 10 %** |
| moins chère du classement | 641 € |
| moins chère des perdues | **653 €**, et 3 des 6 sont des constructions self-transfer |

Les perdues sont dans la bande de prix décisive, à 12 € de la gagnante.

**Ne PAS lire le « 770 chaînes absentes sur 2263 (34 %) » du journal de run
comme un taux d'offres.** `chaines_examinees()` dénombre des lignes de vol
analysées sur toutes les pages du run, dont la plupart ne concourent jamais
au classement ; sa docstring l'avertit explicitement. Le taux qui compte est
le 6/60 ci-dessus.

## Global Constraints

- Toute requête du filet passe par le compteur de chargements existant
  (`compter_chargement`), sans exception : une page non comptée aveuglerait
  le seul garde-fou qui prévient du bridage de compte.
- `throttle` est attendu **avant chaque** fetch, pas une fois par offre
  (même règle que `enrich_offer_async`, spec §11).
- Aucun test ne touche le réseau, un vrai profil Firefox, ni
  `~/.config/flight-scraper/` : le compte Google est authentifié et a déjà
  été bridé une fois par le volume.
- `extract_layover_codes` garde son contrat « ne lève jamais, rend `[]` ».
  Le filet ne le durcit pas — c'est précisément le défaut que §4 corrige.
- Un échec de résolution n'est **jamais** bloquant : l'offre garde son
  étiquette `not-pinnable` et le run continue.
- Les avertissements portent le type ET la cause tronquée à 60 caractères
  (une exception Playwright porte vingt-cinq lignes de journal).

## Décisions prises par Claude (le propriétaire a sauté les questions)

Chacune est un choix de l'auteur du plan, pas un accord du propriétaire.

1. **Le filet ne se déclenche qu'au site `not tickets` de
   `enrich_offer_async`.** C'est ce qui le ramène à ~6 requêtes par run au
   lieu de 770 : `enrich_offer_async` n'est appelée que pour les offres de la
   coupe T9. Coût si faux : le filet rate des offres hors coupe — qui ne sont
   de toute façon ni affichées ni tarifées.
2. **Bornage à 12 résolutions par run** (`FILET_MAX_RESOLUTIONS`). Base
   mesurée : 6 au run du 2026-11-06, donc 2× de marge, loin du budget de 298.
   Au-delà, l'offre garde `not-pinnable` et le run dit combien ont été
   sautées. Coût si faux : quelques offres non récupérées un jour de forte
   charge, visible dans la ligne de rapport.
3. **Plusieurs continuations atteignant la destination ⇒ REFUS nommé**
   (`chaine:ambigue-apres-filet`), jamais un choix. Deviner tarifierait un
   autre vol, ce qui est le défaut d'origine de §4. Coût si faux : on laisse
   sur la table des offres qu'un départage plus fin récupérerait.
4. **Le filet ne lit aucun libellé d'escale.** Il n'apparie que sur
   `(transporteur, numéro, date)` du premier segment. Coût si faux : rien —
   c'est la contrainte de §4, pas une optimisation.
5. **Pas de cache dédié au filet dans ce plan.** Le gain mesuré est de ~6
   requêtes par run ; un cache ajouterait une clé, une péremption et un
   schéma pour économiser six pages. Coût si faux : six requêtes répétées
   d'un run à l'autre, à mesurer avant d'y investir.

## Review Focus

Les cinq classes d'entrée que la spec implique et qu'aucune tâche n'exerce
spontanément, la plus probable d'abord :

1. **Offre dont `segments` est vide** (pas seulement tronqué) : le filet n'a
   aucun premier segment à épingler. Attendu : refus nommé, pas une requête
   qui rendrait la liste générale des vols — le piège exact que
   `_resoudre_long_courrier` documente (« un `tfs` sans segment n'épingle NI
   l'aller NI le retour »). Test en T1.
2. **Le résolveur lève** (timeout, crash Firefox) : l'offre garde
   `not-pinnable`, le run continue, l'avertissement nomme le type. Test en T1.
3. **La continuation retenue n'atteint pas `to_airport`** : refus, jamais un
   épinglage partiel qui tarifierait un segment au lieu du voyage. Test en T1.
4. **Le bornage est atteint en cours de run** : les offres suivantes gardent
   `not-pinnable` sans requête, et le compte sauté est rapporté. Test en T3.
5. **Le filet réussit mais `tickets_for_offer` refuse toujours** (chaîne
   résolue non contiguë) : l'offre garde `not-pinnable`, et on n'a pas
   dépensé la requête pour rien deux fois. Test en T3.

---

### Task 1 : `resoudre_chaine_async` — le filet, pur et borné

**Files:**
- Create: `scrapers/filet_chaines.py`
- Test: `tests/test_filet_chaines.py`

**Interfaces:**
- Consumes: `SegmentRef` et `is_pinnable` de `scrapers.booking_panel` ;
  `parse_segment_refs_field` et `outbound_segments_field` de
  `scrapers.booking_enrichment`.
- Produces:
  `async def resoudre_chaine_async(offer, *, resoudre) -> tuple[str, tuple[str, ...]]`
  — rend `(champ_segments, avertissements)`. `champ_segments` est `""` quand
  rien n'est retenu, sinon la valeur à poser dans `offer.segments`.
  `resoudre` est `async (premier: SegmentRef, offer) -> Sequence[Sequence[SegmentRef]]`
  (les continuations candidates, chacune une suite de segments).

- [ ] **Step 1: Write the failing tests**

```python
async def test_une_continuation_qui_atteint_la_destination_est_retenue():
    champ, avert = await resoudre_chaine_async(
        _offre(premier=_seg("CDG", "MAD", "IB", "590")),
        resoudre=_resolveur([[_seg("CDG", "MAD", "IB", "590"),
                              _seg("MAD", "LIM", "AV", "49")]]))
    assert champ, champ
    assert avert == ()

async def test_deux_continuations_valables_sont_un_REFUS_nomme():
    champ, avert = await resoudre_chaine_async(
        _offre(premier=_seg("CDG", "BCN", "VY", "8061")),
        resoudre=_resolveur([
            [_seg("CDG", "BCN", "VY", "8061"), _seg("BCN", "LIM", "LL", "2611")],
            [_seg("CDG", "BCN", "VY", "8061"), _seg("BCN", "LIM", "IB", "2611")],
        ]))
    assert champ == ""
    assert any("chaine:ambigue-apres-filet" in a for a in avert)

async def test_une_continuation_qui_n_atteint_pas_la_destination_est_refusee():
    champ, avert = await resoudre_chaine_async(
        _offre(premier=_seg("CDG", "MAD", "IB", "590")),
        resoudre=_resolveur([[_seg("CDG", "MAD", "IB", "590"),
                              _seg("MAD", "EZE", "IB", "6841")]]))
    assert champ == ""
    assert any("chaine:sans-issue" in a for a in avert)

async def test_sans_premier_segment_AUCUNE_requete_n_est_emise():
    """Review Focus 1 : un `tfs` sans segment n'épingle rien et Google
    rendrait la liste générale des vols."""
    appels = []
    champ, avert = await resoudre_chaine_async(
        _offre(premier=None), resoudre=_compteur(appels))
    assert champ == ""
    assert appels == [], "aucune requête ne doit partir"
    assert any("chaine:sans-amorce" in a for a in avert)

async def test_un_resolveur_qui_leve_nomme_son_type_sans_bloquer():
    """Review Focus 2."""
    champ, avert = await resoudre_chaine_async(
        _offre(premier=_seg("CDG", "MAD", "IB", "590")),
        resoudre=_qui_leve(TimeoutError("Timeout 30000ms exceeded\nCall log:\n…")))
    assert champ == ""
    assert any("TimeoutError" in a for a in avert)
    assert all(len(a) < 200 for a in avert), "cause tronquée à 60 caractères"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_filet_chaines.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'scrapers.filet_chaines'`

- [ ] **Step 3: Implement `resoudre_chaine_async` dans `scrapers/filet_chaines.py`**

Le premier segment se lit par `parse_segment_refs_field(offer.segments)` ;
absent ⇒ `chaine:sans-amorce` sans appeler `resoudre`. Une continuation est
retenue quand son premier segment égale l'amorce, qu'elle est contiguë et
que son dernier `to_iata` vaut `offer.to_airport`. Le champ se sérialise par
`outbound_segments_field`. Les trois refus portent les étiquettes nommées
dans les tests.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_filet_chaines.py -q`
Expected: PASS (5 tests)

- [ ] **Step 5: Commit**

```bash
git add scrapers/filet_chaines.py tests/test_filet_chaines.py
git commit -m "feat(filet): resoudre_chaine_async retient la continuation qui atteint la destination, et refuse de deviner"
```

---

### Task 2 : le résolveur réel, qui épingle l'amorce et compte sa page

**Files:**
- Modify: `scrapers/filet_chaines.py`
- Test: `tests/test_filet_chaines.py`

**Interfaces:**
- Consumes: `resoudre_chaine_async` (T1) ; `ROWS_READY`, `TfsLeg`,
  `build_tfs`, `fetch_html_async`, `is_pinnable`, `parse_itinerary_rows`,
  `search_url` de `scrapers.booking_panel`.
- Produces:
  `async def _resoudre_par_requete(premier, offer, *, fetch=None) -> tuple[tuple[SegmentRef, ...], ...]`
  — le résolveur de production, à passer comme `resoudre`. `fetch` est la
  couture de test, comme dans `_resoudre_long_courrier`.

- [ ] **Step 1: Write the failing tests**

```python
async def test_l_url_epingle_l_amorce_et_vise_la_destination_de_l_offre():
    """Assertion EXACTE plutôt qu'un `in` : le `tfs` est du protobuf encodé,
    donc on ne peut pas y chercher « IB » — on compare à l'URL construite
    des mêmes entrées, ce qui pince l'amorce ET la destination."""
    vues = {}
    async def fetch(url, ready):
        vues["url"] = url
        return "<html></html>"

    amorce = _seg("CDG", "MAD", "IB", "590")
    offre = _offre(premier=amorce)          # from CDG, to LIM, depart D1
    await _resoudre_par_requete(amorce, offre, fetch=fetch)

    attendu = search_url(build_tfs(
        [TfsLeg(date=offre.depart_date, from_iata="CDG", to_iata="LIM",
                segments=(amorce,))], trip="one-way"), locale="en-US")
    assert vues["url"] == attendu

async def test_la_page_du_filet_EST_comptee():
    """Global Constraint : une page non comptée aveugle le garde-fou."""
    from scrapers import charge

    amorce = _seg("CDG", "MAD", "IB", "590")
    avant = charge.chargements()
    await _resoudre_par_requete(amorce, _offre(premier=amorce),
                                fetch=_fetch_qui_rend("<html></html>"))
    assert charge.chargements() == avant + 1

async def test_une_amorce_non_epinglable_leve_AVANT_toute_requete():
    """Un `tfs` sans segment épinglable rendrait la liste générale des vols,
    et on prendrait l'itinéraire d'un autre voyage pour le nôtre."""
    appels = []
    amorce_muette = _seg("CDG", "MAD", carrier="", number="")
    with pytest.raises(ValueError, match="amorce non épinglable"):
        await _resoudre_par_requete(amorce_muette,
                                    _offre(premier=amorce_muette),
                                    fetch=_compteur(appels))
    assert appels == [], "aucune requête ne doit partir"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_filet_chaines.py -q`
Expected: FAIL — `_resoudre_par_requete` non défini

- [ ] **Step 3: Implement `_resoudre_par_requete`**

Même séquence que `_resoudre_long_courrier` (`scrapers/self_transfer_builder.py:105`) :
garde `is_pinnable` qui lève `ValueError("amorce non épinglable")` avant la
requête, `throttle` avant le fetch, puis
`fetch(search_url(build_tfs([leg], trip="one-way"), locale="en-US"), ROWS_READY)`
et `parse_itinerary_rows`. Rend les suites de segments des lignes lues.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_filet_chaines.py -q`
Expected: PASS (8 tests)

- [ ] **Step 5: Commit**

```bash
git add scrapers/filet_chaines.py tests/test_filet_chaines.py
git commit -m "feat(filet): le resolveur reel epingle l'amorce, compte sa page et refuse une amorce sans numero"
```

---

### Task 3 : le branchement, borné — et sa mutation de câblage

**Files:**
- Modify: `scrapers/booking_enrichment.py` (le site `if not tickets:`, ~ligne 276)
- Modify: `config.py` (ajouter `FILET_MAX_RESOLUTIONS = 12`)
- Test: `tests/test_booking_enrichment_async.py`

**Interfaces:**
- Consumes: `resoudre_chaine_async` et `_resoudre_par_requete` (T1, T2).
- Produces: `filet_resolutions()` et `filet_sautees()` — compteurs publics
  de ce process, pour T4. Même convention que `lectures_evitees()`.

**Attention — c'est ici que ce dépôt se trompe.** Trois défauts du
2026-11-06 étaient des câblages : une fonction juste, appelée par personne,
et aucun test sur le site d'appel. La mutation de l'étape 6 n'est pas
optionnelle.

- [ ] **Step 1: Write the failing tests**

```python
async def test_une_offre_non_epinglable_passe_par_le_filet_avant_d_abandonner():
    offre = _offre_sans_chaine()
    enrichie, warns = await enrich_offer_async(
        offre, fetch=_fetch_panneau, resoudre_chaine=_filet_qui_reussit)
    assert enrichie.enrichment_stage == "ok"
    assert not enrichie.enrichment_stage.startswith("not-pinnable")

async def test_un_filet_qui_echoue_laisse_l_etiquette_not_pinnable():
    enrichie, warns = await enrich_offer_async(
        _offre_sans_chaine(), fetch=_fetch_panneau,
        resoudre_chaine=_filet_qui_echoue)
    assert enrichie.enrichment_stage.startswith("not-pinnable")

async def test_une_chaine_resolue_mais_toujours_refusee_ne_redepense_pas():
    """Review Focus 5 : résolue mais non contiguë — un seul passage."""
    appels = []
    enrichie, _ = await enrich_offer_async(
        _offre_sans_chaine(), fetch=_fetch_panneau,
        resoudre_chaine=_filet_qui_rend_une_chaine_non_contigue(appels))
    assert enrichie.enrichment_stage.startswith("not-pinnable")
    assert len(appels) == 1, "le filet ne se rejoue pas"

async def test_au_dela_du_bornage_aucune_requete_n_est_emise(monkeypatch):
    """Review Focus 4."""
    monkeypatch.setattr(config, "FILET_MAX_RESOLUTIONS", 1)
    appels = []
    for _ in range(3):
        await enrich_offer_async(_offre_sans_chaine(), fetch=_fetch_panneau,
                                 resoudre_chaine=_compteur(appels))
    assert len(appels) == 1
    assert booking_enrichment.filet_sautees() == 2
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_booking_enrichment_async.py -q -k filet`
Expected: FAIL — `enrich_offer_async() got an unexpected keyword argument 'resoudre_chaine'`

- [ ] **Step 3: Implement le branchement**

Au site `if not tickets:` : si le bornage le permet, appeler
`resoudre_chaine` (défaut `resoudre_chaine_async` avec
`_resoudre_par_requete`), reposer le champ par `replace(offer, segments=…)`,
rappeler `tickets_for_offer` **une seule fois**, et n'abandonner qu'ensuite.
Incrémenter `filet_resolutions` / `filet_sautees`. Ajouter la remise à zéro
des deux compteurs à la fixture autouse de `tests/conftest.py`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_booking_enrichment_async.py -q`
Expected: PASS

- [ ] **Step 5: Run the whole suite**

Run: `find . -name __pycache__ -type d -prune -exec rm -rf {} + ; uv run pytest -q`
Expected: PASS, aucun échec

- [ ] **Step 6: Mutation de câblage — obligatoire**

Sauvegarder par `cp` (jamais `git checkout`), vider `__pycache__`, puis
remplacer l'appel au filet par un abandon immédiat (comme avant ce plan).
Expected: au moins un test de l'étape 1 ÉCHOUE, sur sa propre assertion.
Restaurer par `cp`, confirmer par `cmp -s`, vider `__pycache__`.
Si la mutation SURVIT, le branchement n'est pas testé : écrire le test
manquant avant de commiter.

- [ ] **Step 7: Commit**

```bash
git add scrapers/booking_enrichment.py config.py tests/
git commit -m "feat(filet): l'enrichissement tente le filet avant d'abandonner une offre, borne a 12 par run"
```

---

### Task 4 : le rapport, sans quoi le mécanisme est invisible

**Files:**
- Modify: `main.py` (le bloc du plancher, ~ligne 425)
- Test: `tests/test_rapport_run.py`

**Interfaces:**
- Consumes: `filet_resolutions()` et `filet_sautees()` (T3).

Même raison que `lectures_evitees()` : *« sans ce compte elle est invisible,
et personne ne saura si le mécanisme sert encore »*.

- [ ] **Step 1: Write the failing test**

```python
def test_le_rapport_dit_ce_que_le_filet_a_recupere(capsys, monkeypatch):
    monkeypatch.setattr(booking_enrichment, "filet_resolutions", lambda: 4)
    monkeypatch.setattr(booking_enrichment, "filet_sautees", lambda: 2)
    _rapporter_plancher([])
    sortie = capsys.readouterr().out
    assert "4" in sortie and "2" in sortie
    assert "filet" in sortie.lower()

def test_sans_filet_declenche_aucune_ligne_n_est_imprimee(capsys, monkeypatch):
    """Une ligne à zéro ferait croire à une panne."""
    monkeypatch.setattr(booking_enrichment, "filet_resolutions", lambda: 0)
    monkeypatch.setattr(booking_enrichment, "filet_sautees", lambda: 0)
    _rapporter_plancher([])
    assert "filet" not in capsys.readouterr().out.lower()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_rapport_run.py -q -k filet`
Expected: FAIL — rien n'imprime « filet »

- [ ] **Step 3: Implement la ligne de rapport**

Une ligne, imprimée seulement si l'un des deux compteurs est non nul, qui
porte les récupérations ET les sautées pour cause de bornage.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_rapport_run.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add main.py tests/test_rapport_run.py
git commit -m "feat(filet): le run dit combien de chaines le filet a recuperees et combien il a sautees"
```

---

## Hors périmètre de ce plan

- **Le prix affiché contre le prix réservable.** Le propriétaire a décidé le
  2026-11-06 de ne garder que `prix_reservable`. Chantier à part : il demande
  que la donnée dise **si** ce prix a été lu au panneau, puisque
  `apply_panels` y recopie `prix_billet` quand aucun panneau n'a été lu.
- **Les 6 divergences d'équivalence** (6–19 % entre recherche et réservable,
  toutes sur des billets uniques) : cause non établie, à élucider en ouvrant
  un lien.
- **Un cache dédié au filet** (décision 5).
