"""Le montage : la graine sort d'un cycle de gardien complet octet pour octet
identique.

C'est l'anti-objectif « une suite verte qui ne prouve rien sur la graine »
rendu exécutable. La graine porte la session Google vivante du propriétaire ;
si un chemin de code y écrit, il la perd et se réauthentifie à la main sans
savoir pourquoi. Précédent mesuré : le run du 2026-10-17 a fait passer son
profil préparé de 7 fichiers à 51, et de quelques Mo à 41.

LE PIÈGE que ce fichier évite : une doublure de `_lancer` qui ne fait RIEN
rend ce test vert en ne prouvant rien. Firefox ÉCRIT — c'est toute la prémisse
du projet. La doublure écrit donc pour de vrai dans le répertoire qu'on lui
donne (`_ecrire_comme_firefox`), et `test_la_doublure_...` est le garde du
garde : il échoue si elle cesse d'écrire.

CE QUI ARRÊTE LE RÉSEAU. Une première version de cette phrase disait que
`playwright.async_api` remplacé dans `sys.modules` faisait que « Playwright
n'est jamais importé » : faux, l'import de tête `fast_flights.local_playwright`
importe le vrai Playwright à la collecte (une cinquantaine de modules). Importer
Playwright n'ouvre ni navigateur ni socket ; ce qui arrête le réseau est ceci :
`_lancer` et `_appliquer_furtif` sont remplacés, donc aucun navigateur ne
démarre ; le module factice posé dans `sys.modules` intercepte les imports
DIFFÉRÉS de `contexte_connecte`, `contexte_vivant` et `fetch_html_async`, donc
aucun `async_playwright` réel n'est jamais appelé ; la graine, le profil vivant et le journal vivent dans `tmp_path`
(`conftest`). Aucun fichier de cookies n'est nommé ici.
"""

import hashlib
import os
import sys
import types
from pathlib import Path

import pytest

import fast_flights.local_playwright as fl_pw

import fast_flights_patch as ffp
from scrapers import booking_panel, prix
from scrapers import transport_connecte as tc

VIVANTE = "https://myaccount.google.com/"
MORTE = "https://accounts.google.com/v3/signin/identifier?continue=x"

# Capturée à la COLLECTE : `conftest` remplace `_sonder_session` à chaque test,
# et le montage veut la VRAIE sonde — celle qui passe par `contexte_vivant`.
_SONDE_REELLE = ffp._sonder_session


# ---------- l'instrument : l'empreinte ----------

def _empreinte(racine: Path) -> dict[str, tuple]:
    """Chemin relatif -> (type, mode, taille, sha256, mtime_ns), pour la racine,
    chaque répertoire et chaque fichier ou lien dessous.

    Le `mtime_ns` EST dans l'empreinte, contrairement à ce que le brief de la
    tâche disait : il a été écrit avant le mécanisme de fraîcheur. Le gardien
    décide de ressemer en comparant le `mtime` le plus récent des entrées
    copiables de la graine (`_fraicheur_graine`) : une écriture qui ne touche
    que les dates, contenu identique, changerait donc son comportement. Une
    empreinte sans `mtime` la laisserait passer.

    Ce qu'elle EXCLUT, et c'est porteur : `atime`. Le ressemis LIT la graine, ce
    qui bumpe son `atime` sans l'écrire ; l'inclure rendrait le test instable
    sur le mécanisme même qu'on veut permettre. Elle ne voit pas non plus le
    propriétaire, les xattrs ni `st_ino`, et `os.walk` ne descend pas dans un
    sous-répertoire qui est un lien (consigné pour la revue de branche).

    Les RÉPERTOIRES y sont aussi : un fichier créé puis supprimé, ou un
    répertoire vide ajouté, ne laisse aucun contenu mais bouge le `mtime` du
    répertoire. Un lien est lu sans être suivi.
    """
    racine = Path(racine)
    empreinte = {}

    def noter(chemin: Path) -> None:
        st = os.lstat(chemin)
        rel = str(chemin.relative_to(racine))
        if chemin.is_symlink():
            empreinte[rel] = ("lien", st.st_mode, 0,
                              os.readlink(chemin), st.st_mtime_ns)
        elif chemin.is_dir():
            empreinte[rel] = ("repertoire", st.st_mode, 0, "", st.st_mtime_ns)
        else:
            empreinte[rel] = ("fichier", st.st_mode, st.st_size,
                              hashlib.sha256(chemin.read_bytes()).hexdigest(),
                              st.st_mtime_ns)

    noter(racine)
    for dossier, noms_dossiers, noms_fichiers in os.walk(racine):
        for nom in noms_dossiers + noms_fichiers:
            noter(Path(dossier) / nom)
    return empreinte


def _voisins(graine: Path) -> list[str]:
    """Ce qui traîne À CÔTÉ de la graine : le verrou et la marque de semence
    du vivant vivent à côté du vivant, et jamais à côté de la graine. Un verrou
    ou une marque posé là dirait qu'un chemin traite la graine en vivant."""
    return sorted(p.name for p in graine.parent.iterdir()
                  if p.name.startswith(graine.name))


# ---------- la doublure : Firefox écrit, pour de vrai ----------

def _ecrire_comme_firefox(travail: str, rang: int) -> int:
    """Écrit dans `travail` comme Firefox le fait, et rend les octets écrits.

    Quatre gestes, chacun une façon dont une écriture fautive atteindrait une
    graine : un fichier existant ALLONGÉ (le journal du magasin de session),
    un fichier NEUF dans un sous-répertoire neuf (le stockage), un cache de
    `_HORS_SESSION` (ce que l'élagage doit retirer), et le `.parentlock` que
    Firefox laisse derrière lui. Le contenu change à chaque lancement (`rang`) :
    deux écritures identiques ne se distingueraient pas d'une absence.
    """
    ecrit = 0
    existant = os.path.join(travail, "prefs.js")
    with open(existant, "ab") as f:
        ecrit += f.write(f"// renouvellement de la passe {rang}\n".encode())
    os.makedirs(os.path.join(travail, "storage"), exist_ok=True)
    with open(os.path.join(travail, "storage", f"lancement-{rang}.bin"),
              "wb") as f:
        ecrit += f.write(bytes([rang]) * 4096)
    os.makedirs(os.path.join(travail, "cache2"), exist_ok=True)
    with open(os.path.join(travail, "cache2", f"entree-{rang}"), "wb") as f:
        ecrit += f.write(b"c" * 512)
    with open(os.path.join(travail, ".parentlock"), "wb") as f:
        ecrit += f.write(b"")
    return ecrit


class ScriptEpuise(BaseException):
    """Dérive de `BaseException` à dessein, comme `ReseauInterdit` : la
    production attrape `Exception` (`_constater_session` la ferait passer pour
    une navigation « indéterminée »), et le test rougirait alors sur
    « compagnie != ota », qui désigne le mauvais coupable."""


class _Firefox:
    """Ce que les doublures ont vu : un enregistrement par lancement."""

    def __init__(self, urls):
        self._urls = list(urls)
        self.lancements: list[dict] = []


class _FauxPlaywright:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _installer_firefox(monkeypatch, urls) -> _Firefox:
    """Remplace Playwright et les deux indirections de lancement.

    `urls[i]` est l'URL finale que la page du i-ème lancement rendra ; `None`
    pour un lancement dont l'URL n'importe pas (une recherche, un panneau).
    La VRAIE sonde est remise en place : seul ce chemin passe par
    `contexte_vivant` / `contexte_connecte`, donc par le verrou, la copie,
    l'élagage et le compteur.
    """
    firefox = _Firefox(urls)

    class _Localisateur:
        first = property(lambda self: self)

        async def count(self):
            return 0

        async def wait_for(self, **_):
            pass

        async def all_text_contents(self):
            return ["500 €"]

    class _Page:
        def __init__(self, url):
            self.url = url

        async def goto(self, url, **_):
            pass

        async def wait_for_timeout(self, ms):
            pass

        def locator(self, _sel):
            return _Localisateur()

        async def content(self):
            return "<html><body>panneau</body></html>"

    class _Contexte:
        def __init__(self, rang):
            self._rang = rang

        async def add_cookies(self, _c):
            pass

        async def new_page(self):
            if self._rang >= len(firefox._urls):
                raise ScriptEpuise(
                    f"lancement {self._rang} : le script d'URLs n'en prévoit "
                    f"que {len(firefox._urls)}")
            return _Page(firefox._urls[self._rang])

        async def close(self):
            pass

    async def lancer(p, travail):
        rang = len(firefox.lancements)
        firefox.lancements.append({
            "travail": travail,
            "ecrit": _ecrire_comme_firefox(travail, rang),
        })
        return _Contexte(rang)

    async def furtif(context):
        pass

    class _TimeoutPlaywright(Exception):
        pass

    faux = types.ModuleType("playwright.async_api")
    faux.async_playwright = lambda: _FauxPlaywright()
    faux.TimeoutError = _TimeoutPlaywright
    monkeypatch.setitem(sys.modules, "playwright.async_api", faux)
    monkeypatch.setattr(tc, "_lancer", lancer)
    monkeypatch.setattr(tc, "_appliquer_furtif", furtif)
    monkeypatch.setattr(ffp, "_sonder_session", _SONDE_REELLE)
    return firefox


@pytest.fixture
def graine():
    """La graine isolée par `conftest`, garnie comme un profil préparé : un
    fichier de préférences et un sous-répertoire de stockage, pour que le
    ressemis et la copie aient de quoi copier et que `copytree` y descende."""
    g = Path(os.environ[tc.PROFIL_ENV])
    (g / "prefs.js").write_text("// profil préparé à la main\n")
    (g / "storage").mkdir()
    (g / "storage" / "ancien.bin").write_bytes(b"s" * 2048)
    return g


# ---------- le garde du garde ----------

def test_la_doublure_de_lancement_ecrit_vraiment(tmp_path):
    """Si la doublure cesse d'écrire, le test de montage devient tautologique :
    une graine non touchée sortirait « identique » d'un cycle où rien n'a
    jamais pu l'atteindre. Celui-ci échoue alors, avant lui.

    Il juge la doublure sur un répertoire jetable, avec l'EMPREINTE du montage
    (contenu, répertoires, `mtime`) : une écriture que l'empreinte ne verrait
    pas ne garderait rien.
    """
    cible = tmp_path / "cible"
    cible.mkdir()
    (cible / "prefs.js").write_text("// déjà là\n")
    avant = _empreinte(cible)

    ecrit = _ecrire_comme_firefox(str(cible), 7)

    apres = _empreinte(cible)
    assert ecrit > 0, "la doublure dit n'avoir rien écrit"
    assert apres != avant, "la doublure n'a rien changé au répertoire"
    assert set(apres) - set(avant) >= {
        "storage", "storage/lancement-7.bin", "cache2", ".parentlock"}, (
        "la doublure doit créer des fichiers ET des répertoires")
    assert apres["prefs.js"][3] != avant["prefs.js"][3], (
        "la doublure doit aussi modifier un fichier EXISTANT")
    assert (cible / "storage" / "lancement-7.bin").stat().st_size == 4096


def test_l_empreinte_voit_une_simple_touche_et_un_repertoire_vide(tmp_path):
    """L'instrument lui-même : une empreinte qui ne verrait que le contenu
    laisserait passer une écriture de dates seules (le gardien ressème sur le
    `mtime`) et un répertoire ajouté sans fichier."""
    racine = tmp_path / "r"
    racine.mkdir()
    fichier = racine / "a.txt"
    fichier.write_text("x")
    base = _empreinte(racine)

    os.utime(fichier, ns=(1_000_000_000, 1_000_000_000))
    touche = _empreinte(racine)
    assert touche != base, "une touche sans changement de contenu a échappé"
    assert touche["a.txt"][3] == base["a.txt"][3], "le contenu n'a pas bougé"

    (racine / "vide").mkdir()
    assert "vide" in _empreinte(racine), "un répertoire vide a échappé"


def test_l_empreinte_voit_le_mode_et_lit_un_lien_pendant_sans_le_suivre(tmp_path):
    """Les deux autres promesses de l'empreinte. Le lien pendant est la forme
    du verrou de Firefox : un lien vers `hôte:+pid` qui ne résout nulle part.
    Suivi, il lèverait ; lu, sa cible fait partie de l'empreinte."""
    racine = tmp_path / "r"
    racine.mkdir()
    fichier = racine / "a.txt"
    fichier.write_text("x")
    (racine / ".parentlock").symlink_to("hote:+4242")
    base = _empreinte(racine)
    assert base[".parentlock"][0] == "lien" and base[".parentlock"][3] == "hote:+4242"

    fichier.chmod(0o600)
    apres = _empreinte(racine)
    assert apres["a.txt"][1] != base["a.txt"][1], "un chmod a échappé"
    assert apres["a.txt"][3] == base["a.txt"][3], "le contenu n'a pas bougé"

    (racine / ".parentlock").unlink()
    (racine / ".parentlock").symlink_to("hote:+9999")
    assert _empreinte(racine)[".parentlock"] != base[".parentlock"], (
        "un lien retargeté a échappé")


# ---------- le montage ----------

_URL_RECHERCHE = "https://www.google.com/travel/flights?tfs=abc&hl=en"
_URL_PANNEAU = "https://www.google.com/travel/flights/booking?tfs=abc"


def _recorder_semis(monkeypatch) -> list:
    """Enveloppe le VRAI `semer` de `fast_flights_patch` : il note l'appel et
    sème pour de vrai. Une doublure muette ferait d'un ressemis qui ne ressème
    rien un cycle vert."""
    appels = []
    vrai = ffp.semer

    def semis(graine, vivant):
        appels.append((graine, vivant))
        vrai(graine, vivant)

    monkeypatch.setattr(ffp, "semer", semis)
    return appels


async def test_un_cycle_complet_de_gardien_ne_touche_pas_la_graine(
        graine, monkeypatch):
    """Un run en miniature par les VRAIES fonctions de production : sonde de
    frontière, recherche, sonde de frontière sur une session MORTE (donc
    ressemis, puis re-sonde), lecture de panneau. La graine en sort identique.

    Le ressemis est le moment le plus dangereux — le seul chemin qui lit la
    graine ET écrit un profil — d'où une session morte au milieu. Firefox écrit
    pour de vrai à chaque lancement (`_ecrire_comme_firefox`) : cinq
    lancements, donc cinq écritures qui n'ont aucune raison de laisser la
    graine tranquille si un chemin se trompe de répertoire.
    """
    # lancement:     0         1     2      3         4
    #              sonde 1   recherche  sonde 2   re-sonde  panneau
    firefox = _installer_firefox(
        monkeypatch, [VIVANTE, None, MORTE, VIVANTE, None])
    semis = _recorder_semis(monkeypatch)
    # `patch_fast_flights_timeout` remplace un attribut de MODULE : le
    # monkeypatch le restaure, et la suite ne garde pas notre transport.
    monkeypatch.setattr(fl_pw, "fetch_with_playwright",
                        fl_pw.fetch_with_playwright)
    ffp.patch_fast_flights_timeout()

    vivant = tc.chemin_profil_vivant()
    avant = _empreinte(graine)
    voisins = _voisins(graine)

    assert await ffp.controler_session("les recherches") == prix.OTA, (
        "la première sonde (session vivante) doit déclarer ota")
    # LA PRÉMISSE DU PROJET, observée là où elle est vraie : ce que Firefox
    # écrit pendant une passe survit à la passe. On la lit AVANT le ressemis,
    # parce que le ressemis REMPLACE le vivant (voir la fin du test) : après
    # lui, cette écriture a disparu pour une raison voulue, et cette assertion
    # ne pourrait plus distinguer « le profil survit » de « rien n'a été
    # écrit ».
    assert (Path(vivant) / "storage" / "lancement-0.bin").is_file(), (
        "ce que Firefox écrit dans le profil vivant doit survivre à la passe")
    await fl_pw.fetch_with_playwright(_URL_RECHERCHE)
    assert await ffp.controler_session("les tronçons") == prix.OTA, (
        "morte puis ressemée puis re-sondée vivante : le verdict final est ota")
    await booking_panel.fetch_html_async(_URL_PANNEAU, ".ready")

    # -- le cycle a eu lieu, pour de vrai --
    travaux = [l["travail"] for l in firefox.lancements]
    assert len(travaux) == 5, f"cinq lancements attendus, vu {travaux}"
    assert all(l["ecrit"] > 0 for l in firefox.lancements), (
        "chaque lancement doit avoir écrit : sinon l'égalité finale ne prouve rien")
    # `ffp.semer` n'est appelé QUE par le ressemis d'une session morte ; le
    # semis initial passe par `profil_de_travail`, qui appelle `tc.semer`
    assert len(semis) == 1 and semis[0] == (str(graine), vivant), (
        "la session morte doit ressemer depuis la graine vers le vivant")

    # -- la graine --
    assert _empreinte(graine) == avant, "la graine a été touchée par le cycle"
    assert _voisins(graine) == voisins, (
        "un verrou ou une marque a été posé à côté de la graine")

    # -- qui a ouvert quoi --
    assert [t == vivant for t in travaux] == [True, False, True, True, False], (
        "les sondes ouvrent le vivant LUI-MÊME ; recherche et panneau une copie")
    assert str(graine) not in travaux and os.path.realpath(graine) not in travaux
    for copie in (travaux[1], travaux[4]):
        assert not Path(copie).exists(), "la copie d'un worker est jetée"

    # -- et le vivant a bien reçu ce que Firefox a écrit (la prémisse) --
    present = {p.name for p in (Path(vivant) / "storage").iterdir()}
    assert "lancement-3.bin" in present, (
        "ce que Firefox écrit dans le profil vivant doit y rester")
    assert not {"lancement-1.bin", "lancement-4.bin"} & present, (
        "ce que Firefox écrit dans la copie d'un worker ne doit jamais "
        "remonter dans le vivant")
    # LE RESSEMIS REMPLACE, IL NE FUSIONNE PAS : les écritures des lancements 0
    # et 2 étaient DANS le vivant (asserté plus haut pour le 0) et le ressemis
    # du lancement 3 les emporte. Cette assertion disait l'inverse avant la
    # revue de branche, et c'est elle qui laissait passer le défaut mesuré : un
    # journal de 557 496 octets de la génération précédente survivant à côté
    # des bases neuves — l'état mixte que `copier_profil` refuse de produire
    # sur la graine.
    assert not {"lancement-0.bin", "lancement-2.bin"} & present, (
        "une écriture d'avant le ressemis a survécu : le ressemis a fusionné "
        "au lieu de remplacer")
    assert not (Path(vivant) / "cache2").exists(), (
        "l'élagage retire les caches du vivant après chaque passe")


async def test_le_repli_sur_la_graine_ne_la_touche_pas_non_plus(
        graine, monkeypatch):
    """Le seul chemin où un worker reçoit la GRAINE comme source : l'exclusif
    du vivant est tenu par un autre processus, `controler_session` se rabat sur
    `contexte_connecte(graine)`. C'est là qu'une copie « graine vers graine »
    ou une écriture sans copie atteindrait la session du propriétaire.

    Le verrou est tenu depuis le test par un second descripteur : deux
    `open()` du même fichier s'excluent, y compris dans un processus.
    """
    firefox = _installer_firefox(monkeypatch, [VIVANTE])
    vivant = tc.chemin_profil_vivant()
    # La référence est prise AVANT tout appel de production : un semis qui
    # écrirait dans la graine serait sinon cuit dans la base.
    avant = _empreinte(graine)
    voisins = _voisins(graine)
    # un vivant déjà semé : la sonde échoue au VERROU et non au semis
    tc.semer(str(graine), vivant)

    with tc.verrou_profil(vivant, exclusif=True, bloquant=False) as pris:
        assert pris, "le test doit tenir le verrou, sinon il ne teste pas le repli"
        regime = await ffp.controler_session("les recherches")

    # La graine D'ABORD : une mutation qui la touche doit mourir sur sa
    # propriété, pas sur une assertion de rôle qui la suit.
    assert _empreinte(graine) == avant, "la graine a été touchée par le repli"
    assert _voisins(graine) == voisins, "un verrou ou une marque côté graine"

    assert regime == prix.OTA, "le repli doit juger la graine vivante"
    assert len(firefox.lancements) == 1, "un seul lancement : la copie de la graine"
    travail = firefox.lancements[0]["travail"]
    assert firefox.lancements[0]["ecrit"] > 0, "la doublure doit avoir écrit"
    assert travail not in (str(graine), os.path.realpath(graine), vivant), (
        "Firefox a été lancé sur la graine ou le vivant au lieu d'une copie")
    assert not Path(travail).exists(), "la copie est jetée"
