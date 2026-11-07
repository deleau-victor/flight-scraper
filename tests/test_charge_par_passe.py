"""Mesurer la charge PAR BLOC, pour que le budget cesse de deviner.

MESURÉ sur les deux runs. Le journal décompose les phases par leurs
frontières de session, et l'estimateur tombe juste PARTOUT sauf sur un
bloc — tronçons et panneaux, lumped ensemble :

    phase            modèle   6 nov   7 nov
    préfiltrage        12       49      13
    calendrier          2        1       1
    phase 2 Google     29       31      31
    hubs                0        1       1
    tronçons+panneaux 135      267     304    ← 2× le modèle, deux fois

Impossible de corriger `PAGES_PAR_PHASE` sans savoir lequel des deux
déborde : ce serait ajuster deux nombres sur un seul agrégat. Une
frontière de journal en plus coûterait une page (elle sonde la session) ;
un compteur de bloc n'en coûte AUCUNE.
"""

import pytest

from scrapers import charge


@pytest.fixture(autouse=True)
def _compteur_neuf(monkeypatch):
    monkeypatch.setattr(charge, "_compteur", charge._nouveau_compteur())
    monkeypatch.setattr(charge, "_pages_par_passe", {})


def test_un_bloc_compte_ses_propres_chargements():
    with charge.mesurer("panneaux"):
        charge.compter_chargement()
        charge.compter_chargement()
    assert charge.pages_par_passe() == {"panneaux": 2}


def test_ce_qui_precede_et_ce_qui_suit_n_est_PAS_compte():
    """Le bloc mesure SON coût, pas celui du run : sinon on remplacerait une
    estimation fausse par une mesure fausse."""
    charge.compter_chargement()
    with charge.mesurer("panneaux"):
        charge.compter_chargement()
    charge.compter_chargement()
    assert charge.pages_par_passe() == {"panneaux": 1}


def test_deux_blocs_se_distinguent():
    with charge.mesurer("troncons"):
        for _ in range(3):
            charge.compter_chargement()
    with charge.mesurer("panneaux"):
        charge.compter_chargement()
    assert charge.pages_par_passe() == {"troncons": 3, "panneaux": 1}


def test_un_bloc_rouvert_CUMULE():
    """L'enrichissement est appelé plusieurs fois dans certains modes : deux
    passes doivent s'additionner, pas s'écraser."""
    for _ in range(2):
        with charge.mesurer("panneaux"):
            charge.compter_chargement()
    assert charge.pages_par_passe() == {"panneaux": 2}


def test_une_exception_n_efface_pas_la_mesure():
    """Un run qui plante au milieu doit quand même dire ce qu'il a dépensé —
    c'est précisément là qu'on veut savoir."""
    with pytest.raises(ValueError):
        with charge.mesurer("panneaux"):
            charge.compter_chargement()
            raise ValueError("boum")
    assert charge.pages_par_passe() == {"panneaux": 1}
