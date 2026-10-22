"""Les deux sites copieurs lisent le profil VIVANT, et le copient sous verrou.

Sans ces tests, le gardien renouvellerait un profil que personne ne lit : les
sondes de frontière entretiennent le vivant, mais les recherches et le panneau
copiaient encore la graine. Un run pouvait donc déclarer « prix d'agences » sur
la foi du vivant pendant que les workers lisaient une graine morte — une
étiquette fausse dans la direction coûteuse, celle qui reste 24 h dans le cache
de prix et POUR TOUJOURS dans les CSV.

Le verrou de la copie est PARTAGÉ, et c'est l'inverse du choix du gardien :
celui-ci refuse d'attendre (un run entier se garerait derrière le verrou d'un
autre processus, et il a un vrai repli), un worker n'a aucun repli et rien
d'autre à faire. Ce qu'il empêche est l'instantané déchiré — un magasin copié
pendant que Firefox y écrit — la faute qui a faussé trois diagnostics le
2026-10-18. Il attend donc, et jusqu'à ~48 s dans le pire cas : une sonde de
frontière tient son exclusif pendant toute sa passe (voir
`_copier_sous_verrou`).

Et un worker ne SÈME jamais, ni ne prend jamais le verrou exclusif : le semis
est le travail de la sonde de frontière, le seul moment où aucun worker ne
tourne et où l'exclusivité est gratuite. Une graine devenue plus fraîche au
milieu d'une phase n'a aucune urgence — le vivant porte toujours une session,
simplement un peu plus ancienne, et la frontière suivante la rafraîchira. La
ressemer là prendrait l'exclusif pendant que des workers copient, donc
offrirait une `VerrouIndisponible` à une recherche, pour rien.

Aucun test ne touche le réseau, ni un vrai profil Firefox, ni
`~/.config/flight-scraper/` : Playwright et les deux indirections de lancement
sont des doublures (patron de `test_transport_connecte`), et la graine comme le
profil vivant vivent dans `tmp_path`.
"""

import asyncio
import os
import shutil
import sys
import time
import types
from pathlib import Path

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


def _rafraichir_la_graine(graine):
    """Rend la graine plus fraîche que le dernier semis, sans attendre l'horloge.

    `_fraicheur_graine` lit le plus récent `mtime_ns` entre le répertoire et ses
    entrées copiables ; un `utime` dans le futur proche suffit, là où réécrire
    un fichier dépendrait de la résolution de l'horloge du système de fichiers.
    """
    futur = time.time_ns() + 10 ** 9
    for chemin in (graine / "prefs.js", graine):
        os.utime(chemin, ns=(futur, futur))


def _marque(vivant):
    """Le contenu et la date de la marque de semence : ce qu'un ressemis change.

    Un semis réécrit la marque par `os.replace`, donc son contenu (la fraîcheur
    lue avant la copie) ET son `mtime` bougent. La lire est la façon
    d'observer un ressemis sans espionner `semer`.
    """
    chemin = str(vivant) + ".semence"
    with open(chemin) as f:
        return f.read(), os.stat(chemin).st_mtime_ns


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

    Le chemin attendu passe par `realpath`, comme la production : la variable
    reçoit le chemin brut (ce que le propriétaire pose), mais comparer à
    `str(tmp_path / "vivant")` rendrait ces tests rouges partout où `TMPDIR`
    est lui-même un lien — une fragilité d'environnement, pas de logique, et
    exactement le genre de test qui casse chez quelqu'un d'autre.
    """
    graine = tmp_path / "graine"
    graine.mkdir(exist_ok=True)   # créé par `conftest`
    (graine / "prefs.js").write_text("// une entrée copiable, et une suffit\n")
    monkeypatch.setenv(tc.PROFIL_ENV, str(graine))
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, str(tmp_path / "vivant"))
    attendu = os.path.realpath(tmp_path / "vivant")
    assert tc.profil_de_travail() == attendu
    return Path(attendu)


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


# ---------- un worker ne sème jamais, et ne prend jamais l'exclusif ----------

def test_un_worker_resout_le_vivant_sans_semer_ni_verrou_exclusif(
        vivant, tmp_path):
    """Une graine plus fraîche au milieu d'une phase ne fait PAS ressemer.

    Le semis appartient à la sonde de frontière, le seul moment où aucun worker
    ne tourne. Ici un autre worker tient son verrou partagé, comme pendant sa
    copie : le chemin semeur prendrait l'exclusif NON BLOQUANT là-dessous, donc
    lèverait `VerrouIndisponible` et tuerait la recherche — alors que le vivant
    est parfaitement utilisable, avec une session simplement un peu plus
    ancienne que la graine.
    """
    _rafraichir_la_graine(tmp_path / "graine")
    assert tc.graine_plus_fraiche(str(tmp_path / "graine"), str(vivant)) is True, (
        "le test ne mesure rien si la graine n'est pas plus fraîche")
    avant = _marque(vivant)
    with tc.verrou_profil(str(vivant), exclusif=False) as pris:
        assert pris is True
        assert tc.profil_de_travail_sans_semis() == str(vivant)
    assert _marque(vivant) == avant, "le worker a ressemé au milieu d'une phase"


def test_un_vivant_absent_fait_lever_le_worker_avec_son_remede(vivant):
    """Impossible en run nominal — la sonde de frontière sème avant toute
    phase — donc c'est une anomalie à DIRE, pas à rattraper en silence (un
    rattrapage ici est précisément le semis qu'on vient d'interdire)."""
    shutil.rmtree(vivant)
    with pytest.raises(RuntimeError) as capture:
        tc.profil_de_travail_sans_semis()
    message = str(capture.value)
    assert tc.PROFIL_VIVANT_ENV in message and "→" in message, (
        "l'alarme nomme son remède")
    assert not vivant.exists(), "le worker a semé"


def test_un_vivant_complet_mais_non_inscriptible_fait_lever_le_worker(vivant):
    """Le juge du chemin vivant est consulté AUSSI par la résolution worker.

    Ce cas-là est le seul qui l'épingle, et le choix n'est pas libre : avec un
    vivant ABSENT ou un chemin pris par un fichier, `semis_incomplet` lève de
    son côté, et le test resterait vert sans le juge — un faux tueur. Il faut
    donc un vivant COMPLET dont le chemin refuse l'écriture : `semis_incomplet`
    passe, et seul le juge peut parler.

    Sans lui, la faute ressort en `PermissionError` nue d'`os.open` sur le
    fichier de verrou que la copie ouvre juste après : pour la recherche une
    `OSError` sans remède, pour le panneau un `panel:exception:PermissionError`
    et une offre perdue.
    """
    mode = os.stat(vivant).st_mode
    # Le verrou se crée À CÔTÉ du profil, mais `raison_vivant_inutilisable`
    # juge le plus proche ancêtre EXISTANT — ici le vivant lui-même, puisqu'il
    # existe. `r-x` : le semis est complet et lisible, seule l'écriture manque.
    os.chmod(vivant, 0o500)
    try:
        assert tc.semis_incomplet(os.environ[tc.PROFIL_ENV], str(vivant)) is False, (
            "le semis doit être COMPLET, sinon c'est l'autre refus qui parle")
        with pytest.raises(RuntimeError) as capture:
            tc.profil_de_travail_sans_semis()
        message = str(capture.value)
        assert tc.PROFIL_VIVANT_ENV in message and "→" in message, (
            "l'alarme nomme son remède")
    finally:
        # Restauré, sans quoi le ménage des `tmp_path` d'anciens runs échoue.
        os.chmod(vivant, mode)


def test_un_vivant_incomplet_fait_lever_le_worker(vivant):
    """Un semis interrompu ne se rattrape pas non plus : il manque une entrée
    copiable, donc une partie de la session, et copier ça rendrait des prix
    compagnie sans que rien ne lève."""
    (vivant / "prefs.js").unlink()
    with pytest.raises(RuntimeError, match="→"):
        tc.profil_de_travail_sans_semis()
    assert not (vivant / "prefs.js").exists(), "le worker a ressemé"


async def test_la_recherche_ne_seme_pas_au_milieu_d_une_phase(
        vivant, monkeypatch, tmp_path):
    """Le SITE, et non la seule résolution : c'est lui qui doit avoir renoncé
    au chemin semeur."""
    _brancher(monkeypatch)
    _espionner_la_copie(monkeypatch)
    _rafraichir_la_graine(tmp_path / "graine")
    avant = _marque(vivant)
    with tc.verrou_profil(str(vivant), exclusif=False) as pris:
        assert pris is True
        await asyncio.wait_for(
            ffp.fl_pw.fetch_with_playwright("https://x/search?tfs=A"),
            timeout=5)
    assert _marque(vivant) == avant, "la recherche a ressemé sous un worker"


async def test_le_panneau_ne_seme_pas_au_milieu_d_une_phase(
        vivant, monkeypatch, tmp_path):
    """Même épingle au second site : le panneau tolère `None`, pas un semis."""
    _brancher(monkeypatch)
    _espionner_la_copie(monkeypatch)
    _rafraichir_la_graine(tmp_path / "graine")
    avant = _marque(vivant)
    with tc.verrou_profil(str(vivant), exclusif=False) as pris:
        assert pris is True
        await asyncio.wait_for(
            bp.fetch_html_async("https://x/booking", ".prete"), timeout=5)
    assert _marque(vivant) == avant, "le panneau a ressemé sous un worker"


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


async def test_un_lien_vers_le_vivant_est_quand_meme_verrouille(
        vivant, monkeypatch, tmp_path):
    """Un faux négatif du prédicat copierait le vivant SANS verrou, en silence.

    Deux fautes distinctes sont épinglées ici d'un coup, et elles ont le même
    symptôme : reconnaître le vivant sans résoudre les liens (le prédicat), et
    verrouiller le chemin REÇU plutôt que le chemin canonique (le verrou). Dans
    le second cas le `flock` tomberait sur « lien.verrou », un fichier que le
    gardien ne regarde pas : un verrou pris qui n'exclut personne.
    """
    lien = tmp_path / "lien-vers-le-vivant"
    lien.symlink_to(vivant)
    exclusif_pendant_la_copie = []

    def pendant(_src):
        # Sondé sur le VRAI chemin : c'est celui que le gardien verrouille.
        with tc.verrou_profil(str(vivant), exclusif=True,
                              bloquant=False) as pris:
            exclusif_pendant_la_copie.append(pris)

    _brancher(monkeypatch)
    sources = _espionner_la_copie(monkeypatch, pendant=pendant)
    async with tc.contexte_connecte(str(lien)):
        pass
    assert sources == [str(lien)], "la copie part bien du chemin reçu"
    assert exclusif_pendant_la_copie == [False], (
        "un second chemin vers le vivant échappe au verrou")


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
    garerait derrière le verrou d'un autre processus, et qu'il a un vrai repli.
    Un worker n'a aucun repli et rien d'autre à faire : échouer lui coûte
    l'offre, donc le chargement de page déjà dépensé sur un compte bridé une
    fois, plus un second pour la refaire.

    La fenêtre d'attente, corrigée : le seul tenant possible est une sonde de
    frontière, et elle tient son exclusif pendant TOUTE sa passe — jusqu'à
    ~48 s (`NAVIGATION_FIREFOX_MS` = 45 s, plus 3 s d'attente de redirection).
    Ce n'est pas « moins d'une seconde », comme l'affirmait la première version
    de ce test. `check_profil` en est un aussi, hors run, et sa fenêtre va
    jusqu'à ~78 s avec `--panneau`. L'attente reste sans borne et muette, assumé : la
    contention est inter-processus seulement, aucune phase de workers ne
    chevauchant une frontière dans un même processus.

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
