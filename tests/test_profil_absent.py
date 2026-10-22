"""Un profil absent n'empoisonne pas le cache de routes pour sept jours.

Le préfiltrage appelle le transport connecté. Sans profil, chaque sonde lève ;
l'ancien `except Exception: pass` en faisait « aucun vol », donc seize routes
mortes écrites dans un cache de 7 jours — que les runs suivants, profil posé,
affichaient comme une panne des routes. Deux défenses : le run REFUSE de
partir sans profil, et « on n'a pas pu tester » n'est jamais mémorisé.

Aucun test ne touche le réseau.
"""

import json
import types

import pytest

import main
import prefilter
import cli
from scrapers.transport_connecte import PROFIL_ENV, PROFIL_VIVANT_ENV
from tests.test_search_request import requete_aller_retour

MODES_RESEAU = ["main", "main_legacy", "main_calendar_only",
                "main_google_only", "main_self_transfer_only",
                "main_force_prefilter", "main_discover_hubs",
                "main_force_hubs"]


# ---------- le garde-fou de tête de run ----------

@pytest.mark.parametrize("mode", MODES_RESEAU)
def test_un_mode_reseau_refuse_de_partir_sans_profil(
        monkeypatch, capsys, mode):
    monkeypatch.delenv(PROFIL_ENV, raising=False)
    travail = []
    for nom in ("run_google_flights_scraper", "run_self_transfer_builder",
                "resolve_hubs", "_controler_session"):
        monkeypatch.setattr(main, nom, lambda *a, **k: travail.append(nom))
    with pytest.raises(SystemExit) as sortie:
        getattr(main, mode)(requete_aller_retour())
    assert sortie.value.code == 4
    assert travail == []
    erreur = capsys.readouterr().err
    assert PROFIL_ENV in erreur and "refusé" in erreur


def test_un_profil_qui_n_est_pas_un_repertoire_refuse_aussi(
        monkeypatch, tmp_path, capsys):
    fichier = tmp_path / "pas_un_repertoire"
    fichier.write_text("x")
    monkeypatch.setenv(PROFIL_ENV, str(fichier))
    with pytest.raises(SystemExit):
        main.main_force_prefilter(requete_aller_retour())
    assert "n'est pas un répertoire" in capsys.readouterr().err


def test_un_profil_vivant_inutilisable_refuse_sans_trace_d_exception(
        monkeypatch, tmp_path, capsys):
    """Le refus de tête de run juge AUSSI le profil vivant.

    `raison_vivant_inutilisable` nomme son remède, `profil_de_travail` lève
    avec, et `check_profil` l'imprime proprement — mais dans un RUN ce
    `RuntimeError` nu traverse `controler_session` et les quatorze sites d'appel
    sans rattrapage (`main` n'a pas de garde de tête, `cli.main` n'attrape que
    ses deux exceptions). Le propriétaire qui pointe
    `FLIGHT_SCRAPER_LIVE_PROFILE` sur un fichier obtenait donc une TRACE là où
    le plan demandait « un refus qui nomme le remède, pas une trace
    d'exception ».

    La phrase du plan « les huit modes réseau appellent `_exiger_profil()` en
    première instruction : ce comportement ne change pas » a été écrite AVANT
    que `raison_vivant_inutilisable` existe : elle visait la STRUCTURE, pas le
    refus d'un contrôle neuf. Rien n'est dépensé sur le réseau avant ce point,
    et ce contrôle ne lit que l'environnement et le disque.
    """
    fichier = tmp_path / "pas-un-repertoire"
    fichier.write_text("x")
    monkeypatch.setenv(PROFIL_VIVANT_ENV, str(fichier))
    travail = []
    monkeypatch.setattr(prefilter, "prefilter_routes",
                        lambda *a, **k: travail.append("prefiltrage"))
    monkeypatch.setattr(main, "_controler_session",
                        lambda *a, **k: travail.append("sonde"))

    with pytest.raises(SystemExit) as sortie:
        main.main_force_prefilter(requete_aller_retour())

    assert sortie.value.code == cli.EXIT_PROFIL
    assert travail == [], "une dépense réseau a eu lieu avant le refus"
    erreur = capsys.readouterr().err
    assert PROFIL_VIVANT_ENV in erreur, "le refus ne nomme pas la variable"
    assert "→" in erreur, "un refus sans remède renvoie à l'enquête"
    assert "Traceback" not in erreur


def test_la_graine_est_jugee_avant_le_vivant(monkeypatch, tmp_path, capsys):
    """Deux juges, un ordre : `raison_profil_inutilisable` reste la source du
    diagnostic de précondition, parce que la graine est ce que le propriétaire
    prépare et ce que le remède nomme. Les deux cassés, c'est elle qui parle."""
    fichier = tmp_path / "pas-un-repertoire"
    fichier.write_text("x")
    monkeypatch.setenv(PROFIL_VIVANT_ENV, str(fichier))
    monkeypatch.delenv(PROFIL_ENV, raising=False)

    with pytest.raises(SystemExit):
        main.main_force_prefilter(requete_aller_retour())

    erreur = capsys.readouterr().err
    assert PROFIL_ENV in erreur
    assert "copier_profil" in erreur, "le remède de la graine a disparu"


def test_un_profil_present_laisse_partir_le_run(monkeypatch):
    """Le garde ne ferme pas la porte à tout : conftest pose un répertoire."""
    import prefilter as pf

    vus = []
    monkeypatch.setattr(pf, "prefilter_routes",
                        lambda *a, **k: vus.append("pf"))
    main.main_force_prefilter(requete_aller_retour())
    assert vus == ["pf"]


def test_main_from_csv_n_exige_aucun_profil(monkeypatch):
    """Sans réseau, rien à protéger : le rechargement reste utilisable."""
    monkeypatch.delenv(PROFIL_ENV, raising=False)
    monkeypatch.setattr(main, "load_flights_from_csv", lambda *a, **k: [])
    monkeypatch.setattr(main, "filter_offers", lambda f, _r: f)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "print_final_report", lambda *_: None)
    main.main_from_csv(requete_aller_retour())


# ---------- « pas pu tester » n'est pas « route morte » ----------

@pytest.fixture
def validite(monkeypatch, tmp_path):
    chemin = tmp_path / "route_validity.json"
    monkeypatch.setattr(prefilter, "ROUTE_VALIDITY_FILE", str(chemin))

    async def sans_attente(_s):
        return None

    monkeypatch.setattr(prefilter.asyncio, "sleep", sans_attente)
    return chemin


def _resultat(n_vols):
    return types.SimpleNamespace(flights=[object()] * n_vols)


def test_des_sondes_qui_levent_ne_s_ecrivent_pas_dans_le_cache(
        monkeypatch, validite, capsys):
    """LE montage : la requête complète, le transport qui lève partout."""
    def leve(**_k):
        raise RuntimeError("Recherche refusée : aucun profil")

    monkeypatch.setattr(prefilter, "get_flights", leve)
    routes = prefilter.prefilter_routes(requete_aller_retour())
    assert not validite.exists(), "une panne a été mémorisée comme route morte"
    assert routes == {}, "une route non testée ne doit pas se dire morte"
    # Rich replie les lignes : on compare les mots, pas la mise en page.
    sortie = " ".join(capsys.readouterr().out.split())
    assert "NON TESTÉES" in sortie and "RuntimeError" in sortie
    assert "non mémorisées" in sortie
    assert "0 ✅ vivantes / 0 ❌ mortes" in sortie


def test_un_vrai_zero_vol_reste_une_route_morte_memorisee(
        monkeypatch, validite):
    """La distinction va dans les deux sens : « aucun résultat » est un
    résultat, et il se mémorise."""
    monkeypatch.setattr(prefilter, "get_flights",
                        lambda **_k: _resultat(0))
    prefilter.prefilter_routes(requete_aller_retour())
    ecrit = json.loads(validite.read_text())
    assert ecrit and all(not e["is_valid"] for e in ecrit.values())


def test_une_route_dont_une_sonde_au_moins_a_repondu_est_memorisee(
        monkeypatch, validite):
    """Seule la route dont TOUTES les sondes ont levé est écartée du cache."""
    appels = {"n": 0}

    def une_sur_deux(**k):
        appels["n"] += 1
        if k["flight_data"][0].from_airport == "CDG":
            raise RuntimeError("panne")
        return _resultat(3)

    monkeypatch.setattr(prefilter, "get_flights", une_sur_deux)
    prefilter.prefilter_routes(requete_aller_retour())
    ecrit = json.loads(validite.read_text())
    assert set(ecrit) == {"ORY->LIM"} and ecrit["ORY->LIM"]["is_valid"]


def test_une_sonde_qui_leve_parmi_des_reponses_vides_n_ecarte_pas_la_route(
        monkeypatch, validite):
    """Borne exacte : la route n'est écartée du cache que si TOUTES ses
    sondes ont levé. Une exception isolée, parmi des réponses « zéro vol »,
    laisse un verdict fondé sur les sondes qui ont répondu."""
    vus = {"n": 0}

    def premiere_leve(**_k):
        vus["n"] += 1
        if vus["n"] == 1:
            raise RuntimeError("hoquet")
        return _resultat(0)

    monkeypatch.setattr(prefilter, "get_flights", premiere_leve)
    prefilter.prefilter_routes(requete_aller_retour())
    assert set(json.loads(validite.read_text())) == {"CDG->LIM", "ORY->LIM"}
