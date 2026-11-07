"""Les faits du RETOUR sont dans la page qu'on charge déjà pour l'épingler.

`resolve_return_segments_async` ouvre une page de recherche dont l'aller est
épinglé, pour y lire la chaîne du retour. Elle en extrait cinq `SegmentRef`
et JETTE le blob `ds:1` — qui porte, pour chacun de ces segments, les quinze
attributs d'affichage : heures, dates, durée, appareil, cabine, espace
jambes, CO₂, noms d'aéroports, opérant.

MESURÉ sur la capture : la page porte 2 chaînes (l'aller ET le retour), avec
2 et 3 jeux de faits. L'enrichissement du retour ne coûte donc RIEN de plus
que ce qu'on paie déjà — c'est arrêter de jeter, pas collecter davantage.

Troisième fois dans la journée que ce motif apparaît : la donnée est
chargée, payée, et le code n'en lit qu'une fraction parce que personne
n'avait eu besoin du reste.
"""

from pathlib import Path

from scrapers.booking_panel import (
    SegmentRef, TfsLeg, resolve_return_segments_async,
    resolve_return_with_facts_async,
)

FIXTURES = Path(__file__).parent / "fixtures"
PAGE = (FIXTURES / "retours_epingles.html").read_text(encoding="utf-8")

ALLER = TfsLeg(date="2027-05-01", from_iata="CDG", to_iata="LIM", segments=(
    SegmentRef(from_iata="CDG", to_iata="YUL", carrier="AC", number="871",
               date="2027-05-01"),
    SegmentRef(from_iata="YUL", to_iata="LIM", carrier="AC", number="88",
               date="2027-05-01")))
RETOUR = TfsLeg(date="2027-05-24", from_iata="LIM", to_iata="CDG")


async def _page(url, ready):
    return PAGE


async def test_la_chaine_du_retour_est_lue_comme_avant():
    """L'ancienne fonction garde son contrat : les callers et leurs tests ne
    doivent pas bouger pour qu'on récupère des faits."""
    segments = await resolve_return_segments_async(
        [ALLER, RETOUR], locale="en-US", fetch=_page)
    assert [f"{s.carrier}{s.number}" for s in segments] == \
           ["AV74", "AC99", "AC874"]


async def test_les_FAITS_du_retour_sont_rendus_avec_la_chaine():
    segments, faits = await resolve_return_with_facts_async(
        [ALLER, RETOUR], locale="en-US", fetch=_page)
    assert [f"{s.carrier}{s.number}" for s in segments] == \
           ["AV74", "AC99", "AC874"]
    assert len(faits) >= 3, faits


async def test_chaque_segment_du_retour_porte_ses_attributs():
    """Ce qu'on jetait : quinze champs par segment, déjà chargés."""
    from scrapers.booking_panel import identity_key

    segments, faits = await resolve_return_with_facts_async(
        [ALLER, RETOUR], locale="en-US", fetch=_page)
    dernier = faits[identity_key(segments[-1])]
    assert dernier.aircraft == "Boeing 777"
    assert dernier.duration_min == 405
    assert dernier.cabin_code == 1
    assert dernier.legroom == "31 in"
    assert dernier.co2_grams == 372878
    assert dernier.carrier_name == "Air Canada"


async def test_les_faits_sont_INDEXES_par_identite_de_segment():
    """La même clé que `segments_facts` de l'offre : aller et retour peuvent
    donc vivre dans UN seul champ, sans en ajouter un second."""
    from scrapers.booking_panel import identity_key

    segments, faits = await resolve_return_with_facts_async(
        [ALLER, RETOUR], locale="en-US", fetch=_page)
    assert all(identity_key(s) in faits for s in segments)


async def test_une_page_sans_retour_ne_rend_ni_chaine_ni_faits():
    async def vide(url, ready):
        return "<html><body></body></html>"

    segments, faits = await resolve_return_with_facts_async(
        [ALLER, RETOUR], locale="en-US", fetch=vide)
    assert segments is None and faits == {}


# ──────────────────────────── LE SITE D'APPEL ────────────────────────────
#
# `resolve_return_with_facts_async` peut être parfaite et n'être appelée par
# personne. C'est la forme exacte du défaut qui a rendu le filet inerte, puis
# le rechargement, puis la mesure de charge — trois fois aujourd'hui. On teste
# donc que l'ENRICHISSEMENT les range dans l'offre.

async def test_l_enrichissement_RANGE_les_faits_du_retour_dans_l_offre():
    """Le CÂBLAGE, et pour de vrai : on enrichit une offre de bout en bout et
    on regarde ce que le champ de l'offre contient à la sortie.

    Une première version de ce test appelait `fusionner_faits` directement,
    sans passer par l'enrichissement. Elle passait, et la mutation qui
    retirait la fusion du site d'appel SURVIVAIT — un test de câblage qui ne
    traverse pas le câble ne teste rien.
    """
    from scrapers.booking_enrichment import (
        enrich_offer_async, outbound_segments_field,
    )
    from scrapers.booking_panel import identity_key, parse_segment_facts_field
    from tests.test_booking_enrichment_async import (
        OUT_LEG, PANEL_HTML, RETURN_HTML, _no_throttle, _router, offer,
    )

    # La capture RÉELLE : `booking_return_options.html` est une page
    # synthétique à une ligne, SANS blob — elle ne peut donc rien prouver ici.
    fetch = _router({"/search?": PAGE, "/booking?": PANEL_HTML})
    enrichie, _ = await enrich_offer_async(
        offer(from_airport="CDG", to_airport="LIM",
              depart_date="2027-05-01", retour_date="2027-05-24",
              segments=outbound_segments_field(ALLER)),
        locale="en-US", requirement="checked", fetch=fetch,
        throttle=_no_throttle,
    )
    assert enrichie.segments_retour, "le retour doit être résolu"

    faits = parse_segment_facts_field(enrichie.segments_facts)
    dernier = SegmentRef(from_iata="YUL", to_iata="CDG", carrier="AC",
                         number="874", date="2027-05-24")
    assert identity_key(dernier) in faits, sorted(faits)
    assert faits[identity_key(dernier)].aircraft == "Boeing 777"


def test_les_faits_de_l_ALLER_ne_sont_pas_ecrases():
    """L'offre arrive avec les faits de son aller, lus en phase 1. Les
    remplacer par ceux du retour perdrait la moitié du voyage."""
    from scrapers.booking_enrichment import fusionner_faits
    from scrapers.booking_panel import (
        SegmentFacts, format_segment_facts, identity_key,
        parse_segment_facts_field,
    )

    aller = SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                       number="482", date="2027-04-28")
    retour = SegmentRef(from_iata="LIM", to_iata="CDG", carrier="AF",
                        number="483", date="2027-05-21")
    champ_aller = format_segment_facts(
        {identity_key(aller): SegmentFacts(aircraft="Airbus A350")})

    fusionnes = parse_segment_facts_field(fusionner_faits(
        champ_aller, {identity_key(retour): SegmentFacts(aircraft="Boeing 777")}))
    assert fusionnes[identity_key(aller)].aircraft == "Airbus A350"
    assert fusionnes[identity_key(retour)].aircraft == "Boeing 777"


def test_sans_faits_de_retour_le_champ_de_l_aller_est_rendu_INTACT():
    """Pas de réécriture gratuite : une offre sans retour résolu doit garder
    exactement le champ qu'elle portait."""
    from scrapers.booking_enrichment import fusionner_faits

    assert fusionner_faits("abc", {}) == "abc"
    assert fusionner_faits("", {}) == ""
