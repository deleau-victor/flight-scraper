"""Décisions de l'enrichissement : quoi enrichir, et qu'en conclure.

`booking_panel.py` acquiert et analyse ; ce module décide. Même séparation que
`wiki_network.py` (acquisition) et `hub_discovery.py` (décision).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from models import FlightOffer
from scrapers.booking_panel import (
    BookingPanel, SegmentRef, TfsLeg, format_booking_options,
    format_segment_refs, is_pinnable, parse_segment_refs_field,
)
from utils import calculate_score, compute_baggage_penalty


@dataclass(frozen=True)
class Ticket:
    """Un billet : ce qui s'achète d'un bloc, avec UNE franchise bagage.

    `directions` est le nombre de trajets simples couverts — 2 pour un
    aller-retour, 1 pour un one-way. C'est l'unité de facturation du bagage.
    """
    legs: tuple[TfsLeg, ...]
    trip: str
    directions: int


def outbound_segments_field(leg: TfsLeg) -> str:
    """Sérialise l'aller d'une offre aller-retour, ou rend `""`.

    La vérification a lieu ICI parce que c'est le dernier endroit où les vrais
    points extrêmes du tronçon sont connus. Google n'expose que le premier
    segment : un CDG→LIM via AMS ne livre que `CDG-AMS`. Une fois sérialisé,
    ce segment décrirait un tronçon CDG→AMS parfaitement cohérent, et
    `is_pinnable` le validerait à tort.

    Le retour n'est pas sérialisé : il n'est pas encore connu. Une page de
    résultats n'expose que les segments de l'aller.
    """
    if not is_pinnable(leg):
        return ""
    return format_segment_refs([[leg.segments[0]]])


def self_transfer_segments_field(legs: Sequence[TfsLeg]) -> str:
    """Sérialise les tronçons d'une offre self-transfer : un billet chacun.

    Tout ou rien : enrichir une partie seulement donnerait un prix qui ne
    correspond à aucun voyage réel.
    """
    if not all(is_pinnable(leg) for leg in legs):
        return ""
    return format_segment_refs([[leg.segments[0]] for leg in legs])


def tickets_for_offer(offer: FlightOffer) -> tuple[Ticket, ...]:
    """Décompose une offre en billets.

    `offer.segments` vide signifie « non enrichissable » — la garde a été posée
    à la sérialisation, il n'y a rien à revalider.

    Pour un aller-retour classique, le tronçon retour est construit depuis les
    champs de l'offre et laissé **non épinglé** : son numéro de vol n'est pas
    encore connu, et c'est l'étape d'épinglage de Task 10 qui le découvrira.
    """
    per_ticket = parse_segment_refs_field(offer.segments)
    if not per_ticket:
        return ()

    def leg_of(segment: SegmentRef) -> TfsLeg:
        return TfsLeg(
            date=segment.date, from_iata=segment.from_iata,
            to_iata=segment.to_iata, segments=(segment,),
        )

    if offer.self_transfer:
        return tuple(
            Ticket(legs=(leg_of(segments[0]),), trip="one-way", directions=1)
            for segments in per_ticket
        )

    outbound = leg_of(per_ticket[0][0])
    bare_return = TfsLeg(
        date=offer.retour_date,
        from_iata=offer.to_airport,
        to_iata=offer.from_airport,
    )
    return (Ticket(legs=(outbound, bare_return), trip="round-trip", directions=2),)


def select_finalists(
    offers: Sequence[FlightOffer], top_n: int,
) -> tuple[list[FlightOffer], list[FlightOffer]]:
    """Coupe au top-N sur le score affiché. Rend (finalistes, reste)."""
    ordered = sorted(offers, key=lambda o: o.score)
    return ordered[:top_n], ordered[top_n:]


def max_observed_discount(offers: Sequence[FlightOffer]) -> float:
    """Plus forte remise effectivement constatée dans ce run.

    Mesurée, jamais câblée. `prix_reservable == 0` signifie « aucun panneau
    lu », pas « gratuit » : ces offres sont écartées du calcul.
    """
    ratios = [
        (o.prix_billet - o.prix_reservable) / o.prix_billet
        for o in offers
        if o.prix_reservable > 0 and o.prix_billet > 0
    ]
    return max([r for r in ratios if r > 0], default=0.0)


def cut_may_have_excluded(
    finalists: Sequence[FlightOffer],
    rest: Sequence[FlightOffer],
    discount: float,
) -> FlightOffer | None:
    """L'offre la mieux classée hors coupe aurait-elle pu gagner ?

    La coupe se fait sur le prix affiché, l'ordre final sur le prix
    réservable : une offre juste sous la coupe pourrait remonter. On le
    signale, on ne corrige pas — élargir la coupe est une décision de
    l'utilisateur, pas un effet de bord silencieux.
    """
    if not rest or not finalists:
        return None
    best = min(o.score for o in finalists)
    candidate = min(rest, key=lambda o: o.score)
    if candidate.score - candidate.prix_billet * discount < best:
        return candidate
    return None


def apply_panels(
    offer: FlightOffer,
    panels: Sequence[BookingPanel],
    requirement: str,
) -> FlightOffer:
    """Applique les panneaux lus à une offre, et la reclasse.

    Sans aucun panneau, l'offre garde son prix affiché et ne reçoit aucune
    pénalité : une lecture manquée ne doit pas dégrader une offre.
    """
    if not panels:
        return replace(offer, prix_reservable=offer.prix_billet)

    tickets = tickets_for_offer(offer)
    # `tickets_for_offer` échoue tout ou rien (cf. sa docstring) : soit elle
    # rend autant de billets que de panneaux, soit elle rend `()`. Le repli
    # suppose alors un aller-retour (2 directions) — hypothèse qui ne devrait
    # jamais s'exercer en production, puisqu'un appelant correct ne va
    # chercher des panneaux que pour une offre dont `tickets_for_offer` a
    # déjà réussi (cf. l'invariant documenté sur `offer.segments`). Il ne
    # couvre ici que les offres de test qui omettent `segments`.
    directions = [t.directions for t in tickets] or [2] * len(panels)

    bookable = sum(panel.cheapest.price for panel in panels)
    vendors = " + ".join(panel.cheapest.vendor for panel in panels)
    penalty = compute_baggage_penalty(
        [(panel.baggage, directions[i]) for i, panel in enumerate(panels)],
        requirement,
    )
    detail = " | ".join(
        f"cabine={panel.baggage.carry_on},soute={panel.baggage.checked}"
        for panel in panels
    )

    return replace(
        offer,
        prix_reservable=bookable,
        vendeur=vendors,
        booking_options=format_booking_options([p.options for p in panels]),
        baggage_penalty=penalty,
        baggage_detail=detail,
        score=calculate_score(
            bookable, offer.duree_min, offer.nb_escales,
            offer.from_airport, offer.to_airport,
            self_transfer=offer.self_transfer,
            baggage_penalty=penalty,
        ),
    )
