"""Décisions pures de l'enrichissement — aucun réseau."""
import pytest

from models import FlightOffer
from scrapers.booking_enrichment import (
    Ticket, apply_panels, cut_may_have_excluded, max_observed_discount,
    outbound_segments_field, select_finalists, self_transfer_segments_field,
    tickets_for_offer,
)
from scrapers.booking_panel import (
    BaggageAllowance, BookingOption, BookingPanel, SegmentRef, TfsLeg,
)

D1, D2 = "2027-04-28", "2027-05-21"
OUT_SEG = SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                     number="301", date=D1)
RET_SEG = SegmentRef(from_iata="LIM", to_iata="MAD", carrier="PU",
                     number="302", date=D2)
OUT_LEG = TfsLeg(date=D1, from_iata="MAD", to_iata="LIM", segments=(OUT_SEG,))
RET_LEG = TfsLeg(date=D2, from_iata="LIM", to_iata="MAD", segments=(RET_SEG,))

INCLUDED = BaggageAllowance(carry_on=1, checked=1, raw="1 free carry-on1st checked bag free")
NO_CHECKED = BaggageAllowance(carry_on=1, checked=0, raw="no checked bag")

PANEL = BookingPanel(
    options=(
        BookingOption(vendor="Plus Ultra", price=676.0, is_airline=True),
        BookingOption(vendor="lastminute.com", price=571.0, is_airline=False),
    ),
    baggage=INCLUDED,
)


def offer(**overrides):
    base = dict(
        source="google_flights", depart_date=D1, depart_jour="Wed",
        retour_date=D2, retour_jour="Fri", nuits=23,
        from_airport="MAD", to_airport="LIM",
        prix_billet=676.0, prix_str="€676", compagnies="Plus Ultra",
        escale="Nonstop", duree_min=730, duree_fmt="12h10", nb_escales=0,
        score=676.0,
    )
    base.update(overrides)
    return FlightOffer(**base)


# ─── sérialisation gardée ───

PARTIAL_LEG = TfsLeg(
    date=D1, from_iata="CDG", to_iata="LIM",
    segments=(SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                         number="1340", date=D1),),
)
VY_OUT = TfsLeg(date=D1, from_iata="CDG", to_iata="MAD",
                segments=(SegmentRef(from_iata="CDG", to_iata="MAD", carrier="VY",
                                     number="8472", date=D1),))
VY_BACK = TfsLeg(date=D2, from_iata="MAD", to_iata="CDG",
                 segments=(SegmentRef(from_iata="MAD", to_iata="CDG", carrier="VY",
                                      number="8473", date=D2),))


def test_outbound_segments_field_serialises_a_nonstop_leg():
    assert outbound_segments_field(OUT_LEG) == "MAD-LIM-PU-301-20270428"


def test_outbound_segments_field_is_empty_when_the_leg_stops_short():
    # Le coeur du probleme : un CDG->LIM via AMS ne livre que CDG-AMS.
    # Serialise, ce segment se relirait comme un troncon CDG->AMS coherent, et
    # is_pinnable le validerait a tort. On refuse donc ICI, la ou la vraie
    # destination est encore connue.
    assert outbound_segments_field(PARTIAL_LEG) == ""


def test_outbound_segments_field_is_empty_without_any_segment():
    assert outbound_segments_field(TfsLeg(date=D1, from_iata="MAD", to_iata="LIM")) == ""


def test_self_transfer_segments_field_makes_one_ticket_per_leg():
    assert self_transfer_segments_field([[VY_OUT], [OUT_LEG], [RET_LEG], [VY_BACK]]) == (
        "CDG-MAD-VY-8472-20270428 | MAD-LIM-PU-301-20270428"
        " | LIM-MAD-PU-302-20270521 | MAD-CDG-VY-8473-20270521"
    )


def test_self_transfer_segments_field_rejects_everything_if_one_leg_fails():
    # Enrichir une partie seulement donnerait un prix qui ne correspond a
    # aucun voyage reel.
    assert self_transfer_segments_field([[VY_OUT], [PARTIAL_LEG]]) == ""


# ─── décomposition en billets ───

def test_a_round_trip_offer_yields_one_ticket_with_the_return_left_bare():
    # L offre ne connait que son aller : le retour est construit depuis ses
    # propres champs, non epingle, pour que Task 10 le decouvre.
    tickets = tickets_for_offer(offer(segments=outbound_segments_field(OUT_LEG)))
    assert len(tickets) == 1
    assert tickets[0].trip == "round-trip"
    assert tickets[0].directions == 2
    assert tickets[0].legs[0].segments == (OUT_SEG,)
    assert tickets[0].legs[1].segments == ()
    assert tickets[0].legs[1].from_iata == "LIM"
    assert tickets[0].legs[1].to_iata == "MAD"
    assert tickets[0].legs[1].date == D2


def test_a_self_transfer_offer_yields_four_fully_pinned_one_way_tickets():
    # Quatre billets d une direction chacun : c est ce qui fait payer la soute
    # quatre fois. Et aucun n a besoin d epinglage, chacun etant complet.
    field = self_transfer_segments_field([[VY_OUT], [OUT_LEG], [RET_LEG], [VY_BACK]])
    tickets = tickets_for_offer(offer(
        segments=field, self_transfer=True, from_airport="CDG", to_airport="LIM",
    ))
    assert len(tickets) == 4
    assert [t.trip for t in tickets] == ["one-way"] * 4
    assert [t.directions for t in tickets] == [1, 1, 1, 1]
    assert all(t.legs[0].segments for t in tickets)


def test_tickets_for_offer_is_empty_without_segments():
    assert tickets_for_offer(offer(segments="")) == ()


def test_tickets_for_offer_rebuilds_a_connecting_outbound_leg():
    """Un aller à 2 segments (CDG-AMS-AF-1340 puis AMS-LIM-KL-743) doit
    redevenir UN SEUL tronçon CDG→LIM à 2 segments — pas un tronçon coupé à
    CDG→AMS, et pas deux billets distincts. Les points extrêmes du tronçon
    se déduisent de `segments[0].from_iata`/`segments[-1].to_iata`, pas des
    champs globaux de l'offre."""
    chain_leg = TfsLeg(
        date=D1, from_iata="CDG", to_iata="LIM",
        segments=(
            SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                       number="1340", date=D1),
            SegmentRef(from_iata="AMS", to_iata="LIM", carrier="KL",
                       number="743", date=D1),
        ),
    )
    field = outbound_segments_field(chain_leg)
    tickets = tickets_for_offer(
        offer(segments=field, from_airport="CDG", to_airport="LIM")
    )
    assert len(tickets) == 1
    outbound = tickets[0].legs[0]
    assert (outbound.from_iata, outbound.to_iata) == ("CDG", "LIM")
    assert [s.number for s in outbound.segments] == ["1340", "743"]


def test_tickets_for_offer_rebuilds_a_connecting_self_transfer_leg():
    """Même reconstruction côté self-transfer : un tronçon self-transfer à
    escale (VY_OUT direct, puis un CDG-AMS-AF-1340+AMS-LIM-KL-743) doit
    rendre un billet dont le premier tronçon porte les 2 segments."""
    chain_leg = TfsLeg(
        date=D1, from_iata="CDG", to_iata="LIM",
        segments=(
            SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                       number="1340", date=D1),
            SegmentRef(from_iata="AMS", to_iata="LIM", carrier="KL",
                       number="743", date=D1),
        ),
    )
    # Le retour revient à CDG : la chaîne doit se fermer sur l'origine, sans
    # quoi `self_transfer_legs` la refuse (cf. test de chaîne brisée).
    back = TfsLeg(date=D2, from_iata="LIM", to_iata="CDG", segments=(
        SegmentRef(from_iata="LIM", to_iata="CDG", carrier="AF",
                   number="429", date=D2),))
    field = self_transfer_segments_field([[chain_leg], [back]])
    tickets = tickets_for_offer(offer(
        segments=field, self_transfer=True, from_airport="CDG", to_airport="LIM",
    ))
    assert len(tickets) == 2
    first = tickets[0].legs[0]
    assert [s.number for s in first.segments] == ["1340", "743"]


# ─── coupe au top-N ───

def test_select_finalists_cuts_on_score():
    offers = [offer(score=s, prix_billet=s) for s in (900, 700, 800, 600)]
    finalists, rest = select_finalists(offers, top_n=2)
    assert [o.score for o in finalists] == [600, 700]
    assert [o.score for o in rest] == [800, 900]


def test_select_finalists_handles_fewer_offers_than_the_cut():
    finalists, rest = select_finalists([offer(score=600)], top_n=25)
    assert len(finalists) == 1
    assert rest == []


# ─── D_max et garde-fou ───

def test_max_observed_discount_is_measured_not_assumed():
    offers = [
        offer(prix_billet=676.0, prix_reservable=571.0),   # 15,5 %
        offer(prix_billet=700.0, prix_reservable=700.0),   # 0 %
    ]
    assert round(max_observed_discount(offers), 3) == round((676 - 571) / 676, 3)


def test_max_observed_discount_ignores_unenriched_offers():
    """prix_reservable à 0 signifie « pas de panneau lu », pas « gratuit »."""
    assert max_observed_discount([offer(prix_billet=676.0, prix_reservable=0.0)]) == 0.0


def test_cut_names_the_offer_that_could_have_won():
    """Le rang N+1 à 650 € affiché, remisé de 15,5 %, tombe à 549 € — sous les
    571 € du meilleur enrichi. Il faut le dire, pas le taire."""
    finalists = [offer(score=571.0, prix_reservable=571.0, prix_billet=676.0)]
    rest = [offer(score=650.0, prix_billet=650.0, compagnies="LEVEL")]
    excluded = cut_may_have_excluded(finalists, rest, discount=0.155)
    assert excluded is not None
    assert excluded.compagnies == "LEVEL"


def test_cut_stays_silent_when_no_offer_could_have_won():
    finalists = [offer(score=571.0, prix_reservable=571.0, prix_billet=676.0)]
    rest = [offer(score=1200.0, prix_billet=1200.0)]
    assert cut_may_have_excluded(finalists, rest, discount=0.155) is None


def test_cut_is_silent_without_any_remaining_offer():
    finalists = [offer(score=571.0, prix_reservable=571.0)]
    assert cut_may_have_excluded(finalists, [], discount=0.155) is None


def test_cut_picks_the_best_of_several_excluded_offers():
    """T9-a : `rest` porte plusieurs offres. Il faut le MINIMUM sur le score,
    pas `rest[0]` ni `max` — les trois candidats sont volontairement
    distincts (ni le premier de la liste, ni le pire, n'est le bon).

    LEVEL (650) est le seul qui, remisé à 15,5 %, tombe sous les 571 € du
    meilleur enrichi. `rest[0]` est Milieu (800, pas le bon), `max(rest)`
    est Pire (900, pas le bon non plus) : les deux replis manqueraient le
    vrai gagnant en silence.
    """
    finalists = [offer(score=571.0, prix_reservable=571.0, prix_billet=676.0)]
    rest = [
        offer(score=800.0, prix_billet=800.0, compagnies="Milieu"),
        offer(score=900.0, prix_billet=900.0, compagnies="Pire"),
        offer(score=650.0, prix_billet=650.0, compagnies="LEVEL"),
    ]
    excluded = cut_may_have_excluded(finalists, rest, discount=0.155)
    assert excluded is not None
    assert excluded.compagnies == "LEVEL"


def test_cut_compares_on_the_score_not_on_the_displayed_price():
    """Le garde-fou compare sur le SCORE, pas sur le prix affiché.

    Le meilleur enrichi a un score de 540 pour un prix affiché de 600. Le
    candidat hors coupe tombe à 549 € après la remise maximale : il ne bat
    donc pas 540, et il ne doit PAS déclencher d'avertissement — alors
    qu'une comparaison sur `prix_billet` (600) en déclencherait un à tort.
    """
    finalists = [offer(score=540.0, prix_billet=600.0, prix_reservable=540.0)]
    rest = [offer(score=650.0, prix_billet=650.0)]
    assert cut_may_have_excluded(finalists, rest, discount=0.155) is None


# ─── application d'un panneau ───

def test_apply_panels_takes_the_cheapest_vendor_not_the_first_row():
    """Le piège mesuré : la ligne 0 est la compagnie, à 676 € contre 571 €."""
    enriched = apply_panels(offer(), [PANEL], requirement="checked")
    assert enriched.prix_reservable == 571.0
    assert enriched.vendeur == "lastminute.com"


def test_apply_panels_keeps_the_displayed_price_auditable():
    enriched = apply_panels(offer(prix_billet=676.0), [PANEL], requirement="checked")
    assert enriched.prix_billet == 676.0
    assert enriched.prix_reservable == 571.0


def test_apply_panels_recomputes_the_score_from_the_bookable_price():
    """C1, sous la forme qui a survécu à la suppression de `prix_total`.

    Le bug de revue de branche était que `score` basculait sur le réservable
    tandis que `prix_total` restait périmé sur l'affiché. `prix_total` a
    disparu avec le coût d'acheminement, mais la garantie qui compte reste
    entière : le classement doit reposer sur le prix RÉSERVABLE et non sur
    l'affiché. Rien d'autre ne la testait — `prix_total` portait seul cette
    vérification, et ce test reprend son rôle sur le champ qui subsiste.

    Comparé aux DEUX scores possibles plutôt qu'à une constante : les poids
    du score vivent dans config.py et peuvent changer sans que cette
    garantie-ci change.
    """
    from utils import calculate_score

    enriched = apply_panels(
        offer(prix_billet=676.0), [PANEL], requirement="checked")
    assert enriched.prix_reservable == 571.0

    attendus = {
        assiette: calculate_score(
            assiette, enriched.duree_min, enriched.nb_escales,
            self_transfer=enriched.self_transfer,
            baggage_penalty=enriched.baggage_penalty,
        )
        for assiette in (571.0, 676.0)
    }
    assert attendus[571.0] != attendus[676.0], "montage sans pouvoir discriminant"
    assert enriched.score == attendus[571.0]
    assert enriched.score != attendus[676.0]


def test_apply_panels_sums_the_price_over_several_tickets():
    """Un self-transfer paie chaque billet — et décroche une remise sur chacun."""
    cheap = BookingPanel(
        options=(BookingOption(vendor="Kiwi.com", price=120.0, is_airline=False),),
        baggage=INCLUDED,
    )
    enriched = apply_panels(offer(), [PANEL, cheap], requirement="checked")
    assert enriched.prix_reservable == 691.0
    assert enriched.vendeur == "lastminute.com + Kiwi.com"


def test_apply_panels_bills_a_self_transfer_per_one_way_ticket(monkeypatch):
    """La branche réelle de `directions` : 4 billets d'UNE direction chacun.

    Sans cette assertion, retirer `[t.directions for t in tickets]` et ne
    garder que le repli `[2] * len(panels)` laisserait les 24 autres tests
    verts — en facturant la soute deux fois par tronçon au lieu d'une.
    """
    import config
    monkeypatch.setattr(config, "BAGGAGE_CHECKED_COST_ONE_WAY", 35)

    field = self_transfer_segments_field([[VY_OUT], [OUT_LEG], [RET_LEG], [VY_BACK]])
    bagless = BookingPanel(options=PANEL.options, baggage=NO_CHECKED)
    enriched = apply_panels(
        offer(segments=field, self_transfer=True,
              from_airport="CDG", to_airport="LIM"),
        [bagless] * 4,
        requirement="checked",
    )
    assert enriched.baggage_penalty == 140.0        # 4 billets × 1 direction × 35


def test_apply_panels_rescoring_uses_the_bookable_price():
    enriched = apply_panels(offer(score=676.0), [PANEL], requirement="checked")
    assert enriched.score < 676.0


def test_apply_panels_charges_the_missing_bag_once_per_direction(monkeypatch):
    import config
    monkeypatch.setattr(config, "BAGGAGE_CHECKED_COST_ONE_WAY", 35)
    panel = BookingPanel(options=PANEL.options, baggage=NO_CHECKED)
    enriched = apply_panels(offer(), [panel], requirement="checked")
    assert enriched.baggage_penalty == 70.0


def test_apply_panels_ignores_the_bag_in_cabin_mode(monkeypatch):
    import config
    monkeypatch.setattr(config, "BAGGAGE_CHECKED_COST_ONE_WAY", 35)
    panel = BookingPanel(options=PANEL.options, baggage=NO_CHECKED)
    enriched = apply_panels(offer(), [panel], requirement="cabin")
    assert enriched.baggage_penalty == 0.0


def test_apply_panels_records_the_vendor_list_for_the_interface():
    enriched = apply_panels(offer(), [PANEL], requirement="checked")
    assert enriched.booking_options == "*Plus Ultra:676;lastminute.com:571"


def test_apply_panels_records_the_baggage_detail_per_ticket():
    """Préfixé par la route (spec §6) : sans lui, sur une offre à plusieurs
    billets, on ne peut pas savoir QUEL tronçon n'est pas couvert (I1)."""
    enriched = apply_panels(offer(), [PANEL], requirement="checked")
    assert enriched.baggage_detail == "MAD→LIM:cabine=1,soute=1"


def test_apply_panels_prefixes_each_self_transfer_ticket_with_its_own_route():
    """4 billets, 4 routes distinctes : sans le préfixe, les 4 segments de
    `baggage_detail` seraient indiscernables les uns des autres."""
    field = self_transfer_segments_field([[VY_OUT], [OUT_LEG], [RET_LEG], [VY_BACK]])
    bagless = BookingPanel(options=PANEL.options, baggage=NO_CHECKED)
    enriched = apply_panels(
        offer(segments=field, self_transfer=True,
              from_airport="CDG", to_airport="LIM"),
        [PANEL, bagless, bagless, PANEL],
        requirement="checked",
    )
    assert enriched.baggage_detail == (
        "CDG→MAD:cabine=1,soute=1 | MAD→LIM:cabine=1,soute=0"
        " | LIM→MAD:cabine=1,soute=0 | MAD→CDG:cabine=1,soute=1"
    )


def test_apply_panels_without_any_panel_leaves_the_offer_untouched():
    """Aucun panneau lu : on garde le prix affiché, et on ne pénalise rien."""
    original = offer()
    enriched = apply_panels(original, [], requirement="checked")
    assert enriched.prix_reservable == original.prix_billet
    assert enriched.vendeur == ""
    assert enriched.baggage_penalty == 0.0


# ─── retour épinglé et lien de l'offre rendue ───

KNOWN_RETURN = "LIM-MAD-PU-302-20270521"


def test_a_known_return_is_pinned_in_the_ticket_instead_of_left_bare():
    tickets = tickets_for_offer(offer(
        segments=outbound_segments_field(OUT_LEG), segments_retour=KNOWN_RETURN,
    ))
    assert tickets[0].legs[1].segments == (RET_SEG,)
    assert tickets[0].legs[1].from_iata == "LIM"
    assert tickets[0].legs[1].to_iata == "MAD"


def test_a_partially_known_return_is_left_bare_in_the_ticket():
    """Un retour CSV qui ne couvre pas LIM→MAD ne doit pas être épinglé :
    même garde que partout ailleurs, sinon le prix lu serait celui d'un autre
    itinéraire."""
    tickets = tickets_for_offer(offer(
        segments=outbound_segments_field(OUT_LEG),
        segments_retour="LIM-BOG-AV-52-20270521",
    ))
    assert tickets[0].legs[1].segments == ()


def test_an_enriched_offer_carries_a_booking_link():
    enriched = apply_panels(
        offer(segments=outbound_segments_field(OUT_LEG),
              segments_retour=KNOWN_RETURN),
        [PANEL], requirement="checked",
    )
    assert "/travel/flights/booking" in enriched.booking_url


def test_an_enriched_offer_without_a_known_return_links_to_the_results_page():
    enriched = apply_panels(
        offer(segments=outbound_segments_field(OUT_LEG)),
        [PANEL], requirement="checked",
    )
    assert "/travel/flights/search" in enriched.booking_url


def test_an_unenriched_offer_keeps_its_booking_url_untouched():
    original = offer(segments=outbound_segments_field(OUT_LEG),
                     booking_url="https://exemple.test/avant")
    assert apply_panels(original, [], requirement="checked").booking_url == (
        "https://exemple.test/avant"
    )


def test_an_outbound_that_stops_short_of_the_destination_yields_no_ticket():
    """MAD→LIM classé, mais `segments` ne couvre que MAD-BOG : tarifer ce
    billet-là donnerait le prix d'un autre vol."""
    assert tickets_for_offer(offer(segments="MAD-BOG-AV-51-20270428")) == ()


# ─── la raison, portée par l'offre ───

def test_an_enriched_offer_says_so():
    """« ok » est une valeur, pas une absence : l'interface doit pouvoir
    distinguer « lu avec succès » de « pas encore tenté »."""
    enriched = apply_panels(
        offer(segments="MAD-LIM-PU-301-20270428"), [PANEL],
        requirement="checked",
    )
    assert enriched.enrichment_stage == "ok"


def test_an_offer_without_panels_carries_the_reason_not_a_blank():
    """Sans panneau, l'offre garde son prix affiché — et DIT pourquoi.
    Laisser le champ vide obligerait l'interface à inventer une explication,
    et c'est exactement ce qu'elle a fait de travers : « ce type de vol »
    au lieu de « cette offre-là »."""
    enriched = apply_panels(
        offer(), [], requirement="checked", stage="panel:no-vendors",
    )
    assert enriched.enrichment_stage == "panel:no-vendors"
    assert enriched.prix_reservable == enriched.prix_billet


def test_an_untried_offer_keeps_an_empty_stage():
    """Vide signifie « enrichissement jamais tenté », par exemple une offre
    coupée au top-N. C'est distinct d'un échec nommé, et l'interface doit
    pouvoir ne rien dire plutôt que d'annoncer une raison inventée."""
    assert offer().enrichment_stage == ""


def test_the_stage_survives_a_csv_round_trip(tmp_path):
    """L'interface web lira ce champ depuis la base ; aujourd'hui le CSV en
    est le seul porteur, et un champ qui ne survit pas à l'écriture ne sert
    à rien."""
    from models import load_flights_from_csv, save_flights_to_csv

    path = tmp_path / "ranking.csv"
    save_flights_to_csv(
        [offer(enrichment_stage="partial:2/4 billets lus")], str(path)
    )
    (reloaded,) = load_flights_from_csv(str(path))
    assert reloaded.enrichment_stage == "partial:2/4 billets lus"


def test_a_stageless_call_does_not_erase_an_earlier_reason():
    """Sans panneau ni étiquette, l'offre garde la raison qu'elle portait."""
    enriched = apply_panels(
        offer(enrichment_stage="partial:2/4"), [], requirement="checked",
    )
    assert enriched.enrichment_stage == "partial:2/4"


# ─── la chaîne self-transfer : une garde, deux chemins ───

def _chain(*hops, back_from=None):
    """Une chaîne self-transfer depuis des paires (départ, arrivée).

    Les sauts à partir de l'indice `back_from` volent à D2 (le retour).
    """
    def date_of(i):
        return D2 if back_from is not None and i >= back_from else D1

    return self_transfer_segments_field([
        [TfsLeg(date=date_of(i), from_iata=a, to_iata=b, segments=(
            SegmentRef(from_iata=a, to_iata=b, carrier="VY",
                       number=str(8000 + i), date=date_of(i)),))]
        for i, (a, b) in enumerate(hops)
    ])


def test_a_real_self_transfer_keeps_its_four_tickets():
    """CDG→MAD→LIM→MAD→CDG visite LIM, est fermée sur CDG et contiguë."""
    field = _chain(("CDG", "MAD"), ("MAD", "LIM"), ("LIM", "MAD"), ("MAD", "CDG"),
                   back_from=2)
    tickets = tickets_for_offer(offer(
        segments=field, self_transfer=True, from_airport="CDG", to_airport="LIM",
    ))
    assert len(tickets) == 4


BROKEN_CHAINS = {
    "never reaches the destination": (("CDG", "MAD"), ("MAD", "CDG")),
    "has a gap": (("CDG", "MAD"), ("BCN", "LIM"), ("LIM", "MAD"), ("MAD", "CDG")),
    "does not close on the origin": (("CDG", "MAD"), ("MAD", "LIM"), ("LIM", "MAD")),
    "does not start at the origin": (("BCN", "CDG"), ("CDG", "LIM"), ("LIM", "CDG")),
}


# Extrémités CDG→LIM, chaîne CDG→LIM→CDG contiguë, fermée, atteignant LIM :
# seul le contrôle de continuité interne peut refuser un billet dont les
# segments (MAD puis BCN) ne s'enchaînent pas — `is_pinnable` est ici vraie
# par construction, ses extrémités étant dérivées des segments.
UNPINNABLE_TICKET = (
    "CDG-MAD-VY-1-20270428+BCN-LIM-VY-2-20270428 | LIM-CDG-VY-3-20270521"
)


@pytest.mark.parametrize("hops", BROKEN_CHAINS.values(), ids=BROKEN_CHAINS.keys())
def test_a_broken_self_transfer_chain_is_refused_for_price_and_for_link(hops):
    """Le chemin du prix ne doit pas accepter ce que le chemin du lien refuse :
    sinon l'utilisateur lit le prix d'un AUTRE voyage, et c'est le classement
    qui est faux. Une seule garde, `self_transfer_legs`, sert les deux."""
    from scrapers.booking_panel import offer_booking_urls

    broken = offer(
        segments=_chain(*hops), self_transfer=True,
        from_airport="CDG", to_airport="LIM",
    )
    assert tickets_for_offer(broken) == ()
    assert offer_booking_urls(broken, locale="en-US") == ()


def test_a_ticket_whose_inner_segments_do_not_connect_is_refused():
    from scrapers.booking_panel import offer_booking_urls

    broken = offer(
        segments=UNPINNABLE_TICKET, self_transfer=True,
        from_airport="CDG", to_airport="LIM",
    )
    assert tickets_for_offer(broken) == ()
    assert offer_booking_urls(broken, locale="en-US") == ()


def test_apply_panels_honours_a_stage_when_panels_were_read():
    """Lue mais dégradée : l'appelant doit pouvoir le dire, pas être écrasé par « ok »."""
    enriched = apply_panels(
        offer(), [PANEL], requirement="checked", stage="degraded:1/1 billets",
    )
    assert enriched.enrichment_stage == "degraded:1/1 billets"
    assert enriched.prix_reservable == 571.0
