"""Le journal de frontière : la trace qui laisse l'hypothèse perdre.

Le projet parie que les écritures de cookies d'un chargement de page
prolongent la session Google. Sans trace horodatée aux frontières, ce pari
ne peut qu'être cru. La phrase « le run imprime déjà un verdict à chaque
frontière » était fausse : `_noter_regime` se tait quand le régime n'a pas
changé. Ce journal écrit dans un FICHIER, jamais sur la sortie standard.

Aucun test ne touche le réseau ni un vrai profil : la graine est un
répertoire de `tmp_path`.
"""

import csv
import os
import time

import pytest

from scrapers import charge, journal_session as js
from scrapers.transport_connecte import PROFIL_ENV


def _lire(tmp_path):
    with open(tmp_path / "journal-session.csv", newline="") as f:
        return list(csv.reader(f))


def _lignes(tmp_path):
    return [dict(zip(js.COLONNES, r)) for r in _lire(tmp_path)[1:]]


def test_la_premiere_ligne_est_l_en_tete(tmp_path):
    js.noter("les tronçons", verdict="ota", profil_juge="vivant")
    assert _lire(tmp_path)[0] == list(js.COLONNES)


def test_l_en_tete_n_est_ecrit_qu_une_fois(tmp_path):
    for _ in range(3):
        js.noter("x", verdict="ota", profil_juge="vivant")
    lignes = _lire(tmp_path)
    assert len(lignes) == 4
    assert lignes.count(list(js.COLONNES)) == 1


def test_chaque_frontiere_ecrit_une_ligne_meme_sans_changement(tmp_path):
    """La discipline « un run qui commence riche est silencieux » reste
    intacte sur la sortie standard ; le journal, lui, parle toujours."""
    for phase in ("les tronçons", "la recherche Google"):
        js.noter(phase, verdict="ota", profil_juge="vivant")
    assert len(_lire(tmp_path)) == 3
    assert [l["phase"] for l in _lignes(tmp_path)] == [
        "les tronçons", "la recherche Google"]


def test_la_ligne_porte_verdict_et_profil_juge(tmp_path):
    js.noter("x", verdict="sans-ota", profil_juge="graine")
    ligne = _lignes(tmp_path)[0]
    assert ligne["verdict"] == "sans-ota"
    assert ligne["profil_juge"] == "graine"


def test_la_ligne_porte_les_chargements_cumules(tmp_path):
    """Ce qui démêle la charge du temps — le facteur que la mesure du
    2026-10-21 confondait."""
    charge.compter_chargement()
    charge.compter_chargement()
    js.noter("x", verdict="ota", profil_juge="vivant")
    assert _lignes(tmp_path)[0]["chargements"] == "2"
    charge.compter_chargement()
    js.noter("y", verdict="ota", profil_juge="vivant")
    assert _lignes(tmp_path)[1]["chargements"] == "3"


def test_la_ligne_porte_l_heure_courante(tmp_path):
    avant = time.time()
    js.noter("x", verdict="ota", profil_juge="vivant")
    apres = time.time()
    heure = _lignes(tmp_path)[0]["heure"]
    from datetime import datetime
    t = datetime.fromisoformat(heure).timestamp()
    assert avant - 1 <= t <= apres + 1


def test_la_ligne_porte_l_age_de_la_graine(tmp_path, monkeypatch):
    graine = tmp_path / "graine"
    graine.mkdir()
    il_y_a_3h = time.time() - 3 * 3600
    os.utime(graine, (il_y_a_3h, il_y_a_3h))
    monkeypatch.setenv(PROFIL_ENV, str(graine))
    js.noter("x", verdict="ota", profil_juge="graine")
    assert abs(float(_lignes(tmp_path)[0]["age_graine_h"]) - 3.0) < 0.1


def test_une_graine_absente_laisse_l_age_vide(tmp_path, monkeypatch):
    """Pas de graine ne doit ni faire tomber la ligne ni inventer un âge."""
    monkeypatch.delenv(PROFIL_ENV, raising=False)
    js.noter("x", verdict="ota", profil_juge="vivant")
    assert _lignes(tmp_path)[0]["age_graine_h"] == ""
    monkeypatch.setenv(PROFIL_ENV, str(tmp_path / "inexistante"))
    js.noter("y", verdict="ota", profil_juge="vivant")
    assert _lignes(tmp_path)[1]["age_graine_h"] == ""


def test_le_journal_n_ecrit_rien_sur_la_sortie_standard(tmp_path, capsys):
    js.noter("x", verdict="ota", profil_juge="vivant")
    js.noter("y", verdict="ota", profil_juge="vivant")
    sortie = capsys.readouterr()
    assert sortie.out == ""
    assert sortie.err == ""


def test_un_journal_en_panne_ne_fait_pas_tomber_le_run(monkeypatch, capsys):
    monkeypatch.setattr(js, "JOURNAL", "/interdit/journal.csv")
    js.noter("x", verdict="ota", profil_juge="vivant")  # ne lève pas
    assert capsys.readouterr().out == ""


def test_une_faute_de_programmation_n_est_pas_avalee(monkeypatch):
    """Le journal absorbe les pannes de disque, pas les bugs : une
    `TypeError` doit se voir, sinon le journal resterait muet sans raison."""
    def casse():
        raise TypeError("bug")
    monkeypatch.setattr(js, "chargements", casse)
    with pytest.raises(TypeError):
        js.noter("x", verdict="ota", profil_juge="vivant")


def test_un_fichier_vide_recoit_quand_meme_l_en_tete(tmp_path):
    """Un journal tronqué ou créé par `touch` ne doit pas produire un CSV
    dont la première ligne est une donnée."""
    (tmp_path / "journal-session.csv").write_text("")
    js.noter("x", verdict="ota", profil_juge="vivant")
    assert _lire(tmp_path)[0] == list(js.COLONNES)
