"""Les deux outils que le propriétaire lance à la main suivent l'architecture.

Depuis le gardien de session, le run n'ouvre plus la graine mais le profil
VIVANT. `check_profil` doit donc juger le vivant, sans quoi un vert sur la
graine ne prédit plus la session du run : le piège que le registre du
2026-10-10 nomme « le risque résiduel, et il est silencieux » (161 panneaux
appauvris sur 161 lectures le 2026-10-17).

AUCUN test ici ne lance Firefox ni ne charge une page Google : le compte est
déjà passé une fois sous un bridage de volume. Le navigateur est doublé à deux
endroits seulement, `playwright.async_api.async_playwright` (qui ne démarre
rien) et `transport_connecte._lancer` (qui ne rend qu'un contexte factice).
Le verrou, le semis et le profil vivant, eux, sont les vrais, sous `tmp_path`.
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


@pytest.fixture
def graine_et_vivant(tmp_path):
    """Une graine garnie de fichiers de session factices, et le chemin du vivant.

    Le vivant est celui de la fixture autouse du conftest (`tmp_path/vivant`).
    """
    graine = tmp_path / "graine"
    for nom in FICHIERS:
        (graine / nom).write_bytes(b"x")
    return graine, tc.chemin_profil_vivant()


@pytest.fixture
def navigateur(monkeypatch):
    """Double le navigateur ; note chaque répertoire de profil qu'on lui ouvre.

    Une page est « vivante » exactement quand le répertoire ouvert EST le
    profil vivant : le verdict dépend donc de ce qu'on juge, pas d'un script.
    Seule la copie ou l'ouverture directe passent par `_lancer`.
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
        return _ContexteFactice(vivante=(travail == vivant))

    async def sans_furtif(_ctx):
        return None

    monkeypatch.setattr("playwright.async_api.async_playwright",
                        faux_playwright)
    monkeypatch.setattr(tc, "_lancer", lancer)
    monkeypatch.setattr(tc, "_appliquer_furtif", sans_furtif)
    monkeypatch.setattr("sys.argv", ["check_profil.py"])
    return ouvertures


def _vivant_deja_seme():
    """Sème le vivant HORS de tout verrou, comme le ferait un run précédent :
    ainsi un verrou tenu ensuite est la seule cause possible d'un refus."""
    assert tc.profil_de_travail() == tc.chemin_profil_vivant()


def _main_borne(vivant, delai=10):
    """Lance `check_profil.main()` PENDANT que ce test tient le verrou du vivant.

    Dans un fil, avec un délai : un `check_profil` qui attendrait le verrou
    figerait le test entier au lieu de le faire échouer. Le verrou est relâché
    avant de conclure, pour que le fil pendu puisse finir.
    """
    fini = threading.Event()
    resultat = []

    def lancer():
        resultat.append(check_profil.main())
        fini.set()

    with tc.verrou_profil(vivant, exclusif=True, bloquant=False) as pris:
        assert pris, "le test doit tenir le verrou comme le ferait le run"
        fil = threading.Thread(target=lancer, daemon=True)
        fil.start()
        rendu = fini.wait(timeout=delai)
    fil.join(timeout=delai)
    return rendu, (resultat[0] if resultat else None)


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
        graine_et_vivant, navigateur, capsys):
    graine, vivant = graine_et_vivant
    _vivant_deja_seme()
    avant = sorted(os.listdir(graine))
    rendu, code = _main_borne(vivant)
    assert rendu, "check_profil a attendu le verrou au lieu de se rabattre"
    sortie = capsys.readouterr().out
    # L'autre garde n'a PAS parlé : c'est bien le verrou du vivant, et non un
    # semis refusé, qui a déclenché le repli.
    assert "semis refusé" not in sortie, sortie
    assert "déjà tenu" in sortie, sortie
    (ouverture,) = navigateur
    assert ouverture["dir"] not in (vivant, str(graine)), \
        "une copie jetable, ni le vivant tenu par le run ni la graine"
    assert not os.path.exists(ouverture["dir"]), "la copie est jetée"
    assert sorted(os.listdir(graine)) == avant, "la graine reste en lecture seule"
    assert "copie" in sortie, "il doit DIRE qu'il n'a pas renouvelé"
    assert "renouvelé" in sortie
    # La copie n'est pas le vivant : la page factice y est « expirée ».
    assert code == 1


def test_check_profil_ne_bloque_jamais_sur_le_verrou(graine_et_vivant,
                                                     navigateur):
    graine, vivant = graine_et_vivant
    _vivant_deja_seme()
    rendu, _ = _main_borne(vivant)
    assert rendu, "check_profil attend le verrou d'un run : il gèlerait ses workers"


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


def test_copier_profil_dit_que_le_vivant_sera_re_derive(monkeypatch, capsys):
    """Sans cette ligne, le propriétaire recopie sa session et ne comprend
    pas pourquoi rien ne change."""
    # Les chemins réels sont déjà détournés par le conftest : on vérifie, on
    # ne le suppose pas, avant d'écrire quoi que ce soit.
    assert str(copier_profil.CIBLE).startswith(str(copier_profil.SOURCE.parent))
    assert ".mozilla" not in str(copier_profil.SOURCE)
    copier_profil.SOURCE.mkdir()
    for nom in FICHIERS:
        (copier_profil.SOURCE / nom).write_bytes(b"")
    monkeypatch.setattr(copier_profil, "_firefox_tourne", lambda: False)

    assert copier_profil.main() == 0
    sortie = capsys.readouterr().out

    assert tc.chemin_profil_vivant() in sortie
    assert "frontière" in sortie, "il doit dire QUAND, sans quoi rien ne change"
