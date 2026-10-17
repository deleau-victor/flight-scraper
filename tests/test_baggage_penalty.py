"""Pénalité bagage : comparer à franchise équivalente."""
import pytest

import config
from scrapers.booking_panel import BaggageAllowance
from utils import compute_baggage_penalty

INCLUDED = BaggageAllowance(carry_on=1, checked=1, raw="1 free carry-on1st checked bag free")
NO_CHECKED = BaggageAllowance(carry_on=1, checked=0, raw="no checked bag")
UNKNOWN = BaggageAllowance(carry_on=-1, checked=-1, raw="")
NO_CABIN = BaggageAllowance(carry_on=0, checked=1, raw="no carry-on")


@pytest.fixture(autouse=True)
def fixed_costs(monkeypatch):
    """Coûts figés : les tests ne doivent pas dépendre du réglage courant."""
    monkeypatch.setattr(config, "BAGGAGE_CABIN_COST_ONE_WAY", 20)
    monkeypatch.setattr(config, "BAGGAGE_CHECKED_COST_ONE_WAY", 35)


def test_included_baggage_costs_nothing():
    assert compute_baggage_penalty([(INCLUDED, 2)], "checked") == 0.0


def test_missing_checked_bag_costs_once_per_direction():
    """Un A/R classique couvre 2 directions : 2 × 35."""
    assert compute_baggage_penalty([(NO_CHECKED, 2)], "checked") == 70.0


def test_self_transfer_pays_the_checked_bag_on_every_ticket():
    """Quatre billets one-way, trois sans soute : 3 × 35.

    C'est le biais que le modèle initial manquait.
    """
    allowances = [(NO_CHECKED, 1), (NO_CHECKED, 1), (INCLUDED, 1), (NO_CHECKED, 1)]
    assert compute_baggage_penalty(allowances, "checked") == 105.0


def test_cabin_only_ignores_a_missing_checked_bag():
    """L'utilisateur n'en veut pas : son absence ne coûte rien."""
    assert compute_baggage_penalty([(NO_CHECKED, 2)], "cabin") == 0.0


def test_cabin_only_ignores_an_included_checked_bag():
    """Symétrie : une soute incluse est un excédent, pas un avantage.

    Sans ce test, une implémentation qui CRÉDITERAIT la soute incluse passerait
    le test précédent.
    """
    assert compute_baggage_penalty([(INCLUDED, 2)], "cabin") == 0.0
    assert (
        compute_baggage_penalty([(INCLUDED, 2)], "cabin")
        == compute_baggage_penalty([(NO_CHECKED, 2)], "cabin")
    )


def test_missing_cabin_bag_costs_in_both_modes():
    """Le cabine compte toujours : « checked » implique le cabine."""
    assert compute_baggage_penalty([(NO_CABIN, 2)], "cabin") == 40.0
    assert compute_baggage_penalty([(NO_CABIN, 2)], "checked") == 40.0


def test_unknown_allowance_costs_nothing():
    """Une donnée manquante ne se déguise pas en donnée défavorable."""
    assert compute_baggage_penalty([(UNKNOWN, 2)], "checked") == 0.0


def test_empty_allowances_cost_nothing():
    assert compute_baggage_penalty([], "checked") == 0.0


def test_unknown_requirement_is_rejected():
    """Une faute de frappe dans la config doit crier, pas être silencieuse."""
    with pytest.raises(ValueError, match="BAGGAGE_REQUIREMENT"):
        compute_baggage_penalty([(INCLUDED, 2)], "hold")


def test_costs_are_read_from_config_at_call_time(monkeypatch):
    """Si les constantes étaient liées à l'import, ce test serait inerte."""
    monkeypatch.setattr(config, "BAGGAGE_CHECKED_COST_ONE_WAY", 50)
    assert compute_baggage_penalty([(NO_CHECKED, 2)], "checked") == 100.0


def test_only_a_positive_exclusion_is_penalised():
    """Le cœur du contrat : on pénalise sur « == 0 », pas sur « pas inclus ».

    Une implémentation en `!= 1` passerait tous les tests précédents et
    pénaliserait l'inconnu — exactement ce que la spec interdit.
    """
    unknown_checked = BaggageAllowance(carry_on=1, checked=-1, raw="")
    assert compute_baggage_penalty([(unknown_checked, 2)], "checked") == 0.0
    assert compute_baggage_penalty([(NO_CHECKED, 2)], "checked") == 70.0


def test_min_layover_depend_du_bagage_passe_et_non_d_une_globale():
    """Une FEUILLE reçoit la valeur qu'elle utilise, pas l'objet entier :
    elle reste testable sans construire une requête complète, et sa
    signature dit ce dont elle dépend."""
    from utils import min_layover_minutes

    assert min_layover_minutes("checked") > min_layover_minutes("cabin")


def test_un_bagage_inconnu_leve_dans_min_layover():
    from utils import min_layover_minutes

    with pytest.raises(ValueError) as exc:
        min_layover_minutes("soute")
    assert "soute" in str(exc.value)
