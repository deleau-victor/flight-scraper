"""Panneau de réservation Google Flights : prix réservable et franchise bagage.

Acquisition et analyse uniquement — aucune décision de classement. Le module
de décision est `scrapers/booking_enrichment.py`, comme `hub_discovery.py`
décide sur ce que `wiki_network.py` acquiert.

Le schéma protobuf du paramètre `tfs` n'est pas documenté par Google. Il a été
reconstitué en décodant une URL de réservation réelle, puis validé en la
réencodant octet pour octet :

    Info {  1: varint = 28          2: varint = 2
            3: repeated FlightData  8: repeated Passenger (1 = adulte)
            9: Seat (1 = economy)  14: varint = 1
           16: { 1: varint = -1 }  19: Trip (1 = A/R, 2 = one-way) }

    FlightData {  2: date  4: repeated Segment  13: Airport from  14: Airport to }
    Segment    {  1: from  2: date  3: to  5: carrier  6: flight_number }
    Airport    {  1: type (1 = IATA)  2: code }

Un `FlightData` sans `Segment` décrit une recherche ; avec, il épingle un vol
précis. C'est ce qui permet de découvrir le numéro de vol du retour en
n'épinglant que l'aller.
"""

from __future__ import annotations

import base64
import json
import os
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from selectolax.lexbor import LexborHTMLParser

from scrapers import charge
from scrapers.charge import compter_chargement
from scrapers.transport_connecte import (  # noqa: F401 — ré-exports
    _HORS_SESSION,
    _VERROUS,
    CONSENTEMENT,
    NAVIGATION_FIREFOX_MS,
    PROFIL_ENV,
    PROFIL_VIVANT_ENV,
    _copie_de_travail,
    contexte_connecte,
    profil_de_travail_sans_semis,
)

# `utils` n'importe que `config` : aucun cycle possible ici.
from utils import extract_layover_codes


@dataclass(frozen=True)
class SegmentRef:
    """Un vol nommé. `number` est une chaîne : un zéro de tête est signifiant."""
    from_iata: str
    to_iata: str
    carrier: str
    number: str
    date: str                      # ISO, « 2027-04-28 »


@dataclass(frozen=True)
class SegmentFacts:
    """Ce qu'on AFFICHE d'un segment. Jamais ce qu'on renvoie à Google.

    Séparé de `SegmentRef` délibérément : celui-ci est l'identité tfs, il
    traverse un format sérialisé à trois niveaux et porte l'épinglage. Y
    faire entrer « Airbus A320 » imposerait de l'échappement sur le chemin
    critique du prix réservable, pour un bénéfice d'affichage.

    Tous les champs sont optionnels, et la dégradation est PAR CHAMP :
    mesuré, `sg[17]` vaut '' sur un segment code-share et 'Boeing 787' sur
    son voisin. Une frise qui exigerait l'appareil serait vide sur tout le
    code-share.
    """
    dep_time: tuple[int, int] | None = None
    arr_time: tuple[int, int] | None = None
    dep_date: str | None = None
    arr_date: str | None = None
    duration_min: int | None = None
    aircraft: str | None = None
    #: Le transporteur OPÉRANT (`sg[2]`), quand il diffère du commercial —
    #: « Level », « Latam Airlines Brasil ». `None` sinon : mesuré 3 segments
    #: sur 21 sur une capture, 0 sur 20 et 0 sur 18 sur deux autres.
    #:
    #: C'est un NOM, jamais un code. Le résoudre relève d'une table de
    #: référence, pas d'une lecture de page — et c'est cette forme qui a
    #: caché le champ : on y cherchait un code à deux lettres.
    operating_carrier_name: str | None = None
    #: La cabine (`sg[16]`), dans l'alphabet du `tfs` : MESURÉ 1 = économie
    #: et 3 = business, par une recherche en `seat="business"` où c'est le
    #: SEUL champ à bouger. 2 et 4 sont extrapolés de la requête et n'ont
    #: jamais été observés — ne pas les affirmer.
    #:
    #: Un entier, donc insensible à la locale, contrairement à l'opérant.
    cabin_code: int | None = None
    #: Les numéros du MÊME vol chez des partenaires (`sg[15]`). Vide
    #: quand il n'y en a aucun. N'EST PAS l'opérant — cf.
    #: `_codeshare_numbers_from`.
    codeshare_numbers: tuple[SegmentRef, ...] = ()
    carrier_name: str | None = None
    from_airport: str | None = None
    to_airport: str | None = None
    legroom: str | None = None
    co2_grams: int | None = None
    # L'escale QUI SUIT ce segment, en minutes. Nulle sur le dernier segment
    # d'une chaîne. Elle n'est PAS lue dans le nœud — elle n'y est pas : elle
    # est dérivée des heures de deux segments voisins puis recoupée avec le
    # texte du DOM (tâche 5). Elle vit ici plutôt que dans une seconde
    # structure pour que tout ce qui décrit un segment reste indexé par ce
    # segment.
    layover_after_min: int | None = None


# « …/lookup/flight?itinerary=ORY-MAD-TO-4780-20270429,MAD-BOG-AV-47-20270430,
#    BOG-LIM-AV-49-20270430 » — la chaîne ENTIÈRE, virgules en séparateur.
#
# DEUX motifs et non un, et c'est tout le correctif du 2026-11-07 : le
# paramètre d'abord, ses segments ensuite. Un motif unique portant
# « itinerary= » ne peut matcher que le PREMIER segment, puisque les suivants
# n'ont pas le préfixe — et `search()` s'arrêtait là.
_ITINERARY_PARAM_RE = re.compile(r"itinerary=([^&\s\"']+)")
# Le code compagnie peut contenir un chiffre (« U2 », « 4Y ») : [A-Z0-9]{2}.
_SEGMENT_RE = re.compile(
    r"([A-Z]{3})-([A-Z]{3})-([A-Z0-9]{2})-(\d{1,4})-(\d{8})"
)


def parse_segment_refs(row_html: str) -> tuple[SegmentRef, ...]:
    """La chaîne COMPLÈTE d'un itinéraire, lue dans son attribut d'émissions.

    Google répète l'attribut plusieurs fois par ligne avec la même valeur : on
    déduplique en préservant l'ordre, qui est celui du voyage. Sans ça, une
    ligne à deux segments en rendrait six.

    CORRIGÉ le 2026-11-07. Cette fonction affirmait : « Seul le premier
    segment de chaque tronçon est exposé par Google — limite assumée de la
    v1 ». C'était FAUX. Le paramètre `itinerary=` porte toute la chaîne,
    segments séparés par des virgules ; seul le premier portait le préfixe que
    l'ancien motif exigeait.

    De cette limite inventée découlait tout un sous-système : le lecteur du
    blob `ds:1`, `chain_key`, `resoudre_chaine`, l'étiquette `not-pinnable`,
    le filet de résolution (trois chargements par récupération) et le
    rechargement de recherche — pour reconstituer ce qui était déjà dans la
    ligne. MESURÉ après correction : 10 chaînes sur 10 complètes sur la page
    que la production reçoit, contre 6 avant. Vérifié à l'œil par le
    propriétaire sur la vraie page (`TO 4780 + AV 47 + AV 49`).

    Le blob reste utile pour ce que l'attribut n'a pas : les candidats NON
    affichés. Les deux sources ne se contredisent jamais — 26 chaînes
    identiques là où les deux parlent, zéro désaccord mesuré.
    """
    parser = LexborHTMLParser(row_html)
    seen: dict[tuple[str, ...], SegmentRef] = {}
    for node in parser.css("[data-travelimpactmodelwebsiteurl]"):
        url = node.attributes.get("data-travelimpactmodelwebsiteurl") or ""
        param = _ITINERARY_PARAM_RE.search(url)
        if param is None:
            continue
        for key in _SEGMENT_RE.findall(param.group(1)):
            if key in seen:
                continue
            frm, to, carrier, number, yyyymmdd = key
            seen[key] = SegmentRef(
                from_iata=frm,
                to_iata=to,
                carrier=carrier,
                number=number,
                date=f"{yyyymmdd[:4]}-{yyyymmdd[4:6]}-{yyyymmdd[6:]}",
            )
    return tuple(seen.values())


# « key: 'ds:1' » identifie, parmi les blobs `AF_initDataCallback` d'une page
# de résultats, celui qui porte les chaînes de vol complètes. Guillemets
# simples mesurés en capture ; la classe `['"]` tolère aussi des doubles,
# jamais observés mais pas plus coûteux à accepter.
_DS1_KEY_RE = re.compile(r"key:\s*['\"]ds:1['\"]")

# Mêmes 3 lettres que `_SEGMENT_RE`, mais ici sur les champs sg[3]/sg[6] du
# blob JS — un alphabet distinct, donc une regex distincte plutôt qu'un
# partage qui coulerait deux intentions dans un seul motif.
_CHAIN_IATA_RE = re.compile(r"^[A-Z]{3}$")


def _find_matching_bracket(text: str, start: int) -> int:
    """Index du « ] » qui referme le « [ » en `start`, hors chaînes JSON.

    Un décompte naïf planterait sur un nom de ville ou une URL d'image du
    blob qui contiendrait littéralement un crochet : on ignore donc tout
    crochet rencontré entre guillemets doubles non échappés.
    """
    depth = 0
    in_string = False
    escaped = False
    for i in range(start, len(text)):
        c = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                in_string = False
            continue
        if c == '"':
            in_string = True
        elif c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return i
    raise ValueError("crochets non équilibrés")


def _extract_ds1_payload(html: str) -> object:
    """Isole et décode le tableau `data:[...]` du blob identifié par
    `key: 'ds:1'`. Peut lever (regex absente, `data:` absent, crochets
    déséquilibrés, JSON invalide) : cette fonction reste honnête sur ses
    échecs plutôt que de les maquiller en `None`.

    `parse_segment_chains`, l'unique appelant, filtre déjà le cas « regex
    absente » EN AMONT (silence légitime, blob simplement absent de la
    page) : en pratique il n'atteint donc cette fonction que pour les trois
    autres causes, qu'il avertit au lieu de taire. Le test de la regex
    reste ici pour que la fonction demeure correcte appelée seule.
    """
    key_match = _DS1_KEY_RE.search(html)
    if key_match is None:
        raise ValueError("blob ds:1 absent")
    data_idx = html.find("data:", key_match.end())
    if data_idx == -1:
        raise ValueError("champ data: absent après key: 'ds:1'")
    bracket_start = html.find("[", data_idx)
    if bracket_start == -1:
        raise ValueError("tableau data absent")
    bracket_end = _find_matching_bracket(html, bracket_start)
    return json.loads(html[bracket_start:bracket_end + 1])


def _is_chain_segment(node: object) -> bool:
    """Règle mesurée (cf. en-tête de `tests/fixtures/google_flights_chains.html`) :
    un segment de chaîne est une liste de plus de 22 éléments, un IATA en
    [3] et en [6], et une liste d'au moins 2 éléments en [22] — le vol tel
    que GOOGLE LE NOMME pour le `tfs`, jamais l'opérateur réel : sur un
    code-share, [22] porte tour à tour le numéro commercial et le numéro
    opérateur selon le segment (cf. `_segment_from_chain_node`).
    """
    return (
        isinstance(node, list) and len(node) > 22
        and isinstance(node[3], str) and bool(_CHAIN_IATA_RE.match(node[3]))
        and isinstance(node[6], str) and bool(_CHAIN_IATA_RE.match(node[6]))
        and isinstance(node[22], list) and len(node[22]) >= 2
    )


def _is_chain(node: object) -> bool:
    return (
        isinstance(node, list) and len(node) > 0
        and all(_is_chain_segment(seg) for seg in node)
    )


def _walk_chains(node: object) -> list[list]:
    """Descend tout l'arbre JSON et collecte chaque liste qui satisfait
    `_is_chain`. Une chaîne ne contient jamais elle-même de sous-chaîne (ses
    segments ont trop peu d'éléments pour satisfaire `_is_chain_segment`),
    donc la récursion ne produit pas de doublons par imbrication — mesuré :
    exactement 10 chaînes sur la fixture, aucune de plus."""
    chains: list[list] = []
    if isinstance(node, list):
        if _is_chain(node):
            chains.append(node)
        for child in node:
            chains.extend(_walk_chains(child))
    return chains


def _at(node: list, index: int) -> object | None:
    """Rend None au-delà de la fin du nœud.

    Mesuré : les longueurs observées sont 26 ou 33, et `_is_chain_segment`
    n'exige que `len > 22`. Lire sg[31] sans cette garde lève IndexError sur
    un nœud court — constaté pendant la mesure.
    """
    return node[index] if index < len(node) else None


def _hm(value: object) -> tuple[int, int] | None:
    """`[10, 10]` → (10, 10). MESURÉ : Google omet les zéros de fin et code
    l'heure 0 par None — `[8]` vaut 08:00, `[None, 45]` vaut 00:45. Vérifié
    sur 19 segments contre sg[11] : 19/19 cohérents à l'offset horaire près."""
    if not isinstance(value, list) or not 1 <= len(value) <= 2:
        return None
    h = value[0] if value else 0
    m = value[1] if len(value) > 1 else 0
    h, m = (0 if h is None else h), (0 if m is None else m)
    if not (isinstance(h, int) and isinstance(m, int)):
        return None
    return (h, m) if 0 <= h <= 23 and 0 <= m <= 59 else None


def _ymd(value: object) -> str | None:
    """`[2027, 4, 28]` → « 2027-04-28 ». Toute autre forme → None."""
    if isinstance(value, list) and len(value) == 3:
        if all(isinstance(v, int) for v in value):
            return f"{value[0]:04d}-{value[1]:02d}-{value[2]:02d}"
    return None


def _codeshare_numbers_from(node: list, date: str | None) -> tuple[SegmentRef, ...]:
    """Les numéros sous lesquels le MÊME vol se vend chez un partenaire.

    CORRIGÉ le 2026-11-07. Cette fonction s'appelait `_operating_from` et
    affirmait lire « le transporteur opérant ». RÉFUTÉ : sur ORY→LIM
    2027-04-29, la page affiche `MAD-LIM IB 125` sans aucune mention
    d'équipage tiers — donc opéré par Iberia — alors que `sg[15]` rend
    `LA 5392`. Vérifié par le propriétaire, capture à l'appui.

    Le motif se lit sur neuf segments : Iberia→LA, Vueling→LL, Iberia→AA.
    Et l'ancien code le disait sans qu'on l'écoute : il avertissait que
    « sg[15] porte 2 transporteurs opérants » et gardait le premier. Un
    segment n'a qu'UN opérant ; une liste de deux est une liste de
    partenaires, et on ne tronque pas une liste.

    Rend donc la liste ENTIÈRE, et `()` quand il n'y a aucun partenaire —
    une absence de partenaire est une liste vide, pas une donnée manquante.
    Mesuré : 11 segments sur 20 sans partage.

    Chaque entrée est `[code, numéro, ?, nom]` : le NOM y est, fourni par
    Google. On ne garde ici que le code et le numéro — résoudre un code en
    compagnie relève d'une table de référence, pas d'une lecture de page.

    Le transporteur OPÉRANT, lui, reste à trouver : la page le montre
    (« Avion et équipage Level ») mais on ignore son champ.
    """
    entries = _at(node, 15)
    if not isinstance(entries, list):
        return ()
    out: list[SegmentRef] = []
    for entry in entries:
        if not isinstance(entry, list) or len(entry) < 2:
            continue
        carrier, number = entry[0], entry[1]
        if not isinstance(carrier, str) or carrier == "":
            continue
        out.append(SegmentRef(
            from_iata=node[3], to_iata=node[6], carrier=carrier,
            number=str(number), date=date or "",
        ))
    return tuple(out)


def _facts_from_chain_node(node: list) -> SegmentFacts:
    """Faits d'affichage d'un segment. Peut lever ; l'appelant isole.

    Aucun de ces champs n'est porteur : `parse_segment_index` rend
    `SegmentFacts()` vide si cette fonction échoue, et garde l'identité.
    """
    dep_date = _ymd(_at(node, 20))
    aircraft = _at(node, 17)
    flight = _at(node, 22)
    name = flight[3] if isinstance(flight, list) and len(flight) > 3 else None
    co2 = _at(node, 31)
    legroom = _at(node, 14)
    duration = _at(node, 11)
    from_airport = _at(node, 4)
    to_airport = _at(node, 5)
    return SegmentFacts(
        dep_time=_hm(_at(node, 8)),
        arr_time=_hm(_at(node, 10)),
        dep_date=dep_date,
        arr_date=_ymd(_at(node, 21)),
        duration_min=duration if isinstance(duration, int) else None,
        aircraft=aircraft if isinstance(aircraft, str) and aircraft else None,
        operating_carrier_name=(
            v if isinstance(v := _at(node, 2), str) and v else None),
        cabin_code=(c if isinstance(c := _at(node, 16), int) else None),
        codeshare_numbers=_codeshare_numbers_from(node, dep_date),
        carrier_name=name if isinstance(name, str) and name else None,
        from_airport=from_airport if isinstance(from_airport, str) else None,
        to_airport=to_airport if isinstance(to_airport, str) else None,
        legroom=legroom if isinstance(legroom, str) and legroom else None,
        co2_grams=co2 if isinstance(co2, int) else None,
    )


def _segment_from_chain_node(node: list) -> SegmentRef:
    """Peut lever (`node[20]` n'a pas 3 éléments, `node[22]` est vide, …) :
    `_is_chain_segment` ne valide QUE la forme utilisée pour DÉTECTER une
    chaîne ([3], [6], la longueur de [22]) — jamais le contenu de [20], ni
    que [22] ait au moins 2 éléments en pratique au-delà du simple test de
    longueur déjà fait. L'appelant (`parse_segment_chains`) isole cette
    levée PAR CHAÎNE : une chaîne mal formée ne doit pas en faire perdre
    neuf autres parfaitement lisibles sur la même page.
    """
    year, month, day = node[20]
    carrier, number = node[22][0], node[22][1]
    return SegmentRef(
        from_iata=node[3], to_iata=node[6], carrier=carrier, number=str(number),
        date=f"{year:04d}-{month:02d}-{day:02d}",
    )


def _is_contiguous(segments: tuple[SegmentRef, ...]) -> bool:
    """Chaque segment doit reprendre pile où le précédent dépose : sinon la
    chaîne décrit un voyage que personne ne prend.

    Toujours vrai aujourd'hui (chaque chaîne mesurée vient d'UN itinéraire
    réel) — mais `_is_chain_segment` est un filtre purement STRUCTUREL (une
    forme de liste), pas sémantique : rien ne l'empêche en principe de
    matcher une liste sans rapport ailleurs dans le blob. Ce garde-fou
    rejette alors la chaîne plutôt que d'épingler un trajet fictif, qui est
    précisément la classe d'erreur que toute cette fonctionnalité existe à
    éviter.
    """
    return all(
        segments[i].to_iata == segments[i + 1].from_iata
        for i in range(len(segments) - 1)
    )


def _layover_iatas(segments: tuple[SegmentRef, ...]) -> tuple[str, ...]:
    """IATA des escales d'une chaîne : les arrivées intermédiaires.

    Un vol direct rend `()`, une escale `('BOG',)`, deux `('YUL', 'MIA')` —
    exactement ce que `utils.extract_layover_codes` lit dans la cellule
    `.BbR8Ec` de la ligne affichée. C'est ce qui permet de rapprocher les
    deux côtés.
    """
    return tuple(segment.to_iata for segment in segments[:-1])


def chain_key(
    first: SegmentRef, layovers: Sequence[str],
) -> tuple[str, str, str, str, tuple[str, ...]]:
    """Clé d'une chaîne dans l'index : premier segment ET suite des escales.

    La suite des escales n'est pas décorative. Sans elle, la clé est le
    premier segment seul — et MESURÉ sur deux captures CDG→LIM, deux
    itinéraires distincts peuvent le partager : `CDG-BCN VY8061` continue
    tantôt en `BCN-LIM LL2611`, tantôt en `BCN-LIM IB2611`. La clé ne les
    distinguait pas, donc une ligne affichée pouvait recevoir la mauvaise
    continuation — et `is_pinnable` ne pouvait rien y voir, l'intrus étant
    un itinéraire Google réel, donc auto-cohérent.

    Le côté « ligne affichée » passe `extract_layover_codes`, qui ne lève
    jamais et rend `[]` sur un format inconnu. Une escale illisible produit
    donc la clé d'un direct : au pire la recherche échoue et la ligne garde
    son seul premier segment, jamais un épinglage faux. Et si une chaîne
    directe portait par hasard le même premier segment, `is_pinnable` la
    rejetterait de toute façon, puisqu'elle ne couvrirait pas le tronçon.
    """
    return (
        first.from_iata, first.to_iata, first.carrier, first.number,
        tuple(layovers),
    )


# Drapeaux propres au blob ds:1 — jamais partagés avec
# `_segment_exception_warned` / `_segment_mismatch_warned` de
# `fast_flights_patch.py`, qui couvrent l'EXTRACTION PAR LIGNE (le premier
# segment, via `parse_segment_refs`), pas le blob ds:1 lui-même. Cinq causes
# distinctes de dégradation, cinq drapeaux distincts, chacun averti une
# seule fois par process : « aucune dégradation silencieuse » exige qu'elles
# restent discernables les unes des autres, pas seulement du silence.
# Les trois premiers appartiennent à `parse_segment_index` (le corps de ce qui
# fut `parse_segment_chains`) ; le dernier, `_chain_facts_warned`, aussi à
# `parse_segment_index` (lecture des faits d'une chaîne).
_chain_blob_warned = False
_chain_dropped_warned = False
_chain_collision_warned = False
_chain_facts_warned = False


@dataclass(frozen=True)
class ChainIndex:
    """Identités et faits d'une page, indexés par la même clé.

    Deux dictionnaires plutôt qu'un seul de couples : les identités ont des
    consommateurs qui n'ont que faire des faits (`build_tfs`, `is_pinnable`,
    le cache), et les faire voyager ensemble obligerait chacun à déballer ce
    qu'il ignore.
    """
    refs: dict[tuple[str, str, str, str, tuple[str, ...]],
               tuple[SegmentRef, ...]]
    facts: dict[tuple[str, str, str, str, tuple[str, ...]],
                tuple[SegmentFacts, ...]]


def chaines_candidates(
    index: "ChainIndex", premier: SegmentRef,
) -> tuple[tuple[SegmentRef, ...], ...]:
    """Les chaînes du blob qui partagent ce premier segment.

    Extraite de `resoudre_chaine`, son seul consommateur depuis le retrait du
    filet de résolution (2026-11-07). Reste séparée parce qu'elle sépare deux
    questions — QUELS candidats, puis LEQUEL — et que les mélanger avait
    produit une autorité d'appariement implicite.

    La signature ignore la DATE : deux itinéraires du même vol le même jour
    partagent tout le reste, et c'est la paire (transporteur, numéro) qui
    identifie le vol.
    """
    signature = (premier.from_iata, premier.to_iata,
                 premier.carrier, premier.number)
    return tuple(v for k, v in index.refs.items() if k[:4] == signature)


def resoudre_chaine(
    index: "ChainIndex", premier: SegmentRef, escales: Sequence[str],
) -> tuple[tuple[SegmentRef, ...] | None, str | None]:
    """La chaîne complète d'un itinéraire, et pourquoi si on ne l'a pas.

    Trois temps, du plus sûr au plus coûteux :

    1. **Un seul candidat** partageant ce premier segment → on le prend,
       sans lire aucune escale. C'est le cas majoritaire, et c'est lui qui
       corrige les 515 vols dont les escales étaient illisibles — ainsi
       que les 74 allers aller-retour sur 176 qui en découlaient.
    2. **Plusieurs candidats** → on départage sur les escales. L'ambiguïté
       est réelle et mesurée : `CDG-BCN VY8061` continue tantôt en
       `BCN-LIM LL2611`, tantôt en `BCN-LIM IB2611`.
    3. **Ambiguïté non tranchée, ou aucun candidat** → on rend la cause.
       Choisir au hasard produirait un prix JUSTE sur un itinéraire FAUX,
       l'erreur la plus coûteuse ici puisqu'elle est invisible : rien dans
       la sortie ne dirait que le prix appartient à un autre vol.

    Rend `(chaîne, None)` en cas de succès, `(None, "ambigue")` ou
    `(None, "absente")` sinon.
    """
    candidats = list(chaines_candidates(index, premier))
    if not candidats:
        return None, "absente"
    if len(candidats) == 1:
        return candidats[0], None
    exacte = index.refs.get(chain_key(premier, escales))
    if exacte is not None:
        return exacte, None
    return None, "ambigue"


def parse_segment_chains(
    html: str,
) -> dict[tuple[str, str, str, str, tuple[str, ...]], tuple[SegmentRef, ...]]:
    """Identités seules. Conservée pour ses appelants, qui n'ont pas besoin
    des faits : `parse_segment_index`, que `fast_flights_patch.extract_segments_from_html` utilise désormais à sa place et
    `parse_itinerary_rows` n'épinglent que des identités."""
    return parse_segment_index(html).refs


def parse_segment_index(html: str) -> ChainIndex:
    """Chaînes de vol complètes, lues dans le blob `AF_initDataCallback`
    (`key: 'ds:1'`) d'une page de résultats.

    Complète `parse_segment_refs` plutôt que la remplacer : celle-ci reste le
    lecteur par ligne, qui n'expose que le PREMIER segment d'un tronçon. Le
    blob `ds:1`, lui, porte la chaîne ENTIÈRE de chaque itinéraire que Google
    a évalué — y compris des itinéraires qui ne correspondent à AUCUNE ligne
    affichée (mesuré : 10 chaînes dans le blob pour 4 lignes affichées sur la
    fixture). On indexe donc par le premier segment de chaque chaîne ; c'est
    à l'appelant (`extract_segments_from_html`) de n'en garder que les clés
    qui correspondent à une ligne réellement affichée.

    Rend un dict VIDE dans deux situations très différentes, volontairement
    distinguées par le code ci-dessous (fix round 1, suite à revue) :

    1. Le blob `ds:1` est simplement ABSENT de la page (ex. une page de
       panneau de réservation plutôt qu'une page de résultats) : cas BÉNIN
       et fréquent, silence légitime — c'est le SEUL cas qui ne journalise
       rien.
    2. Le blob est PRÉSENT mais illisible (`data:` absent, crochets
       déséquilibrés, JSON invalide) : dérive de format réelle côté Google,
       et donc avertie (une fois par process) plutôt que tue. Avant ce fix,
       ces deux cas rendaient `{}` de façon indiscernable, et une boucle
       `for chain in chains` logée dans le MÊME `try` qu'`_extract_ds1_payload`
       laissait une seule chaîne mal formée vider l'index ENTIER de la page
       plutôt que de ne perdre que cette chaîne-là.

    Dans tous les cas, l'appelant retombe sur le segment unique déjà lu par
    `parse_segment_refs`, comportement déjà correct pour un vol direct.
    """
    global _chain_blob_warned, _chain_dropped_warned, _chain_collision_warned
    global _chain_facts_warned

    # Seul cas bénin : vérifié AVANT tout travail risqué, pour router vers le
    # silence sans jamais passer par une exception qu'il faudrait ensuite
    # distinguer des vraies dérives de format par le texte du message.
    if _DS1_KEY_RE.search(html) is None:
        return ChainIndex(refs={}, facts={})

    try:
        payload = _extract_ds1_payload(html)
        # `_walk_chains` est DANS ce `try`, et non après : elle est récursive,
        # donc susceptible de lever (RecursionError sur une imbrication
        # pathologique). La laisser s'échapper rendrait la main au filet
        # attrape-tout de `fast_flights_patch.extract_segments_from_html`, qui
        # vide les segments de TOUTES les lignes de la page — y compris les
        # vols directs, dont le segment unique est pourtant déjà lu par
        # `parse_segment_refs`. C'est exactement le rayon d'action que cette
        # fonction existe pour borner.
        chains = _walk_chains(payload)
    except Exception as e:
        if not _chain_blob_warned:
            _chain_blob_warned = True
            print(
                f"⚠️  parse_segment_chains : blob ds:1 présent mais illisible "
                f"({type(e).__name__}: {e}) — correspondances non épinglées "
                f"pour cette page, parse_segment_refs reste le repli "
                f"(avertissement unique par process)."
            )
        return ChainIndex(refs={}, facts={})

    refs: dict[
        tuple[str, str, str, str, tuple[str, ...]], tuple[SegmentRef, ...]
    ] = {}
    facts: dict[
        tuple[str, str, str, str, tuple[str, ...]], tuple[SegmentFacts, ...]
    ] = {}
    dropped = 0
    for chain in chains:
        # Isolé PAR CHAÎNE : une forme inattendue (`_segment_from_chain_node`)
        # ou une non-contiguïté ne doit dégrader QUE cette chaîne, jamais les
        # autres chaînes — déjà valides — de la même page.
        try:
            segments = tuple(_segment_from_chain_node(seg) for seg in chain)
            if not _is_contiguous(segments):
                raise ValueError(
                    f"chaîne non contiguë {segments[0].from_iata}→"
                    f"{segments[-1].to_iata}"
                )
        except Exception:
            dropped += 1
            continue

        key = chain_key(segments[0], _layover_iatas(segments))
        if key in refs:
            # La clé porte maintenant la suite des escales (cf. `chain_key`),
            # ce qui écarte la collision qui se produisait en production :
            # `CDG-BCN VY8061 + BCN-LIM LL2611` contre
            # `… + BCN-LIM IB2611` se distinguaient déjà par leur
            # continuation, mais pas par leur clé.
            #
            # Cette garde reste nécessaire pour ce qu'elle n'écarte pas : deux
            # chaînes de MÊME premier segment ET mêmes escales, qui ne
            # diffèrent que par un numéro de vol intermédiaire — les jumelles
            # code-share en sont le cas type. Garder la première plutôt que
            # d'écraser en silence : rien ne dit que les deux variantes sont
            # réservables à l'identique, et `is_pinnable` ne peut pas s'en
            # apercevoir (l'intrus est un itinéraire Google réel, donc
            # auto-cohérent).
            if not _chain_collision_warned:
                _chain_collision_warned = True
                print(
                    f"⚠️  parse_segment_chains : clé en double {key} — "
                    f"nouvelle chaîne ignorée, la première conservée "
                    f"(avertissement unique par process)."
                )
            continue

        # Les faits ne doivent JAMAIS coûter une identité : une levée ici est
        # une perte d'affichage, alors qu'écarter la chaîne serait une perte
        # de prix d'agence. Ce `try` est la contrainte dure de la spec (§4.3),
        # et `test_a_failure_to_read_facts_never_costs_an_identity` est ce qui
        # la rend vraie plutôt qu'intentionnelle.
        try:
            facts_for_chain = tuple(_facts_from_chain_node(n) for n in chain)
        except Exception:
            facts_for_chain = tuple(SegmentFacts() for _ in chain)
            if not _chain_facts_warned:
                _chain_facts_warned = True
                print(
                    f"⚠️  parse_segment_index : lecture des faits en échec pour "
                    f"{key} — identité conservée, faits vides, la frise "
                    f"dégradera champ par champ "
                    f"(avertissement unique par process)."
                )
        refs[key] = segments
        facts[key] = facts_for_chain

    if dropped and not _chain_dropped_warned:
        _chain_dropped_warned = True
        print(
            f"⚠️  parse_segment_chains : chains-dropped:{dropped}/{len(chains)} "
            f"— segment de forme inattendue ou chaîne non contiguë, ignorée(s) "
            f"individuellement ; les autres chaînes de cette page restent "
            f"exploitables (avertissement unique par process)."
        )
    return ChainIndex(refs=refs, facts=facts)


@dataclass(frozen=True)
class TfsLeg:
    """Un tronçon. `segments` vide = tronçon non épinglé (recherche)."""
    date: str
    from_iata: str
    to_iata: str
    segments: tuple[SegmentRef, ...] = ()


_TRIP_CODES = {"round-trip": 1, "one-way": 2}

# « Pas de prix maximum » : -1 signé sur 64 bits. Encodé sur 9 octets (int64
# max) au lieu de 10, la page de réservation se charge, reste VIDE, et ne dit
# rien. Cf. test_no_max_price_varint_is_ten_bytes.
_NO_MAX_PRICE = (1 << 64) - 1


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _tag(field: int, wire: int) -> bytes:
    return _varint((field << 3) | wire)


def _vfield(field: int, value: int) -> bytes:
    return _tag(field, 0) + _varint(value)


def _sfield(field: int, payload: bytes | str) -> bytes:
    raw = payload.encode() if isinstance(payload, str) else payload
    return _tag(field, 2) + _varint(len(raw)) + raw


def _encode_segment(seg: SegmentRef) -> bytes:
    return (
        _sfield(1, seg.from_iata)
        + _sfield(2, seg.date)
        + _sfield(3, seg.to_iata)
        + _sfield(5, seg.carrier)
        + _sfield(6, seg.number)
    )


def _encode_airport(iata: str) -> bytes:
    # type=1 : code IATA. type=2 attendrait un identifiant Knowledge-Graph
    # (« /m/056_y »), qui désigne la VILLE et non l'aéroport — inutilisable ici.
    return _vfield(1, 1) + _sfield(2, iata)


def _encode_leg(leg: TfsLeg) -> bytes:
    out = _sfield(2, leg.date)
    for seg in leg.segments:
        out += _sfield(4, _encode_segment(seg))
    return (
        out
        + _sfield(13, _encode_airport(leg.from_iata))
        + _sfield(14, _encode_airport(leg.to_iata))
    )


@dataclass(frozen=True)
class BookingOption:
    """Une ligne du panneau : qui vend, à quel prix."""
    vendor: str
    price: float
    is_airline: bool


# `div.AovMJd` colle le préfixe de locale, le nom et le tag « Airline » dans un
# seul nœud texte : « Book with Plus UltraAirline ». Le `.+?` non gourmand
# laisse le groupe optionnel capter le tag quand il est là.
_VENDOR_LABEL_RE = re.compile(r"^Book with (.+?)(Airline)?$")

# Les prix en-US portent une virgule de milliers : « €1,036 ».
_PRICE_RE = re.compile(r"€\s?([\d,]+)")


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


#: Le gabarit riche colle au nom du vendeur le libellé self-transfer ET le
#: texte entier de sa boîte de dialogue. Mesuré le 2026-10-10 :
#: « Book with eSkySeparate tickets booked togetherClose dialogThis trip
#: includes tickets from multiple airlines. Missed connections may be
#: protected by the booking provider. » — 160 caractères pour un vendeur qui
#: s'appelle « eSky ». En-US comme `_VENDOR_LABEL_RE`, et pour la même
#: raison : c'est la locale qu'on demande.
_SELF_TRANSFER_MARK = "Separate tickets booked together"

_panel_self_transfer_warned = False


def _warn_panel_self_transfer() -> None:
    """Annonce qu'une ligne « billets séparés » a été aplatie en vendeur ordinaire.

    Le gabarit riche expose des offres self-transfer dans le panneau, ce que
    le gabarit pauvre ne faisait jamais — Google les y nomme lui-même
    « Separate tickets booked together ». `BookingOption` ne modélise pas
    cette nature : la ligne est donc retenue comme un vendeur comme un autre.

    Le prix est juste et l'offre est réservable, donc la retenir vaut mieux
    que l'écarter. Mais une offre à billets séparés ne porte pas les mêmes
    garanties de correspondance qu'un billet unique, et confondre les deux
    dans un classement est une décision qui n'a jamais été prise. D'où cet
    avertissement, unique par process, en attendant que le champ existe.
    """
    global _panel_self_transfer_warned
    if _panel_self_transfer_warned:
        return
    _panel_self_transfer_warned = True
    print("ℹ️  panel:self-transfer — le panneau porte une offre à billets "
          "séparés, retenue comme un vendeur ordinaire : son prix est juste "
          "mais ses garanties de correspondance diffèrent, et "
          "`BookingOption` ne les distingue pas encore (information unique "
          "par process).")


def _nom_vendeur(brut: str) -> str:
    """Le nom du vendeur seul, sans le libellé self-transfer ni sa dialogue.

    `_VENDOR_LABEL_RE` capture jusqu'à la fin du nœud : son `.+?` est non
    gourmand mais l'ancre `$` le force quand même à tout avaler. La paresse
    ne borne rien ici — c'est l'appelant qui doit couper.
    """
    nom, marque, _ = brut.strip().partition(_SELF_TRANSFER_MARK)
    if marque:
        _warn_panel_self_transfer()
    return nom.strip()


def parse_booking_options(html: str) -> tuple[BookingOption, ...]:
    """Les vendeurs du panneau, dans l'ordre où Google les classe.

    L'ordre est conservé parce qu'il porte une information (Google le
    documente sous « How options are ranked »), mais le prix retenu par le
    classement est le MINIMUM, pas le premier : la première ligne est la
    compagnie, et c'est généralement la plus chère.

    Balaie TOUT le document, pas un seul conteneur. Le panneau réel porte
    DEUX blocs de vendeurs (5 + 8 lignes mesurées le 2026-10-10), et le
    second contient des OTAs aux prix voisins du meilleur mais à la
    réputation différente — un arbitrage qui appartient à l'utilisateur,
    donc une liste qu'on n'a pas le droit de tronquer.
    """
    options: list[BookingOption] = []
    for row in LexborHTMLParser(html).css("div.gN1nAc"):
        label_node = row.css_first("div.AovMJd")
        if label_node is None:
            continue
        label = _collapse(label_node.text())
        match = _VENDOR_LABEL_RE.match(label)
        if match is None:
            continue
        price_match = _PRICE_RE.search(_collapse(row.text()))
        if price_match is None:
            continue
        options.append(BookingOption(
            vendor=_nom_vendeur(match.group(1)),
            price=float(price_match.group(1).replace(",", "")),
            is_airline=match.group(2) is not None,
        ))
    return tuple(options)


#: Valeur d'une franchise non déterminée. Distincte de 0, qui signifie
#: « explicitement exclu » et donc pénalisable.
BAGGAGE_UNKNOWN = -1


@dataclass(frozen=True)
class BaggageAllowance:
    """Franchise de l'ITINÉRAIRE — Google écrit « valables pour tout le voyage ».

    `-1` (BAGGAGE_UNKNOWN) = non déterminé, et donc jamais pénalisé.
    """
    carry_on: int
    checked: int
    raw: str


# « 1 free carry-on » : un cardinal.
_CARRY_ON_RE = re.compile(r"(\d+) free carry-on", re.IGNORECASE)
# « 1st checked bag free » : un ordinal. `.search()` rend le PREMIER motif
# trouvé dans le texte, PAS le plus haut ordinal déclaré gratuit — un tarif
# qui écrirait « 1st checked bag free, 2nd checked bag free » (deux soutes
# gratuites) lirait ici `checked=1`, pas 2.
# NE PAS « corriger » en balayant tous les motifs pour en prendre le max()
# sans décision explicite du propriétaire : c'est un changement de sens sur
# une donnée déjà persistée (`baggage_detail`, CSV), pas une correction de
# bug. Aujourd'hui il serait d'ailleurs sans effet observable — aucun
# appelant ne distingue 1 de 2 soutes gratuites, ni `compute_baggage_penalty`
# (ne teste que `checked == 0`) ni le badge bagage de reporting.py:183-188
# (piloté sur `baggage_penalty`, pas sur la valeur exacte de `checked`).
_CHECKED_RE = re.compile(r"(\d+)(?:st|nd|rd|th) checked bag free", re.IGNORECASE)
# Motif d'EXCLUSION, capturé en direct sur CDG→BCN (Air France, tarif de
# base — cf. booking_panel_no_checked_bag.html) : « 1st checked bag available
# for a fee ». Distinct du motif d'inclusion ci-dessus (« free » n'y apparaît
# jamais) : « 0 » se paie, « -1 » s'ignore, et les confondre reviendrait soit
# à inventer un coût, soit à taire une donnée.
_NO_CHECKED_RE = re.compile(r"checked bag available for a fee", re.IGNORECASE)
# Motif d'EXCLUSION du cabine, capturé sur la même page que celui de la soute
# (cf. booking_panel_no_checked_bag.html) : « 1 carry-on bag available for a
# fee ». Distinct du motif d'inclusion `(\d+) free carry-on` — aucun
# chevauchement lexical, donc aucune ambiguïté entre 0 et -1.
_NO_CARRY_ON_RE = re.compile(r"carry-on bag available for a fee", re.IGNORECASE)
# Deuxième formulation d'EXCLUSION de la soute, capturée en direct sur
# CDG→BOG→LIM (Avianca, aller du 2027-04-28 — cf.
# booking_panel_no_checked_bags_plain.html) : « No checked bags ». Elle ne
# partage aucun mot avec `_NO_CHECKED_RE`, d'où un motif séparé plutôt qu'une
# alternance : chacun garde sa provenance et son cas de test.
#
# PAS de `\b` après « bags » : le DOM rend les mentions collées
# (« 1 free carry-onNo checked bagsFare non-refundable… »), donc « bagsF » n'a
# aucune frontière de mot et le motif ne matcherait jamais sur la vraie page.
#
# Sans ce motif, ce tarif rendait `checked = -1` (inconnu), donc AUCUNE
# pénalité de soute — mesuré sur un run réel en mode « checked » : une offre
# annonçant explicitement l'absence de soute se classait comme si elle en
# incluait une.
_NO_CHECKED_PLAIN_RE = re.compile(r"no checked bags?", re.IGNORECASE)


def parse_baggage(html: str) -> BaggageAllowance:
    """Franchise lue dans `div.DGndNd`.

    Fonction pure : elle ne journalise rien. Quand elle rend `-1`, l'appelant
    doit avertir en citant `raw` — sans quoi un changement de formulation côté
    Google passerait inaperçu.
    """
    node = LexborHTMLParser(html).css_first("div.DGndNd")
    if node is None:
        return BaggageAllowance(
            carry_on=BAGGAGE_UNKNOWN, checked=BAGGAGE_UNKNOWN, raw=""
        )

    raw = _collapse(node.text())
    carry_on = _CARRY_ON_RE.search(raw)
    checked = _CHECKED_RE.search(raw)
    # L'inclusion prime sur l'exclusion : un bloc qui mentionne un bagage
    # gratuit ET un bagage payant (p. ex. 1er gratuit, 2e payant) décrit une
    # franchise réelle, pas une exclusion totale.
    if carry_on:
        carry_on_count = int(carry_on.group(1))
    elif _NO_CARRY_ON_RE.search(raw):
        carry_on_count = 0
    else:
        carry_on_count = BAGGAGE_UNKNOWN
    if checked:
        checked_count = int(checked.group(1))
    elif _NO_CHECKED_RE.search(raw) or _NO_CHECKED_PLAIN_RE.search(raw):
        checked_count = 0
    else:
        checked_count = BAGGAGE_UNKNOWN
    return BaggageAllowance(
        carry_on=carry_on_count,
        checked=checked_count,
        raw=raw,
    )


#: Marque la ligne de la compagnie dans `booking_options`. Sans elle,
#: `is_airline` se perdrait à la relecture et la compagnie passerait pour une OTA.
_AIRLINE_MARK = "*"
_VENDOR_SEP = ";"
_TICKET_SEP = " | "


def format_booking_options(tickets: Sequence[Sequence[BookingOption]]) -> str:
    """Sérialise les vendeurs de plusieurs billets en un champ CSV.

    Les prix du panneau sont des euros entiers (le parseur ne capte pas de
    décimales), donc `:.0f` est sans perte.
    """
    def one(option: BookingOption) -> str:
        mark = _AIRLINE_MARK if option.is_airline else ""
        return f"{mark}{option.vendor}:{option.price:.0f}"

    return _TICKET_SEP.join(
        _VENDOR_SEP.join(one(option) for option in ticket) for ticket in tickets
    )


def parse_booking_options_field(raw: str) -> tuple[tuple[BookingOption, ...], ...]:
    """Inverse de `format_booking_options`. Testé en round-trip."""
    if not raw:
        return ()

    tickets: list[tuple[BookingOption, ...]] = []
    for chunk in raw.split(_TICKET_SEP):
        options: list[BookingOption] = []
        for item in chunk.split(_VENDOR_SEP):
            if not item:
                continue
            # rpartition : le prix est à droite, et un nom de vendeur pourrait
            # théoriquement contenir « : ».
            vendor, _, price = item.rpartition(":")
            is_airline = vendor.startswith(_AIRLINE_MARK)
            options.append(BookingOption(
                vendor=vendor[len(_AIRLINE_MARK):] if is_airline else vendor,
                price=float(price),
                is_airline=is_airline,
            ))
        tickets.append(tuple(options))
    return tuple(tickets)


_LEG_SEP = ","
# Troisième niveau, sous les tronçons : les segments d'UN MÊME tronçon à
# escale (ex. CDG-AMS-AF-1340 + AMS-LIM-KL-743). Introduit avec les
# correspondances épinglables — avant, un tronçon ne portait jamais plus d'un
# segment, donc ce niveau n'existait pas. Rétrocompatible par construction :
# un ancien champ sans « + » relit chacun de ses « , » comme un tronçon à un
# seul segment, exactement comme avant (cf. test de rétrocompatibilité).
_SEGMENT_SEP = "+"


def format_segment_refs(tickets: Sequence[Sequence[TfsLeg]]) -> str:
    """Sérialise des billets de tronçons en reprenant le format de Google.

    Trois niveaux de séparateur, du plus large au plus fin : billets
    (" | "), tronçons d'un même billet (","), segments d'un même tronçon
    ("+") — ce dernier niveau n'apparaît que sur un tronçon à escale. La
    signature prend des `TfsLeg` (pas des `SegmentRef` nus) pour que
    l'imbrication billets→tronçons→segments soit visible à l'appel, et
    sérialise TOUS les segments de chaque tronçon — plus seulement le
    premier, limite d'avant les correspondances épinglables.
    """
    def one_segment(s: SegmentRef) -> str:
        return (
            f"{s.from_iata}-{s.to_iata}-{s.carrier}-{s.number}"
            f"-{s.date.replace('-', '')}"
        )

    return _TICKET_SEP.join(
        _LEG_SEP.join(
            _SEGMENT_SEP.join(one_segment(s) for s in leg.segments)
            for leg in ticket
        )
        for ticket in tickets
    )


def identity_key(ref: SegmentRef) -> str:
    """Texte d'identité d'un segment, celui-là même que `format_segment_refs`
    écrit pour chaque segment. Sert de clé aux faits, pour que la relecture
    les retrouve sans dépendre de l'ordre."""
    return (
        f"{ref.from_iata}-{ref.to_iata}-{ref.carrier}-{ref.number}"
        f"-{ref.date.replace('-', '')}"
    )


def format_segment_facts(facts_by_identity: dict[str, SegmentFacts]) -> str:
    """Sérialise les faits en JSON, indexés par identité.

    JSON et non le format « - » du champ `segments` : un appareil
    (« Boeing 737MAX 8 ») porte des espaces et des chiffres, et le format à
    trois niveaux joint ses valeurs par « - ». L'échappement qu'il faudrait
    inventer tomberait sur le chemin de l'épinglage, qui porte le prix
    réservable.
    """
    if not facts_by_identity:
        return ""

    def one(f: SegmentFacts) -> dict:
        return {
            "dep_time": list(f.dep_time) if f.dep_time else None,
            "arr_time": list(f.arr_time) if f.arr_time else None,
            "dep_date": f.dep_date,
            "arr_date": f.arr_date,
            "duration_min": f.duration_min,
            "aircraft": f.aircraft,
            "operating_name": f.operating_carrier_name,
            "cabin": f.cabin_code,
            "codeshare": [identity_key(r) for r in f.codeshare_numbers],
            "carrier_name": f.carrier_name,
            "from_airport": f.from_airport,
            "to_airport": f.to_airport,
            "legroom": f.legroom,
            "co2_grams": f.co2_grams,
            "layover_after_min": f.layover_after_min,
        }

    return json.dumps(
        {k: one(v) for k, v in facts_by_identity.items()},
        ensure_ascii=False, separators=(",", ":"),
    )


def _ref_from_identity_key(key: str) -> SegmentRef | None:
    """Inverse d'`identity_key`. None sur une forme inattendue."""
    parts = key.split("-")
    if len(parts) != 5 or len(parts[4]) != 8:
        return None
    frm, to, carrier, number, ymd = parts
    return SegmentRef(
        from_iata=frm, to_iata=to, carrier=carrier, number=number,
        date=f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}",
    )


def parse_segment_facts_field(raw: str) -> dict[str, SegmentFacts]:
    """Inverse de `format_segment_facts`.

    Une entrée illisible est ignorée, jamais fatale : les faits sont
    décoratifs, et une colonne abîmée ne doit pas empêcher de relire une
    offre dont l'identité, elle, est intacte.
    """
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    if not isinstance(payload, dict):
        return {}

    out: dict[str, SegmentFacts] = {}
    for key, d in payload.items():
        if not isinstance(d, dict):
            continue
        dep, arr = d.get("dep_time"), d.get("arr_time")
        cs = d.get("codeshare")
        out[key] = SegmentFacts(
            dep_time=tuple(dep) if isinstance(dep, list) and len(dep) == 2 else None,
            arr_time=tuple(arr) if isinstance(arr, list) and len(arr) == 2 else None,
            dep_date=d.get("dep_date"),
            arr_date=d.get("arr_date"),
            duration_min=d.get("duration_min"),
            aircraft=d.get("aircraft"),
            operating_carrier_name=d.get("operating_name"),
            cabin_code=d.get("cabin"),
            codeshare_numbers=tuple(
                _ref_from_identity_key(k) for k in (cs or [])
                if isinstance(k, str)),
            carrier_name=d.get("carrier_name"),
            from_airport=d.get("from_airport"),
            to_airport=d.get("to_airport"),
            legroom=d.get("legroom"),
            co2_grams=d.get("co2_grams"),
            layover_after_min=d.get("layover_after_min"),
        )
    return out


def parse_segment_refs_field(
    raw: str,
) -> tuple[tuple[tuple[SegmentRef, ...], ...], ...]:
    """Inverse de `format_segment_refs` : billets de tronçons de segments.

    Rétrocompatible sans effort particulier : un champ écrit avant le niveau
    « + » n'en porte aucun, donc chacun de ses « , » se relit comme un
    tronçon à un seul segment — exactement le comportement d'avant (cf.
    `test_the_old_two_level_format_still_reads_as_single_segment_legs`).
    Testé en round-trip.
    """
    if not raw:
        return ()

    tickets: list[tuple[tuple[SegmentRef, ...], ...]] = []
    for ticket_chunk in raw.split(_TICKET_SEP):
        legs: list[tuple[SegmentRef, ...]] = []
        for leg_chunk in ticket_chunk.split(_LEG_SEP):
            if not leg_chunk:
                continue
            segments: list[SegmentRef] = []
            for item in leg_chunk.split(_SEGMENT_SEP):
                frm, to, carrier, number, yyyymmdd = item.split("-")
                segments.append(SegmentRef(
                    from_iata=frm, to_iata=to, carrier=carrier, number=number,
                    date=f"{yyyymmdd[:4]}-{yyyymmdd[4:6]}-{yyyymmdd[6:]}",
                ))
            legs.append(tuple(segments))
        tickets.append(tuple(legs))
    return tuple(tickets)


def build_tfs(legs: Sequence[TfsLeg], *, trip: str) -> str:
    """Encode le paramètre `tfs` d'une URL Google Flights (base64 URL-safe)."""
    if trip not in _TRIP_CODES:
        raise ValueError(
            f"trip inconnu : {trip!r} (attendu l'un de {sorted(_TRIP_CODES)})"
        )
    if not legs:
        raise ValueError("au moins un tronçon est requis")

    out = _vfield(1, 28) + _vfield(2, 2)
    for leg in legs:
        out += _sfield(3, _encode_leg(leg))
    out += _vfield(8, 1)                                # 1 adulte
    out += _vfield(9, 1)                                # economy
    out += _vfield(14, 1)
    out += _sfield(16, _vfield(1, _NO_MAX_PRICE))
    out += _vfield(19, _TRIP_CODES[trip])
    return base64.urlsafe_b64encode(out).decode().rstrip("=")


_BOOKING_ENDPOINT = "https://www.google.com/travel/flights/booking"
_SEARCH_ENDPOINT = "https://www.google.com/travel/flights/search"

#: Le panneau est peuplé quand au moins une ligne vendeur existe. Mesuré
#: jusqu'à 12 s après l'arrivée sur /booking : attendre ce sélecteur plutôt
#: que dormir est ce qui avait fait passer la fiabilité de 2/9 à 8/9.
#:
#: MESURÉ le 2026-10-10 : l'ancêtre `div.UUyzUc` a été RETIRÉ parce qu'il
#: n'existe pas sur tous les gabarits. Google sert la même classe de ligne
#: (`div.gN1nAc`) sous des parents différents — `div.UUyzUc` sur le gabarit
#: qu'on reçoit, `.AnvSgb` et `.VUq8W` sur celui à 13 vendeurs observé dans
#: un Firefox système, où `document.querySelector("div.UUyzUc")` rend
#: `null`. Avec l'ancêtre, ce gabarit-là faisait expirer l'attente sur une
#: page qui portait pourtant treize lignes, puis rendait 0 option : une
#: panne totale, muette, et qu'on aurait cherchée du côté du réseau.
PANEL_READY = "div.gN1nAc"
ROWS_READY = "li.pIav2d"

#: MESURÉ le 2026-10-10, 16 passes sur 4 routes (BRU/CDG/ORY/MAD → LIM) :
#: quand le panneau arrive, il arrive en 1,0 à 6,4 s. 12 s est donc le DOUBLE
#: du pire succès observé.
#:
#: Les 30 s précédentes n'achetaient rien. Aucun succès n'a jamais dépassé
#: 6,4 s, et deux passes laissées à 40 s n'ont rien rendu : 31 % des réponses
#: (5 sur 16) sont servies SANS la charge utile du panneau — 1,73-1,75 Mo
#: contre 1,83-1,93 Mo, sans recouvrement. Ce n'est pas un rendu lent, c'est
#: une autre réponse, et l'attendre plus longtemps ne la fait pas apparaître.
PANEL_WAIT_MS = 12000


def _url(endpoint: str, tfs: str, *, locale: str) -> str:
    return f"{endpoint}?tfs={tfs}&hl={locale}&gl=FR&curr=EUR"


def booking_url(tfs: str, *, locale: str) -> str:
    return _url(_BOOKING_ENDPOINT, tfs, locale=locale)


def search_url(tfs: str, *, locale: str) -> str:
    return _url(_SEARCH_ENDPOINT, tfs, locale=locale)


def offer_booking_url(offer, *, locale: str) -> str:
    """Lien Google Flights d'une offre. `""` si rien n'est épinglable.

    Trois cas, et la différence est visible par l'utilisateur :
      - aller ET retour épinglés  → page de RÉSERVATION, vendeurs listés
      - aller seul épinglé        → page de RÉSULTATS, retours à choisir
      - rien d'épinglable         → `""`, pas de bouton

    Une offre self-transfer demande un lien PAR BILLET : un seul lien ne
    peut pas décrire quatre réservations distinctes. `offer_booking_urls`
    ci-dessous les rend tous ; cette fonction rend le premier, pour les
    appelants qui n'en veulent qu'un.
    """
    urls = offer_booking_urls(offer, locale=locale)
    return urls[0] if urls else ""


def self_transfer_legs(
    offer, tickets: Sequence[Sequence[Sequence[SegmentRef]]],
) -> tuple[tuple[TfsLeg, ...], ...]:
    """Les BILLETS d'une offre self-transfer, ou `()` si la chaîne ne tient pas.

    Rend un groupe de tronçons par billet : un court-courrier en porte un,
    un long-courrier aller-retour en porte deux. Les extrémités de chaque
    tronçon sont celles de ses segments,
    donc c'est la CHAÎNE qui doit couvrir le voyage — contiguë, fermée sur
    l'aéroport de départ de l'offre, et passant par son aéroport d'arrivée.
    Une chaîne qui ne le fait pas décrit un AUTRE voyage : le tarifer ou
    en faire un lien afficherait le prix d'un voyage qui n'est pas celui classé.

    Garde unique, partagée par le chemin du lien (`offer_booking_urls`) et
    celui du prix (`tickets_for_offer`) : une garde réécrite d'un côté
    divergerait de l'autre, et c'est le classement qui serait faux.
    """
    # Un groupe de tronçons par BILLET, et TOUS les tronçons du billet.
    # Ne lire que `t[0]` perdait le retour d'un billet aller-retour : la
    # chaîne cessait d'être contiguë, la garde rendait `()`, et chaque
    # offre self-transfer se retrouvait sans lien de réservation ni remise
    # OTA. Le groupement est conservé parce que c'est lui qui dit ce qui
    # s'achète d'un bloc — un billet A/R se tarife en `round-trip`.
    billets = tuple(
        tuple(
            TfsLeg(date=tronc[0].date, from_iata=tronc[0].from_iata,
                   to_iata=tronc[-1].to_iata, segments=tronc)
            for tronc in t
        )
        for t in tickets
    )
    legs = tuple(leg for billet in billets for leg in billet)
    if not legs:
        return ()
    chained = all(a.to_iata == b.from_iata for a, b in zip(legs, legs[1:]))
    # `is_pinnable` ne peut rien dire ici : les extrémités d'un tronçon sont
    # dérivées de ses segments, donc vraies par construction. Ce qu'elle ne
    # voit pas, c'est un trou DANS un billet (CDG-MAD puis BCN-LIM).
    intact = all(
        a.to_iata == b.from_iata
        for l in legs for a, b in zip(l.segments, l.segments[1:])
    )
    spans = (legs[0].from_iata == offer.from_airport
             and legs[-1].to_iata == offer.from_airport
             and any(l.to_iata == offer.to_airport for l in legs))
    if not (chained and intact and spans):
        return ()
    return billets


def offer_booking_urls(offer, *, locale: str) -> tuple[str, ...]:
    """Un lien par billet. Vide si rien n'est épinglable.

    Les points extrêmes de l'aller et du retour sont ceux de l'OFFRE : déduits
    de leurs segments, `is_pinnable` serait vrai par construction et un
    `CDG-AMS` seul passerait pour un CDG→AMS complet. Seuls les billets
    self-transfer tirent les leurs de leurs segments (aucun champ de l'offre
    ne les porte) ; leur garde est alors la chaîne entière.
    """
    out_tickets = parse_segment_refs_field(offer.segments)
    if not out_tickets:
        return ()

    def leg_of(
        segments: tuple[SegmentRef, ...], from_iata: str, to_iata: str,
    ) -> TfsLeg:
        return TfsLeg(
            date=segments[0].date, from_iata=from_iata, to_iata=to_iata,
            segments=segments,
        )

    if offer.self_transfer:
        billets = self_transfer_legs(offer, out_tickets)
        if not billets:
            return ()
        # Un lien par BILLET, et le long-courrier s'ouvre en aller-retour :
        # le lier en deux allers simples afficherait deux fois la surtaxe
        # unidirectionnelle que ce montage existe pour éviter.
        return tuple(
            booking_url(
                build_tfs(list(billet),
                          trip="round-trip" if len(billet) > 1 else "one-way"),
                locale=locale)
            for billet in billets
        )

    outbound = leg_of(out_tickets[0][0], offer.from_airport, offer.to_airport)
    if not is_pinnable(outbound):
        return ()

    ret_tickets = parse_segment_refs_field(offer.segments_retour)
    if ret_tickets:
        inbound = leg_of(ret_tickets[0][0], offer.to_airport, offer.from_airport)
        if is_pinnable(inbound):
            return (booking_url(
                build_tfs([outbound, inbound], trip="round-trip"),
                locale=locale,
            ),)

    # Retour inconnu : on épingle l'aller et on laisse Google proposer les
    # retours. C'est l'état de connaissance réel, et le dire est plus utile
    # qu'un lien de réservation qui ne résoudrait rien.
    bare_return = TfsLeg(
        date=offer.retour_date, from_iata=offer.to_airport,
        to_iata=offer.from_airport,
    )
    return (search_url(
        build_tfs([outbound, bare_return], trip="round-trip"), locale=locale,
    ),)


class MemoPanneaux:
    """Ne pas relire, dans une même passe, un panneau déjà lu.

    La §11 de la spec le réclamait — « une passe d'analyse ne doit pas
    refetcher ce qu'elle vient de lire ». Mesuré le 2026-10-18 : **159
    lectures pour 93 URL distinctes**, soit 41 % de la charge en
    doublons, certaines URL demandées quatre fois. C'est structurel :
    les offres self-transfer se combinent depuis un même pool de
    tronçons, donc le même `tfs` revient parmi plusieurs offres.

    Le mémo retient la lecture **EN COURS**, pas seulement son résultat.
    Un mémo naïf — « si absent du dict, charger » — laisserait deux
    workers entrer ensemble avant que l'un ait écrit, et la charge
    resterait doublée précisément sur les URL les plus demandées, celles
    que plusieurs offres partagent.

    Un panneau illisible est mémorisé lui aussi : `fetch_panel_async`
    porte déjà sa propre reprise, donc redemander dans la même passe ne
    ferait que payer la charge une seconde fois. Une EXCEPTION, en
    revanche, n'est pas un résultat : la mémoriser ferait échouer toutes
    les offres partageant ce tronçon alors que la cause peut être
    transitoire.

    Le mémo ne survit pas à la passe : les prix bougent, et un cache
    inter-runs est une autre décision, avec sa propre péremption.
    """

    def __init__(self):
        self._en_cours: dict[str, "asyncio.Future"] = {}
        #: Combien de chargements le mémo a épargnés. Sans ce compte,
        #: l'économie reste invisible et personne ne saura si le
        #: mécanisme sert encore.
        self.lectures_evitees = 0

    async def obtenir(self, cle: str, charger):
        import asyncio

        attente = self._en_cours.get(cle)
        if attente is not None:
            self.lectures_evitees += 1
            return await asyncio.shield(attente)

        promesse = asyncio.get_running_loop().create_future()
        self._en_cours[cle] = promesse
        try:
            resultat = await charger()
        except BaseException as exc:
            # Pas un résultat : on libère la clé pour que l'appelant
            # suivant puisse réessayer.
            del self._en_cours[cle]
            promesse.set_exception(exc)
            # Personne n'attend forcément cette promesse ; sans cela
            # asyncio signalerait une exception jamais récupérée.
            promesse.exception()
            raise
        promesse.set_result(resultat)
        return resultat


def is_pinnable(leg: TfsLeg) -> bool:
    """Vrai si les segments couvrent le tronçon de bout en bout, sans trou.

    Google n'expose que le premier segment de chaque tronçon : un tronçon à
    escale est donc décrit partiellement. L'épingler produirait un itinéraire
    DIFFÉRENT de celui qu'on a classé, et donc un prix sans rapport. La v1
    refuse ces offres plutôt que de les enrichir faussement.
    """
    if not leg.segments:
        return False
    return (
        leg.segments[0].from_iata == leg.from_iata
        and leg.segments[-1].to_iata == leg.to_iata
        and _is_contiguous(leg.segments)
    )


#: Un horaire COMPLET tel que `span.eoY5cb` le porte : heure, « on », et
#: date courte — « 8:00 AM on Fri, Nov 20 ». C'est exactement le format
#: qu'attend `parse_time_str`, qui coupe sur « on ».
#:
#: On ne balaie PAS le texte du nœud à la recherche d'heures nues : Google
#: écrit chaque horaire trois fois (span visible, `role="text"`, span
#: caché), si bien qu'une extraction par indice positionnel prend deux
#: copies du départ et croit tenir l'arrivée. Mesuré sur
#: `google_flights_chains.html` : six horaires pour deux valeurs.
#:
#: Les `\s` sont obligatoires et non cosmétiques : Google sépare par U+202F
#: (fine insécable) et U+00A0 (insécable), que `strptime` refuse toutes
#: deux. D'où la normalisation à l'espace ordinaire au moment de la lecture.
_HORAIRE_RE = re.compile(r"\d{1,2}:\d{2}\s*(?:AM|PM)\s*on\s*\w{3},\s*\w{3}\s*\d{1,2}")


@dataclass(frozen=True)
class ItineraryRow:
    """Une ligne de résultats : son prix affiché et ses segments connus.

    `price` est `None` quand le texte du prix ne correspond pas au format
    attendu — p.ex. une capture fr-FR (« 681 € ») face au motif en-US. C'est
    une donnée absente, pas une donnée défavorable : `resolve_return_segments_async`
    décide de son importance selon qu'il y a ou non un choix à faire.
    """
    price: float | None
    segments: tuple[SegmentRef, ...]
    #: Départ et arrivée, COMPLETS et DATÉS — « 8:00 AM on Fri, Nov 20 » —
    #: normalisés à l'espace ordinaire pour que `strptime` les accepte.
    #:
    #: La DATE est load-bearing et non décorative : un long-courrier vers
    #: l'est atterrit le lendemain, donc reconstruire l'arrivée à partir de
    #: la date de départ produit une arrivée antérieure au départ — et une
    #: correspondance calculée à l'envers.
    #:
    #: `None` quand la ligne n'en porte pas deux de lisibles : c'est une
    #: donnée absente, pas une donnée défavorable, et l'appelant décide de
    #: son importance.
    depart_date_heure: str | None = None
    arrivee_date_heure: str | None = None


def parse_itinerary_rows(html: str) -> tuple[ItineraryRow, ...]:
    """Lignes d'une page de résultats, avec prix et segments.

    Sert à choisir le retour le moins cher après épinglage de l'aller.

    Chaque ligne rend sa chaîne COMPLÈTE quand le blob `ds:1` de la page en
    porte une qui lui correspond ; sinon elle garde son seul premier segment,
    comportement d'avant, toujours correct pour un vol direct.

    Sans ce rapprochement, un retour à escale était structurellement
    inépinglable : mesuré sur un run CDG→LIM, le tronçon `LIM→CDG` déclaré
    recevait `LIM→BOG AV52`, qu'`is_pinnable` rejetait à juste titre, et
    AUCUNE correspondance n'était jamais enrichie. La page de retours porte
    bien le blob — vérifié : `LIM-BOG AV52 + BOG-CDG AV54` y figure en
    entier, c'est-à-dire précisément la chaîne dont la troncature faisait
    échouer l'épinglage.
    """
    chains = parse_segment_chains(html)
    rows: list[ItineraryRow] = []
    for node in LexborHTMLParser(html).css("li.pIav2d"):
        price_node = node.css_first(".YMlIz.FpEdX")
        if price_node is None:
            continue
        match = _PRICE_RE.search(_collapse(price_node.text()))
        # Une capture fr-FR écrit « 681 € » (chiffres avant le symbole) : le
        # motif, calé sur l'en-US de Task 3, ne matche pas. On garde quand
        # même la ligne — c'est ses SEGMENTS qu'on veut — avec `price=None` :
        # une donnée absente ne doit pas se déguiser en donnée défavorable.
        price = (
            float(match.group(1).replace(",", ""))
            if match is not None else None
        )
        segments = parse_segment_refs(node.html or "")
        if segments:
            cell = node.css_first(".BbR8Ec")
            key = chain_key(
                segments[0], extract_layover_codes(cell.text() if cell else ""),
            )
            segments = chains.get(key, segments)
        # Lus dans les spans STRUCTURÉS et non dans le texte aplati : c'est
        # ce qui distingue le départ de l'arrivée, là où le texte du nœud
        # répète chaque horaire trois fois.
        horaires = []
        for span in node.css("span.eoY5cb"):
            # `split()` sur un str Python coupe sur TOUTE espace Unicode,
            # U+202F et U+00A0 comprises : c'est la normalisation.
            plat = " ".join((span.text() or "").split())
            trouve = _HORAIRE_RE.search(plat)
            if trouve:
                horaires.append(trouve.group(0))
        assez = len(horaires) >= 2
        rows.append(ItineraryRow(
            price=price, segments=segments,
            depart_date_heure=horaires[0] if assez else None,
            arrivee_date_heure=horaires[1] if assez else None,
        ))
    return tuple(rows)


@dataclass(frozen=True)
class BookingPanel:
    options: tuple[BookingOption, ...]
    baggage: BaggageAllowance

    @property
    def cheapest(self) -> BookingOption:
        """La ligne la moins chère — PAS la première, qui est la compagnie."""
        return min(self.options, key=lambda option: option.price)


@dataclass(frozen=True)
class PanelResult:
    """`stage` nomme l'étape atteinte : « ok » ou la cause de l'échec.

    Un `None` muet rendrait un échec indiagnosticable — c'est exactement le
    problème qu'avait le parcours par clics, qui échouait 1 fois sur 9 sans
    jamais dire où.
    """
    panel: BookingPanel | None
    stage: str


Fetcher = Callable[[str, str], Awaitable[str]]

#: Présent uniquement dans le HTML rendu par le mur de consentement RGPD de
#: Google — jamais sur une page de résultats ou de panneau normale.
_CONSENT_WALL_MARKER = "consent.google.com"


def diagnose_timeout(html: str) -> str:
    """Signal bon marché, capturé au moment d'un timeout d'attente de sélecteur.

    `panel:exception:TimeoutError` recouvre trois pannes aux réponses
    opposées : un blocage pour throttling (attendre), un rendu simplement
    lent (allonger le timeout), une dérive du schéma `tfs` (changer
    l'encodeur). Trois signaux bon marché — sans nouvelle requête — aident à
    les distinguer : le `<title>` de la page obtenue, la présence de
    `li.pIav2d` (une URL de réservation retombée sur une page de RÉSULTATS,
    signe que `tfs` a été mal compris), et la présence du mur de consentement
    RGPD (signe que les cookies injectés par `fetch_html_async` n'ont pas pris).
    """
    parser = LexborHTMLParser(html)
    title_node = parser.css_first("title")
    title = _collapse(title_node.text()) if title_node is not None else ""
    fell_back_to_results = parser.css_first(ROWS_READY) is not None
    consent_wall = _CONSENT_WALL_MARKER in html
    return (
        f"title={title!r} résultats={fell_back_to_results} "
        f"consentement={consent_wall}"
    )


async def _enrich_timeout_diagnostic(
    error: Exception, content: Callable[[], Awaitable[str]],
) -> None:
    """Enrichit `error` (un `TimeoutError`) d'un diagnostic, sans jamais le perdre.

    `content` (en pratique `page.content`) peut échouer lui-même si la page
    ou le contexte a déjà disparu au moment du timeout (I5) : avant cette
    garde, cet échec remplaçait l'exception qu'on cherchait à enrichir, et
    `type(e).__name__` changeait de valeur — exactement l'endroit où le
    diagnostic était censé s'améliorer. On avale l'échec de `content` et on
    laisse `error` repartir inchangé plutôt qu'enrichi.
    """
    try:
        html = await content()
    except Exception:
        return
    error.args = (f"{error} — {diagnose_timeout(html)}",)


# Septième drapeau du module. Il ne couvre ni la lecture d'une chaîne (les cinq
# du blob ds:1) ni le choix du retour (le sixième) : celui-ci annonce qu'une
# RÉPONSE SANS PANNEAU a été rattrapée.
_panel_reloaded_warned = False


def _warn_panel_reloaded() -> None:
    """Annonce qu'une réponse sans panneau a été rattrapée par rechargement.

    MESURÉ : 31 % des réponses (5 sur 16, sur 4 routes) arrivent sans la charge
    utile du panneau. Ce n'est pas de la lenteur — deux passes laissées à 40 s
    n'ont rien rendu — mais une réponse différente, reconnaissable à sa taille.

    Un rattrapage réussi n'est pas une dégradation : les prix lus sont les
    bons. Mais le taux mérite d'être visible, parce qu'il vient du serveur et
    peut changer sans nous. Averti une seule fois par process, comme les six
    autres, et sans en consommer aucun.
    """
    global _panel_reloaded_warned
    if _panel_reloaded_warned:
        return
    _panel_reloaded_warned = True
    print(
        "ℹ️  panel:reloaded — réponse sans panneau rattrapée par rechargement. "
        "Mesuré à 31 % des réponses le 2026-10-10 ; le rattrapage coûte ~4 s "
        "là où l'attente seule échouait au bout de 30 s "
        "(information unique par process)."
    )


async def _await_panel(
    *,
    wait: Callable[[int], Awaitable[None]],
    reload_page: Callable[[], Awaitable[None]],
    budget_ms: int = PANEL_WAIT_MS,
) -> None:
    """Attend le panneau, et réessaie UNE fois après rechargement.

    Séparée du transport pour être testable sans navigateur : elle ne connaît
    que deux opérations, « attendre » et « recharger ». `fetch_html_async`
    n'est jamais couvert par les tests — il est remplacé par l'injection
    `fetch=` —, donc la politique de réessai vivrait sans filet si elle restait
    à l'intérieur.

    MESURÉ : un `reload()` de la même URL dans la MÊME page répare une réponse
    sans panneau en ~4 s. L'ancien code détruisait le navigateur entier (son
    `finally`) et laissait l'appelant tout relancer — le rattrapage le plus
    coûteux possible pour la panne la plus fréquente.

    Effet de bord voulu sur les routes qu'on n'a pas pu mesurer (AQP, CUZ) :
    une page réellement lente obtient DEUX fenêtres de 12 s plus un
    rechargement, donc plus de temps qu'avec les 30 s d'avant. Le changement
    est à la fois plus rapide sur la panne courante et plus tolérant sur le cas
    lent.

    Un second échec remonte tel quel : c'est l'appelant qui l'enrichit, pour
    que `type(e).__name__` reste "TimeoutError" à l'identique.
    """
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError

    try:
        await wait(budget_ms)
        return
    except PlaywrightTimeoutError:
        pass
    _warn_panel_reloaded()
    await reload_page()
    await wait(budget_ms)


_profil_non_configure_warned = False
_profil_introuvable_warned = False


def _warn_profil_non_configure() -> None:
    """Annonce qu'on scrape sans session, donc avec un panneau appauvri.

    MESURÉ le 2026-10-10 : le nombre de vendeurs du panneau dépend d'une
    INTERACTION entre deux facteurs, et aucun des deux ne suffit seul.

        loggé   navigator.webdriver        vendeurs
        oui     True  (geckodriver)            4
        non     False (stealth)                4
        oui     False (stealth)               13   ← eDreams à 471 €

    Sans profil on reste sur la deuxième ligne : 4 vendeurs au lieu de 13,
    et le moins cher des neuf manquants était 100 € SOUS le meilleur qu'on
    voit. C'est une dégradation entièrement silencieuse — le panneau est
    bien formé, les prix lus sont justes, rien ne lève — donc elle doit se
    dire. Information unique par process.
    """
    global _profil_non_configure_warned
    if _profil_non_configure_warned:
        return
    _profil_non_configure_warned = True
    print(f"ℹ️  profil:absent — aucune session Google ({PROFIL_ENV} non "
          "défini) : ~4 vendeurs au lieu de ~13 par panneau. Les prix lus "
          "restent justes, mais les meilleurs tarifs OTA manquent "
          "(information unique par process).")


def _warn_profil_introuvable(chemin: str) -> None:
    """Annonce qu'un profil a été DEMANDÉ mais n'existe pas.

    Drapeau distinct de `_warn_profil_non_configure`, et qui ne le consomme
    pas : ne pas demander de session est un choix, en demander une qui
    manque est une faute — profil pas encore préparé, ou nettoyage de `/tmp`.
    Les deux dégradent de la même façon, mais confondre l'intentionnel et
    l'accidentel dans un seul message ferait passer la faute pour un réglage.

    LE MESSAGE NOMME LES DEUX VARIABLES, et c'est la correction d'une
    attribution devenue fausse : le chemin reçu ne vient plus de la graine mais
    du profil VIVANT, donc dire « la graine vaut ceci » enverrait corriger la
    variable qui ne le porte pas. Le vivant parce qu'il porte le chemin, la
    graine parce que c'est elle que le propriétaire prépare et que tous les
    remèdes passent par elle.

    Depuis que `fetch_html_async` lit le vivant par
    `profil_de_travail_sans_semis` — qui LÈVE si le vivant est absent ou
    incomplet — cette branche est pratiquement inatteignable depuis ce site :
    il faudrait que le répertoire disparaisse entre sa résolution et le test
    d'`os.path.isdir`. Elle reste juste pour les autres appelants de
    `_choisir_profil`, et un message faux y serait un piège pour le prochain.
    """
    global _profil_introuvable_warned
    if _profil_introuvable_warned:
        return
    _profil_introuvable_warned = True
    print(f"⚠️  profil:introuvable — « {chemin} » n'est pas un répertoire : "
          f"c'est le profil vivant ({PROFIL_VIVANT_ENV}), dérivé de la graine "
          f"({PROFIL_ENV}). Scraping anonyme : ~4 vendeurs au lieu de ~13 "
          f"(avertissement unique par process).")


def _choisir_profil(
    valeur: str | None, *, est_repertoire: Callable[[str], bool],
) -> str | None:
    """Le profil à ouvrir, ou `None` pour un profil neuf et anonyme.

    `est_repertoire` est injecté parce que la décision doit être vérifiable
    sans toucher au disque — et le cas qui compte est le chemin configuré
    mais absent, qui ne doit pas se confondre avec « pas de profil
    demandé ».
    """
    if not valeur:
        _warn_profil_non_configure()
        return None
    if not est_repertoire(valeur):
        _warn_profil_introuvable(valeur)
        return None
    return valeur


_session_inoperante_warned = False
_session_inoperante_count = 0


_lectures_de_panneau = 0


def lectures_de_panneau() -> int:
    """Combien de panneaux ont été LUS dans ce process.

    Public parce que `main` en a besoin comme dénominateur. Un panneau se
    lit par BILLET, pas par offre : un self-transfer en demande jusqu'à
    quatre. Opposer les panneaux appauvris à un nombre d'offres rendait
    l'heuristique inutilisable — le run du 2026-10-17 rapportait 161
    appauvris contre « 75 lectures demandées ».
    """
    return _lectures_de_panneau


def _compter_panneau_appauvri() -> None:
    """Note qu'une LECTURE a fini sur le gabarit pauvre.

    Une lecture, pas une tentative : `fetch_panel_async` rejoue jusqu'à
    trois fois, et compter chaque tentative gonflerait le nombre au point
    de dépasser le dénominateur que `main` lui oppose.
    """
    global _session_inoperante_count
    _session_inoperante_count += 1


def panneaux_appauvris() -> int:
    """Combien de réponses ont porté le gabarit pauvre dans ce process.

    Public, parce que seul un TAUX est interprétable : `main` le rapporte
    en fin de passe, à côté du nombre de panneaux lus. Un compte enfermé
    dans le module laisse l'utilisateur avec le binaire qui l'égare.
    """
    return _session_inoperante_count


def _annoncer_session_inoperante() -> None:
    """Note qu'une réponse a porté le gabarit pauvre. Compte toujours,
    n'annonce qu'une fois.

    Ce signal ne peut PAS être binaire, et la docstring d'origine le disait
    déjà sans en tirer la conséquence : le nombre de vendeurs « fluctue de
    3 à 13 d'une réponse à l'autre ». Mesuré le 2026-10-17 sur cinq sondes
    consécutives avec une session parfaitement valide : 4, 13, 13, 13, 13,
    soit ~20 % de réponses appauvries. Sur vingt-cinq panneaux, la chance
    qu'au moins une le soit atteint 99,6 %.

    L'ancien message se déclenchait donc sur quasiment tous les runs,
    session saine ou non — un voyant collé en position allumée. Pire, il
    affirmait une cause (« la session a probablement expiré ») et
    prescrivait un remède coûteux (« reprépare le profil »), ce qui a
    envoyé le propriétaire fermer Firefox et recopier son profil alors que
    la vraie panne était ailleurs. **Un message qui ne propose qu'une
    hypothèse la fait confirmer.**

    On compte donc, et on laisse le taux parler. Même convention que
    `_layover_disagreement_count` dans `fast_flights_patch`.
    """
    # N'ANNONCE que. Le comptage appartient à `fetch_panel_async`, qui
    # seul connaît l'issue d'une lecture : compter ici aussi additionnait
    # les deux, et le run du 2026-10-17 a rapporté 161 panneaux appauvris
    # pour 75 offres — un nombre qui dépassait son propre dénominateur.
    global _session_inoperante_warned
    if _session_inoperante_warned:
        return
    _session_inoperante_warned = True
    print("⚠️  panneau:appauvri — Google a servi l'ancien gabarit (~4 vendeurs "
          "au lieu de ~13) pour CETTE réponse. Mesuré à ~20 % des réponses "
          "avec une session valide, donc une occurrence isolée ne prouve "
          "rien. 1er de ce process ; les suivants sont comptés, pas "
          f"affichés, et le total est rapporté en fin de passe. Ne soupçonner "
          f"la session ({PROFIL_ENV}) que si ce total approche le nombre de "
          "panneaux lus.")


def _session_inoperante(html: str) -> bool:
    """Le gabarit PAUVRE a-t-il été servi ?

    `div.UUyzUc` ne vit que sur lui : le gabarit riche parente les mêmes
    lignes `div.gN1nAc` sous `.AnvSgb` et `.VUq8W`, et `div.UUyzUc` y est
    absent. Mesuré des deux côtés le 2026-10-10 — présent une fois sur les
    réponses à 4 vendeurs, et `querySelector("div.UUyzUc")` rend `null` sur
    celles à 13.

    Teste l'ÉLÉMENT, jamais la chaîne : le nom de classe figure dans les
    feuilles de style des DEUX gabarits, donc `"UUyzUc" in html` est vrai
    partout et ne prouve rien. C'est exactement la faute qui a coûté deux
    conclusions fausses le 2026-10-10.
    """
    return LexborHTMLParser(html).css_first("div.UUyzUc") is not None


def gabarit_pauvre_servi(html: str) -> bool:
    """Nom PUBLIC de `_session_inoperante`, pour les autres modules.

    `check_profil` doit pouvoir NOMMER le gabarit servi au lieu de le déduire
    du nombre de vendeurs : l'ancien gabarit et un gabarit riche mal rempli
    rendent le même compte et demandent des remèdes OPPOSÉS — attendre ne
    ramènera jamais 13 vendeurs sur un gabarit qui n'en a jamais porté plus de
    quatre. Importer le nom privé d'un module à l'autre serait la dette déjà
    consignée pour `check_profil._REMEDE` ; une ligne publique la évite.
    """
    return _session_inoperante(html)


def gabarit_riche_servi(html: str) -> bool:
    """Le gabarit RICHE a-t-il été servi — constaté, et non déduit ?

    « Riche » se déduisait de l'absence de `div.UUyzUc`, donc toute page SANS
    panneau devenait riche. Le 2026-11-30, un captcha a été lu ainsi :
    « 0 vendeur sur le gabarit riche → bridage par volume », après trois
    semaines sans un seul run. On cherche donc ses PROPRES conteneurs,
    `.AnvSgb` et `.VUq8W` (mesurés le 2026-10-10, revus le 2026-11-30 sur un
    panneau réel à 12 vendeurs). L'élément, jamais la chaîne : les deux noms
    figurent aussi dans les feuilles de style.
    """
    arbre = LexborHTMLParser(html)
    return (arbre.css_first("div.AnvSgb") is not None
            or arbre.css_first("div.VUq8W") is not None)


def captcha_servi(html: str) -> bool:
    """Google a-t-il servi son captcha « unusual traffic » à la place de la page ?

    Reconnu au formulaire `#captcha-form`, capturé le 2026-11-30 sur une URL
    `google.com/sgsync?url=…` : l'URL ne dit donc pas `/sorry/`, et ne suffit pas.
    """
    return LexborHTMLParser(html).css_first("form#captcha-form") is not None


def _cause_courte(message: str) -> str:
    """La première ligne ACTIONNABLE de `str(exception)`.

    Pourquoi : Playwright met tout son journal interne dans le message de
    ses exceptions. Une erreur de lancement ou un timeout rend vingt-cinq
    lignes — « Browser logs », les pid, « Call log », le nettoyage des
    répertoires temporaires. Multiplié par vingt-cinq offres, le run du
    2026-10-17 a produit 920 lignes de console dont environ 500 étaient ce
    détail de pilote, et le résultat se lisait au chalumeau.

    La première ligne porte la cause ; le reste est de la plomberie. On
    écarte aussi les en-têtes `Call log:` et leurs puces, qui arrivent
    parfois AVANT toute phrase utile et se liraient alors comme la cause.

    Ne s'applique PAS à `offer:exception:`, seule étiquette qui signifie
    « bug de code » plutôt que « réseau » : là, le traceback entier vaut
    la place qu'il prend.
    """
    for ligne in message.splitlines():
        ligne = ligne.strip()
        if ligne and not ligne.startswith(("Call log:", "- ")):
            return ligne
    return "(sans message)"


async def _recharger(page) -> None:
    """Recharge la page du panneau — un second chargement sur le compte, que
    `contexte_connecte` n'a pas vu (il ne compte qu'à l'ouverture)."""
    compter_chargement()
    await page.reload(timeout=NAVIGATION_FIREFOX_MS)


async def fetch_html_async(url: str, ready: str) -> str:
    """Transport réel : charge `url` et rend le HTML dès que `ready` apparaît.

    **Firefox** et non Chromium, sur un profil **persistant** : c'est la
    seule configuration mesurée qui rende le panneau complet (le tableau
    d'interaction est dans `_warn_profil_non_configure`).

    `playwright-stealth` y est load-bearing, pas décoratif : il met
    `navigator.webdriver` à `False`, et c'est la MOITIÉ de l'interaction qui
    débloque les treize vendeurs. Le retirer ferait retomber à quatre sans
    lever quoi que ce soit. Même remarque pour le moteur : le même profil
    authentifié piloté par geckodriver, qui ne masque pas le drapeau, rend
    quatre lignes.

    Ni `user_agent` ni `--disable-blink-features` ici, et ce sont des
    retraits solidaires du passage à Gecko : `REALISTIC_UA` est un UA
    **Chrome**, incohérent avec le moteur annoncé, et le flag est propre à
    Chromium.
    """
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError

    # Le profil VIVANT, et non la graine : c'est lui que les sondes de
    # frontière entretiennent, et un panneau qui copie la graine lit une
    # session que personne ne renouvelle — donc quatre vendeurs au lieu de
    # treize, sans que rien ne lève. SANS SEMIS, parce qu'un panneau est un
    # worker : semer ici prendrait l'exclusif pendant que d'autres workers
    # copient. La résolution rend `None` exactement quand
    # `raison_profil_inutilisable` parle, et `_choisir_profil` le tolère :
    # c'est le repli anonyme DÉLIBÉRÉ du panneau, le seul des trois sites (la
    # recherche refuse, le gardien lève).
    profil = _choisir_profil(
        profil_de_travail_sans_semis(), est_repertoire=os.path.isdir)
    # Copie privée, furtif et fermeture : `contexte_connecte`.
    async with contexte_connecte(profil) as context:
        # Injectés dans TOUS les cas, pas seulement en anonyme. Un
        # profil préparé les porte normalement, mais un profil
        # incomplet — ou périmé au point de les avoir perdus —
        # partirait sur consent.google.com et le panneau n'existerait
        # jamais : panne obscure là où deux cookies la suppriment.
        # Réécrire un consentement déjà accordé par une valeur
        # équivalente est sans effet.
        await context.add_cookies(list(CONSENTEMENT))
        page = await context.new_page()
        await page.goto(url, timeout=NAVIGATION_FIREFOX_MS)
        try:
            await _await_panel(
                wait=lambda ms: page.locator(ready).first.wait_for(
                    timeout=ms),
                reload_page=lambda: _recharger(page),
            )
        except PlaywrightTimeoutError as e:
            # Même tag `panel:exception:TimeoutError` pour trois pannes
            # différentes (cf. diagnose_timeout) : on enrichit le message
            # de l'exception EXISTANTE plutôt que d'en lever une autre —
            # `type(e).__name__` doit rester "TimeoutError" à l'identique.
            # L'enrichissement lui-même peut échouer (I5, cf.
            # _enrich_timeout_diagnostic) : il ne doit alors pas le faire
            # à la place de `e`.
            await _enrich_timeout_diagnostic(e, page.content)
            raise
        html = await page.content()
        # Un profil présent dont la session ne porte plus est la
        # seule panne de ce transport qui ne lève ni ne manque
        # rien : on la nomme ici, où l'on sait encore qu'un profil
        # a été demandé.
        # Le gabarit pauvre n'est PAS compté ici. Ce transport
        # voit des tentatives ; le compte s'exprime en LECTURES,
        # et seul `fetch_panel_async` connaît l'issue d'une
        # lecture. Compter par tentative triplait le nombre sur un
        # panneau durablement pauvre, et `main` dit « ne soupçonner
        # la session que si ce nombre approche les N lectures
        # demandées » — un compte gonflé peut dépasser son propre
        # dénominateur et rallumer le voyant collé que
        # `_warn_session_inoperante` a été réécrit pour éteindre.
        if profil is not None and _session_inoperante(html):
            _annoncer_session_inoperante()
        return html


# Sixième drapeau du module, et d'une autre famille que les cinq du blob ds:1
# ci-dessus : celui-ci couvre le CHOIX DU RETOUR, pas la lecture d'une chaîne.
# Il reste averti une seule fois par process, et ne consomme aucun des autres.
_return_rows_dropped_warned = False


def _warn_return_rows_dropped(
    leg: TfsLeg, offertes: int, sans_segments: int, sans_prix: int,
) -> None:
    """Annonce que le retour a été choisi sur un SOUS-ENSEMBLE des propositions.

    `resolve_return_segments_async` filtre deux fois — les lignes sans segments
    lisibles, puis celles sans prix lisible — puis retient le moins cher de ce
    qui survit. Si la ligne la moins chère est tombée dans l'un des deux
    filtres, on épingle un retour PLUS CHER en croyant épingler le moins cher,
    et rien ne le disait.

    Le symptôme en aval est `price-equivalence`, et il est contre-intuitif :
    le prix que Google affiche sur une ligne aller est le meilleur total TOUS
    RETOURS CONFONDUS. Épingler un autre retour que celui-là fait donc remonter
    le panneau au-dessus du titre — même quand la remise d'agence est bien
    réelle. Mesuré sur CDG→LIM : 945 € réservable contre 898 € affiché, alors
    que la ligne compagnie du panneau vaut exactement le prix affiché dès qu'on
    regarde le bon itinéraire (vérifié sur MAD→LIM : 676 € des deux côtés).

    Le projet avait déjà ce garde-fou sur l'AUTRE `min()` du module —
    `panel:rows-dropped:k/n`, pour les lignes vendeur, posé parce qu'un
    minimum calculé sur un ensemble amputé remonte trop haut sans le dire.
    Le même raisonnement n'avait jamais été appliqué ici.
    """
    global _return_rows_dropped_warned

    if _return_rows_dropped_warned:
        return
    _return_rows_dropped_warned = True
    retenues = offertes - sans_segments - sans_prix
    print(
        f"⚠️  return-rows-dropped:{retenues}/{offertes} pour "
        f"{leg.from_iata}→{leg.to_iata} {leg.date} — {sans_segments} ligne(s) "
        f"sans segments lisibles, {sans_prix} sans prix lisible. Le retour a "
        f"été choisi sur ce sous-ensemble : s'il en manquait le moins cher, le "
        f"retour épinglé coûte plus que celui du prix affiché "
        f"(avertissement unique par process)."
    )


async def resolve_return_with_facts_async(
    legs: Sequence[TfsLeg], *, locale: str, fetch: Fetcher = fetch_html_async,
) -> tuple[tuple[SegmentRef, ...] | None, dict[str, SegmentFacts]]:
    """La chaîne du retour ET les faits d'affichage de ses segments.

    La page qu'on ouvre pour épingler le retour porte, dans son blob `ds:1`,
    les quinze attributs de CHACUN de ses segments — heures, dates, durée,
    appareil, cabine, espace jambes, CO₂, aéroports, opérant. Mesuré sur une
    capture : 2 chaînes (l'aller ET le retour), 2 et 3 jeux de faits.

    Les lire ne coûte RIEN de plus : la page est déjà chargée et payée.
    `resolve_return_segments_async` les jetait, faute d'un endroit où les
    mettre — c'est arrêter de jeter, pas collecter davantage.

    Les faits sont indexés par `identity_key`, la même clé que
    `FlightOffer.segments_facts` : aller et retour tiennent donc dans UN seul
    champ, sans en ajouter un second.
    """
    tfs = build_tfs(legs, trip="round-trip")
    html = await fetch(search_url(tfs, locale=locale), ROWS_READY)
    # Le blob est lu UNE fois, quelle que soit la branche de décision : il est
    # le même pour toutes, et le relire dans chaque sortie invitait à en
    # oublier une.
    faits = parse_segment_index(html).facts
    offertes = parse_itinerary_rows(html)
    rows = [row for row in offertes if row.segments]
    sans_segments = len(offertes) - len(rows)

    def avec_faits(segments):
        """Les faits des SEGMENTS RETENUS, et d'eux seuls.

        Le blob porte aussi ceux de l'aller et des retours écartés : les
        rendre tous ferait grossir `segments_facts` de données qui ne
        décrivent pas l'offre.
        """
        if segments is None:
            return None, {}
        par_identite = {}
        for chaine, jeux in zip(parse_segment_index(html).refs.values(),
                                faits.values()):
            for s, f in zip(chaine, jeux):
                par_identite[identity_key(s)] = f
        return segments, {identity_key(s): par_identite[identity_key(s)]
                          for s in segments if identity_key(s) in par_identite}

    if not rows:
        return avec_faits(None)

    # Un seul candidat : il n'y a aucun choix à faire, et un prix illisible est
    # donc sans objet. C'est le cas de la fixture fr-FR, dont le prix
    # « 681 € » ne correspond pas au format en-US.
    if len(rows) == 1:
        if sans_segments:
            _warn_return_rows_dropped(legs[-1], len(offertes), sans_segments, 0)
        return avec_faits(rows[0].segments)

    # Plusieurs candidats : il faut des prix pour choisir. Si aucun n'est
    # lisible, on ne choisit PAS arbitrairement — on échoue, et l'appelant
    # verra `return-segments:empty`. Rendre la première ligne en la présentant
    # comme la moins chère serait un résultat faux présenté avec confiance.
    priced = [row for row in rows if row.price is not None]
    sans_prix = len(rows) - len(priced)
    if sans_segments or sans_prix:
        _warn_return_rows_dropped(
            legs[-1], len(offertes), sans_segments, sans_prix
        )
    if not priced:
        return avec_faits(None)
    return avec_faits(min(priced, key=lambda row: row.price).segments)


async def resolve_return_segments_async(
    legs: Sequence[TfsLeg], *, locale: str, fetch: Fetcher = fetch_html_async,
) -> tuple[SegmentRef, ...] | None:
    """La chaîne du retour seule — vue étroite sur
    `resolve_return_with_facts_async`.

    Conservée parce que ses appelants et leurs tests n'ont que faire des
    faits : récupérer ceux-ci ne doit obliger personne à changer de contrat.
    """
    segments, _ = await resolve_return_with_facts_async(
        legs, locale=locale, fetch=fetch)
    return segments


#: Base de la temporisation de reprise, en secondes : 2 s puis
#: 4 s. Nommée pour que la suite puisse la neutraliser — un test
#: qui dort pour de vrai rend la suite inutilisable.
def _est_timeout(exc: BaseException) -> bool:
    """Ce timeout-ci se rejoue-t-il ?

    Playwright n'utilise PAS le `TimeoutError` natif de Python : sa classe
    dérive de `playwright...Error` → `Exception`, et
    `issubclass(PwTimeout, TimeoutError)` rend False — vérifié le
    2026-10-17. Un `except TimeoutError` ne voit donc AUCUN timeout
    Playwright, et c'est précisément la panne que le run du même jour a
    révélée : « reprise interrompue : TimeoutError: Locator.wait_for »,
    une étiquette que seul le chemin des exceptions non rejouables pose.

    On teste donc les deux : la classe publique de Playwright quand elle
    est importable, et le nom en dernier recours — un timeout reste un
    timeout même si Playwright réorganise ses modules, et se taire
    coûterait plus que d'en rejouer un de trop.
    """
    if isinstance(exc, TimeoutError):
        return True
    try:
        from playwright.async_api import TimeoutError as _PwTimeout
    except ImportError:
        pass
    else:
        if isinstance(exc, _PwTimeout):
            return True
    return type(exc).__name__ == "TimeoutError"


#: Au bout de combien de lectures CONSÉCUTIVES sorties pauvres malgré
#: leurs reprises on cesse de rejouer, pour le reste du process.
#:
#: La reprise suppose un TIRAGE : le gabarit pauvre tombe ~20 % du temps
#: et se rattrape à la lecture suivante (mesuré le 2026-10-18 : 3
#: vendeurs puis 10). Mais quand le gabarit pauvre devient le RÉGIME —
#: session morte, compte freiné, changement chez Google — rejouer ne
#: récupère rien et triple la charge sur un compte déjà en difficulté.
#:
#: Le 3e run du 2026-10-18 l'a montré : 636 chargements de panneau pour
#: 159 nécessaires, 477 reprises, zéro récupération. Sur quatre runs,
#: environ 2 500 chargements depuis un seul compte en une journée.
#:
#: Cinq, parce qu'à 20 % de tirage pauvre la probabilité que cinq
#: lectures de suite échouent MALGRÉ trois tentatives chacune est de
#: l'ordre de 0,8 %^5 — autant dire jamais par hasard. Le fusible ne
#: peut donc griller que sur un vrai changement de régime.
SEUIL_FUSIBLE_APPAUVRI = 5


def _griller_le_fusible_si_le_regime_a_bascule() -> None:
    """Coupe le run quand le gabarit pauvre n'est plus un tirage.

    Avant le 2026-11-07, le fusible cessait de REJOUER mais laissait le run
    lire des panneaux pauvres et écrire leurs prix. Or continuer n'écrit plus
    des prix d'agence : il écrit des prix COMPAGNIE étiquetés « agence »,
    dans un cache valable 24 h et dans des CSV qui n'expirent jamais.

    Décision du propriétaire : couper, effacer ce que ce run a écrit, et
    noter l'heure — c'est elle qui dit quand reprendre (~4 h, mesuré après
    le bridage du 2026-10-18).
    """
    global _fusible_annonce

    if _echecs_appauvri_consecutifs < SEUIL_FUSIBLE_APPAUVRI:
        return
    if _fusible_annonce:
        return
    _fusible_annonce = True
    raise charge.RegimeDegrade(
        f"{SEUIL_FUSIBLE_APPAUVRI} lectures de panneau sorties appauvries "
        f"de suite malgré leurs reprises : le gabarit pauvre n'est pas un "
        f"tirage ici, c'est le régime")

_echecs_appauvri_consecutifs = 0
_fusible_annonce = False

_PAUSE_REPRISE_BASE = 2

_reprises: dict[str, int] = {}


def _compter_reprise(cause: str) -> None:
    _reprises[cause] = _reprises.get(cause, 0) + 1


def reprises_de_panneau() -> dict[str, int]:
    """Reprises de ce process, par cause. Public : le plancher se rapporte.

    Une reprise comptée nulle part se range en silence avec les succès, et
    le critère d'acceptation l'interdit.
    """
    return dict(_reprises)


async def fetch_panel_async(
    legs: Sequence[TfsLeg], *, trip: str, locale: str,
    fetch: Fetcher = fetch_html_async, tentatives: int = 3,
    pause=None,
) -> PanelResult:
    """Lit le panneau de réservation d'un itinéraire entièrement épinglé.

    Rejoue tant que Google sert le gabarit APPAUVRI. Mesuré sur cinq sondes
    consécutives, même profil, même URL : 4, 13, 13, 13, 13 vendeurs. Un
    gabarit appauvri n'est donc pas un état mais un TIRAGE, et une seule
    tentative jette 20 à 30 % des lectures.

    Au bout de `tentatives`, on rend ce qu'on a : un panneau pauvre vaut
    mieux que pas de panneau, et l'étiquette dit pourquoi.
    """
    import asyncio

    pause = pause or asyncio.sleep
    global _lectures_de_panneau
    global _echecs_appauvri_consecutifs, _fusible_annonce
    _lectures_de_panneau += 1
    tfs = build_tfs(legs, trip=trip)
    html = None
    appauvri_persistant = False
    dernier_timeout = None
    cause_arret = None
    essai = -1
    for essai in range(tentatives):
        try:
            html = await fetch(booking_url(tfs, locale=locale), PANEL_READY)
        except Exception as e:
            # UN SEUL `except`, et la branche à l'intérieur. La question
            # « est-ce un timeout ? » ne se répond plus par la classe :
            # Playwright ne dérive pas du `TimeoutError` natif, donc deux
            # clauses `except` ne peuvent pas les départager. Et une
            # exception relevée dans un `except` échappe aux clauses
            # frères du même `try`.
            if not _est_timeout(e):
                # Non rejouable : ce serait masquer une erreur de
                # programmation. Mais on ne jette pas ce qui est DÉJÀ EN
                # MAIN — un panneau appauvri lu au premier essai sortait
                # avec ses quatre vendeurs avant la reprise, et la reprise
                # ne doit jamais rendre l'issue pire que son absence.
                if html is None:
                    return PanelResult(
                        panel=None,
                        stage=f"panel:exception:{type(e).__name__}: "
                              f"{_cause_courte(str(e))}")
                cause_arret = f"{type(e).__name__}: {_cause_courte(str(e))}"
                break
            # Les timeouts SEULS se rejouent : ce sont des pannes de DÉBIT.
            dernier_timeout = e
            _compter_reprise("timeout")
            if essai < tentatives - 1:
                # CROISSANTE : 2 s, 4 s. Une reprise immédiate aggraverait
                # la charge qui a causé le timeout — les 4 timeouts du run
                # du 2026-10-17 sont arrivés après ~195 appels. Et pas de
                # pause après la dernière tentative : il n'y a plus
                # d'essai derrière, ce serait du temps payé pour rien.
                await pause(_PAUSE_REPRISE_BASE ** (essai + 1)
                            if _PAUSE_REPRISE_BASE else 0)
            continue
        # Le gabarit pauvre est un TIRAGE, et il se rattrape.
        #
        # Cette reprise a été retirée le 2026-10-17 sur la foi de « 120
        # reprises pour 40 lectures, zéro récupération ». Cette mesure
        # était prise sur une session Google EXPIRÉE : sans session,
        # Google sert le gabarit pauvre à tous les coups, et rejouer ne
        # reconnecte personne. La conclusion ne portait donc pas sur le
        # tirage, mais sur l'absence de session.
        #
        # Remesuré le 2026-10-18, session vivante, six lectures :
        #
        #   ORY→LIM via MAD :  3 vendeurs puis 10   ← RÉCUPÈRE
        #   CDG→LIM via YUL : 11 vendeurs puis 12
        #   CDG→LIM via BOG :  1 vendeur  puis  2
        #
        # Une seule lecture aurait coûté sept vendeurs sur MAD — dont les
        # moins chers, d'après la mesure du 2026-10-10.
        appauvri_persistant = _session_inoperante(html)
        if not appauvri_persistant:
            break
        if _echecs_appauvri_consecutifs >= SEUIL_FUSIBLE_APPAUVRI:
            # Fusible grillé : le gabarit pauvre n'est plus un tirage,
            # c'est le régime. Rejouer ne récupérerait rien et
            # aggraverait la charge.
            break
        _compter_reprise("appauvri")

    if html is None:
        return PanelResult(
            panel=None,
            stage=f"panel:exception:{type(dernier_timeout).__name__}: "
                  f"{_cause_courte(str(dernier_timeout))}")

    # L'étiquette suit le panneau jusqu'au bout, succès compris : un
    # panneau pauvre lu trois fois reste pauvre, et le lecteur doit le
    # savoir pour ne pas prendre ses quatre vendeurs pour les treize.
    if appauvri_persistant:
        # UNE fois par lecture, quelle qu'ait été le nombre de tentatives.
        _compter_panneau_appauvri()
        _echecs_appauvri_consecutifs += 1
        _griller_le_fusible_si_le_regime_a_bascule()
    else:
        # Une lecture riche prouve que le tirage existe encore.
        _echecs_appauvri_consecutifs = 0
    suffixe = (f" (panneau:appauvri après {essai + 1} tentative(s))"
               if appauvri_persistant else "")
    if cause_arret:
        # Pourquoi la reprise s'est arrêtée là : sans cette cause, un
        # panneau pauvre rendu après une exception serait indiscernable
        # d'un panneau pauvre rendu après trois tirages pauvres.
        suffixe += f" (reprise interrompue : {cause_arret})"

    options = parse_booking_options(html)
    if not options:
        return PanelResult(panel=None, stage="panel:no-vendors" + suffixe)

    # `parse_booking_options` saute une ligne EN SILENCE (libellé absent, regex
    # non concordante, prix introuvable) : `panel:no-vendors` ne se déclenche
    # que si TOUTES les lignes tombent. Une seule ligne perdue — surtout si
    # c'était la moins chère — fait remonter `prix_reservable` à tort, sans
    # qu'aucun avertissement ne le dise. On recompte ici les lignes brutes,
    # dans l'appelant qui tient encore le HTML, et on nomme la perte au lieu
    # de la taire ; le panneau reste exploitable avec les lignes lues.
    #
    # I4 — le recompte doit regarder le MÊME sous-arbre que
    # `parse_booking_options`, sans quoi le dénominateur nomme une perte qui
    # n'existe pas. L'invariant porte sur la COHÉRENCE des deux portées, pas
    # sur leur étendue : les deux balaient désormais tout le document, parce
    # que le panneau réel porte deux blocs de vendeurs et qu'on les veut
    # tous les deux. Le sélecteur est donc littéralement le même des deux
    # côtés — c'est ce qui rend l'invariant tenable plutôt que déclaratif.
    total_rows = len(LexborHTMLParser(html).css("div.gN1nAc"))
    stage = (
        "ok" if total_rows == len(options)
        else f"panel:rows-dropped:{len(options)}/{total_rows}"
    )
    return PanelResult(
        panel=BookingPanel(options=options, baggage=parse_baggage(html)),
        stage=stage + suffixe,
    )
