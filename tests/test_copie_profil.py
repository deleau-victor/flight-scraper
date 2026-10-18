"""Copier le profil sous un Firefox vivant est un piège à répétition.

Le 2026-10-18, la copie a été faite trois fois avec Firefox ouvert. À
chaque fois `cookies.sqlite` a été pris pendant que Firefox l'écrivait,
et le `-wal` — 557 Ko de changements non reportés à la dernière
mesure — est resté derrière.

La procédure du registre dit « FERME-le entièrement ». Une procédure
qu'on peut violer en silence finit par l'être : le garde-fou appartient
à l'outil, pas à la mémoire du propriétaire.
"""

import pytest

from copier_profil import verifier_avant_copie


def test_un_firefox_vivant_interdit_la_copie():
    verdict = verifier_avant_copie(firefox_tourne=True, wal_octets=0)
    assert verdict.autorisee is False
    assert "ferme" in verdict.motif.lower() or "Firefox" in verdict.motif


def test_un_wal_non_vide_interdit_la_copie():
    """Même Firefox fermé : un `-wal` non vide signifie que des écritures
    n'ont pas été reportées dans la base. Copier les deux fichiers
    séparément peut les désynchroniser."""
    verdict = verifier_avant_copie(firefox_tourne=False, wal_octets=557_000)
    assert verdict.autorisee is False
    assert "wal" in verdict.motif.lower()


def test_firefox_ferme_et_wal_vide_autorise():
    verdict = verifier_avant_copie(firefox_tourne=False, wal_octets=0)
    assert verdict.autorisee is True


def test_le_motif_dit_quoi_faire():
    """Un refus sans remède renvoie le propriétaire à l'enquête."""
    verdict = verifier_avant_copie(firefox_tourne=True, wal_octets=0)
    assert len(verdict.motif) > 30, "le motif doit expliquer, pas juste refuser"
