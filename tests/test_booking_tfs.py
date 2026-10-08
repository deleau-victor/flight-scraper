"""Encodeur tfs : les chaînes attendues ont été vérifiées en production."""
import base64

import pytest

from scrapers.booking_panel import SegmentRef, TfsLeg, build_tfs

D1, D2 = "2027-04-28", "2027-05-21"

# Ces trois chaînes ont atteint Google le 2026-10-08 :
#   ROUND_TRIP  -> page de réservation, 4 vendeurs, bloc bagage présent
#   HALF_PINNED -> liste des retours, segment LIM-MAD-PU-302-20270521
#   ONE_WAY     -> même encodage, Trip=2
ROUND_TRIP = (
    "CBwQAho_EgoyMDI3LTA0LTI4Ih8KA01BRBIKMjAyNy0wNC0yOBoDTElNKgJQVTIDMzAxagcIARID"
    "TUFEcgcIARIDTElNGj8SCjIwMjctMDUtMjEiHwoDTElNEgoyMDI3LTA1LTIxGgNNQUQqAlBVMgMz"
    "MDJqBwgBEgNMSU1yBwgBEgNNQURAAUgBcAGCAQsI____________AZgBAQ"
)
HALF_PINNED = (
    "CBwQAho_EgoyMDI3LTA0LTI4Ih8KA01BRBIKMjAyNy0wNC0yOBoDTElNKgJQVTIDMzAxagcIARID"
    "TUFEcgcIARIDTElNGh4SCjIwMjctMDUtMjFqBwgBEgNMSU1yBwgBEgNNQURAAUgBcAGCAQsI____"
    "________AZgBAQ"
)
ONE_WAY = (
    "CBwQAho_EgoyMDI3LTA0LTI4Ih8KA01BRBIKMjAyNy0wNC0yOBoDTElNKgJQVTIDMzAxagcIARID"
    "TUFEcgcIARIDTElNQAFIAXABggELCP___________wGYAQI"
)

OUT_SEG = SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                     number="301", date=D1)
RET_SEG = SegmentRef(from_iata="LIM", to_iata="MAD", carrier="PU",
                     number="302", date=D2)


def test_build_tfs_round_trip_matches_verified_string():
    legs = [
        TfsLeg(date=D1, from_iata="MAD", to_iata="LIM", segments=(OUT_SEG,)),
        TfsLeg(date=D2, from_iata="LIM", to_iata="MAD", segments=(RET_SEG,)),
    ]
    assert build_tfs(legs, trip="round-trip") == ROUND_TRIP


def test_build_tfs_half_pinned_leaves_return_unpinned():
    """Un tronçon sans segment produit une recherche, pas une réservation.

    C'est ce tfs qui sert à découvrir le numéro de vol du retour.
    """
    legs = [
        TfsLeg(date=D1, from_iata="MAD", to_iata="LIM", segments=(OUT_SEG,)),
        TfsLeg(date=D2, from_iata="LIM", to_iata="MAD"),
    ]
    assert build_tfs(legs, trip="round-trip") == HALF_PINNED


def test_build_tfs_one_way_sets_trip_code_2():
    legs = [TfsLeg(date=D1, from_iata="MAD", to_iata="LIM", segments=(OUT_SEG,))]
    assert build_tfs(legs, trip="one-way") == ONE_WAY


def test_build_tfs_round_trip_and_one_way_differ():
    """Garde-fou : si trip était ignoré, les deux tests ci-dessus passeraient
    encore tant que les chaînes attendues seraient elles-mêmes égales."""
    assert ROUND_TRIP != ONE_WAY


def test_no_max_price_varint_is_ten_bytes():
    """Le piège. Sur 9 octets, Google rend une page vide SANS erreur.

    On décode le champ 16 depuis la sortie réelle de build_tfs, sans
    réimplémenter l'encodeur.
    """
    legs = [TfsLeg(date=D1, from_iata="MAD", to_iata="LIM", segments=(OUT_SEG,))]
    raw = base64.urlsafe_b64decode(
        build_tfs(legs, trip="one-way") + "=" * (-len(build_tfs(legs, trip="one-way")) % 4)
    )
    start = raw.index(b"\x82\x01")          # tag du champ 16
    length = raw[start + 2]
    payload = raw[start + 3:start + 3 + length]
    assert payload[0] == 0x08               # champ 1 du sous-message
    assert payload[1:] == b"\xff" * 9 + b"\x01"
    assert len(payload[1:]) == 10


def test_build_tfs_rejects_unknown_trip():
    legs = [TfsLeg(date=D1, from_iata="MAD", to_iata="LIM")]
    with pytest.raises(ValueError, match="trip"):
        build_tfs(legs, trip="multi-city")


def test_build_tfs_rejects_empty_legs():
    with pytest.raises(ValueError, match="tronçon"):
        build_tfs([], trip="one-way")


def test_build_tfs_encodes_every_segment_of_a_connecting_leg():
    """Bout en bout, sans réseau : un tronçon CDG-AMS-AF-1340 puis
    AMS-LIM-KL-743 doit faire apparaître LES DEUX numéros de vol (et les
    deux compagnies) dans le `tfs` décodé — c'est tout l'enjeu des
    correspondances épinglables. `build_tfs` n'a pas changé (cf. brief) :
    ce test vérifie seulement qu'il reçoit bien un tronçon à 2 segments."""
    leg = TfsLeg(
        date="2026-11-20", from_iata="CDG", to_iata="LIM",
        segments=(
            SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                       number="1340", date="2026-11-20"),
            SegmentRef(from_iata="AMS", to_iata="LIM", carrier="KL",
                       number="743", date="2026-11-20"),
        ),
    )
    tfs = build_tfs([leg], trip="one-way")
    raw = base64.urlsafe_b64decode(tfs + "=" * (-len(tfs) % 4))
    assert b"1340" in raw
    assert b"743" in raw
    assert b"AF" in raw
    assert b"KL" in raw
