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

import asyncio
import csv
import os
import sys
import threading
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


async def test_un_ressemis_depuis_une_graine_deja_sterile_ne_se_repete_pas(
        monkeypatch, graine):
    """Le ressemis de la PREMIÈRE frontière est démontrablement sans effet, et
    la répétition coûte des chargements.

    `profil_de_travail` vient de dériver le vivant de la graine, la sonde trouve
    CETTE session morte, et le code ressème depuis la MÊME graine inchangée
    avant de re-sonder : la copie ne peut pas changer le verdict. Le vrai coût
    est la généralisation — dans un run dont la graine a expiré, CHAQUE
    frontière payait deux sondes, jusqu'à ~14 chargements de plus face au budget
    de 250 (`charge.BUDGET_PAR_RUN`), le seul dispositif qui ait vu venir le
    bridage du 2026-10-18. « Une sonde de plus, assumée et bornée » n'a pas de
    borne quand sa condition est vraie à toutes les frontières.

    Ce qui RESTE : le premier verdict mort ressème toujours, parce que c'est le
    remède au profil déchiré que la table des risques prescrit. Ce qui part est
    la répétition, qui ne peut rien guérir — après un ressemis, le vivant EST la
    graine.
    """
    evenements = []
    modes = _sondes(monkeypatch, MORTE, evenements=evenements)
    semis = _mouchard_semis(monkeypatch, evenements)

    assert await ffp.controler_session("les tronçons") == prix.COMPAGNIE
    assert len(semis) == 1, (
        "la première mort doit ressemer : c'est le remède au profil déchiré")
    assert modes == [True, True]

    assert await ffp.controler_session("la recherche Google") == prix.COMPAGNIE

    assert len(semis) == 1, (
        "la deuxième frontière a ressemé depuis la MÊME graine inchangée, dont "
        "la sonde vient de constater la session morte")
    assert modes == [True, True, True], (
        "une sonde de plus qui ne peut rien changer, sur un compte bridé")
    assert evenements == ["sonde", "semis", "sonde", "sonde"]
    assert _journal()[-1]["verdict"] == prix.COMPAGNIE, (
        "le verdict constaté doit être noté, ressemis ou pas")


def test_la_sterilite_du_ressemis_ne_fuit_pas_d_un_test_a_l_autre():
    """Le garde de l'invariante que `conftest` pose, sur le patron du garde des
    profils frères.

    `_ressemis_sterile` est un état de PROCESS : un test qui le retient ferait
    sauter le ressemis des suivants, et la suite deviendrait verte par ORDRE DE
    COLLECTE — ce qui est arrivé pour de vrai dans ce dépôt. Ce test est placé
    APRÈS celui qui le pose (une frontière dont le ressemis n'a PAS rendu la
    session vivante), et pytest exécute un fichier dans l'ordre : sans la remise
    à zéro de la fixture, il lit la valeur du test précédent.
    """
    assert ffp._ressemis_sterile is None, (
        "la stérilité d'un ressemis a fuité du test précédent. → remets "
        "`_ressemis_sterile` à zéro dans la fixture autouse de "
        "`tests/conftest.py`")


async def test_une_graine_retouchee_redonne_droit_au_ressemis(
        monkeypatch, graine):
    """La stérilité porte sur UNE graine, pas sur le run : quand le
    propriétaire se reconnecte et recopie, c'est une autre session, donc un
    autre essai. Sans cela, le remède resterait fermé jusqu'à la fin du run
    alors que la cause vient d'être corrigée."""
    modes = _sondes(monkeypatch, MORTE, MORTE, MORTE, VIVANTE)
    semis = _mouchard_semis(monkeypatch)

    assert await ffp.controler_session("les tronçons") == prix.COMPAGNIE
    assert len(semis) == 1

    avant = tc.fraicheur_graine(str(graine))
    (graine / "prefs.js").write_text("// la session recopiée à la main\n")
    assert tc.fraicheur_graine(str(graine)) > avant, (
        "la graine n'a pas bougé : ce test ne teste rien")

    assert await ffp.controler_session("la recherche Google") == prix.OTA

    assert len(semis) == 2, "une graine neuve n'a pas redonné droit au ressemis"
    assert modes == [True, True, True, True]


async def test_un_ressemis_reussi_rouvre_le_droit_au_remede(monkeypatch, graine):
    """La stérilité se retient sur un ÉCHEC et s'oublie sur une réussite.

    Un ressemis qui a rendu la session vivante ne dit rien de la mort suivante :
    Firefox a écrit dans le vivant depuis, et c'est précisément le cas que la
    table des risques couvre (« Firefox meurt en cours d'écriture → profil
    déchiré → remède : ressemis »). Le garder fermé pour tout le reste du run
    retirerait le seul effet que ce correctif promettait de préserver.
    """
    modes = _sondes(monkeypatch, MORTE, VIVANTE, MORTE, VIVANTE)
    semis = _mouchard_semis(monkeypatch)

    assert await ffp.controler_session("les tronçons") == prix.OTA
    assert len(semis) == 1

    assert await ffp.controler_session("la recherche Google") == prix.OTA

    assert len(semis) == 2, (
        "un ressemis RÉUSSI a fermé le remède du profil déchiré pour la suite "
        "du run")
    assert modes == [True, True, True, True]


# ---------- le verrou pris : la graine, jamais `compagnie` ----------

@pytest.mark.timeout(10)
async def test_un_verrou_pris_sonde_par_copie_et_ne_declare_jamais_compagnie(
        monkeypatch, capsys, graine):
    """Une fausse alarme vaut une journée de cache empoisonné et des lignes de
    CSV fausses pour toujours.

    C'est aussi le test qui garde R1 contre le correctif voisin : le non
    bloquant reste la règle quand le vivant est À JOUR (semé juste avant ici),
    et une attente devenue inconditionnelle FIGERAIT ce test — il tient le
    verrou dans le fil même qui attend. D'où le `timeout`, sur le précédent de
    la tâche 1 : une marque ciblée, jamais un réglage global, pour qu'une faute
    donne une ligne rouge bornée au lieu d'un job qui ne rend pas la main.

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


def _frontiere_dans_un_fil(phase: str):
    """Lance `controler_session(phase)` dans un FIL, et rend (fil, fini, résultat).

    Dans un fil, parce que ces tests tiennent le verrou de façon synchrone : une
    frontière qui attend l'exclusif depuis le fil du test figerait le test au
    lieu de le faire échouer. L'exception est CAPTURÉE et non masquée — le test
    la lit comme un résultat.
    """
    fini = threading.Event()
    resultat: list = []

    def frontiere():
        try:
            resultat.append(asyncio.run(ffp.controler_session(phase)))
        except BaseException as panne:
            resultat.append(panne)
        finally:
            fini.set()

    fil = threading.Thread(target=frontiere, daemon=True)
    fil.start()
    return fil, fini, resultat


def _frontiere_sous_verrou_tenu(vivant: str, phase: str = "les tronçons"):
    """Tient l'exclusif du vivant, lance la frontière dans un fil, relâche, et
    rend (a-t-elle attendu, résultat).

    La fenêtre de 0,5 s EST la mesure : un repli sur la graine rend en quelques
    millisecondes (une copie de sept fichiers vides, sans verrou), donc une
    frontière qui n'a pas rendu au bout de 0,5 s attend. Une assertion d'ORDRE
    pure ne suffirait pas : essayée ailleurs sur cette branche, la course entre
    fils y laissait survivre la mutation.

    Le fil démarre SOUS le verrou déjà tenu : démarré avant, il sèmerait sans
    contention et le test ne mesurerait plus rien.

    LE FIL EST JOINT DANS UN `finally`, et ce n'est pas du zèle : `monkeypatch`
    défait TOUTES les doublures à la fin du test, celles du navigateur
    comprises, donc un fil encore vivant à ce moment-là atteindrait le VRAI
    Playwright (le trou N2 de la tâche 7). Le verrou étant relâché à la sortie
    du `with`, le fil ne peut plus y être bloqué ; s'il survit quand même, cette
    assertion remplace celle qui l'a précédée — un échec pour un autre, et
    celui-ci est le plus urgent.
    """
    fil = None
    try:
        with tc.verrou_profil(vivant, exclusif=True, bloquant=False) as pris:
            assert pris, "le test doit tenir le verrou, sinon il ne teste rien"
            fil, fini, resultat = _frontiere_dans_un_fil(phase)
            attend_encore = not fini.wait(timeout=0.5)
        assert fini.wait(timeout=15), (
            "la frontière n'a pas abouti après le relâchement du verrou")
        return attend_encore, resultat
    finally:
        if fil is not None:
            fil.join(timeout=30)
            assert not fil.is_alive(), (
                "le fil de la frontière survit au test : les doublures du "
                "navigateur vont être défaites sous lui")


@pytest.mark.timeout(20)
def test_un_vivant_perime_sous_verrou_attend_au_lieu_de_se_rabattre(
        monkeypatch, graine, capsys):
    """Le repli n'est juste que si le vivant est À JOUR avec la graine.

    Deux pannes mesurées à la revue de branche quand il ne l'est pas. Un run
    SANS AUCUN RÉSULTAT : toute la phase qui suit repose sur l'invariante « la
    sonde de frontière a semé avant qu'aucun worker ne tourne » — un worker ne
    sème jamais —, donc un repli sur un vivant non semé fait lever chaque
    recherche et rendre `panel:exception` à chaque panneau. Et une étiquette
    DÉFINITIVE sur le mauvais profil : `declarer_origine` étiquette 24 h de
    cache de prix et pour toujours les CSV sur la foi d'une graine FRAÎCHE,
    alors que les workers copieront un vivant plus ancien. L'arbitrage R2
    chiffrait son coût dans la direction inoffensive (vivant renouvelé depuis) ;
    c'est ici le cas inverse, celui où la règle de fraîcheur voulait ressemer et
    où le verrou l'en a empêché.

    Donc : la frontière ATTEND l'exclusif, borné par la passe de l'autre
    processus (~48 s pour une sonde, jusqu'à ~78 s pour un `check_profil
    --panneau`), prix qu'un worker paie déjà pour la même raison de coût. R1
    n'est pas rouvert : le non bloquant reste la règle quand le vivant est à
    jour, qui est le cas ordinaire — c'est le test voisin
    (`..._sonde_par_copie_...`) qui l'épingle.
    """
    travaux = _firefox_double(monkeypatch, VIVANTE)
    vivant = tc.chemin_profil_vivant()
    assert tc.semis_incomplet(str(graine), vivant), (
        "le vivant doit être périmé, sinon ce test ne teste rien")

    attend_encore, resultat = _frontiere_sous_verrou_tenu(vivant)

    assert attend_encore, (
        "la frontière s'est rabattue au lieu d'attendre : la phase part sur un "
        "vivant non semé, où chaque recherche lèvera")
    assert resultat == [prix.OTA], resultat
    assert not tc.semis_incomplet(str(graine), vivant), (
        "l'attente n'a rien acheté : le vivant n'a pas été semé")
    assert travaux == [vivant], (
        "la sonde a ouvert autre chose que le vivant lui-même")
    assert _journal()[-1]["profil_juge"] == "vivant", (
        "le verdict porte sur la graine alors que les workers liront le vivant")
    sortie = capsys.readouterr().out
    assert "attend" in sortie.lower(), "une attente de ~48 s muette"
    assert "→" in sortie, "l'alarme nomme son remède"


@pytest.mark.timeout(20)
def test_un_semis_interrompu_sous_verrou_attend_aussi(monkeypatch, graine):
    """La SECONDE cause de décalage, celle que la première ne couvre pas.

    Un vivant ABSENT est périmé sur les deux critères à la fois (marque absente
    = graine plus fraîche, entrées absentes = semis incomplet), donc un test
    qui n'exerce que lui laisse survivre un juge qui aurait oublié
    `semis_incomplet` — mesuré : la mutation a survécu à la suite entière. Ici
    la marque est INTACTE et des entrées manquent : exactement la fenêtre que le
    vidage du ressemis ouvre (un processus mort entre le vidage et la copie), et
    le cas « ressemis interrompu suivi d'une contention » que la revue nomme.

    Les deux préconditions sont assertées AVANT le reste, et dans cet ordre :
    sans la première, ce test pourrait passer par la route de la fraîcheur et
    ne prouverait rien de ce qu'il annonce.
    """
    travaux = _firefox_double(monkeypatch, VIVANTE)
    vivant = tc.chemin_profil_vivant()
    tc.semer(str(graine), vivant)
    tc._vider_le_vivant(vivant)             # le ressemis interrompu
    assert tc.graine_plus_fraiche(str(graine), vivant) is False, (
        "la marque a disparu : ce test passerait par la fraîcheur, pas par le "
        "semis incomplet")
    assert tc.semis_incomplet(str(graine), vivant) is True

    attend_encore, resultat = _frontiere_sous_verrou_tenu(vivant)

    assert attend_encore, (
        "la frontière s'est rabattue sur un vivant vidé : chaque recherche de "
        "la phase lèvera faute de profil de travail")
    assert resultat == [prix.OTA], resultat
    assert not tc.semis_incomplet(str(graine), vivant), (
        "l'attente n'a rien acheté : le vivant n'a pas été ressemé")
    assert travaux == [vivant], (
        "la sonde a ouvert autre chose que le vivant lui-même")
    assert _journal()[-1]["profil_juge"] == "vivant"


@pytest.mark.timeout(20)
def test_une_graine_plus_fraiche_sous_verrou_attend_aussi(monkeypatch, graine):
    """LE CAS D'I2 LUI-MÊME : la règle de fraîcheur voulait ressemer, et le
    verrou l'en a empêché.

    Le vivant est COMPLET (le semis n'est pas en cause) mais la graine a bougé
    depuis — le propriétaire s'est reconnecté et a recopié. Un repli jugerait
    cette graine FRAÎCHE et étiquetterait 24 h de cache de prix et pour toujours
    les CSV sur son verdict, alors que les workers copieraient le vivant
    ANCIEN. C'est la direction coûteuse, et c'est celle que l'énoncé de coût de
    R2 omettait. La décision R2 reste bonne : le repli copie bien la graine —
    c'est son DÉCLENCHEMENT qui devait être borné.

    `semis_incomplet` est asserté FAUX d'abord : sans cela ce test passerait par
    l'autre route et ne prouverait rien de ce qu'il annonce.
    """
    travaux = _firefox_double(monkeypatch, VIVANTE)
    vivant = tc.chemin_profil_vivant()
    tc.semer(str(graine), vivant)
    avant = tc.fraicheur_graine(str(graine))
    (graine / "prefs.js").write_text("// la session recopiée à la main\n")
    assert tc.fraicheur_graine(str(graine)) > avant, (
        "la graine n'a pas bougé : rien à ressemer, le test ne teste rien")
    assert tc.semis_incomplet(str(graine), vivant) is False, (
        "le vivant est incomplet : ce test passerait par l'autre route")
    assert tc.graine_plus_fraiche(str(graine), vivant) is True

    attend_encore, resultat = _frontiere_sous_verrou_tenu(vivant)

    assert attend_encore, (
        "la frontière s'est rabattue : son verdict porte sur une graine "
        "fraîche, et les workers liront un vivant plus ancien")
    assert resultat == [prix.OTA], resultat
    assert not tc.graine_plus_fraiche(str(graine), vivant), (
        "l'attente n'a rien acheté : le vivant n'a pas été ressemé")
    assert (Path(vivant) / "prefs.js").read_text() == (
        "// la session recopiée à la main\n"), "le ressemis n'a pas pris"
    assert _journal()[-1]["profil_juge"] == "vivant"


async def test_un_verrou_increable_ne_fait_pas_attendre_mais_dit_ce_qui_manque(
        monkeypatch, graine, capsys):
    """`VerrouIndisponible` a DEUX causes, et l'attente ne vaut que pour une.

    Un verrou TENU se libère à la fin de la passe de l'autre processus ; un
    fichier de verrou qu'on ne peut pas CRÉER ne se libérera jamais, et
    l'attendre appellerait `os.open` sur ce même chemin impossible — donc une
    `OSError` nue qui traverserait les quatorze sites d'appel et tuerait le run,
    exactement la régression de robustesse corrigée un étage plus bas. On se
    rabat, et comme le vivant reste périmé on DIT ce que ce repli ne couvre
    pas : sans cette ligne, I1 et I2 redeviennent silencieux dans le seul cas où
    l'attente ne peut rien.

    Les deux refus sont INJECTÉS (patron de `_mouchard_semis`) : ce qui est sous
    test est la politique de l'appelant, pas la fabrication d'un verrou
    impossible, déjà couverte par `test_gardien`.
    """
    modes = _sondes(monkeypatch, VIVANTE)
    vivant = tc.chemin_profil_vivant()
    assert tc.semis_incomplet(str(graine), vivant), (
        "le vivant doit être périmé, sinon la ligne résiduelle n'a pas lieu")
    attentes = []

    async def attente_observee(chemin):
        attentes.append(chemin)
        return True

    async def refus_de_creation(_phase, _graine):
        raise tc.VerrouIndisponible(
            "fichier de verrou impossible à créer (IsADirectoryError)",
            tenu=False)

    monkeypatch.setattr(ffp, "_attendre_le_verrou_du_vivant", attente_observee)
    monkeypatch.setattr(ffp, "_passe_de_frontiere", refus_de_creation)

    assert await ffp.controler_session("les tronçons") == prix.OTA

    assert attentes == [], (
        "on a attendu un verrou que PERSONNE ne tient : l'attente lèvera la "
        "même OSError et tuera le run")
    assert modes == [False], "le repli n'a pas sondé une copie de la graine"
    assert _journal()[-1]["profil_juge"] == "graine"
    sortie = capsys.readouterr().out
    assert "ne concerne que la graine" in sortie
    assert "pas à jour" in sortie, (
        "le repli se tait sur un vivant périmé : la phase refusera ses "
        "recherches sans que rien ne l'ait dit")
    assert "→" in sortie, "l'alarme nomme son remède"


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

    ET L'ALARME DOIT PARLER À CHAQUE FRONTIÈRE, parce qu'elle passait par
    `detail`, que `_noter_regime` JETTE quand le régime n'a pas changé : le
    propriétaire la lisait à la frontière 1 et plus jamais ensuite, et la ligne
    de journal était indistinguable de « ressemé, toujours mort ». Ce test
    n'exerçait que la PREMIÈRE frontière, donc il n'épinglait que la moitié du
    comportement. Même classe que la panne d'élagage, qui a reçu un `print`
    INCONDITIONNEL pour exactement cette raison : une panne d'entretien n'est
    pas une observation de régime, et la discipline de silence — juste pour le
    régime — l'étouffe.

    La sonde rend MORTE à chaque appel (et non MORTE puis VIVANTE) : le ressemis
    échouant, la seconde URL n'était de toute façon jamais consommée, et il faut
    deux frontières mortes pour exercer la seconde.
    """
    modes = _sondes(monkeypatch, MORTE)
    _mouchard_semis(monkeypatch, refus=OSError("No space left on device"))

    assert await ffp.controler_session("les tronçons") == prix.COMPAGNIE

    assert modes == [True], "aucune sonde de plus : rien n'a été soigné"
    assert prix.origine_courante() == prix.COMPAGNIE
    assert _journal()[-1]["profil_juge"] == "vivant"
    sortie = capsys.readouterr().out
    assert "No space left on device" in sortie, "la panne du remède est muette"
    assert "→" in sortie, "l'alarme nomme son remède"

    assert await ffp.controler_session("la recherche Google") == prix.COMPAGNIE

    seconde = capsys.readouterr().out
    assert "No space left on device" in seconde, (
        "l'alarme est avalée dès la deuxième frontière : le régime n'a pas "
        "changé, donc `_noter_regime` jette son détail")
    assert "→" in seconde, "l'alarme nomme son remède à chaque frontière"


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


async def test_une_navigation_en_panne_ne_s_ecrit_pas_comme_une_session_expiree(
        monkeypatch, graine):
    """Le journal confondait « session expirée » et « on n'a pas pu savoir »,
    sur l'axe même qu'il existe pour mesurer.

    Le code constate TROIS issues (`_VIVANTE`, `_MORTE`, `_INDETERMINEE`, un
    vrai progrès sur la spec) et le journal en reperdait une : un `goto` expiré
    à 45 s et une session réellement morte donnaient la même ligne, donc le même
    « point de mort ». La mesure décisive du projet étant « à charge et à âge
    comparables, OÙ la session meurt », un seul faux point de mort suffit à
    conclure que l'hypothèse est réfutée à tort — ou l'inverse.

    Le RÉGIME, lui, reste `compagnie` dans les deux cas : on n'affirme jamais
    `ota` sans l'avoir constaté, et les écrivains de cache ne connaissent que
    deux origines.
    """
    _sondes(monkeypatch, MORTE, MORTE, TimeoutError("lent"))

    assert await ffp.controler_session("les tronçons") == prix.COMPAGNIE
    assert await ffp.controler_session("la recherche Google") == prix.COMPAGNIE

    expiree, indeterminee = _journal()[-2:]
    assert expiree["phase"] == "les tronçons"
    assert expiree["verdict"] == prix.COMPAGNIE, (
        "une session constatée morte reste le verdict compagnie")
    assert indeterminee["verdict"] != expiree["verdict"], (
        "une navigation en panne et une session expirée écrivent la MÊME "
        "ligne, donc le même point de mort")
    assert indeterminee["verdict"] == js.INDETERMINE
    assert prix.origine_courante() == prix.COMPAGNIE, (
        "le régime déclaré aux écrivains de cache doit rester compagnie")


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
