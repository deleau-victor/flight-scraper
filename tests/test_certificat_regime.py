"""« Agence sur tout le run » est un certificat : il exige une preuve de PRIX.

Le régime se déduit de la session, jamais du contenu de la page. Session
vivante à chaque frontière + prix OTA pas encore descendus = 676 € étiqueté
`ota`. Ces tests défendent trois choses :

  * la SORTE de prix de chaque ligne est comptée et dite (critère 3) ;
  * le certificat n'est jamais délivré quand une ligne n'est pas au prix
    d'agence, ni quand l'audit d'équivalence a signalé quoi que ce soit ;
  * faute de preuve, la ligne dit ce qui est SU (la session), pas plus.

Aucun test ne touche le réseau.
"""

import pytest

import fast_flights_patch as ffp
import main
from fast_flights_patch import controler_session, rapport_regime
from scrapers import prix
from tests.test_audit_equivalence import _offre
from tests.test_search_request import requete_aller_retour

VIVANTE = "https://myaccount.google.com/"
CERTIFICAT = "agence sur tout le run"


def _lignes(agence=0, compagnie=0, inconnue=0):
    return ([_offre(571.0, 571.0, origine_prix="ota")] * agence
            + [_offre(571.0, 571.0, origine_prix="compagnie")] * compagnie
            + [_offre(571.0, 571.0, origine_prix="")] * inconnue)


# ---------- le compte (C3) ----------

def test_la_repartition_compte_trois_sortes():
    assert prix.repartition_origines(_lignes(54, 20, 7)) == (54, 20, 7)


def test_une_origine_vide_ne_compte_jamais_comme_agence():
    assert prix.repartition_origines(_lignes(inconnue=3)) == (0, 0, 3)


def test_la_ligne_d_origines_nomme_le_melange_et_le_remede(capsys):
    main._rapporter_origines(_lignes(54, 27))
    sortie = " ".join(capsys.readouterr().out.split())
    assert "81 lignes : 54 agence, 27 compagnie" in sortie
    assert "run antérieur dégradé" in sortie
    assert "--clear-cache" in sortie


def test_la_ligne_d_origines_nomme_les_origines_inconnues(capsys):
    main._rapporter_origines(_lignes(2, 0, 5))
    assert "5 d'origine inconnue" in capsys.readouterr().out


def test_un_classement_entierement_agence_le_dit_sans_alarme(capsys):
    main._rapporter_origines(_lignes(12))
    sortie = capsys.readouterr().out
    assert "12 lignes : toutes étiquetées prix d'agence" in sortie
    assert "⚠️" not in sortie


def test_sans_ligne_la_ligne_d_origines_se_tait(capsys):
    main._rapporter_origines([])
    assert capsys.readouterr().out == ""


# ---------- le certificat (C3 + C1) ----------

@pytest.fixture
def session_vivante(monkeypatch):
    ffp._noter_regime("ota")


def test_sans_contre_indication_le_certificat_est_delivre(session_vivante):
    assert CERTIFICAT in rapport_regime(lignes_hors_agence=0,
                                        equivalence_hors=0,
                                        panneaux_audites=1)


def test_sans_aucun_panneau_audite_le_certificat_n_est_pas_delivre(
        session_vivante):
    """Rien ne contredit, mais rien ne prouve : pas de preuve côté prix."""
    ligne = rapport_regime(lignes_hors_agence=0, equivalence_hors=0,
                           panneaux_audites=0)
    assert CERTIFICAT not in ligne
    assert "session vivante à chaque frontière" in ligne
    assert "prix non vérifiés" in ligne and "aucun panneau audité" in ligne


@pytest.mark.parametrize("final", [[], None])
def test_un_run_sans_panneau_lu_ne_certifie_pas(
        capsys, run_vivant, final):
    """Montage : le vrai `_rapporter_regime`, classement vide ou inconnu."""
    main._rapporter_regime(final)
    assert CERTIFICAT not in capsys.readouterr().out


def test_un_run_dont_les_lignes_n_ont_pas_de_panneau_ne_certifie_pas(
        capsys, run_vivant):
    """Toutes étiquetées agence, mais aucune lue au panneau (`vendeur` vide)."""
    main._rapporter_regime([_offre(500.0, 500.0, vendeur="",
                                   origine_prix="ota")] * 3)
    assert CERTIFICAT not in capsys.readouterr().out


@pytest.mark.parametrize("hors_agence", [1, 27])
def test_une_seule_ligne_hors_agence_interdit_le_certificat(
        session_vivante, hors_agence):
    ligne = rapport_regime(lignes_hors_agence=hors_agence)
    assert CERTIFICAT not in ligne
    assert "session vivante à chaque frontière" in ligne
    assert "prix non vérifiés" in ligne
    assert f"{hors_agence} ligne(s)" in ligne


def test_un_classement_inconnu_interdit_le_certificat(session_vivante):
    ligne = rapport_regime(lignes_hors_agence=None)
    assert CERTIFICAT not in ligne and "prix non vérifiés" in ligne


def test_un_signalement_de_l_audit_interdit_le_certificat(session_vivante):
    ligne = rapport_regime(equivalence_hors=1)
    assert CERTIFICAT not in ligne
    assert "audit d'équivalence" in ligne and "prix non vérifiés" in ligne


def test_les_deux_motifs_se_cumulent(session_vivante):
    ligne = rapport_regime(lignes_hors_agence=2, equivalence_hors=3)
    assert "2 ligne(s)" in ligne and "3 panneau(x)" in ligne


# ---------- le montage : le vrai `_rapporter_regime` sur un vrai classement ----------

@pytest.fixture
def run_vivant(monkeypatch):
    """Vrais contrôles de session, sonde « vivante », reste du pipeline doublé."""
    async def vivante(_profil, **_):      # `gardien=` ignoré : rien n'est ouvert
        return VIVANTE

    monkeypatch.setattr(ffp, "_sonder_session", vivante)
    monkeypatch.setattr(ffp, "controler_session", controler_session)


def _termine(monkeypatch, final, mode="main_legacy"):
    monkeypatch.setattr(main, "USE_CALENDAR_PHASE", False)
    monkeypatch.setattr(main, "run_google_flights_scraper", lambda *a, **k: [])
    monkeypatch.setattr(main, "run_self_transfer_builder", lambda *a, **k: [])
    monkeypatch.setattr(main, "resolve_hubs", lambda _r: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: final)
    monkeypatch.setattr(main, "enrich_with_booking_panels", lambda f, _r: f)
    monkeypatch.setattr(main, "print_final_report", lambda *_: None)
    monkeypatch.setattr(main, "load_flights_from_csv",
                        lambda *a, **k: [_offre(500.0, 500.0)])
    monkeypatch.setattr(main, "filter_offers", lambda f, _r: f)
    getattr(main, mode)(requete_aller_retour())


MODES_AVEC_RAPPORT = ["main", "main_legacy", "main_google_only",
                      "main_self_transfer_only"]


@pytest.mark.parametrize("mode", MODES_AVEC_RAPPORT)
def test_un_classement_sain_obtient_le_certificat(
        monkeypatch, capsys, run_vivant, mode):
    """Le versant positif, par mode : prouve que chacun PASSE son classement
    au rapport (sans lui, le certificat serait refusé, `None` = inconnu)."""
    _termine(monkeypatch, _lignes(agence=5), mode=mode)
    assert CERTIFICAT in capsys.readouterr().out


def test_sans_classement_connu_le_rapport_ne_certifie_pas(
        capsys, run_vivant):
    """Un run mort avant d'avoir classé n'a rien à certifier."""
    main._rapporter_regime(None)
    sortie = capsys.readouterr().out
    assert CERTIFICAT not in sortie and "prix non vérifiés" in sortie


def test_un_cache_degrade_reutilise_par_un_run_sain_n_obtient_pas_le_certificat(
        monkeypatch, capsys, run_vivant):
    """LE scénario : session vivante partout, mais 27 des 81 lignes sortent du
    cache d'un run dégradé. L'ancien rapport disait « agence sur tout le run »."""
    _termine(monkeypatch, _lignes(54, 27))
    sortie = " ".join(capsys.readouterr().out.split())
    assert "81 lignes : 54 agence, 27 compagnie" in sortie
    assert CERTIFICAT not in sortie
    assert "prix non vérifiés" in sortie


def test_une_ligne_sans_origine_n_obtient_pas_le_certificat(
        monkeypatch, capsys, run_vivant):
    _termine(monkeypatch, _lignes(4, 0, 1))
    assert CERTIFICAT not in capsys.readouterr().out


def test_un_audit_qui_signale_n_obtient_pas_le_certificat(
        monkeypatch, capsys, run_vivant):
    """676 € au prix de recherche, 571 € au panneau : le jeton n'agit pas."""
    suspecte = _offre(676.0, 571.0, origine_prix="ota")
    _termine(monkeypatch, [suspecte] * 3)
    sortie = capsys.readouterr().out
    assert CERTIFICAT not in sortie
    assert "audit d'équivalence" in sortie


@pytest.mark.parametrize("mode", MODES_AVEC_RAPPORT)
def test_les_modes_passent_le_classement_au_rapport(
        monkeypatch, capsys, run_vivant, mode):
    _termine(monkeypatch, _lignes(1, 1), mode=mode)
    assert CERTIFICAT not in capsys.readouterr().out


def test_le_rechargement_csv_dit_aussi_les_origines(monkeypatch, capsys):
    monkeypatch.setattr(main, "load_flights_from_csv",
                        lambda *a, **k: _lignes(3, 2))
    monkeypatch.setattr(main, "filter_offers", lambda f, _r: f)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda f, s, r: f + s)
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "print_final_report", lambda *_: None)
    main.main_from_csv(requete_aller_retour())
    assert "compagnie" in capsys.readouterr().out
