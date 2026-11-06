"""Le filet : résoudre une chaîne de segments absente, par une requête.

Troisième temps de la spec §4 du 2026-10-17. Les deux premiers sont déjà en
place dans `booking_panel.resoudre_chaine` — premier segment unique, puis
départage sur les escales lues. Quand aucun des deux ne tranche,
`extract_segments_from_html` replie sur le premier segment seul
(`fast_flights_patch.py:1229`), `is_pinnable` refuse cette chaîne tronquée, et
l'offre est abandonnée avec l'étiquette `not-pinnable`. Ce module est ce qui
s'insère avant l'abandon.

Mesuré au run du 2026-11-06 : 6 offres sur 60 tentées perdues ainsi, dont la
moins chère à 653 € quand la gagnante du classement est à 641 €.

Les deux déclencheurs de §4 — « ambiguïté non résolue » et « chaîne absente »
— arrivent au même endroit, puisque le repli est le même pour toute cause. Le
filet n'a donc pas à les distinguer.

Même forme que `resolve_long_haul_async` : résolveur injecté (donc testable
sans réseau), isolation par élément, et un refus NOMMÉ plutôt qu'une
devinette — deviner tarifierait un autre vol, le défaut même que §4 corrige.
"""

from __future__ import annotations

from collections.abc import Sequence

from scrapers.booking_panel import (
    SegmentRef, TfsLeg, parse_segment_refs_field,
)


def amorce_de(offer) -> SegmentRef | None:
    """Le premier segment que le repli a laissé dans `offer.segments`.

    `None` quand même lui manque : il n'y a alors rien à épingler, et une
    requête sans segment rendrait la liste générale des vols — on prendrait
    l'itinéraire d'un autre voyage pour le nôtre.

    PUBLIQUE parce que l'appelant doit pouvoir refuser AVANT de consommer son
    bornage et son throttle : un refus sans amorce ne coûte aucune page, et le
    compter laissait tout le budget consommable par des refus gratuits — 6 cas
    sur 6 au run du 2026-11-06 (revue, Importante 4).
    """
    billets = parse_segment_refs_field(offer.segments)
    if not billets or not billets[0] or not billets[0][0]:
        return None
    return billets[0][0][0]


def _champ_si_couvrant(chaine: Sequence[SegmentRef], amorce: SegmentRef,
                       offer) -> str:
    """Le champ sérialisé si cette continuation décrit BIEN le voyage classé.

    Deux conditions, et une seule autorité pour la seconde. La continuation
    doit partir de l'amorce — sinon c'est l'itinéraire d'un autre vol — et
    couvrir le tronçon de bout en bout. Cette couverture est jugée par
    `outbound_segments_field` et par rien d'autre : réécrire la règle ici la
    ferait diverger de celle que le chemin du prix applique, et c'est le
    classement qui serait faux. Même principe que la garde partagée de
    `self_transfer_legs`.
    """
    from scrapers.booking_enrichment import outbound_segments_field

    segs = tuple(chaine)
    if not segs or segs[0] != amorce:
        return ""
    return outbound_segments_field(TfsLeg(
        date=offer.depart_date, from_iata=offer.from_airport,
        to_iata=offer.to_airport, segments=segs))


async def resoudre_chaine_async(offer, *, resoudre) -> tuple[str, tuple[str, ...]]:
    """Rend `(champ_segments, avertissements)` pour une offre non épinglable.

    `champ_segments` vaut `""` quand rien n'est retenu — l'appelant garde
    alors son étiquette `not-pinnable`. Un échec n'est JAMAIS bloquant.

    `resoudre` est `async (premier, offer) -> Sequence[Sequence[SegmentRef]]` :
    les continuations candidates. L'injecter garde ce module testable sans
    réseau, même couture que le paramètre `resoudre` de `fetch_legs_async`.
    """
    route = f"{offer.from_airport}→{offer.to_airport} {offer.depart_date}"

    amorce = amorce_de(offer)
    if amorce is None:
        return "", (f"chaine:sans-amorce {route} — aucun segment à épingler",)

    try:
        candidates = await resoudre(amorce, offer)
    except Exception as exc:
        # Le type ET la cause tronquée, comme `resolve_long_haul_async` : une
        # exception Playwright porte vingt-cinq lignes de journal, et
        # « ValueError » seul ne distingue pas un timeout d'une amorce
        # inépinglable — deux causes qui appellent des actions différentes.
        cause = str(exc).splitlines()[0] if str(exc).strip() else ""
        detail = f": {cause[:60]}" if cause else ""
        return "", (f"chaine:irresolue {route} "
                    f"({type(exc).__name__}{detail})",)

    champs = [c for c in (_champ_si_couvrant(x, amorce, offer)
                          for x in candidates) if c]
    if not champs:
        return "", (f"chaine:sans-issue {route} — aucune des "
                    f"{len(list(candidates))} continuation(s) ne couvre le "
                    f"voyage",)

    # Sur les CHAMPS et non sur les candidates : deux continuations qui se
    # sérialisent à l'identique décrivent le même voyage et ne sont pas une
    # ambiguïté. `CDG-BCN VY8061` continuant tantôt en `LL2611` tantôt en
    # `IB2611` en est une, et elle est réelle (mesurée, spec §4).
    distincts = set(champs)
    if len(distincts) > 1:
        return "", (f"chaine:ambigue-apres-filet {route} — "
                    f"{len(distincts)} voyages possibles, aucun retenu",)

    return champs[0], ()


async def _resoudre_par_requete(
    premier: SegmentRef, offer, *, fetch=None,
) -> tuple[tuple[SegmentRef, ...], ...]:
    """Résolveur réel : demande la route et la date, rend les lignes énumérées.

    Il n'ÉPINGLE rien, et c'est forcé : si l'amorce couvrait le tronçon,
    `is_pinnable` ne l'aurait pas refusée et il n'y aurait pas de filet à
    déclencher. On demande donc le voyage entier en aller simple, et c'est
    l'amorce qui IDENTIFIE la bonne ligne — chez l'appelant, dans
    `_champ_si_couvrant`.

    La garde porte donc sur l'identifiabilité et non sur l'épinglabilité :
    sans transporteur ni numéro, aucune ligne énumérée ne peut être appariée,
    et partir quand même ferait lire l'itinéraire d'un autre vol.

    `fetch` est la couture de test, comme dans `_resoudre_long_courrier`. Par
    défaut `booking_panel.fetch_html_async`, résolu AU MOMENT DE L'APPEL et
    non lié à l'import : c'est lui qui ouvre un `contexte_connecte`, donc lui
    qui compte la page sur le compte Google. Le filet ne compte pas —
    `transport_connecte` dit « compté ICI, en un seul point : compter aussi
    dans l'appelant ferait double compte ».

    `throttle` n'est pas attendu ici mais chez l'appelant, qui le possède et
    l'attend avant chacun de ses fetchs (cf. registre, Task 2).
    """
    from scrapers import booking_panel as bp

    if not (premier.carrier and premier.number):
        raise ValueError(
            "amorce non identifiable (transporteur ou numéro absent)")

    leg = bp.TfsLeg(date=offer.depart_date, from_iata=offer.from_airport,
                    to_iata=offer.to_airport, segments=())
    url = bp.search_url(bp.build_tfs([leg], trip="one-way"), locale="en-US")
    html = await (fetch or bp.fetch_html_async)(url, bp.ROWS_READY)

    # Une ligne sans segment ne peut rien apparier ; la garder ferait gonfler
    # le compte de continuations que `chaine:sans-issue` rapporte.
    return tuple(
        chaine for ligne in bp.parse_itinerary_rows(html)
        if (chaine := tuple(getattr(ligne, "segments", ()) or ()))
    )
