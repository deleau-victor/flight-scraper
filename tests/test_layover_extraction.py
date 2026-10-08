"""Extraction des codes d'escale depuis le texte des cellules Google Flights.

Les chaînes de ce fichier sont des captures RÉELLES (CDG→LIM, 2026-11-20) lues
via selectolax, qui concatène sans newline — contrairement à innerText.
"""

from pathlib import Path

import pytest

from utils import extract_layover_codes

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("text, expected", [
    # --- formats observés en production ---
    ("1 stop2 hr 15 min AMSAmsterdam Airport Schiphol", ["AMS"]),
    ("1 stop1 hr 5 min MADAdolfo Suárez Madrid-Barajas Airport", ["MAD"]),
    ("1 stop2 hr 20 min BOGEl Dorado International Airport", ["BOG"]),
    (
        "1 stop3 hr 15 min YULMontréal-Pierre Elliott Trudeau "
        "International Airport",
        ["YUL"],
    ),
    (
        "1 stop1 hr 30 min GRUSão Paulo/Guarulhos–Governor André Franco "
        "Montoro International Airport",
        ["GRU"],
    ),
    # variante « Long layover » : la durée apparaît deux fois, le code une seule
    (
        "1 stop13 hr 50 min layoverLong layover13 hr 50 min AMS"
        "Amsterdam Airport Schiphol",
        ["AMS"],
    ),
    # --- absence d'escale ---
    ("Nonstop", []),
    ("", []),
    # --- robustesse : formats non observés, ne doivent jamais lever ---
    ("2 stops", []),
    (
        "2 stops2 hr 15 min MADMadrid Airport1 hr 30 min BOGEl Dorado",
        ["MAD", "BOG"],
    ),
    ("1 stop2 hrAMSAmsterdam Airport Schiphol", ["AMS"]),
])
def test_extracts_layover_codes(text, expected):
    assert extract_layover_codes(text) == expected


def test_tolerates_none():
    assert extract_layover_codes(None) == []


def test_extract_layovers_from_html_follows_parse_response_order():
    """Section 1 : 3 vols. Section 2 : 3 li, dernière tronquée → 2 vols.
    Total attendu : 5 entrées, dans l'ordre du document."""
    from fast_flights_patch import extract_layovers_from_html

    html = (FIXTURES / "google_flights_layovers.html").read_text(encoding="utf-8")
    assert extract_layovers_from_html(html) == [
        ["AMS"],   # KLM
        ["MAD"],   # Air Europa
        [],        # Air France, nonstop
        ["BOG"],   # Avianca
        ["AMS"],   # Air Canada, long layover
    ]


def test_extract_layovers_from_html_tolerates_empty_document():
    from fast_flights_patch import extract_layovers_from_html

    assert extract_layovers_from_html("<div></div>") == []


def test_patch_attaches_layover_codes_to_flights():
    """parse_response patché doit rendre des Flight porteurs de layover_codes,
    alignés sur les vols, sans altérer les champs existants."""
    import fast_flights_patch  # applique les patches à l'import
    from fast_flights.core import parse_response

    class _FakeResponse:
        text = (FIXTURES / "google_flights_layovers.html").read_text(encoding="utf-8")
        text_markdown = ""

    result = parse_response(_FakeResponse())
    assert len(result.flights) == 5
    assert [f.layover_codes for f in result.flights] == [
        ["AMS"], ["MAD"], [], ["BOG"], ["AMS"],
    ]
    # champs existants préservés
    assert result.flights[0].name == "KLM"
    assert result.flights[0].price == "704"


def test_patch_degrades_to_empty_lists_when_extraction_raises(monkeypatch, capsys):
    """Si extract_layovers_from_html lève (DOM Google cassé), le patch ne doit
    pas planter : tous les vols reçoivent layover_codes=[] et un avertissement
    est affiché (pas de dégradation silencieuse)."""
    import fast_flights_patch
    from fast_flights.core import parse_response

    def _raise(html):
        raise RuntimeError("DOM cassé (simulation de test)")

    monkeypatch.setattr(fast_flights_patch, "extract_layovers_from_html", _raise)
    monkeypatch.setattr(fast_flights_patch, "_layover_exception_warned", False)

    class _FakeResponse:
        text = (FIXTURES / "google_flights_layovers.html").read_text(encoding="utf-8")
        text_markdown = ""

    result = parse_response(_FakeResponse())
    assert len(result.flights) == 5
    assert [f.layover_codes for f in result.flights] == [[], [], [], [], []]
    # Substring propre à CETTE cause (pas seulement "⚠️", que le mismatch de
    # test_patch_degrades_to_empty_lists_on_count_mismatch émet aussi sur le
    # même chemin) : un mutant qui supprimerait tout le bloc print spécifique
    # à l'exception laisserait passer ce test si l'assertion ne vérifiait que
    # l'émoji — vérifié par mutation, cf. rapport.
    assert "a levé une exception" in capsys.readouterr().out


def test_patch_degrades_to_empty_lists_on_count_mismatch(monkeypatch, capsys):
    """Si extract_layovers_from_html rend un nombre de listes différent du
    nombre de vols (DOM Google modifié), le patch dégrade en listes vides par
    vol plutôt que de désaligner les escales — et avertit (pas de dégradation
    silencieuse)."""
    import fast_flights_patch
    from fast_flights.core import parse_response

    monkeypatch.setattr(
        fast_flights_patch, "extract_layovers_from_html", lambda html: [["XXX"]]
    )
    monkeypatch.setattr(fast_flights_patch, "_layover_mismatch_warned", False)

    class _FakeResponse:
        text = (FIXTURES / "google_flights_layovers.html").read_text(encoding="utf-8")
        text_markdown = ""

    result = parse_response(_FakeResponse())
    assert len(result.flights) == 5
    assert [f.layover_codes for f in result.flights] == [[], [], [], [], []]
    out = capsys.readouterr().out
    assert "⚠️" in out
    # Exclut explicitement la cause de l'autre test : si les deux branches se
    # redéclenchaient l'une l'autre (I2), ce message apparaîtrait aussi ici.
    assert "a levé une exception" not in out


def test_cache_roundtrips_layover_codes(tmp_path, monkeypatch):
    import cache

    monkeypatch.setattr(cache, "ONE_WAY_CACHE", str(tmp_path / "one_way"))
    monkeypatch.setattr(cache, "_dirs_ensured", False)

    class _Flight:
        name = "Plus Ultra"
        price = "450"
        departure = ""
        arrival = ""
        duration = "12 hr"
        stops = 1
        arrival_time_ahead = ""
        delay = ""
        is_best = False
        layover_codes = ["MAD"]

    from datetime import date

    cache.save_one_way_cache(date(2026, 11, 20), "CDG", "LIM", [_Flight()])
    reloaded = cache.get_one_way_cache(date(2026, 11, 20), "CDG", "LIM")
    assert reloaded[0].layover_codes == ["MAD"]


def test_cache_legacy_format_reads_without_layover_codes(tmp_path, monkeypatch):
    """Les 528 fichiers de cache existants n'ont pas le champ : ils doivent se
    relire en [] et non lever."""
    import json

    import cache

    monkeypatch.setattr(cache, "ONE_WAY_CACHE", str(tmp_path / "one_way"))
    monkeypatch.setattr(cache, "_dirs_ensured", False)
    cache._ensure_cache_dirs()

    from datetime import date, datetime

    path = tmp_path / "one_way" / "CDG_LIM_2026-11-20.json"
    path.write_text(json.dumps({
        "cached_at": datetime.now().isoformat(),
        "flights": [{"name": "KLM", "price": "704", "stops": 1}],
    }), encoding="utf-8")

    reloaded = cache.get_one_way_cache(date(2026, 11, 20), "CDG", "LIM")
    assert reloaded[0].layover_codes == []
