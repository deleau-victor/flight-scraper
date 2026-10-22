# Le gardien de session — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Les sondes de session de frontière cessent de jeter le profil
qu'elles viennent de faire renouveler par Google, et le run enregistre de quoi
savoir si cela prolonge la session.

**Architecture:** La graine du propriétaire (`FLIGHT_SCRAPER_FIREFOX_PROFILE`)
devient lecture seule ; un *profil vivant* durable en est dérivé une fois ; les
sondes l'ouvrent **directement** sous verrou exclusif au lieu d'en jeter une
copie, et les workers continuent de copier — sous verrou partagé. Un journal
de frontière porte l'heure *et* les chargements cumulés, ce qui démêle le temps
de la charge.

**Tech Stack:** Python 3.14, `uv`, pytest (`asyncio_mode = "auto"`),
Playwright Firefox, `fcntl.flock`. Aucune bibliothèque de doublure.

**Spec:** `docs/superpowers/specs/2026-10-22-gardien-de-session-design.md`

## Global Constraints

- Aucune bibliothèque de doublure : injection de transport et `monkeypatch`.
- **Aucun test ne touche le réseau, ni un vrai profil Firefox, ni
  `~/.config/flight-scraper/`.** La tâche 1 pose le garde qui le rend vrai.
- Le test de mutation est l'étalon de preuve : sauvegarde par `cp`,
  restauration par `cp` + `cmp -s` confirmé, **jamais `git checkout`** ;
  `__pycache__` vidé avant et après chaque mutation ; une mutation équivalente
  se déclare comme telle ; une mutation tuée par un `TypeError` accidentel
  n'est pas une mutation tuée.
- **Ne jamais lire, écrire ni copier `cookies.sqlite` nommément**, ni aucun
  fichier de cookie : on copie et on élague des *répertoires*, Firefox fait le
  reste. La fraîcheur se lit sur le `mtime` du **répertoire** de la graine.
- Le profil vivant est en mode `0700`, hors du dépôt, jamais versionné.
- Toute alarme nomme son remède ; aucune ligne ne rend un nombre nu.
- `_HORS_SESSION` reste l'**unique** liste ; `_copie_de_travail` reste
  **générique** (« copie ce répertoire »), c'est l'appelant qui verrouille.

## Review Focus

Les cinq classes d'entrée que la spec implique et qu'aucune tâche n'exercerait
sans cette liste. Chacune est épinglée par un test dans la tâche qui détient
le code.

1. **L'élagage supprime là où la liste ne faisait qu'omettre.** `_HORS_SESSION`
   était une liste de refus de copie : y oublier un fichier de session coûtait
   des octets. Devenue liste de suppression dans un profil qui *reste*, la même
   erreur coûte le login. → test en tâche 2 : les sept fichiers de session
   survivent à un élagage.
2. **Un profil vivant présent mais vide ou tronqué** (semis interrompu, disque
   plein). Firefox démarre sans session, le verdict est `compagnie`, et la
   règle de fraîcheur ne ressème pas puisque la graine n'a pas bougé. Attendu :
   un semis incomplet se détecte et se refait. → tâche 2.
3. **`FLIGHT_SCRAPER_LIVE_PROFILE` pointe sur un fichier, ou sur un chemin non
   inscriptible.** Attendu : un refus qui nomme le remède, pas une trace
   d'exception. → tâche 2.
4. **Le verrou ne peut pas être créé** (répertoire parent absent, permissions).
   Attendu : on le dit et on se rabat sur la copie — **jamais** `compagnie`,
   dont le prix est un étiquetage `compagnie` définitif dans les CSV. → tâche 4.
5. **Une seconde sonde dans le même run trouve les `_VERROUS` laissés par la
   première** si Firefox n'a pas fermé proprement. Attendu : la seconde passe
   quand même. → tâche 4.

---

## Structure des fichiers

| fichier | responsabilité |
|---|---|
| `scrapers/transport_connecte.py` *(modifier)* | verrou, chemin du profil vivant, semis, fraîcheur, élagage, `contexte_vivant`, `profil_de_travail` |
| `scrapers/journal_session.py` *(créer)* | le journal de frontière, et rien d'autre |
| `fast_flights_patch.py` *(modifier)* | sonde à deux chemins, ressemis avant notation, ligne de journal |
| `scrapers/booking_panel.py` *(modifier)* | le panneau copie depuis le profil vivant |
| `check_profil.py`, `copier_profil.py` *(modifier)* | les outils du propriétaire |
| `tests/conftest.py` *(modifier)* | isole le profil vivant et le journal |

---

### Task 1: Le verrou, et l'isolement des tests

**Files:**
- Modify: `scrapers/transport_connecte.py`
- Modify: `tests/conftest.py`
- Test: `tests/test_verrou_profil.py` *(créer)*

**Interfaces:**
- Produces:
  - `PROFIL_VIVANT_ENV = "FLIGHT_SCRAPER_LIVE_PROFILE"`
  - `verrou_profil(chemin: str, *, exclusif: bool, bloquant: bool = True)` —
    gestionnaire de contexte **synchrone**, rend `True` s'il a le verrou,
    `False` sinon (seulement possible si `bloquant=False`).
  - `verrou_profil_async(chemin: str, *, exclusif: bool, bloquant: bool = True)`
    — gestionnaire de contexte **asynchrone**, même contrat, acquisition par
    `asyncio.to_thread`.
  - Le fichier de verrou est `<chemin>.verrou`, **à côté** du profil et non
    dedans : l'élagage et le ressemis touchent au *contenu* du profil, et un
    verrou supprimé pendant qu'on le tient cesse d'exclure (le descripteur
    survit à l'`unlink`, mais le suivant ouvre un fichier neuf).

- [ ] **Step 1: Écrire le garde d'isolement dans `tests/conftest.py`**

Une fixture `autouse` `_profil_vivant_isole(monkeypatch, tmp_path)` qui pose
`PROFIL_VIVANT_ENV` sur `str(tmp_path / "vivant")`. Docstring : sans elle, un
test sèmerait et écrirait le **vrai** `~/.config/flight-scraper/profil-vivant`
du propriétaire — la même classe de faute que le test qui a atteint Google le
2026-10-21.

- [ ] **Step 2: Écrire les tests du verrou (ils doivent échouer)**

`tests/test_verrou_profil.py`. `flock` associe le verrou au *descripteur*, pas
au processus : deux `open()` du même fichier dans le même processus se bloquent
l'un l'autre. Aucun sous-processus n'est donc nécessaire.

```python
def test_deux_exclusifs_se_bloquent(tmp_path):
    p = str(tmp_path / "profil")
    with tc.verrou_profil(p, exclusif=True) as pris:
        assert pris is True
        with tc.verrou_profil(p, exclusif=True, bloquant=False) as second:
            assert second is False

def test_deux_partages_coexistent(tmp_path):
    p = str(tmp_path / "profil")
    with tc.verrou_profil(p, exclusif=False) as a:
        with tc.verrou_profil(p, exclusif=False, bloquant=False) as b:
            assert (a, b) == (True, True)

def test_l_exclusif_exclut_le_partage(tmp_path):
    p = str(tmp_path / "profil")
    with tc.verrou_profil(p, exclusif=True):
        with tc.verrou_profil(p, exclusif=False, bloquant=False) as partage:
            assert partage is False

def test_le_verrou_se_relache_a_la_sortie(tmp_path):
    p = str(tmp_path / "profil")
    with tc.verrou_profil(p, exclusif=True):
        pass
    with tc.verrou_profil(p, exclusif=True, bloquant=False) as pris:
        assert pris is True

def test_le_fichier_de_verrou_est_a_cote_et_non_dedans(tmp_path):
    p = tmp_path / "profil"
    p.mkdir()
    with tc.verrou_profil(str(p), exclusif=True):
        assert (tmp_path / "profil.verrou").exists()
        assert not list(p.iterdir()), "rien dans le profil"
```

Et le test décisif de la contrainte « quatre sondes attendent dans une boucle
en cours » : une attente bloquante ne doit pas figer la boucle.

```python
async def test_l_attente_du_verrou_ne_fige_pas_la_boucle(tmp_path):
    p = str(tmp_path / "profil")
    tours = 0

    async def tourner():
        nonlocal tours
        while True:
            tours += 1
            await asyncio.sleep(0)

    async def prendre():
        async with tc.verrou_profil_async(p, exclusif=True) as pris:
            return pris

    with tc.verrou_profil(p, exclusif=True):
        rotation = asyncio.create_task(tourner())
        attente = asyncio.create_task(prendre())
        await asyncio.sleep(0.05)
        assert tours > 0, "la boucle a tourné pendant l'attente"
        assert not attente.done(), "le verrou est tenu, l'attente dure"
    assert await attente is True
    rotation.cancel()
```

- [ ] **Step 3: Lancer les tests pour voir qu'ils échouent**

Run: `uv run pytest tests/test_verrou_profil.py -v`
Expected: FAIL, `AttributeError: module 'scrapers.transport_connecte' has no attribute 'verrou_profil'`

- [ ] **Step 4: Implémenter le verrou dans `scrapers/transport_connecte.py`**

`fcntl.flock` avec `LOCK_EX`/`LOCK_SH`, `| LOCK_NB` quand `bloquant=False`
(`BlockingIOError` → rendre `False`). Une primitive synchrone partagée par les
deux gestionnaires ; la version asynchrone n'en diffère que par
`await asyncio.to_thread(...)` autour de l'acquisition — le verrou appartient
au descripteur, donc le tenir hors du thread est correct.

- [ ] **Step 5: Lancer les tests du verrou, puis la suite entière**

Run: `uv run pytest tests/test_verrou_profil.py -v` → PASS
Run: `uv run pytest -q` → 1066 passés + les nouveaux, 0 échec.

- [ ] **Step 6: Mutations**

Tuer au moins : `LOCK_SH`→`LOCK_EX` (les partagés ne coexistent plus) ;
`LOCK_EX`→`LOCK_SH` (l'exclusif n'exclut plus) ; `LOCK_NB` retiré (le test non
bloquant se fige — le borner) ; `to_thread` remplacé par un appel direct (la
boucle se fige, `tours == 0`) ; verrou non relâché ; fichier de verrou placé
*dans* le profil.

- [ ] **Step 7: Commit**

```bash
git add scrapers/transport_connecte.py tests/conftest.py tests/test_verrou_profil.py
git commit -m "feat(gardien): un verrou partage/exclusif prenable depuis une boucle"
```

---

### Task 2: Le profil vivant — chemin, semis, fraîcheur, élagage

**Files:**
- Modify: `scrapers/transport_connecte.py`
- Test: `tests/test_profil_vivant.py` *(créer)*

**Interfaces:**
- Consumes: `verrou_profil`, `PROFIL_VIVANT_ENV`, `_copie_de_travail`,
  `_HORS_SESSION`, `_VERROUS`, `raison_profil_inutilisable` (tâche 1 et
  existant).
- Produces:
  - `chemin_profil_vivant() -> str` — `PROFIL_VIVANT_ENV` ou le défaut
    `~/.config/flight-scraper/profil-vivant`.
  - `raison_vivant_inutilisable() -> str | None` — chemin pris par un fichier,
    parent non inscriptible : un motif qui **nomme le remède**.
  - `semis_incomplet(graine: str, vivant: str) -> bool` — vrai si une entrée
    que `_copie_de_travail` aurait copiée depuis `graine` est absente de
    `vivant`. **Aucune liste nouvelle, et aucun fichier de cookie nommé** :
    la contrainte l'interdit, et une liste en dur se périmerait à côté de
    `_HORS_SESSION`.
  - `semer(graine: str, vivant: str) -> None` — sous verrou **exclusif** ;
    écrit `<vivant>.semence` portant le `mtime` du **répertoire** `graine`.
  - `graine_plus_fraiche(graine: str, vivant: str) -> bool` — compare ce
    `mtime` au contenu de `<vivant>.semence` ; vrai aussi si la marque manque.
  - `elaguer(vivant: str) -> int` — supprime les entrées de premier niveau qui
    portent un motif de `_HORS_SESSION` ; rend le nombre d'entrées supprimées.
  - `profil_de_travail() -> str | None` — rend le profil vivant, en le semant
    si `semis_incomplet` **ou** `graine_plus_fraiche` ; `None` exactement
    quand `raison_profil_inutilisable()` n'est pas `None`.

- [ ] **Step 1: Écrire les tests (ils doivent échouer)**

`tests/test_profil_vivant.py`. La graine est un `tmp_path` portant les sept
fichiers de `copier_profil.FICHIERS` (fichiers vides suffisent) plus un
`cache2/` à élaguer.

```python
def test_le_defaut_est_a_cote_de_la_graine(monkeypatch):
    monkeypatch.delenv(tc.PROFIL_VIVANT_ENV, raising=False)
    assert tc.chemin_profil_vivant().endswith(
        "/.config/flight-scraper/profil-vivant")

def test_un_chemin_pris_par_un_fichier_dit_le_remede(tmp_path, monkeypatch):
    fichier = tmp_path / "pas-un-dossier"; fichier.write_text("x")
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, str(fichier))
    motif = tc.raison_vivant_inutilisable()
    assert motif and tc.PROFIL_VIVANT_ENV in motif and "→" in motif

def test_un_semis_auquel_manque_une_entree_de_la_graine_est_incomplet(tmp_path): ...
def test_un_semis_complet_ne_l_est_pas(tmp_path): ...
def test_un_cache_absent_du_vivant_ne_rend_pas_le_semis_incomplet(tmp_path):
    """`_HORS_SESSION` n'est jamais copié : le compter comme manquant
    ferait ressemer à chaque run."""

def test_le_semis_est_refait_quand_il_est_incomplet(graine, monkeypatch):
    """Review Focus 2 : un semis interrompu ne se répare pas tout seul par la
    règle de fraîcheur, puisque la graine n'a pas bougé."""

def test_une_graine_plus_fraiche_est_ressemee(graine, monkeypatch):
    """Le geste du propriétaire — se reconnecter, recopier — doit prendre
    effet au run suivant, pas à la mort de la session."""

def test_la_marque_absente_vaut_graine_plus_fraiche(tmp_path): ...

def test_l_elagage_epargne_les_fichiers_de_session(graine, monkeypatch):
    """Review Focus 1. `_HORS_SESSION` était une liste de refus de COPIE :
    y oublier un fichier de session coûtait des octets. Devenue liste de
    SUPPRESSION dans un profil qui reste, la même erreur coûte le login."""
    vivant = tc.profil_de_travail()
    tc.elaguer(vivant)
    for entree in graine.iterdir():          # la graine est la référence
        if entree.name.startswith("cache"):
            continue
        assert (Path(vivant) / entree.name).exists(), entree.name

def test_l_elagage_supprime_les_caches(graine, monkeypatch):
    # cache2/, startupCache/, places.sqlite partent ; le compte est rendu.

def test_la_graine_n_est_pas_touchee_par_un_semis(graine, monkeypatch):
    """Objectif 3. Empreinte du répertoire avant/après : identique."""
```

- [ ] **Step 2: Lancer les tests pour voir qu'ils échouent**

Run: `uv run pytest tests/test_profil_vivant.py -v`
Expected: FAIL sur `chemin_profil_vivant` absent.

- [ ] **Step 3: Implémenter les fonctions ci-dessus dans `scrapers/transport_connecte.py`**

`elaguer` filtre les entrées de premier niveau avec `fnmatch` contre
`_HORS_SESSION` — **la même liste**, jamais une seconde. `semer` passe par
`_copie_de_travail`, qui retire déjà `_VERROUS`.

- [ ] **Step 4: Lancer les tests, puis la suite entière**

Run: `uv run pytest tests/test_profil_vivant.py -v` → PASS
Run: `uv run pytest -q` → 0 échec.

- [ ] **Step 5: Mutations**

Tuer au moins : `semis_incomplet` rendant toujours `False` ; `semis_incomplet`
comptant aussi les entrées de `_HORS_SESSION` (ressemis à chaque run) ;
`graine_plus_fraiche` rendant toujours `False` ; comparaison de `mtime`
inversée ; `elaguer` élargi à tout le contenu (les fichiers de session
partent) ; `elaguer` ne supprimant rien ; `semer` écrivant dans la graine au
lieu du vivant ; marque de semence non écrite (ressemis à chaque run).

- [ ] **Step 6: Commit**

```bash
git add scrapers/transport_connecte.py tests/test_profil_vivant.py
git commit -m "feat(gardien): un profil vivant durable, seme sur fraicheur et sur manque"
```

---

### Task 3: Le journal de frontière

**Files:**
- Create: `scrapers/journal_session.py`
- Modify: `tests/conftest.py`
- Test: `tests/test_journal_session.py` *(créer)*

**Interfaces:**
- Consumes: `charge.chargements()`, `transport_connecte.PROFIL_ENV`.
- Produces:
  - `JOURNAL = "data/journal-session.csv"` (variable de module, remplaçable
    en test comme `prefilter.ROUTE_VALIDITY_FILE`).
  - `COLONNES = ("heure", "chargements", "age_graine_h", "profil_juge",
    "verdict", "phase")`
  - `noter(phase: str, *, verdict: str, profil_juge: str) -> None` — ajoute
    une ligne ; écrit l'en-tête si le fichier n'existe pas ; ne lève **jamais**
    (un journal en panne ne doit pas faire tomber un run).
  - `profil_juge` ∈ `{"vivant", "copie-de-repli", "graine"}`.

Ce module calcule lui-même l'heure, les chargements cumulés et l'âge de la
graine : l'appelant ne sait que ce que l'appelant sait.

- [ ] **Step 1: Écrire les tests (ils doivent échouer)**

```python
def test_la_premiere_ligne_est_l_en_tete(tmp_path, monkeypatch): ...

def test_chaque_frontiere_ecrit_une_ligne_meme_sans_changement(tmp_path, monkeypatch):
    """La discipline « un run qui commence riche est silencieux » reste
    intacte sur la sortie standard ; le journal, lui, parle toujours."""
    for phase in ("les tronçons", "la recherche Google"):
        js.noter(phase, verdict="ota", profil_juge="vivant")
    assert len(lignes) == 3   # en-tête + 2

def test_la_ligne_porte_les_chargements_cumules(tmp_path, monkeypatch):
    """Ce qui démêle la charge du temps — le facteur que la mesure du
    2026-10-21 confondait."""
    charge.compter_chargement(); charge.compter_chargement()
    js.noter("x", verdict="ota", profil_juge="vivant")
    assert derniere["chargements"] == "2"

def test_la_ligne_porte_l_age_de_la_graine(tmp_path, monkeypatch): ...

def test_le_journal_n_ecrit_rien_sur_la_sortie_standard(capsys, ...): ...

def test_un_journal_en_panne_ne_fait_pas_tomber_le_run(monkeypatch, capsys):
    monkeypatch.setattr(js, "JOURNAL", "/interdit/journal.csv")
    js.noter("x", verdict="ota", profil_juge="vivant")   # ne lève pas
```

- [ ] **Step 2: Ajouter l'isolement du journal dans `tests/conftest.py`**

La fixture `_caches_de_donnees_isoles` existe déjà et isole `data/` : y
ajouter `monkeypatch.setattr(journal_session, "JOURNAL", str(tmp_path / "journal-session.csv"))`.
Sans quoi la suite écrirait dans le vrai `data/journal-session.csv`.

- [ ] **Step 3: Lancer les tests pour voir qu'ils échouent**

Run: `uv run pytest tests/test_journal_session.py -v`
Expected: FAIL, module introuvable.

- [ ] **Step 4: Implémenter `scrapers/journal_session.py`**

`csv.writer` en mode append. L'âge de la graine vient de
`os.path.getmtime(os.environ[PROFIL_ENV])` sur le **répertoire** — jamais sur
un fichier de cookie.

- [ ] **Step 5: Lancer les tests, puis la suite entière** → 0 échec.

- [ ] **Step 6: Mutations**

Tuer : colonne `chargements` retirée ; `chargements` figé à 0 ; en-tête écrit
à chaque ligne ; `noter` qui laisse remonter l'exception ; `noter` qui imprime
sur la sortie standard.

- [ ] **Step 7: Commit**

```bash
git add scrapers/journal_session.py tests/conftest.py tests/test_journal_session.py
git commit -m "feat(gardien): un journal de frontiere qui demele le temps de la charge"
```

---

### Task 4: Le gardien — `contexte_vivant` et la sonde à deux chemins

**Files:**
- Modify: `scrapers/transport_connecte.py`
- Modify: `fast_flights_patch.py:205-215` (`_sonder_session`)
- Modify: `tests/conftest.py:91-97`, `tests/test_bascule_regime.py`,
  `tests/test_bilan_de_run.py`, `tests/test_certificat_regime.py` (doublures)
- Test: `tests/test_gardien.py` *(créer)*

**Interfaces:**
- Consumes: `verrou_profil_async`, `chemin_profil_vivant`,
  `profil_de_travail`, `elaguer`, `_lancer`, `_appliquer_furtif`,
  `compter_chargement`, `_VERROUS`.
- Produces:
  - `contexte_vivant()` — gestionnaire de contexte asynchrone. Prend le verrou
    **exclusif**, retire les `_VERROUS` du profil vivant, lance Firefox
    **dessus** (aucune copie), applique le furtif, appelle
    `compter_chargement()`, rend le contexte, le ferme, **puis élague**. Lève
    `VerrouIndisponible` si le verrou n'est pas prenable ou créable.
  - `class VerrouIndisponible(RuntimeError)`
  - `_sonder_session(profil: str, *, gardien: bool) -> str` — `gardien=True`
    passe par `contexte_vivant()`, `gardien=False` par `contexte_connecte`
    (comportement d'aujourd'hui). **Pas de défaut** : un défaut laisserait un
    appelant obtenir en silence le chemin qui jette le renouvellement, c'est-
    à-dire la panne qu'on corrige.

- [ ] **Step 1: Écrire les tests (ils doivent échouer)**

`tests/test_gardien.py`, sur le patron `_brancher` de
`tests/test_transport_connecte.py` (Playwright, `_lancer` et
`_appliquer_furtif` remplacés).

```python
async def test_le_gardien_ouvre_le_profil_vivant_lui_meme(...):
    """Zéro copie : Firefox travaille sur le chemin du profil vivant."""
    assert travaux == [tc.chemin_profil_vivant()]

async def test_le_gardien_compte_son_chargement(...):
    """Le point de comptage unique est dans `contexte_connecte`, que le
    gardien n'emprunte plus : sans cet appel le run perd dix à quatorze
    unités au compteur anti-bridage."""
    avant = charge.chargements()
    async with tc.contexte_vivant(): pass
    assert charge.chargements() == avant + 1

async def test_le_gardien_tient_le_verrou_exclusif_pendant_le_chargement(...):
    # dedans : verrou_profil(..., exclusif=False, bloquant=False) rend False

async def test_le_gardien_elague_apres_la_fermeture_et_pas_avant(...):
    # l'ordre : lancer -> furtif -> yield -> close -> elaguer

async def test_un_verrou_pendant_ne_bloque_pas_la_sonde_suivante(...):
    """Review Focus 5 : une première passe dont Firefox est mort laisse un
    `.parentlock` ; la seconde doit passer."""

async def test_un_verrou_increable_leve_VerrouIndisponible(...):
    """Review Focus 4 : dire, pour que l'appelant se rabatte — et non
    déclarer `compagnie`, qui étiquette les CSV pour toujours."""

async def test_la_sonde_en_mode_gardien_passe_par_le_contexte_vivant(...):
async def test_la_sonde_sans_gardien_copie_comme_avant(...):
async def test_la_sonde_exige_le_mot_cle_gardien(...):
    with pytest.raises(TypeError):
        await ffp._sonder_session("/p")
```

- [ ] **Step 2: Mettre à jour les doublures de `_sonder_session`**

`tests/conftest.py:91` (`async def vivante(_profil)`) et les doublures des
trois fichiers nommés acceptent `**_` : la sonde reçoit désormais `gardien=`.

- [ ] **Step 3: Lancer les tests pour voir qu'ils échouent**

Run: `uv run pytest tests/test_gardien.py -v`
Expected: FAIL sur `contexte_vivant` absent.

- [ ] **Step 4: Implémenter `contexte_vivant` et la bascule de `_sonder_session`**

`contexte_vivant` réutilise `_lancer` et `_appliquer_furtif` — le furtif est
load-bearing (`controler_session` passe `webdriver=False` en dur à `juger`),
et `_lancer` est la couture sans laquelle le test de montage de la tâche 8
n'écrirait rien, donc ne prouverait rien.

- [ ] **Step 5: Lancer les tests, puis la suite entière** → 0 échec.

- [ ] **Step 6: Mutations**

Tuer : `compter_chargement()` retiré ; verrou partagé au lieu d'exclusif ;
élagage avant la fermeture ; `_VERROUS` non retirés ; `contexte_vivant` qui
copie (le test « zéro copie » doit tomber) ; `VerrouIndisponible` remplacée
par un `return` silencieux ; `gardien` doté d'un défaut.

- [ ] **Step 7: Commit**

```bash
git add scrapers/transport_connecte.py fast_flights_patch.py tests/
git commit -m "feat(gardien): les sondes ouvrent le profil vivant au lieu d'en jeter une copie"
```

---

### Task 5: Le ressemis avant la notation, et `controler_session`

**Files:**
- Modify: `fast_flights_patch.py:218-227` (`controler_session`)
- Test: `tests/test_controle_gardien.py` *(créer)*

**Interfaces:**
- Consumes: `_sonder_session(profil, gardien=...)`, `VerrouIndisponible`,
  `profil_de_travail`, `semer`, `journal_session.noter`, `juger`,
  `_noter_regime`.
- Produces: `controler_session(phase: str) -> str` — signature inchangée.

Le flot, que les tests épinglent :

```
profil_de_travail()  (sème si incomplet ou si la graine est plus fraîche)
  ├─ VerrouIndisponible ─> sonde par copie, verdict vrai, journal « copie-de-repli »
  └─ sonde gardien
       ├─ vivante ─> noter ota
       └─ morte ──> ressemer depuis la graine ─> RE-sonder ─> noter le verdict final
```

**`main.py` ne change pas.** Les quatorze sites de sonde — les dix qui
passent par `_controler_session` et son `asyncio.run`, et les quatre qui
attendent `fast_flights_patch.controler_session` dans une boucle en cours
(`main.py` 458, 460, 557, 559) — appellent tous **cette** fonction. Ils
héritent du gardien par là, et c'est pourquoi le verrou de la tâche 1 doit
être prenable depuis une boucle.

- [ ] **Step 1: Écrire les tests (ils doivent échouer)**

```python
async def test_une_session_morte_ressème_puis_re_sonde_avant_de_noter(...):
    """L'ordre est le cœur de la tâche. Noter d'abord étiquetterait une phase
    entière `compagnie` dans le cache de prix (24 h) et dans les CSV (pour
    toujours) via `prix.declarer_origine`, imprimerait le remède pour un profil qu'on
    vient de remplacer, et perdrait le certificat pour tout le reste du run."""
    # sondes = [mort, vivant] -> prix.origine_courante() == prix.OTA
    # et aucune alarme « session EXPIRÉE » sur la sortie
    assert evenements == ["sonde", "semis", "sonde", "notation"]

async def test_les_deux_mortes_annoncent_compagnie_et_nomment_copier_profil(...):

async def test_le_ressemis_coute_une_sonde_de_plus_et_elle_est_comptee(...):
    """L'exception assumée à « zéro chargement de plus »."""

async def test_un_verrou_pris_sonde_par_copie_et_ne_declare_jamais_compagnie(...):
    """Une fausse alarme étiquette les CSV « compagnie » pour toujours."""
    assert prix.origine_courante() == prix.OTA
    assert "copie-de-repli" in derniere_ligne_du_journal

async def test_chaque_frontiere_ecrit_au_journal_meme_quand_rien_ne_change(...):
    """Deux frontières saines : la sortie standard reste muette, le journal a
    deux lignes."""
    assert capsys.readouterr().out == ""

async def test_un_journal_en_panne_ne_fait_pas_tomber_la_frontiere(...):
```

- [ ] **Step 2: Lancer les tests pour voir qu'ils échouent**

Run: `uv run pytest tests/test_controle_gardien.py -v`
Expected: FAIL — la sonde est appelée une fois, pas deux.

- [ ] **Step 3: Réécrire `controler_session` selon le flot ci-dessus**

- [ ] **Step 4: Lancer les tests, puis la suite entière** → 0 échec.

- [ ] **Step 5: Mutations**

Tuer : notation avant le ressemis (le test d'ordre) ; ressemis sans
re-sonde ; `VerrouIndisponible` traitée comme une session morte ; ligne de
journal omise quand le régime ne change pas ; `profil_juge` figé à
« vivant » ; ressemis déclenché à chaque frontière.

- [ ] **Step 6: Commit**

```bash
git add fast_flights_patch.py tests/test_controle_gardien.py
git commit -m "feat(gardien): ressemer avant de noter, pour ne pas etiqueter les CSV"
```

---

### Task 6: Les deux sites copieurs passent au profil vivant

**Files:**
- Modify: `fast_flights_patch.py:380` (la recherche)
- Modify: `scrapers/booking_panel.py:1831` (le panneau)
- Modify: `scrapers/transport_connecte.py` (`contexte_connecte`)
- Test: `tests/test_copie_sous_verrou.py` *(créer)*

**Interfaces:**
- Consumes: `profil_de_travail() -> str | None`, `verrou_profil`.
- Produces: `contexte_connecte` prend le verrou **partagé** quand la source
  est le profil vivant, et seulement là — `_copie_de_travail` reste générique.

Sans cette tâche, le gardien renouvelle un profil que personne ne lit : les
workers continueraient de copier la graine, et le projet n'aurait aucun effet.

- [ ] **Step 1: Écrire les tests (ils doivent échouer)**

```python
async def test_la_recherche_copie_le_profil_vivant_et_non_la_graine(...):
async def test_le_panneau_copie_le_profil_vivant_et_non_la_graine(...):
async def test_la_copie_du_vivant_se_fait_sous_verrou_partage(...):
    """L'invariante qui empêche l'instantané déchiré — la panne du
    2026-10-18, qui a faussé trois diagnostics."""
async def test_deux_workers_copient_en_meme_temps(...):
    """Le verrou est PARTAGÉ : deux copies simultanées ne se gênent pas."""
async def test_un_contexte_anonyme_ne_prend_aucun_verrou(...):
    """`contexte_connecte(None)` reste le repli anonyme du panneau."""
async def test_sans_graine_utilisable_le_panneau_reste_anonyme(...):
    """`profil_de_travail()` rend `None` exactement quand
    `raison_profil_inutilisable()` parle : `_choisir_profil` le tolère."""
```

- [ ] **Step 2: Lancer les tests pour voir qu'ils échouent**

Run: `uv run pytest tests/test_copie_sous_verrou.py -v`

- [ ] **Step 3: Remplacer `os.environ[PROFIL_ENV]` par `profil_de_travail()` aux deux sites, et verrouiller la copie dans `contexte_connecte`**

- [ ] **Step 4: Lancer les tests, puis la suite entière** → 0 échec.

- [ ] **Step 5: Mutations**

Tuer : un site revenu à la graine ; verrou exclusif au lieu de partagé (deux
workers se bloquent) ; verrou omis ; verrou pris aussi pour un contexte
anonyme.

- [ ] **Step 6: Commit**

```bash
git add fast_flights_patch.py scrapers/ tests/test_copie_sous_verrou.py
git commit -m "feat(gardien): les workers copient le profil vivant, sous verrou partage"
```

---

### Task 7: Les outils du propriétaire

**Files:**
- Modify: `check_profil.py:141-215`
- Modify: `copier_profil.py:83-93`
- Test: `tests/test_outils_proprietaire.py` *(créer)*

**Interfaces:**
- Consumes: `profil_de_travail`, `contexte_vivant`, `verrou_profil`,
  `chemin_profil_vivant`.
- Produces: `check_profil.main()` juge le **profil vivant**.

`check_profil` l'ouvre **directement** sous verrou exclusif **non bloquant** :
si un run tient le verrou, il se rabat sur une copie et le dit — il ne doit
jamais geler les workers d'un run en cours. Hors run, c'est donc une passe de
gardien à la main, ce qui est la réponse pratique à « je ne vais pas aller
copier toutes les 5 mn mon profil firefox ».

- [ ] **Step 1: Écrire les tests (ils doivent échouer)**

```python
def test_check_profil_juge_le_profil_vivant(...):
    """Un vert sur la graine qui ne prédit pas la session du run est le piège
    silencieux que le registre du 2026-10-10 nomme « le risque résiduel »."""

def test_check_profil_ouvre_directement_quand_le_verrou_est_libre(...):
def test_check_profil_se_rabat_sur_une_copie_si_un_run_tient_le_verrou(...):
    assert "copie" in sortie, "il doit DIRE qu'il n'a pas renouvelé"
def test_check_profil_ne_bloque_jamais_sur_le_verrou(...):
def test_copier_profil_dit_que_le_vivant_sera_re_derive(...):
    """Sans cette ligne, le propriétaire recopie sa session et ne comprend
    pas pourquoi rien ne change."""
    assert "profil-vivant" in sortie
```

- [ ] **Step 2: Lancer les tests pour voir qu'ils échouent**

- [ ] **Step 3: Modifier `check_profil.main` / `_sonder` et la sortie de `copier_profil.main`**

`check_profil._sonder` cesse d'importer `_copie_de_travail` depuis
`scrapers.booking_panel` pour le chemin direct ; le chemin de repli le garde.
`raison_profil_inutilisable()` continue de juger la **graine** : c'est la
précondition, et c'est ce que le remède nomme.

- [ ] **Step 4: Lancer les tests, puis la suite entière** → 0 échec.

- [ ] **Step 5: Mutations**

Tuer : `check_profil` revenu à la graine ; verrou bloquant ; repli silencieux
(sans le dire) ; ligne de `copier_profil` retirée.

- [ ] **Step 6: Commit**

```bash
git add check_profil.py copier_profil.py tests/test_outils_proprietaire.py
git commit -m "feat(gardien): check_profil juge le profil vivant, sans jamais geler un run"
```

---

### Task 8: Le montage — la graine intacte, de bout en bout

**Files:**
- Test: `tests/test_graine_intacte.py` *(créer)*

**Interfaces:**
- Consumes: tout ce qui précède. Aucun code de production nouveau.

C'est l'anti-objectif « une suite verte qui ne prouve rien sur la graine »
rendu exécutable. Un test par l'œil ne vaut rien ici : il faut qu'un cycle
complet **écrive pour de vrai** dans le profil vivant, et que la graine en
sorte identique.

- [ ] **Step 1: Écrire le test de montage (il doit échouer, ou passer pour la mauvaise raison — le vérifier)**

```python
async def test_un_cycle_complet_de_gardien_ne_touche_pas_la_graine(
        graine, monkeypatch):
    """Le montage : `_lancer` est remplacé par une doublure qui ÉCRIT dans le
    répertoire qu'on lui donne — comme Firefox. Sans écriture réelle, le test
    passerait en ne prouvant rien, ce qui est le défaut qu'on a vu huit fois
    sur cette branche.
    """
    empreinte_avant = _empreinte(graine)
    # un run complet en miniature : frontière, recherche, frontière,
    # session morte -> ressemis -> re-sonde, panneau
    assert _empreinte(graine) == empreinte_avant

def _empreinte(racine: Path) -> dict[str, tuple[int, bytes]]:
    """Chemin relatif -> (taille, sha256). Le mtime en est exclu : `copytree`
    le préserve, mais un test qui en dépendrait serait fragile sans rien
    prouver de plus."""

async def test_la_doublure_de_lancement_ecrit_vraiment(...):
    """Garde du garde : si la doublure cesse d'écrire, le test ci-dessus
    devient tautologique. Celui-ci échoue d'abord."""
```

- [ ] **Step 2: Lancer le test**

Run: `uv run pytest tests/test_graine_intacte.py -v`
Expected: PASS — et la mutation de l'étape 4 est ce qui prouve qu'il mord.

- [ ] **Step 3: Lancer la suite entière**

Run: `uv run pytest -q`
Expected: 0 échec.

- [ ] **Step 4: Mutations — ce test doit mordre**

Tuer : `semer` écrivant dans la graine (`shutil.copytree(vivant, graine)`
inversé) ; `contexte_vivant` lançant Firefox sur la graine ;
`contexte_connecte` copiant la graine *vers* la graine ; la doublure de
`_lancer` qui cesse d'écrire (le second test tombe). Si une de ces mutations
survit, le test de montage ne câble rien — c'est le défaut que cette branche
a rencontré huit fois.

- [ ] **Step 5: Commit**

```bash
git add tests/test_graine_intacte.py
git commit -m "test(gardien): la graine sort d'un cycle complet octet pour octet identique"
```

---

## Ce que ce plan ne livre pas

La **mesure**. Le plan livre l'instrument — gardien, verrou, journal, tests de
montage. Savoir si la session vit plus longtemps demande des runs réels, donc
un run long, donc une surface panneau non bridée (2 vendeurs sur 13 au contrôle
du 2026-10-21). Le journal de la tâche 3 est ce qui rendra la comparaison
possible, à charge **et** âge de graine comparables. Si la session meurt au
même point, l'hypothèse est réfutée — et c'est un résultat.
