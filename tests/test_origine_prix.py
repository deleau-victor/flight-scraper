"""Chaque prix sait d'où il vient : d'agence (« ota ») ou de compagnie.

Le cache contenait DÉJÀ deux sortes de prix, sans rien pour les
distinguer ; en ajouter une troisième en silence aggraverait le mal.
Une entrée sans origine est donc inutilisable, au même titre qu'une
entrée sans empreinte de version : mieux vaut un run plus lent qu'un
prix dont on ignore le sens.

Aucun test ne touche le réseau.
"""

import json
from datetime import date, datetime

import pytest

import cache
from cache import entree_utilisable
from models import FlightOffer, load_flights_from_csv, save_flights_to_csv
from scrapers import prix
from self_transfer_query import LegQuery


@pytest.fixture(autouse=True)
def _cache_isole(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_DIR", str(tmp_path))
    for nom in ("ROUND_TRIP_CACHE", "ONE_WAY_CACHE", "CALENDAR_CACHE"):
        monkeypatch.setattr(cache, nom, str(tmp_path / nom.lower()))
    monkeypatch.setattr(cache, "_dirs_ensured", False)
    cache._ensure_cache_dirs()
    monkeypatch.setattr(prix, "_origine_courante", prix.COMPAGNIE)


class _Vol:
    name = "Iberia"
    price = "€84"
    departure = "6:00 AM on Wed, Apr 28"
    arrival = "8:10 AM on Wed, Apr 28"
    duration = "2 hr 10 min"
    stops = 0
    segments = ()


class _Resultat:
    current_price = "typical"
    flights = [_Vol()]


def _maintenant():
    return datetime.now().isoformat()


_Q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
_RT = (date(2027, 4, 28), date(2027, 5, 21), "CDG", "LIM")


def _ecrire(chemin, **champs):
    with open(chemin, "w", encoding="utf-8") as f:
        json.dump(champs, f)


# ---------- le vocabulaire ----------

def test_la_version_du_cache_a_change():
    """Le bump qui a accompagné l'arrivée de l'ORIGINE du prix (v2).

    `>=` et non `==` : ce test gèle sinon le numéro et casse à chaque
    invalidation future, alors que son objet est qu'un bump ait eu LIEU
    quand le sens de `prix_billet` a changé. Il a cassé une première fois
    au bump v3 (lecture de la chaîne entière, 2026-11-07).
    """
    assert cache.CACHE_VERSION >= 2, "le sens de prix_billet a changé"


def test_la_cle_d_origine_ne_heurte_pas_celle_de_version():
    assert prix.CLE_ORIGINE == "_o"
    assert prix.CLE_ORIGINE != cache.CLE_VERSION


# ---------- les écrivains posent l'origine, les lecteurs la rendent ----------

@pytest.mark.parametrize("origine", ["ota", "compagnie"])
def test_une_entree_de_tronçon_le_dit(origine):
    cache.save_leg_cache(_Q, [_Vol()], origine=origine)
    assert cache.get_leg_cache(_Q)[0].origine_prix == origine


@pytest.mark.parametrize("origine", ["ota", "compagnie"])
def test_un_aller_retour_le_dit(origine):
    cache.save_round_trip_cache(*_RT, _Resultat(), origine=origine)
    lu = cache.get_round_trip_cache(*_RT)
    assert lu.origine_prix == origine
    assert lu.flights[0].origine_prix == origine


def test_un_retour_resolu_porte_l_origine_sur_disque():
    cache.save_return_cache("cle-retour", {"x": 1}, origine="ota")
    with open(cache._chemin_retour("cle-retour"), encoding="utf-8") as f:
        assert json.load(f)[prix.CLE_ORIGINE] == "ota"
    assert cache.get_return_cache("cle-retour") == {"x": 1}


@pytest.mark.parametrize("ecrire", [
    lambda: cache.save_leg_cache(_Q, [_Vol()]),
    lambda: cache.save_round_trip_cache(*_RT, _Resultat()),
    lambda: cache.save_return_cache("c", {}),
])
def test_ecrire_sans_origine_est_une_erreur(ecrire):
    """Pas de valeur par défaut : un écrivain qui l'oublierait écrirait un
    prix dont personne ne saurait le sens."""
    with pytest.raises(TypeError):
        ecrire()


@pytest.mark.parametrize("ecrire", [
    lambda o: cache.save_leg_cache(_Q, [_Vol()], origine=o),
    lambda o: cache.save_round_trip_cache(*_RT, _Resultat(), origine=o),
    lambda o: cache.save_return_cache("c", {}, origine=o),
])
@pytest.mark.parametrize("mauvaise", ["", "OTA", "agence", None])
def test_ecrire_une_origine_inconnue_est_refuse(ecrire, mauvaise):
    with pytest.raises(ValueError):
        ecrire(mauvaise)


# ---------- une entrée sans origine est inutilisable ----------

def test_une_entree_sans_origine_est_inutilisable():
    """Toutes les entrées d'avant ce mécanisme. CACHE_VERSION les écarte
    déjà, mais le contrat doit tenir seul."""
    assert entree_utilisable({cache.CLE_VERSION: cache.CACHE_VERSION,
                              "cached_at": _maintenant()}) is False


@pytest.mark.parametrize("valeur", ["", "OTA", "agence", None, 1])
def test_une_origine_inconnue_est_inutilisable(valeur):
    assert entree_utilisable({cache.CLE_VERSION: cache.CACHE_VERSION,
                              prix.CLE_ORIGINE: valeur,
                              "cached_at": _maintenant()}) is False


def test_une_entree_avec_version_et_origine_est_utilisable():
    assert entree_utilisable({cache.CLE_VERSION: cache.CACHE_VERSION,
                              prix.CLE_ORIGINE: "compagnie",
                              "cached_at": _maintenant()}) is True


def test_l_origine_ne_remplace_pas_l_empreinte():
    assert entree_utilisable({prix.CLE_ORIGINE: "ota",
                              "cached_at": _maintenant()}) is False


def test_les_lecteurs_refusent_une_entree_sans_origine():
    """Les trois lecteurs de prix, sur disque : version et fraîcheur
    valides, origine absente."""
    base = {cache.CLE_VERSION: cache.CACHE_VERSION,
            "cached_at": _maintenant()}
    _ecrire(cache._chemin_leg(_Q), flights=[], **base)
    _ecrire(f"{cache.ROUND_TRIP_CACHE}/CDG_LIM_2027-04-28_2027-05-21.json",
            flights=[], **base)
    _ecrire(cache._chemin_retour("c"), retour={"x": 1}, **base)

    assert cache.get_leg_cache(_Q) is None
    assert cache.get_round_trip_cache(*_RT) is None
    assert cache.get_return_cache("c") is None


# ---------- le calendrier est exempté, et le dit ----------

def _cellule():
    from scrapers.calendar_picker_scraper import CalendarCell
    return CalendarCell(date_aller=date(2027, 4, 28),
                        date_retour=date(2027, 5, 21), dep="CDG",
                        arrival="LIM", prix=676.0, deeplink_token="")


def test_le_calendrier_n_a_pas_d_origine_et_se_relit():
    cache.save_calendar_cache("CDG", "LIM", date(2027, 4, 28), [_cellule()])
    chemin = (f"{cache.CALENDAR_CACHE}/"
              f"{cache._calendar_key('CDG', 'LIM', date(2027, 4, 28))}.json")
    with open(chemin, encoding="utf-8") as f:
        assert prix.CLE_ORIGINE not in json.load(f)
    relu = cache.get_calendar_cache("CDG", "LIM", date(2027, 4, 28))
    assert [c.prix for c in relu] == [676.0]


def test_la_docstring_du_calendrier_explique_l_exemption():
    assert "origine" in cache.save_calendar_cache.__doc__


def test_les_stats_comptent_le_calendrier_comme_lisible(capsys):
    cache.save_calendar_cache("CDG", "LIM", date(2027, 4, 28), [_cellule()])
    cache.cache_stats()
    sortie = capsys.readouterr().out
    assert "1 calendar" in sortie
    assert "ignorée" not in sortie


def test_les_stats_ignorent_un_prix_sans_origine(capsys):
    _ecrire(cache._chemin_leg(_Q), flights=[],
            **{cache.CLE_VERSION: cache.CACHE_VERSION,
               "cached_at": _maintenant()})
    cache.cache_stats()
    sortie = capsys.readouterr().out
    assert "0 one-way" in sortie
    assert "1 ignorée" in sortie


# ---------- l'offre porte la sorte de son prix ----------

def test_une_offre_neuve_n_a_pas_d_origine_supposee():
    """Vide ne veut jamais dire « ota »."""
    assert FlightOffer.__dataclass_fields__["origine_prix"].default == ""


def test_l_origine_traverse_le_csv(tmp_path):
    from tests.test_offer_persistence import _offer
    f = tmp_path / "o.csv"
    save_flights_to_csv([_offer(origine_prix="ota")], str(f))
    assert load_flights_from_csv(str(f))[0].origine_prix == "ota"


def _offre_depuis(vol):
    from scrapers.fast_flights_scraper import flight_to_offer
    return flight_to_offer(vol, date(2027, 4, 28), date(2027, 5, 21), 24,
                           "CDG", "LIM", "")


def test_un_vol_relu_du_cache_garde_l_origine_de_son_entree():
    """Le run courant est « compagnie » (défaut) : l'offre issue d'une entrée
    « ota » doit pourtant rester « ota »."""
    cache.save_round_trip_cache(*_RT, _Resultat(), origine="ota")
    vol = cache.get_round_trip_cache(*_RT).flights[0]
    assert _offre_depuis(vol).origine_prix == "ota"


def test_un_vol_frais_prend_l_origine_du_run():
    prix.declarer_origine("ota")
    assert _offre_depuis(_Vol()).origine_prix == "ota"
    prix.declarer_origine("compagnie")
    assert _offre_depuis(_Vol()).origine_prix == "compagnie"


def test_sans_declaration_le_run_est_compagnie():
    """Tant que personne n'a prouvé la session vivante, on n'affirme pas ce
    qu'on ignore."""
    assert prix.origine_courante() == "compagnie"
    assert _offre_depuis(_Vol()).origine_prix == "compagnie"


def test_le_defaut_du_module_est_compagnie():
    """Dans un process NEUF : la fixture de ce module remet déjà
    « compagnie », elle ne prouverait donc rien du défaut du module."""
    import subprocess
    import sys
    from pathlib import Path

    racine = Path(__file__).parent.parent
    sortie = subprocess.run(
        [sys.executable, "-c",
         "from scrapers import prix; print(prix.origine_courante())"],
        cwd=racine, capture_output=True, text=True, check=True).stdout
    assert sortie.strip() == "compagnie"


def test_declarer_une_origine_inconnue_est_refuse():
    with pytest.raises(ValueError):
        prix.declarer_origine("agence")


@pytest.mark.parametrize("origine", ["ota", "compagnie"])
def test_l_ecriture_d_un_run_frais_pose_l_origine_du_run(monkeypatch, origine):
    """Le câblage : `search_with_retry_async` écrit avec `origine_courante()`
    et non avec une valeur figée."""
    import asyncio
    from scrapers import fast_flights_scraper as ffs

    monkeypatch.setattr(ffs, "USE_CACHE", True)
    monkeypatch.setattr(ffs, "search_flights_sync",
                        lambda *a, **k: _Resultat())
    prix.declarer_origine(origine)
    asyncio.run(ffs.search_with_retry_async(*_RT))
    assert cache.get_round_trip_cache(*_RT).origine_prix == origine


# ---------- un prix composé n'est d'agence que si tous ses termes le sont ----------

def test_origine_commune():
    assert prix.origine_commune(["ota", "ota", "ota"]) == "ota"
    assert prix.origine_commune(["ota", "compagnie", "ota"]) == "compagnie"
    assert prix.origine_commune(["ota", "", "ota"]) == "compagnie"
    assert prix.origine_commune([]) == "compagnie"


def _offre_auto_transfert(origine_leg1, origine_leg4):
    from scrapers.self_transfer_builder import build_offer_from_legs
    from tests.test_self_transfer_passes import (
        _court, _option, _requete_large)

    leg1 = _court(84, "6:00 AM on Wed, Apr 28", "8:10 AM on Wed, Apr 28")
    leg4 = _court(90, "2:00 AM on Sat, May 22", "4:10 AM on Sat, May 22")
    if origine_leg1:
        leg1.origine_prix = origine_leg1
    if origine_leg4:
        leg4.origine_prix = origine_leg4
    return build_offer_from_legs(
        leg1, _option(600.0), leg4,
        date(2027, 4, 28), date(2027, 5, 21),
        date(2027, 4, 28), date(2027, 5, 21),
        23, "CDG", "LIM", "MAD", _requete_large())


def test_une_offre_self_transfer_dont_un_billet_est_compagnie_l_est():
    prix.declarer_origine("ota")
    assert _offre_auto_transfert("ota", "compagnie").origine_prix == "compagnie"


def test_une_offre_self_transfer_toute_ota_l_est():
    prix.declarer_origine("ota")
    assert _offre_auto_transfert("ota", "ota").origine_prix == "ota"
    assert _offre_auto_transfert("", "").origine_prix == "ota"


# ---------- le câblage du self-transfer : il écrit l'origine du run ----------

def _utilise_le_cache_stb(monkeypatch):
    from scrapers import self_transfer_builder as stb
    monkeypatch.setattr(stb, "USE_CACHE", True)
    return stb


def _origine_sur_disque(chemin):
    with open(chemin, encoding="utf-8") as f:
        return json.load(f)[prix.CLE_ORIGINE]


class _ReponseVols:
    def __init__(self, flights):
        self.flights = flights


@pytest.mark.parametrize("origine", ["ota", "compagnie"])
@pytest.mark.parametrize("vols", [[_Vol()], []], ids=["des-vols", "aucun-vol"])
def test_search_leg_ecrit_l_origine_du_run(monkeypatch, origine, vols):
    stb = _utilise_le_cache_stb(monkeypatch)
    monkeypatch.setattr(stb, "get_flights",
                        lambda **k: _ReponseVols(list(vols)))
    prix.declarer_origine(origine)
    stb.search_leg(_Q, 8)
    assert _origine_sur_disque(cache._chemin_leg(_Q)) == origine


@pytest.mark.parametrize("origine", ["ota", "compagnie"])
@pytest.mark.parametrize("lignes", [[("1:00 PM on Fri, May 21",
                                      "9:00 PM on Fri, May 21", "€420")], [],
                          [("1:00 PM on Fri, May 21",
                            "9:00 PM on Fri, May 21", "?"),
                           ("3:00 PM on Fri, May 21",
                            "11:00 PM on Fri, May 21", "?")]],
                         ids=["un-retour", "aucun-retour", "aucun-prix-lisible"])
async def test_le_retour_resolu_ecrit_l_origine_du_run(
        monkeypatch, origine, lignes):
    from scrapers.self_transfer_builder import _resoudre_long_courrier
    from self_transfer_query import cle_retour
    from tests.test_resolveur_long_courrier import (
        REQUETE, Aller, _page, _seg)

    _utilise_le_cache_stb(monkeypatch)
    prix.declarer_origine(origine)

    async def fetch(url, ready):
        return _page(lignes)

    aller = Aller(_seg())
    await _resoudre_long_courrier(REQUETE, [aller], k=2, fetch=fetch)
    assert _origine_sur_disque(
        cache._chemin_retour(cle_retour(REQUETE, aller))) == origine


def test_les_stats_ignorent_un_aller_retour_sans_origine(capsys):
    """Le drapeau d'exemption est par RÉPERTOIRE, et seul le calendrier en
    jouit : un aller-retour sans origine est un prix sans sens."""
    chemin = (f"{cache.ROUND_TRIP_CACHE}/"
              f"{cache._round_trip_key(*_RT)}.json")
    _ecrire(chemin, flights=[],
            **{cache.CLE_VERSION: cache.CACHE_VERSION,
               "cached_at": _maintenant()})
    cache.cache_stats()
    sortie = capsys.readouterr().out
    assert "0 round-trip" in sortie and "1 ignorée" in sortie
