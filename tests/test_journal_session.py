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
    js.noter("x", verdict="compagnie", profil_juge="graine")
    ligne = _lignes(tmp_path)[0]
    assert ligne["verdict"] == "compagnie"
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


def test_l_heure_porte_un_decalage_horaire(tmp_path):
    """Le 2026-10-25 l'heure d'été s'arrête : sans offset, 02:00-03:00 se
    répète et toute soustraction à travers la bascule se trompe d'une heure."""
    from datetime import datetime
    js.noter("x", verdict="ota", profil_juge="vivant")
    h = datetime.fromisoformat(_lignes(tmp_path)[0]["heure"])
    assert h.utcoffset() is not None


def test_les_lignes_d_un_run_portent_le_meme_identifiant_de_run(tmp_path):
    for _ in range(2):
        js.noter("x", verdict="ota", profil_juge="vivant")
    a, b = _lignes(tmp_path)
    assert a["run"] == b["run"] != ""
    assert a["run"] == js._RUN


def test_l_identifiant_de_run_distingue_deux_processus(tmp_path, monkeypatch):
    """Deux runs au compteur identique restent séparables."""
    js.noter("x", verdict="ota", profil_juge="vivant")
    monkeypatch.setattr(js, "_RUN", "autre-run")
    js.noter("x", verdict="ota", profil_juge="vivant")
    a, b = _lignes(tmp_path)
    assert a["run"] != b["run"] == "autre-run"


def test_la_ligne_porte_l_age_du_vivant_depuis_la_marque_de_semence(
        tmp_path):
    """Un ressemis remet cette horloge à zéro sans toucher l'âge de la graine."""
    marque = tmp_path / "vivant.semence"
    marque.write_text("1")
    il_y_a_5h = time.time() - 5 * 3600
    os.utime(marque, (il_y_a_5h, il_y_a_5h))
    js.noter("x", verdict="ota", profil_juge="vivant")
    assert abs(float(_lignes(tmp_path)[0]["age_vivant_h"]) - 5.0) < 0.1


def test_sans_marque_de_semence_l_age_du_vivant_est_vide(tmp_path):
    js.noter("x", verdict="ota", profil_juge="vivant")
    assert _lignes(tmp_path)[0]["age_vivant_h"] == ""


def test_le_verdict_indetermine_est_nomme_sans_etre_une_origine_de_prix(tmp_path):
    """TROIS verdicts au journal, DEUX origines de prix, et la distinction est
    tout l'objet.

    Le code constate trois issues — vivante, morte, indéterminée — et le journal
    en reperdait une : un `goto` expiré à 45 s, un Firefox qui ne démarre pas et
    une session réellement expirée produisaient la MÊME ligne, donc le même
    « point de mort ». Or la mesure décisive du projet est « à charge et à âge
    comparables, OÙ la session meurt » : un seul faux point de mort suffit à
    conclure que l'hypothèse est réfutée à tort, ou l'inverse.

    La valeur est NOMMÉE dans `VERDICTS` — l'arbitrage R3 fermait les
    vocabulaires contre une troisième ORTHOGRAPHE clandestine, pas contre une
    troisième valeur déclarée. Et elle n'est PAS une origine de prix : la passer
    à `declarer_origine` ferait lever les écrivains de cache, qui n'en
    connaissent que deux. C'est ce qui interdit de la confondre avec le régime.
    """
    from scrapers import prix

    assert js.INDETERMINE in js.VERDICTS
    assert js.INDETERMINE not in prix.ORIGINES
    js.noter("x", verdict=js.INDETERMINE, profil_juge="vivant")
    assert _lignes(tmp_path)[0]["verdict"] == js.INDETERMINE


def test_un_verdict_ou_un_profil_hors_vocabulaire_est_refuse(tmp_path):
    """Une troisième orthographe corromprait la colonne d'analyse."""
    for mauvais in ({"verdict": "sans_ota", "profil_juge": "vivant"},
                    {"verdict": "ota", "profil_juge": "vivant "},
                    {"verdict": "ota", "profil_juge": "copie-de-repli"}):
        with pytest.raises(ValueError):
            js.noter("x", **mauvais)
    assert not (tmp_path / "journal-session.csv").exists()


def _graine_ecrasee(tmp_path, monkeypatch, *, dossier_h, entree_h):
    """Une graine dont le RÉPERTOIRE date de `dossier_h` heures et dont une
    entrée a été écrasée il y a `entree_h` : ce que fait `copier_profil` à une
    reconnexion (le répertoire ne bouge pas, l'entrée oui)."""
    graine = tmp_path / "graine"
    graine.mkdir(exist_ok=True)   # cree par `conftest`
    entree = graine / "entree"
    entree.write_text("x")
    maintenant = time.time()
    os.utime(entree, (maintenant - entree_h * 3600,) * 2)
    os.utime(graine, (maintenant - dossier_h * 3600,) * 2)
    monkeypatch.setenv(PROFIL_ENV, str(graine))


def test_la_ligne_porte_l_age_des_donnees_de_la_graine(tmp_path, monkeypatch):
    """Le `mtime` du répertoire ne bouge pas quand `copier_profil` écrase des
    fichiers : après une reconnexion il dirait « 10 h » d'une graine de 2 h.
    L'âge vient des entrées, pas du seul répertoire."""
    _graine_ecrasee(tmp_path, monkeypatch, dossier_h=10, entree_h=2)
    js.noter("x", verdict="ota", profil_juge="graine")
    assert abs(float(_lignes(tmp_path)[0]["age_graine_h"]) - 2.0) < 0.1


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


def test_la_panne_est_annoncee_une_fois_avec_chemin_absolu_et_remede(
        monkeypatch, capsys, tmp_path):
    """Un `JOURNAL` relatif lancé hors de la racine donne zéro ligne : sans
    annonce, « pas de lignes » est ambigu entre aucune frontière et
    instrument mort. Une fois par run, pas par frontière."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(js, "JOURNAL", "data/journal-session.csv")
    for _ in range(3):
        js.noter("x", verdict="ota", profil_juge="vivant")
    sortie = capsys.readouterr()
    assert sortie.out == ""
    assert sortie.err.count("Journal de session muet") == 1
    assert str(tmp_path / "data" / "journal-session.csv") in sortie.err
    assert "racine du dépôt" in sortie.err and "data/" in sortie.err


def test_un_journal_invalide_leve_au_lieu_de_mourir_muet(monkeypatch):
    """`JOURNAL` est la seule valeur qu'un appelant remplace, et le `try`
    la déréférence : `None` donne une `TypeError` que `except Exception`
    avalerait. La frontière de sûreté passe ici, pas ailleurs."""
    monkeypatch.setattr(js, "JOURNAL", None)
    with pytest.raises(TypeError):
        js.noter("x", verdict="ota", profil_juge="vivant")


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


def test_une_faute_dans_l_ecriture_elle_meme_n_est_pas_avalee(monkeypatch):
    """Là où `except Exception` serait le seul à la faire taire : une
    `TypeError` levée DANS le `try`, avec un `JOURNAL` valide, donc sans que
    l'annonce de panne (qui rend le chemin absolu) ne la re-lève par hasard."""
    def casse(*_a, **_k):
        raise TypeError("bug")
    monkeypatch.setattr(js.csv, "writer", casse)
    with pytest.raises(TypeError):
        js.noter("x", verdict="ota", profil_juge="vivant")
