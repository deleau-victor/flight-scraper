"""Le contrôle de frontière passe au gardien : ressemer AVANT de noter.

`_noter_regime` n'est pas un `print` : il appelle `prix.declarer_origine`, que
les écrivains de cache lisent, et il incrémente un compteur de bascules qui ne
redescend jamais — donc qui refuse le certificat « agence sur tout le run »
pour tout le reste du run. L'étiquette tient 24 h dans le cache de prix
(`CACHE_TTL_HOURS`) et ne s'efface JAMAIS des CSV (`models.origine_prix`).
Noter `compagnie` sur une session morte PUIS ressemer étiquetterait donc une
journée de cache et des lignes de classement définitives au prix compagnie,
imprimerait le remède pour un profil qu'on vient de remplacer, et perdrait le
certificat. D'où l'ordre que ces tests épinglent :

    sonde gardien ─┬─ vivante ─> noter ota
                   └─ morte ──> ressemer depuis la graine ─> RE-sonder
                                ─> noter le verdict FINAL

Et la frontière du refus : seule `VerrouIndisponible` vaut « rabats-toi sur une
copie de la graine ». Les autres `RuntimeError` du cycle de vie du profil
vivant (profil étranger, chemin inutilisable, graine absente) sont des erreurs
de propriété ou de configuration : les rabattre en silence rendrait un verdict
sur autre chose que ce que l'appelant croit.

Aucun test ne touche le réseau, ni un vrai profil Firefox, ni
`~/.config/flight-scraper/` : Playwright et les deux indirections de lancement
sont des doublures (patron de `test_gardien`), la graine et le profil vivant
vivent dans `tmp_path`.
"""

import csv
import os
import sys
import types
from pathlib import Path

import pytest

import fast_flights_patch as ffp
from scrapers import charge, journal_session as js, prix
from scrapers import transport_connecte as tc

VIVANTE = "https://myaccount.google.com/"
MORTE = "https://accounts.google.com/v3/signin/identifier?continue=x"

# Capturée à la COLLECTE : la doublure autouse de `conftest` remplace
# `_sonder_session` pour chaque test, et les tests de coût veulent la VRAIE
# sonde — c'est elle qui ouvre un contexte, donc qui compte un chargement.
_SONDE_REELLE = ffp._sonder_session


@pytest.fixture
def graine():
    """La graine isolée par `conftest` (`PROFIL_ENV`), garnie d'une entrée
    copiable — il en faut une pour que le semis ait quelque chose à copier.

    Le chemin se LIT dans l'environnement au lieu d'être réécrit ici : c'est
    `conftest` qui garantit l'invariante dont ces tests dépendent, à savoir que
    la graine et le profil vivant sont des FRÈRES. Semer un répertoire dans son
    propre enfant termine, mais par un `copytree` dont le résultat dépend de
    l'ordre de `scandir`.
    """
    g = Path(os.environ[tc.PROFIL_ENV])
    (g / "prefs.js").write_text("// une entrée copiable, et une suffit\n")
    return g


def test_la_graine_et_le_profil_vivant_sont_freres_dans_toute_la_suite():
    """Le garde de l'invariante que `conftest` pose, et dont tout ressemis de
    la suite dépend.

    Si la graine CONTIENT le profil vivant, chaque ressemis fait
    `copytree(parent, parent/enfant, dirs_exist_ok=True)` : cela termine, mais
    fabrique un `vivant/vivant` dont le contenu dépend de l'ordre de
    `scandir`. Mesuré en remettant `PROFIL_ENV` sur `tmp_path` : 15
    répertoires de test de `test_bascule_regime` en portaient un, imbriqué
    jusqu'à `vivant/vivant/vivant`, et la copie emportait les caches du test
    et son journal. Inoffensif, mais non déterministe par construction — et ce
    dépôt a déjà été vert par ordre de collecte.

    Un test sans fixture `graine` : il juge l'environnement, pas un semis.
    """
    graine = Path(os.environ[tc.PROFIL_ENV])
    vivant = Path(tc.chemin_profil_vivant())
    assert graine not in vivant.parents, (
        f"« {vivant} » est DANS la graine « {graine} » : tout ressemis de la "
        f"suite devient non déterministe. → pose `PROFIL_ENV` sur un frère du "
        f"profil vivant dans `tests/conftest.py`")
    assert vivant not in graine.parents, (
        f"la graine « {graine} » est dans le profil vivant « {vivant} » : "
        f"l'élagage passerait dans la graine. → même remède")


def _journal() -> list[dict]:
    """Les lignes du journal de frontière (en-tête exclu), ou `[]`."""
    try:
        with open(js.JOURNAL, newline="", encoding="utf-8") as f:
            return [dict(zip(js.COLONNES, r)) for r in list(csv.reader(f))[1:]]
    except OSError:
        return []


def _sondes(monkeypatch, *urls, evenements=None):
    """Remplace la sonde : chaque appel note « sonde » et rend l'URL suivante.

    Le dernier élément se répète ; une exception est levée au lieu d'être
    rendue. Rend la liste des modes (`gardien=`) demandés, dans l'ordre : c'est
    ce qui distingue une sonde de gardien d'une sonde par copie.
    """
    suite = list(urls)
    modes = []

    async def sonde(profil, *, gardien):
        modes.append(gardien)
        if evenements is not None:
            evenements.append("sonde")
        url = suite.pop(0) if len(suite) > 1 else suite[0]
        if isinstance(url, BaseException):
            raise url
        return url

    monkeypatch.setattr(ffp, "_sonder_session", sonde)
    return modes


def _mouchard_semis(monkeypatch, evenements=None, *, refus=None):
    """Enveloppe le VRAI `semer` : il note « semis » et sème pour de vrai.

    Une doublure qui ne sèmerait pas rendrait vert un ressemis qui ne ressème
    rien. `raising=False` : avant l'implémentation, `fast_flights_patch` ne
    consomme pas encore `semer`, et ce qu'on veut voir échouer est l'ORDRE des
    gestes, pas le branchement de la doublure.
    """
    appels = []
    vrai = tc.semer

    def semis(graine, vivant):
        appels.append((graine, vivant))
        if evenements is not None:
            evenements.append("semis")
        if refus is not None:
            raise refus
        vrai(graine, vivant)

    monkeypatch.setattr(ffp, "semer", semis, raising=False)
    return appels


def _mouchard_notation(monkeypatch, evenements):
    """Enveloppe le vrai `_noter_regime` : la notation reste RÉELLE.

    Une doublure muette ferait de l'assertion d'ordre une assertion sur
    elle-même, et laisserait `prix.declarer_origine` hors du test.
    """
    vrai = ffp._noter_regime

    def notation(regime, **kw):
        evenements.append("notation")
        vrai(regime, **kw)

    monkeypatch.setattr(ffp, "_noter_regime", notation)


class _FauxPlaywright:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _firefox_double(monkeypatch, *urls):
    """Double Playwright et les deux indirections de lancement, et rend la
    liste des répertoires que Firefox ouvre.

    La VRAIE sonde est remise en place : seul ce chemin passe par
    `contexte_vivant` / `contexte_connecte`, donc par le verrou, l'élagage et
    le compteur anti-bridage. Chaque page rend l'URL suivante de `urls`.
    """
    suite = list(urls)
    travaux = []

    class _Page:
        def __init__(self):
            self.url = suite.pop(0) if len(suite) > 1 else suite[0]

        async def goto(self, url, **k):
            pass

        async def wait_for_timeout(self, ms):
            pass

    class _Contexte:
        async def new_page(self):
            return _Page()

        async def close(self):
            pass

    async def lancer(p, travail):
        travaux.append(travail)
        return _Contexte()

    async def furtif(context):
        pass

    faux = types.ModuleType("playwright.async_api")
    faux.async_playwright = lambda: _FauxPlaywright()
    monkeypatch.setitem(sys.modules, "playwright.async_api", faux)
    monkeypatch.setattr(tc, "_lancer", lancer)
    monkeypatch.setattr(tc, "_appliquer_furtif", furtif)
    monkeypatch.setattr(ffp, "_sonder_session", _SONDE_REELLE)
    return travaux


# ---------- l'ordre : ressemer, RE-sonder, puis noter ----------

async def test_une_session_morte_ressème_puis_re_sonde_avant_de_noter(
        monkeypatch, capsys, graine):
    """L'ordre est le cœur de la tâche. Noter d'abord étiquetterait une phase
    entière `compagnie` — 24 h dans le cache de prix (`CACHE_TTL_HOURS`) et
    définitivement dans les CSV, via `prix.declarer_origine` que lisent les
    écrivains —, imprimerait le remède pour un profil qu'on vient de remplacer,
    et perdrait le certificat pour tout le reste du run."""
    evenements = []
    modes = _sondes(monkeypatch, MORTE, VIVANTE, evenements=evenements)
    semis = _mouchard_semis(monkeypatch, evenements)
    _mouchard_notation(monkeypatch, evenements)

    assert await ffp.controler_session("les tronçons") == prix.OTA

    assert evenements == ["sonde", "semis", "sonde", "notation"]
    assert prix.origine_courante() == prix.OTA
    assert ffp.basculements() == 0, "le certificat du run est intact"
    assert modes == [True, True], "les deux sondes passent par le gardien"
    assert semis == [(str(graine), tc.chemin_profil_vivant())], (
        "le ressemis part de la graine, vers le profil vivant")
    sortie = capsys.readouterr().out
    assert "EXPIRÉE" not in sortie, "une alarme pour un profil déjà remplacé"
    assert sortie == ""
    assert _journal()[-1]["verdict"] == prix.OTA, "le verdict FINAL, pas le premier"


async def test_les_deux_mortes_annoncent_compagnie_et_nomment_copier_profil(
        monkeypatch, capsys, graine):
    """Le ressemis n'est pas une promesse de session : quand la graine elle-même
    porte une session morte, le verdict est `compagnie` et il le DIT. Une seule
    tentative de ressemis, deux sondes : la frontière ne boucle pas."""
    from check_profil import _REMEDE

    evenements = []
    modes = _sondes(monkeypatch, MORTE, evenements=evenements)
    semis = _mouchard_semis(monkeypatch, evenements)
    _mouchard_notation(monkeypatch, evenements)

    assert await ffp.controler_session("les tronçons") == prix.COMPAGNIE

    assert evenements == ["sonde", "semis", "sonde", "notation"]
    assert len(semis) == 1 and modes == [True, True]
    assert prix.origine_courante() == prix.COMPAGNIE
    sortie = capsys.readouterr().out
    assert "PRIX COMPAGNIE" in sortie and "avant les tronçons" in sortie
    assert _REMEDE in sortie, "un diagnostic sans remède renvoie à l'enquête"
    ligne = _journal()[-1]
    assert (ligne["verdict"], ligne["profil_juge"]) == (prix.COMPAGNIE, "vivant")


async def test_une_frontiere_saine_ne_ressème_rien(monkeypatch, graine):
    """Ressemer à chaque frontière jetterait à chaque fois le renouvellement
    que le gardien existe pour accumuler — et remettrait à zéro l'horloge
    `age_vivant_h` du journal, donc la mesure elle-même."""
    modes = _sondes(monkeypatch, VIVANTE)
    semis = _mouchard_semis(monkeypatch)

    assert await ffp.controler_session("les tronçons") == prix.OTA

    assert semis == [], "une session vivante n'appelle aucun ressemis"
    assert modes == [True], "une seule sonde : le gardien ne coûte rien de plus"


async def test_une_navigation_en_echec_ne_ressème_pas_et_le_dit(
        monkeypatch, capsys, graine):
    """Une sonde qui lève ne CONSTATE rien : la session est indéterminée, pas
    morte. Ressemer là jetterait le renouvellement accumulé et coûterait un
    chargement de plus sur un compte déjà bridé une fois — pour une hypothèse.
    Le ressemis est l'exception assumée à « zéro chargement de plus », et elle
    est assumée pour une session CONSTATÉE morte."""
    modes = _sondes(monkeypatch, TimeoutError("lent"))
    semis = _mouchard_semis(monkeypatch)

    assert await ffp.controler_session("les tronçons") == prix.COMPAGNIE

    assert semis == [] and modes == [True]
    assert "TimeoutError" in capsys.readouterr().out
    assert _journal()[-1]["profil_juge"] == "vivant"


async def test_le_ressemis_rederive_le_vivant_de_la_graine(monkeypatch, graine):
    """« Ressemer depuis la graine » : le contenu du vivant redevient celui de
    la graine, qui est la seule chose dont on sache qu'elle a porté une session."""
    _sondes(monkeypatch, MORTE, VIVANTE)
    vivant = Path(tc.chemin_profil_vivant())
    tc.profil_de_travail()              # le semis initial, avec l'ancien contenu
    (graine / "prefs.js").write_text("// la graine du propriétaire\n")

    assert await ffp.controler_session("les tronçons") == prix.OTA

    assert (vivant / "prefs.js").read_text() == "// la graine du propriétaire\n"


# ---------- le coût : une sonde de plus, et comptée ----------

async def test_le_ressemis_coute_une_sonde_de_plus_et_elle_est_comptee(
        monkeypatch, graine):
    """L'exception assumée à « zéro chargement de plus ».

    Comptée par le compteur anti-bridage, le seul dispositif qui ait vu venir
    le bridage du 2026-10-18 : une sonde de plus qu'il ignorerait rendrait
    son budget faux du mauvais côté, en sous-estimant.
    """
    travaux = _firefox_double(monkeypatch, MORTE, VIVANTE)
    vivant = tc.chemin_profil_vivant()

    avant = charge.chargements()
    assert await ffp.controler_session("les tronçons") == prix.OTA
    assert charge.chargements() == avant + 2
    assert travaux == [vivant, vivant], "les deux sondes ouvrent le vivant"

    # Et la frontière suivante, saine, n'en coûte qu'un : le surcoût est celui
    # du ressemis, pas celui du gardien.
    avant = charge.chargements()
    assert await ffp.controler_session("la recherche Google") == prix.OTA
    assert charge.chargements() == avant + 1


# ---------- le verrou pris : la graine, jamais `compagnie` ----------

async def test_un_verrou_pris_sonde_par_copie_et_ne_declare_jamais_compagnie(
        monkeypatch, capsys, graine):
    """Une fausse alarme vaut une journée de cache empoisonné et des lignes de
    CSV fausses pour toujours.

    Le verrou exclusif est tenu : la copie de la GRAINE est le seul repli
    possible — un verrou PARTAGÉ sur le vivant échouerait pour la même raison,
    donc le repli serait mort-né. Le verdict ne concerne alors que la graine,
    et c'est le journal qui le dit.
    """
    travaux = _firefox_double(monkeypatch, VIVANTE)
    tc.profil_de_travail()          # semé d'abord : c'est le VERROU qu'on prend
    vivant = tc.chemin_profil_vivant()

    with tc.verrou_profil(vivant, exclusif=True) as tenu:
        assert tenu is True, "le verrou n'est pas tenu : le test ne teste rien"
        assert await ffp.controler_session("les tronçons") == prix.OTA

    assert prix.origine_courante() == prix.OTA
    assert ffp.basculements() == 0
    ligne = _journal()[-1]
    assert (ligne["verdict"], ligne["profil_juge"]) == (prix.OTA, "graine")
    assert travaux and vivant not in travaux, (
        "le repli a ouvert le profil vivant, que le verrou protège")
    sortie = capsys.readouterr().out
    assert "graine" in sortie.lower(), "un repli muet passe pour une frontière saine"
    assert "→" in sortie, "l'alarme nomme son remède"
    # Le leveur est neutre ; c'est CET appelant qui dit ce que son repli juge.
    assert "ne concerne que la graine" in sortie, sortie


async def test_un_ressemis_refuse_note_le_mort_constate_sans_juger_la_graine(
        monkeypatch, graine):
    """Le verrou perdu ENTRE la sonde et le ressemis ne se traite pas comme un
    verrou perdu avant la sonde : ici la session du vivant a été CONSTATÉE
    morte, et c'est le vivant que les copieurs liront. Juger la graine à la
    place pourrait déclarer `ota` sur un profil dont on sait la session morte —
    la direction coûteuse, celle qui laisse une étiquette fausse dans des CSV
    qui n'expirent pas. Le remède manque, le constat reste vrai."""
    modes = _sondes(monkeypatch, MORTE, VIVANTE)
    _mouchard_semis(monkeypatch, refus=tc.VerrouIndisponible("tenu ailleurs"))

    assert await ffp.controler_session("les tronçons") == prix.COMPAGNIE

    assert modes == [True], "aucune sonde de plus : la graine n'est pas jugée"
    assert prix.origine_courante() == prix.COMPAGNIE
    assert _journal()[-1]["profil_juge"] == "vivant"


async def test_un_ressemis_en_panne_de_disque_note_le_mort_sans_tuer_le_run(
        monkeypatch, graine, capsys):
    """`semer` lève une `OSError` sur quatre gestes — `copytree` (et
    `shutil.Error`, qui en dérive), `makedirs`, `chmod`, l'écriture de la
    marque. Aucun des quatorze sites d'appel n'enveloppe `controler_session` :
    la laisser sortir tuerait vingt minutes de run sur un compte rationné, et
    la sonde de clôture tourne dans le `rapporter()` GARANTI du bilan de run,
    où elle masquerait l'exception d'origine d'un run déjà en échec.

    Même arbitrage qu'un étage plus bas (`elaguer` dans le `finally` du
    gardien) : le remède manque, le CONSTAT reste vrai, donc on note le
    constat. Le mot de l'ancien code était `except Exception` ; ne rattraper
    que `VerrouIndisponible` serait une régression de robustesse.
    """
    modes = _sondes(monkeypatch, MORTE, VIVANTE)
    _mouchard_semis(monkeypatch, refus=OSError("No space left on device"))

    assert await ffp.controler_session("les tronçons") == prix.COMPAGNIE

    assert modes == [True], "aucune sonde de plus : rien n'a été soigné"
    assert prix.origine_courante() == prix.COMPAGNIE
    assert _journal()[-1]["profil_juge"] == "vivant"
    sortie = capsys.readouterr().out
    assert "No space left on device" in sortie, "la panne du remède est muette"
    assert "→" in sortie, "l'alarme nomme son remède"


async def test_un_ressemis_sur_un_profil_etranger_leve_au_lieu_de_noter(
        monkeypatch, graine):
    """La frontière du refus vaut AUSSI au site du ressemis, et dans l'autre
    sens : `semer` lève un `RuntimeError` nu quand `PROFIL_VIVANT_ENV` désigne
    le profil de quelqu'un d'autre, et un `except Exception` ici en ferait un
    verdict `compagnie` sur une erreur de propriété. Ce qu'on élargit, c'est
    `OSError`, pas « tout »."""
    _sondes(monkeypatch, MORTE, VIVANTE)
    _mouchard_semis(monkeypatch, refus=RuntimeError(
        f"semis refusé : … → pointe {tc.PROFIL_VIVANT_ENV} ailleurs."))

    with pytest.raises(RuntimeError) as capture:
        await ffp.controler_session("les tronçons")

    assert not isinstance(capture.value, tc.VerrouIndisponible)
    assert tc.PROFIL_VIVANT_ENV in str(capture.value)
    assert _journal() == [], "un verdict a été noté sur une erreur de propriété"


async def test_un_profil_etranger_leve_au_lieu_de_se_rabattre(
        monkeypatch, graine, tmp_path):
    """La frontière du refus, sur le VRAI chemin : `PROFIL_VIVANT_ENV` pointé
    sur le profil de quelqu'un d'autre lève un `RuntimeError` NU, et un
    `except RuntimeError` ici en ferait un repli silencieux — donc un verdict
    sur autre chose que ce que l'appelant croit. Une erreur de propriété doit
    rester bruyante."""
    etranger = tmp_path / "le-vrai-firefox"
    etranger.mkdir()
    (etranger / "places.sqlite").write_text("l'historique du propriétaire")
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, str(etranger))
    travaux = _firefox_double(monkeypatch, VIVANTE)

    with pytest.raises(RuntimeError) as capture:
        await ffp.controler_session("les tronçons")

    assert not isinstance(capture.value, tc.VerrouIndisponible)
    assert tc.PROFIL_VIVANT_ENV in str(capture.value), "l'alarme nomme son remède"
    assert travaux == [], "Firefox a été lancé sur un profil étranger"
    assert _journal() == [], "un verdict a été fabriqué sans rien constater"
    assert (etranger / "places.sqlite").is_file(), "l'historique a été élagué"


# ---------- le journal : à chaque frontière, même quand rien ne change ----------

async def test_chaque_frontiere_ecrit_au_journal_meme_quand_rien_ne_change(
        monkeypatch, capsys, graine):
    """Deux frontières saines : la sortie standard reste muette, le journal a
    deux lignes.

    « Un run qui commence riche est silencieux » reste la discipline de la
    sortie standard, et c'est pour cela que le journal existe : sans ligne aux
    frontières saines, l'hypothèse du projet ne pourrait pas perdre.
    """
    _sondes(monkeypatch, VIVANTE)

    for phase in ("les tronçons", "la recherche Google"):
        assert await ffp.controler_session(phase) == prix.OTA

    assert capsys.readouterr().out == ""
    lignes = _journal()
    assert [l["phase"] for l in lignes] == ["les tronçons", "la recherche Google"]
    assert [l["verdict"] for l in lignes] == [prix.OTA, prix.OTA]
    assert [l["profil_juge"] for l in lignes] == ["vivant", "vivant"]


async def test_un_journal_en_panne_ne_fait_pas_tomber_la_frontiere(
        monkeypatch, capsys, graine, tmp_path):
    """Un instrument d'observation qui peut avorter le run qu'il observe est
    pire que pas d'instrument. Il le DIT, en revanche : « zéro ligne » serait
    sinon ambigu entre aucune frontière et un instrument mort."""
    _sondes(monkeypatch, VIVANTE)
    monkeypatch.setattr(js, "JOURNAL", str(tmp_path / "absent" / "j.csv"))

    assert await ffp.controler_session("les tronçons") == prix.OTA

    assert prix.origine_courante() == prix.OTA, "la déclaration d'origine a sauté"
    erreur = capsys.readouterr().err
    assert "journal" in erreur.lower() and "→" in erreur


async def test_sans_graine_utilisable_rien_n_est_consigne(monkeypatch, capsys):
    """`profil_juge` n'a que deux valeurs, et aucune ne décrit « rien n'a été
    ouvert » : inventer une troisième orthographe corromprait en silence la
    colonne d'analyse, et mentir sur l'une des deux serait pire. L'alarme, elle,
    parle fort — ce n'est pas une frontière muette."""
    modes = _sondes(monkeypatch, VIVANTE)
    monkeypatch.delenv(tc.PROFIL_ENV)

    assert await ffp.controler_session("les tronçons") == prix.COMPAGNIE

    assert modes == [], "rien n'a été sondé, donc rien n'a été ouvert"
    assert _journal() == []
    assert tc.PROFIL_ENV in capsys.readouterr().out
