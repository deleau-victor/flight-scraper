"""Le cache indexé par `LegQuery` : deux familles, aucun chevauchement."""

from datetime import date

from cache import get_leg_cache, save_leg_cache
from self_transfer_query import LegQuery


def _isole(tmp_path, monkeypatch):
    """Le cache écrit sur disque : chaque test a le sien."""
    import cache
    monkeypatch.setattr(cache, "ONE_WAY_CACHE", str(tmp_path / "ow"))
    #  est MÉMOÏSÉ : sans ce reset, le répertoire
    # patché n'est jamais créé et l'écriture échoue sur un FileNotFound
    # qui n'aurait rien à voir avec ce qu'on teste.
    monkeypatch.setattr(cache, "_dirs_ensured", False)


def test_un_aller_simple_se_relit_tel_qu_ecrit(tmp_path, monkeypatch):
    _isole(tmp_path, monkeypatch)
    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    save_leg_cache(q, [{"price": "€84"}])
    assert get_leg_cache(q) == [{"price": "€84"}]


def test_un_aller_retour_n_ecrase_pas_l_aller_simple(tmp_path, monkeypatch):
    """La tâche 1 prouve que les clés diffèrent ; ici on prouve que les deux
    familles cohabitent réellement dans le même répertoire."""
    _isole(tmp_path, monkeypatch)
    simple = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    retour = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "CDG", "MAD")

    save_leg_cache(simple, [{"price": "€84"}])
    save_leg_cache(retour, [{"price": "€210"}])

    assert get_leg_cache(simple) == [{"price": "€84"}]
    assert get_leg_cache(retour) == [{"price": "€210"}]


def test_une_cle_jamais_ecrite_rend_none(tmp_path, monkeypatch):
    _isole(tmp_path, monkeypatch)
    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    assert get_leg_cache(q) is None


def test_une_liste_vide_est_un_resultat_et_non_une_absence(tmp_path, monkeypatch):
    """« Aucun vol » est une information qui coûte une requête : la
    recacher évite de la repayer à chaque run. `None` et `[]` doivent donc
    rester distincts."""
    _isole(tmp_path, monkeypatch)
    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    save_leg_cache(q, [])
    assert get_leg_cache(q) == []
