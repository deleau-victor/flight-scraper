"""Le run doit DIRE qu'il part avec un cache de pages invalidé.

MESURÉ le 2026-11-07. L'empreinte de cache est passée à v3 (la lecture des
chaînes avait changé), ce qui a rendu 219 entrées inutilisables. Le run qui a
suivi a coûté 351 pages contre 183 pour le même travail une fois le cache
reconstruit — le bloc tronçons+panneaux est passé de 166 à 304.

L'annonce de charge savait déjà nommer un préfiltre froid et des hubs
périmés. Elle ne savait pas nommer celui-ci, et c'est le plus coûteux des
trois. Le propriétaire lisait « ~178 pages » avant un run qui en a chargé 351.
"""

import json

import pytest

import cache


def _ecrire(repertoire, nom, version):
    repertoire.mkdir(parents=True, exist_ok=True)
    (repertoire / nom).write_text(json.dumps({
        cache.CLE_VERSION: version, "_o": "ota",
        "cached_at": "2026-11-07T12:00:00", "flights": [],
    }), encoding="utf-8")


@pytest.fixture
def _caches(tmp_path, monkeypatch):
    for attr, nom in (("ROUND_TRIP_CACHE", "round_trip"),
                      ("ONE_WAY_CACHE", "one_way"),
                      ("CALENDAR_CACHE", "calendar")):
        monkeypatch.setattr(cache, attr, str(tmp_path / nom))
    return tmp_path


def test_un_cache_entierement_valide_ne_perime_rien(_caches):
    _ecrire(_caches / "round_trip", "a.json", cache.CACHE_VERSION)
    _ecrire(_caches / "one_way", "b.json", cache.CACHE_VERSION)
    assert cache.entrees_perimees() == 0


def test_les_entrees_d_une_empreinte_ANCIENNE_sont_comptees(_caches):
    """Le cas exact du 2026-11-07 : l'empreinte passe à v3 et tout ce qui
    précède devient illisible — 219 entrées d'un coup."""
    _ecrire(_caches / "round_trip", "a.json", cache.CACHE_VERSION - 1)
    _ecrire(_caches / "round_trip", "b.json", cache.CACHE_VERSION - 1)
    _ecrire(_caches / "one_way", "c.json", cache.CACHE_VERSION)
    assert cache.entrees_perimees() == 2


def test_un_fichier_ILLISIBLE_compte_aussi():
    """Il faudra le recharger comme les autres : ce qui compte est ce que le
    run devra repayer, pas la raison pour laquelle il devra le payer."""
    import tempfile, pathlib

    with tempfile.TemporaryDirectory() as d:
        rep = pathlib.Path(d) / "round_trip"
        rep.mkdir()
        (rep / "casse.json").write_text("{ pas du json", encoding="utf-8")
        import unittest.mock as m
        with m.patch.object(cache, "ROUND_TRIP_CACHE", str(rep)), \
             m.patch.object(cache, "ONE_WAY_CACHE", str(pathlib.Path(d) / "ow")), \
             m.patch.object(cache, "CALENDAR_CACHE", str(pathlib.Path(d) / "cal")):
            assert cache.entrees_perimees() == 1


# ---------------------------------------------------- l'ANNONCE, au site d'appel

def test_l_annonce_NOMME_le_cache_invalide(capsys, monkeypatch):
    import main

    monkeypatch.setattr(cache, "entrees_perimees", lambda: 219)
    main._annoncer_charge(None, ("panneaux",))
    sortie = " ".join(capsys.readouterr().out.split())
    assert "219" in sortie, sortie
    assert "cache" in sortie.lower(), sortie


def test_un_cache_SAIN_n_ajoute_aucune_ligne(capsys, monkeypatch):
    """Même convention que le filet et le plancher : le silence est
    l'information."""
    import main

    monkeypatch.setattr(cache, "entrees_perimees", lambda: 0)
    main._annoncer_charge(None, ("panneaux",))
    assert "ignorée" not in capsys.readouterr().out
