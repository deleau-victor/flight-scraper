"""L'empreinte de version : un cache périmé par le CODE, pas par l'âge.

Le 2026-10-18, un cache écrit avant le correctif d'appariement a coûté
48 points de couverture d'enrichissement — 49 % au lieu de 97 %. Ses
entrées étaient fraîches au sens du TTL, et pourtant inexploitables :
tout itinéraire à deux escales y était tronqué à son premier segment.

Rien ne le signalait. C'est le même risque silencieux que la fraîcheur
du profil Firefox, payé deux fois dans la même journée.

Le TTL répond à « ces prix sont-ils encore d'actualité ? ». L'empreinte
répond à « ce code sait-il encore lire ce qu'il a écrit ? ». Les deux
questions sont distinctes, et une entrée doit passer les DEUX.
"""

import pathlib
from datetime import datetime

import pytest

import cache


@pytest.fixture
def _cache_isole(tmp_path, monkeypatch):
    """Chaque test écrit dans son propre répertoire."""
    monkeypatch.setattr(cache, "CACHE_DIR", str(tmp_path))
    for nom in ("ROUND_TRIP_CACHE", "ONE_WAY_CACHE", "CALENDAR_CACHE"):
        if hasattr(cache, nom):
            monkeypatch.setattr(cache, nom, str(tmp_path / nom.lower()))
    # `_ensure_cache_dirs` ne crée les répertoires qu'une fois par
    # process : sans cette remise à zéro, un test collecté plus tôt a
    # déjà levé le drapeau et les répertoires de CE test n'existent pas.
    monkeypatch.setattr(cache, "_dirs_ensured", False)
    cache._ensure_cache_dirs()
    return tmp_path


def _entree(version=None, age_heures=0):
    """Une entrée telle que le cache l'écrit, avec ou sans empreinte."""
    # Avec une origine : ces tests isolent l'EMPREINTE, pas l'origine
    # (cf. test_origine_prix.py).
    d = {"cached_at": datetime.now().isoformat(), "flights": [],
         "_o": "ota"}
    if version is not None:
        d[cache.CLE_VERSION] = version
    return d


def test_une_entree_sans_empreinte_est_inutilisable():
    """TOUTES les entrées existantes sont dans ce cas.

    C'est le « clear en amont » : au premier run après la pose de
    l'empreinte, le cache entier se vide de lui-même, sans qu'on ait à
    se souvenir de lancer un `rm`.
    """
    assert cache.entree_utilisable(_entree(version=None)) is False


def test_une_entree_a_la_version_courante_est_utilisable():
    assert cache.entree_utilisable(_entree(version=cache.CACHE_VERSION)) is True


def test_une_entree_d_une_version_anterieure_est_inutilisable():
    """Fraîche au sens du TTL, et pourtant illisible : c'est exactement
    le cas qui a coûté 48 points de couverture."""
    assert cache.entree_utilisable(
        _entree(version=cache.CACHE_VERSION - 1)) is False


def test_une_entree_d_une_version_POSTERIEURE_est_inutilisable():
    """Un retour en arrière sur le code ne doit pas lire des entrées
    écrites par une version plus récente : on ne sait pas ce qu'elles
    contiennent."""
    assert cache.entree_utilisable(
        _entree(version=cache.CACHE_VERSION + 1)) is False


def test_le_TTL_s_applique_toujours_a_la_bonne_version():
    """L'empreinte s'AJOUTE au TTL, elle ne le remplace pas : des prix
    d'il y a trois jours restent périmés même si le code sait les lire."""
    vieux = _entree(version=cache.CACHE_VERSION)
    vieux["cached_at"] = "2020-01-01T00:00:00"
    assert cache.entree_utilisable(vieux) is False


def test_une_date_illisible_rend_l_entree_inutilisable():
    abime = _entree(version=cache.CACHE_VERSION)
    abime["cached_at"] = "pas-une-date"
    assert cache.entree_utilisable(abime) is False


def test_un_aller_retour_ecrit_puis_relu_porte_son_empreinte(_cache_isole):
    """Le tour complet : ce qu'on écrit doit se relire."""
    from datetime import date

    class _Resultat:
        current_price = "low"
        flights = []

    cache.save_round_trip_cache(date(2027, 4, 28), date(2027, 5, 21),
                                "CDG", "LIM", _Resultat(), origine="ota")
    assert cache.get_round_trip_cache(
        date(2027, 4, 28), date(2027, 5, 21), "CDG", "LIM") is not None


def test_un_aller_retour_d_une_autre_version_ne_se_relit_pas(
        _cache_isole, monkeypatch):
    """Et le jour où l'on incrémente, il disparaît tout seul."""
    from datetime import date

    class _Resultat:
        current_price = "low"
        flights = []

    cache.save_round_trip_cache(date(2027, 4, 28), date(2027, 5, 21),
                                "CDG", "LIM", _Resultat(), origine="ota")
    monkeypatch.setattr(cache, "CACHE_VERSION", cache.CACHE_VERSION + 1)
    assert cache.get_round_trip_cache(
        date(2027, 4, 28), date(2027, 5, 21), "CDG", "LIM") is None


def test_les_stats_ne_comptent_que_ce_qui_est_lisible(_cache_isole, capsys):
    """« 184 entrées » quand aucune n'est lisible est un mensonge utile
    à personne.

    Le propriétaire lit cette ligne pour décider s'il doit purger. Si
    elle compte des fichiers que le code refuse, elle lui fait croire à
    un cache chaud et lui cache la cause de son prochain run lent — le
    défaut exact qui a coûté 48 points de couverture le 2026-10-18.
    """
    from datetime import date
    import json

    class _Resultat:
        current_price = "low"
        flights = []

    cache.save_round_trip_cache(date(2027, 4, 28), date(2027, 5, 21),
                                "CDG", "LIM", _Resultat(), origine="ota")
    # Et une entrée d'une génération précédente, telle qu'il en reste.
    import os
    perimee = pathlib.Path(cache.ROUND_TRIP_CACHE) / "perimee.json"
    perimee.parent.mkdir(parents=True, exist_ok=True)
    perimee.write_text(json.dumps({"cached_at": datetime.now().isoformat(),
                                   "flights": []}), encoding="utf-8")

    cache.cache_stats()
    texte = capsys.readouterr().out

    assert "1 round-trip" in texte, f"une seule entrée est lisible : {texte}"
    assert "périmée" in texte or "ignorée" in texte, (
        f"les entrées refusées doivent être nommées : {texte}")
