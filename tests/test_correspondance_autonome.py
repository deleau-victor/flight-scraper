"""Les offres « Correspondance autonome » de Google deviennent une source.

Google construit lui-même des voyages en deux billets séparés et les fait
remonter dans ses résultats. Sans traitement elles arriveraient avec
`self_transfer=False` : sans la pénalité de SELF_TRANSFER_PENALTY, donc
devant nos propres constructions, et absentes du panneau « à réserver en 2
billets séparés ».

LIBELLÉ À CONFIRMER : seule la forme française « Correspondance autonome » a
été observée ; les recherches de production tournent en `hl=en`. Les tests
ci-dessous figent le COMPORTEMENT (marquage, pénalité, panneau, montage),
pas la certitude du libellé anglais.

Aucun test ne touche le réseau.
"""
import asyncio
from datetime import date
from types import SimpleNamespace

import pytest

import scrapers.fast_flights_scraper as ffs
from aggregator import deduplicate
from config import SELF_TRANSFER_PENALTY
from display import source_badge
from models import FlightOffer
from reporting import _render_dashboard, _render_self_transfer_blocks
from scrapers.fast_flights_scraper import (
    MOTIF_CORRESPONDANCE_AUTONOME,
    SOURCE_GOOGLE_SELF_TRANSFER,
    est_correspondance_autonome,
    flight_to_offer,
)

D1, D2 = date(2027, 4, 28), date(2027, 5, 21)


def _vol(name="Avianca", price="700", stops=1):
    return SimpleNamespace(
        name=name, price=price, duration="14 hr 0 min", stops=stops,
        departure="6:00 AM on Wed, Apr 28", arrival="9:00 PM on Wed, Apr 28",
        arrival_time_ahead="", is_best=False, segments=(),
    )


def _offre(**kw):
    return flight_to_offer(_vol(**kw), D1, D2, 24, "ORY", "LIM", "typical")


# ─── marquage ───

def test_une_correspondance_autonome_est_marquee_self_transfer():
    o = _offre(name="Correspondance autonome")
    assert o.self_transfer is True
    assert o.source == SOURCE_GOOGLE_SELF_TRANSFER == "google_self_transfer"


def test_un_vol_ordinaire_reste_un_vol_google_ordinaire():
    o = _offre(name="Avianca")
    assert o.self_transfer is False
    assert o.source == "google_flights"


def test_elle_prend_la_penalite_self_transfer():
    """Sinon elle devance nos constructions de 80 € en étant le même genre
    d'itinéraire."""
    auto = _offre(name="Correspondance autonome", price="700")
    direct = _offre(name="Avianca", price="700")
    assert auto.score == direct.score + SELF_TRANSFER_PENALTY
    assert auto.score > direct.score


@pytest.mark.parametrize("libelle", [
    "Correspondance autonome", "correspondance AUTONOME",
    "Self-transfer", "self transfer", "SELF-CONNECT",
    "Separate tickets", "Billets séparés",
])
def test_le_motif_accepte_sans_casse_plusieurs_formes(libelle):
    assert est_correspondance_autonome(SimpleNamespace(name=libelle))


@pytest.mark.parametrize("nom", ["Avianca", "Air France, KLM", "", None, "N/A"])
def test_le_motif_ne_reconnait_pas_une_compagnie(nom):
    assert not est_correspondance_autonome(SimpleNamespace(name=nom))


def test_le_motif_est_une_constante_documentee_a_confirmer():
    assert MOTIF_CORRESPONDANCE_AUTONOME.flags & __import__("re").IGNORECASE
    doc_source = open(ffs.__file__, encoding="utf-8").read()
    assert "À CONFIRMER" in doc_source


# ─── panneau, tableau de bord, badge ───

def test_elle_apparait_dans_le_panneau_des_billets_separes():
    auto = _offre(name="Correspondance autonome")
    direct = _offre(name="Avianca")
    panneaux = _render_self_transfer_blocks([auto, direct])
    assert panneaux, "le panneau « 2 billets séparés » est absent"
    texte = "\n".join(str(p.renderable) for p in panneaux)
    assert "TOP 10 SELF-TRANSFER" in texte
    assert "Correspondance autonome" in texte
    assert "Avianca" not in texte


def test_sans_correspondance_autonome_le_panneau_est_absent():
    assert _render_self_transfer_blocks([_offre(name="Avianca")]) == []


def test_le_badge_distingue_cette_source():
    assert "GF-ST" in source_badge(SOURCE_GOOGLE_SELF_TRANSFER).plain
    assert source_badge(SOURCE_GOOGLE_SELF_TRANSFER).plain != \
        source_badge("google_flights").plain


def test_le_tableau_de_bord_la_compte_cote_self_transfer():
    flights = [_offre(name="Correspondance autonome"), _offre(name="Avianca")]
    texte = str(_render_dashboard(flights).renderable)
    assert "1 GF" in texte and "1 ST" in texte


def test_la_deduplication_garde_une_correspondance_autonome_marquee():
    auto = _offre(name="Correspondance autonome")
    kept = deduplicate([auto])
    assert kept[0].self_transfer is True


# ─── le montage : process_combo, pas seulement flight_to_offer ───

class _Tracker:
    async def record(self, **kw):
        pass


class _Requete:
    def accepts_price(self, p):
        return True

    def accepts_duration(self, d):
        return True


def _traiter(monkeypatch, vols, top):
    res = SimpleNamespace(flights=vols, current_price="typical")
    monkeypatch.setattr(ffs, "USE_CACHE", True)
    monkeypatch.setattr(ffs, "get_round_trip_cache", lambda *a, **k: res)
    monkeypatch.setattr(ffs, "TOP_FLIGHTS_PER_COMBO", top)
    results: list = []

    async def go():
        await ffs.process_combo(
            1, 1, D1, D2, 24, "ORY", "LIM", _Requete(),
            asyncio.Lock(), results, _Tracker())
    asyncio.run(go())
    return results


def test_process_combo_pose_le_drapeau_sur_les_offres_collectees(monkeypatch):
    out = _traiter(monkeypatch, [
        _vol(name="Correspondance autonome", price="650"),
        _vol(name="Avianca", price="700"),
    ], top=5)
    par_nom = {o.compagnies: o for o in out}
    assert par_nom["Correspondance autonome"].self_transfer is True
    assert par_nom["Correspondance autonome"].source == "google_self_transfer"
    assert par_nom["Avianca"].self_transfer is False


def test_process_combo_classe_avec_la_penalite_avant_de_couper(monkeypatch):
    """650 € + 80 € de pénalité > 700 € : avec top=1, c'est le vol ordinaire
    qui doit rester. Trié sans la pénalité, la correspondance autonome
    passerait devant et évincerait un vol mieux classé."""
    out = _traiter(monkeypatch, [
        _vol(name="Correspondance autonome", price="650"),
        _vol(name="Avianca", price="700"),
    ], top=1)
    assert [o.compagnies for o in out] == ["Avianca"]


# ─── la ligne de diagnostic : un motif faux ne doit pas passer inaperçu ───

from scrapers.fast_flights_scraper import ligne_correspondances_autonomes


def test_zero_reconnue_nomme_la_constante_a_corriger():
    ligne = ligne_correspondances_autonomes([_offre(name="Avianca")])
    assert "Aucune" in ligne
    assert "MOTIF_CORRESPONDANCE_AUTONOME" in ligne


def test_reconnues_dit_lesquelles_et_reste_a_confirmer():
    ligne = ligne_correspondances_autonomes([
        _offre(name="Correspondance autonome"), _offre(name="Avianca")])
    assert "Correspondance autonome" in ligne
    assert "Avianca" not in ligne
    assert "à confirmer" in ligne and "MOTIF_CORRESPONDANCE_AUTONOME" in ligne
    assert ": 1 " in ligne


def test_la_ligne_est_imprimee_en_fin_de_run(monkeypatch, capsys):
    """Le montage : le run imprime la ligne, pas seulement la fonction."""
    res = SimpleNamespace(flights=[_vol(name="Correspondance autonome")],
                          current_price="typical")
    monkeypatch.setattr(ffs, "USE_CACHE", True)
    monkeypatch.setattr(ffs, "get_round_trip_cache", lambda *a, **k: res)
    monkeypatch.setattr(ffs, "cache_stats", lambda *a, **k: None)
    out = asyncio.run(ffs.run_google_flights_scraper_async(
        _Requete(), combos_override=[(D1, D2, 24, "ORY", "LIM")]))
    assert len(out) == 1
    assert "billets séparés reconnues" in capsys.readouterr().out
