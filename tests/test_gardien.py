"""Le gardien : les sondes ouvrent le profil vivant au lieu d'en jeter une copie.

Mesuré le 2026-10-21 : Firefox écrit 557 Ko dans le journal du magasin de
cookies pendant UN chargement de page. `contexte_connecte` copie le profil dans
un répertoire temporaire et le supprime à la sortie, donc ces 557 Ko partaient
intégralement à la poubelle — l'architecture rendait le renouvellement
impossible par construction. `contexte_vivant` ouvre le profil vivant
LUI-MÊME ; ces tests défendent les quatre conditions qui le rendent sûr :
zéro copie, verrou exclusif tenu pendant tout le chargement, élagage après la
fermeture seulement, et un refus qui DIT (`VerrouIndisponible`) au lieu de
déclarer une session morte qu'on n'a pas constatée.

Ce que ces tests ne prouvent PAS, et ne peuvent pas prouver : que la session
soit prolongée. Les 557 Ko disent que Firefox écrit, pas que ces écritures
prolongent quoi que ce soit — c'est le journal de frontière, sur de vrais
runs, qui répondra.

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
from scrapers import charge
from scrapers import transport_connecte as tc

VIVANTE = "https://myaccount.google.com/"

# Capturée à la COLLECTE : la doublure autouse de `conftest` remplace
# `_sonder_session` pour chaque test, et c'est la vraie fonction qu'on veut ici
# — notamment pour le test du mot-clé obligatoire, qu'une doublure à `**_`
# rendrait vert sans rien épingler.
_SONDE_REELLE = ffp._sonder_session


class _FauxContexte:
    """Le contexte Playwright, réduit à ce que le gardien en fait."""

    def __init__(self, evenements=None, au_close=None):
        self.ferme = False
        self._evenements = evenements
        self._au_close = au_close

    async def close(self):
        self.ferme = True
        if self._evenements is not None:
            self._evenements.append("close")
        if self._au_close is not None:
            self._au_close()


class _FauxPlaywright:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _brancher(monkeypatch, *, evenements=None, travaux=None, applique=None,
              au_lancement=None, au_close=None):
    """Remplace Playwright et les deux indirections ; rend le faux contexte.

    `au_lancement` est appelé avec le répertoire que Firefox ouvre, à
    l'instant où il l'ouvre : le seul moment où « le verrou est tenu » et
    « les verrous de Firefox ont été retirés » se vérifient pour de vrai.
    """
    ctx = _FauxContexte(evenements, au_close)

    async def faux_lancer(p, travail):
        if travaux is not None:
            travaux.append(travail)
        if evenements is not None:
            evenements.append("lancer")
        if au_lancement is not None:
            au_lancement(travail)
        return ctx

    async def faux_furtif(c):
        if applique is not None:
            applique.append(c)
        if evenements is not None:
            evenements.append("furtif")

    faux = types.ModuleType("playwright.async_api")
    faux.async_playwright = lambda: _FauxPlaywright()
    monkeypatch.setitem(sys.modules, "playwright.async_api", faux)
    monkeypatch.setattr(tc, "_lancer", faux_lancer)
    monkeypatch.setattr(tc, "_appliquer_furtif", faux_furtif)
    return ctx


@pytest.fixture
def vivant(monkeypatch, tmp_path):
    """Une graine minimale et un profil vivant, FRÈRES dans `tmp_path`.

    La graine n'est jamais `tmp_path` lui-même, où le profil vivant est un
    sous-répertoire : semer un parent dans son propre enfant termine, mais par
    un `copytree` qui fabrique un `vivant/vivant` dont le contenu dépend de
    l'ordre de `scandir`. `conftest` pose la même invariante pour toute la
    suite ; cette fixture ne fait que garnir son répertoire.
    """
    graine = tmp_path / "graine"
    graine.mkdir(exist_ok=True)   # cree par `conftest`
    (graine / "prefs.js").write_text("// une entrée copiable, et une suffit\n")
    monkeypatch.setenv(tc.PROFIL_ENV, str(graine))
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, str(tmp_path / "vivant"))
    return tmp_path / "vivant"


# ---------- le gardien : zéro copie, verrou tenu, élagage après ----------

async def test_le_gardien_ouvre_le_profil_vivant_lui_meme(vivant, monkeypatch):
    """Zéro copie : Firefox travaille sur le chemin du profil vivant.

    C'est toute la tâche. Une copie, même semée depuis le vivant, remettrait
    les 557 Ko d'écritures de Google dans un répertoire temporaire supprimé à
    la sortie.
    """
    travaux = []
    ctx = _brancher(monkeypatch, travaux=travaux)
    async with tc.contexte_vivant() as c:
        assert c is ctx
    assert travaux == [tc.chemin_profil_vivant()]
    assert ctx.ferme
    # Le vivant SURVIT à la passe : c'est la différence avec `contexte_connecte`.
    assert (vivant / "prefs.js").is_file()


async def test_le_gardien_compte_son_chargement(vivant, monkeypatch):
    """Le point de comptage unique est dans `contexte_connecte`, que le
    gardien n'emprunte plus : sans cet appel le run perd dix à quatorze
    unités au compteur anti-bridage — le dispositif de sûreté du projet."""
    _brancher(monkeypatch)
    avant = charge.chargements()
    async with tc.contexte_vivant():
        pass
    assert charge.chargements() == avant + 1


async def test_le_gardien_tient_le_verrou_exclusif_pendant_le_chargement(
        vivant, monkeypatch):
    """Un verrou PARTAGÉ laisserait un worker copier le profil pendant que
    Firefox y écrit : la faute qui a falsifié trois diagnostics le 2026-10-18.
    Vérifié à l'instant du lancement, et pas seulement dans le corps."""
    partages = []

    def au_lancement(travail):
        with tc.verrou_profil(travail, exclusif=False, bloquant=False) as pris:
            partages.append(pris)

    _brancher(monkeypatch, au_lancement=au_lancement)
    async with tc.contexte_vivant():
        with tc.verrou_profil(tc.chemin_profil_vivant(), exclusif=False,
                              bloquant=False) as pendant:
            assert pendant is False, "un partagé passe : verrou non exclusif"
    assert partages == [False], "le verrou est tenu DÈS le lancement de Firefox"
    with tc.verrou_profil(tc.chemin_profil_vivant(), exclusif=True,
                          bloquant=False) as apres:
        assert apres is True, "et relâché à la sortie"


async def test_le_gardien_elague_apres_la_fermeture_et_pas_avant(
        vivant, monkeypatch):
    """L'ordre : lancer -> furtif -> corps -> fermeture -> élagage.

    Élaguer pendant que Firefox tourne lui retirerait ses fichiers sous les
    pieds. Le vrai `elaguer` est à l'œuvre ici, pas une doublure : l'ordre se
    lit sur l'effet (le cache est encore là à la fermeture, plus après).
    """
    evenements = []
    applique = []
    cache_a_la_fermeture = []
    cache2 = vivant / "cache2"

    def au_lancement(travail):
        # Ce que Firefox écrit pendant la passe, et que l'élagage reprend.
        os.mkdir(os.path.join(travail, "cache2"))

    ctx = _brancher(
        monkeypatch, evenements=evenements, applique=applique,
        au_lancement=au_lancement,
        au_close=lambda: cache_a_la_fermeture.append(cache2.is_dir()))
    async with tc.contexte_vivant() as c:
        assert c is ctx
        evenements.append("corps")
    assert evenements == ["lancer", "furtif", "corps", "close"]
    # Appliqué AU CONTEXTE, et non à l'instance Playwright : `navigator.webdriver`
    # à `False` est la moitié de ce qui fait apparaître les prix d'agences, et
    # `controler_session` passe `webdriver=False` en dur à `juger`.
    assert applique == [ctx]
    assert cache_a_la_fermeture == [True], "élagué avant la fermeture"
    assert not cache2.exists(), "le gardien n'élague pas"


async def test_un_verrou_pendant_ne_bloque_pas_la_sonde_suivante(
        vivant, monkeypatch):
    """Review Focus 5 : une première passe dont Firefox est mort laisse un
    `.parentlock` ; la seconde doit passer.

    Le profil vivant, contrairement à une copie jetée, garde ce que la passe
    précédente y a laissé. Un `.parentlock` oublié arrêterait toutes les
    suivantes avec « Firefox is already running ».
    """
    restes = []

    def au_lancement(travail):
        restes.append([n for n in tc._VERROUS
                       if os.path.lexists(os.path.join(travail, n))])
        pendant = os.path.join(travail, ".parentlock")
        if not os.path.lexists(pendant):
            # Ce que Firefox laisse en mourant sans fermer : un lien vers
            # « hôte:+pid » qui ne résout nulle part.
            os.symlink("hote:+4242", pendant)

    _brancher(monkeypatch, au_lancement=au_lancement)
    async with tc.contexte_vivant():
        pass
    async with tc.contexte_vivant():
        pass
    assert restes == [[], []], "la seconde passe trouve le verrou de la première"


async def test_une_passe_dont_le_corps_leve_elague_quand_meme(
        vivant, monkeypatch):
    """L'entretien ne dépend pas de la réussite de la passe.

    Le profil vivant RESTE : des caches qu'aucune passe n'élague s'accumulent
    sans borne, alors qu'une copie jetée emportait la question avec elle. Et
    une sonde qui lève (navigation expirée) est le cas ORDINAIRE d'une session
    morte, pas l'exception.
    """
    cache2 = vivant / "cache2"
    _brancher(monkeypatch,
              au_lancement=lambda t: os.mkdir(os.path.join(t, "cache2")))

    async def corps():
        async with tc.contexte_vivant():
            raise OSError("navigation expirée")

    with pytest.raises(OSError):
        await corps()
    assert not cache2.exists(), "les caches d'une passe en échec restent"


async def test_un_elagage_en_panne_ne_detruit_pas_le_verdict_du_corps(
        vivant, monkeypatch, capsys):
    """L'élagage est de l'ENTRETIEN, le corps produit un VERDICT ; une panne du
    premier ne doit pas détruire le second.

    La sonde fait son `return page.url` DANS le `async with`
    (`fast_flights_patch`), donc une exception sortie de la fermeture jette un
    verdict déjà obtenu : `controler_session` la convertirait en `compagnie`,
    soit la fausse alarme que `VerrouIndisponible` existe pour éviter, au prix
    de 24 h de cache de prix étiqueté et de lignes de CSV étiquetées pour
    toujours. Le déclencheur n'est pas exotique : un
    fichier qui disparaît sous `rmtree` suffit, et ce verrou n'exclut pas un
    Firefox lancé à la main par le propriétaire.
    """
    # La marque de semence s'en va pendant la passe : le vrai `elaguer` refuse
    # alors d'élaguer un répertoire dont rien ne prouve qu'il soit à nous.
    _brancher(monkeypatch,
              au_close=lambda: os.remove(str(vivant) + ".semence"))

    async def sonder():
        async with tc.contexte_vivant():
            return VIVANTE          # le verdict, obtenu DANS le `async with`

    assert await sonder() == VIVANTE, "l'entretien a jeté le verdict"
    sortie = capsys.readouterr().out
    assert "élagage" in sortie.lower() and "→" in sortie, (
        "une panne d'entretien muette laisse le profil grossir en silence")


async def test_un_verrou_increable_leve_VerrouIndisponible(vivant, monkeypatch):
    """Review Focus 4 : dire, pour que l'appelant se rabatte — et non
    déclarer `compagnie`, qui étiquette 24 h de cache de prix et des lignes de
    CSV définitives."""
    travaux = []
    _brancher(monkeypatch, travaux=travaux)
    tc.profil_de_travail()      # semé d'abord : c'est le VERROU qu'on casse
    # Un répertoire là où le verrou veut un fichier : `os.open` lève
    # `IsADirectoryError` sans qu'aucun droit n'ait à être trafiqué. Le fichier
    # que le semis vient d'ouvrir cède la place.
    verrou = tc.chemin_profil_vivant() + ".verrou"
    os.remove(verrou)
    os.mkdir(verrou)
    with pytest.raises(tc.VerrouIndisponible) as capture:
        async with tc.contexte_vivant():
            pass
    assert tc.PROFIL_VIVANT_ENV in str(capture.value), "l'alarme nomme son remède"
    assert travaux == [], "Firefox n'a pas été lancé sans verrou"


async def test_un_verrou_tenu_leve_VerrouIndisponible_sans_attendre(
        vivant, monkeypatch):
    """Le verrou est pris NON BLOQUANT : à une frontière de phase aucun worker
    ne tourne, donc un verrou tenu l'est par un autre processus (un
    `check_profil` lancé à la main) et l'attendre garerait le run entier
    derrière lui. Attendre rendrait aussi le repli de l'appelant inatteignable."""
    travaux = []
    _brancher(monkeypatch, travaux=travaux)
    tc.profil_de_travail()

    async def ouvrir():
        async with tc.contexte_vivant():
            pass

    with tc.verrou_profil(tc.chemin_profil_vivant(), exclusif=True) as tenu:
        assert tenu is True
        with pytest.raises(tc.VerrouIndisponible):
            # Borné : un gardien devenu bloquant figerait la suite entière.
            await asyncio.wait_for(ouvrir(), timeout=5)
    assert travaux == [], "Firefox n'a pas été lancé sur un profil verrouillé"


async def test_une_panne_du_corps_n_est_pas_un_verrou_indisponible(
        vivant, monkeypatch):
    """`VerrouIndisponible` dit à l'appelant « rabats-toi sur une copie ». Une
    `OSError` venue du CORPS (disque plein, profil disparu en cours de passe)
    dit tout autre chose, et les confondre ferait d'un disque plein un repli
    silencieux. Le précédent de cette branche : une exception avalée et
    ré-émise par hasard du même type, test resté vert."""
    _brancher(monkeypatch)

    async def corps():
        async with tc.contexte_vivant():
            raise OSError("disque plein")

    with pytest.raises(OSError) as capture:
        await corps()
    assert "verrou" not in str(capture.value).lower()


async def test_le_gardien_sans_graine_utilisable_refuse_et_nomme_le_remede(
        vivant, monkeypatch):
    """Sans graine il n'y a pas de session à constater — et surtout pas de
    `VerrouIndisponible` : celle-ci invite l'appelant à copier la graine, qui
    est précisément ce qui manque. Le repli serait mort-né."""
    travaux = []
    _brancher(monkeypatch, travaux=travaux)
    monkeypatch.delenv(tc.PROFIL_ENV)
    with pytest.raises(RuntimeError) as capture:
        async with tc.contexte_vivant():
            pass
    assert not isinstance(capture.value, tc.VerrouIndisponible)
    assert tc.PROFIL_ENV in str(capture.value), "l'alarme nomme son remède"
    assert travaux == []


# ---------- la sonde à deux chemins ----------

class _Page:
    url = VIVANTE

    def __init__(self, vues):
        self._vues = vues

    async def goto(self, url, **k):
        self._vues["goto"] = url
        self._vues["timeout"] = k.get("timeout")

    async def wait_for_timeout(self, ms):
        self._vues["attente"] = ms


class _Ctx:
    def __init__(self, vues):
        self._vues = vues

    async def new_page(self):
        return _Page(self._vues)


def _faux_contexte(vues, cle):
    """Un gestionnaire de contexte asynchrone qui note qu'on est passé par lui."""

    class Faux:
        def __init__(self, *a):
            vues[cle] = a

        async def __aenter__(self):
            return _Ctx(vues)

        async def __aexit__(self, *a):
            return False

    return Faux


async def test_la_sonde_en_mode_gardien_passe_par_le_contexte_vivant(
        monkeypatch):
    """`gardien=True` : le profil vivant, aucune copie, aucun argument de
    profil — le gardien lit le chemin lui-même."""
    vues = {}
    monkeypatch.setattr(ffp, "contexte_vivant", _faux_contexte(vues, "gardien"))
    monkeypatch.setattr(ffp, "contexte_connecte", _faux_contexte(vues, "copie"))
    assert await _SONDE_REELLE("/graine", gardien=True) == VIVANTE
    assert vues["gardien"] == (), "le gardien se passe de `profil`"
    assert "copie" not in vues, "le mode gardien ne copie rien"
    assert vues["goto"] == "https://myaccount.google.com/"
    assert vues["timeout"] == ffp.NAVIGATION_FIREFOX_MS


async def test_la_sonde_sans_gardien_copie_comme_avant(monkeypatch):
    """Le chemin d'hier reste praticable mot pour mot : c'est le repli quand
    le verrou exclusif n'est pas prenable."""
    vues = {}
    monkeypatch.setattr(ffp, "contexte_vivant", _faux_contexte(vues, "gardien"))
    monkeypatch.setattr(ffp, "contexte_connecte", _faux_contexte(vues, "copie"))
    assert await _SONDE_REELLE("/graine", gardien=False) == VIVANTE
    assert vues["copie"] == ("/graine",)
    assert "gardien" not in vues


async def test_la_sonde_exige_le_mot_cle_gardien():
    """Un défaut laisserait un appelant obtenir en SILENCE le chemin qui jette
    le renouvellement, c'est-à-dire la panne même qu'on corrige."""
    with pytest.raises(TypeError):
        await _SONDE_REELLE("/p")
