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


# ════════ la charge MESURÉE, en face du modèle ════════
#
# L'estimateur tombe juste partout sauf sur tronçons+panneaux, agrégés entre
# deux frontières de journal : 135 prévus, 267 puis 304 réels. Sans cette
# ligne, l'écart reste un agrégat et `PAGES_PAR_PHASE` ne peut être corrigé
# qu'au jugé.


def test_le_rapport_met_la_charge_mesuree_en_face_du_modele(capsys, monkeypatch):
    import main
    from scrapers import charge

    monkeypatch.setattr(charge, "pages_par_passe",
                        lambda: {"tronçons": 237, "panneaux": 67})
    main._rapporter_plancher()

    ligne = [l for l in capsys.readouterr().out.splitlines() if "charge mesurée" in l]
    assert len(ligne) == 1, ligne
    assert "237" in ligne[0] and "67" in ligne[0]
    # Le MODÈLE à côté du réel : un chiffre seul ne dit pas qu'il faut agir.
    # Par la constante, et non par un littéral : ce test a été écrit AVANT la
    # correction de `PAGES_PAR_PHASE` et l'aurait bloquée.
    from scrapers.charge import PAGES_PAR_PHASE

    assert str(PAGES_PAR_PHASE["troncons"]) in ligne[0], ligne[0]
    assert str(PAGES_PAR_PHASE["panneaux"]) in ligne[0], ligne[0]


def test_sans_bloc_mesure_aucune_ligne_de_charge(capsys, monkeypatch):
    """Même convention que le filet et le plancher : le silence est
    l'information."""
    import main
    from scrapers import charge

    monkeypatch.setattr(charge, "pages_par_passe", dict)
    main._rapporter_plancher()
    assert "charge mesurée" not in capsys.readouterr().out


def test_l_enrichissement_MESURE_vraiment_sa_charge(monkeypatch):
    """Le CÂBLAGE, et non la fonction de mesure.

    `charge.mesurer` peut être parfaite et n'envelopper personne : retirer
    son `with` autour de l'enrichissement laissait les 1277 tests verts.
    C'est la forme exacte du défaut qui a rendu le filet inerte, puis le
    rechargement — on teste donc l'APPEL.
    """
    import main
    import config
    from scrapers import booking_enrichment, charge

    monkeypatch.setattr(charge, "_compteur", charge._nouveau_compteur())
    monkeypatch.setattr(charge, "_pages_par_passe", {})
    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)
    monkeypatch.setattr(main, "offres_a_afficher", lambda final, **k: final)

    async def faux_enrichissement(offers, **kwargs):
        for _ in range(7):
            charge.compter_chargement()
        return list(offers), []

    monkeypatch.setattr(booking_enrichment, "enrich_offers_async",
                        faux_enrichissement)

    class _Requete:
        baggage = "checked"

    main.enrich_with_booking_panels([], _Requete())
    assert charge.pages_par_passe().get("panneaux") == 7


def test_les_troncons_MESURENT_vraiment_leur_charge(monkeypatch):
    """Le câblage symétrique. Sans lui, retirer le `with` autour du
    constructeur self-transfer laissait tout vert — et c'est justement le
    bloc qu'on soupçonne de porter l'essentiel du dépassement."""
    import main
    from scrapers import charge

    monkeypatch.setattr(charge, "_compteur", charge._nouveau_compteur())
    monkeypatch.setattr(charge, "_pages_par_passe", {})
    monkeypatch.setattr(main, "resolve_hubs", lambda request: ["MAD"])
    monkeypatch.setattr(main, "_controler_session", lambda phase: None)

    def faux_constructeur(google_results, request, *, hubs):
        for _ in range(5):
            charge.compter_chargement()
        return []

    monkeypatch.setattr(main, "run_self_transfer_builder", faux_constructeur)

    main._run_self_transfer([], object())
    assert charge.pages_par_passe().get("tronçons") == 5
