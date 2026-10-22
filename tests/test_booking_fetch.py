"""Récupération du panneau, transport injecté — aucun réseau."""
from pathlib import Path

import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from scrapers.booking_panel import (
    BaggageAllowance, BookingOption, ItineraryRow, PanelResult, SegmentRef,
    TfsLeg, _await_panel, _enrich_timeout_diagnostic, booking_url,
    diagnose_timeout,
    fetch_panel_async, is_pinnable, parse_itinerary_rows,
    resolve_return_segments_async, search_url,
)

FIXTURES = Path(__file__).parent / "fixtures"
D1, D2 = "2027-04-28", "2027-05-21"

OUT_SEG = SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                     number="301", date=D1)
RET_SEG = SegmentRef(from_iata="LIM", to_iata="MAD", carrier="PU",
                     number="302", date=D2)
OUT_LEG = TfsLeg(date=D1, from_iata="MAD", to_iata="LIM", segments=(OUT_SEG,))
RET_LEG_BARE = TfsLeg(date=D2, from_iata="LIM", to_iata="MAD")


def _fixture(name, *, appauvri=False):
    """Une capture du dépôt, gabarit RICHE par défaut.

    Les captures de panneau du dépôt portent `div.UUyzUc`, le marqueur du
    gabarit appauvri. Depuis que `fetch_panel_async` rejoue sur ce
    marqueur, les servir telles quelles ferait trois tentatives par
    lecture et fausserait tout comptage de fetchs. Ces tests mesurent le
    parsing et le point d'appel, pas la reprise — qui a ses propres tests
    dans `test_panneau_reprise.py`. `appauvri=True` rend la capture
    intacte pour qui veut justement ce cas.
    """
    brut = (FIXTURES / name).read_text(encoding="utf-8")
    return brut if appauvri else brut.replace("UUyzUc", "AnvSgb")


def _fetcher(*pages):
    """Rend chaque page à tour de rôle, et enregistre les URL demandées.

    Une fois les pages épuisées, rend la DERNIÈRE indéfiniment. C'est ce
    que fait le réseau : redemander la même URL rend la même page. Lever
    un `IndexError` ferait passer une reprise légitime pour une panne —
    et le message n'aurait aucun rapport avec la cause.
    """
    calls = []

    async def fetch(url, ready):
        calls.append((url, ready))
        return pages[min(len(calls) - 1, len(pages) - 1)]

    fetch.calls = calls
    return fetch


# ─── is_pinnable ───

def test_is_pinnable_accepts_a_nonstop_leg():
    assert is_pinnable(OUT_LEG) is True


def test_is_pinnable_rejects_a_leg_without_segments():
    assert is_pinnable(RET_LEG_BARE) is False


def test_is_pinnable_rejects_a_leg_whose_segments_stop_short():
    """Google n'expose que le 1er segment d'un tronçon à escale : épingler
    CDG→AMS au lieu de CDG→LIM donnerait le prix d'un AUTRE voyage."""
    partial = TfsLeg(
        date=D1, from_iata="CDG", to_iata="LIM",
        segments=(SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                             number="1340", date=D1),),
    )
    assert is_pinnable(partial) is False


def test_is_pinnable_rejects_segments_with_a_gap_between_them():
    """CDG-MAD puis BCN-LIM : les extrémités collent au tronçon CDG→LIM, mais
    on dépose à MAD et on repart de BCN. Les extrémités seules l'acceptaient,
    et `build_tfs` aurait demandé à Google le prix d'un voyage à trou."""
    gap = TfsLeg(
        date=D1, from_iata="CDG", to_iata="LIM",
        segments=(
            SegmentRef(from_iata="CDG", to_iata="MAD", carrier="AF",
                       number="1000", date=D1),
            SegmentRef(from_iata="BCN", to_iata="LIM", carrier="IB",
                       number="125", date=D1),
        ),
    )
    assert is_pinnable(gap) is False
    joined = TfsLeg(
        date=D1, from_iata="CDG", to_iata="LIM",
        segments=(gap.segments[0], SegmentRef(
            from_iata="MAD", to_iata="LIM", carrier="IB", number="125",
            date=D1)),
    )
    assert is_pinnable(joined) is True


# ─── URL ───

def test_booking_url_carries_the_tfs_and_the_pinned_locale():
    url = booking_url("ABC", locale="en-US")
    assert url.startswith("https://www.google.com/travel/flights/booking?")
    assert "tfs=ABC" in url
    assert "hl=en-US" in url
    assert "curr=EUR" in url


def test_search_and_booking_urls_target_different_endpoints():
    assert "/search?" in search_url("ABC", locale="en-US")
    assert "/booking?" in booking_url("ABC", locale="en-US")


# ─── parse_itinerary_rows ───

def test_parse_itinerary_rows_reads_prices_and_segments():
    rows = parse_itinerary_rows(_fixture("google_flights_segments.html"))
    assert [r.price for r in rows] == [704.0, 706.0, 789.0]
    assert rows[2].segments == (
        SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                   number="500", date="2026-11-20"),
    )


def test_parse_itinerary_rows_is_empty_without_rows():
    assert parse_itinerary_rows("<div>rien</div>") == ()


# ─── resolve_return_segments_async ───

async def test_resolve_return_segments_reads_the_pinned_return():
    fetch = _fetcher(_fixture("booking_return_options.html"))
    segments = await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US", fetch=fetch
    )
    assert segments == (RET_SEG,)


async def test_resolve_return_segments_queries_the_search_endpoint():
    """L'étape d'épinglage interroge /search, pas /booking : un tfs à tronçon
    nu sur /booking rend une page vide."""
    fetch = _fetcher(_fixture("booking_return_options.html"))
    await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US", fetch=fetch
    )
    (url, _ready), = fetch.calls
    assert "/search?" in url


async def test_resolve_return_segments_picks_the_cheapest_row():
    """Quand plusieurs retours existent, on retient le moins cher.

    Le moins cher est volontairement au MILIEU : prendre la ligne 0
    renverrait 900 et le test échouerait.
    """
    html = """
    <div jsname="IWWDBc"><ul class="Rk10dc">
      <li class="pIav2d"><div class="YMlIz FpEdX">€900</div>
        <div data-travelimpactmodelwebsiteurl="x?itinerary=LIM-MAD-PU-900-20270521"></div></li>
      <li class="pIav2d"><div class="YMlIz FpEdX">€400</div>
        <div data-travelimpactmodelwebsiteurl="x?itinerary=LIM-MAD-PU-400-20270521"></div></li>
      <li class="pIav2d"><div class="YMlIz FpEdX">€700</div>
        <div data-travelimpactmodelwebsiteurl="x?itinerary=LIM-MAD-PU-700-20270521"></div></li>
    </ul></div>
    """
    segments = await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US", fetch=_fetcher(html)
    )
    assert segments[0].number == "400"


def _reset_return_flag(monkeypatch):
    """Remet le drapeau de retour ET les cinq du blob ds:1, pour qu'un test
    puisse affirmer qu'aucun n'a bougé — « les drapeaux ne se consomment
    jamais entre eux » est une contrainte du projet, pas une intention."""
    import scrapers.booking_panel as bp

    for nom in ("_return_rows_dropped_warned", "_panel_reloaded_warned",
                "_profil_non_configure_warned", "_profil_introuvable_warned",
                "_panel_self_transfer_warned", "_session_inoperante_warned",
                "_chain_blob_warned", "_chain_dropped_warned",
                "_chain_collision_warned", "_chain_operating_warned",
                "_chain_facts_warned"):
        monkeypatch.setattr(bp, nom, False)


def _ligne(numero, prix_html):
    return (
        f'<li class="pIav2d"><div class="YMlIz FpEdX">{prix_html}</div>'
        f'<div data-travelimpactmodelwebsiteurl='
        f'"x?itinerary=LIM-MAD-PU-{numero}-20270521"></div></li>'
    )


async def test_an_unreadable_price_makes_us_pin_a_dearer_return_and_we_say_so(
    monkeypatch, capsys,
):
    """Le défaut, et sa conséquence, épinglés ensemble.

    Le retour le moins cher porte « 400 € » — chiffres AVANT le symbole, le
    format fr-FR, que le motif calé sur l'en-US ne reconnaît pas. Il est donc
    écarté, et on retient 700 en croyant retenir le moins cher.

    Ce n'est pas une perte d'affichage : le prix que Google montre sur la
    ligne aller est le meilleur total TOUS RETOURS CONFONDUS. Épingler un
    retour plus cher fait donc remonter le panneau au-dessus du prix affiché,
    et c'est ce qu'on observait sans pouvoir le nommer.

    On ne répare pas la lecture du prix ici — on rend la perte VISIBLE.
    """
    _reset_return_flag(monkeypatch)
    html = (
        '<div jsname="IWWDBc"><ul class="Rk10dc">'
        + _ligne("400", "400 €")      # le moins cher, illisible
        + _ligne("700", "&#8364;700")
        + _ligne("900", "&#8364;900")
        + "</ul></div>"
    )
    segments = await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US", fetch=_fetcher(html)
    )
    assert segments[0].number == "700"          # et non "400"
    out = capsys.readouterr().out
    assert "return-rows-dropped:2/3" in out
    assert "1 sans prix lisible" in out
    assert "LIM→MAD" in out and "2027-05-21" in out


async def test_a_return_row_without_segments_is_counted(monkeypatch, capsys):
    """Le premier des deux filtres. Une ligne dont l'attribut
    d'émissions est absent n'a pas de segments lisibles : elle disparaît du
    choix sans que rien ne le dise."""
    _reset_return_flag(monkeypatch)
    html = (
        '<div jsname="IWWDBc"><ul class="Rk10dc">'
        '<li class="pIav2d"><div class="YMlIz FpEdX">&#8364;300</div></li>'
        + _ligne("700", "&#8364;700")
        + _ligne("900", "&#8364;900")
        + "</ul></div>"
    )
    segments = await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US", fetch=_fetcher(html)
    )
    assert segments[0].number == "700"
    out = capsys.readouterr().out
    assert "return-rows-dropped:2/3" in out
    assert "1 ligne(s) sans segments lisibles" in out


async def test_a_clean_return_list_says_nothing(monkeypatch, capsys):
    """Aucune ligne écartée : silence. Un avertissement qui sortirait
    à chaque run n'apprendrait plus rien à personne."""
    _reset_return_flag(monkeypatch)
    html = ('<div jsname="IWWDBc"><ul class="Rk10dc">'
            + _ligne("400", "&#8364;400") + _ligne("700", "&#8364;700")
            + "</ul></div>")
    segments = await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US", fetch=_fetcher(html)
    )
    assert segments[0].number == "400"
    assert capsys.readouterr().out == ""


async def test_return_rows_dropped_warns_once_and_spares_its_siblings(
    monkeypatch, capsys,
):
    """Deux appels, un seul message — et aucun des cinq drapeaux du
    blob ds:1 n'a bougé. Un test qui n'appellerait qu'une fois passerait
    contre une implémentation qui avertit à chaque appel."""
    import scrapers.booking_panel as bp

    _reset_return_flag(monkeypatch)
    html = ('<div jsname="IWWDBc"><ul class="Rk10dc">'
            + _ligne("400", "400 €") + _ligne("700", "&#8364;700")
            + _ligne("900", "&#8364;900") + "</ul></div>")
    await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US", fetch=_fetcher(html)
    )
    assert "return-rows-dropped" in capsys.readouterr().out

    await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US", fetch=_fetcher(html)
    )
    assert capsys.readouterr().out == ""

    assert bp._return_rows_dropped_warned is True
    for nom in ("_chain_blob_warned", "_chain_dropped_warned",
                "_chain_collision_warned", "_chain_operating_warned",
                "_chain_facts_warned"):
        assert getattr(bp, nom) is False, nom


async def test_resolve_return_segments_returns_none_when_no_row():
    segments = await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US", fetch=_fetcher("<div></div>")
    )
    assert segments is None


async def test_resolve_return_segments_accepts_a_single_row_without_a_readable_price():
    """Un seul candidat : aucun choix à faire, le prix est sans objet.

    C'est le cas de la fixture fr-FR, dont « 681 € » ne correspond pas au
    format en-US que le parseur attend.
    """
    segments = await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US",
        fetch=_fetcher(_fixture("booking_return_options.html")),
    )
    assert segments == (RET_SEG,)


async def test_resolve_return_segments_refuses_to_choose_without_any_price():
    """Plusieurs candidats, aucun prix lisible : on échoue au lieu de prendre
    la première ligne en la présentant comme la moins chère.

    C'est la garantie que le sentinelle `inf` avait fait disparaître.
    """
    html = """
    <div jsname="IWWDBc"><ul class="Rk10dc">
      <li class="pIav2d"><div class="YMlIz FpEdX">900 €</div>
        <div data-travelimpactmodelwebsiteurl="x?itinerary=LIM-MAD-PU-900-20270521"></div></li>
      <li class="pIav2d"><div class="YMlIz FpEdX">400 €</div>
        <div data-travelimpactmodelwebsiteurl="x?itinerary=LIM-MAD-PU-400-20270521"></div></li>
    </ul></div>
    """
    assert await resolve_return_segments_async(
        [OUT_LEG, RET_LEG_BARE], locale="en-US", fetch=_fetcher(html)
    ) is None


# ─── fetch_panel_async ───

async def test_fetch_panel_reads_vendors_and_baggage():
    result = await fetch_panel_async(
        [OUT_LEG, TfsLeg(date=D2, from_iata="LIM", to_iata="MAD", segments=(RET_SEG,))],
        trip="round-trip", locale="en-US",
        fetch=_fetcher(_fixture("booking_panel_vendors.html")),
    )
    assert result.stage == "ok"
    assert result.panel.options[1] == BookingOption(
        vendor="lastminute.com", price=571.0, is_airline=False
    )
    assert result.panel.baggage == BaggageAllowance(
        carry_on=1, checked=1, raw=result.panel.baggage.raw
    )


async def test_fetch_panel_names_the_stage_when_no_vendor_is_rendered():
    """Un None muet rendrait l'échec indiagnosticable."""
    result = await fetch_panel_async(
        [OUT_LEG], trip="one-way", locale="en-US", fetch=_fetcher("<div></div>")
    )
    assert result.panel is None
    assert result.stage == "panel:no-vendors"


async def test_fetch_panel_names_the_exception_type():
    async def exploding(url, ready):
        raise TimeoutError("panneau jamais peuplé")

    result = await fetch_panel_async(
        [OUT_LEG], trip="one-way", locale="en-US", fetch=exploding
    )
    assert result.panel is None
    assert result.stage == "panel:exception:TimeoutError: panneau jamais peuplé"


async def test_fetch_panel_distinguishes_its_two_failure_modes():
    """« aucun vendeur » et « exception » sont des causes distinctes : les
    confondre masquerait un changement de DOM derrière un problème réseau."""
    empty = await fetch_panel_async(
        [OUT_LEG], trip="one-way", locale="en-US", fetch=_fetcher("<div></div>")
    )

    async def exploding(url, ready):
        raise TimeoutError("boom")

    crashed = await fetch_panel_async(
        [OUT_LEG], trip="one-way", locale="en-US", fetch=exploding
    )
    assert empty.stage != crashed.stage


async def test_fetch_panel_queries_the_booking_endpoint():
    fetch = _fetcher(_fixture("booking_panel_vendors.html"))
    await fetch_panel_async([OUT_LEG], trip="one-way", locale="en-US", fetch=fetch)
    (url, ready), = fetch.calls
    assert "/booking?" in url
    assert "gN1nAc" in ready


# ─── C2 : une ligne vendeur perdue en silence doit être nommée ───

def _panel_rows(*rows: str, appauvri: bool = False) -> str:
    """Un panneau bâti à partir de lignes, gabarit RICHE par défaut.

    `div.UUyzUc` est le marqueur du gabarit appauvri, sur lequel
    `fetch_panel_async` rejoue désormais. Ces tests mesurent le PARSING
    des lignes, pas la reprise : les bâtir en appauvri ferait trois
    tentatives et collerait une étiquette de reprise à des assertions qui
    portent sur autre chose.
    """
    enveloppe = "UUyzUc" if appauvri else "AnvSgb"
    return f'<div class="{enveloppe}">{"".join(rows)}</div>'


_GOOD_ROW = '<div class="gN1nAc"><div class="AovMJd">Book with {vendor}</div><div>€{price}</div></div>'


async def test_fetch_panel_names_a_row_dropped_for_a_missing_label():
    """4 lignes, une sans `div.AovMJd` : `parse_booking_options` n'en lit que
    3 en silence — `panel:no-vendors` ne peut pas se déclencher puisque 3
    options existent encore. La perte doit être nommée quand même."""
    html = _panel_rows(
        _GOOD_ROW.format(vendor="Plus UltraAirline", price="676"),
        _GOOD_ROW.format(vendor="lastminute.com", price="571"),
        _GOOD_ROW.format(vendor="Logitravel", price="601"),
        '<div class="gN1nAc"><div class="PasUnLibelle">Book on Gotogate</div>'
        '<div>€621</div></div>',
    )
    result = await fetch_panel_async(
        [OUT_LEG], trip="one-way", locale="en-US", fetch=_fetcher(html)
    )
    assert result.panel is not None              # exploitable avec ce qui a été lu
    assert len(result.panel.options) == 3
    assert result.stage == "panel:rows-dropped:3/4"


async def test_fetch_panel_names_a_row_dropped_for_a_missing_price():
    """Même chose, mais le prix est introuvable sur la 4e ligne plutôt que
    le libellé — l'autre cause silencieuse de `continue` dans
    `parse_booking_options`."""
    html = _panel_rows(
        _GOOD_ROW.format(vendor="Plus UltraAirline", price="676"),
        _GOOD_ROW.format(vendor="lastminute.com", price="571"),
        _GOOD_ROW.format(vendor="Logitravel", price="601"),
        '<div class="gN1nAc"><div class="AovMJd">Book with Gotogate</div>'
        '<div>prix masqué</div></div>',
    )
    result = await fetch_panel_async(
        [OUT_LEG], trip="one-way", locale="en-US", fetch=_fetcher(html)
    )
    assert result.panel is not None
    assert len(result.panel.options) == 3
    assert result.stage == "panel:rows-dropped:3/4"


# ─── I4 : le recompte doit regarder le MÊME sous-arbre que parse_booking_options ───

async def test_fetch_panel_reads_every_vendor_block_not_just_the_first():
    """Deux blocs de vendeurs frères, 2 lignes puis 3 : les CINQ sont lues.

    Le panneau réel en porte deux (5 + 8 lignes, mesuré le 2026-10-10), et
    le second contient des OTAs aux prix voisins du meilleur mais à la
    réputation différente. Ne lire que le premier privait l'utilisateur
    d'un arbitrage qui lui appartient.

    I4 tient toujours, et c'est ce que vérifie `stage == "ok"` : le
    recompte regarde le MÊME sous-arbre que le parseur. L'invariant porte
    sur la cohérence des deux portées, pas sur leur étendue — si seule
    l'une des deux s'élargissait, on lirait `panel:rows-dropped:2/5` et le
    message nommerait une perte qui n'a pas eu lieu.
    """
    html = (
        _panel_rows(
            _GOOD_ROW.format(vendor="Plus UltraAirline", price="676"),
            _GOOD_ROW.format(vendor="lastminute.com", price="571"),
        )
        + _panel_rows(
            _GOOD_ROW.format(vendor="Logitravel", price="601"),
            _GOOD_ROW.format(vendor="Gotogate", price="621"),
            _GOOD_ROW.format(vendor="Kiwi.com", price="500"),
        )
    )
    result = await fetch_panel_async(
        [OUT_LEG], trip="one-way", locale="en-US", fetch=_fetcher(html)
    )
    assert result.panel is not None
    assert [o.vendor for o in result.panel.options] == [
        "Plus Ultra", "lastminute.com", "Logitravel", "Gotogate", "Kiwi.com",
    ]
    assert result.stage == "ok"


async def test_fetch_panel_reads_rows_under_an_unknown_wrapper_class():
    """Les lignes sous un parent INCONNU doivent être lues quand même.

    Google sert la même classe de ligne (`div.gN1nAc`) sous des parents
    différents selon le gabarit : `div.UUyzUc` sur celui qu'on reçoit,
    `.AnvSgb` et `.VUq8W` sur celui à 13 vendeurs observé dans un Firefox
    système — où `document.querySelector("div.UUyzUc")` rend `null`.

    Avant ce correctif, ce gabarit faisait expirer l'attente (`PANEL_READY`
    exigeait l'ancêtre) PUIS rendait 0 option sur une page qui portait
    pourtant treize lignes : une panne totale et muette, qu'on aurait
    cherchée du côté du réseau. Aucun nom de parent ne doit être exigé.
    """
    html = (
        '<div class="AnvSgb">'
        + _GOOD_ROW.format(vendor="Plus UltraAirline", price="676")
        + _GOOD_ROW.format(vendor="eDreams", price="471")
        + '</div><div class="VUq8W">'
        + _GOOD_ROW.format(vendor="Opodo", price="584")
        + "</div>"
    )
    result = await fetch_panel_async(
        [OUT_LEG], trip="one-way", locale="en-US", fetch=_fetcher(html)
    )
    assert result.panel is not None
    assert [o.vendor for o in result.panel.options] == [
        "Plus Ultra", "eDreams", "Opodo",
    ]
    # Le minimum est bien l'OTA, pas la compagnie en tête de liste.
    assert min(o.price for o in result.panel.options) == 471.0
    assert result.stage == "ok"


def test_panel_ready_requires_no_ancestor():
    """`PANEL_READY` sert d'attente de disponibilité AVANT tout parsing.

    S'il nomme un parent, un gabarit qui n'a pas ce parent fait expirer
    l'attente sur une page complète, et l'échec se présente comme un
    `panel:exception:TimeoutError` — c'est-à-dire comme une panne réseau.
    """
    import scrapers.booking_panel as bp

    assert bp.PANEL_READY == "div.gN1nAc"
    assert "UUyzUc" not in bp.PANEL_READY


# ─── I5b : distinguer trois causes derrière panel:exception:TimeoutError ───

def test_diagnose_timeout_reports_the_page_title():
    html = "<html><head><title>Avant de continuer vers Google Recherche</title></head></html>"
    assert "Avant de continuer vers Google Recherche" in diagnose_timeout(html)


def test_diagnose_timeout_detects_a_fallback_to_the_results_page():
    """`li.pIav2d` sur une page censée être /booking signe un `tfs` mal
    compris retombé sur /search, pas un throttling ni un rendu lent."""
    html = '<title>Google Flights</title><ul><li class="pIav2d"></li></ul>'
    assert "résultats=True" in diagnose_timeout(html)


def test_diagnose_timeout_is_silent_about_results_when_absent():
    html = "<title>Google Flights</title><div>panneau vide</div>"
    assert "résultats=False" in diagnose_timeout(html)


def test_diagnose_timeout_detects_the_consent_wall():
    html = (
        '<title>Before you continue</title>'
        '<form action="https://consent.google.com/ml"></form>'
    )
    assert "consentement=True" in diagnose_timeout(html)


def test_diagnose_timeout_is_silent_about_consent_when_absent():
    assert "consentement=False" in diagnose_timeout("<title>Google Flights</title>")


# ─── I5 : l'enrichissement du diagnostic ne doit jamais perdre l'original ───

async def test_enrich_timeout_diagnostic_appends_the_diagnosis_on_success():
    error = TimeoutError("panneau jamais peuplé")

    async def content():
        return "<title>Google Flights</title>"

    await _enrich_timeout_diagnostic(error, content)

    assert "panneau jamais peuplé" in str(error)
    assert "résultats=False" in str(error)


async def test_enrich_timeout_diagnostic_leaves_the_error_intact_when_content_fails():
    """Avant I5, un `page.content()` qui échoue (page/contexte déjà fermés
    au moment du timeout) laissait son échec se propager à la place du
    `TimeoutError` qu'on voulait enrichir : le tag `panel:exception:` du
    bloc appelant aurait alors changé de type — le diagnostic aurait
    DÉGRADÉ, pas amélioré, la panne.

    Mutation visée : retirer le `try/except` autour de `await content()` —
    le `RuntimeError` s'échapperait alors de `_enrich_timeout_diagnostic` et
    ce test le capturerait comme un échec au lieu de laisser `error` intact.
    """
    error = TimeoutError("panneau jamais peuplé")
    original_args = error.args

    async def exploding_content():
        raise RuntimeError("page already closed")

    await _enrich_timeout_diagnostic(error, exploding_content)

    assert error.args == original_args
    assert str(error) == "panneau jamais peuplé"


class _Attente:
    """Un faux « attendre » : échoue les `echecs` premières fois.

    Il enregistre les budgets reçus, parce qu'une politique qui réessaie avec
    le bon nombre d'essais mais le mauvais budget passerait un test qui ne
    compte que les appels.
    """

    def __init__(self, echecs):
        self.echecs, self.appels, self.budgets = echecs, 0, []

    async def __call__(self, ms):
        self.appels += 1
        self.budgets.append(ms)
        if self.appels <= self.echecs:
            raise PlaywrightTimeoutError("panneau absent")


class _Recharge:
    def __init__(self):
        self.appels = 0

    async def __call__(self):
        self.appels += 1


async def test_a_panel_that_is_there_is_read_without_reloading(
    monkeypatch, capsys,
):
    """Le cas majoritaire — 11 fois sur 16 — ne doit rien coûter de plus.

    Et le budget passé est vérifié : c'est la seule façon de prouver que la
    constante MESURÉE est celle qu'on emploie, et non une valeur en dur
    oubliée à côté.
    """
    import scrapers.booking_panel as bp

    _reset_return_flag(monkeypatch)
    attente, recharge = _Attente(0), _Recharge()
    await _await_panel(wait=attente, reload_page=recharge)
    assert attente.appels == 1
    assert recharge.appels == 0
    assert attente.budgets == [bp.PANEL_WAIT_MS] == [12000]
    assert capsys.readouterr().out == ""


async def test_a_response_without_panel_is_recovered_by_one_reload(
    monkeypatch, capsys,
):
    """Le défaut mesuré : 31 % des réponses arrivent sans le panneau.

    Ce n'est pas de la lenteur — deux passes laissées à 40 s n'ont rien rendu
    — mais une autre réponse. Un rechargement la répare en ~4 s, là où
    l'ancien code détruisait le navigateur entier.
    """
    import scrapers.booking_panel as bp

    _reset_return_flag(monkeypatch)
    attente, recharge = _Attente(1), _Recharge()
    await _await_panel(wait=attente, reload_page=recharge)
    assert recharge.appels == 1
    assert attente.appels == 2
    assert attente.budgets == [bp.PANEL_WAIT_MS, bp.PANEL_WAIT_MS]
    assert "panel:reloaded" in capsys.readouterr().out


async def test_a_second_timeout_propagates_unchanged_for_the_caller(
    monkeypatch, capsys,
):
    """Contrat du module : `type(e).__name__` doit rester "TimeoutError".

    Trois pannes distinctes partagent le tag `panel:exception:TimeoutError`,
    et c'est l'appelant qui enrichit le message de l'exception EXISTANTE. Une
    politique qui lèverait son propre type casserait ce diagnostic.

    On vérifie aussi qu'on ne recharge PAS en boucle : un seul rattrapage.
    """
    _reset_return_flag(monkeypatch)
    attente, recharge = _Attente(2), _Recharge()
    with pytest.raises(PlaywrightTimeoutError) as leve:
        await _await_panel(wait=attente, reload_page=recharge)
    assert type(leve.value).__name__ == "TimeoutError"
    assert recharge.appels == 1
    assert attente.appels == 2


async def test_panel_reloaded_warns_once_and_spares_its_siblings(
    monkeypatch, capsys,
):
    """Deux rattrapages, un seul message — et aucun des six autres
    drapeaux n'a bougé. Un test qui ne rattraperait qu'une fois passerait
    contre une implémentation qui annonce à chaque fois."""
    import scrapers.booking_panel as bp

    _reset_return_flag(monkeypatch)
    for _ in range(2):
        await _await_panel(wait=_Attente(1), reload_page=_Recharge())
    sorties = capsys.readouterr().out
    assert sorties.count("panel:reloaded") == 1

    assert bp._panel_reloaded_warned is True
    for nom in ("_return_rows_dropped_warned", "_chain_blob_warned",
                "_chain_dropped_warned", "_chain_collision_warned",
                "_chain_operating_warned", "_chain_facts_warned"):
        assert getattr(bp, nom) is False, nom


# ─── Le profil de session : la moitié non-automatisée de l'interaction ───

def test_choisir_profil_retient_un_repertoire_existant(monkeypatch, capsys):
    """Un chemin valide passe tel quel, et sans un mot : le cas nominal ne
    doit pas bavarder à chaque passe."""
    import scrapers.booking_panel as bp

    _reset_return_flag(monkeypatch)
    choisi = bp._choisir_profil("/un/profil", est_repertoire=lambda _: True)
    assert choisi == "/un/profil"
    assert capsys.readouterr().out == ""


def test_choisir_profil_annonce_l_absence_de_session(monkeypatch, capsys):
    """Pas de profil demandé : on dégrade, et on le DIT.

    Le panneau anonyme est bien formé et ses prix sont justes — c'est
    exactement ce qui rend la perte invisible. Mesuré : ~4 vendeurs au lieu
    de ~13, et le meilleur des manquants était 100 € sous le meilleur visible.
    """
    import scrapers.booking_panel as bp

    _reset_return_flag(monkeypatch)
    assert bp._choisir_profil(None, est_repertoire=lambda _: True) is None
    sortie = capsys.readouterr().out
    assert "profil:absent" in sortie
    assert bp.PROFIL_ENV in sortie


def test_choisir_profil_distingue_un_profil_demande_mais_introuvable(
    monkeypatch, capsys,
):
    """Un chemin configuré qui n'existe pas est une FAUTE, pas un réglage.

    Les deux cas dégradent pareil, mais celui-ci vient d'une faute de frappe,
    d'un profil pas encore préparé ou d'un `/tmp` nettoyé. Le confondre avec
    « pas de session demandée » ferait passer la panne pour une intention —
    et le chemin fautif doit être nommé pour être corrigeable.
    """
    import scrapers.booking_panel as bp

    _reset_return_flag(monkeypatch)
    assert bp._choisir_profil(
        "/parti/en/fumee", est_repertoire=lambda _: False) is None
    sortie = capsys.readouterr().out
    assert "profil:introuvable" in sortie
    assert "/parti/en/fumee" in sortie
    # Le chemin reçu vient désormais du profil VIVANT : attribuer sa valeur à
    # `PROFIL_ENV` enverrait corriger la variable qui ne la porte pas. Les
    # deux sont nommées, le vivant parce qu'il porte le chemin, la graine
    # parce que c'est elle que le propriétaire prépare.
    assert bp.PROFIL_VIVANT_ENV in sortie
    assert bp.PROFIL_ENV in sortie
    # Le drapeau de l'autre cause n'a pas été consommé.
    assert bp._profil_non_configure_warned is False


def test_les_deux_drapeaux_de_profil_sont_uniques_par_process(
    monkeypatch, capsys,
):
    """Averti une fois chacun, et sans se consommer l'un l'autre."""
    import scrapers.booking_panel as bp

    _reset_return_flag(monkeypatch)
    for _ in range(3):
        bp._choisir_profil(None, est_repertoire=lambda _: True)
        bp._choisir_profil("/absent", est_repertoire=lambda _: False)
    sortie = capsys.readouterr().out
    assert sortie.count("profil:absent") == 1
    assert sortie.count("profil:introuvable") == 1


# ─── Le gabarit riche expose des offres à billets séparés ───

def test_nom_vendeur_coupe_le_libelle_self_transfer(monkeypatch, capsys):
    """Mesuré le 2026-10-10 : `div.AovMJd` colle au nom le libellé
    self-transfer et le texte entier de la boîte de dialogue, soit 160
    caractères pour un vendeur qui s'appelle « eSky ».

    `_VENDOR_LABEL_RE` ne peut pas s'en protéger seul : son `.+?` est non
    gourmand, mais l'ancre `$` le force à consommer jusqu'au bout.
    """
    import scrapers.booking_panel as bp

    _reset_return_flag(monkeypatch)
    brut = ("eSkySeparate tickets booked togetherClose dialogThis trip "
            "includes tickets from multiple airlines.")
    assert bp._nom_vendeur(brut) == "eSky"
    assert "panel:self-transfer" in capsys.readouterr().out


def test_nom_vendeur_laisse_un_vendeur_ordinaire_intact(monkeypatch, capsys):
    """Le cas nominal ne doit ni être tronqué ni bavarder."""
    import scrapers.booking_panel as bp

    _reset_return_flag(monkeypatch)
    assert bp._nom_vendeur(" eDreams ") == "eDreams"
    assert capsys.readouterr().out == ""


def test_le_panneau_retient_une_offre_a_billets_separes_en_la_nommant(
    monkeypatch, capsys,
):
    """Bout en bout : la ligne est RETENUE, son nom est propre, et sa nature
    est annoncée.

    L'écarter serait pire — l'offre est réelle et réservable. Mais une offre
    à billets séparés ne porte pas les mêmes garanties de correspondance
    qu'un billet unique, et `BookingOption` ne distingue pas encore les deux.
    """
    import scrapers.booking_panel as bp

    _reset_return_flag(monkeypatch)
    html = _panel_rows(
        _GOOD_ROW.format(vendor="eDreams", price="471"),
        _GOOD_ROW.format(
            vendor="eSkySeparate tickets booked togetherClose dialog",
            price="1,150"),
    )
    options = bp.parse_booking_options(html)
    assert [o.vendor for o in options] == ["eDreams", "eSky"]
    assert [o.price for o in options] == [471.0, 1150.0]
    assert "panel:self-transfer" in capsys.readouterr().out


def test_le_drapeau_self_transfer_est_unique_par_process(monkeypatch, capsys):
    import scrapers.booking_panel as bp

    _reset_return_flag(monkeypatch)
    for _ in range(3):
        bp._nom_vendeur("eSkySeparate tickets booked together")
    assert capsys.readouterr().out.count("panel:self-transfer") == 1


# ─── Un profil périmé est la seule panne qui ne lève ni ne manque rien ───

def test_session_inoperante_reconnait_le_gabarit_pauvre():
    """`div.UUyzUc` ne vit que sur le gabarit à 4 vendeurs."""
    import scrapers.booking_panel as bp

    assert bp._session_inoperante(
        _panel_rows(_GOOD_ROW.format(vendor="lastminute.com", price="571"),
                    appauvri=True))


def test_session_inoperante_accepte_le_gabarit_riche():
    """Le gabarit riche parente les mêmes lignes sous `.AnvSgb` : mesuré le
    2026-10-10, `querySelector("div.UUyzUc")` y rend `null`."""
    import scrapers.booking_panel as bp

    html = ('<div class="AnvSgb">'
            + _GOOD_ROW.format(vendor="eDreams", price="471")
            + "</div>")
    assert bp._session_inoperante(html) is False


def test_session_inoperante_ignore_le_nom_de_classe_dans_une_feuille_de_style():
    """Le nom de classe figure dans le CSS des DEUX gabarits.

    `"UUyzUc" in html` est donc vrai même sur une page riche — c'est la
    faute qui a coûté deux conclusions fausses le 2026-10-10, et le seul
    garde-fou est de compter des ÉLÉMENTS.
    """
    import scrapers.booking_panel as bp

    html = ('<style>.UUyzUc{display:flex}.gN1nAc{padding:0}</style>'
            '<div class="AnvSgb">'
            + _GOOD_ROW.format(vendor="eDreams", price="471")
            + "</div>")
    assert "UUyzUc" in html                      # la chaîne est bien là
    assert bp._session_inoperante(html) is False  # l'élément, non


def test_le_drapeau_de_session_inoperante_est_unique_par_process(
    monkeypatch, capsys,
):
    import scrapers.booking_panel as bp

    _reset_return_flag(monkeypatch)
    for _ in range(3):
        bp._annoncer_session_inoperante()
    sortie = capsys.readouterr().out
    # L'étiquette a changé de `profil:inopérant` à `panneau:appauvri` : la
    # première affirmait une CAUSE que le signal ne peut pas établir, car un
    # panneau appauvri isolé survient dans ~20 % des réponses avec une
    # session valide. La garantie défendue ici — une annonce par process —
    # est inchangée, et le comptage a ses propres tests dans
    # `test_booking_panel_profil.py`.
    assert sortie.count("panneau:appauvri") == 1
    assert bp.PROFIL_ENV in sortie
