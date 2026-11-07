"""L'audit d'équivalence : prix de recherche contre minimum du panneau.

`prix_billet` porte déjà le prix des agences ; la remise vaut donc ~0 par
construction. Le doute se reformule : on s'inquiète quand le minimum du panneau
s'écarte du prix de recherche. Un même écart surveille le jeton d'URL ET
l'identité de l'itinéraire rendu. Aucun test ne touche le réseau.
"""
from models import FlightOffer
from scrapers.booking_enrichment import (
    audit_equivalence, ecart_equivalence, enrich_offers_async,
    outbound_segments_field, price_divergence_warning,
)
from tests.test_booking_enrichment_async import (
    OUT_LEG, PANEL_HTML, RETURN_HTML, _no_throttle,
)
from tests.test_booking_wiring import _passe_enrichissement


def _offre(billet, reservable, vendeur="lastminute.com", stage="ok", **kw):
    base = dict(
        source="google_flights", depart_date="2027-04-28", depart_jour="Wed",
        retour_date="2027-05-21", retour_jour="Fri", nuits=23,
        from_airport="MAD", to_airport="LIM", prix_billet=billet,
        prix_str=f"{billet:.0f} €", compagnies="Plus Ultra", escale="Nonstop",
        duree_min=730, duree_fmt="12h10", nb_escales=0,
        prix_reservable=reservable, vendeur=vendeur,
        enrichment_stage=stage, score=billet,
    )
    base.update(kw)
    return FlightOffer(**base)


# ─── la mesure ───

def test_une_equivalence_parfaite_ne_dit_rien():
    assert ecart_equivalence(_offre(billet=571.0, reservable=571.0)) == 0.0
    assert price_divergence_warning(_offre(571.0, 571.0)) is None


def test_un_ecart_important_est_signale():
    """571 € affiché contre 471 € au panneau : soit le régime a basculé,
    soit Google a rendu un autre itinéraire."""
    assert ecart_equivalence(_offre(billet=571.0, reservable=471.0)) > 0.15
    assert price_divergence_warning(_offre(571.0, 471.0)) is not None


def test_un_ecart_faible_vit_sans_crier():
    """Deux itinéraires mesurés ne font pas une loi : quelques euros ne
    déclenchent rien."""
    assert price_divergence_warning(_offre(571.0, 560.0)) is None
    assert price_divergence_warning(_offre(571.0, 580.0)) is None


def test_l_ecart_est_signale_dans_les_deux_sens():
    """Au-dessus (autre itinéraire, ou CSV périmé) comme en dessous (jeton
    d'URL qui n'agit plus) : un panneau MOINS cher que la recherche est le
    symptôme du régime qui bascule."""
    dessus = price_divergence_warning(_offre(676.0, 900.0))
    dessous = price_divergence_warning(_offre(676.0, 400.0))
    assert dessus and "au-dessus" in dessus
    assert dessous and "en dessous" in dessous


def test_le_message_nomme_les_causes_et_un_remede():
    w = price_divergence_warning(_offre(676.0, 400.0))
    assert w.startswith("price-equivalence")
    assert "itinéraire" in w and "jeton" in w and "CSV" in w
    assert "Ouvrir le lien" in w            # le remède
    assert "MAD→LIM" in w and "676" in w and "400" in w


def test_sans_prix_il_n_y_a_pas_d_ecart():
    assert ecart_equivalence(_offre(676.0, 0.0)) is None
    assert ecart_equivalence(_offre(0.0, 500.0)) is None


def test_une_offre_non_lue_n_est_pas_auditee():
    """`apply_panels` recopie prix_billet dans prix_reservable sans panneau :
    l'écart serait nul par construction."""
    assert audit_equivalence([_offre(676.0, 676.0, vendeur="", stage="")]) == (0, 0)
    assert price_divergence_warning(_offre(676.0, 100.0, vendeur="")) is None


def test_une_lecture_degradee_n_est_pas_une_rupture_d_equivalence():
    """Une ligne vendeur perdue gonfle le minimum : c'est déjà déclaré par
    l'étiquette `degraded:`, pas un soupçon d'itinéraire."""
    degradee = _offre(676.0, 900.0, stage="degraded:1/2 billets")
    assert price_divergence_warning(degradee) is None
    assert audit_equivalence([degradee]) == (0, 0)


def test_le_compte_distingue_les_offres_dans_et_hors_tolerance():
    offres = [_offre(571.0, 571.0), _offre(701.0, 701.0),
              _offre(571.0, 471.0), _offre(500.0, 0.0),
              _offre(600.0, 600.0, vendeur="", stage="")]
    assert audit_equivalence(offres) == (3, 1)


def test_la_tolerance_est_lue_par_attribut(monkeypatch):
    import config
    monkeypatch.setattr(config, "BOOKING_PANEL_EQUIVALENCE_TOLERANCE", 0.0)
    assert price_divergence_warning(_offre(571.0, 560.0)) is not None
    assert audit_equivalence([_offre(571.0, 560.0)]) == (1, 1)


def test_la_constante_ne_cite_plus_un_plafond_faux():
    """« les remises mesurées plafonnent à 15,5 % » est contredit par les
    −37 % d'ORY→LIM."""
    import config
    import inspect
    source = inspect.getsource(config)
    assert "15,5" not in source and "15.5" not in source
    assert not hasattr(config, "BOOKING_PANEL_MAX_PLAUSIBLE_DISCOUNT")


# ─── le montage : les fils, pas seulement les pièces ───

async def test_l_enrichissement_emet_l_avertissement_d_equivalence():
    """Le fil `enrich_offers_async` → `price_divergence_warning`. Le panneau de
    la fixture donne 571 € ; une offre classée à 676 € s'en écarte."""
    async def fetch(url, ready):
        return RETURN_HTML if "/search?" in url else PANEL_HTML

    loin = _offre(676.0, 0.0, vendeur="", stage="",
                  segments=outbound_segments_field(OUT_LEG))
    pres = _offre(571.0, 0.0, vendeur="", stage="",
                  segments=outbound_segments_field(OUT_LEG))
    _, avertissements = await enrich_offers_async(
        [loin], locale="en-US", requirement="checked",
        fetch=fetch, throttle=_no_throttle)
    assert any(w.startswith("price-equivalence") for w in avertissements)
    _, avertissements = await enrich_offers_async(
        [pres], locale="en-US", requirement="checked",
        fetch=fetch, throttle=_no_throttle)
    assert not any(w.startswith("price-equivalence") for w in avertissements)


def test_le_run_rapporte_le_taux_et_dit_le_biais(monkeypatch, capsys):
    _passe_enrichissement(monkeypatch, [
        _offre(571.0, 571.0), _offre(701.0, 701.0), _offre(571.0, 471.0)])
    out = capsys.readouterr().out
    assert "équivalence : 1/3 panneau(x) lu(s) hors tolérance" in out, out
    assert "biaisé" in out and "pas le classement entier" in out


def test_le_run_equivalent_le_dit_aussi(monkeypatch, capsys):
    _passe_enrichissement(monkeypatch, [_offre(571.0, 571.0), _offre(701.0, 701.0)])
    out = capsys.readouterr().out
    assert "équivalence : 2/2 panneaux lus coïncident" in out, out
    assert "biaisé" in out and "pas le classement entier" in out


def test_le_run_sans_offre_auditee_ne_dit_rien_d_equivalence(monkeypatch, capsys):
    _passe_enrichissement(monkeypatch, [_offre(571.0, 571.0, vendeur="", stage="")])
    assert "équivalence" not in capsys.readouterr().out


def test_le_seul_defaut_d_identite_mesure_reste_signale():
    """CDG→LIM, mauvais retour épinglé : 945 € au panneau contre 898 € de
    recherche, 5,2 %. Une tolérance portée à 10 % « parce que 5 % crie trop »
    ferait taire exactement le défaut que ce garde-fou existe pour attraper."""
    assert ecart_equivalence(_offre(898.0, 945.0)) > 0.05
    assert price_divergence_warning(_offre(898.0, 945.0)) is not None
    assert audit_equivalence([_offre(898.0, 945.0)]) == (1, 1)


def test_le_registre_de_diagnostic_nomme_l_avertissement_d_equivalence():
    from pathlib import Path
    doc = (Path(__file__).parent.parent / "docs" / "architecture-pipeline.md"
           ).read_text(encoding="utf-8")
    assert "`price-equivalence`" in doc
    assert "price-above-displayed" not in doc and "price-implausible" not in doc


# ─── le panneau AU-DESSUS : cause mesurée le 2026-11-07 ───
#
# CDG→LIM 2027-05-01, Air Canada `AC871 + AC88` : Google affiche 834 €, notre
# panneau lit 1179 €. Cause établie avec le propriétaire, captures à l'appui —
# même ALLER, RETOUR différent. Notre `tfs` est identique à l'octet près à
# celui de l'interface ; seul manque le `tfu` de sélection. Sans lui Google ne
# propose qu'UN retour (le plus cher) ; avec lui, cinq, dont celui à 834 €.
#
# Éliminés par la mesure : parsing raté (1 ligne sur la page, 1 lue), ligne
# sans prix (un seul prix sur la page), jeton OTA (même résultat avec et sans).


def test_un_panneau_AU_DESSUS_nomme_la_cause_mesuree():
    """L'instrument doit dire ce qu'on SAIT, pas répéter trois hypothèses à
    égalité — deux ont été éliminées."""
    message = price_divergence_warning(_offre(billet=834.0, reservable=1179.0))
    assert message is not None
    assert "retour" in message.lower(), message
    # Et la PROPRIÉTÉ DE SÛRETÉ, qui décide de ce qu'on en fait : notre liste
    # de retours est un SOUS-ENSEMBLE, donc notre prix est toujours ≥ au vrai.
    # L'offre est pénalisée au classement, jamais promue.
    assert "pénalis" in message.lower(), message


def test_un_panneau_EN_DESSOUS_garde_les_hypotheses_ouvertes():
    """Ce sens-là n'a PAS été mesuré : un sous-ensemble ne peut pas rendre un
    prix plus bas, donc la cause du 2026-11-07 ne s'applique pas. Affirmer la
    même explication serait inventer."""
    message = price_divergence_warning(_offre(billet=571.0, reservable=471.0))
    assert message is not None
    assert "pénalis" not in message.lower(), message
    assert "jeton" in message.lower(), message
