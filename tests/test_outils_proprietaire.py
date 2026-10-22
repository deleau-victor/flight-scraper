"""Les deux outils que le propriétaire lance à la main suivent l'architecture.

Depuis le gardien de session, le run n'ouvre plus la graine mais le profil
VIVANT. `check_profil` doit donc juger le vivant, sans quoi un vert sur la
graine ne prédit plus la session du run : le piège que le registre du
2026-10-10 nomme « le risque résiduel, et il est silencieux » (161 panneaux
appauvris sur 161 lectures le 2026-10-17).

AUCUN test ici ne lance Firefox ni ne charge une page Google : le compte est
déjà passé une fois sous un bridage de volume. Les doublures, TOUTES :
`playwright.async_api.async_playwright` (qui ne démarre rien),
`transport_connecte._lancer` (qui ne rend qu'un contexte factice),
`transport_connecte._appliquer_furtif` (sans effet), `sys.argv`,
`copier_profil._firefox_tourne` et, dans quelques tests, des enveloppes
d'observation (`_copier_sous_verrou`, `compter_chargement`, `print`) qui
délèguent au réel. Le verrou, le semis et le profil vivant, eux, sont les
vrais, sous `tmp_path`.
"""

import os
import threading
from contextlib import asynccontextmanager

import pytest

import check_profil
import copier_profil
from copier_profil import FICHIERS
from scrapers import transport_connecte as tc


class _PageFactice:
    def __init__(self, vivante: bool):
        self.url = ("https://myaccount.google.com/" if vivante
                    else "https://accounts.google.com/signin")

    async def goto(self, *_a, **_k):
        return None

    async def wait_for_timeout(self, *_a):
        return None

    async def evaluate(self, *_a):
        return False  # navigator.webdriver : le furtif est actif


class _ContexteFactice:
    def __init__(self, vivante: bool):
        self._vivante = vivante

    async def new_page(self):
        return _PageFactice(self._vivante)

    async def close(self):
        return None


#: Un fichier que SEUL le vivant porte (la graine, elle, n'en a pas) : une page
#: factice est « vivante » exactement quand le profil ouvert le porte. Le
#: verdict dit donc QUEL profil on a jugé : le vivant, ou la graine.
MARQUEUR = "renouvele-par-le-gardien"


@pytest.fixture
def graine_et_vivant(tmp_path):
    """Une graine garnie de fichiers de session factices, et le vivant semé
    HORS de tout verrou (comme après un run précédent), portant `MARQUEUR`.

    Le vivant est celui de la fixture autouse du conftest (`tmp_path/vivant`).
    Semé d'avance : un verrou tenu ensuite est alors la seule cause possible
    d'un refus, pas un semis qui échouerait.
    """
    graine = tmp_path / "graine"
    for nom in FICHIERS:
        (graine / nom).write_bytes(b"x")
    vivant = tc.profil_de_travail()
    assert vivant == tc.chemin_profil_vivant()
    (tmp_path / "vivant" / MARQUEUR).write_bytes(b"x")
    return graine, vivant


@pytest.fixture
def navigateur(monkeypatch):
    """Double le navigateur ; note chaque répertoire de profil qu'on lui ouvre.

    Une page est « vivante » exactement quand le profil ouvert porte
    `MARQUEUR` : le verdict dépend donc de ce qu'on juge, pas d'un script.
    Seules la copie et l'ouverture directe passent par `_lancer`.
    """
    ouvertures: list[dict] = []

    @asynccontextmanager
    async def faux_playwright():
        yield object()

    async def lancer(_p, travail):
        vivant = tc.chemin_profil_vivant()
        # Le verrou est-il tenu PENDANT l'ouverture ? Deux `open()` du même
        # fichier s'excluent même dans un processus : `False` = tenu.
        with tc.verrou_profil(vivant, exclusif=True, bloquant=False) as libre:
            verrou_tenu = not libre
        ouvertures.append({"dir": travail, "verrou_tenu": verrou_tenu})
        return _ContexteFactice(
            vivante=os.path.exists(os.path.join(travail, MARQUEUR)))

    async def sans_furtif(_ctx):
        return None

    monkeypatch.setattr("playwright.async_api.async_playwright",
                        faux_playwright)
    monkeypatch.setattr(tc, "_lancer", lancer)
    monkeypatch.setattr(tc, "_appliquer_furtif", sans_furtif)
    monkeypatch.setattr("sys.argv", ["check_profil.py"])
    return ouvertures


@pytest.fixture
def copie_en_attente(monkeypatch):
    """Un événement levé quand `check_profil` ATTEND le verrou partagé pour copier
    le vivant, et un journal d'ORDRE ; le vrai `_copier_sous_verrou` s'exécute
    ensuite. L'ordre (attente, relâchement, copie terminée) ne dépend pas de
    l'horloge murale : une copie sans verrou finirait avant le relâchement."""
    en_attente = threading.Event()
    journal: list[str] = []
    terminee = threading.Event()
    reel = tc._copier_sous_verrou

    async def observe(profil, cible):
        journal.append("attente")
        en_attente.set()
        resultat = await reel(profil, cible)
        journal.append("copie terminee")
        terminee.set()
        return resultat

    monkeypatch.setattr(tc, "_copier_sous_verrou", observe)
    return en_attente, journal, terminee


def _main_pendant_verrou(vivant, *, exclusif, delai=10, relacher_apres=None,
                         journal=None, terminee=None):
    """Lance `check_profil.main()` PENDANT que ce test tient le verrou du vivant.

    Dans un fil, avec un délai : un `check_profil` qui attendrait ce verrou à tort
    figerait le test entier au lieu de le faire échouer. `relacher_apres` est un
    `Event` : on tient le verrou jusqu'à ce que `check_profil` y soit en attente,
    puis on note « relachement » dans `journal` et on le relâche. Le verrou est
    relâché dans tous les cas avant de conclure, pour que le fil pendu puisse
    finir. Rend (fini, code, fini_avant_relachement).
    """
    fini = threading.Event()
    resultat = []

    def lancer():
        resultat.append(check_profil.main())
        fini.set()

    avant = None
    with tc.verrou_profil(vivant, exclusif=exclusif, bloquant=False) as pris:
        assert pris, "le test doit tenir le verrou comme le ferait le run"
        fil = threading.Thread(target=lancer, daemon=True)
        fil.start()
        if relacher_apres is not None:
            assert relacher_apres.wait(timeout=delai), \
                "check_profil n'a pas atteint la copie sous verrou partagé"
            # Une copie SANS verrou finirait en quelques ms : l'événement la
            # voit tout de suite, sans attendre le délai. Seule une machine
            # chargée de plus de 0,5 s ferait survivre cette mutation.
            assert not terminee.wait(timeout=0.5), \
                "la copie s'est terminée alors que l'exclusif était tenu"
            journal.append("relachement")
        else:
            avant = fini.wait(timeout=delai)
    rendu = fini.wait(timeout=delai)
    fil.join(timeout=delai)
    return rendu, (resultat[0] if resultat else None), avant


def test_check_profil_juge_le_profil_vivant(graine_et_vivant, navigateur,
                                            capsys):
    """Un vert sur la graine qui ne prédit pas la session du run est le piège
    silencieux que le registre du 2026-10-10 nomme « le risque résiduel »."""
    graine, vivant = graine_et_vivant
    code = check_profil.main()
    sortie = capsys.readouterr().out
    # La page n'est « vivante » que si le répertoire ouvert est le vivant :
    # 0 prouve donc que c'est lui qui a été jugé, 1 que c'était autre chose.
    assert code == 0, sortie
    assert [o["dir"] for o in navigateur] == [vivant]
    assert "COPIE" not in sortie, "le repli ne doit pas avoir parlé"
    assert "entretenu" in sortie, "le contraste avec la copie : ici on renouvelle"


def test_check_profil_ouvre_directement_quand_le_verrou_est_libre(
        graine_et_vivant, navigateur):
    graine, vivant = graine_et_vivant
    check_profil.main()
    (ouverture,) = navigateur
    assert ouverture["dir"] == vivant, "ni copie, ni graine : le vivant lui-même"
    assert ouverture["verrou_tenu"], "ouvert à découvert, sans le verrou exclusif"
    # Le profil RESTE : c'est tout l'objet de l'ouverture directe.
    assert os.path.isdir(vivant)


def test_check_profil_se_rabat_sur_une_copie_si_un_run_tient_le_verrou(
        graine_et_vivant, navigateur, copie_en_attente, capsys, monkeypatch):
    """Une sonde de frontière tient l'EXCLUSIF : on attend le partagé, comme un
    worker, et on juge une copie du VIVANT — pas de la graine, qui peut avoir
    expiré ce matin pendant que le gardien entretient le vivant."""
    en_attente, journal, terminee = copie_en_attente
    graine, vivant = graine_et_vivant
    avant = sorted(os.listdir(graine))
    # L'AUTRE garde ne peut pas tirer : le vivant est complet et la graine n'est
    # pas plus fraîche, donc ce n'est pas un semis refusé qui déclenche le repli.
    assert not tc.semis_incomplet(str(graine), vivant)
    assert not tc.graine_plus_fraiche(str(graine), vivant)

    lignes = []
    vrai_print = print

    def print_observe(*a, **k):
        lignes.append((" ".join(map(str, a)), k.get("flush", False)))
        vrai_print(*a, **k)

    # `context()` et NON `undo()` : `undo` défait TOUTES les doublures du test,
    # celles du navigateur comprises. Un fil resté pendu après le relâchement
    # atteindrait alors le vrai Playwright, donc un vrai compte Google.
    with monkeypatch.context() as local:
        local.setattr("builtins.print", print_observe)
        rendu, code, _ = _main_pendant_verrou(
            vivant, exclusif=True, relacher_apres=en_attente, journal=journal,
            terminee=terminee)
    sortie = capsys.readouterr().out
    assert rendu, "check_profil ne s'est jamais terminé"
    assert journal == ["attente", "relachement", "copie terminee"], \
        "la copie doit ATTENDRE le relâchement du verrou exclusif"
    (ouverture,) = navigateur
    assert ouverture["dir"] not in (vivant, str(graine)), \
        "une copie jetable, ni le vivant tenu par le run ni la graine"
    assert not os.path.exists(ouverture["dir"]), "la copie est jetée"
    assert sorted(os.listdir(graine)) == avant, "la graine reste en lecture seule"
    assert "COPIE du profil vivant" in sortie, "il doit DIRE ce qu'il a jugé"
    assert "Rien ne sera renouvelé" in sortie
    # Le message de `contexte_vivant` est écrit pour la sonde de frontière : il
    # prescrit un repli sur la graine et d'attendre « un check_profil », qui est
    # ici l'outil lui-même. Le réémettre contredirait le verdict à une ligne.
    assert "ne concerne que la graine" not in sortie, sortie
    assert "se rabat" not in sortie, "le leveur ne prescrit pas le repli : " + sortie
    assert "déjà tenu" in sortie, "la cause, dite par le leveur : " + sortie
    # Les DEUX fenêtres d'attente, pas un seul ordre de grandeur.
    assert "~48 s" in sortie and "~78 s" in sortie, sortie
    attente = [(t, f) for t, f in lignes if "j'attends" in t]
    assert attente and all(f for _, f in attente), \
        "annonce non vidée : sous redirection elle n'apparaît qu'à la fin"
    # La copie porte le marqueur du vivant : verdict vivant, donc succès. Une
    # copie de la graine, sans marqueur, donnerait « EXPIRÉE » et 1.
    assert code == 0, sortie


def test_le_repli_compte_son_chargement_de_page(graine_et_vivant, navigateur,
                                                copie_en_attente, monkeypatch):
    """Le repli charge une page Google : elle doit passer par le point de
    comptage unique (`contexte_connecte`), le dispositif qui a vu venir le
    bridage du 2026-10-18."""
    en_attente, journal, terminee = copie_en_attente
    graine, vivant = graine_et_vivant
    comptes = []
    monkeypatch.setattr(tc, "compter_chargement",
                        lambda: comptes.append(1) or len(comptes))
    _main_pendant_verrou(vivant, exclusif=True, relacher_apres=en_attente,
                         journal=journal, terminee=terminee)
    assert comptes == [1]


async def test_le_refus_du_verrou_dit_ce_qui_s_est_passe_pas_ce_que_l_appelant_fait(
        graine_et_vivant):
    """Un message de leveur qui parle au nom d'UN appelant ment chez les autres :
    `check_profil` copie le vivant, la sonde de frontière copie la graine."""
    graine, vivant = graine_et_vivant
    with tc.verrou_profil(vivant, exclusif=True) as pris:
        assert pris
        with pytest.raises(tc.VerrouIndisponible) as capture:
            async with tc.contexte_vivant():
                pass
    assert capture.value.tenu is True
    texte = str(capture.value)
    assert "déjà tenu" in texte and "→" in texte
    assert "se rabat" not in texte and "ne concerne que la graine" not in texte


async def test_un_verrou_increable_se_dit_autrement_qu_un_verrou_tenu(
        graine_et_vivant):
    graine, vivant = graine_et_vivant
    os.remove(vivant + ".verrou")
    os.mkdir(vivant + ".verrou")   # un répertoire là où il faut un fichier
    with pytest.raises(tc.VerrouIndisponible) as capture:
        async with tc.contexte_vivant():
            pass
    assert capture.value.tenu is False
    assert "impossible à créer" in str(capture.value)


def test_check_profil_ne_pretend_pas_qu_un_verrou_increable_est_tenu(
        graine_et_vivant, navigateur, capsys):
    """Un verrou impossible à CRÉER n'est tenu par personne : annoncer « tenu par
    un autre processus » et attendre serait faux, et la copie sous partagé
    échouerait pour la même raison. Il faut le remède de la cause réelle."""
    graine, vivant = graine_et_vivant
    os.remove(vivant + ".verrou")
    os.mkdir(vivant + ".verrou")
    assert check_profil.main() == 1
    sortie = capsys.readouterr().out
    assert "impossible à créer" in sortie and "t'appartient" in sortie, sortie
    assert "déjà tenu" not in sortie and "j'attends" not in sortie, sortie
    assert navigateur == [], "rien ouvert, ni vivant ni copie"


def test_check_profil_ne_gele_pas_les_workers_d_un_run(graine_et_vivant,
                                                      navigateur):
    """Les workers tiennent le verrou PARTAGÉ. `check_profil` n'en demande jamais
    l'exclusif en bloquant : il se rabat et copie, sans attendre quiconque."""
    graine, vivant = graine_et_vivant
    _, code, fini_avant = _main_pendant_verrou(vivant, exclusif=False)
    # `fini_avant` : terminé TANT QUE les workers tiennent leur partagé. Lu
    # après le relâchement, un check_profil bloqué paraîtrait avoir fini.
    assert fini_avant, "check_profil attend le verrou d'un run : il gèlerait ses workers"
    assert code == 0
    (ouverture,) = navigateur
    assert ouverture["dir"] != vivant


def test_check_profil_sans_vivant_utilisable_nomme_le_remede_sans_retomber_sur_la_graine(
        tmp_path, navigateur, capsys):
    """Vivant absent, verrou tenu : le semis est refusé, et il n'y a rien à
    copier. On ne juge PAS la graine à la place : le résolveur nomme son remède."""
    graine = tmp_path / "graine"
    for nom in FICHIERS:
        (graine / nom).write_bytes(b"x")
    vivant = tc.chemin_profil_vivant()
    assert not os.path.exists(vivant)
    _, code, fini_avant = _main_pendant_verrou(vivant, exclusif=True)
    sortie = capsys.readouterr().out
    assert fini_avant, "il ne doit pas attendre un verrou pour rien"
    assert code == 1
    assert "relance un run" in sortie, sortie
    assert navigateur == [], "aucun profil ouvert, la graine encore moins"


def test_main_s_en_remet_au_juge_unique_de_la_graine(navigateur, monkeypatch,
                                                    capsys):
    """Une troisième condition ajoutée à `raison_profil_inutilisable` doit
    arrêter `check_profil` avec son remède, pas lui faire échouer une copie."""
    # Seul le PREMIER appel (celui de `main`) refuse : les appels suivants, plus
    # bas dans `contexte_vivant`, ne doivent pas pouvoir porter le message à sa place.
    reponses = iter(["RAISON-DU-JUGE-UNIQUE"])
    monkeypatch.setattr(tc, "raison_profil_inutilisable",
                        lambda: next(reponses, None))
    assert check_profil.main() == 1
    assert "RAISON-DU-JUGE-UNIQUE" in capsys.readouterr().out
    assert navigateur == []


def test_check_profil_ne_recharge_pas_google_si_la_mesure_echoue_apres_l_ouverture(
        graine_et_vivant, navigateur, monkeypatch):
    """Le repli ne vaut que pour un vivant NON OUVERT. Une panne de la mesure,
    même du type du refus de verrou, ne doit pas déclencher une seconde
    ouverture : ce serait une deuxième page chargée sur un compte déjà bridé
    une fois par le volume."""
    graine, vivant = graine_et_vivant

    async def mesure_en_panne(_ctx, _legs=None):
        raise tc.VerrouIndisponible("panne de la mesure, pas du verrou")

    monkeypatch.setattr(check_profil, "_mesurer", mesure_en_panne)
    assert check_profil.main() == 1
    assert [o["dir"] for o in navigateur] == [vivant], \
        "le profil a été rouvert (copie) après une mesure déjà commencée"


def _copier_en_sandbox(monkeypatch, capsys):
    """Lance `copier_profil.main()` sous tmp (le conftest a détourné SOURCE et
    CIBLE ; on le vérifie avant d'écrire quoi que ce soit)."""
    assert str(copier_profil.CIBLE).startswith(str(copier_profil.SOURCE.parent))
    assert ".mozilla" not in str(copier_profil.SOURCE)
    copier_profil.SOURCE.mkdir()
    for nom in FICHIERS:
        (copier_profil.SOURCE / nom).write_bytes(b"")
    monkeypatch.setattr(copier_profil, "_firefox_tourne", lambda: False)
    assert copier_profil.main() == 0
    return capsys.readouterr().out


def test_copier_profil_dit_que_le_vivant_sera_re_derive(monkeypatch, capsys):
    """Sans cette ligne, le propriétaire recopie sa session et ne comprend
    pas pourquoi rien ne change."""
    monkeypatch.setenv(tc.PROFIL_ENV, str(copier_profil.CIBLE))
    sortie = _copier_en_sandbox(monkeypatch, capsys)
    assert tc.chemin_profil_vivant() in sortie
    assert "frontière" in sortie, "il doit dire QUAND, sans quoi rien ne change"
    assert "⚠️" not in sortie, "variable concordante : aucune alerte"


def test_copier_profil_ne_promet_rien_si_la_variable_est_absente(monkeypatch,
                                                                capsys):
    monkeypatch.delenv(tc.PROFIL_ENV, raising=False)
    sortie = _copier_en_sandbox(monkeypatch, capsys)
    assert tc.PROFIL_ENV in sortie and "n'est pas défini" in sortie
    assert f"export {tc.PROFIL_ENV}={copier_profil.CIBLE}" in sortie, \
        "le remède"
    assert "sera re-dérivé" not in sortie, "il ne doit pas promettre un effet"


def test_copier_profil_ne_promet_rien_si_la_variable_designe_un_autre_chemin(
        monkeypatch, capsys, tmp_path):
    ailleurs = tmp_path / "ailleurs"
    monkeypatch.setenv(tc.PROFIL_ENV, str(ailleurs))
    sortie = _copier_en_sandbox(monkeypatch, capsys)
    assert str(ailleurs) in sortie and "ne lira PAS" in sortie
    assert f"pointe {tc.PROFIL_ENV} sur {copier_profil.CIBLE}" in sortie, \
        "le remède"
    assert "sera re-dérivé" not in sortie, "il ne doit pas promettre un effet"


def test_copier_profil_reste_importable_sans_le_transport():
    """L'outil de dernier recours du propriétaire doit copier même si le paquet
    du scraper n'est pas importable : l'import n'est fait qu'où on en a besoin."""
    import subprocess
    import sys
    from pathlib import Path

    racine = Path(__file__).resolve().parent.parent
    code = ("import sys; sys.modules['scrapers.transport_connecte'] = None; "
            "import copier_profil; print('importable')")
    r = subprocess.run([sys.executable, "-c", code], cwd=racine,
                       capture_output=True, text=True, timeout=60)
    assert "importable" in r.stdout, r.stderr
