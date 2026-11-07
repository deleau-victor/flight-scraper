"""Quand tout se dégrade d'un coup : couper, effacer, et noter QUAND.

DÉCISION du propriétaire, le 2026-11-07 : « On arrête le run entier, on
supprime le cache de ce que le run vient d'écrire, puis on note l'info de la
date + l'heure à laquelle ça s'est dégradé… on saura quand le run pourra être
ensuite repris, car la dernière fois après le shadow ban, environ 3 à 4 heures
après, j'avais pu relancer des runs sans problème. »

Les trois gestes se tiennent :

  * COUPER, parce que continuer n'écrit plus des prix d'agence mais des prix
    compagnie étiquetés « agence » — et les CSV, eux, n'expirent jamais ;
  * EFFACER ce que ce run a écrit, pour la même raison : une entrée de cache
    écrite pendant la dégradation vaut 24 h de mauvais prix ;
  * NOTER l'heure, parce que c'est elle qui dit quand on peut reprendre.

`charge.py` porte une décision contraire — « le budget AVERTIT, il
n'INTERROMPT jamais » — mais elle vise le COÛT : un run coupé pour cause de
dépense laisse un cache à moitié écrit, ce qui coûte plus cher que de finir.
Ici la cause est la QUALITÉ, et finir produit des données fausses. L'argument
de `charge.py` ne couvre pas ce cas.
"""

import json
from datetime import datetime, timedelta

import pytest

import cache
from scrapers import charge


# ------------------------------------------------- effacer ce que ce run a écrit

@pytest.fixture
def _cache_neuf(tmp_path, monkeypatch):
    for attr, nom in (("ROUND_TRIP_CACHE", "rt"), ("ONE_WAY_CACHE", "ow"),
                      ("CALENDAR_CACHE", "cal")):
        d = tmp_path / nom
        d.mkdir()
        monkeypatch.setattr(cache, attr, str(d))
    monkeypatch.setattr(cache, "_ecrites_par_ce_run", set())
    return tmp_path


def test_oublier_ce_run_efface_CE_QUE_CE_RUN_a_ecrit(_cache_neuf):
    ancienne = _cache_neuf / "rt" / "avant.json"
    ancienne.write_text("{}", encoding="utf-8")
    nouvelle = _cache_neuf / "rt" / "pendant.json"
    cache._ecrire_entree(str(nouvelle), {"flights": []})

    assert cache.oublier_ce_run() == 1
    assert not nouvelle.exists(), "l'entrée du run dégradé doit partir"
    assert ancienne.exists(), "celle d'un run SAIN doit rester"


def test_oublier_ce_run_n_efface_rien_quand_rien_n_a_ete_ecrit(_cache_neuf):
    assert cache.oublier_ce_run() == 0


def test_un_fichier_deja_disparu_ne_fait_pas_echouer_l_effacement(_cache_neuf):
    chemin = _cache_neuf / "rt" / "x.json"
    cache._ecrire_entree(str(chemin), {"flights": []})
    chemin.unlink()
    assert cache.oublier_ce_run() == 0, "il n'y avait plus rien à effacer"


# ------------------------------------------------------ noter QUAND, et jusqu'à quand

def test_la_degradation_note_son_heure_et_celle_de_reprise(tmp_path, monkeypatch):
    monkeypatch.setattr(charge, "FICHIER_DEGRADATION", str(tmp_path / "d.json"))
    note = charge.noter_degradation("fusible : 5 lectures appauvries de suite")

    quand = datetime.fromisoformat(note["quand"])
    reprise = datetime.fromisoformat(note["reprise_possible"])
    assert reprise - quand == timedelta(hours=charge.FENETRE_DE_REPOS_H)
    assert "fusible" in note["raison"]


def test_la_note_SURVIT_au_process(tmp_path, monkeypatch):
    """C'est tout son intérêt : le run qui s'arrête n'est pas celui qui lira
    la note."""
    monkeypatch.setattr(charge, "FICHIER_DEGRADATION", str(tmp_path / "d.json"))
    charge.noter_degradation("régime pauvre")
    relue = charge.derniere_degradation()
    assert relue is not None and relue["raison"] == "régime pauvre"


def test_sans_degradation_passee_il_n_y_a_rien_a_lire(tmp_path, monkeypatch):
    monkeypatch.setattr(charge, "FICHIER_DEGRADATION", str(tmp_path / "rien.json"))
    assert charge.derniere_degradation() is None


def test_une_note_ILLISIBLE_se_lit_comme_absente(tmp_path, monkeypatch):
    """Un fichier corrompu ne doit pas empêcher le prochain run de démarrer :
    on perd l'information, on ne bloque pas l'outil."""
    f = tmp_path / "d.json"
    f.write_text("{ pas du json", encoding="utf-8")
    monkeypatch.setattr(charge, "FICHIER_DEGRADATION", str(f))
    assert charge.derniere_degradation() is None


# ------------------------------------------------------ COUPER, au site d'appel

def test_le_fusible_LEVE_au_lieu_de_laisser_continuer(monkeypatch, capsys):
    """Avant, le fusible cessait de REJOUER mais laissait le run lire des
    panneaux pauvres et écrire leurs prix. Continuer n'écrit plus des prix
    d'agence mais des prix compagnie étiquetés « agence » — et les CSV
    n'expirent jamais."""
    from scrapers import booking_panel as bp

    monkeypatch.setattr(bp, "_echecs_appauvri_consecutifs",
                        bp.SEUIL_FUSIBLE_APPAUVRI)
    monkeypatch.setattr(bp, "_fusible_annonce", False)
    with pytest.raises(charge.RegimeDegrade):
        bp._griller_le_fusible_si_le_regime_a_bascule()


def test_sous_le_seuil_le_fusible_ne_leve_PAS(monkeypatch):
    """Cinq d'affilée, parce qu'à 20 % de tirage pauvre la probabilité que
    cinq lectures échouent MALGRÉ leurs reprises est de l'ordre de 0,8 %^5.
    Lever plus tôt couperait des runs sains."""
    from scrapers import booking_panel as bp

    monkeypatch.setattr(bp, "_echecs_appauvri_consecutifs", 1)
    monkeypatch.setattr(bp, "_fusible_annonce", False)
    bp._griller_le_fusible_si_le_regime_a_bascule()


def test_la_coupure_EFFACE_le_cache_et_NOTE_l_heure(tmp_path, monkeypatch, capsys):
    """Les trois gestes au même endroit : c'est le site d'appel qui les lie,
    et une fonction parfaite jamais appelée ne protège rien."""
    import main

    monkeypatch.setattr(charge, "FICHIER_DEGRADATION", str(tmp_path / "d.json"))
    efface = {"n": 0}
    monkeypatch.setattr(cache, "oublier_ce_run",
                        lambda: efface.__setitem__("n", 7) or 7)

    main._arreter_sur_degradation(charge.RegimeDegrade("régime pauvre"))

    assert efface["n"] == 7, "le cache de ce run doit être effacé"
    note = charge.derniere_degradation()
    assert note is not None and "pauvre" in note["raison"]
    sortie = capsys.readouterr().out
    assert "reprise" in sortie.lower() and str(charge.FENETRE_DE_REPOS_H) in sortie
