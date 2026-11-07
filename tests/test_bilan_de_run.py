"""Le bilan d'un run (charge, régime) survit à l'exception et précède les tables.

  * I5 : un run qui meurt en route rapporte quand même ce qu'il a dépensé —
    c'est le run pathologique qui a le plus de chances de mourir, et c'est de
    lui qu'il faut connaître la charge ;
  * I6 : la mise en garde qui invalide le rapport (origines mélangées, régime
    non certifié) s'imprime AVANT les tables qu'elle invalide.

Aucun test ne touche le réseau.
"""

import pytest

import fast_flights_patch as ffp
import main
from fast_flights_patch import controler_session
from scrapers.charge import compter_chargement
from tests.test_audit_equivalence import _offre
from tests.test_search_request import requete_aller_retour

MODES_AVEC_RAPPORT = ["main", "main_legacy", "main_google_only",
                      "main_self_transfer_only"]
TABLES = "<<TABLES DU RAPPORT>>"


class _Panne(Exception):
    pass


@pytest.fixture
def pipeline(monkeypatch):
    """Vrais contrôles de session (sonde vivante), travail doublé."""
    async def vivante(_profil, **_):      # `gardien=` ignoré : rien n'est ouvert
        return "https://myaccount.google.com/"

    monkeypatch.setattr(ffp, "_sonder_session", vivante)
    monkeypatch.setattr(ffp, "controler_session", controler_session)
    monkeypatch.setattr(main, "USE_CALENDAR_PHASE", False)
    monkeypatch.setattr(main, "run_google_flights_scraper",
                        lambda *a, **k: [])
    monkeypatch.setattr(main, "run_self_transfer_builder",
                        lambda *a, **k: [])
    monkeypatch.setattr(main, "resolve_hubs", lambda _r: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank",
                        lambda *a, **k: [_offre(500.0, 500.0,
                                                origine_prix="ota")] * 2)
    monkeypatch.setattr(main, "enrich_with_booking_panels",
                        lambda f, _r: f)
    monkeypatch.setattr(main, "print_final_report",
                        lambda *_: print(TABLES))
    monkeypatch.setattr(main, "load_flights_from_csv",
                        lambda *a, **k: [_offre(500.0, 500.0)])
    monkeypatch.setattr(main, "filter_offers", lambda f, _r: f)


def _panne_au_milieu(monkeypatch, mode):
    """Dépense 40 pages, puis meurt dans le travail propre au mode."""
    def meurt(*_a, **_k):
        for _ in range(40):
            compter_chargement()
        raise _Panne("le réseau a lâché")

    cible = {"main": "run_google_flights_scraper",
             "main_legacy": "run_google_flights_scraper",
             "main_google_only": "run_google_flights_scraper",
             "main_self_transfer_only": "run_self_transfer_builder"}[mode]
    monkeypatch.setattr(main, cible, meurt)


# ---------- I5 ----------

@pytest.mark.parametrize("mode", MODES_AVEC_RAPPORT)
def test_un_run_qui_meurt_rapporte_sa_charge_et_son_regime(
        monkeypatch, capsys, pipeline, mode):
    _panne_au_milieu(monkeypatch, mode)
    with pytest.raises(_Panne):
        getattr(main, mode)(requete_aller_retour())
    sortie = capsys.readouterr().out
    assert "40 chargements de page" in sortie
    assert "Régime de prix" in sortie


@pytest.mark.parametrize("mode", MODES_AVEC_RAPPORT)
def test_un_run_mort_avant_son_classement_ne_certifie_pas_l_agence(
        monkeypatch, capsys, pipeline, mode):
    """Session vivante partout, mais aucun prix classé : rien à certifier."""
    _panne_au_milieu(monkeypatch, mode)
    with pytest.raises(_Panne):
        getattr(main, mode)(requete_aller_retour())
    sortie = capsys.readouterr().out
    assert "agence sur tout le run" not in sortie
    assert "prix non vérifiés" in sortie


@pytest.mark.parametrize("mode", [
    "main_force_prefilter", "main_discover_hubs", "main_force_hubs"])
def test_les_modes_de_sondage_rapportent_aussi_la_charge_en_cas_de_panne(
        monkeypatch, capsys, pipeline, mode):
    """Le préfiltrage coûte 192 pages : c'est là que la dépense se perd."""
    import prefilter
    from scrapers import hub_discovery

    def meurt(*_a, **_k):
        for _ in range(40):
            compter_chargement()
        raise _Panne("x")

    monkeypatch.setattr(prefilter, "prefilter_routes", meurt)
    monkeypatch.setattr(hub_discovery, "discover_hubs", meurt)
    with pytest.raises(_Panne):
        getattr(main, mode)(requete_aller_retour())
    assert "40 chargements de page" in capsys.readouterr().out


def test_calendar_only_rapporte_aussi_la_charge_en_cas_de_panne(
        monkeypatch, capsys, pipeline, tmp_path):
    import prefilter

    async def meurt(_r):
        for _ in range(40):
            compter_chargement()
        raise _Panne("x")

    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(prefilter, "prefilter_routes_async", meurt)
    with pytest.raises(_Panne):
        main.main_calendar_only(requete_aller_retour())
    assert "40 chargements de page" in capsys.readouterr().out


def test_un_rapport_qui_echoue_ne_masque_pas_l_exception_d_origine(
        monkeypatch, capsys, pipeline):
    def casse(*_a, **_k):
        raise RuntimeError("le rapport lui-même casse")

    _panne_au_milieu(monkeypatch, "main_legacy")
    monkeypatch.setattr(main, "_rapporter_regime", casse)
    with pytest.raises(_Panne):
        main.main_legacy(requete_aller_retour())
    assert "rapport de fin de run impossible" in capsys.readouterr().out


def test_un_run_qui_se_passe_bien_ne_rapporte_qu_une_fois(
        capsys, pipeline):
    main.main_legacy(requete_aller_retour())
    assert capsys.readouterr().out.count("Régime de prix") == 1


# ---------- I6 ----------

@pytest.mark.parametrize("mode", MODES_AVEC_RAPPORT)
def test_la_mise_en_garde_precede_les_tables(
        monkeypatch, capsys, pipeline, mode):
    """Un classement mélangeant agence et compagnie : la ligne qui le dit doit
    se lire AVANT les tables, pas après."""
    monkeypatch.setattr(
        main, "aggregate_and_rank",
        lambda *a, **k: [_offre(500.0, 500.0, origine_prix="ota"),
                         _offre(600.0, 600.0, origine_prix="compagnie")])
    getattr(main, mode)(requete_aller_retour())
    sortie = capsys.readouterr().out
    assert TABLES in sortie
    assert sortie.index("1 compagnie") < sortie.index(TABLES)
    assert sortie.index("Régime de prix") < sortie.index(TABLES)


# ════════ le filet, rapporté — sans quoi le mécanisme est invisible ════════
#
# Même raison que `lectures_evitees` : « sans ce compte l'économie reste
# invisible et personne ne saura si le mécanisme sert encore ».


def test_le_rapport_dit_ce_que_le_filet_a_recupere(capsys, monkeypatch):
    import main
    from scrapers import booking_enrichment

    monkeypatch.setattr(booking_enrichment, "filet_resolutions", lambda: 4)
    monkeypatch.setattr(booking_enrichment, "filet_sautees", lambda: 2)
    main._rapporter_plancher()

    lignes = [l for l in capsys.readouterr().out.splitlines()
              if "filet" in l.lower()]
    assert len(lignes) == 1, lignes
    assert "4" in lignes[0] and "2" in lignes[0], lignes[0]


def test_sans_filet_declenche_aucune_ligne_n_est_imprimee(capsys, monkeypatch):
    """Une ligne à zéro ferait croire à une panne. Le silence est
    l'information — même convention que le taux de panneaux appauvris."""
    import main
    from scrapers import booking_enrichment

    monkeypatch.setattr(booking_enrichment, "filet_resolutions", lambda: 0)
    monkeypatch.setattr(booking_enrichment, "filet_sautees", lambda: 0)
    main._rapporter_plancher()
    assert "filet" not in capsys.readouterr().out.lower()


# Le rechargement de recherche se rapporte comme le filet : sans ce compte,
# une page dépensée pour rien reste invisible, et personne ne saura si le
# mécanisme paie. MESURÉ le 2026-11-07 : son premier tir réel n'a rien gagné.


def test_le_rapport_dit_les_rechargements_et_ceux_sans_gain(capsys, monkeypatch):
    import main
    import fast_flights_patch

    monkeypatch.setattr(fast_flights_patch, "rechargements_tentes", lambda: 7)
    monkeypatch.setattr(fast_flights_patch, "rechargements_sans_gain", lambda: 3)
    main._rapporter_plancher()

    lignes = [l for l in capsys.readouterr().out.splitlines()
              if "rechargement" in l.lower()]
    assert len(lignes) == 1, lignes
    assert "7" in lignes[0] and "3" in lignes[0], lignes[0]


def test_sans_rechargement_aucune_ligne_n_est_imprimee(capsys, monkeypatch):
    """Même convention que le filet : une ligne à zéro ferait croire à une
    panne, le silence est l'information."""
    import main
    import fast_flights_patch

    monkeypatch.setattr(fast_flights_patch, "rechargements_tentes", lambda: 0)
    monkeypatch.setattr(fast_flights_patch, "rechargements_sans_gain", lambda: 0)
    main._rapporter_plancher()
    assert "rechargement" not in capsys.readouterr().out.lower()
