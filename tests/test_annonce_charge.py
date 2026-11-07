"""L'estimation de charge AVANT dépense, et les repères du rapport.

Le vrai compte en régime stable dépasse le run chaud : le préfiltrage (192 pages
tous les 7 jours) et les sondes de hubs (~315 à l'expiration) passent par le
compte connecté. `main` sait si ces caches sont chauds ; il l'annonce donc
AVANT la dépense. Aucun test ne touche le réseau.
"""

import json
import sys
import threading
from datetime import datetime, timedelta

import pytest

import main
import prefilter
from scrapers import charge, hub_discovery
from scrapers.charge import (
    BUDGET_PAR_RUN, PAGES_PAR_PHASE, RUN_CHAUD, RUN_STABLE, SONDES_HUBS,
    annoncer, chargements, compter_chargement, depassement, estimer,
)
from tests.test_search_request import requete_aller_retour

# 2 départs × 1 arrivée, 12 dates de test sur la fenêtre de la requête.
ROUTES = 2
PAGES_PREFILTRE_FROID = ROUTES * 12


def _entree(age_jours):
    return {"is_valid": True, "hot_zones": [],
            "checked_at": (datetime.now()
                           - timedelta(days=age_jours)).isoformat()}


def _prefiltre_chaud():
    with open(prefilter.ROUTE_VALIDITY_FILE, "w") as f:
        json.dump({"CDG->LIM": _entree(1), "ORY->LIM": _entree(1)}, f)


# ---------- les repères ----------

def test_les_reperes_se_DERIVENT_et_ne_sont_pas_poses():
    """Les RELATIONS, pas les valeurs.

    Ce test figeait `RUN_CHAUD == 166` et `RUN_STABLE == 204`. Il a cassé le
    2026-11-07 quand `PAGES_PAR_PHASE` a été corrigé sur une MESURE (panneaux
    30 → 139, tronçons 105 → 26) — alors que rien de ce qu'il protège
    n'avait changé. Un test qui gèle un nombre mesuré s'oppose à la mesure
    suivante ; ce qui mérite d'être épinglé, c'est que les repères se
    DÉRIVENT les uns des autres.
    """
    assert RUN_CHAUD == sum(PAGES_PAR_PHASE.values())
    assert SONDES_HUBS == 315
    assert round(RUN_CHAUD + 192 / 7 + 315 / 30) == RUN_STABLE
    assert RUN_CHAUD < RUN_STABLE < BUDGET_PAR_RUN, (
        "le budget doit rester au-dessus du régime stable")


def test_l_estimation_additionne_le_froid_au_run_chaud():
    tout = tuple(PAGES_PAR_PHASE)
    assert estimer(tout) == RUN_CHAUD
    assert estimer(tout, prefiltre=192) == RUN_CHAUD + 192
    assert estimer(tout, prefiltre=192, hubs_froids=True) == (
        RUN_CHAUD + 192 + SONDES_HUBS)


def test_le_rapport_de_fin_donne_les_deux_reperes(capsys):
    for _ in range(10):
        compter_chargement()
    capsys.readouterr()
    main._rapporter_charge()
    sortie = capsys.readouterr().out
    assert f"~{RUN_CHAUD}" in sortie and f"~{RUN_STABLE}" in sortie
    assert "10 chargements" in sortie


# ---------- ce que chaque cache dit de sa chaleur ----------

def test_un_prefiltre_sans_cache_est_froid_pour_toutes_les_routes():
    assert prefilter.chargements_a_prevoir(
        requete_aller_retour()) == PAGES_PREFILTRE_FROID


def test_un_prefiltre_en_cache_frais_ne_coute_rien():
    _prefiltre_chaud()
    assert prefilter.chargements_a_prevoir(requete_aller_retour()) == 0


def test_seules_les_routes_perimees_comptent():
    with open(prefilter.ROUTE_VALIDITY_FILE, "w") as f:
        json.dump({"CDG->LIM": _entree(1), "ORY->LIM": _entree(8)}, f)
    assert prefilter.chargements_a_prevoir(
        requete_aller_retour()) == PAGES_PREFILTRE_FROID // 2


def test_forcer_le_prefiltre_ignore_le_cache():
    _prefiltre_chaud()
    assert prefilter.chargements_a_prevoir(
        requete_aller_retour(), force_refresh=True) == PAGES_PREFILTRE_FROID


def test_des_hubs_en_cache_pour_ce_perimetre_sont_chauds():
    r = requete_aller_retour()
    arrivees, cle = hub_discovery._cle_de_cache(r)
    assert hub_discovery.hubs_en_cache(r) is False
    hub_discovery._save_discovery(["MAD"], arrivees, **cle)
    assert hub_discovery.hubs_en_cache(r) is True


def test_des_hubs_calcules_pour_un_autre_perimetre_sont_froids():
    r = requete_aller_retour()
    arrivees, cle = hub_discovery._cle_de_cache(r)
    hub_discovery._save_discovery(["MAD"], arrivees,
                                  **{**cle, "max_hubs": cle["max_hubs"] + 1})
    assert hub_discovery.hubs_en_cache(r) is False


# ---------- l'annonce ----------

def test_l_annonce_nomme_le_total_et_le_froid(capsys):
    annoncer(tuple(PAGES_PAR_PHASE), prefiltre=192)
    sortie = " ".join(capsys.readouterr().out.split())
    assert f"~{RUN_CHAUD + 192} pages" in sortie and "préfiltre froid : 192" in sortie
    assert f"~{RUN_CHAUD}" in sortie and f"~{RUN_STABLE}" in sortie


def test_l_annonce_d_un_run_chaud_ne_parle_pas_de_froid(capsys):
    annoncer(tuple(PAGES_PAR_PHASE))
    sortie = capsys.readouterr().out
    assert f"~{RUN_CHAUD} pages" in sortie and "froid" not in sortie


def test_un_mode_a_recherches_inconnues_dit_qu_il_ne_donne_qu_un_plancher(
        capsys):
    annoncer(("troncons", "panneaux"), incomplet=True)
    attendu = PAGES_PAR_PHASE["troncons"] + PAGES_PAR_PHASE["panneaux"]
    assert f"au moins ~{attendu} pages" in capsys.readouterr().out


def test_le_froid_annonce_releve_le_budget_et_pas_plus(capsys):
    """Un préfiltre froid annoncé n'est pas une dérive : pas de 🚨 pour lui.
    Mais le budget ne monte que de ce qui a été annoncé."""
    annoncer(tuple(PAGES_PAR_PHASE), prefiltre=192)
    assert charge.budget() == BUDGET_PAR_RUN + 192
    for _ in range(BUDGET_PAR_RUN + 192):
        compter_chargement()
    assert depassement() is False
    compter_chargement()
    assert depassement() is True


# ---------- le montage : `main` interroge les vrais caches, avant de dépenser ----------

@pytest.fixture
def journal(monkeypatch):
    import config

    evenements = []
    monkeypatch.setattr(config, "SELF_TRANSFER_HUBS", None)
    monkeypatch.setattr(config, "USE_HUB_DISCOVERY", True)
    monkeypatch.setattr(main, "USE_CALENDAR_PHASE", True)

    def travail(*_a, **_k):
        evenements.append("DÉPENSE")
        return []

    monkeypatch.setattr(main, "_run_phase1_then_phase2", travail)
    monkeypatch.setattr(main, "run_google_flights_scraper", travail)
    monkeypatch.setattr(main, "run_self_transfer_builder", travail)
    monkeypatch.setattr(main, "resolve_hubs", lambda _r: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: [])
    monkeypatch.setattr(main, "enrich_with_booking_panels",
                        lambda f, _r: f)
    monkeypatch.setattr(main, "print_final_report", lambda *_: None)
    return evenements


def test_main_annonce_un_prefiltre_et_des_hubs_froids_avant_de_depenser(
        monkeypatch, capsys, journal):
    original = main._annoncer_charge

    def trace(*a, **k):
        journal.append("ANNONCE")
        return original(*a, **k)

    monkeypatch.setattr(main, "_annoncer_charge", trace)
    main.main(requete_aller_retour())
    assert journal[:2] == ["ANNONCE", "DÉPENSE"]
    sortie = " ".join(capsys.readouterr().out.split())
    total = RUN_CHAUD + PAGES_PREFILTRE_FROID + SONDES_HUBS
    assert f"~{total} pages" in sortie
    assert f"préfiltre froid : {PAGES_PREFILTRE_FROID}" in sortie
    assert f"hubs froids : ~{SONDES_HUBS}" in sortie


def test_main_annonce_le_run_chaud_quand_les_deux_caches_le_sont(
        capsys, journal):
    r = requete_aller_retour()
    _prefiltre_chaud()
    arrivees, cle = hub_discovery._cle_de_cache(r)
    hub_discovery._save_discovery(["MAD"], arrivees, **cle)
    main.main(r)
    annonce = next(ligne for ligne in capsys.readouterr().out.splitlines()
                   if "📏" in ligne)
    assert f"~{RUN_CHAUD} pages" in annonce and "froid" not in annonce


def test_des_hubs_forces_par_la_config_ne_coutent_aucune_sonde(
        monkeypatch, capsys, journal):
    import config

    monkeypatch.setattr(config, "SELF_TRANSFER_HUBS", ["YUL"])
    monkeypatch.setattr(main, "load_flights_from_csv",
                        lambda *a, **k: ["un résultat"])
    monkeypatch.setattr(main, "filter_offers", lambda f, _r: f)
    main.main_self_transfer_only(requete_aller_retour())
    sortie = capsys.readouterr().out
    assert "hubs froids" not in sortie
    attendu = PAGES_PAR_PHASE["troncons"] + PAGES_PAR_PHASE["panneaux"]
    assert f"~{attendu} pages" in sortie


def test_force_prefilter_annonce_le_prefiltre_meme_chaud(
        monkeypatch, capsys):
    import prefilter as pf

    _prefiltre_chaud()
    monkeypatch.setattr(pf, "prefilter_routes", lambda *a, **k: None)
    main.main_force_prefilter(requete_aller_retour())
    assert f"~{PAGES_PREFILTRE_FROID} pages" in capsys.readouterr().out


def test_force_hubs_annonce_les_sondes_meme_avec_des_hubs_en_cache(
        monkeypatch, capsys):
    from scrapers import hub_discovery as hd

    r = requete_aller_retour()
    arrivees, cle = hd._cle_de_cache(r)
    hd._save_discovery(["MAD"], arrivees, **cle)
    monkeypatch.setattr(hd, "discover_hubs", lambda *a, **k: None)
    main.main_force_hubs(r)
    assert f"~{SONDES_HUBS} pages" in capsys.readouterr().out


def test_legacy_annonce_un_plancher_et_les_hubs_froids(capsys, journal):
    """`--legacy` dépense le préfiltre comme les autres : il doit le dire.

    Il ne passe aucun `combos_override`, donc c'est le scraper qui préfiltre
    (`fast_flights_scraper.py:502`). Annoncer 0 page de préfiltre laissait
    jusqu'à 192 pages hors de l'estimation — et, le budget n'étant pas
    relevé d'autant, faisait crier l'alerte sur un démarrage à froid
    légitime. Une alerte qui se trompe est une alerte qu'on apprend à
    ignorer.
    """
    main.main_legacy(requete_aller_retour())
    sortie = " ".join(capsys.readouterr().out.split())
    attendu = (PAGES_PAR_PHASE["troncons"] + PAGES_PAR_PHASE["panneaux"]
               + SONDES_HUBS + PAGES_PREFILTRE_FROID)
    assert f"au moins ~{attendu} pages" in sortie


def test_google_only_annonce_le_prefiltre_sans_les_hubs(capsys, journal,
                                                         monkeypatch):
    monkeypatch.setattr(main, "load_flights_from_csv", lambda *a, **k: [])
    main.main_google_only(requete_aller_retour())
    sortie = " ".join(capsys.readouterr().out.split())
    attendu = (PAGES_PAR_PHASE["calendrier"] + PAGES_PAR_PHASE["phase2"]
               + PAGES_PAR_PHASE["panneaux"] + PAGES_PREFILTRE_FROID)
    assert f"~{attendu} pages" in sortie and "hubs froids" not in sortie


def test_discover_hubs_annonce_des_hubs_froids(monkeypatch, capsys):
    from scrapers import hub_discovery as hd

    monkeypatch.setattr(hd, "discover_hubs", lambda *a, **k: None)
    main.main_discover_hubs(requete_aller_retour())
    assert f"~{SONDES_HUBS} pages" in capsys.readouterr().out


def test_calendar_only_annonce_le_prefiltre_et_le_calendrier(
        monkeypatch, capsys, tmp_path):
    async def rien(*_a):
        return []

    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(prefilter, "prefilter_routes_async", rien)
    from scrapers import calendar_picker_scraper as cps
    monkeypatch.setattr(cps, "run_calendar_picker_scraper_async", rien)
    main.main_calendar_only(requete_aller_retour())
    total = PAGES_PAR_PHASE["calendrier"] + PAGES_PREFILTRE_FROID
    assert f"~{total} pages" in capsys.readouterr().out


# ---------- le compteur ne perd aucune mise à jour (5 workers) ----------

def test_le_compteur_compte_exactement():
    for _ in range(7):
        compter_chargement()
    assert chargements() == 7


def test_chaque_appel_concurrent_recoit_un_rang_distinct():
    """`n += 1` n'est pas atomique : deux fils lisent le même n, une mise à
    jour est perdue, et la charge est SOUS-ESTIMÉE — du mauvais côté pour un
    compteur anti-bridage. Le rang rendu à chaque appel est la preuve : 100 000
    appels depuis 5 fils doivent recevoir 100 000 rangs distincts, 1..N."""
    ancien = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)       # force des bascules de fil fréquentes
    rangs = [[] for _ in range(5)]
    try:
        def tire(mes_rangs):
            for _ in range(20_000):
                mes_rangs.append(compter_chargement())

        fils = [threading.Thread(target=tire, args=(r,)) for r in rangs]
        for f in fils:
            f.start()
        for f in fils:
            f.join()
    finally:
        sys.setswitchinterval(ancien)
    tous = [n for r in rangs for n in r]
    assert sorted(tous) == list(range(1, 100_001))
    assert chargements() == 100_000


def test_le_compteur_est_une_operation_atomique_du_langage():
    """Épingle le moyen, que la course ci-dessus ne démontre pas toujours :
    sous CPython 3.14 même `n += 1` ne perd presque jamais de mise à jour."""
    import itertools

    assert isinstance(charge._nouveau_compteur(), itertools.count)
