"""Le verrou du profil — sans sous-processus, sans Firefox, sans réseau.

`flock` associe le verrou au DESCRIPTEUR et non au processus : deux `open()` du
même fichier dans le même processus se bloquent l'un l'autre, donc ces tests
exercent la vraie exclusion. (`lockf`/`F_SETLK` serait par processus : les
tests passeraient dans le vide.)
"""

import asyncio
import os
import stat

import pytest

from scrapers import transport_connecte as tc


# Borné : sans `LOCK_NB`, le second `flock` attendrait pour toujours.
@pytest.mark.timeout(10)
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


def test_un_slash_final_vise_le_meme_fichier_de_verrou(tmp_path):
    p = tmp_path / "profil"
    p.mkdir()
    with tc.verrou_profil(str(p), exclusif=True):
        with tc.verrou_profil(str(p) + "/", exclusif=True,
                              bloquant=False) as second:
            assert second is False, "même verrou, avec ou sans « / » final"
        assert not list(p.iterdir()), "rien dans le profil"
        assert (tmp_path / "profil.verrou").exists()


def test_le_fichier_de_verrou_est_prive(tmp_path):
    p = str(tmp_path / "profil")
    with tc.verrou_profil(p, exclusif=True):
        mode = stat.S_IMODE(os.stat(p + ".verrou").st_mode)
        assert mode == 0o600


# Borné : si `to_thread` régresse, la boucle se fige dans `flock` et
# `asyncio.wait_for` ne se déclenche pas ; seul le délai de pytest-timeout
# (qui tourne hors de la boucle) rougit au lieu de geler la suite.
@pytest.mark.timeout(10)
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


async def test_le_verrou_async_se_relache_a_la_sortie(tmp_path):
    p = str(tmp_path / "profil")
    async with tc.verrou_profil_async(p, exclusif=True) as pris:
        assert pris is True
    with tc.verrou_profil(p, exclusif=True, bloquant=False) as de_nouveau:
        assert de_nouveau is True


@pytest.mark.timeout(10)
async def test_une_attente_annulee_ne_garde_pas_le_verrou(tmp_path):
    p = str(tmp_path / "profil")

    async def prendre():
        async with tc.verrou_profil_async(p, exclusif=True):
            pass

    with tc.verrou_profil(p, exclusif=True):
        attente = asyncio.create_task(prendre())
        await asyncio.sleep(0.05)
        attente.cancel()
        try:
            await attente
        except asyncio.CancelledError:
            pass
    # Le thread d'acquisition finit par prendre le verrou ; il doit le rendre.
    for _ in range(100):
        with tc.verrou_profil(p, exclusif=True, bloquant=False) as pris:
            if pris:
                return
        await asyncio.sleep(0.02)
    raise AssertionError("le verrou d'une attente annulée est resté tenu")
