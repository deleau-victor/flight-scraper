"""La pénalité bagage entre dans le score comme un coût parmi les autres."""
from utils import calculate_score


def test_baggage_penalty_adds_to_the_score():
    without = calculate_score(571, 730, 0, "MAD", "LIM")
    with_bag = calculate_score(571, 730, 0, "MAD", "LIM", baggage_penalty=70.0)
    assert with_bag - without == 70.0


def test_baggage_penalty_defaults_to_neutral():
    """Les 3 sites d'appel existants n'ont pas à changer."""
    assert (
        calculate_score(571, 730, 0, "MAD", "LIM")
        == calculate_score(571, 730, 0, "MAD", "LIM", baggage_penalty=0.0)
    )


def test_an_infinite_price_short_circuits_before_any_computation():
    """Le court-circuit doit précéder tout calcul.

    `inf + fini == inf` : asserter le seul résultat ne distinguerait pas un
    court-circuit présent d'un court-circuit absent. On passe donc une durée
    non numérique — sans le court-circuit, `duree_min / 60` lèverait
    TypeError avant d'arriver à la somme.
    """
    assert calculate_score(
        float("inf"), None, 0, "MAD", "LIM", baggage_penalty=70.0
    ) == float("inf")


def test_a_cheaper_flight_without_baggage_can_lose_to_a_dearer_one_with_it():
    """Le cas qui justifie toute la Phase 4.

    571 € soute incluse contre 560 € sans soute : à franchise équivalente, le
    second coûte en réalité 630 €. Comparer les prix nus les classerait à
    l'envers.
    """
    with_bag = calculate_score(571, 730, 0, "MAD", "LIM", baggage_penalty=0.0)
    without_bag = calculate_score(560, 730, 0, "MAD", "LIM", baggage_penalty=70.0)
    assert with_bag < without_bag
