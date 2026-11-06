"""Décisions de l'enrichissement : quoi enrichir, et qu'en conclure.

`booking_panel.py` acquiert et analyse ; ce module décide. Même séparation que
`wiki_network.py` (acquisition) et `hub_discovery.py` (décision).
"""

from __future__ import annotations

import asyncio
import random
import traceback
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace

import config
from config import PARALLEL_WORKERS
from models import FlightOffer
from scrapers.booking_panel import (
    BookingPanel, MemoPanneaux, SegmentRef, TfsLeg, _cause_courte, build_tfs,
    fetch_html_async,
    fetch_panel_async, format_booking_options, format_segment_refs, is_pinnable,
    offer_booking_urls, parse_segment_refs_field, resolve_return_segments_async,
    self_transfer_legs,
)
from utils import calculate_score, compute_baggage_penalty


@dataclass(frozen=True)
class Ticket:
    """Un billet : ce qui s'achète d'un bloc, avec UNE franchise bagage.

    `directions` est le nombre de trajets simples couverts — 2 pour un
    aller-retour, 1 pour un one-way. C'est l'unité de facturation du bagage.
    """
    legs: tuple[TfsLeg, ...]
    trip: str
    directions: int


def outbound_segments_field(leg: TfsLeg) -> str:
    """Sérialise l'aller d'une offre aller-retour, ou rend `""`.

    La vérification a lieu ICI parce que c'est le dernier endroit où les vrais
    points extrêmes du tronçon sont connus. Si `leg.segments` ne couvre pas
    le tronçon de bout en bout (ex. un CDG→LIM via AMS dont la chaîne n'a pu
    être retrouvée que jusqu'à `CDG-AMS`), le sérialiser décrirait un
    tronçon DIFFÉRENT, et `is_pinnable` le validerait à tort plus tard.

    Tous les segments du tronçon sont désormais sérialisés — plus seulement
    le premier : `leg.segments` peut porter la chaîne complète d'une
    correspondance (cf. `fast_flights_patch.extract_segments_from_html`).

    Le retour n'est pas sérialisé : il n'est pas encore connu. Une page de
    résultats n'expose que les segments de l'aller.
    """
    if not is_pinnable(leg):
        return ""
    return format_segment_refs([[leg]])


def self_transfer_segments_field(billets: Sequence[Sequence[TfsLeg]]) -> str:
    """Sérialise les BILLETS d'une offre self-transfer.

    Prend des groupes de tronçons et non des tronçons plats : depuis que le
    long-courrier s'achète en aller-retour, leg2 et leg3 sont un seul
    contrat. Un voyage via hub compte donc trois billets — court-courrier
    aller, long-courrier A/R, court-courrier retour — et non quatre.

    Tout ou rien : enrichir une partie seulement donnerait un prix qui ne
    correspond à aucun voyage réel. Chaque tronçon garde TOUS ses segments,
    pour la même raison qu'`outbound_segments_field`.
    """
    plats = [leg for billet in billets for leg in billet]
    if not all(is_pinnable(leg) for leg in plats):
        return ""
    return format_segment_refs([list(billet) for billet in billets])


def tickets_for_offer(offer: FlightOffer) -> tuple[Ticket, ...]:
    """Décompose une offre en billets.

    `offer.segments` vide signifie « non enrichissable » — la garde a été posée
    à la sérialisation, il n'y a rien à revalider.

    Pour un aller-retour classique, le tronçon retour est construit depuis les
    champs de l'offre et laissé **non épinglé** : son numéro de vol n'est pas
    encore connu, et c'est l'étape d'épinglage de Task 10 qui le découvrira.

    Chaque tronçon est reconstruit avec TOUS ses segments (une correspondance
    peut en porter plusieurs). Un tronçon d'aller-retour, aller comme retour
    connu, prend ses points extrêmes de l'OFFRE (`from_airport`/`to_airport`) :
    déduits de ses segments, `is_pinnable` serait vrai par construction et un
    `CDG-AMS` seul passerait pour un CDG→AMS complet — l'offre serait alors
    tarifée sur un autre itinéraire que celui classé. Les extrémités déduites
    des segments ne survivent que pour les billets self-transfer, dont aucun
    champ de l'offre ne porte les points extrêmes.

    Une chaîne self-transfer qui n'est pas contiguë, pas fermée sur
    `from_airport` ou qui n'atteint jamais `to_airport` rend `()` de même
    (garde partagée `self_transfer_legs`).

    Un aller qui ne couvre pas le voyage rend `()` : l'appelant l'annonce
    (`not-pinnable`) au lieu de tarifer un autre vol.
    """
    per_ticket = parse_segment_refs_field(offer.segments)
    if not per_ticket:
        return ()

    if offer.self_transfer:
        # Même garde que le lien (`offer_booking_urls`) : une chaîne qui ne
        # décrit pas CE voyage ne se tarife pas.
        # Un billet à DEUX tronçons est un aller-retour : le facturer en
        # deux allers simples irait chercher deux prix unidirectionnels
        # pour le long-courrier et écraserait le prix A/R — la surtaxe que
        # ce montage existe pour fuir, réintroduite par l'enrichissement.
        # `directions` est aussi l'unité de facturation du bagage.
        return tuple(
            Ticket(legs=tuple(billet),
                   trip="round-trip" if len(billet) > 1 else "one-way",
                   directions=len(billet))
            for billet in self_transfer_legs(offer, per_ticket)
        )

    outbound = TfsLeg(
        date=per_ticket[0][0][0].date, from_iata=offer.from_airport,
        to_iata=offer.to_airport, segments=per_ticket[0][0],
    )
    if not is_pinnable(outbound):
        return ()
    ret_tickets = parse_segment_refs_field(offer.segments_retour)
    # Extrémités de l'OFFRE, pas des segments : déduites des segments,
    # `is_pinnable` serait vrai par construction (cf. `offer_booking_urls`).
    known_return = (
        TfsLeg(date=ret_tickets[0][0][0].date, from_iata=offer.to_airport,
               to_iata=offer.from_airport, segments=ret_tickets[0][0])
        if ret_tickets else None
    )
    inbound = (
        known_return
        if known_return is not None and is_pinnable(known_return)
        # Retour inconnu — ou connu partiellement, ce que `is_pinnable`
        # refuse comme partout : non épinglé, et c'est l'étape d'épinglage
        # qui le découvrira. Le laisser nu est correct ; l'inventer ne le
        # serait pas.
        else TfsLeg(date=offer.retour_date, from_iata=offer.to_airport,
                    to_iata=offer.from_airport)
    )
    return (Ticket(legs=(outbound, inbound), trip="round-trip", directions=2),)





def apply_panels(
    offer: FlightOffer,
    panels: Sequence[BookingPanel],
    requirement: str,
    stage: str = "",
) -> FlightOffer:
    """Applique les panneaux lus à une offre, et la reclasse.

    `stage` est la raison pour laquelle aucun panneau n'a été lu — ou, avec
    des panneaux, le constat que la lecture est dégradée (`degraded:…`) ; sans
    lui, `"ok"`. Sans panneau et sans raison, l'offre garde celle qu'elle
    portait déjà.

    Sans aucun panneau, l'offre garde son prix affiché et ne reçoit aucune
    pénalité : une lecture manquée ne doit pas dégrader une offre.
    """
    if not panels:
        return replace(
            offer, prix_reservable=offer.prix_billet,
            enrichment_stage=stage or offer.enrichment_stage,
        )

    # `offer` porte déjà `segments_retour` à ce stade : l'appelant le lui a
    # posé juste avant. Calculer le lien ICI plutôt que dans l'appelant
    # garantit qu'il décrit l'offre telle qu'elle sera rendue.
    urls = offer_booking_urls(offer, locale=config.BOOKING_PANEL_LOCALE)

    tickets = tickets_for_offer(offer)
    # C'est `enrich_offer_async` (Task 10) qui garantit le tout-ou-rien : elle
    # n'appelle `apply_panels` qu'avec autant de panneaux que de billets, et
    # garde le prix affiché dès qu'un seul billet manque. `tickets_for_offer`,
    # elle, ne connaît même pas `panels`. Le repli ci-dessous suppose alors un
    # aller-retour (2 directions) — hypothèse qui ne devrait jamais s'exercer
    # en production, puisqu'un appelant correct ne va chercher des panneaux
    # que pour une offre dont `tickets_for_offer` a déjà réussi (cf.
    # l'invariant documenté sur `offer.segments`). Il ne couvre ici que les
    # offres de test qui omettent `segments`.
    directions = [t.directions for t in tickets] or [2] * len(panels)
    # Même repli que `directions` ci-dessus, pour la même raison : les offres
    # de test qui omettent `segments` n'ont pas de billets pour nommer leurs
    # tronçons, donc on retombe sur la route globale de l'offre.
    routes = (
        [f"{t.legs[0].from_iata}→{t.legs[0].to_iata}" for t in tickets]
        or [f"{offer.from_airport}→{offer.to_airport}"] * len(panels)
    )

    # Un lien PAR BILLET, préfixé par sa route — même motif que `detail`
    # ci-dessous. `offer_booking_url` (singulier) rendait `urls[0]`, donc sur
    # une offre à trois billets deux liens sur trois étaient calculés puis
    # JETÉS : l'encadré du rapport disait « à réserver en billets séparés »
    # sans donner de quoi le faire. Trouvé le 2026-11-06 sur une offre réelle.
    # `zip` tronque volontairement : une chaîne non épinglable rend `()`, donc
    # aucun lien, jamais un lien qui décrirait un autre voyage.
    liens = " | ".join(f"{r}:{u}" for r, u in zip(routes, urls))

    bookable = sum(panel.cheapest.price for panel in panels)
    vendors = " + ".join(panel.cheapest.vendor for panel in panels)
    penalty = compute_baggage_penalty(
        [(panel.baggage, directions[i]) for i, panel in enumerate(panels)],
        requirement,
    )
    # Préfixé par la route (spec §6) : sur une offre à 4 billets self-transfer,
    # sans lui on ne peut même pas savoir QUEL tronçon n'est pas couvert.
    detail = " | ".join(
        f"{routes[i]}:cabine={panel.baggage.carry_on},soute={panel.baggage.checked}"
        for i, panel in enumerate(panels)
    )

    return replace(
        offer,
        prix_reservable=bookable,
        vendeur=vendors,
        booking_options=format_booking_options([p.options for p in panels]),
        baggage_penalty=penalty,
        baggage_detail=detail,
        booking_url=urls[0] if urls else "",
        liens_reservation=liens,
        enrichment_stage=stage or "ok",
        score=calculate_score(
            bookable, offer.duree_min, offer.nb_escales,
            self_transfer=offer.self_transfer,
            baggage_penalty=penalty,
        ),
    )


async def _real_throttle() -> None:
    """Temporisation entre deux requêtes vers Google.

    Les constantes sont lues PAR ATTRIBUT à l'appel (`config.THROTTLE_MIN`),
    non liées à l'import : `from config import THROTTLE_MIN` gèlerait le nom
    et rendrait tout monkeypatch inopérant.
    """
    import config

    await asyncio.sleep(
        random.uniform(config.THROTTLE_MIN, config.THROTTLE_MAX)
    )


Throttle = Callable[[], Awaitable[None]]


_filet_tentatives = 0
_filet_resolutions = 0
_filet_sautees = 0


def filet_resolutions() -> int:
    """Combien de chaînes absentes le filet a RÉCUPÉRÉES dans ce process.

    Public parce que `main` le rapporte : sans ce compte le mécanisme est
    invisible et personne ne saura s'il sert encore. Même raison que
    `lectures_evitees`.
    """
    return _filet_resolutions


def filet_sautees() -> int:
    """Combien d'offres le BORNAGE a privées de filet dans ce process."""
    return _filet_sautees


def _filet_de_production(fetch):
    """Le filet par défaut, construit avec LE TRANSPORT DE L'APPELANT.

    Pas `fetch_html_async` directement : la requête du filet échapperait
    alors à la couture `fetch=` dont tous les tests de l'enrichissement se
    servent, donc au garde-fou réseau — un test qui injecte un routeur verrait
    le filet partir sur le vrai Google.
    """
    from scrapers.filet_chaines import (
        _resoudre_par_requete, resoudre_chaine_async,
    )

    async def filet(offre):
        async def resoudre(premier, o):
            return await _resoudre_par_requete(premier, o, fetch=fetch)
        return await resoudre_chaine_async(offre, resoudre=resoudre)

    return filet


async def _tenter_le_filet(offer, resoudre_chaine, fetch, throttle):
    """Le filet, borné, au SEUL endroit où une offre serait abandonnée.

    Rend `(offre, billets, avertissements)`. Des billets vides signifient que
    l'appelant garde son étiquette `not-pinnable` : un échec du filet n'est
    jamais bloquant.

    Le bornage porte sur les TENTATIVES et non sur les succès — chacune coûte
    une page, et borner les succès ne bornerait rien les jours où le filet
    échoue souvent, soit les jours où il faut le plus le borner.

    `config.FILET_MAX_RESOLUTIONS` est lu PAR ATTRIBUT, au moment de l'appel :
    importé par valeur, le bornage ne serait pas réglable et son test
    passerait sans rien éprouver.
    """
    global _filet_tentatives, _filet_resolutions, _filet_sautees
    import config

    from scrapers.filet_chaines import amorce_de

    route = f"{offer.from_airport}→{offer.to_airport} {offer.depart_date}"

    # Les deux refus GRATUITS, avant le bornage et avant le throttle : ni
    # l'un ni l'autre ne coûte une page, et les compter laissait tout le
    # budget consommable par des refus gratuits (revue, Importantes 2 et 4).
    if offer.self_transfer:
        # `self_transfer_legs` exige que la chaîne revienne à l'aéroport de
        # départ : un tronçon aller seul, le seul que ce filet sait produire,
        # ne le fera jamais. Récupérer une construction self-transfer demande
        # de résoudre le tronçon MANQUANT, ce qui est un autre chantier.
        return offer, (), (f"chaine:filet-inapplicable-self-transfer {route}",)
    if amorce_de(offer) is None:
        return offer, (), (f"chaine:sans-amorce {route} — aucun segment à "
                           f"épingler",)

    if _filet_tentatives >= config.FILET_MAX_RESOLUTIONS:
        _filet_sautees += 1
        return offer, (), (f"chaine:filet-borne {route} — "
                           f"{config.FILET_MAX_RESOLUTIONS} tentatives "
                           f"déjà faites dans ce run",)

    _filet_tentatives += 1
    await throttle()
    champ, avert = await (resoudre_chaine or _filet_de_production(fetch))(offer)
    if not champ:
        return offer, (), tuple(avert)

    resolue = replace(offer, segments=champ)
    tickets = tickets_for_offer(resolue)
    if not tickets:
        # Résolue mais toujours refusée : on ne rejoue PAS. La requête est
        # dépensée, et une seconde ne rendrait pas une autre chaîne.
        return offer, (), tuple(avert) + (
            f"chaine:resolue-mais-refusee {route}",)

    _filet_resolutions += 1
    return resolue, tickets, tuple(avert)


async def enrich_offer_async(
    offer: FlightOffer, *, locale: str, requirement: str,
    fetch=fetch_html_async, throttle: Throttle = _real_throttle,
    capturer=None, memo=None, resoudre_chaine=None,
) -> tuple[FlightOffer, tuple[str, ...]]:
    """Lit tous les billets d'une offre, ou aucun.

    Tout-ou-rien : sommer une partie des billets rendrait `prix_reservable`
    artificiellement bas et ferait remonter l'offre à tort. L'offre ne porte
    que son prix total, donc il n'existe aucun moyen de compléter proprement.

    `throttle` est attendu AVANT CHAQUE fetch, pas une fois par offre : un
    aller-retour en émet 2 (épinglage puis panneau), un self-transfer jusqu'à
    4, coup sur coup sans lui. La docstring de `_real_throttle` dit
    « entre deux requêtes », et les deux autres scrapers du projet dorment
    avant chaque fetch réseau — le risque de grappe a été confirmé pendant
    la mesure (spec §11).
    """
    tickets = tickets_for_offer(offer)
    filet_avert: tuple[str, ...] = ()
    if not tickets:
        # Le filet, troisieme temps de la spec §4 : tenter une resolution
        # avant d'abandonner. C'est le SEUL site ou il se declenche, et c'est
        # ce qui le borne a ~6 requetes par run — `enrich_offer_async` n'est
        # appelee que pour les offres de la coupe affichee.
        offer, tickets, filet_avert = await _tenter_le_filet(
            offer, resoudre_chaine, fetch, throttle)
    if not tickets:
        stage = (
            f"not-pinnable:{offer.from_airport}→{offer.to_airport}"
            f" {offer.depart_date}"
        )
        return (
            replace(offer, prix_reservable=offer.prix_billet,
                    enrichment_stage=stage),
            (stage,) + filet_avert,
        )

    panels, warnings = [], []
    # Billets dont le panneau est exploitable mais dégradé (ligne vendeur
    # perdue) : lus, donc pas « partial », mais pas « ok » non plus.
    degraded = 0
    # Le retour résolu était jeté avec la variable locale `legs`. Le garder est
    # ce qui sépare un lien vers la RÉSERVATION d'un lien vers une page de
    # résultats — et il ne coûte rien de plus : le fetch a déjà eu lieu.
    resolved_return = ""
    for ticket in tickets:
        legs = ticket.legs
        # Épinglage : seul un aller-retour arrive avec un retour non épinglé.
        if ticket.trip == "round-trip" and not legs[-1].segments:
            await throttle()
            try:
                segments = await resolve_return_segments_async(
                    legs, locale=locale, fetch=fetch
                )
            except Exception as e:
                # Même traitement que `fetch_panel_async`, qui attrape déjà ses
                # exceptions en `panel:exception:<Type>`. Sans cette garde, un
                # échec réseau transitoire sur l'épinglage remontait jusqu'à
                # `asyncio.gather` et emportait TOUT le lot de finalistes.
                warnings.append(
                    f"pin:exception:{type(e).__name__}: {_cause_courte(str(e))} "
                    f"{offer.from_airport}→{offer.to_airport} {offer.depart_date}"
                )
                continue
            if segments is None:
                warnings.append(
                    f"return-segments:empty {offer.from_airport}→"
                    f"{offer.to_airport} {offer.depart_date}"
                )
                continue
            # Google n'expose que le PREMIER segment d'un tronçon (cf.
            # `parse_segment_refs`) : sur un retour à escale, la ligne
            # découverte ne couvre que son premier bond (ex. LIM→BOG pour un
            # vrai retour LIM→CDG via Bogotá). Assigner ce segment partiel
            # produirait un `FlightData` dont les points extrêmes déclarés
            # (`legs[-1].from_iata`/`to_iata`) contredisent le `Segment`
            # pinné : Google rend alors une page de réservation VIDE, qui ne
            # timeout que 30 s plus tard sous `panel:exception:TimeoutError`
            # — une cause réseau, alors que la cause réelle est une requête
            # contradictoire construite ICI. `is_pinnable` encode déjà
            # exactement ce prédicat (même garde que `outbound_segments_field`
            # pour l'aller) : on le réutilise plutôt que de le dupliquer, et
            # on échoue AVANT le fetch panneau plutôt qu'après.
            if not is_pinnable(replace(legs[-1], segments=segments)):
                first, last = segments[0], segments[-1]
                warnings.append(
                    f"return-segments:mismatch {legs[-1].from_iata}→"
                    f"{legs[-1].to_iata} {legs[-1].date} : segment reçu "
                    f"{first.from_iata}→{last.to_iata} "
                    f"({first.carrier}{first.number}) — Google n'expose que "
                    f"le premier segment d'un tronçon, donc un retour avec "
                    f"escale n'est pas épinglable"
                )
                continue
            legs = legs[:-1] + (replace(legs[-1], segments=segments),)
            resolved_return = format_segment_refs([[legs[-1]]])

        async def _lire():
            # La temporisation est DANS le chargement : une lecture
            # servie par le mémo n'émet aucune requête, donc elle ne
            # doit pas payer de pause. C'est la moitié de l'économie —
            # l'autre étant la requête elle-même.
            await throttle()
            return await fetch_panel_async(
                legs, trip=ticket.trip, locale=locale, fetch=fetch
            )

        if memo is None:
            result = await _lire()
        else:
            result = await memo.obtenir(
                build_tfs(legs, trip=ticket.trip), _lire)
        if result.panel is None:
            warnings.append(
                f"{result.stage} {offer.from_airport}→{offer.to_airport} "
                f"{offer.depart_date}"
            )
            continue
        if result.stage != "ok":
            # Le panneau reste exploitable (`result.panel` n'est pas None),
            # mais une ligne vendeur a été perdue en silence par
            # `parse_booking_options` (C2) — si c'était la moins chère,
            # `prix_reservable` revient trop haut sans que rien ne le dise.
            degraded += 1
            warnings.append(
                f"{result.stage} {offer.from_airport}→{offer.to_airport} "
                f"{offer.depart_date}"
            )
        panels.append(result.panel)

    if len(panels) != len(tickets):
        # Une seule étiquette, agrégée : les causes par billet restent dans
        # `warnings`, leur canal.
        stage = (
            f"partial:{len(panels)}/{len(tickets)} billets lus — prix affiché "
            f"conservé pour {offer.from_airport}→{offer.to_airport} "
            f"{offer.depart_date}"
        )
        warnings.append(stage)
        return (
            replace(offer, prix_reservable=offer.prix_billet,
                    enrichment_stage=stage),
            tuple(warnings),
        )

    # Les liens, capturés ICI parce que le panneau est déjà chargé : la
    # passe d'enrichissement a payé ce coût, et le refaire ailleurs le
    # paierait deux fois. Les vendeurs sont dédupliqués en gardant l'ordre
    # — un self-transfer a plusieurs panneaux qui peuvent partager un
    # vendeur, et cliquer deux fois le même coûte une requête pour rien.
    # Les liens. La capture EST un chargement de page : `fetch_html_async`
    # ferme son contexte dès qu'il a rendu le HTML, donc la page du panneau
    # n'existe plus ici (ledger 10bis). Deux conséquences :
    #
    #   — elle passe par `throttle`, comme tout fetch du module
    #     (invariant I3) ; c'était le seul à y échapper, et le risque de
    #     grappe a été confirmé en mesure ;
    #   — sans vendeur, pas de capture : ce serait une page chargée pour
    #     rien.
    #
    # Les vendeurs sont dédupliqués en gardant l'ordre — un self-transfer a
    # plusieurs panneaux qui partagent souvent leurs agences.
    liens_champ = ""
    vendeurs = list(dict.fromkeys(
        o.vendor for panel in panels for o in panel.options))
    if capturer is not None and vendeurs:
        from scrapers.ota_links import format_liens

        await throttle()
        try:
            liens, warns_liens = await capturer(vendeurs)
            liens_champ = format_liens(liens)
            warnings.extend(warns_liens)
        except Exception as exc:
            # Un lien est ADDITIF : sa perte ne doit jamais coûter l'offre.
            warnings.append(f"lien:irrecuperable ({type(exc).__name__})")

    enriched = apply_panels(
        replace(offer, segments_retour=resolved_return or offer.segments_retour,
                liens_ota=liens_champ),
        panels, requirement,
        # Une seule étiquette agrégée ; le détail par billet est dans
        # `warnings`. Les avertissements bagage et divergence de prix ci-dessous
        # n'y entrent pas : ils qualifient une lecture réussie, ils n'en
        # signalent pas une dégradée.
        stage=(f"degraded:{degraded}/{len(tickets)} billets" if degraded else ""),
    )
    for warning in (baggage_unknown_warning(enriched, panels),
                    price_divergence_warning(enriched)):
        if warning is not None:
            warnings.append(warning)
    return enriched, tuple(warnings)


def baggage_unknown_warning(
    offer: FlightOffer, panels: Sequence[BookingPanel],
) -> str | None:
    """Signale une franchise non déterminée, EN CITANT LE TEXTE BRUT.

    `parse_baggage` est pure et ne journalise rien : c'est donc ici que le
    signal doit sortir. Sans le texte brut, un changement de formulation côté
    Google rendrait la pénalité de soute silencieusement inopérante — et c'est
    exactement le genre de panne qu'on ne découvrirait jamais.
    """
    from scrapers.booking_panel import BAGGAGE_UNKNOWN

    unknown = [
        panel.baggage for panel in panels
        if BAGGAGE_UNKNOWN in (panel.baggage.carry_on, panel.baggage.checked)
    ]
    if not unknown:
        return None
    return (
        f"baggage-unknown {offer.from_airport}→{offer.to_airport} "
        f"{offer.depart_date} : franchise non reconnue, aucune pénalité "
        f"appliquée. Texte brut : {unknown[0].raw!r}"
    )


def ecart_equivalence(offer: FlightOffer) -> float | None:
    """Écart relatif entre le prix de recherche et le minimum du panneau.

    `prix_billet` porte le prix de recherche (celui des agences, quand le jeton
    d'URL agit) ; `prix_reservable` est le minimum lu au panneau. Les deux
    doivent coïncider : mesurés identiques au centime le 2026-10-21 (571 € et
    701 €). L'équivalence est la normale, l'écart est le signal — et le MÊME
    écart surveille deux choses sans un chargement de plus : que le jeton
    d'URL agit toujours, et que Google a rendu l'itinéraire qu'on a classé.

    Rend `None` quand l'un des deux prix manque : pas d'écart à mesurer.
    Rend un écart en valeur absolue, rapporté au prix de recherche.
    """
    if offer.prix_reservable <= 0 or offer.prix_billet <= 0:
        return None
    return abs(offer.prix_billet - offer.prix_reservable) / offer.prix_billet


def offre_auditable(offer: FlightOffer) -> bool:
    """Seules les offres dont le panneau a été LU disent quelque chose.

    Sans lecture, `apply_panels` recopie `prix_billet` dans `prix_reservable` :
    l'écart vaudrait zéro par construction, et compter ces offres gonflerait
    le taux d'équivalence. Une lecture `degraded:` (ligne vendeur perdue,
    minimum possiblement trop haut) est déjà déclarée par son étiquette : y
    voir en plus une rupture d'équivalence serait une fausse alarme.
    """
    return bool(offer.vendeur) and not offer.enrichment_stage.startswith("degraded")


def audit_equivalence(offers: Sequence[FlightOffer]) -> tuple[int, int]:
    """(offres auditées, dont l'écart dépasse la tolérance).

    BIAIS À DIRE : depuis que le panneau n'est lu que pour les offres
    affichées, l'échantillon est celui des offres les MOINS chères du
    classement, pas un échantillon du classement entier. Ce n'est pas un taux
    global, et l'appelant ne doit pas le présenter comme tel.
    """
    import config

    ecarts = [
        e for o in offers if offre_auditable(o)
        if (e := ecart_equivalence(o)) is not None
    ]
    hors = sum(1 for e in ecarts if e > config.BOOKING_PANEL_EQUIVALENCE_TOLERANCE)
    return len(ecarts), hors


def price_divergence_warning(offer: FlightOffer) -> str | None:
    """Signale une rupture d'équivalence entre prix de recherche et panneau.

    Son but n'est pas de douter du prix : c'est de soupçonner que Google a
    rendu un AUTRE itinéraire que celui classé — ou que le jeton d'URL
    n'agit plus. Les deux se manifestent par le même écart, d'où un message
    qui nomme les causes plausibles plutôt que d'en deviner une.

    Une troisième cause existe quand `prix_billet` vient d'un CSV rechargé
    (`main_google_only` et `main_self_transfer_only` rechargent chacun une
    moitié de l'offre ; ce projet a mesuré +12 % de dérive en 2h) : le prix a
    pu bouger avant la lecture du panneau. Cette fonction ignore QUAND le CSV
    a été écrit, donc elle la nomme aussi.

    On avertit sans corriger — l'offre reste classée sur ce qui a été lu.
    """
    import config

    if not offre_auditable(offer):
        return None
    ecart = ecart_equivalence(offer)
    if ecart is None or ecart <= config.BOOKING_PANEL_EQUIVALENCE_TOLERANCE:
        return None
    sens = (
        "au-dessus du" if offer.prix_reservable > offer.prix_billet
        else "en dessous du"
    )
    return (
        f"price-equivalence {offer.from_airport}→{offer.to_airport} "
        f"{offer.depart_date} : minimum du panneau {offer.prix_reservable:.0f} € "
        f"{sens} prix de recherche {offer.prix_billet:.0f} € "
        f"({ecart * 100:.0f} % d'écart, tolérance "
        f"{config.BOOKING_PANEL_EQUIVALENCE_TOLERANCE * 100:.0f} %) — soit "
        f"Google a rendu un autre itinéraire que celui classé, soit le jeton "
        f"d'URL n'agit plus, soit le prix de recherche vient d'un CSV et n'est "
        f"plus contemporain du panneau. Ouvrir le lien de l'offre pour "
        f"trancher ; si l'écart est systématique, relire le régime en fin de run."
    )


#: Seul format que les parseurs de `booking_panel.py` comprennent (virgule des
#: milliers, ordinaux anglais) — cf. le commentaire de `config.BOOKING_PANEL_LOCALE`.
_SUPPORTED_LOCALE = "en-US"


def _validate_before_spending_network(requirement: str, locale: str) -> None:
    """Échoue avant le premier fetch, pas après ~50 (I2).

    `requirement` et `BOOKING_PANEL_LOCALE` sont fixes pour tout le run : une
    faute de frappe dans l'un ou l'autre ne se découvrirait sinon qu'après
    avoir déjà payé le réseau pour chaque finaliste, un par un, avec le même
    message répété une fois par offre du classement.

    `compute_baggage_penalty` porte déjà la liste des valeurs admises pour
    `requirement` et lève un `ValueError` diagnostique — on la déclenche ici
    sur une liste vide plutôt que de dupliquer cette liste. La locale n'a pas
    cette fonction à réutiliser : ses parseurs supposent silencieusement le
    format en-US, donc on la fige ici explicitement.
    """
    compute_baggage_penalty([], requirement)
    if locale != _SUPPORTED_LOCALE:
        raise ValueError(
            f"BOOKING_PANEL_LOCALE inconnu : {locale!r} (attendu "
            f"{_SUPPORTED_LOCALE!r} — les parseurs de booking_panel.py ne "
            f"comprennent que ce format)"
        )


_lectures_evitees = 0


def lectures_evitees() -> int:
    """Combien de chargements de panneau le mémo a épargnés.

    Public parce que `main` le rapporte : sans ce compte, l'économie
    reste invisible et personne ne saura si le mécanisme sert encore.
    """
    return _lectures_evitees


async def enrich_offers_async(
    offers: Sequence[FlightOffer], *, locale: str,
    requirement: str, fetch=fetch_html_async, throttle: Throttle = _real_throttle,
    a_afficher: Sequence[FlightOffer] | None = None,
) -> tuple[list[FlightOffer], list[str]]:
    """Enrichit les finalistes et les reclasse sur le prix réservable.

    `a_afficher` : les offres dont le panneau est RÉELLEMENT lu. Le prix
    d'agence arrive désormais avec la recherche, donc le panneau ne sert
    plus à classer — seulement au vendeur, à la franchise bagage et aux
    liens, soit à ce que le rapport imprime. Les autres offres restent dans
    le classement et concourent normalement, sur leur prix de recherche ;
    on ne fait que ne pas charger leur page (chaque chargement coûte au
    compte Google connecté). `None` garde l'ancien comportement : tout lire.
    L'appartenance se juge à l'ÉGALITÉ, pas à l'identité : une copie de
    l'offre doit rester lue, sinon la lecture s'éteindrait sans bruit.

    Ne rend QUE les offres enrichies : mélanger des prix affichés et des prix
    réservables dans un même tableau rendrait le classement malhonnête.
    """
    _validate_before_spending_network(requirement, locale)
    # UN mémo pour toute la passe, partagé entre les workers : c'est
    # entre offres que les doublons apparaissent, pas à l'intérieur
    # d'une offre. Mesuré le 2026-10-18 : 159 lectures pour 93 URL
    # distinctes, soit 41 % de la charge.
    memo = MemoPanneaux()
    global _lectures_evitees
    # AUCUNE coupe. La remise va de 3,4 % à 30 % selon l'offre, donc un
    # tri sur le prix AFFICHÉ ne dit rien de l'ordre après remise :
    # écarter sur ce critère revient à parier que l'offre écartée n'avait
    # pas la plus grosse remise. C'est précisément le pari que Plus Ultra
    # — 676 € affichés, 471 € chez eDreams — fait perdre.
    finalists = list(offers)
    semaphore = asyncio.Semaphore(PARALLEL_WORKERS)
    warnings: list[str] = []

    async def one(offer: FlightOffer):
        if a_afficher is not None and offer not in a_afficher:
            # Pas de panneau, pas de fetch, pas de throttle : l'offre
            # passe telle quelle, avec son prix de recherche.
            return offer, ()
        async with semaphore:
            # La temporisation elle-même est désormais dans
            # `enrich_offer_async`, AVANT CHAQUE fetch (I3) — un aller-retour
            # en émet 2, un self-transfer jusqu'à 4, et une seule pause par
            # offre les laissait partir coup sur coup.
            return await enrich_offer_async(
                offer, locale=locale, requirement=requirement, fetch=fetch,
                throttle=throttle, memo=memo,
            )

    # `asyncio.gather` préserve l'ordre des coroutines passées en entrée :
    # c'est ce qui rend ce `zip` valide, `results[i]` correspond bien à
    # `finalists[i]`.
    results = await asyncio.gather(
        *(one(offer) for offer in finalists), return_exceptions=True
    )
    _lectures_evitees += memo.lectures_evitees
    enriched = []
    for offer, result in zip(finalists, results):
        if isinstance(result, BaseException):
            # Un finaliste qui lève ne doit pas emporter les autres. Cause
            # distincte de pin:/panel: — ici c'est l'enrichissement lui-même
            # qui a échoué, pas une étape réseau nommée : c'est le SEUL tag
            # qui signifie « bug de code » plutôt que « réseau », donc le
            # seul où le traceback complet (pas seulement le type) vaut la
            # place qu'il prend — sans lui, une ligne identique par
            # offre du classement ne pointe vers rien (I2).
            tb = "".join(traceback.format_exception(result)).rstrip()
            warnings.append(
                f"offer:exception:{type(result).__name__}: {result} "
                f"{offer.from_airport}→{offer.to_airport} {offer.depart_date}\n{tb}"
            )
            continue
        enriched_offer, offer_warnings = result
        warnings.extend(offer_warnings)
        # Conservée MÊME sans vendeur. Le filtre d'avant ne gardait que les
        # offres dont le panneau avait été lu, au motif qu'un tableau mêlant
        # prix affichés et prix réservables serait malhonnête. Le run du
        # 2026-10-17 a chiffré ce raisonnement : 23 panneaux échoués sur 25,
        # et un classement final de DEUX offres sur 55 — avec cette
        # propriété absurde que l'échec PARTIEL était pire que l'échec
        # total, puisque `main` ne se protège que du cas « aucun panneau ».
        #
        # Ce qui préserve l'honnêteté sans perdre les offres : une offre non
        # enrichie est classée sur son prix affiché, donc sur son pire cas.
        # Elle ne peut qu'être sous-estimée, jamais survendue, et
        # `prix_reservable == 0` garde la provenance lisible. Le calcul de
        # remise, lui, écarte déjà ces offres (`prix_reservable > 0`).
        enriched.append(enriched_offer)

    enriched.sort(key=lambda o: o.score)
    return enriched, warnings
