"""Les deux sites copieurs lisent le profil VIVANT, et le copient sous verrou.

Sans ces tests, le gardien renouvellerait un profil que personne ne lit : les
sondes de frontière entretiennent le vivant, mais les recherches et le panneau
copiaient encore la graine. Un run pouvait donc déclarer « prix d'agences » sur
la foi du vivant pendant que les workers lisaient une graine morte — une
étiquette fausse dans la direction coûteuse, celle qui reste 24 h dans le cache
de prix et POUR TOUJOURS dans les CSV.

Le verrou de la copie est PARTAGÉ, et c'est l'inverse du choix du gardien :
celui-ci refuse d'attendre (un run entier se garerait derrière un
`check_profil` lancé à la main, et il a un vrai repli), un worker n'a aucun
repli et rien d'autre à faire. Ce qu'il empêche est l'instantané déchiré — un
magasin copié pendant que Firefox y écrit — la faute qui a faussé trois
diagnostics le 2026-10-18.

Aucun test ne touche le réseau, ni un vrai profil Firefox, ni
`~/.config/flight-scraper/` : Playwright et les deux indirections de lancement
sont des doublures (patron de `test_transport_connecte`), et la graine comme le
profil vivant vivent dans `tmp_path`.
"""

import asyncio
import os
import sys
import types

import pytest

import fast_flights_patch as ffp
from scrapers import booking_panel as bp
from scrapers import transport_connecte as tc


class _Locator:
    """Le locateur Playwright, réduit à ce que les deux sites en font."""

    def __init__(self):
        self.first = self

    async def count(self):
        return 0

    async def all_text_contents(self):
        # Un prix déjà stable : l'attente de stabilité des prix de la
        # recherche doit sortir, pas tourner.
        return ["€571"]

    async def wait_for(self, **kw):
        return None


class _Page:
    url = "https://x/"

    def __init__(self):
        self.urls = []

    async def goto(self, url, **kw):
        self.urls.append(url)

    async def wait_for_timeout(self, ms):
        return None

    async def reload(self, **kw):
        return None

    def locator(self, sel):
        return _Locator()

    async def content(self):
        # Sans `div.UUyzUc` : le gabarit RICHE, donc aucune annonce de
        # session inopérante ne vient polluer la sortie des tests.
        return "<html></html>"


class _FauxContexte:
    def __init__(self):
        self.page = _Page()
        self.ferme = False

    async def add_cookies(self, c):
        return None

    async def new_page(self):
        return self.page

    async def close(self):
        self.ferme = True


class _FauxPlaywright:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Timeout(Exception):
    """Le `TimeoutError` de la doublure de Playwright, que le panneau importe."""


def _brancher(monkeypatch, *, au_lancement=None):
    """Remplace Playwright et les deux indirections ; rend le faux contexte.

    `au_lancement` est appelé avec le répertoire que Firefox ouvre, à
    l'instant où il l'ouvre : le seul moment où « le verrou de la copie a
    déjà été relâché » se vérifie pour de vrai.
    """
    ctx = _FauxContexte()

    async def faux_lancer(p, travail):
        if au_lancement is not None:
            au_lancement(travail)
        return ctx

    async def faux_furtif(c):
        return None

    faux = types.ModuleType("playwright.async_api")
    faux.async_playwright = lambda: _FauxPlaywright()
    faux.TimeoutError = _Timeout
    monkeypatch.setitem(sys.modules, "playwright.async_api", faux)
    monkeypatch.setattr(tc, "_lancer", faux_lancer)
    monkeypatch.setattr(tc, "_appliquer_furtif", faux_furtif)
    return ctx


def _espionner_la_copie(monkeypatch, pendant=None):
    """Rend la liste des SOURCES que `_copie_de_travail` reçoit.

    `pendant` est appelé avec la source, à l'intérieur de la copie : c'est
    là, et nulle part ailleurs, que « le verrou est tenu » se constate.
    """
    sources = []

    def copie(src, cible):
        sources.append(src)
        if pendant is not None:
            pendant(src)
        os.makedirs(cible, exist_ok=True)
        return cible

    monkeypatch.setattr(tc, "_copie_de_travail", copie)
    return sources


@pytest.fixture
def vivant(monkeypatch, tmp_path):
    """Une graine garnie et un profil vivant DÉJÀ SEMÉ, frères dans `tmp_path`.

    Semé pour de vrai, et avant que l'espion de copie ne soit posé : c'est ce
    que la sonde de frontière fait avant qu'un worker tourne. Sans ce semis,
    le premier worker du test ressèmerait, et la copie du SEMIS (graine ->
    vivant) se confondrait avec celle du worker (vivant -> temporaire).

    La graine n'est jamais `tmp_path` lui-même, où le profil vivant est un
    sous-répertoire : semer un parent dans son propre enfant termine, mais par
    un `copytree` qui fabrique un `vivant/vivant` dont le contenu dépend de
    l'ordre de `scandir`. `conftest` pose la même invariante pour toute la
    suite.
    """
    graine = tmp_path / "graine"
    graine.mkdir(exist_ok=True)   # créé par `conftest`
    (graine / "prefs.js").write_text("// une entrée copiable, et une suffit\n")
    monkeypatch.setenv(tc.PROFIL_ENV, str(graine))
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, str(tmp_path / "vivant"))
    seme = tc.profil_de_travail()
    assert seme == str(tmp_path / "vivant")
    return tmp_path / "vivant"


# ---------- les deux sites copieurs lisent le vivant ----------

async def test_la_recherche_copie_le_profil_vivant_et_non_la_graine(
        vivant, monkeypatch):
    """La recherche est le gros consommateur : une graine morte y rendrait des
    prix compagnie étiquetés « agence »."""
    _brancher(monkeypatch)
    sources = _espionner_la_copie(monkeypatch)
    await ffp.fl_pw.fetch_with_playwright("https://x/search?tfs=A")
    assert sources == [str(vivant)], (
        "la recherche copie un profil que le gardien n'entretient pas")


async def test_le_panneau_copie_le_profil_vivant_et_non_la_graine(
        vivant, monkeypatch):
    """Le panneau lit les treize vendeurs, dont les tarifs OTA cherchés : ce
    sont eux qui disparaissent quand la session du profil copié est morte."""
    _brancher(monkeypatch)
    sources = _espionner_la_copie(monkeypatch)
    await bp.fetch_html_async("https://x/booking", ".prete")
    assert sources == [str(vivant)], (
        "le panneau copie un profil que le gardien n'entretient pas")


# ---------- le verrou : partagé, tenu pendant la copie, relâché après ----------

async def test_la_copie_du_vivant_se_fait_sous_verrou_partage(
        vivant, monkeypatch):
    """L'invariante qui empêche l'instantané déchiré — la panne du
    2026-10-18, qui a faussé trois diagnostics.

    Deux constats distincts, et le second compte autant que le premier : le
    verrou est tenu PENDANT la copie, et il est déjà relâché quand Firefox
    s'ouvre. Le tenir pendant toute la passe garerait le gardien derrière
    chaque worker — son exclusif est non bloquant, il se rabattrait sur la
    graine à chaque frontière.
    """
    exclusif_pendant_la_copie = []
    exclusif_au_lancement = []

    def pendant(src):
        with tc.verrou_profil(src, exclusif=True, bloquant=False) as pris:
            exclusif_pendant_la_copie.append(pris)

    def au_lancement(travail):
        with tc.verrou_profil(str(vivant), exclusif=True,
                              bloquant=False) as pris:
            exclusif_au_lancement.append(pris)

    _brancher(monkeypatch, au_lancement=au_lancement)
    _espionner_la_copie(monkeypatch, pendant=pendant)
    await bp.fetch_html_async("https://x/booking", ".prete")
    assert exclusif_pendant_la_copie == [False], (
        "la copie se fait à découvert : Firefox peut écrire dedans")
    assert exclusif_au_lancement == [True], (
        "le verrou survit à la copie : le gardien se rabattrait sur la graine")
    with tc.verrou_profil(str(vivant), exclusif=True, bloquant=False) as apres:
        assert apres is True, "le verrou n'est pas relâché à la sortie"


async def test_deux_workers_copient_en_meme_temps(vivant, monkeypatch):
    """Le verrou est PARTAGÉ : deux copies simultanées ne se gênent pas.

    Le premier worker est représenté par son verrou partagé, tenu pendant que
    le second copie. La copie est SYNCHRONE : deux tâches de la même boucle ne
    s'entrelacent pas DEDANS, donc c'est bien le verrou — et non
    l'entrelacement — qui est en cause ici. Un exclusif ferait attendre le
    second jusqu'à la sortie du premier, et un worker n'a pas de repli : la
    borne de `wait_for` est ce qui distingue « attend » de « attend pour
    toujours ».
    """
    _brancher(monkeypatch)
    sources = _espionner_la_copie(monkeypatch)

    async def un_worker():
        async with tc.contexte_connecte(str(vivant)):
            pass

    async with tc.verrou_profil_async(str(vivant), exclusif=False) as premier:
        assert premier is True
        await asyncio.wait_for(un_worker(), timeout=5)
    assert sources == [str(vivant)]


async def test_un_worker_attend_le_verrou_au_lieu_d_echouer(vivant, monkeypatch):
    """Un worker ATTEND, là où le gardien refuse d'attendre.

    Le gardien prend son exclusif non bloquant parce qu'un run entier se
    garerait derrière un `check_profil` lancé à la main, et qu'il a un vrai
    repli. Un worker n'a aucun repli et rien d'autre à faire : échouer lui
    coûterait l'offre, alors que le tenant est soit le gardien (moins d'une
    seconde), soit un `check_profil` (quelques secondes).

    La pause ne sert qu'à rendre le « il attend » lisible ; ce qui tue un
    verrou devenu non bloquant est l'`await` final, qui ré-émettrait son refus.
    """
    _brancher(monkeypatch)
    sources = _espionner_la_copie(monkeypatch)

    async def un_worker():
        async with tc.contexte_connecte(str(vivant)):
            pass

    async with tc.verrou_profil_async(str(vivant), exclusif=True) as tenu:
        assert tenu is True
        tache = asyncio.create_task(un_worker())
        await asyncio.sleep(0.05)
        assert not tache.done(), "le worker a renoncé au lieu d'attendre"
        assert sources == [], "il a copié pendant que l'exclusif était tenu"
    # Relâché : le worker reprend de lui-même, sans que rien n'ait levé.
    await asyncio.wait_for(tache, timeout=5)
    assert sources == [str(vivant)]


async def test_un_contexte_anonyme_ne_prend_aucun_verrou(monkeypatch):
    """`contexte_connecte(None)` reste le repli anonyme du panneau.

    Il n'y a aucun profil à protéger, donc rien à verrouiller — et un verrou
    pris là ferait attendre un worker, ou le gardien, pour un répertoire vide.
    """
    _brancher(monkeypatch)
    pris = []
    for nom in ("verrou_profil", "verrou_profil_async"):
        reel = getattr(tc, nom)

        def porte(chemin, *, _reel=reel, _nom=nom, **kw):
            pris.append((_nom, chemin))
            return _reel(chemin, **kw)

        monkeypatch.setattr(tc, nom, porte)
    async with tc.contexte_connecte(None):
        pass
    assert pris == [], "un contexte anonyme verrouille un profil qui n'existe pas"
    assert not os.path.lexists(tc.chemin_profil_vivant() + ".verrou"), (
        "un fichier de verrou est apparu à côté d'un profil jamais ouvert")


async def test_sans_graine_utilisable_le_panneau_reste_anonyme(
        monkeypatch, capsys):
    """`profil_de_travail()` rend `None` exactement quand
    `raison_profil_inutilisable()` parle : `_choisir_profil` le tolère.

    C'est la seule des trois voies qui se rabatte volontairement en anonyme —
    la recherche REFUSE, et le gardien lève. Le site du panneau doit donc lire
    le vivant SANS perdre ce repli : un `os.environ[...]` direct y lèverait un
    `KeyError`, et un profil absent est un réglage, pas une panne.
    """
    monkeypatch.delenv(tc.PROFIL_ENV)
    monkeypatch.setattr(bp, "_profil_non_configure_warned", False)
    _brancher(monkeypatch)
    sources = _espionner_la_copie(monkeypatch)
    html = await bp.fetch_html_async("https://x/booking", ".prete")
    assert html == "<html></html>"
    assert sources == [], "un panneau anonyme ne copie rien"
    sortie = capsys.readouterr().out
    assert "profil:absent" in sortie and tc.PROFIL_ENV in sortie, (
        "la dégradation en anonyme doit se dire, et nommer son remède")


async def test_un_verrou_non_tenu_n_autorise_pas_la_copie(vivant, monkeypatch):
    """`verrou_profil_async` rend `False` et exécute QUAND MÊME son corps.

    Le verrou de la copie est bloquant, donc `False` n'arrive pas aujourd'hui.
    Le jour où quelqu'un le passerait en non bloquant, ignorer la valeur rendue
    ferait copier à découvert en silence — exactement la faute que ce dépôt a
    déjà commise sur cette branche.
    """
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def jamais_pris(chemin, **kw):
        yield False

    _brancher(monkeypatch)
    sources = _espionner_la_copie(monkeypatch)
    monkeypatch.setattr(tc, "verrou_profil_async", jamais_pris)
    with pytest.raises(RuntimeError) as capture:
        async with tc.contexte_connecte(str(vivant)):
            pass
    assert tc.PROFIL_VIVANT_ENV in str(capture.value), "l'alarme nomme son remède"
    assert sources == [], "copié sans verrou"
