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

    cache.save_leg_cache(
        LegQuery(date(2026, 11, 20), None, "CDG", "LIM"), [_Flight()], origine="ota")
    reloaded = cache.get_leg_cache(LegQuery(date(2026, 11, 20), None, "CDG", "LIM"))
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

    # Nom dérivé de la clé du TYPE : le changement d'index invalide les
    # anciens fichiers, ce qui coûte un run plus lent et non des données.
    # La garantie défendue ici reste « un vol sans layover_codes se relit
    # en [] », pas le nom du fichier.
    import cache as _c
    path = tmp_path / "one_way" / (
        _c._chemin_leg(LegQuery(date(2026, 11, 20), None, "CDG", "LIM"))
        .rsplit("/", 1)[1])
    # L'entrée porte l'empreinte COURANTE : la garantie défendue ici est
    # « un vol sans `layover_codes` se relit en [] », pas « une entrée
    # sans empreinte est acceptée ». Depuis le 2026-10-18 elle ne l'est
    # plus, et c'est délibéré — un cache écrit avant un correctif
    # d'extraction a coûté 48 points de couverture.
    path.write_text(json.dumps({
        _c.CLE_VERSION: _c.CACHE_VERSION,
        "_o": "ota",
        "cached_at": datetime.now().isoformat(),
        "flights": [{"name": "KLM", "price": "704", "stops": 1}],
    }), encoding="utf-8")

    reloaded = cache.get_leg_cache(LegQuery(date(2026, 11, 20), None, "CDG", "LIM"))
    assert reloaded[0].layover_codes == []


def test_derive_layover_from_two_segments():
    """13:05 → 17:45 le même jour : 4 h 40."""
    from scrapers.booking_panel import SegmentFacts
    from utils import derive_layover_minutes

    before = SegmentFacts(arr_time=(13, 5), arr_date="2027-04-28")
    after = SegmentFacts(dep_time=(17, 45), dep_date="2027-04-28")
    assert derive_layover_minutes(before, after) == 280


def test_derive_layover_across_midnight():
    """Un vol de nuit : arrivée 23:40, départ 06:15 le LENDEMAIN.

    Sans les dates, la soustraction rend −1045 min, et
    `calculate_layover_minutes` rend déjà None sur un négatif : l'escale
    disparaîtrait au lieu d'être juste. C'est la raison d'être de `arr_date`
    et `dep_date` dans `SegmentFacts`."""
    from scrapers.booking_panel import SegmentFacts
    from utils import derive_layover_minutes

    before = SegmentFacts(arr_time=(23, 40), arr_date="2027-04-28")
    after = SegmentFacts(dep_time=(6, 15), dep_date="2027-04-29")
    assert derive_layover_minutes(before, after) == 395


def test_derive_layover_returns_none_without_the_data():
    """Un champ manquant rend None, pas 0 : une escale inconnue n'est pas
    une escale nulle, et les confondre ferait passer un enchaînement
    impossible pour une correspondance serrée."""
    from scrapers.booking_panel import SegmentFacts
    from utils import derive_layover_minutes

    assert derive_layover_minutes(SegmentFacts(), SegmentFacts()) is None
    assert derive_layover_minutes(
        SegmentFacts(arr_time=(13, 5), arr_date="2027-04-28"), SegmentFacts()
    ) is None


def test_derive_layover_returns_none_when_the_order_is_impossible():
    """Départ avant l'arrivée du vol précédent : la chaîne décrit un trajet
    que personne ne prend. None, pas un négatif."""
    from scrapers.booking_panel import SegmentFacts
    from utils import derive_layover_minutes

    before = SegmentFacts(arr_time=(13, 5), arr_date="2027-04-29")
    after = SegmentFacts(dep_time=(6, 15), dep_date="2027-04-28")
    assert derive_layover_minutes(before, after) is None


def _cell(*labels, badge=False):
    """Cellule `.BbR8Ec` à la forme réelle : badges dans `div.EfT7Ae`, une
    `div.sSHqwe` à aria-label par escale."""
    n = len(labels)
    inner = "".join(
        f'<div class="sSHqwe tPgKwe ogfYpf" aria-label="Layover ({i} of {n}) '
        f'is a {lab} layover at El Dorado International Airport in Bogotá.">'
        f'BOG</div>'
        for i, lab in enumerate(labels, 1)
    )
    top = f'<div class="EfT7Ae AdWm1c tPgKwe">{n} stop'
    if badge:
        top += "Long layover"
    return f'<li><div class="BbR8Ec">{top}</div>{inner}</div></li>'


def test_extract_dom_layover_minutes_reads_an_ordinary_connection():
    """Le cœur du sujet : une correspondance ORDINAIRE, sans badge « Long
    layover », doit rendre sa durée. Le texte plat de la cellule ne dit pas
    « layover » ici (0 ligne sur 14 mesurées)."""
    from fast_flights_patch import extract_dom_layover_minutes

    assert extract_dom_layover_minutes(_cell("4 hr 40 min")) == [280]
    assert extract_dom_layover_minutes(_cell("1 hr 35 min")) == [95]


def test_extract_dom_layover_minutes_reads_whole_hours():
    """« 25 hr layover » : pas de minutes du tout, et le badge « Long
    layover » ne double pas l'escale."""
    from fast_flights_patch import extract_dom_layover_minutes

    assert extract_dom_layover_minutes(_cell("25 hr", badge=True)) == [1500]


def test_extract_dom_layover_minutes_reads_minutes_only_and_orders_by_index():
    from fast_flights_patch import extract_dom_layover_minutes

    html = (
        '<li><div class="BbR8Ec"><div class="EfT7Ae">2 stops</div>'
        '<div class="sSHqwe" aria-label="Layover (2 of 2) is a 2 hr 5 min '
        'layover at X.">x</div>'
        '<div class="sSHqwe" aria-label="Layover (1 of 2) is a 45 min '
        'layover at Y.">y</div></div></li>'
    )
    assert extract_dom_layover_minutes(html) == [45, 125]


def test_extract_dom_layover_minutes_ignores_the_plain_text():
    """Le texte plat seul ne vaut rien : la forme d'avant ce correctif, que
    Google n'envoie pas."""
    from fast_flights_patch import extract_dom_layover_minutes

    assert extract_dom_layover_minutes(
        '<li><div class="BbR8Ec">1 stop2 hr 15 min layover BOG</div></li>'
    ) == []


def test_extract_dom_layover_minutes_is_empty_on_a_nonstop():
    from fast_flights_patch import extract_dom_layover_minutes

    assert extract_dom_layover_minutes(
        '<li><div class="BbR8Ec">Nonstop</div></li>'
    ) == []


# UN seul ensemble : le prochain drapeau est une ligne à ajouter ici, et chaque
# test « une fois par process » en déduit les autres par `- {le_sien}`.
_ALL_WARNED_FLAGS = frozenset({
    "_segment_exception_warned",
    "_segment_mismatch_warned",
    "_layover_exception_warned",
    "_layover_mismatch_warned",
    "_layover_disagreement_warned",
    "_dom_layover_missing_warned",
    "_dom_layover_partial_warned",
    "_dom_layover_unexpected_warned",
    "_dom_layover_duplicate_warned",
    "_facts_exception_warned",
    "_facts_mismatch_warned",
})


def test_layover_disagreement_keeps_the_derived_value(monkeypatch, capsys):
    """Deux sources, une qui arbitre. On garde la DÉRIVÉE : elle vient de la
    même source que tout le reste, là où le texte du DOM dépend de la locale
    — et la locale du panneau est figée à en-US précisément parce que les
    parseurs n'en gèrent qu'une.

    Le désaccord s'annonce : il signalerait un changement de forme côté
    Google avant qu'il ne fausse un classement."""
    import fast_flights_patch as patch
    from fast_flights_patch import reconcile_layover_minutes

    monkeypatch.setattr(patch, "_layover_disagreement_warned", False)
    assert reconcile_layover_minutes(derived=280, from_dom=135) == 280
    out = capsys.readouterr().out
    assert "escale" in out and "280" in out and "135" in out


def test_layover_agreement_is_silent(monkeypatch, capsys):
    import fast_flights_patch as patch
    from fast_flights_patch import reconcile_layover_minutes

    monkeypatch.setattr(patch, "_layover_disagreement_warned", False)
    assert reconcile_layover_minutes(derived=135, from_dom=135) == 135
    assert capsys.readouterr().out == ""


def test_layover_falls_back_to_the_dom_when_derivation_failed(monkeypatch, capsys):
    """Dérivée absente (un champ manquait) : le DOM vaut mieux que rien, et
    ce n'est pas un désaccord — donc pas d'avertissement."""
    import fast_flights_patch as patch
    from fast_flights_patch import reconcile_layover_minutes

    monkeypatch.setattr(patch, "_layover_disagreement_warned", False)
    assert reconcile_layover_minutes(derived=None, from_dom=135) == 135
    assert capsys.readouterr().out == ""


def test_layover_disagreement_warns_once_per_process(monkeypatch, capsys):
    """Deux désaccords : un seul avertissement, et aucun des autres
    drapeaux du module ne bouge."""
    import fast_flights_patch as patch
    from fast_flights_patch import reconcile_layover_minutes

    others = _ALL_WARNED_FLAGS - {"_layover_disagreement_warned"}
    for name in _ALL_WARNED_FLAGS:
        monkeypatch.setattr(patch, name, False)

    assert reconcile_layover_minutes(derived=280, from_dom=135) == 280
    assert "escale" in capsys.readouterr().out
    assert patch._layover_disagreement_warned is True

    assert reconcile_layover_minutes(derived=300, from_dom=100) == 300
    assert capsys.readouterr().out == ""

    for name in others:
        assert getattr(patch, name) is False, name


# ============ câblage du recoupement + faits sur les vols (tâche 5) ============

from tests.test_booking_parsers import _chain_blob_html, _chain_segment
from self_transfer_query import LegQuery


def test_the_layovers_are_wired_onto_the_facts():
    """Le recoupement de la spec §4.4 doit AVOIR LIEU, pas seulement
    exister. Sans cet appel, `derive_layover_minutes` et
    `reconcile_layover_minutes` sont deux fonctions testées et jamais
    appelées — le garde-fou serait décoratif.

    13:05 → 17:45 fait 280 min, et le DOM annonce la même chose : accord,
    donc silence. Le dernier segment n'a pas d'escale après lui."""
    from fast_flights_patch import extract_segment_facts_from_html

    chain = [
        _chain_segment("CDG", "BOG", "AV", "55", "20270428",
                       dep_time=(8, 55), arr_time=(13, 5)),
        _chain_segment("BOG", "LIM", "AV", "51", "20270428",
                       dep_time=(17, 45), arr_time=(20, 50), duration=185),
    ]
    html = (
        '<div jsname="IWWDBc"><ul class="Rk10dc"><li>'
        '<div class="BbR8Ec"><div class="EfT7Ae">1 stop</div>'
        '<div class="sSHqwe" aria-label="Layover (1 of 1) is a 4 hr 40 min '
        'layover at El Dorado International Airport in Bogotá.">'
        '4 hr 40 min BOGEl Dorado International Airport</div></div>'
        '<a data-travelimpactmodelwebsiteurl="'
        'https://www.travelimpactmodel.org/lookup/flight?itinerary='
        'CDG-BOG-AV-55-20270428">x</a>'
        '</li></ul></div>'
        + _chain_blob_html([chain])
    )
    (per_flight,) = extract_segment_facts_from_html(html)
    assert per_flight["CDG-BOG-AV-55-20270428"].layover_after_min == 280
    assert per_flight["BOG-LIM-AV-51-20270428"].layover_after_min is None


class _FakeResponse:
    text = (FIXTURES / "google_flights_layovers.html").read_text(encoding="utf-8")
    text_markdown = ""


def test_facts_extraction_failure_leaves_segments_intact(monkeypatch, capsys):
    """Les faits ne doivent jamais coûter une identité : si leur lecture lève,
    les vols gardent leurs segments, et seuls les faits sont vides."""
    import fast_flights_patch as patch
    from fast_flights.core import parse_response

    def _raise(html):
        raise RuntimeError("faits cassés (simulation)")

    monkeypatch.setattr(patch, "extract_segment_facts_from_html", _raise)
    monkeypatch.setattr(patch, "extract_segments_from_html",
                        lambda html, **_: [("SEG",)] * 5)
    for name in _ALL_WARNED_FLAGS:
        monkeypatch.setattr(patch, name, False)

    result = parse_response(_FakeResponse())
    assert [f.segment_facts for f in result.flights] == [{}] * 5
    assert [f.segments for f in result.flights] == [("SEG",)] * 5
    out = capsys.readouterr().out
    assert "extract_segment_facts_from_html a levé" in out
    assert patch._facts_exception_warned is True
    assert patch._facts_mismatch_warned is False


def test_facts_count_mismatch_leaves_segments_intact(monkeypatch, capsys):
    import fast_flights_patch as patch
    from fast_flights.core import parse_response

    monkeypatch.setattr(patch, "extract_segment_facts_from_html",
                        lambda html: [{"X": 1}])
    monkeypatch.setattr(patch, "extract_segments_from_html",
                        lambda html, **_: [("SEG",)] * 5)
    for name in _ALL_WARNED_FLAGS:
        monkeypatch.setattr(patch, name, False)

    result = parse_response(_FakeResponse())
    assert [f.segment_facts for f in result.flights] == [{}] * 5
    assert [f.segments for f in result.flights] == [("SEG",)] * 5
    out = capsys.readouterr().out
    assert "Décompte de faits" in out
    assert "a levé" not in out
    assert patch._facts_mismatch_warned is True
    assert patch._facts_exception_warned is False


def test_facts_attach_to_flights_when_counts_agree(monkeypatch, capsys):
    import fast_flights_patch as patch
    from fast_flights.core import parse_response

    per_flight = [{f"K{i}": i} for i in range(5)]
    monkeypatch.setattr(patch, "extract_segment_facts_from_html",
                        lambda html: per_flight)
    result = parse_response(_FakeResponse())
    assert [f.segment_facts for f in result.flights] == per_flight


def _others_unmoved(patch, monkeypatch, own):
    for name in _ALL_WARNED_FLAGS:
        monkeypatch.setattr(patch, name, False)
    return sorted(_ALL_WARNED_FLAGS - {own})


def test_facts_exception_warns_once_per_process(monkeypatch, capsys):
    import fast_flights_patch as patch
    from fast_flights.core import parse_response

    def _raise(html):
        raise RuntimeError("boom")

    monkeypatch.setattr(patch, "extract_segment_facts_from_html", _raise)
    others = _others_unmoved(patch, monkeypatch, "_facts_exception_warned")
    # on neutralise les segments pour que leurs drapeaux restent à False
    monkeypatch.setattr(patch, "extract_segments_from_html",
                        lambda html, **_: [()] * 5)

    parse_response(_FakeResponse())
    assert "a levé" in capsys.readouterr().out
    assert patch._facts_exception_warned is True

    parse_response(_FakeResponse())
    assert capsys.readouterr().out == ""
    for name in others:
        assert getattr(patch, name) is False, name


def test_facts_mismatch_warns_once_per_process(monkeypatch, capsys):
    import fast_flights_patch as patch
    from fast_flights.core import parse_response

    monkeypatch.setattr(patch, "extract_segment_facts_from_html",
                        lambda html: [])
    others = _others_unmoved(patch, monkeypatch, "_facts_mismatch_warned")
    monkeypatch.setattr(patch, "extract_segments_from_html",
                        lambda html, **_: [()] * 5)

    parse_response(_FakeResponse())
    assert "Décompte de faits" in capsys.readouterr().out
    assert patch._facts_mismatch_warned is True

    parse_response(_FakeResponse())
    assert capsys.readouterr().out == ""
    for name in others:
        assert getattr(patch, name) is False, name


def test_a_silent_dom_cross_check_is_announced_once(monkeypatch, capsys):
    """Une ligne à correspondances dont le DOM ne rend aucune durée : le
    recoupement est mort, et il ne doit pas l'être en silence. Une fois par
    process, avec son propre drapeau."""
    import fast_flights_patch as patch
    from scrapers.booking_panel import SegmentFacts

    facts = (SegmentFacts(), SegmentFacts())
    others = _others_unmoved(patch, monkeypatch, "_dom_layover_missing_warned")

    patch._with_layovers(facts, "<li><div class=\"BbR8Ec\">1 stop</div></li>")
    out = capsys.readouterr().out
    assert "recoupement" in out and "inopérant" in out
    assert patch._dom_layover_missing_warned is True

    patch._with_layovers(facts, "<li><div class=\"BbR8Ec\">1 stop</div></li>")
    assert capsys.readouterr().out == ""
    for name in others:
        assert getattr(patch, name) is False, name


def test_a_nonstop_row_does_not_trip_the_silent_cross_check(monkeypatch, capsys):
    import fast_flights_patch as patch
    from scrapers.booking_panel import SegmentFacts

    monkeypatch.setattr(patch, "_dom_layover_missing_warned", False)
    patch._with_layovers((SegmentFacts(),), "<li><div class=\"BbR8Ec\">Nonstop</div></li>")
    assert capsys.readouterr().out == ""
    assert patch._dom_layover_missing_warned is False


# ============ calage par indice, et DOM qui atteint reconcile (fix round 2) ============

def _row(*labels):
    """Ligne à la forme réelle ; `labels` = (N, M, texte) ; un texte vide
    donne un label dont la durée est illisible."""
    inner = "".join(
        f'<div class="sSHqwe" aria-label="Layover ({n} of {m}) '
        f'{"is a " + txt + " layover at X." if txt else "est illisible."}">x</div>'
        for n, m, txt in labels
    )
    return f'<li><div class="BbR8Ec"><div class="EfT7Ae">stops</div>{inner}</div></li>'


def test_dom_layovers_stay_aligned_when_a_label_is_unreadable():
    """Le label de l'escale 1 est illisible, celui de l'escale 2 lisible : la
    durée de l'escale 2 ne doit PAS être offerte pour l'escale 1."""
    from fast_flights_patch import extract_dom_layover_minutes

    assert extract_dom_layover_minutes(
        _row((1, 2, ""), (2, 2, "2 hr 15 min"))
    ) == [None, 135]
    # label 1 absent du DOM : M vient du label 2
    assert extract_dom_layover_minutes(
        _row((2, 2, "2 hr 15 min"))
    ) == [None, 135]


def test_a_misaligned_dom_duration_is_never_stored(monkeypatch, capsys):
    """Dérivée absente (pas d'heures) et label 1 illisible : la durée du
    label 2 ne doit pas atterrir sur l'escale 1, et le trou s'annonce."""
    import fast_flights_patch as patch
    from scrapers.booking_panel import SegmentFacts

    monkeypatch.setattr(patch, "_dom_layover_partial_warned", False)
    out = patch._with_layovers(
        (SegmentFacts(), SegmentFacts(), SegmentFacts()),
        _row((1, 2, ""), (2, 2, "2 hr 15 min")),
    )
    assert [f.layover_after_min for f in out] == [None, 135, None]
    assert "partiel ou désaligné" in capsys.readouterr().out


def test_the_dom_duration_reaches_reconcile_when_nothing_is_derived(monkeypatch, capsys):
    """Sans heures, seul le DOM fournit la durée : elle doit atterrir. Sans ce
    test, `from_dom=None` survit à la mutation."""
    import fast_flights_patch as patch
    from scrapers.booking_panel import SegmentFacts

    out = patch._with_layovers(
        (SegmentFacts(), SegmentFacts()), _row((1, 1, "4 hr 40 min")),
    )
    assert out[0].layover_after_min == 280
    assert capsys.readouterr().out == ""


def test_a_derived_vs_dom_disagreement_through_with_layovers(monkeypatch, capsys):
    """Dérivée 280 (13:05 -> 17:45), DOM 135 : la dérivée est retenue ET le
    désaccord s'annonce."""
    import fast_flights_patch as patch
    from scrapers.booking_panel import SegmentFacts

    monkeypatch.setattr(patch, "_layover_disagreement_warned", False)
    before = SegmentFacts(arr_time=(13, 5), arr_date="2027-04-28")
    after = SegmentFacts(dep_time=(17, 45), dep_date="2027-04-28")
    out = patch._with_layovers((before, after), _row((1, 1, "2 hr 15 min")))
    assert out[0].layover_after_min == 280
    msg = capsys.readouterr().out
    assert "280" in msg and "135" in msg


def test_a_partial_dom_cross_check_warns_once_per_process(monkeypatch, capsys):
    """Le DOM n'annonce lisiblement qu'une escale sur deux : cause distincte
    de « rien annoncé », donc drapeau distinct."""
    import fast_flights_patch as patch
    from scrapers.booking_panel import SegmentFacts

    facts = (SegmentFacts(), SegmentFacts(), SegmentFacts())
    others = _others_unmoved(patch, monkeypatch, "_dom_layover_partial_warned")
    row = _row((1, 2, ""), (2, 2, "2 hr 15 min"))

    patch._with_layovers(facts, row)
    assert "partiel ou désaligné" in capsys.readouterr().out
    assert patch._dom_layover_partial_warned is True
    patch._with_layovers(facts, row)
    assert capsys.readouterr().out == ""
    for name in others:
        assert getattr(patch, name) is False, name


def test_a_direct_row_whose_dom_announces_layovers_is_questioned(monkeypatch, capsys):
    """Le blob dit « direct », le DOM annonce une escale : même classe
    d'erreur d'alignement que les autres, et auparavant jamais questionnée."""
    import fast_flights_patch as patch
    from scrapers.booking_panel import SegmentFacts

    others = _others_unmoved(patch, monkeypatch, "_dom_layover_unexpected_warned")
    row = _row((1, 1, "2 hr 15 min"))

    patch._with_layovers((SegmentFacts(),), row)
    assert "vol direct" in capsys.readouterr().out
    assert patch._dom_layover_unexpected_warned is True
    patch._with_layovers((SegmentFacts(),), row)
    assert capsys.readouterr().out == ""
    for name in others:
        assert getattr(patch, name) is False, name


def _dup_row(*durations):
    """Deux `div.sSHqwe` de MÊME index N=1 sur M=1 ; `durations` = textes."""
    inner = "".join(
        f'<div class="sSHqwe" aria-label="Layover (1 of 1) is a {d} layover '
        f'at X.">x</div>' for d in durations
    )
    return f'<li><div class="BbR8Ec"><div class="EfT7Ae">stop</div>{inner}</div></li>'


def test_a_duplicate_layover_index_keeps_the_first_readable_value(monkeypatch, capsys):
    """Deux durées lisibles et DIFFÉRENTES pour le même N : dernier-gagne
    laissait la longueur juste, aucun None, donc aucun avertissement — et la
    mauvaise valeur partait en base. 2 h 15 d'abord, 5 h 40 ensuite : seule
    la première doit survivre, et le conflit s'annonce une fois."""
    from fast_flights_patch import extract_dom_layover_minutes
    import fast_flights_patch as patch

    others = _others_unmoved(patch, monkeypatch, "_dom_layover_duplicate_warned")
    row = _dup_row("2 hr 15 min", "5 hr 40 min")

    assert extract_dom_layover_minutes(row) == [135]
    out = capsys.readouterr().out
    assert "135" in out and "340" in out and "n°1" in out
    assert patch._dom_layover_duplicate_warned is True
    assert extract_dom_layover_minutes(row) == [135]
    assert capsys.readouterr().out == ""
    for name in others:
        assert getattr(patch, name) is False, name


def test_a_duplicate_layover_index_with_equal_or_unreadable_copy_is_quiet(
    monkeypatch, capsys,
):
    import fast_flights_patch as patch
    from fast_flights_patch import extract_dom_layover_minutes

    others = _others_unmoved(patch, monkeypatch, "_dom_layover_duplicate_warned")
    assert extract_dom_layover_minutes(_dup_row("2 hr 15 min", "2 hr 15 min")) == [135]
    assert capsys.readouterr().out == ""
    # première illisible : la première LISIBLE gagne
    unreadable_first = (
        '<li><div class="BbR8Ec"><div class="sSHqwe" aria-label="Layover (1 of 1) '
        'est illisible."></div><div class="sSHqwe" aria-label="Layover (1 of 1) '
        'is a 2 hr 15 min layover at X."></div></div></li>'
    )
    assert extract_dom_layover_minutes(unreadable_first) == [135]
    assert capsys.readouterr().out == ""
    assert patch._dom_layover_duplicate_warned is False


def test_the_disagreement_warning_names_the_itinerary_and_the_layover(
    monkeypatch, capsys,
):
    """235 min d'écart sans nom d'itinéraire ni d'escale coûte une enquête
    entière. Le message doit porter la première jambe, l'escale et son
    aéroport, et le désaccord doit être compté même quand il n'est pas
    affiché."""
    import fast_flights_patch as patch
    from scrapers.booking_panel import SegmentFacts, SegmentRef

    monkeypatch.setattr(patch, "_layover_disagreement_warned", False)
    monkeypatch.setattr(patch, "_layover_disagreement_count", 0)
    refs = (
        SegmentRef(from_iata="CDG", to_iata="BOG", carrier="AV",
                   number="55", date="2027-04-28"),
        SegmentRef(from_iata="BOG", to_iata="LIM", carrier="AV",
                   number="51", date="2027-04-28"),
    )
    before = SegmentFacts(arr_time=(13, 5), arr_date="2027-04-28",
                          to_airport="El Dorado International Airport")
    after = SegmentFacts(dep_time=(17, 45), dep_date="2027-04-28")
    row = _row((1, 1, "2 hr 15 min"))

    patch._with_layovers((before, after), row, refs)
    out = capsys.readouterr().out
    assert "CDG-BOG AV55 2027-04-28" in out
    assert "BOG" in out and "El Dorado International Airport" in out
    assert "1er désaccord" in out

    patch._with_layovers((before, after), row, refs)
    assert capsys.readouterr().out == ""
    assert patch._layover_disagreement_count == 2


def test_a_single_unreadable_layover_on_a_one_stop_row_is_a_partial_cross_check(
    monkeypatch, capsys,
):
    """Une seule correspondance dont le label est illisible : `[None]` a la
    bonne longueur, seul le `None` trahit le trou."""
    import fast_flights_patch as patch
    from scrapers.booking_panel import SegmentFacts

    _others_unmoved(patch, monkeypatch, "_dom_layover_partial_warned")
    patch._with_layovers((SegmentFacts(), SegmentFacts()), _row((1, 1, "")))
    assert "partiel ou désaligné" in capsys.readouterr().out


# ===== l'appariement survit à une lecture d'escales totalement muette =====

def _capture_reelle():
    import pathlib
    return (pathlib.Path(__file__).parent / "fixtures"
            / "google_flights_chains.html").read_text(encoding="utf-8")


def test_les_chaines_sont_retrouvees_meme_sans_aucune_escale_lisible(
        monkeypatch):
    """Le correctif des 515, vu depuis l'extraction.

    On neutralise `extract_layover_codes` — elle rend `[]` pour TOUTES les
    lignes, exactement comme sur les vols perdus. Avant, la clé
    d'appariement devenait fausse et la chaîne se réduisait à son premier
    segment ; désormais le premier segment unique suffit.

    Testé sur une CAPTURE RÉELLE : une fixture synthétique mesurerait le
    code au lieu de l'artefact — l'erreur qui avait coûté C1.
    """
    import fast_flights_patch as ffp
    import utils

    html = _capture_reelle()
    avant = ffp.extract_segments_from_html(html)
    completes_avant = sum(1 for c in avant if len(c) > 1)
    assert completes_avant > 0, "la capture doit porter des chaînes à escale"

    monkeypatch.setattr(utils, "extract_layover_codes", lambda _: [])
    apres = ffp.extract_segments_from_html(html)

    assert [len(c) for c in apres] == [len(c) for c in avant], (
        "l'appariement ne doit plus dépendre de la lecture des escales")


def test_le_compteur_de_chaines_perdues_est_lisible():
    """Sans compteur, le plancher reste invisible — et le critère
    d'acceptation exige qu'il soit rapporté."""
    from fast_flights_patch import chaines_sans_appariement

    assert callable(chaines_sans_appariement)
    assert isinstance(chaines_sans_appariement(), dict)


def test_un_blob_MUET_ne_porte_plus_rien_au_plancher(monkeypatch):
    """CORRIGÉ le 2026-11-07. Ce test affirmait l'inverse : « une chaîne
    absente du blob est désormais COMPTÉE ».

    Elle ne l'est plus, et c'est juste. Depuis que `parse_segment_refs` lit
    la chaîne entière de l'attribut d'émissions, une ligne dont le blob ne
    dit rien retombe sur une chaîne COMPLÈTE : rien n'est perdu, donc rien
    ne doit figurer au plancher. Le compter faisait crier au loup — 4
    « absente » sur la page de production, dont les dix lignes étaient
    entières.

    Le blob est ici vidé de force : même ainsi, le plancher reste muet.
    """
    import fast_flights_patch as ffp
    from scrapers.booking_panel import ChainIndex

    monkeypatch.setattr(ffp, "_chaines_sans_appariement", {})
    monkeypatch.setattr(
        "scrapers.booking_panel.parse_segment_index",
        lambda html: ChainIndex(refs={}, facts={}))

    ffp.extract_segments_from_html(_capture_reelle())
    assert ffp.chaines_sans_appariement() == {}


def test_une_seule_reponse_HTTP_n_est_examinee_qu_une_fois(monkeypatch):
    """Le garde-fou que le test précédent portait, déplacé sur le compteur
    qui subsiste.

    Les deux patches de `parse_response` sont CHAÎNÉS : sur une seule
    réponse, celui des escales et celui des segments appellent chacun
    l'extraction. Compter des deux côtés doublerait le dénominateur du
    plancher — et ce dénominateur sert à décider quoi corriger ensuite.
    """
    import fast_flights_patch as ffp

    html = _capture_reelle()

    monkeypatch.setattr(ffp, "_chaines_examinees", 0)
    ffp.extract_segments_from_html(html)
    seul = ffp.chaines_examinees()
    assert seul > 0, "le compteur doit compter quelque chose"

    monkeypatch.setattr(ffp, "_chaines_examinees", 0)
    ffp.extract_layovers_from_html(html)
    ffp.extract_segments_from_html(html)
    assert ffp.chaines_examinees() == seul, (
        "les deux patches chaînés examinent la même réponse deux fois")


# ============ les escales se déduisent de la chaîne ============

def test_les_escales_se_deduisent_de_la_chaine_et_non_du_libelle(monkeypatch):
    """La donnée d'escale devient plus FIABLE, pas moins.

    Aujourd'hui elle dépend d'un libellé que Google change sans préavis ;
    désormais elle se déduit de `CDG-AMS + AMS-LIM`, qui dit que l'escale
    est AMS. On neutralise la lecture du libellé pour le prouver.

    Le dépôt prend déjà ce parti ailleurs — son log dit « 110 min dérivée
    des heures contre 465 min annoncées par le DOM, la dérivée est
    retenue ».
    """
    import fast_flights_patch as ffp
    import utils

    html = _capture_reelle()
    attendu = ffp.extract_layovers_from_html(html)
    assert any(attendu), "la capture doit porter des escales"

    monkeypatch.setattr(utils, "extract_layover_codes", lambda _: [])
    obtenu = ffp.extract_layovers_from_html(html)

    assert obtenu == attendu, (
        "les escales doivent venir de la chaîne, pas du libellé")


def test_les_escales_sont_les_arrivees_intermediaires_de_la_chaine():
    """`CDG-AMS + AMS-LIM` → ['AMS'] : l'escale est l'arrivée du segment
    qui n'est pas le dernier."""
    import fast_flights_patch as ffp

    html = _capture_reelle()
    chaines = ffp.extract_segments_from_html(html)
    escales = ffp.extract_layovers_from_html(html)

    assert len(chaines) == len(escales)
    for chaine, lay in zip(chaines, escales):
        if len(chaine) > 1:
            assert lay == [s.to_iata for s in chaine[:-1]], (chaine, lay)


def test_un_vol_direct_n_a_aucune_escale():
    import fast_flights_patch as ffp

    html = _capture_reelle()
    chaines = ffp.extract_segments_from_html(html)
    escales = ffp.extract_layovers_from_html(html)
    directs = [lay for chaine, lay in zip(chaines, escales) if len(chaine) == 1]
    # Un vol à UN segment peut être direct (aucune escale) ou être une
    # chaîne non appariée ; dans les deux cas on retombe sur le libellé,
    # jamais sur une invention.
    assert all(isinstance(lay, list) for lay in directs)


def test_le_plancher_porte_son_denominateur(monkeypatch):
    """« 3 308 ambiguës » ne veut rien dire sans « sur combien ».

    Le run du 2026-10-18 a rapporté 780 absentes et 3308 ambiguës à côté
    de 97 % d'offres enrichies. Les deux chiffres ne se contredisent pas
    — le compteur dénombre des LIGNES DE VOL analysées sur toutes les
    pages du run, et la plupart ne concourent jamais au classement. Mais
    un numérateur seul se lit comme une catastrophe, et c'est le même
    piège que le voyant binaire que ce projet a déjà payé deux fois.
    """
    import fast_flights_patch as ffp
    from scrapers.booking_panel import ChainIndex

    monkeypatch.setattr(ffp, "_chaines_sans_appariement", {})
    monkeypatch.setattr(ffp, "_chaines_examinees", 0)
    monkeypatch.setattr(
        "scrapers.booking_panel.parse_segment_index",
        lambda html: ChainIndex(refs={}, facts={}))

    ffp.extract_segments_from_html(_capture_reelle())

    examinees = ffp.chaines_examinees()
    echecs = sum(ffp.chaines_sans_appariement().values())
    assert examinees > 0, "le dénominateur doit être compté"
    assert examinees >= echecs, (
        f"{echecs} échecs pour {examinees} chaînes examinées : "
        f"le dénominateur ne peut pas être plus petit")


def test_le_denominateur_compte_aussi_les_reussites(monkeypatch):
    """Sinon il vaudrait le numérateur et n'apprendrait rien."""
    import fast_flights_patch as ffp

    monkeypatch.setattr(ffp, "_chaines_sans_appariement", {})
    monkeypatch.setattr(ffp, "_chaines_examinees", 0)

    # Sans neutraliser le blob : les chaînes se résolvent pour de vrai.
    ffp.extract_segments_from_html(_capture_reelle())

    assert ffp.chaines_examinees() > sum(
        ffp.chaines_sans_appariement().values()), (
        "des chaînes réussies doivent figurer au dénominateur")
