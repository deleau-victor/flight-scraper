# Le prix OTA dès la recherche — plan d'implémentation

> **Pour les travailleurs agentiques :** SOUS-COMPÉTENCE REQUISE — utiliser
> superpowers:subagent-driven-development (recommandé) ou
> superpowers:executing-plans pour implémenter tâche par tâche. Les étapes
> utilisent la syntaxe `- [ ]`.

**But :** que `prix_billet` porte le meilleur prix réservable dès la phase de
recherche, au lieu du prix compagnie.

**Architecture :** les recherches basculent du transport Chromium anonyme vers
le transport Firefox à profil connecté, avec le jeton `EgYIACACKAkiAA` — les
deux facteurs sont nécessaires, aucun ne suffit. Le transport connecté est
extrait en un module partagé que recherches et panneau utilisent tous deux.
Chaque prix porte désormais la marque de son régime, et le run surveille sa
charge.

**Pile :** Python 3.14, `uv`, pytest (`asyncio_mode = "auto"`), Playwright
Firefox + `playwright-stealth`, selectolax.

**Spec :** `docs/superpowers/specs/2026-10-21-prix-ota-des-la-recherche-design.md`

## Contraintes globales

- Jeton à employer : **`EgYIACACKAkiAA`**. Celui de production,
  `EgQIABABIgA`, est à **remplacer** — il est dans
  `.venv/.../fast_flights/core.py:30`, mais l'URL arrive déjà assemblée dans
  `fetch_with_playwright_patched`, qui est le point de couture.
- **Les deux facteurs sont nécessaires.** Jeton sans session : 676 €. Session
  sans jeton : 676 €. Les deux : 571 €.
- `parse_booking_options` n'accepte que **`en-US`** ; les recherches tolèrent
  `hl=fr`.
- `launch_persistent_context` prend un **verrou exclusif** sur le profil : la
  copie privée par contexte (`_copie_de_travail`) est obligatoire.
- **`CACHE_VERSION` passe à 2.** Le propriétaire a accepté de perdre le cache.
- Budget de charge : **166 chargements par run** sur le compte connecté, pour
  un seuil de bridage observé à ~2 500/jour.
- Le total d'un self-transfer est le **total réellement achetable** : somme
  des meilleurs prix OTA par tronçon, même chez trois agences différentes.
- Aucun test ne doit toucher le réseau. Les tests existants (736 sur `main`)
  restent verts.

## Review Focus

Cinq classes d'entrée que la spec implique et qu'aucune tâche n'exerce
spontanément. Chacune a son test dans la tâche qui possède le code.

1. **La session meurt au milieu d'un run.** Les prix suivants redeviennent des
   prix compagnie sans rien casser — c'est l'anti-objectif principal. → T7
2. **Le jeton cesse d'agir** (Google le change). Le run doit le dire, pas
   revenir silencieusement aux prix compagnie. → T7
3. **Une entrée de cache écrite au régime dégradé** est relue plus tard comme
   si elle portait un prix OTA. → T6
4. **Le budget de charge est dépassé** pendant un run. → T8
5. **Une offre « Correspondance autonome »** arrive sans pénalité
   self-transfer ni plancher d'escale, et devance nos constructions de 80 €
   sans que l'utilisateur sache que les billets sont séparés. → T11

## Structure des fichiers

| Fichier | Responsabilité |
|---|---|
| `scrapers/transport_connecte.py` *(créé)* | ouvrir un contexte Firefox + profil + furtif, une fois pour les deux usages |
| `mesurer_session.py` *(créé)* | outil : durée de vie d'une session sous charge |
| `tests/fixtures/recherche_regime_riche.html` *(créé)* | capture d'une page de recherche aux prix OTA |
| `fast_flights_patch.py` | jeton, bascule de transport, attente de stabilisation |
| `scrapers/prix.py` *(créé)* | la sorte d'un prix, et sa détection |
| `scrapers/charge.py` *(créé)* | compteur de chargements et budget |
| `cache.py` | `CACHE_VERSION = 2`, marque de sorte de prix |
| `models.py` | champ `origine_prix` sur `FlightOffer` |
| `scrapers/booking_enrichment.py` | panneaux réduits aux offres affichées, audit refondé |
| `scrapers/fast_flights_scraper.py` | offres « Correspondance autonome » |
| `main.py` | rapport : charge, régime, équivalence |

---

### Task 1 : mesurer la durée de vie d'une session

**Files:**
- Create: `mesurer_session.py`
- Test: `tests/test_mesurer_session.py`

**Interfaces:**
- Produces: `verdict_duree(releves: list[tuple[int, int, bool]]) -> str`
  où chaque relevé est `(minutes, chargements, vivante)`.

La spec nomme cette mesure comme l'inconnue critique : un run dure 20-30
minutes et la session paraît mourir en ~30. Savoir si c'est **le temps** ou
**le nombre de chargements** décide de la forme du détecteur en T7.

- [ ] **Step 1 : écrire le test qui échoue**

```python
def test_le_verdict_nomme_le_temps_quand_la_charge_est_faible():
    v = verdict_duree([(0, 2, True), (10, 6, True), (31, 14, False)])
    assert "temps" in v.lower()
    assert "31" in v

def test_le_verdict_nomme_la_charge_quand_elle_est_forte():
    v = verdict_duree([(0, 20, True), (3, 180, True), (5, 300, False)])
    assert "charge" in v.lower() or "chargement" in v.lower()
    assert "300" in v

def test_une_session_toujours_vivante_le_dit_sans_conclure():
    v = verdict_duree([(0, 2, True), (40, 200, True)])
    assert "pas morte" in v.lower() or "toujours vivante" in v.lower()
```

- [ ] **Step 2 : lancer, vérifier l'échec**

Run: `uv run pytest tests/test_mesurer_session.py -q`
Expected: FAIL — `ImportError: cannot import name 'verdict_duree'`

- [ ] **Step 3 : implémenter `verdict_duree(releves) -> str` dans `mesurer_session.py`**

Le seuil qui sépare « temps » de « charge » : moins de 50 chargements au
moment de la mort ⇒ c'est le temps. La fonction est pure ; la boucle réseau
qui produit les relevés vit dans `main()` et n'est pas testée.

- [ ] **Step 4 : lancer, vérifier le succès**

Run: `uv run pytest tests/test_mesurer_session.py -q`
Expected: PASS

- [ ] **Step 5 : commiter**

```bash
git add mesurer_session.py tests/test_mesurer_session.py
git commit -m "feat(session): mesurer si c'est le temps ou la charge qui l'use"
```

- [ ] **Step 6 : lancer la mesure réelle et la consigner**

Run: `pkill firefox; uv run python copier_profil.py && FLIGHT_SCRAPER_FIREFOX_PROFILE=$HOME/.config/flight-scraper/ff-profil uv run python mesurer_session.py`
Expected: un verdict nommant le temps ou la charge. **Le consigner dans
`docs/superpowers/2026-10-21-duree-de-vie-session.md` et commiter.** C'est
l'entrée de T7.

---

### Task 2 : capturer une fixture de recherche au régime riche

**Files:**
- Create: `tests/fixtures/recherche_regime_riche.html`
- Create: `tests/fixtures/recherche_regime_pauvre.html`
- Test: `tests/test_fixture_regime.py`

**Interfaces:**
- Produces: deux captures, et le fait qu'elles se distinguent par leurs prix.

Aucune fixture du dépôt ne porte le régime riche : toutes datent du
2026-10-08/09. Sans elles, T5 et T7 ne peuvent se développer que contre le
site vivant, ce que le budget de charge interdit.

- [ ] **Step 1 : capturer les deux états**

Deux chargements de la même URL (MAD→LIM 2027-05-06 → 2027-05-28), l'un
depuis le transport anonyme actuel, l'autre depuis Firefox + profil + jeton
`EgYIACACKAkiAA`, enregistrés dans `tests/fixtures/`. Le script de capture va
dans le répertoire scratch, pas dans le dépôt.

- [ ] **Step 2 : écrire le test qui ancre la différence**

```python
def test_les_deux_captures_se_distinguent_par_leurs_prix():
    riche = _charger("recherche_regime_riche.html")
    pauvre = _charger("recherche_regime_pauvre.html")
    assert _prix_plus_ultra(riche) == 571
    assert _prix_plus_ultra(pauvre) == 676
```

- [ ] **Step 3 : lancer, vérifier le succès**

Run: `uv run pytest tests/test_fixture_regime.py -q`
Expected: PASS — si l'un des deux prix diffère, la capture est à refaire et
le test dit lequel.

- [ ] **Step 4 : commiter**

```bash
git add tests/fixtures/recherche_regime_*.html tests/test_fixture_regime.py
git commit -m "test(fixture): les deux régimes de prix, capturés"
```

---

### Task 3 : extraire le transport connecté

**Files:**
- Create: `scrapers/transport_connecte.py`
- Modify: `scrapers/booking_panel.py` (`fetch_html_async`)
- Test: `tests/test_transport_connecte.py`

**Interfaces:**
- Consumes: `booking_panel._copie_de_travail(profil, cible)`,
  `booking_panel._HORS_SESSION`.
- Produces: `contexte_connecte(profil: str)` — gestionnaire de contexte
  asynchrone rendant un contexte Playwright Firefox, profil copié, furtif
  appliqué ; et `PROFIL_ENV = "FLIGHT_SCRAPER_FIREFOX_PROFILE"`.

Les recherches et le panneau auront besoin du même transport. L'extraire
avant de le partager évite de dupliquer la copie de profil, le verrou
exclusif et le furtif — dont la docstring de `fetch_html_async` dit qu'il est
« load-bearing, pas décoratif ».

- [ ] **Step 1 : écrire le test qui échoue**

```python
async def test_le_contexte_copie_le_profil_et_ne_touche_pas_l_original(tmp_path, monkeypatch):
    """Le verrou de `launch_persistent_context` est exclusif : deux
    contextes sur le même répertoire se bloquent."""
    appels = []
    monkeypatch.setattr(transport_connecte, "_copie_de_travail",
                        lambda src, dst: appels.append((src, dst)))
    monkeypatch.setattr(transport_connecte, "_lancer", _faux_lancer)
    async with transport_connecte.contexte_connecte("/profil") as ctx:
        assert ctx is not None
    assert appels and appels[0][0] == "/profil"
    assert appels[0][1] != "/profil", "jamais sur l'original"

async def test_le_furtif_est_applique_au_contexte(monkeypatch):
    """`navigator.webdriver = False` est l'un des deux facteurs."""
    applique = []
    monkeypatch.setattr(transport_connecte, "_appliquer_furtif",
                        lambda ctx: applique.append(ctx))
    ...
    assert applique, "sans furtif, Google sert le gabarit pauvre"
```

- [ ] **Step 2 : lancer, vérifier l'échec**

Run: `uv run pytest tests/test_transport_connecte.py -q`
Expected: FAIL — module absent

- [ ] **Step 3 : implémenter `contexte_connecte` dans `scrapers/transport_connecte.py`**

Déplacer depuis `fetch_html_async` : copie de profil dans un
`TemporaryDirectory`, `firefox.launch_persistent_context`, furtif appliqué au
contexte. `_lancer` et `_appliquer_furtif` sont des indirections pour que les
tests n'aient pas besoin de Playwright.

- [ ] **Step 4 : faire passer `fetch_html_async` par le nouveau module**

Son comportement ne change pas. Les tests existants du panneau le prouvent.

- [ ] **Step 5 : lancer toute la suite**

Run: `uv run pytest tests/ -q`
Expected: PASS, aucun test du panneau cassé

- [ ] **Step 6 : commiter**

```bash
git add scrapers/transport_connecte.py scrapers/booking_panel.py tests/test_transport_connecte.py
git commit -m "refactor(transport): le contexte connecté devient partageable"
```

---

### Task 4 : les recherches basculent sur le transport connecté, avec le jeton

**Files:**
- Modify: `fast_flights_patch.py` (`fetch_with_playwright_patched`, l. 50-114)
- Test: `tests/test_jeton_recherche.py`

**Interfaces:**
- Consumes: `transport_connecte.contexte_connecte`, `PROFIL_ENV`.
- Produces: `JETON_PRIX_OTA = "EgYIACACKAkiAA"` et
  `url_avec_jeton(url: str) -> str`.

C'est le cœur du projet. L'URL arrive déjà assemblée avec
`tfu=EgQIABABIgA` : on la réécrit, puis on la charge depuis le contexte
connecté. **Les deux ensemble, ou rien** — le jeton seul fait passer 157 vols
à 11 sans améliorer un prix.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_le_jeton_de_production_est_remplace():
    u = url_avec_jeton("https://x/search?tfs=ABC&hl=en&tfu=EgQIABABIgA&curr=EUR")
    assert "tfu=EgYIACACKAkiAA" in u
    assert "EgQIABABIgA" not in u

def test_une_url_sans_jeton_en_recoit_un():
    assert "tfu=EgYIACACKAkiAA" in url_avec_jeton("https://x/search?tfs=ABC")

def test_les_autres_parametres_survivent():
    u = url_avec_jeton("https://x/search?tfs=ABC&hl=en&tfu=EgQIABABIgA&curr=EUR")
    assert "tfs=ABC" in u and "hl=en" in u and "curr=EUR" in u

def test_sans_profil_le_transport_REFUSE_de_se_rabattre_en_anonyme(monkeypatch):
    """Se rabattre rendrait des prix compagnie sans le dire — l'anti-objectif
    principal de la spec."""
    monkeypatch.delenv(PROFIL_ENV, raising=False)
    with pytest.raises(RuntimeError, match="profil"):
        asyncio.run(fetch_with_playwright_patched("https://x/search?tfs=A"))
```

- [ ] **Step 2 : lancer, vérifier l'échec**

Run: `uv run pytest tests/test_jeton_recherche.py -q`
Expected: FAIL — `url_avec_jeton` absente

- [ ] **Step 3 : implémenter `url_avec_jeton` et rebrancher le transport**

`url_avec_jeton` : `urlparse` + `parse_qs` + `urlencode`, jamais une
substitution de chaîne — le jeton de production pourrait changer.
`fetch_with_playwright_patched` passe par `contexte_connecte` et lève
`RuntimeError` si `PROFIL_ENV` est absent.

- [ ] **Step 4 : lancer, vérifier le succès**

Run: `uv run pytest tests/ -q`
Expected: PASS

- [ ] **Step 5 : commiter**

```bash
git add fast_flights_patch.py tests/test_jeton_recherche.py
git commit -m "feat(recherche): le jeton OTA et le transport connecté, ensemble"
```

---

### Task 5 : attendre que les prix OTA soient arrivés

**Files:**
- Modify: `fast_flights_patch.py`
- Test: `tests/test_attente_prix.py`

**Interfaces:**
- Produces: `async def attendre_prix_stables(page, *, plafond_s: float = 12.0,
  pause=None) -> bool` — rend `True` si le prix minimum s'est stabilisé,
  `False` si le plafond a été atteint.

Mesuré : `.eQ35Ce` apparaît à t+0,8-1,1 s, `.IrPQJb` bascule à t+1,5 s, mais
les prix OTA arrivent parfois à **t+4-6 s**. Le marqueur ne suffit donc pas —
il marque la fin du chargement, pas celle des offres.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
async def test_on_attend_que_le_minimum_cesse_de_descendre():
    page = _PageFactice([676, 676, 571, 571, 571])
    assert await attendre_prix_stables(page, pause=_sans_attente) is True
    assert page.lectures >= 4, "il faut voir la stabilité, pas la première baisse"

async def test_le_plafond_rend_la_main_et_le_dit():
    page = _PageFactice([676, 650, 620, 600, 580, 560, 540])  # descend sans fin
    assert await attendre_prix_stables(page, plafond_s=1.0, pause=_sans_attente) is False

async def test_un_prix_stable_d_emblee_ne_fait_pas_attendre():
    page = _PageFactice([571, 571, 571])
    assert await attendre_prix_stables(page, pause=_sans_attente) is True
    assert page.lectures <= 3
```

- [ ] **Step 2 : lancer, vérifier l'échec**

Run: `uv run pytest tests/test_attente_prix.py -q`
Expected: FAIL

- [ ] **Step 3 : implémenter `attendre_prix_stables`**

Scruter le prix minimum toutes les 0,5 s ; stable = deux relevés consécutifs
identiques après au moins une lecture. `pause` est injecté pour que la suite
ne dorme jamais, comme `_PAUSE_REPRISE_BASE` ailleurs dans ce dépôt.

- [ ] **Step 4 : brancher dans `fetch_with_playwright_patched`, après `.eQ35Ce`**

- [ ] **Step 5 : lancer toute la suite**

Run: `uv run pytest tests/ -q`
Expected: PASS

- [ ] **Step 6 : commiter**

```bash
git add fast_flights_patch.py tests/test_attente_prix.py
git commit -m "feat(recherche): attendre que les prix cessent de descendre"
```

---

### Task 6 : chaque prix sait d'où il vient

**Files:**
- Create: `scrapers/prix.py`
- Modify: `cache.py` (`CACHE_VERSION`), `models.py` (`FlightOffer`)
- Test: `tests/test_origine_prix.py`

**Interfaces:**
- Produces: `OrigineePrix` — `"ota"` ou `"compagnie"` ; `CLE_ORIGINE = "_o"` ;
  `FlightOffer.origine_prix: str = ""`.

Le cache contient **déjà** deux sortes de prix sans marqueur. En ajouter une
troisième en silence aggraverait le mal qu'on soigne — c'est un anti-objectif
nommé de la spec.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_une_entree_ecrite_au_regime_ota_le_dit():
    save_leg_cache(query, vols, origine="ota")
    assert get_leg_cache(query).origine_prix == "ota"

def test_une_entree_sans_origine_est_inutilisable():
    """Toutes les entrées d'avant ce mécanisme. CACHE_VERSION les écarte
    déjà, mais le contrat doit tenir seul."""
    assert entree_utilisable({cache.CLE_VERSION: cache.CACHE_VERSION,
                              "cached_at": _maintenant()}) is False

def test_la_version_du_cache_a_change():
    assert cache.CACHE_VERSION == 2, "le sens de prix_billet change"
```

- [ ] **Step 2 : lancer, vérifier l'échec**

Run: `uv run pytest tests/test_origine_prix.py -q`
Expected: FAIL

- [ ] **Step 3 : implémenter**

`CACHE_VERSION = 2` avec sa ligne d'historique. `entree_utilisable` exige
`CLE_ORIGINE`. Les écrivains la posent.

- [ ] **Step 4 : lancer toute la suite**

Run: `uv run pytest tests/ -q`
Expected: PASS

- [ ] **Step 5 : commiter**

```bash
git add scrapers/prix.py cache.py models.py tests/test_origine_prix.py
git commit -m "feat(prix): chaque entrée de cache porte la sorte de son prix"
```

---

### Task 7 : détecter la bascule de régime en cours de run

**Files:**
- Modify: `fast_flights_patch.py`, `main.py`
- Test: `tests/test_bascule_regime.py`

**Interfaces:**
- Consumes: `prix.OrigineePrix`, le verdict de T1.
- Produces: `regime_courant() -> str`, `basculements() -> int`.

**Review Focus 1 et 2.** Si la session meurt ou si le jeton cesse d'agir, les
prix redeviennent des prix compagnie **sans rien casser**. Une hausse
silencieuse de 100 € par ligne ressemblerait à une hausse du marché.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
async def test_une_bascule_vers_le_regime_pauvre_est_annoncee(capsys):
    _noter_regime("ota"); _noter_regime("compagnie")
    assert "régime" in capsys.readouterr().out.lower()
    assert basculements() == 1

async def test_le_regime_est_annonce_UNE_fois_par_bascule(capsys):
    for r in ("ota", "compagnie", "compagnie", "compagnie"):
        _noter_regime(r)
    assert capsys.readouterr().out.count("régime") == 1

async def test_un_run_entierement_en_regime_pauvre_le_dit_aussi(capsys):
    """Le cas le plus dangereux : jamais de bascule, donc jamais d'alerte
    si l'on ne surveille que les transitions."""
    for _ in range(5):
        _noter_regime("compagnie")
    assert "compagnie" in capsys.readouterr().out
```

- [ ] **Step 2 : lancer, vérifier l'échec**

Run: `uv run pytest tests/test_bascule_regime.py -q`
Expected: FAIL

- [ ] **Step 3 : implémenter la détection**

Le régime d'une réponse se lit sur la présence d'un prix inférieur à ce que
le régime pauvre donnerait — à défaut de marqueur DOM fiable, le prix est le
signal. Le mécanisme exact est à fixer sur les fixtures de T2.

- [ ] **Step 4 : rapporter dans `main.py`**

- [ ] **Step 5 : lancer toute la suite**

Run: `uv run pytest tests/ -q`
Expected: PASS

- [ ] **Step 6 : commiter**

```bash
git add fast_flights_patch.py main.py tests/test_bascule_regime.py
git commit -m "feat(régime): une dégradation silencieuse cesse de l'être"
```

---

### Task 8 : compter la charge et borner le budget

**Files:**
- Create: `scrapers/charge.py`
- Modify: `fast_flights_patch.py`, `scrapers/transport_connecte.py`, `main.py`
- Test: `tests/test_charge.py`

**Interfaces:**
- Produces: `compter_chargement()`, `chargements() -> int`,
  `BUDGET_PAR_RUN = 250`, `depassement() -> bool`.

**Review Focus 4.** 166 chargements par run sont tenables ; 636 l'étaient
aussi jusqu'à ce que quatre runs se suivent et bloquent le compte trois
heures.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_le_budget_depasse_est_annonce(capsys):
    for _ in range(BUDGET_PAR_RUN + 1):
        compter_chargement()
    assert depassement() is True
    assert "budget" in capsys.readouterr().out.lower()

def test_le_budget_n_interrompt_PAS_le_run():
    """Un run coupé au milieu laisse un cache à moitié écrit et des offres
    sans prix. Avertir, pas tuer."""
    for _ in range(BUDGET_PAR_RUN * 2):
        compter_chargement()
    assert chargements() == BUDGET_PAR_RUN * 2
```

- [ ] **Step 2 : lancer, vérifier l'échec**

Run: `uv run pytest tests/test_charge.py -q`
Expected: FAIL

- [ ] **Step 3 : implémenter, et appeler depuis les deux transports**

- [ ] **Step 4 : lancer toute la suite** — Expected: PASS

- [ ] **Step 5 : commiter**

```bash
git add scrapers/charge.py fast_flights_patch.py scrapers/transport_connecte.py main.py tests/test_charge.py
git commit -m "feat(charge): le run compte ses chargements et dit son budget"
```

---

### Task 9 : les panneaux, seulement pour les offres affichées

**Files:**
- Modify: `scrapers/booking_enrichment.py` (`enrich_offers_async`), `main.py`
- Test: `tests/test_panneaux_affiches.py`

**Interfaces:**
- Consumes: `enrich_offers_async(offers, *, locale, requirement, fetch, throttle)`.
- Produces: le même, avec `a_afficher: Sequence[FlightOffer] | None = None`.

Décision du propriétaire. Le classement se fait sur le prix de recherche ; le
panneau ne sert plus qu'au vendeur, à la franchise bagage et aux liens.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
async def test_seules_les_offres_a_afficher_voient_un_panneau():
    enrichies, _ = await enrich_offers_async(
        offres_30, a_afficher=offres_30[:10], ...)
    assert len(_panneaux_lus(fetch)) <= 10

async def test_les_offres_non_affichees_gardent_leur_prix_et_leur_rang():
    """Elles concourent toujours au classement — sur le prix de recherche,
    qui est désormais le bon nombre."""
    enrichies, _ = await enrich_offers_async(offres_30, a_afficher=offres_30[:10], ...)
    assert len(enrichies) == 30

async def test_sans_a_afficher_le_comportement_ne_change_pas():
    """Les appelants qui ne connaissent pas ce paramètre gardent l'ancien."""
```

- [ ] **Step 2 : lancer, vérifier l'échec** — Expected: FAIL
- [ ] **Step 3 : implémenter**
- [ ] **Step 4 : lancer toute la suite** — Expected: PASS
- [ ] **Step 5 : commiter**

```bash
git add scrapers/booking_enrichment.py main.py tests/test_panneaux_affiches.py
git commit -m "feat(panneau): lu pour les offres affichées, plus pour classer"
```

---

### Task 10 : l'audit d'équivalence, qui sert aussi de doute d'identité

**Files:**
- Modify: `scrapers/booking_enrichment.py` (`price_divergence_warning`, l. 459),
  `config.py` (`BOOKING_PANEL_MAX_PLAUSIBLE_DISCOUNT`), `main.py`
- Test: `tests/test_audit_equivalence.py`

**Interfaces:**
- Produces: `ecart_equivalence(offer) -> float | None`, et le compte rapporté
  par le run.

Décision du propriétaire. `prix_reservable` reste le minimum du panneau ; le
doute se reformule : on s'inquiète quand il s'écarte du prix de recherche. Le
même mécanisme surveille le régime **et** l'identité de l'itinéraire, sans un
chargement de plus.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_une_equivalence_parfaite_ne_dit_rien():
    assert ecart_equivalence(_offre(billet=571.0, reservable=571.0)) == 0.0

def test_un_ecart_important_est_signale():
    """571 € affiché contre 471 € au panneau : soit le régime a basculé,
    soit Google a rendu un autre itinéraire."""
    assert ecart_equivalence(_offre(billet=571.0, reservable=471.0)) > 0.15

def test_le_commentaire_de_la_constante_ne_ment_plus():
    """« les remises mesurées plafonnent à 15,5 % » est contredit par les
    −37 % d'ORY→LIM."""
    import config, inspect
    source = inspect.getsource(config)
    assert "15,5" not in source and "15.5" not in source
```

- [ ] **Step 2 : lancer, vérifier l'échec** — Expected: FAIL
- [ ] **Step 3 : implémenter, et rapporter le taux d'équivalence dans `main.py`**

Noter dans le rapport que l'échantillon est **biaisé** : les panneaux lus sont
ceux des offres affichées, donc les moins chères.

- [ ] **Step 4 : lancer toute la suite** — Expected: PASS
- [ ] **Step 5 : commiter**

```bash
git add scrapers/booking_enrichment.py config.py main.py tests/test_audit_equivalence.py
git commit -m "feat(audit): l'équivalence sert aussi de doute d'identité"
```

---

### Task 11 : les offres « Correspondance autonome »

**Files:**
- Modify: `scrapers/fast_flights_scraper.py` (`flight_to_offer`, l. 244),
  `reporting.py`
- Test: `tests/test_correspondance_autonome.py`

**Interfaces:**
- Consumes: `flight_to_offer(f, date_aller, date_retour, duration, dep, arrival, current_price)`.
- Produces: `source="google_self_transfer"`, `self_transfer=True`.

**Review Focus 5.** Décision du propriétaire : en faire une source. Sans
traitement, elles arriveraient avec `self_transfer=False`, donc **sans la
pénalité de 80 €, sans les planchers d'escale de 2,5 h / 4 h, et absentes du
panneau « à réserver en 2 billets séparés »** — elles devanceraient nos
propres constructions équivalentes sans que l'utilisateur sache pourquoi.

- [ ] **Step 1 : écrire les tests qui échouent**

```python
def test_une_correspondance_autonome_est_marquee_self_transfer():
    o = flight_to_offer(_vol(name="Correspondance autonome"), ...)
    assert o.self_transfer is True
    assert o.source == "google_self_transfer"

def test_elle_prend_la_penalite_self_transfer():
    """Sinon elle devance nos constructions de 80 € en étant le même genre
    d'itinéraire."""
    auto = flight_to_offer(_vol(name="Correspondance autonome", price="700"), ...)
    direct = flight_to_offer(_vol(name="Avianca", price="700"), ...)
    assert auto.score > direct.score

def test_elle_apparait_dans_le_panneau_des_billets_separes():
    assert any(o.source == "google_self_transfer"
               for o in _offres_du_panneau_self_transfer([auto, direct]))
```

- [ ] **Step 2 : lancer, vérifier l'échec** — Expected: FAIL
- [ ] **Step 3 : implémenter la détection sur le libellé, et le marquage**

Le libellé exact dépend de la locale : les recherches tournent en `hl=en`,
donc vérifier la forme anglaise sur la fixture de T2 avant de figer le motif.

- [ ] **Step 4 : lancer toute la suite** — Expected: PASS
- [ ] **Step 5 : commiter**

```bash
git add scrapers/fast_flights_scraper.py reporting.py tests/test_correspondance_autonome.py
git commit -m "feat(source): les self-transfer de Google deviennent une source"
```

---

### Task 12 : run d'intégration

**Files:** aucun — mesure.

- [ ] **Step 1 : purger et relancer**

Run: `pkill firefox; uv run python copier_profil.py && FLIGHT_SCRAPER_FIREFOX_PROFILE=$HOME/.config/flight-scraper/ff-profil uv run python check_profil.py --panneau && FLIGHT_SCRAPER_FIREFOX_PROFILE=$HOME/.config/flight-scraper/ff-profil uv run python main.py --search data/exemples/aller-retour.json`

- [ ] **Step 2 : vérifier les quatre critères de la spec**

1. `prix_billet` de Plus Ultra MAD→LIM vaut **571 €**, pas 676 €.
2. Le meilleur prix du classement baisse ; des offres coupées apparaissent.
3. Le run rapporte sa charge (~166) et la sorte de prix de chaque ligne.
4. Une session morte en cours de run **le dit**.
