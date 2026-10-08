"""Parseurs du panneau et des segments, sur fixtures réelles."""
from pathlib import Path

from selectolax.lexbor import LexborHTMLParser

from scrapers.booking_panel import (
    BaggageAllowance,
    BookingOption,
    SegmentRef,
    format_booking_options,
    format_segment_refs,
    parse_baggage,
    parse_booking_options,
    parse_booking_options_field,
    parse_segment_refs,
    parse_segment_refs_field,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _rows(name):
    html = (FIXTURES / name).read_text(encoding="utf-8")
    return [n.html or "" for n in LexborHTMLParser(html).css("li.pIav2d")]


def test_parse_segment_refs_reads_a_nonstop_itinerary():
    """La 3e ligne de la fixture est « Nonstop » : son segment est complet."""
    rows = _rows("google_flights_segments.html")
    assert parse_segment_refs(rows[2]) == (
        SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                   number="500", date="2026-11-20"),
    )


def test_parse_segment_refs_deduplicates_the_repeated_attribute():
    """L'attribut apparaît 3 fois par ligne avec la même valeur."""
    rows = _rows("google_flights_segments.html")
    row = rows[0]
    assert row.count("data-travelimpactmodelwebsiteurl") >= 3
    assert len(parse_segment_refs(row)) == 1


def test_parse_segment_refs_exposes_only_the_first_leg_of_a_connection():
    """Limite assumée v1 : une ligne à escale est incomplète par construction.

    La ligne 0 est un CDG→LIM via AMS ; seul CDG→AMS est exposé.
    """
    rows = _rows("google_flights_segments.html")
    segs = parse_segment_refs(rows[0])
    assert segs == (
        SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                   number="1340", date="2026-11-20"),
    )
    assert segs[0].to_iata != "LIM"


def test_parse_segment_refs_converts_the_date_to_iso():
    rows = _rows("google_flights_segments.html")
    assert parse_segment_refs(rows[2])[0].date == "2026-11-20"


def test_parse_segment_refs_returns_empty_without_the_attribute():
    assert parse_segment_refs("<li class='pIav2d'><div>pas d attribut</div></li>") == ()


def test_parse_segment_refs_reads_a_return_leg():
    """La fixture de retours porte le segment découvert par l'épinglage."""
    rows = _rows("booking_return_options.html")
    assert parse_segment_refs(rows[0]) == (
        SegmentRef(from_iata="LIM", to_iata="MAD", carrier="PU",
                   number="302", date="2027-05-21"),
    )


from fast_flights_patch import extract_segments_from_html


def test_extract_segments_follows_parse_response_iteration():
    """Même itération que parse_response : sinon les segments se désalignent
    des vols, et on attribuerait le vol d'un itinéraire à un autre."""
    html = (FIXTURES / "google_flights_segments.html").read_text(encoding="utf-8")
    per_flight = extract_segments_from_html(html)
    assert len(per_flight) == 3
    assert per_flight[2] == (
        SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                   number="500", date="2026-11-20"),
    )


def test_extract_segments_truncates_sections_after_the_first():
    """parse_response tronque la dernière ligne de toute section après la
    première.

    La fixture des escales a 2 sections de 3 `li` : la section 0 est gardée
    entière (3), la section 1 perd sa dernière ligne (2). Total 5, et non 6.
    Un parseur qui ne tronquerait pas renverrait 6 et désalignerait tout.
    """
    html = (FIXTURES / "google_flights_layovers.html").read_text(encoding="utf-8")
    assert len(extract_segments_from_html(html)) == 5


def test_extract_segments_yields_empty_tuples_without_the_attribute():
    """La fixture des escales ne porte pas d'attribut d'émissions : on doit
    obtenir une entrée par vol, chacune vide — pas une liste vide."""
    html = (FIXTURES / "google_flights_layovers.html").read_text(encoding="utf-8")
    per_flight = extract_segments_from_html(html)
    assert len(per_flight) == 5
    assert all(segs == () for segs in per_flight)


def _panel_html():
    return (FIXTURES / "booking_panel_vendors.html").read_text(encoding="utf-8")


def test_parse_booking_options_reads_every_vendor_in_order():
    assert parse_booking_options(_panel_html()) == (
        BookingOption(vendor="Plus Ultra", price=676.0, is_airline=True),
        BookingOption(vendor="lastminute.com", price=571.0, is_airline=False),
        BookingOption(vendor="Logitravel", price=601.0, is_airline=False),
        BookingOption(vendor="Gotogate", price=621.0, is_airline=False),
    )


def test_parse_booking_options_strips_the_airline_tag_from_the_name():
    """« Book with Plus UltraAirline » : préfixe et tag collés au nom."""
    first = parse_booking_options(_panel_html())[0]
    assert first.vendor == "Plus Ultra"
    assert "Airline" not in first.vendor
    assert first.is_airline is True


def test_parse_booking_options_flags_only_the_airline_row():
    options = parse_booking_options(_panel_html())
    assert [o.is_airline for o in options] == [True, False, False, False]


def test_the_cheapest_vendor_is_not_the_first_row():
    """Le piège de la fixture : prendre la ligne 0 donnerait 676 au lieu de 571.

    Ce test ne vérifie pas le parseur mais la FIXTURE : il garantit qu'elle
    continue de piéger l'erreur. S'il devient faux, la fixture a perdu sa
    valeur et il faut en capturer une autre.
    """
    options = parse_booking_options(_panel_html())
    assert min(o.price for o in options) == 571.0
    assert options[0].price == 676.0


def test_parse_booking_options_returns_empty_without_the_container():
    assert parse_booking_options("<div>aucun panneau ici</div>") == ()


def test_parse_booking_options_handles_thousands_separator():
    """Les prix en-US s'écrivent « €1,036 »."""
    html = (
        '<div class="UUyzUc"><div class="gN1nAc">'
        '<div class="AovMJd">Book with Iberia</div>€1,036Continue'
        "</div></div>"
    )
    assert parse_booking_options(html) == (
        BookingOption(vendor="Iberia", price=1036.0, is_airline=False),
    )


def test_parse_baggage_reads_an_included_carry_on_and_checked_bag():
    allowance = parse_baggage(_panel_html())
    assert allowance.carry_on == 1
    assert allowance.checked == 1


def test_parse_baggage_keeps_the_raw_text_for_display_and_audit():
    """`raw` sert à l'affichage ET à l'avertissement quand le texte change :
    sans lui, un changement de formulation côté Google serait indiagnosticable.
    """
    allowance = parse_baggage(_panel_html())
    assert "free carry-on" in allowance.raw
    assert "entire trip" in allowance.raw


def test_parse_baggage_returns_unknown_without_the_block():
    assert parse_baggage("<div>pas de bloc bagage</div>") == BaggageAllowance(
        carry_on=-1, checked=-1, raw=""
    )


def test_parse_baggage_returns_unknown_on_unrecognised_wording():
    """Une formulation inconnue vaut -1, jamais 0.

    0 signifierait « exclu », donc pénalisable : l'inventer serait inventer un
    coût. Le texte brut est conservé pour pouvoir en faire une fixture.
    """
    html = '<div class="DGndNd">Baggage policy varies by fare</div>'
    allowance = parse_baggage(html)
    assert allowance.carry_on == -1
    assert allowance.checked == -1
    assert allowance.raw == "Baggage policy varies by fare"


def test_parse_baggage_reads_a_carry_on_without_a_checked_bag():
    """Franchise partielle : le cabine est reconnu, la soute reste inconnue."""
    html = '<div class="DGndNd">1 free carry-on</div>'
    allowance = parse_baggage(html)
    assert allowance.carry_on == 1
    assert allowance.checked == -1


def test_parse_baggage_reads_a_higher_ordinal_as_more_free_bags():
    """« 2nd checked bag free » implique deux soutes gratuites."""
    html = '<div class="DGndNd">1 free carry-on2nd checked bag free</div>'
    assert parse_baggage(html).checked == 2


def test_parse_baggage_recognises_an_excluded_checked_bag():
    """La formulation d'exclusion, capturée sur une vraie page (CDG→BCN, Air
    France, tarif de base).

    Avant cette fixture, un vol sans soute se lisait « inconnu » et n'était
    jamais pénalisé. Ce test est ce qui active la pénalité.
    """
    html = (FIXTURES / "booking_panel_no_checked_bag.html").read_text(encoding="utf-8")
    allowance = parse_baggage(html)
    assert allowance.checked == 0
    assert "1st checked bag available for a fee" in allowance.raw


def test_an_excluded_bag_is_not_the_same_as_an_unknown_one():
    """0 et -1 doivent rester distincts : l'un se paie, l'autre s'ignore."""
    excluded = parse_baggage(
        (FIXTURES / "booking_panel_no_checked_bag.html").read_text(encoding="utf-8")
    )
    unknown = parse_baggage('<div class="DGndNd">Baggage policy varies</div>')
    assert excluded.checked == 0
    assert unknown.checked == -1


def test_parse_baggage_recognises_an_excluded_carry_on():
    """Le cabine payant, capturé sur la même page que la soute payante.

    Avant ce motif, « 1 carry-on bag available for a fee » se lisait comme
    indéterminé, donc n'était jamais pénalisé — alors que le texte le dit
    explicitement.
    """
    html = (FIXTURES / "booking_panel_no_checked_bag.html").read_text(encoding="utf-8")
    allowance = parse_baggage(html)
    assert allowance.carry_on == 0
    assert "1 carry-on bag available for a fee" in allowance.raw


def test_an_included_carry_on_wins_over_the_fee_wording():
    """L'inclusion prime sur l'exclusion, comme pour la soute : un bloc qui
    mentionne un cabine gratuit ET un cabine payant vaut le compte gratuit."""
    html = (
        '<div class="DGndNd">1 free carry-on'
        "2nd carry-on bag available for a fee</div>"
    )
    assert parse_baggage(html).carry_on == 1


def test_format_booking_options_separates_tickets_and_vendors():
    tickets = [
        (BookingOption(vendor="Plus Ultra", price=676.0, is_airline=True),
         BookingOption(vendor="lastminute.com", price=571.0, is_airline=False)),
        (BookingOption(vendor="Kiwi.com", price=120.0, is_airline=False),),
    ]
    assert format_booking_options(tickets) == (
        "*Plus Ultra:676;lastminute.com:571 | Kiwi.com:120"
    )


def test_booking_options_field_round_trips():
    """Un séparateur mal choisi corrompt la liste sans rien casser de visible."""
    tickets = (
        (BookingOption(vendor="Plus Ultra", price=676.0, is_airline=True),
         BookingOption(vendor="lastminute.com", price=571.0, is_airline=False)),
        (BookingOption(vendor="Gotogate", price=621.0, is_airline=False),),
    )
    assert parse_booking_options_field(format_booking_options(tickets)) == tickets


def test_booking_options_field_round_trips_the_airline_flag():
    """Sans l'astérisque, la compagnie se relirait comme une OTA."""
    tickets = ((BookingOption(vendor="Iberia", price=1036.0, is_airline=True),),)
    restored = parse_booking_options_field(format_booking_options(tickets))
    assert restored[0][0].is_airline is True


def test_booking_options_field_round_trips_a_real_panel():
    """Round-trip sur les 4 vendeurs de la fixture, pas sur un cas fabriqué."""
    tickets = (parse_booking_options(_panel_html()),)
    assert parse_booking_options_field(format_booking_options(tickets)) == tickets


def test_parse_booking_options_field_handles_empty():
    assert parse_booking_options_field("") == ()


def test_format_booking_options_handles_no_tickets():
    assert format_booking_options([]) == ""


# ─── champ `segments` ───

OUT_SEG = SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                     number="301", date="2027-04-28")
RET_SEG = SegmentRef(from_iata="LIM", to_iata="MAD", carrier="PU",
                     number="302", date="2027-05-21")
VY_SEG = SegmentRef(from_iata="CDG", to_iata="MAD", carrier="VY",
                    number="8472", date="2027-04-28")


def test_format_segment_refs_uses_google_own_format():
    # Reutiliser le format de Google evite d inventer une grammaire de plus.
    assert format_segment_refs([(OUT_SEG, RET_SEG)]) == (
        "MAD-LIM-PU-301-20270428,LIM-MAD-PU-302-20270521"
    )


def test_format_segment_refs_separates_distinct_tickets():
    # Une offre self-transfer porte un billet par troncon.
    assert format_segment_refs([(VY_SEG,), (OUT_SEG,)]) == (
        "CDG-MAD-VY-8472-20270428 | MAD-LIM-PU-301-20270428"
    )


def test_segment_refs_field_round_trips():
    tickets = ((OUT_SEG, RET_SEG),)
    assert parse_segment_refs_field(format_segment_refs(tickets)) == tickets


def test_two_tickets_do_not_collapse_into_one():
    # L ambiguite qui compte : 2 segments peuvent etre « 1 billet, 2 troncons »
    # ou « 2 billets ». Sans separateur distinct, l enrichissement compterait
    # un seul bagage la ou il y en a deux a payer.
    one = parse_segment_refs_field(format_segment_refs([(VY_SEG, OUT_SEG)]))
    two = parse_segment_refs_field(format_segment_refs([(VY_SEG,), (OUT_SEG,)]))
    assert len(one) == 1
    assert len(two) == 2


def test_parse_segment_refs_field_handles_empty():
    assert parse_segment_refs_field("") == ()
