"""Logique de décision de Phase 0 : écart, classement, cache."""

from scrapers.hub_discovery import compute_gap, normalize_carrier
from scrapers.wiki_network import DirectRoute


def _route(carrier, gateway, seasonal=False):
    return DirectRoute(carrier=carrier, gateway=gateway, seasonal=seasonal)


def test_normalize_carrier_strips_common_suffixes():
    assert normalize_carrier("Plus Ultra Líneas Aéreas") == normalize_carrier(
        "Plus Ultra"
    )
    assert normalize_carrier("Delta Air Lines") == normalize_carrier("Delta")
    assert normalize_carrier("  LEVEL  ") == normalize_carrier("Level")


def test_normalize_carrier_does_not_conflate_distinct_carriers():
    """Un faux positif ferait disparaître une compagnie de l'écart, donc
    perdrait silencieusement un hub. Pas de fuzzy matching."""
    assert normalize_carrier("Air Europa") != normalize_carrier("Air France")
    assert normalize_carrier("LATAM") != normalize_carrier("Level")


def test_compute_gap_drops_already_seen_carriers():
    network = [
        _route("Air France", "CDG"),
        _route("KLM", "AMS"),
        _route("Plus Ultra Líneas Aéreas", "MAD"),
        _route("Level", "BCN"),
    ]
    seen = {"Air France", "KLM"}
    gap = compute_gap(network, seen)
    assert {r.gateway for r in gap} == {"MAD", "BCN"}


def test_compute_gap_tolerates_name_variants():
    """'Plus Ultra' vu dans nos résultats doit neutraliser
    'Plus Ultra Líneas Aéreas' du réseau."""
    network = [_route("Plus Ultra Líneas Aéreas", "MAD"), _route("Level", "BCN")]
    gap = compute_gap(network, {"Plus Ultra"})
    assert {r.gateway for r in gap} == {"BCN"}


def test_compute_gap_first_run_returns_whole_network():
    """Au premier run le CSV est absent, seen est vide : on teste tout.
    Comportement sûr — on n'élimine rien par ignorance."""
    network = [_route("Air France", "CDG"), _route("Level", "BCN")]
    assert len(compute_gap(network, set())) == 2


def test_seen_carriers_from_csv_reads_carriers_column(tmp_path):
    from scrapers.hub_discovery import seen_carriers_from_csv

    csv = tmp_path / "google_flights.csv"
    csv.write_text(
        "source,compagnies\n"
        "google_flights,\"Air France, KLM\"\n"
        "google_flights,Air Europa\n"
        "google_flights,\"Delta + LATAM\"\n",
        encoding="utf-8",
    )
    assert seen_carriers_from_csv(str(csv)) == {
        "Air France", "KLM", "Air Europa", "Delta", "LATAM",
    }


def test_seen_carriers_from_csv_missing_returns_empty_set(tmp_path):
    from scrapers.hub_discovery import seen_carriers_from_csv

    assert seen_carriers_from_csv(str(tmp_path / "inexistant.csv")) == set()


def test_seen_carriers_from_csv_bad_encoding_warns_and_returns_empty_set(
    tmp_path, capsys,
):
    """Un CSV non UTF-8 (ex. ré-enregistré depuis Excel) n'est pas un fichier
    absent : il doit se degrader de façon visible, pas planter ni se taire."""
    from scrapers.hub_discovery import seen_carriers_from_csv

    csv_path = tmp_path / "google_flights.csv"
    csv_path.write_bytes(
        "source,compagnies\ngoogle_flights,Plus Ultra Líneas Aéreas\n".encode(
            "latin-1"
        )
    )

    assert seen_carriers_from_csv(str(csv_path)) == set()
    assert "⚠️" in capsys.readouterr().out
