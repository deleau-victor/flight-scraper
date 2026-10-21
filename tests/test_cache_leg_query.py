"""Le cache indexé par `LegQuery` : deux familles, aucun chevauchement."""

from datetime import date

from cache import get_leg_cache, save_leg_cache
from self_transfer_query import LegQuery


class _Vol:
    """Un vol minimal, tel que `_flight_obj_to_dict` sait le sérialiser.

    Le cache stocke des VOLS, pas des dicts : lui passer un dict ferait
    écrire des champs vides, en silence.
    """
    def __init__(self, price):
        self.name = "Iberia"
        self.price = price
        self.departure = ""
        self.arrival = ""
        self.duration = "2 hr"
        self.stops = 0
        self.arrival_time_ahead = ""
        self.delay = ""
        self.is_best = False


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
    save_leg_cache(q, [_Vol("€84")], origine="ota")
    # RÉHYDRATÉS en objets, pas rendus bruts : `combine_offers` lit
    # `.price` et `.departure`. Asserter l'égalité au dict épinglerait le
    # code au lieu du contrat.
    relus = get_leg_cache(q)
    assert [v.price for v in relus] == ["€84"]


def test_un_aller_retour_n_ecrase_pas_l_aller_simple(tmp_path, monkeypatch):
    """La tâche 1 prouve que les clés diffèrent ; ici on prouve que les deux
    familles cohabitent réellement dans le même répertoire."""
    _isole(tmp_path, monkeypatch)
    simple = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    retour = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "CDG", "MAD")

    save_leg_cache(simple, [_Vol("€84")], origine="ota")
    save_leg_cache(retour, [_Vol("€210")], origine="ota")

    assert [v.price for v in get_leg_cache(simple)] == ["€84"]
    assert [v.price for v in get_leg_cache(retour)] == ["€210"]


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
    save_leg_cache(q, [], origine="ota")
    assert get_leg_cache(q) == []


def test_un_fichier_tronque_vaut_une_absence_et_non_un_run_perdu(
        tmp_path, monkeypatch):
    """Garantie de `get_one_way_cache` que le remplacement ne doit pas
    perdre : un JSON corrompu rend `None`, jamais une exception qui
    emporterait le run."""
    import cache
    _isole(tmp_path, monkeypatch)
    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    save_leg_cache(q, [_Vol("€84")], origine="ota")
    chemin = cache._chemin_leg(q)
    with open(chemin, "w", encoding="utf-8") as f:
        f.write('{"cached_at": "oui", "flights": [')   # tronqué
    assert get_leg_cache(q) is None
