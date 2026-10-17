"""L'adaptateur vers le 5-uplet que les scrapers attendent encore."""

from datetime import date

import pytest

from search_request import TripCandidate
from trip_adapter import to_legacy_combo, to_legacy_combos

ALLER_RETOUR = TripCandidate(legs=(
    (date(2027, 4, 28), "CDG", "LIM"),
    (date(2027, 5, 19), "LIM", "CDG"),
))


def test_un_candidat_a_deux_troncons_donne_le_cinq_uplet():
    assert to_legacy_combo(ALLER_RETOUR) == (
        date(2027, 4, 28), date(2027, 5, 19), 21, "CDG", "LIM")


def test_la_duree_est_calculee_et_non_portee():
    """Le 5-uplet porte la durée, `TripCandidate` non : elle se déduit des
    dates, et la porter en double serait deux sources de vérité."""
    court = TripCandidate(legs=(
        (date(2027, 4, 28), "CDG", "LIM"),
        (date(2027, 4, 29), "LIM", "CDG"),
    ))
    assert to_legacy_combo(court)[2] == 1


def test_un_aller_simple_leve_plutot_que_de_tronquer():
    """Un 5-uplet tronqué serait accepté par les scrapers et produirait des
    résultats faux en silence. Mieux vaut lever."""
    simple = TripCandidate(legs=((date(2027, 4, 28), "CDG", "LIM"),))
    with pytest.raises(ValueError) as exc:
        to_legacy_combo(simple)
    assert "1 tronçon" in str(exc.value)


def test_un_multi_destinations_leve_plutot_que_de_tronquer():
    multi = TripCandidate(legs=(
        (date(2027, 4, 28), "CDG", "YUL"),
        (date(2027, 5, 1), "YUL", "LIM"),
        (date(2027, 5, 21), "LIM", "CDG"),
    ))
    with pytest.raises(ValueError) as exc:
        to_legacy_combo(multi)
    assert "3 tronçon" in str(exc.value)


def test_la_conversion_en_lot_preserve_l_ordre():
    autre = TripCandidate(legs=(
        (date(2027, 4, 29), "ORY", "CUZ"),
        (date(2027, 5, 20), "CUZ", "ORY"),
    ))
    combos = to_legacy_combos([ALLER_RETOUR, autre])
    assert [c[3] for c in combos] == ["CDG", "ORY"]
