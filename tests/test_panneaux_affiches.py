"""Le panneau n'est lu que pour les offres que le rapport imprime.

Le prix d'agence arrive avec la recherche : le panneau ne sert plus qu'au
vendeur, à la franchise bagage et aux liens. Aucun test ne touche le réseau.
"""
import inspect
from dataclasses import replace

import pytest

import config
import main as m
import reporting
from scrapers import charge
from scrapers.booking_enrichment import enrich_offers_async, outbound_segments_field
from scrapers.booking_panel import SegmentRef, TfsLeg
from tests.test_booking_enrichment_async import (
    D1, PANEL_HTML, RETURN_HTML, _no_throttle, _router, offer,
)


def _offre(i, **kw):
    """Une offre aller-retour épinglable, DISTINCTE (numéro de vol propre) :
    le mémo ne doit pas fondre deux offres en une seule lecture."""
    leg = TfsLeg(
        date=D1, from_iata="MAD", to_iata="LIM",
        segments=(SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                             number=str(100 + i), date=D1),),
    )
    return offer(segments=outbound_segments_field(leg),
                 prix_billet=500.0 + i, score=500.0 + i, **kw)


def _panneaux_lus(fetch):
    return [u for u in fetch.calls if "/booking?" in u]


def _fetch():
    return _router({"/search?": RETURN_HTML, "/booking?": PANEL_HTML})


@pytest.fixture
def offres_30():
    return [_offre(i) for i in range(30)]


async def _enrichir(offres, fetch, **kw):
    return await enrich_offers_async(
        offres, locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle, **kw)


async def test_seules_les_offres_a_afficher_voient_un_panneau(offres_30):
    fetch = _fetch()
    await _enrichir(offres_30, fetch, a_afficher=offres_30[:10])
    assert len(_panneaux_lus(fetch)) == 10


async def test_les_offres_non_affichees_gardent_leur_prix_et_leur_rang(offres_30):
    """Elles concourent toujours au classement — sur le prix de recherche."""
    enrichies, _ = await _enrichir(
        offres_30, _fetch(), a_afficher=offres_30[:10])
    assert len(enrichies) == 30
    non_affichees = [o for o in enrichies if not o.vendeur]
    assert len(non_affichees) == 20
    # Intactes : ni prix réservable inventé, ni score touché, ni étiquette.
    for o in non_affichees:
        origine = next(x for x in offres_30 if x.segments == o.segments)
        assert o == origine
    assert [o.vendeur for o in enrichies if o.vendeur] != []
    assert len([o for o in enrichies if o.vendeur]) == 10


async def test_sans_a_afficher_le_comportement_ne_change_pas(offres_30):
    """Les appelants qui ne connaissent pas ce paramètre gardent l'ancien."""
    fetch = _fetch()
    enrichies, _ = await _enrichir(offres_30, fetch)
    assert len(_panneaux_lus(fetch)) == 30
    assert all(o.vendeur for o in enrichies)


async def test_a_afficher_vide_ne_lit_aucun_panneau(offres_30):
    """`[]` n'est pas `None` : « rien à afficher » ne veut pas dire « tout »."""
    fetch = _fetch()
    enrichies, _ = await _enrichir(offres_30, fetch, a_afficher=[])
    assert fetch.calls == []
    assert len(enrichies) == 30


async def test_une_copie_de_l_offre_affichee_est_quand_meme_lue(offres_30):
    """L'appartenance est l'égalité : sinon la lecture s'éteindrait sans bruit."""
    fetch = _fetch()
    await _enrichir(offres_30, fetch,
                    a_afficher=[replace(o) for o in offres_30[:4]])
    assert len(_panneaux_lus(fetch)) == 4


async def test_le_compteur_de_chargements_baisse(offres_30):
    """Le but de la tâche, mesuré sur le compteur du compte connecté."""
    def compteur(fetch):
        async def f(url, ready):
            charge.compter_chargement()      # comme le vrai transport
            return await fetch(url, ready)
        return f

    await _enrichir(offres_30, compteur(_fetch()))
    avant = charge.chargements()
    await _enrichir(offres_30, compteur(_fetch()), a_afficher=offres_30[:10])
    apres = charge.chargements() - avant
    assert avant == 60            # 30 épinglages + 30 panneaux
    assert apres == 20            # 10 + 10
    assert apres < avant


# --- le calcul de « quoi afficher » : main ----------------------------------


def _classement(n=80, self_transfers=True):
    """Un classement trié par score, où prix et durée ne suivent PAS le score,
    pour que chaque liste tire des offres différentes."""
    offres = []
    for i in range(n):
        offres.append(replace(
            _offre(i), score=float(i),
            prix_billet=float(1000 - (i * 7) % 300),
            duree_min=500 + (i * 37) % 400,
            self_transfer=self_transfers and (i % 9 == 0),
        ))
    return offres


def test_les_tailles_de_main_sont_celles_de_reporting():
    def defaut(f):
        return inspect.signature(f).parameters["n"].default
    assert m.N_TOP_SCORE == defaut(reporting._render_top_score)
    assert m.N_TOP_PRIX == defaut(reporting._render_top_price)
    assert m.N_TOP_RAPIDES == defaut(reporting._render_top_fastest)
    # Le panneau self-transfer est codé en dur (`[:10]`) dans reporting.
    assert m.N_SELF_TRANSFER == 10


def test_a_afficher_est_l_union_dedupliquee_des_quatre_listes():
    final = _classement()
    attendu = set()
    attendu |= {id(f) for f in final[:45]}
    attendu |= {id(f) for f in sorted(final, key=lambda f: f.prix_billet)[:15]}
    attendu |= {id(f) for f in sorted(final, key=lambda f: f.duree_min)[:10]}
    attendu |= {id(f) for f in sorted(
        (f for f in final if f.self_transfer),
        key=lambda f: f.prix_billet)[:10]}
    res = m.offres_a_afficher(final)
    assert {id(f) for f in res} == attendu
    assert len(res) == len(attendu)                 # dédupliquée
    assert 45 < len(res) < len(final)               # l'union, pas une liste


def test_une_duree_inconnue_n_entre_pas_dans_les_plus_rapides():
    """`reporting` écarte `duree_min == 0` du top des rapides : la lire serait
    un chargement pour rien."""
    final = _classement()
    inconnue = replace(final[-1], duree_min=0, prix_billet=9999.0)
    final = final[:-1] + [inconnue]
    assert not any(f is inconnue for f in m.offres_a_afficher(final))


def test_une_offre_hors_des_trois_tops_mais_self_transfer_est_lue():
    final = _classement(200)
    st = [f for f in final if f.self_transfer]
    top_hors = [f for f in st
                if f not in final[:30]
                and f not in sorted(final, key=lambda f: f.prix_billet)[:15]
                and f not in sorted(final, key=lambda f: f.duree_min)[:10]]
    assert top_hors, "le jeu d'essai doit isoler au moins un self-transfer"
    res = m.offres_a_afficher(final)
    pris = sorted(st, key=lambda f: f.prix_billet)[:10]
    for f in pris:
        assert any(f is r for r in res)


def test_a_afficher_conserve_l_ordre_du_classement():
    final = _classement()
    res = m.offres_a_afficher(final)
    assert res == [f for f in final if any(f is r for r in res)]


# --- le MONTAGE : main passe bien `a_afficher` à l'enrichissement -----------


def test_main_passe_a_afficher_a_l_enrichissement(monkeypatch):
    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)
    final = _classement()
    vu = {}

    async def faux(offres, **kw):
        vu.update(kw)
        vu["offres"] = offres
        return list(offres), []
    monkeypatch.setattr(
        "scrapers.booking_enrichment.enrich_offers_async", faux)

    m.enrich_with_booking_panels(
        final, type("R", (), {"baggage": "checked"})())
    assert "a_afficher" in vu
    assert vu["a_afficher"] == m.offres_a_afficher(final)
    assert len(vu["a_afficher"]) < len(final)
    assert len(vu["offres"]) == len(final)       # le classement reste entier


def test_de_bout_en_bout_main_lit_moins_de_panneaux_que_d_offres(monkeypatch):
    """Les deux pièces ensemble, transport factice : le nombre de panneaux
    réellement demandés est celui de l'union, pas celui du classement."""
    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)
    # Sans self-transfer : leurs segments ont un autre format, que `_offre`
    # ne fabrique pas ; ce test mesure le montage, pas ce format.
    final = _classement(self_transfers=False)
    fetch = _fetch()
    import scrapers.booking_enrichment as be

    real = be.enrich_offers_async

    async def branche(offres, **kw):
        return await real(offres, fetch=fetch, throttle=_no_throttle, **kw)
    monkeypatch.setattr(be, "enrich_offers_async", branche)

    sortie = m.enrich_with_booking_panels(
        final, type("R", (), {"baggage": "checked"})())
    assert len(sortie) == len(final)
    assert len(_panneaux_lus(fetch)) == len(m.offres_a_afficher(final))
    assert len(_panneaux_lus(fetch)) < len(final)


def test_le_compteur_a_pour_denominateur_les_panneaux_demandes(
        monkeypatch, capsys):
    """« 3/53 » et non « 3/80 » : les offres non affichées n'ont jamais eu
    de panneau à lire, les compter comme des échecs mentirait."""
    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)
    final = _classement()
    rendues = [replace(o, vendeur="eDreams") if i < 3 else o
               for i, o in enumerate(final)]

    async def faux(offres, **kw):
        return rendues, []
    monkeypatch.setattr(
        "scrapers.booking_enrichment.enrich_offers_async", faux)

    m.enrich_with_booking_panels(
        final, type("R", (), {"baggage": "checked"})())
    demandees = len(m.offres_a_afficher(final))
    assert f"💳 3/{demandees} " in capsys.readouterr().out


def test_la_liste_par_score_est_lue_sur_45_rangs_et_s_imprime_sur_30():
    assert m.N_SCORE_LU == 45 and m.N_TOP_SCORE == 30
    final = _classement()
    res = m.offres_a_afficher(final)
    assert all(any(f is r for r in res) for f in final[:45])
    # Sans marge on retrouve ce que le rapport imprime.
    assert len(m.offres_a_afficher(final, n_score=30)) < len(res)


def _lancer(monkeypatch, capsys, final, rendues):
    monkeypatch.setattr(config, "USE_BOOKING_PANEL", True)

    async def faux(offres, **kw):
        return rendues, []
    monkeypatch.setattr(
        "scrapers.booking_enrichment.enrich_offers_async", faux)
    m.enrich_with_booking_panels(
        final, type("R", (), {"baggage": "checked"})())
    return capsys.readouterr().out


def _lue(o):
    return replace(o, vendeur="eDreams", prix_reservable=o.prix_billet,
                   enrichment_stage="ok")


def _echouee(o):
    """Ce que rend une vraie panne de panneau : modifiée, sans vendeur.

    L'étiquette est la FORME RÉELLE de `enrich_offer_async` : une seule
    étiquette agrégée, `partial:0/N billets lus — prix affiché conservé pour
    …`. `panel:no-vendors` est une CAUSE par billet, qui vit dans les
    avertissements et jamais dans ce champ (cf. `models.FlightOffer`) : une
    doublure qui l'y écrit défend un état que la production ne produit pas."""
    return replace(
        o, prix_reservable=o.prix_billet,
        enrichment_stage=(
            f"partial:0/2 billets lus — prix affiché conservé pour "
            f"{o.from_airport}→{o.to_airport} {o.depart_date}"))


def _rendues(final, lues_ids, non_lue_au_rang=None, echouees=()):
    """Les offres lues (ou échouées) sont les `lues_ids` ; une offre non lue
    est placée au `rang` voulu par un score ajusté."""
    sortie = []
    for o in final:
        if id(o) in echouees:
            sortie.append(_echouee(o))
        elif id(o) in lues_ids:
            sortie.append(_lue(o))
        else:
            sortie.append(o)
    return sortie


def _final_et_lues():
    final = _classement(self_transfers=False)
    return final, {id(o) for o in m.offres_a_afficher(final)}


def test_une_non_lue_imprimee_au_rang_10_est_dite(monkeypatch, capsys):
    final, lues = _final_et_lues()
    non_lue = final[10]
    rendues = _rendues(final, lues - {id(non_lue)})
    assert "marge:insuffisante" in _lancer(monkeypatch, capsys, final, rendues)


def test_une_non_lue_au_rang_35_ne_declenche_rien(monkeypatch, capsys):
    """Rang 30-44 : au-delà des 30 imprimés, donc rien ne s'imprime sans panneau.
    Tue la variante qui recalcule l'union imprimée sur 45 rangs."""
    final, lues = _final_et_lues()
    hors = {id(o) for o in m.offres_a_afficher(final, n_score=30)}
    # Au rang 35 par score ET hors des trois autres listes imprimées.
    non_lue = next(o for o in final[30:45] if id(o) not in hors)
    assert final.index(non_lue) >= 30
    rendues = _rendues(final, lues - {id(non_lue)})
    assert "marge:insuffisante" not in _lancer(
        monkeypatch, capsys, final, rendues)


def test_marge_suffisante_aucun_avertissement(monkeypatch, capsys):
    final, lues = _final_et_lues()
    assert "marge:insuffisante" not in _lancer(
        monkeypatch, capsys, final, _rendues(final, lues))


def test_des_panneaux_echoues_ne_sont_pas_une_marge_insuffisante(
        monkeypatch, capsys):
    """~20 % des panneaux échouent même en session valide : l'offre revient
    MODIFIÉE (stage posé) et sans vendeur. Autre cause, autre remède."""
    final, lues = _final_et_lues()
    echouees = {id(o) for o in final[:30:3]}           # 10 offres imprimées
    rendues = _rendues(final, lues - echouees, echouees=echouees)
    assert any(not o.vendeur and o.enrichment_stage for o in rendues[:30])
    assert "marge:insuffisante" not in _lancer(
        monkeypatch, capsys, final, rendues)
