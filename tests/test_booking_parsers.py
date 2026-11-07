"""Parseurs du panneau et des segments, sur fixtures réelles."""
import json
from pathlib import Path

from selectolax.lexbor import LexborHTMLParser

from scrapers.booking_panel import (
    BaggageAllowance,
    BookingOption,
    SegmentRef,
    TfsLeg,
    format_booking_options,
    format_segment_refs,
    parse_baggage,
    parse_booking_options,
    parse_booking_options_field,
    parse_itinerary_rows,
    parse_segment_chains,
    parse_segment_refs,
    parse_segment_refs_field,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _rows(name):
    html = (FIXTURES / name).read_text(encoding="utf-8")
    return [n.html or "" for n in LexborHTMLParser(html).css("li.pIav2d")]


def test_parse_segment_refs_reads_a_nonstop_itinerary():
    """La 3e ligne de la fixture est « Nonstop » : son segment est complet."""
    rows = _rows("google_flights_segments.html")
    assert parse_segment_refs(rows[2]) == (
        SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                   number="500", date="2026-11-20"),
    )


def test_parse_segment_refs_deduplicates_the_repeated_attribute():
    """L'attribut apparaît 3 fois par ligne avec la MÊME valeur.

    La ligne 0 porte deux segments : sans déduplication on en lirait six.
    C'est ce six-là que ce test écarte, pas le compte de la chaîne.
    """
    rows = _rows("google_flights_segments.html")
    row = rows[0]
    assert row.count("data-travelimpactmodelwebsiteurl") >= 3
    assert len(parse_segment_refs(row)) == 2


def test_parse_segment_refs_reads_the_WHOLE_chain_of_a_connection():
    """CORRIGÉ le 2026-11-07. Ce test affirmait l'inverse, et sa phrase
    — « limite assumée v1 : une ligne à escale est incomplète par
    construction » — était fausse.

    Google expose la chaîne ENTIÈRE dans le paramètre `itinerary=`, segments
    séparés par des virgules. Seul le premier portait le préfixe que le motif
    exigeait, d'où un `search()` qui s'arrêtait au premier.

    De cette limite inventée découlaient le lecteur du blob `ds:1`,
    `resoudre_chaine`, l'étiquette `not-pinnable`, le filet de résolution et
    le rechargement de recherche — tous pour reconstituer ce qui était déjà
    dans la ligne. Vérifié à l'œil par le propriétaire sur la vraie page.
    """
    rows = _rows("google_flights_segments.html")
    assert parse_segment_refs(rows[0]) == (
        SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                   number="1340", date="2026-11-20"),
        SegmentRef(from_iata="AMS", to_iata="LIM", carrier="KL",
                   number="743", date="2026-11-20"),
    )


def test_parse_segment_refs_keeps_the_TRAVEL_order():
    """L'ordre est celui du voyage, et il est porteur : inversé, `build_tfs`
    épinglerait un itinéraire qui n'existe pas."""
    segs = parse_segment_refs(_rows("google_flights_segments.html")[1])
    assert [(s.from_iata, s.to_iata) for s in segs] == [("CDG", "AMS"),
                                                        ("AMS", "LIM")]


def test_une_ligne_a_DEUX_escales_rend_ses_trois_segments():
    """La ligne qui a fait tomber la fausse prémisse, sur la page que la
    PRODUCTION reçoit : `ORY-MAD TO4780 + MAD-BOG AV47 + BOG-LIM AV49`.

    Le propriétaire l'a lue à l'écran — trois vols, deux escales — pendant
    que le lecteur n'en rendait qu'un.
    """
    from selectolax.lexbor import LexborHTMLParser

    html = (FIXTURES / "recherche_regime_riche.html").read_text(encoding="utf-8")
    lignes = [n.html or "" for n in LexborHTMLParser(html).css("li.pIav2d")]
    avec_to4780 = [parse_segment_refs(l) for l in lignes]
    chaine = next(c for c in avec_to4780
                  if c and c[0].carrier == "TO" and c[0].number == "4780")
    assert [(s.from_iata, s.to_iata, s.carrier + s.number) for s in chaine] == [
        ("ORY", "MAD", "TO4780"),
        ("MAD", "BOG", "AV47"),
        ("BOG", "LIM", "AV49"),
    ]


def test_parse_segment_refs_converts_the_date_to_iso():
    rows = _rows("google_flights_segments.html")
    assert parse_segment_refs(rows[2])[0].date == "2026-11-20"


def test_parse_segment_refs_returns_empty_without_the_attribute():
    assert parse_segment_refs("<li class='pIav2d'><div>pas d attribut</div></li>") == ()


def test_parse_segment_refs_reads_a_return_leg():
    """La fixture de retours porte le segment découvert par l'épinglage."""
    rows = _rows("booking_return_options.html")
    assert parse_segment_refs(rows[0]) == (
        SegmentRef(from_iata="LIM", to_iata="MAD", carrier="PU",
                   number="302", date="2027-05-21"),
    )


from fast_flights_patch import extract_segments_from_html


def test_extract_segments_follows_parse_response_iteration():
    """Même itération que parse_response : sinon les segments se désalignent
    des vols, et on attribuerait le vol d'un itinéraire à un autre."""
    html = (FIXTURES / "google_flights_segments.html").read_text(encoding="utf-8")
    per_flight = extract_segments_from_html(html)
    assert len(per_flight) == 3
    assert per_flight[2] == (
        SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                   number="500", date="2026-11-20"),
    )


def test_extract_segments_truncates_sections_after_the_first():
    """parse_response tronque la dernière ligne de toute section après la
    première.

    La fixture des escales a 2 sections de 3 `li` : la section 0 est gardée
    entière (3), la section 1 perd sa dernière ligne (2). Total 5, et non 6.
    Un parseur qui ne tronquerait pas renverrait 6 et désalignerait tout.
    """
    html = (FIXTURES / "google_flights_layovers.html").read_text(encoding="utf-8")
    assert len(extract_segments_from_html(html)) == 5


def test_extract_segments_yields_empty_tuples_without_the_attribute():
    """La fixture des escales ne porte pas d'attribut d'émissions : on doit
    obtenir une entrée par vol, chacune vide — pas une liste vide."""
    html = (FIXTURES / "google_flights_layovers.html").read_text(encoding="utf-8")
    per_flight = extract_segments_from_html(html)
    assert len(per_flight) == 5
    assert all(segs == () for segs in per_flight)


# ─── correspondances épinglables : chaîne complète via le blob ds:1 ───

def _chains_html():
    return (FIXTURES / "google_flights_chains.html").read_text(encoding="utf-8")


def test_extract_segments_yields_the_full_chain_for_a_connecting_row():
    """La ligne 0 (CDG-AMS-AF-1340) doit rendre LES DEUX segments de sa
    chaîne — pas seulement le premier, exposé par
    data-travelimpactmodelwebsiteurl. C'est le piège mesuré : AF1340 porte
    le numéro COMMERCIAL au 1er segment, KL743 (pas AF) au 2e — la preuve
    que sg[22] — le vol tel que Google le nomme pour le tfs, donc le
    COMMERCIAL — a bien été retenu, et non sg[15], qui porte l'OPÉRANT."""
    per_flight = extract_segments_from_html(_chains_html())
    assert len(per_flight) == 4
    assert per_flight[0] == (
        SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                   number="1340", date="2026-11-20"),
        SegmentRef(from_iata="AMS", to_iata="LIM", carrier="KL",
                   number="743", date="2026-11-20"),
    )


def test_extract_segments_keeps_a_nonstop_row_as_a_single_segment():
    """La ligne 1 (CDG-LIM-AF-500) est un vol direct : sa chaîne dans le blob
    n'a qu'un segment, et doit le rester — pas de régression sur le cas déjà
    couvert avant les correspondances épinglables."""
    per_flight = extract_segments_from_html(_chains_html())
    assert per_flight[1] == (
        SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                   number="500", date="2026-11-20"),
    )


def test_extract_segments_handles_every_row_of_the_chains_fixture():
    """Les 4 lignes de la fixture, chacune avec le nombre de segments
    attendu (2, 1, 2, 2) — mesuré 19/19 sur la capture complète, 4/4 ici."""
    per_flight = extract_segments_from_html(_chains_html())
    assert [len(segs) for segs in per_flight] == [2, 1, 2, 2]


def test_une_page_SANS_blob_rend_quand_meme_la_chaine_entiere():
    """CORRIGÉ le 2026-11-07, et la propriété est plus FORTE qu'avant.

    Ce test attendait le « premier segment seul » sur une page sans blob
    `ds:1`, en appelant ça « le comportement d'avant ». Mais la chaîne n'a
    jamais eu besoin du blob : elle est dans l'attribut d'émissions de la
    ligne. `google_flights_segments.html` n'a aucun blob et rend pourtant
    `CDG-AMS AF1340 + AMS-LIM KL743`.

    Ce qui est épinglé ici est donc devenu : l'absence de blob ne dégrade
    PLUS une ligne affichée. Le blob ne sert qu'aux candidats non affichés.
    """
    html = (FIXTURES / "google_flights_segments.html").read_text(encoding="utf-8")
    per_flight = extract_segments_from_html(html)
    assert per_flight[0] == (
        SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                   number="1340", date="2026-11-20"),
        SegmentRef(from_iata="AMS", to_iata="LIM", carrier="KL",
                   number="743", date="2026-11-20"),
    )


# ─── parse_segment_chains : lecture directe du blob ds:1 ───

def _chain_segment(frm, to, carrier, number, ymd, *,
                   dep_time=(8, 55), arr_time=(13, 5), duration=670,
                   aircraft="Boeing 787", operating=None, legroom="30 in",
                   co2_grams=502379, length=33, arr_ymd=None,
                   carrier_name=None):
    """Un segment de chaîne synthétique, à la forme RÉELLE.

    `dep_time` / `arr_time` sont recopiés TELS QUELS en liste, de n'importe
    quelle longueur : `(8,)` et `(None, 45)` émettent les formes que Google
    envoie réellement (zéros de fin omis, heure 0 codée None). Se limiter aux
    couples d'entiers est ce qui avait caché le défaut de `_hm`.

    `length` existe parce que les nœuds mesurés font 33 champs ou 26 : un
    nœud court passe le filtre `_is_chain_segment` (qui n'exige que
    `len > 22`) et n'a ni index 30 ni 31. Construire uniquement des nœuds
    longs ferait passer les tests sur une forme que Google n'envoie pas.

    `arr_ymd` (date d'arrivée, défaut : celle du départ) et `carrier_name`
    (nom commercial, défaut : le code) existent pour que les tests puissent
    distinguer les index 20/21 et lire un champ de NOM, pas un code recopié.
    """
    arr_ymd = arr_ymd or ymd
    node = [None] * length
    node[3], node[6] = frm, to
    node[4], node[5] = f"{frm} International", f"{to} International"
    node[8], node[10] = list(dep_time), list(arr_time)
    node[11] = duration
    if length > 14:
        node[14] = legroom
    node[15] = operating
    if length > 17:
        node[17] = aircraft
    node[20] = [int(ymd[:4]), int(ymd[4:6]), int(ymd[6:])]
    node[21] = [int(arr_ymd[:4]), int(arr_ymd[4:6]), int(arr_ymd[6:])]
    node[22] = [carrier, number, None, carrier_name or carrier]
    if length > 31:
        node[30] = legroom.replace("in", "inches")
        node[31] = co2_grams
    return node


def _chain_blob_html(chains: list[list]) -> str:
    """Un blob `AF_initDataCallback` minimal portant une liste de chaînes
    synthétiques, chacune au top-level de `data:` — suffisant pour que
    `_walk_chains` les trouve toutes."""
    return (
        "AF_initDataCallback({key: 'ds:1', hash: '1', data:"
        f"{json.dumps(chains)}, sideChannel: {{}}}});"
    )


def test_parse_segment_chains_keeps_both_conventions_of_a_codeshare():
    """Le piège mesuré : AF1340 au 1er segment (numéro commercial AF), KL743
    au 2e (numéro OPÉRATEUR KL, pas AF) — sg[22] pris tel quel segment par
    segment, jamais substitué par sg[15] — lequel porte le transporteur
    OPÉRANT, pas un numéro commercial de rechange."""
    chains = parse_segment_chains(_chains_html())
    key = ("CDG", "AMS", "AF", "1340", ("AMS",))
    assert chains[key] == (
        SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                   number="1340", date="2026-11-20"),
        SegmentRef(from_iata="AMS", to_iata="LIM", carrier="KL",
                   number="743", date="2026-11-20"),
    )


def test_parse_segment_chains_keeps_a_nonstop_as_a_single_segment_chain():
    chains = parse_segment_chains(_chains_html())
    key = ("CDG", "LIM", "AF", "500", ())
    assert chains[key] == (
        SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                   number="500", date="2026-11-20"),
    )


def test_parse_segment_chains_finds_every_chain_of_the_blob_not_just_the_rows():
    """Mesuré : 10 chaînes dans le blob trimmé, pour 4 lignes affichées — les
    6 autres ne correspondent à aucune ligne, et c'est normal (cf. en-tête de
    la fixture) : ce n'est pas une fuite à filtrer ici, mais au niveau de
    `extract_segments_from_html`, qui n'en garde que les clés utiles.

    La capture complète porte une chaîne à 3 segments (CDG-YUL-YYZ-LIM) ;
    LA FIXTURE TRIMMÉE NE L'A PAS GARDÉE — mesuré ici : aucune chaîne du
    blob trimmé ne dépasse 2 segments. `test_parse_segment_chains_handles_a_three_segment_chain`,
    plus bas, couvre la capacité du code à en lire une plus longue, sur un
    blob synthétique puisque la fixture n'en offre pas l'occasion.
    """
    chains = parse_segment_chains(_chains_html())
    assert len(chains) == 10
    assert max(len(segs) for segs in chains.values()) == 2


def test_parse_segment_chains_returns_empty_without_the_blob(capsys):
    """Le SEUL cas bénin : pas de blob ds:1 du tout sur la page (ex. un
    panneau de réservation). Doit rester silencieux — rien ne doit sortir
    sur stdout — pour rester discernable des vraies dérives de format
    (tests ci-dessous), qui doivent avertir."""
    assert parse_segment_chains("<div>rien ici</div>") == {}
    assert capsys.readouterr().out == ""


def test_parse_segment_chains_returns_empty_on_an_unparsable_blob(monkeypatch, capsys):
    """Le blob est PRÉSENT (regex trouvée), ses crochets sont équilibrés,
    mais son contenu n'est pas du JSON valide : cas DISTINCT de l'absence de
    blob ET du déséquilibre de crochets (test suivant) — doit avertir, pas
    se taire."""
    import scrapers.booking_panel as booking_panel

    monkeypatch.setattr(booking_panel, "_chain_blob_warned", False)
    html = "AF_initDataCallback({key: 'ds:1', hash: '1', data:[NOT, JSON], sideChannel: {}});"
    assert parse_segment_chains(html) == {}
    out = capsys.readouterr().out
    assert "blob ds:1 présent mais illisible" in out
    assert "JSONDecodeError" in out
    # Exclut explicitement les deux autres causes : si les drapeaux se
    # redéclenchaient l'un l'autre, leurs messages apparaîtraient aussi ici.
    assert "chains-dropped" not in out
    assert "clé en double" not in out


def test_parse_segment_chains_returns_empty_on_unbalanced_brackets(monkeypatch, capsys):
    """Même cause (blob présent, illisible), autre déclencheur : crochets
    déséquilibrés plutôt que JSON invalide — doit avertir aussi."""
    import scrapers.booking_panel as booking_panel

    monkeypatch.setattr(booking_panel, "_chain_blob_warned", False)
    html = "AF_initDataCallback({key: 'ds:1', data:[[1,2,3"
    assert parse_segment_chains(html) == {}
    out = capsys.readouterr().out
    assert "blob ds:1 présent mais illisible" in out
    assert "ValueError" in out


def test_parse_segment_chains_contains_a_failure_of_the_tree_walk(monkeypatch, capsys):
    """Troisième déclencheur de la même cause : la descente de l'arbre JSON
    elle-même lève. `_walk_chains` est récursive, donc RecursionError est
    atteignable sur une imbrication pathologique.

    Ce qui est en jeu n'est pas la probabilité du cas, c'est le RAYON de la
    panne : laisser cette levée s'échapper de `parse_segment_chains` la fait
    attraper par le filet attrape-tout de `extract_segments_from_html`, qui
    vide alors les segments de TOUTES les lignes de la page — y compris les
    vols directs, qui n'ont jamais eu besoin du blob. L'appel doit donc
    rendre `{}` en avertissant, comme les deux autres déclencheurs."""
    import scrapers.booking_panel as booking_panel

    def _exploding_walk(node):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(booking_panel, "_chain_blob_warned", False)
    monkeypatch.setattr(booking_panel, "_walk_chains", _exploding_walk)
    chain = [_chain_segment("CDG", "LIM", "AF", "500", "20261120")]
    assert parse_segment_chains(_chain_blob_html([chain])) == {}
    out = capsys.readouterr().out
    assert "blob ds:1 présent mais illisible" in out
    assert "RecursionError" in out


def test_parse_segment_chains_handles_a_three_segment_chain():
    """La fixture n'en porte pas (mesuré ci-dessus) : ce test construit un
    blob synthétique pour prouver que le détecteur n'est pas plafonné à 2
    segments — sans quoi une correspondance à deux escales resterait
    partiellement épinglée sans qu'aucun test ne le voie."""
    chain = [
        _chain_segment("CDG", "YUL", "AC", "871", "20261120"),
        _chain_segment("YUL", "YYZ", "AC", "90", "20261120"),
        _chain_segment("YYZ", "LIM", "AC", "88", "20261120"),
    ]
    chains = parse_segment_chains(_chain_blob_html([chain]))
    key = ("CDG", "YUL", "AC", "871", ("YUL", "YYZ"))
    assert [s.number for s in chains[key]] == ["871", "90", "88"]


def test_parse_segment_chains_isolates_a_malformed_chain(monkeypatch, capsys):
    """Une chaîne a un `sg[20]` tronqué (2 éléments au lieu de 3) : lève
    dans `_segment_from_chain_node`. Avant ce fix, cette levée se produisait
    dans le MÊME `try` que le reste de la boucle et vidait l'index ENTIER —
    la chaîne saine devait donc disparaître aussi. Elle doit maintenant
    survivre, et l'avertissement doit compter 1 chaîne perdue sur 2."""
    import scrapers.booking_panel as booking_panel

    monkeypatch.setattr(booking_panel, "_chain_dropped_warned", False)
    good = [_chain_segment("CDG", "LIM", "AF", "500", "20261120")]
    broken_segment = _chain_segment("MAD", "LIM", "PU", "301", "20261120")
    broken_segment[20] = [2026, 11]              # jour manquant : unpack rate
    broken = [broken_segment]
    chains = parse_segment_chains(_chain_blob_html([good, broken]))
    assert chains == {
        ("CDG", "LIM", "AF", "500", ()): (
            SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                       number="500", date="2026-11-20"),
        ),
    }
    assert "chains-dropped:1/2" in capsys.readouterr().out


def test_parse_segment_chains_rejects_a_non_contiguous_chain(monkeypatch, capsys):
    """Un filtre purement structurel pourrait en principe matcher une liste
    sans rapport : une chaîne dont le 2e segment ne repart pas d'où le 1er
    dépose décrirait un trajet que personne ne prend. Rejetée, comptée dans
    le même `chains-dropped`."""
    import scrapers.booking_panel as booking_panel

    monkeypatch.setattr(booking_panel, "_chain_dropped_warned", False)
    non_contiguous = [
        _chain_segment("CDG", "AMS", "AF", "1340", "20261120"),
        _chain_segment("MAD", "LIM", "KL", "743", "20261120"),   # pas AMS→...
    ]
    chains = parse_segment_chains(_chain_blob_html([non_contiguous]))
    assert chains == {}
    assert "chains-dropped:1/1" in capsys.readouterr().out


def test_parse_segment_chains_keeps_the_first_chain_on_a_key_collision(monkeypatch, capsys):
    """Deux chaînes distinctes qui partagent le même premier segment (même
    clé) : mesuré à zéro collision aujourd'hui, mais un futur chevauchement
    attacherait sinon la MAUVAISE continuation à une ligne affichée, sans
    qu'`is_pinnable` ne puisse s'en apercevoir (l'intrus est un itinéraire
    Google réel, donc auto-cohérent). La première doit gagner, et
    l'avertissement doit le dire."""
    import scrapers.booking_panel as booking_panel

    monkeypatch.setattr(booking_panel, "_chain_collision_warned", False)
    # Le cas MESURÉ sur CDG→LIM : des jumelles code-share. Même chemin
    # d'aéroports, même numéro de vol, deux codes de compagnie — donc la
    # suite des escales ne les sépare pas, et ne le peut pas. C'est
    # précisément ce que la garde existe pour traiter.
    level = [
        _chain_segment("CDG", "BCN", "VY", "8061", "20261120"),
        _chain_segment("BCN", "LIM", "LL", "2611", "20261120"),
    ]
    iberia = [
        _chain_segment("CDG", "BCN", "VY", "8061", "20261120"),
        _chain_segment("BCN", "LIM", "IB", "2611", "20261120"),
    ]
    chains = parse_segment_chains(_chain_blob_html([level, iberia]))
    key = ("CDG", "BCN", "VY", "8061", ("BCN",))
    assert [s.carrier for s in chains[key]] == ["VY", "LL"]
    out = capsys.readouterr().out
    assert "clé en double" in out
    assert str(key) in out


def test_parse_segment_chains_separates_two_chains_of_different_stop_counts():
    """Ce que la suite des escales sépare vraiment, et que le premier segment
    seul confondait : deux itinéraires partageant leur premier segment mais
    pas leur nombre d'escales. Sans elle, le second évinçait le premier et
    une ligne directe-puis-escale perdait son épinglage.

    Elle NE sépare PAS les jumelles code-share (test ci-dessus) ni deux
    chaînes ne divergeant que par leur point d'arrivée — le point d'arrivée
    n'y figure pas. Dans ce dernier cas c'est `is_pinnable` qui refuse, en
    constatant que la chaîne ne couvre pas le tronçon déclaré."""
    une_escale = [
        _chain_segment("CDG", "AMS", "AF", "1340", "20261120"),
        _chain_segment("AMS", "LIM", "KL", "743", "20261120"),
    ]
    deux_escales = [
        _chain_segment("CDG", "AMS", "AF", "1340", "20261120"),
        _chain_segment("AMS", "MAD", "KL", "999", "20261120"),
        _chain_segment("MAD", "LIM", "UX", "35", "20261120"),
    ]
    chains = parse_segment_chains(_chain_blob_html([une_escale, deux_escales]))
    assert [s.number for s in chains[("CDG", "AMS", "AF", "1340", ("AMS",))]] == [
        "1340", "743",
    ]
    assert [
        s.number
        for s in chains[("CDG", "AMS", "AF", "1340", ("AMS", "MAD"))]
    ] == ["1340", "999", "35"]


def _return_row_html(frm, to, carrier, number, ymd, *, price, stops_text):
    """Une ligne de résultats synthétique : prix en-US, cellule d'escales, et
    l'attribut d'émissions carbone d'où `parse_segment_refs` tire le PREMIER
    segment — le seul que Google y expose."""
    return (
        '<li class="pIav2d">'
        f'<div class="YMlIz FpEdX">€{price}</div>'
        f'<div class="BbR8Ec">{stops_text}</div>'
        '<a data-travelimpactmodelwebsiteurl="'
        'https://www.travelimpactmodel.org/lookup/flight?itinerary='
        f'{frm}-{to}-{carrier}-{number}-{ymd}">x</a>'
        '</li>'
    )


def test_parse_itinerary_rows_completes_a_connecting_return_from_the_blob():
    """Le cas qui bloquait toute la fonctionnalité, mesuré sur un run réel
    CDG→LIM : le tronçon retour `LIM→CDG` recevait `LIM→BOG AV52`, qu'
    `is_pinnable` rejetait à juste titre, et aucune correspondance n'était
    jamais enrichie.

    La page de retours porte bien le blob — vérifié en direct :
    `LIM-BOG AV52 + BOG-CDG AV54` y figure en entier. La ligne doit donc
    rendre ses DEUX segments, pas le premier."""
    chain = [
        _chain_segment("LIM", "BOG", "AV", "52", "20270521"),
        _chain_segment("BOG", "CDG", "AV", "54", "20270521"),
    ]
    html = (
        _return_row_html("LIM", "BOG", "AV", "52", "20270521",
                         price="1,234", stops_text="1 stop2 hr 15 min BOGEl Dorado")
        + _chain_blob_html([chain])
    )
    rows = parse_itinerary_rows(html)
    assert len(rows) == 1
    assert rows[0].price == 1234.0
    assert [(s.from_iata, s.to_iata, s.carrier, s.number) for s in rows[0].segments] == [
        ("LIM", "BOG", "AV", "52"),
        ("BOG", "CDG", "AV", "54"),
    ]


def test_parse_itinerary_rows_keeps_the_single_segment_without_a_blob():
    """Sans blob — le cas d'une page qui n'en porte pas, ou d'une capture
    partielle — la ligne garde son seul premier segment. C'est le
    comportement d'avant, toujours correct pour un direct, et c'est
    `is_pinnable` qui refusera si le tronçon n'est pas couvert."""
    html = _return_row_html("LIM", "MAD", "PU", "302", "20270521",
                            price="681", stops_text="Nonstop")
    rows = parse_itinerary_rows(html)
    assert len(rows) == 1
    assert [s.to_iata for s in rows[0].segments] == ["MAD"]


def test_parse_itinerary_rows_ignores_a_chain_whose_stop_count_differs():
    """La cellule d'escales fait partie de la clé : une ligne annoncée
    directe ne doit pas hériter d'une chaîne à escale qui partage son
    premier segment. Elle garde son segment unique plutôt que de se voir
    attribuer un trajet qu'elle ne décrit pas."""
    chain = [
        _chain_segment("LIM", "BOG", "AV", "52", "20270521"),
        _chain_segment("BOG", "CDG", "AV", "54", "20270521"),
    ]
    html = (
        _return_row_html("LIM", "BOG", "AV", "52", "20270521",
                         price="900", stops_text="Nonstop")
        + _chain_blob_html([chain])
    )
    rows = parse_itinerary_rows(html)
    assert [s.to_iata for s in rows[0].segments] == ["BOG"]


def _panel_html():
    return (FIXTURES / "booking_panel_vendors.html").read_text(encoding="utf-8")


def test_parse_booking_options_reads_every_vendor_in_order():
    assert parse_booking_options(_panel_html()) == (
        BookingOption(vendor="Plus Ultra", price=676.0, is_airline=True),
        BookingOption(vendor="lastminute.com", price=571.0, is_airline=False),
        BookingOption(vendor="Logitravel", price=601.0, is_airline=False),
        BookingOption(vendor="Gotogate", price=621.0, is_airline=False),
    )


def test_parse_booking_options_strips_the_airline_tag_from_the_name():
    """« Book with Plus UltraAirline » : préfixe et tag collés au nom."""
    first = parse_booking_options(_panel_html())[0]
    assert first.vendor == "Plus Ultra"
    assert "Airline" not in first.vendor
    assert first.is_airline is True


def test_parse_booking_options_flags_only_the_airline_row():
    options = parse_booking_options(_panel_html())
    assert [o.is_airline for o in options] == [True, False, False, False]


def test_the_cheapest_vendor_is_not_the_first_row():
    """Le piège de la fixture : prendre la ligne 0 donnerait 676 au lieu de 571.

    Ce test ne vérifie pas le parseur mais la FIXTURE : il garantit qu'elle
    continue de piéger l'erreur. S'il devient faux, la fixture a perdu sa
    valeur et il faut en capturer une autre.
    """
    options = parse_booking_options(_panel_html())
    assert min(o.price for o in options) == 571.0
    assert options[0].price == 676.0


def test_parse_booking_options_returns_empty_without_the_container():
    assert parse_booking_options("<div>aucun panneau ici</div>") == ()


def test_parse_booking_options_handles_thousands_separator():
    """Les prix en-US s'écrivent « €1,036 »."""
    html = (
        '<div class="UUyzUc"><div class="gN1nAc">'
        '<div class="AovMJd">Book with Iberia</div>€1,036Continue'
        "</div></div>"
    )
    assert parse_booking_options(html) == (
        BookingOption(vendor="Iberia", price=1036.0, is_airline=False),
    )


def test_parse_baggage_reads_an_included_carry_on_and_checked_bag():
    allowance = parse_baggage(_panel_html())
    assert allowance.carry_on == 1
    assert allowance.checked == 1


def test_parse_baggage_keeps_the_raw_text_for_display_and_audit():
    """`raw` sert à l'affichage ET à l'avertissement quand le texte change :
    sans lui, un changement de formulation côté Google serait indiagnosticable.
    """
    allowance = parse_baggage(_panel_html())
    assert "free carry-on" in allowance.raw
    assert "entire trip" in allowance.raw


def test_parse_baggage_returns_unknown_without_the_block():
    assert parse_baggage("<div>pas de bloc bagage</div>") == BaggageAllowance(
        carry_on=-1, checked=-1, raw=""
    )


def test_parse_baggage_returns_unknown_on_unrecognised_wording():
    """Une formulation inconnue vaut -1, jamais 0.

    0 signifierait « exclu », donc pénalisable : l'inventer serait inventer un
    coût. Le texte brut est conservé pour pouvoir en faire une fixture.
    """
    html = '<div class="DGndNd">Baggage policy varies by fare</div>'
    allowance = parse_baggage(html)
    assert allowance.carry_on == -1
    assert allowance.checked == -1
    assert allowance.raw == "Baggage policy varies by fare"


def test_parse_baggage_reads_a_carry_on_without_a_checked_bag():
    """Franchise partielle : le cabine est reconnu, la soute reste inconnue."""
    html = '<div class="DGndNd">1 free carry-on</div>'
    allowance = parse_baggage(html)
    assert allowance.carry_on == 1
    assert allowance.checked == -1


def test_parse_baggage_reads_a_higher_ordinal_as_more_free_bags():
    """« 2nd checked bag free » implique deux soutes gratuites."""
    html = '<div class="DGndNd">1 free carry-on2nd checked bag free</div>'
    assert parse_baggage(html).checked == 2


def test_parse_baggage_recognises_an_excluded_checked_bag():
    """La formulation d'exclusion, capturée sur une vraie page (CDG→BCN, Air
    France, tarif de base).

    Avant cette fixture, un vol sans soute se lisait « inconnu » et n'était
    jamais pénalisé. Ce test est ce qui active la pénalité.
    """
    html = (FIXTURES / "booking_panel_no_checked_bag.html").read_text(encoding="utf-8")
    allowance = parse_baggage(html)
    assert allowance.checked == 0
    assert "1st checked bag available for a fee" in allowance.raw


def test_parse_baggage_recognises_the_plain_no_checked_bags_wording():
    """Deuxième formulation d'exclusion, capturée sur un run réel
    (CDG→BOG→LIM, Avianca) : « No checked bags », qui ne partage aucun mot
    avec « 1st checked bag available for a fee ».

    Ce qu'elle coûtait avant ce motif : le tarif rendait `checked = -1`, donc
    AUCUNE pénalité de soute — en mode « checked », une offre annonçant
    explicitement l'absence de soute se classait comme si elle en incluait
    une. Le cabine, lui, était déjà lu (« 1 free carry-on »), ce qui rendait
    l'anomalie d'autant moins visible : la ligne affichait une franchise
    partiellement renseignée, pas une inconnue totale.
    """
    html = (
        FIXTURES / "booking_panel_no_checked_bags_plain.html"
    ).read_text(encoding="utf-8")
    allowance = parse_baggage(html)
    assert allowance.checked == 0
    assert allowance.carry_on == 1
    assert "No checked bags" in allowance.raw


def test_the_plain_wording_is_matched_even_glued_to_the_next_mention():
    """Le DOM rend les mentions collées : « …carry-onNo checked bagsFare… ».
    Un motif ancré sur `\b` après « bags » ne matcherait jamais la vraie
    page — « bagsF » n'a pas de frontière de mot. Ce test fige ce détail,
    sans quoi une « amélioration » du motif le casserait en silence."""
    allowance = parse_baggage(
        '<div class="DGndNd">1 free carry-onNo checked bagsFare non-refundable</div>'
    )
    assert allowance.checked == 0


def test_an_excluded_bag_is_not_the_same_as_an_unknown_one():
    """0 et -1 doivent rester distincts : l'un se paie, l'autre s'ignore."""
    excluded = parse_baggage(
        (FIXTURES / "booking_panel_no_checked_bag.html").read_text(encoding="utf-8")
    )
    unknown = parse_baggage('<div class="DGndNd">Baggage policy varies</div>')
    assert excluded.checked == 0
    assert unknown.checked == -1


def test_parse_baggage_recognises_an_excluded_carry_on():
    """Le cabine payant, capturé sur la même page que la soute payante.

    Avant ce motif, « 1 carry-on bag available for a fee » se lisait comme
    indéterminé, donc n'était jamais pénalisé — alors que le texte le dit
    explicitement.
    """
    html = (FIXTURES / "booking_panel_no_checked_bag.html").read_text(encoding="utf-8")
    allowance = parse_baggage(html)
    assert allowance.carry_on == 0
    assert "1 carry-on bag available for a fee" in allowance.raw


def test_an_included_carry_on_wins_over_the_fee_wording():
    """L'inclusion prime sur l'exclusion, comme pour la soute : un bloc qui
    mentionne un cabine gratuit ET un cabine payant vaut le compte gratuit."""
    html = (
        '<div class="DGndNd">1 free carry-on'
        "2nd carry-on bag available for a fee</div>"
    )
    assert parse_baggage(html).carry_on == 1


def test_format_booking_options_separates_tickets_and_vendors():
    tickets = [
        (BookingOption(vendor="Plus Ultra", price=676.0, is_airline=True),
         BookingOption(vendor="lastminute.com", price=571.0, is_airline=False)),
        (BookingOption(vendor="Kiwi.com", price=120.0, is_airline=False),),
    ]
    assert format_booking_options(tickets) == (
        "*Plus Ultra:676;lastminute.com:571 | Kiwi.com:120"
    )


def test_booking_options_field_round_trips():
    """Un séparateur mal choisi corrompt la liste sans rien casser de visible."""
    tickets = (
        (BookingOption(vendor="Plus Ultra", price=676.0, is_airline=True),
         BookingOption(vendor="lastminute.com", price=571.0, is_airline=False)),
        (BookingOption(vendor="Gotogate", price=621.0, is_airline=False),),
    )
    assert parse_booking_options_field(format_booking_options(tickets)) == tickets


def test_booking_options_field_round_trips_the_airline_flag():
    """Sans l'astérisque, la compagnie se relirait comme une OTA."""
    tickets = ((BookingOption(vendor="Iberia", price=1036.0, is_airline=True),),)
    restored = parse_booking_options_field(format_booking_options(tickets))
    assert restored[0][0].is_airline is True


def test_booking_options_field_round_trips_a_real_panel():
    """Round-trip sur les 4 vendeurs de la fixture, pas sur un cas fabriqué."""
    tickets = (parse_booking_options(_panel_html()),)
    assert parse_booking_options_field(format_booking_options(tickets)) == tickets


def test_parse_booking_options_field_handles_empty():
    assert parse_booking_options_field("") == ()


def test_format_booking_options_handles_no_tickets():
    assert format_booking_options([]) == ""


# ─── champ `segments` ───

OUT_SEG = SegmentRef(from_iata="MAD", to_iata="LIM", carrier="PU",
                     number="301", date="2027-04-28")
RET_SEG = SegmentRef(from_iata="LIM", to_iata="MAD", carrier="PU",
                     number="302", date="2027-05-21")
VY_SEG = SegmentRef(from_iata="CDG", to_iata="MAD", carrier="VY",
                    number="8472", date="2027-04-28")

# `format_segment_refs` prend des `TfsLeg`, pas des `SegmentRef` nus : un
# tronçon à un seul segment s'enveloppe donc dans un `TfsLeg` dont les points
# extrêmes sont ceux de son unique segment.
OUT_LEG = TfsLeg(date=OUT_SEG.date, from_iata=OUT_SEG.from_iata,
                 to_iata=OUT_SEG.to_iata, segments=(OUT_SEG,))
RET_LEG = TfsLeg(date=RET_SEG.date, from_iata=RET_SEG.from_iata,
                 to_iata=RET_SEG.to_iata, segments=(RET_SEG,))
VY_LEG = TfsLeg(date=VY_SEG.date, from_iata=VY_SEG.from_iata,
                to_iata=VY_SEG.to_iata, segments=(VY_SEG,))

# Un tronçon à escale : AF1340 (CDG→AMS) puis KL743 (AMS→LIM), même piège
# code-share que sur la fixture — deux segments d'UN SEUL tronçon.
CDG_AMS = SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                     number="1340", date="2026-11-20")
AMS_LIM = SegmentRef(from_iata="AMS", to_iata="LIM", carrier="KL",
                     number="743", date="2026-11-20")
CONNECTING_LEG = TfsLeg(date="2026-11-20", from_iata="CDG", to_iata="LIM",
                        segments=(CDG_AMS, AMS_LIM))


def test_format_segment_refs_uses_google_own_format():
    # Reutiliser le format de Google evite d inventer une grammaire de plus.
    assert format_segment_refs([[OUT_LEG, RET_LEG]]) == (
        "MAD-LIM-PU-301-20270428,LIM-MAD-PU-302-20270521"
    )


def test_format_segment_refs_separates_distinct_tickets():
    # Une offre self-transfer porte un billet par troncon.
    assert format_segment_refs([[VY_LEG], [OUT_LEG]]) == (
        "CDG-MAD-VY-8472-20270428 | MAD-LIM-PU-301-20270428"
    )


def test_format_segment_refs_joins_a_connecting_leg_s_segments_with_plus():
    """Troisième niveau : les segments d'UN MÊME tronçon à escale se
    séparent par « + », pas par « , » (qui séparerait des TRONÇONS)."""
    assert format_segment_refs([[CONNECTING_LEG]]) == (
        "CDG-AMS-AF-1340-20261120+AMS-LIM-KL-743-20261120"
    )


def test_segment_refs_field_round_trips():
    tickets = [[OUT_LEG, RET_LEG]]
    assert parse_segment_refs_field(format_segment_refs(tickets)) == (
        ((OUT_SEG,), (RET_SEG,)),
    )


def test_segment_refs_field_round_trips_a_connecting_leg():
    """Round-trip sur un tronçon à 2 segments : il doit relire comme UN SEUL
    tronçon de 2 segments, pas comme 2 tronçons d'1 segment chacun — sans
    quoi l'enrichissement pénaliserait un bagage deux fois sur un vol qui
    n'a qu'une seule franchise."""
    tickets = [[CONNECTING_LEG, RET_LEG]]
    restored = parse_segment_refs_field(format_segment_refs(tickets))
    assert restored == (((CDG_AMS, AMS_LIM), (RET_SEG,)),)


def test_the_old_two_level_format_still_reads_as_single_segment_legs():
    """Rétrocompatibilité (mesurée, pas supposée) : un champ écrit AVANT le
    niveau « + » n'en porte aucun — chacune de ses « , » se relit donc comme
    un tronçon à UN SEUL segment, exactement le comportement d'avant. Sans
    cette garantie, tout champ `segments` déjà écrit en cache ou en CSV
    deviendrait illisible au prochain déploiement."""
    old_field = "MAD-LIM-PU-301-20270428,LIM-MAD-PU-302-20270521"
    assert parse_segment_refs_field(old_field) == (
        ((OUT_SEG,), (RET_SEG,)),
    )


def test_two_tickets_do_not_collapse_into_one():
    # L ambiguite qui compte : 2 segments peuvent etre « 1 billet, 2 troncons »
    # ou « 2 billets ». Sans separateur distinct, l enrichissement compterait
    # un seul bagage la ou il y en a deux a payer.
    one = parse_segment_refs_field(format_segment_refs([[VY_LEG, OUT_LEG]]))
    two = parse_segment_refs_field(format_segment_refs([[VY_LEG], [OUT_LEG]]))
    assert len(one) == 1
    assert len(two) == 2


def test_parse_segment_refs_field_handles_empty():
    assert parse_segment_refs_field("") == ()


# ─── SegmentFacts : faits d'affichage d'un nœud de segment ───

def test_segment_facts_read_every_measured_field():
    """Les douze champs mesurés sur capture réelle (spec §2.2)."""
    from scrapers.booking_panel import _facts_from_chain_node

    node = _chain_segment("CDG", "BOG", "AV", "55", "20270428",
                          arr_ymd="20270429", carrier_name="Avianca")
    facts = _facts_from_chain_node(node)
    assert facts.dep_time == (8, 55)
    assert facts.arr_time == (13, 5)
    assert facts.dep_date == "2027-04-28"
    assert facts.arr_date == "2027-04-29"   # distinct de dep_date : 20/21 non inversés
    assert facts.duration_min == 670
    assert facts.aircraft == "Boeing 787"
    assert facts.carrier_name == "Avianca"   # un NOM, pas le code recopié
    assert facts.from_airport == "CDG International"
    assert facts.to_airport == "BOG International"
    assert facts.legroom == "30 in"
    assert facts.co2_grams == 502379
    assert facts.operating is None


def test_segment_facts_tolerate_a_short_node():
    """Mesuré : 1 segment sur 17 porte 26 champs, et passe le filtre
    `len > 22`. Lire sg[31] sans garde lève IndexError — constaté pendant la
    mesure, pas supposé.

    Les taux de présence mesurés commandent les assertions : `[14]` est
    présent 17/17, donc l'espace aux jambes SURVIT sur un nœud court ; seuls
    `[30]` et `[31]` manquent (16/17). Affirmer `legroom is None` ici serait
    faux, et ferait « corriger » du code juste."""
    from scrapers.booking_panel import _facts_from_chain_node

    facts = _facts_from_chain_node(
        _chain_segment("CDG", "BOG", "AV", "55", "20270428", length=26)
    )
    assert facts.co2_grams is None          # [31] absent du nœud court
    assert facts.legroom == "30 in"         # [14] présent, mesuré 17/17
    assert facts.dep_time == (8, 55)        # le cœur reste lisible


def test_segment_facts_read_an_empty_aircraft_as_unknown():
    """Mesuré sur le segment code-share CDG-BCN VY8061 : sg[17] vaut ''.
    La chaîne vide est une absence, pas un nom d'appareil — sans quoi la
    frise afficherait une ligne vide là où elle doit ne rien afficher."""
    from scrapers.booking_panel import _facts_from_chain_node

    node = _chain_segment("CDG", "BCN", "VY", "8061", "20270428", aircraft="")
    assert _facts_from_chain_node(node).aircraft is None


def test_segment_facts_read_the_operating_carrier():
    """sg[15] porte l'OPÉRANT : mesuré `[['LL','5161',None,'LEVEL']]` sur un
    CDG-BCN VY8061 commercialisé par Vueling. sg[22] porte le commercial.
    Une version antérieure de la spec affirmait l'inverse."""
    from scrapers.booking_panel import SegmentRef, _facts_from_chain_node

    node = _chain_segment(
        "CDG", "BCN", "VY", "8061", "20270428",
        operating=[["LL", "5161", None, "LEVEL"]],
    )
    facts = _facts_from_chain_node(node)
    assert facts.operating == SegmentRef(
        from_iata="CDG", to_iata="BCN", carrier="LL", number="5161",
        date="2027-04-28",
    )


def test_segment_facts_degrade_a_malformed_operating_carrier():
    """sg[15] n'est mesuré que bien formé. Une entrée vide, à un seul
    élément, ou pas une liste du tout, doit rendre `operating = None` — pas
    lever, parce qu'une levée ici ferait perdre toute la chaîne au niveau
    supérieur, donc un prix d'agence pour un nom de compagnie."""
    from scrapers.booking_panel import _facts_from_chain_node

    for broken in ([[]], [["LL"]], "LEVEL", [None], [["", "5161"]],
                   [[None, "1"]]):
        node = _chain_segment("CDG", "BCN", "VY", "8061", "20270428",
                              operating=broken)
        assert _facts_from_chain_node(node).operating is None, broken


def test_segment_facts_warn_once_on_several_operating_carriers(monkeypatch, capsys):
    """Plusieurs opérants : on retient le premier, mais on le DIT. Choisir en
    silence masquerait un changement de forme côté Google."""
    import scrapers.booking_panel as booking_panel
    from scrapers.booking_panel import _facts_from_chain_node

    monkeypatch.setattr(booking_panel, "_chain_operating_warned", False)
    others = ("_chain_blob_warned", "_chain_dropped_warned",
              "_chain_collision_warned")
    before = {name: getattr(booking_panel, name) for name in others}
    node = _chain_segment(
        "CDG", "BCN", "VY", "8061", "20270428",
        operating=[["LL", "5161", None, "LEVEL"], ["IB", "2611", None, "Iberia"]],
    )
    assert _facts_from_chain_node(node).operating.carrier == "LL"
    out = capsys.readouterr().out
    assert "2 transporteurs" in out

    # « Une fois par process » : le second appel ne dit plus rien.
    assert _facts_from_chain_node(node).operating.carrier == "LL"
    assert capsys.readouterr().out == ""

    # Les drapeaux restent distincts : celui-ci n'en consomme aucun autre.
    assert {name: getattr(booking_panel, name) for name in others} == before


def test_parse_segment_index_returns_facts_alongside_identities():
    """Les faits sont indexés par la MÊME clé que les identités, pour que la
    frise retrouve les siens sans dépendre de l'ordre."""
    from scrapers.booking_panel import chain_key, parse_segment_index

    chain = [
        _chain_segment("CDG", "BOG", "AV", "55", "20270428"),
        _chain_segment("BOG", "LIM", "AV", "51", "20270428",
                       duration=185, aircraft="Airbus A320", co2_grams=168962),
    ]
    index = parse_segment_index(_chain_blob_html([chain]))
    key = ("CDG", "BOG", "AV", "55", ("BOG",))
    assert [s.number for s in index.refs[key]] == ["55", "51"]
    assert [f.aircraft for f in index.facts[key]] == ["Boeing 787", "Airbus A320"]
    assert index.facts[key][1].co2_grams == 168962


def test_parse_segment_chains_still_returns_identities_only():
    """L'ancienne signature est conservée : quinze tests et deux appelants en
    dépendent, et le blob ne doit être parcouru qu'une fois."""
    from scrapers.booking_panel import parse_segment_chains, parse_segment_index

    html = _chain_blob_html([[_chain_segment("CDG", "LIM", "AF", "500", "20270428")]])
    assert parse_segment_chains(html) == parse_segment_index(html).refs


def test_a_failure_to_read_facts_never_costs_an_identity(monkeypatch, capsys):
    """La contrainte dure de la spec (§4.3). Sans ce test, elle n'est qu'une
    intention dans un commentaire.

    Un appareil mal formé qui ferait écarter la chaîne annulerait le travail
    sur les correspondances épinglables : plus de chaîne, donc plus
    d'épinglage, donc plus de prix d'agence — pour un nom d'avion."""
    import scrapers.booking_panel as booking_panel
    from scrapers.booking_panel import parse_segment_index

    def _exploding_facts(node):
        raise ValueError("forme inattendue")

    monkeypatch.setattr(booking_panel, "_chain_facts_warned", False)
    monkeypatch.setattr(booking_panel, "_facts_from_chain_node", _exploding_facts)
    chain = [_chain_segment("CDG", "LIM", "AF", "500", "20270428")]
    index = parse_segment_index(_chain_blob_html([chain]))

    key = ("CDG", "LIM", "AF", "500", ())
    assert [s.number for s in index.refs[key]] == ["500"]    # l'identité vit
    assert index.facts[key] == (booking_panel.SegmentFacts(),)
    out = capsys.readouterr().out
    assert "lecture des faits en échec" in out
    assert "chains-dropped" not in out


def test_the_co2_unit_is_grams():
    """Rien dans le blob ne documente l'unité de sg[31]. Ce qui l'établit,
    c'est la concordance avec le « N kg CO2e » que le DOM annonce pour la
    même ligne — mesuré 8 fois sur 8, à ±0 kg.

    Sans ce test, une lecture en kilogrammes passerait la revue et la frise
    afficherait « 502 379 kg » sur un Paris-Bogotá."""
    from scrapers.booking_panel import parse_segment_index

    chain = [
        _chain_segment("CDG", "BOG", "AV", "55", "20270428", co2_grams=502379),
        _chain_segment("BOG", "LIM", "AV", "51", "20270428", co2_grams=168962),
    ]
    html = (
        '<li class="pIav2d">'
        '<div class="BbR8Ec">1 stop4 hr 40 min layover BOG</div>'
        '<div>671 kg CO2e</div>'
        '<a data-travelimpactmodelwebsiteurl="'
        'https://www.travelimpactmodel.org/lookup/flight?itinerary='
        'CDG-BOG-AV-55-20270428">x</a></li>'
        + _chain_blob_html([chain])
    )
    index = parse_segment_index(html)
    key = ("CDG", "BOG", "AV", "55", ("BOG",))
    total_kg = round(sum(f.co2_grams for f in index.facts[key]) / 1000)
    assert total_kg == 671


# ============ sérialisation des faits (tâche 5) ============

def test_segment_facts_survive_a_round_trip_through_the_field():
    """JSON, et pas le format « - » : un nom d'appareil contient des espaces
    et un numéro, et le format à trois niveaux joint ses valeurs par « - ».
    L'échappement nécessaire tomberait sur le chemin de l'épinglage."""
    from scrapers.booking_panel import (
        SegmentFacts, SegmentRef, format_segment_facts,
        identity_key, parse_segment_facts_field,
    )

    ref = SegmentRef(from_iata="CDG", to_iata="BCN", carrier="VY",
                     number="8061", date="2027-04-28")
    facts = SegmentFacts(
        dep_time=(10, 10), arr_time=(12, 5), dep_date="2027-04-28",
        arr_date="2027-04-28", duration_min=115, aircraft=None,
        operating=SegmentRef(from_iata="CDG", to_iata="BCN", carrier="LL",
                             number="5161", date="2027-04-28"),
        carrier_name="Vueling", from_airport="Paris-CDG",
        to_airport="Barcelona-El Prat", legroom="29 in", co2_grams=82958,
        layover_after_min=135,
    )
    assert identity_key(ref) == "CDG-BCN-VY-8061-20270428"
    raw = format_segment_facts({identity_key(ref): facts})
    assert parse_segment_facts_field(raw) == {"CDG-BCN-VY-8061-20270428": facts}


def test_an_aircraft_name_with_spaces_and_digits_survives_the_field():
    from scrapers.booking_panel import (
        SegmentFacts, format_segment_facts, parse_segment_facts_field,
    )

    facts = SegmentFacts(aircraft="Boeing 737MAX 8 - winglets")
    raw = format_segment_facts({"CDG-BCN-VY-8061-20270428": facts})
    assert parse_segment_facts_field(raw)["CDG-BCN-VY-8061-20270428"] == facts


def test_an_empty_facts_field_reads_as_no_facts():
    """Un CSV antérieur à ce plan n'a pas la colonne ; une offre non
    enrichie l'a vide. Les deux valent « aucun fait », pas une erreur."""
    from scrapers.booking_panel import (
        format_segment_facts, parse_segment_facts_field,
    )

    assert parse_segment_facts_field("") == {}
    assert format_segment_facts({}) == ""


def test_facts_without_a_matching_identity_are_ignored():
    """Une clé de faits sans identité correspondante — un CSV édité à la
    main, un format Google qui bouge — doit être ignorée, jamais fatale.
    Et l'inverse : une identité sans faits reste épinglable, puisque c'est
    l'identité qui porte le prix."""
    from scrapers.booking_panel import (
        SegmentRef, identity_key, parse_segment_facts_field,
    )

    orphan = parse_segment_facts_field(
        '{"XXX-YYY-ZZ-1-20270428":{"aircraft":"Boeing 787"}}'
    )
    assert "XXX-YYY-ZZ-1-20270428" in orphan      # lue, pas rejetée

    ref = SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                     number="500", date="2027-04-28")
    assert orphan.get(identity_key(ref)) is None  # rien d'inventé


def test_a_corrupt_facts_field_reads_as_no_facts():
    from scrapers.booking_panel import parse_segment_facts_field

    assert parse_segment_facts_field("{pas du json") == {}
    assert parse_segment_facts_field("[1,2,3]") == {}


# ─── heures : les formes RÉELLES de Google (zéros omis, heure 0 = None) ───

def _facts_of(**kw):
    from scrapers.booking_panel import _facts_from_chain_node
    return _facts_from_chain_node(_chain_segment(
        "CDG", "AMS", "AF", "1340", "20270428", **kw))


def test_hm_reads_the_four_real_google_shapes():
    """Mesurés sur google_flights_chains.html : `[8]` (CDG-AMS), `[14]`
    (CDG-YUL), `[None, 45]` (GRU-LIM), `[None, 10]` (MAD-LIM)."""
    assert _facts_of(dep_time=(8,), arr_time=(14,)).dep_time == (8, 0)
    assert _facts_of(dep_time=(8,), arr_time=(14,)).arr_time == (14, 0)
    f = _facts_of(dep_time=(None, 45), arr_time=(None, 10))
    assert f.dep_time == (0, 45)
    assert f.arr_time == (0, 10)


def test_hm_still_reads_two_ints_and_rejects_garbage():
    from scrapers.booking_panel import _hm
    assert _hm([10, 10]) == (10, 10)
    assert _hm([0, 0]) == (0, 0)
    for bad in (None, [], [1, 2, 3], ["8"], [8, "5"], [24, 0], [8, 60],
                [-1, 0], (8, 0), ["x"]):
        assert _hm(bad) is None, bad


def test_the_real_fixture_has_a_displayable_time_on_every_segment():
    """19 segments, 38 valeurs : 6 étaient rejetées. Aucun segment de la
    capture réelle ne doit rester sans heure."""
    from scrapers.booking_panel import parse_segment_index
    index = parse_segment_index(_chains_html())
    facts = [f for chain in index.facts.values() for f in chain]
    assert facts
    assert all(f.dep_time is not None and f.arr_time is not None
               for f in facts)


def test_a_layover_across_short_form_times_is_derived_not_borrowed_from_the_dom():
    """La CONSÉQUENCE de `_hm`, pas seulement la lecture : arrivée `[20]`
    (20:00), départ suivant `[21, 30]` → 90 min. Avant le correctif la
    dérivée valait None, `reconcile_layover_minutes` rendait alors le DOM
    sans rien dire, et la valeur stockée venait du texte qu'on refuse de
    croire. Le DOM annonce ici 200 min : seule la dérivée donne 90."""
    from fast_flights_patch import _with_layovers
    from scrapers.booking_panel import parse_segment_index
    from utils import derive_layover_minutes

    chain = [
        _chain_segment("CDG", "BOG", "AV", "55", "20270428",
                       dep_time=(8, 55), arr_time=(20,)),
        _chain_segment("BOG", "LIM", "AV", "51", "20270428",
                       dep_time=(21, 30), arr_time=(23, 45)),
    ]
    index = parse_segment_index(_chain_blob_html([chain]))
    (facts,) = index.facts.values()
    assert facts[0].arr_time == (20, 0)
    assert derive_layover_minutes(facts[0], facts[1]) == 90

    row = ('<li><div class="BbR8Ec">1 stop<div class="sSHqwe" aria-label='
           '"Layover (1 of 1) is a 3 hr 20 min layover at El Dorado '
           'International Airport in Bogotá.">3 hr 20 min</div> BOG</div></li>')
    assert _with_layovers(facts, row)[0].layover_after_min == 90


# ─── drapeaux d'avertissement du blob : une cause, un drapeau, une fois ───

# UN seul ensemble, comme `_ALL_WARNED_FLAGS` de test_layover_extraction.py : le
# prochain drapeau est une ligne à ajouter ici, et chaque test en déduit ses
# voisins par `- {le_sien}`.
_ALL_CHAIN_FLAGS = frozenset({
    "_chain_blob_warned",
    "_chain_dropped_warned",
    "_chain_collision_warned",
    "_chain_operating_warned",
    "_chain_facts_warned",
})


def _reset_chain_flags(monkeypatch, own):
    import scrapers.booking_panel as booking_panel

    for name in _ALL_CHAIN_FLAGS:
        monkeypatch.setattr(booking_panel, name, False)
    return sorted(_ALL_CHAIN_FLAGS - {own})


def _assert_warns_once_alone(booking_panel, capsys, own, others, trigger, text):
    """`trigger()` deux fois : un seul message, son drapeau levé, aucun autre
    bougé."""
    trigger()
    assert text in capsys.readouterr().out
    assert getattr(booking_panel, own) is True
    trigger()
    assert capsys.readouterr().out == ""
    for name in others:
        assert getattr(booking_panel, name) is False, name


def test_chain_blob_warns_once_per_process(monkeypatch, capsys):
    import scrapers.booking_panel as booking_panel

    others = _reset_chain_flags(monkeypatch, "_chain_blob_warned")
    html = "AF_initDataCallback({key: 'ds:1', hash: '1', data:[NOT, JSON], sideChannel: {}});"
    _assert_warns_once_alone(
        booking_panel, capsys, "_chain_blob_warned", others,
        lambda: parse_segment_chains(html), "blob ds:1 présent mais illisible",
    )


def test_chain_dropped_warns_once_per_process(monkeypatch, capsys):
    import scrapers.booking_panel as booking_panel

    others = _reset_chain_flags(monkeypatch, "_chain_dropped_warned")
    broken_segment = _chain_segment("MAD", "LIM", "PU", "301", "20261120")
    broken_segment[20] = [2026, 11]
    html = _chain_blob_html([[broken_segment]])
    _assert_warns_once_alone(
        booking_panel, capsys, "_chain_dropped_warned", others,
        lambda: parse_segment_chains(html), "chains-dropped:1/1",
    )


def test_chain_collision_warns_once_per_process(monkeypatch, capsys):
    import scrapers.booking_panel as booking_panel

    others = _reset_chain_flags(monkeypatch, "_chain_collision_warned")
    twins = [
        [_chain_segment("CDG", "BCN", "VY", "8061", "20261120"),
         _chain_segment("BCN", "LIM", carrier, "2611", "20261120")]
        for carrier in ("LL", "IB")
    ]
    html = _chain_blob_html(twins)
    _assert_warns_once_alone(
        booking_panel, capsys, "_chain_collision_warned", others,
        lambda: parse_segment_chains(html), "clé en double",
    )


def test_chain_operating_warns_once_per_process(monkeypatch, capsys):
    import scrapers.booking_panel as booking_panel
    from scrapers.booking_panel import _facts_from_chain_node

    others = _reset_chain_flags(monkeypatch, "_chain_operating_warned")
    node = _chain_segment(
        "CDG", "BCN", "VY", "8061", "20270428",
        operating=[["LL", "5161", None, "LEVEL"], ["IB", "2611", None, "Iberia"]],
    )
    _assert_warns_once_alone(
        booking_panel, capsys, "_chain_operating_warned", others,
        lambda: _facts_from_chain_node(node), "2 transporteurs",
    )


def test_chain_facts_warns_once_per_process(monkeypatch, capsys):
    import scrapers.booking_panel as booking_panel
    from scrapers.booking_panel import parse_segment_index

    def _exploding_facts(node):
        raise ValueError("forme inattendue")

    others = _reset_chain_flags(monkeypatch, "_chain_facts_warned")
    monkeypatch.setattr(booking_panel, "_facts_from_chain_node", _exploding_facts)
    html = _chain_blob_html([[_chain_segment("CDG", "LIM", "AF", "500", "20270428")]])
    _assert_warns_once_alone(
        booking_panel, capsys, "_chain_facts_warned", others,
        lambda: parse_segment_index(html), "lecture des faits en échec",
    )


# ─── le PLANCHER ne compte que ce qui DÉGRADE ───
#
# Avant le 2026-11-07, toute chaîne que le blob `ds:1` ne résolvait pas était
# comptée « absente », donc portée au plancher comme une offre perdue.
# Depuis que `parse_segment_refs` lit la chaîne entière, le REPLI porte le
# voyage complet : rien n'est perdu, et le plancher criait au loup — 4
# « absente » sur la page que la production reçoit, dont les dix lignes
# étaient complètes.


def test_un_repli_qui_couvre_le_voyage_ne_degrade_rien():
    from fast_flights_patch import _repli_degrade

    repli = (SegmentRef(from_iata="ORY", to_iata="MAD", carrier="TO",
                        number="4780", date="2027-04-29"),
             SegmentRef(from_iata="MAD", to_iata="LIM", carrier="IB",
                        number="125", date="2027-04-29"))
    assert _repli_degrade(repli, ["MAD"], "LIM") is False


def test_un_repli_qui_s_arrete_a_l_escale_DEGRADE():
    """Et il dégrade même quand l'escale n'a pas pu être lue : c'est la
    destination qui tranche, pas le compte des escales."""
    from fast_flights_patch import _repli_degrade

    repli = (SegmentRef(from_iata="ORY", to_iata="MAD", carrier="IB",
                        number="576", date="2027-04-29"),)
    assert _repli_degrade(repli, ["MAD"], "LIM") is True
    assert _repli_degrade(repli, [], "LIM") is True, "escale illisible"


def test_un_vol_direct_ne_degrade_rien():
    from fast_flights_patch import _repli_degrade

    direct = (SegmentRef(from_iata="CDG", to_iata="LIM", carrier="AF",
                         number="500", date="2026-11-20"),)
    assert _repli_degrade(direct, [], "LIM") is False


def test_sans_destination_connue_on_compare_les_escales():
    """Une page sans blob ne livre aucune destination : le repli de secours
    est la comparaison segments/escales, franche sur ce qu'elle voit."""
    from fast_flights_patch import _repli_degrade

    tronque = (SegmentRef(from_iata="CDG", to_iata="AMS", carrier="AF",
                          number="1340", date="2026-11-20"),)
    assert _repli_degrade(tronque, ["AMS"], None) is True
    assert _repli_degrade(tronque, [], None) is False


def test_un_repli_VIDE_degrade_toujours():
    from fast_flights_patch import _repli_degrade

    assert _repli_degrade((), [], "LIM") is True
    assert _repli_degrade((), [], None) is True


def test_la_page_de_PRODUCTION_ne_porte_plus_aucun_plancher():
    """Le câblage, sur la vraie page : ses 10 lignes sont complètes, donc
    aucune ne doit figurer au plancher — alors que le blob `ds:1` en laisse
    toujours 4 sans appariement."""
    import fast_flights_patch as ffp

    html = (FIXTURES / "recherche_regime_riche.html").read_text(encoding="utf-8")
    ffp._chaines_examinees = 0
    ffp._chaines_sans_appariement = {}
    ffp.extract_segments_from_html(html, compter=True)

    assert ffp.chaines_examinees() == 10
    assert ffp.chaines_sans_appariement() == {}
