"""Self-transfer builder : combine 2 vols séparés (avec cache)"""

import asyncio
import random
from dataclasses import dataclass
from datetime import date, timedelta
from fast_flights import FlightData, Passengers, get_flights

from config import (
    SELF_TRANSFER_LEG_PRICE_CEILING,
    THROTTLE_MIN, THROTTLE_MAX,
    SELF_TRANSFER_HUBS, MAX_LAYOVER_HOURS,
    SELF_TRANSFER_MAX_COMBOS, SELF_TRANSFER_LEGS_PER_SEARCH,
    SELF_TRANSFER_TEST_DAY_BEFORE, USE_CACHE,
    PARALLEL_WORKERS,
)
from models import FlightOffer
from self_transfer_query import LegQuery
from trip_adapter import to_legacy_combos
from utils import (
    parse_price, parse_duration_to_minutes, format_duration,
    calculate_layover_minutes,
    calculate_score, min_layover_minutes,
)
from scrapers.prix import origine_commune, origine_courante
from cache import get_leg_cache, save_leg_cache


def collect_leg_queries(
    combos: list[tuple], hubs: list[str],
) -> set[LegQuery]:
    """Ensemble des recherches one-way nécessaires — sans aucun appel réseau.

    Première des trois passes. Son intérêt : plusieurs combos partagent
    massivement leurs legs (même date_aller, même départ, hubs communs). En
    collectant d'abord l'ensemble des clés uniques, on ne paie chaque recherche
    qu'une fois, là où l'ancienne boucle imbriquée la réémettait par combo.

    Les 6 requêtes par (combo, hub) sont celles de l'implémentation d'origine :
    leg1 jour J, leg1 veille, leg2, leg3, leg4 jour R, leg4 lendemain.
    """
    queries: set[LegQuery] = set()
    for date_aller, date_retour, _duration, dep, arrival in combos:
        for hub in hubs:
            if hub == dep or hub == arrival:
                continue
            # Court-courrier : allers simples, panachables entre eux.
            queries.add(LegQuery(date_aller, None, dep, hub))          # leg1 jour J
            queries.add(LegQuery(date_retour, None, hub, dep))         # leg4 jour R
            # Long-courrier : UN aller-retour. Mesuré le 2026-10-17, c'est
            # 90 % du prix d'une offre self-transfer (1142 € sur 1263), et
            # la partie que la tarification unidirectionnelle punit le plus
            # durement.
            queries.add(LegQuery(date_aller, date_retour, hub, arrival))
            if SELF_TRANSFER_TEST_DAY_BEFORE:
                queries.add(
                    LegQuery(date_aller - timedelta(days=1), None, dep, hub))
                queries.add(
                    LegQuery(date_retour + timedelta(days=1), None, hub, dep))
    return queries


@dataclass(frozen=True)
class _Ligne:
    """La forme minimale qu'attend `resolve_long_haul_async`, relisible
    depuis le cache. Un `ItineraryRow` complet n'est pas sérialisable tel
    quel — ses `SegmentRef` sont des objets — et seuls les horaires sont
    nécessaires au calcul de correspondance.

    Les horaires sont COMPLETS et DATÉS : la date est load-bearing, un
    long-courrier vers l'est atterrissant le lendemain."""
    depart_date_heure: str | None
    arrivee_date_heure: str | None
    name: str = ""
    segments: tuple = ()


def _ligne_depuis(donnees: dict) -> "_Ligne":
    """Reconstruit une `_Ligne` depuis sa forme sérialisable.

    Partagé par le chemin réseau et le chemin cache, délibérément : deux
    reconstructions divergeraient, et c'est exactement ainsi que les
    segments s'étaient perdus d'un seul côté.
    """
    from scrapers.booking_panel import SegmentRef

    # Une entrée qui ne porte pas la clé attendue vient d'un SCHÉMA
    # antérieur. La tolérer par `.get()` produirait une ligne aux horaires
    # nuls, que l'appelant rejetterait comme « illisible » — donc une
    # panne là où il fallait un défaut de cache. On lève, et l'appelant
    # repart au réseau.
    if "depart_date_heure" not in donnees:
        raise TypeError("schéma de cache antérieur")

    brut = donnees.get("segments") or ()
    return _Ligne(
        depart_date_heure=donnees.get("depart_date_heure"),
        arrivee_date_heure=donnees.get("arrivee_date_heure"),
        name=donnees.get("name", ""),
        segments=tuple(
            g if isinstance(g, SegmentRef) else SegmentRef(*g) for g in brut),
    )


async def _resoudre_long_courrier(query, options, *, k, fetch=None):
    """Résolveur réel : épingle l'aller et lit les retours offerts.

    Isolé dans sa propre fonction pour que `fetch_legs_async` reste
    testable sans réseau — même couture que le paramètre `search`.
    """
    from cache import get_return_cache, save_return_cache
    from scrapers.booking_panel import (
        ROWS_READY, TfsLeg, build_tfs, fetch_html_async, is_pinnable,
        parse_itinerary_rows, search_url,
    )
    from scrapers.long_haul import resolve_long_haul_async
    from self_transfer_query import cle_retour

    fetch = fetch or fetch_html_async

    async def une(query_, aller):
        segments_aller = tuple(getattr(aller, "segments", ()) or ())
        sonde = TfsLeg(date=query_.depart.isoformat(),
                       from_iata=query_.origine, to_iata=query_.destination,
                       segments=segments_aller)
        if not is_pinnable(sonde):
            # Deux pannes évitées d'un coup. Un `tfs` sans segment
            # n'épingle NI l'aller NI le retour : Google rendrait la liste
            # générale des allers, et on prendrait l'horaire d'un ALLER
            # pour celui du retour. Et `cle_retour` produirait une clé sans
            # numéros de vol, donc deux allers distincts partageraient leur
            # cache — le piège même que la clé existe pour fermer.
            raise ValueError("aller non épinglable")

        cle = cle_retour(query_, aller)
        if USE_CACHE:
            vu = get_return_cache(cle)
            if vu is not None:
                if not vu:
                    return None            # cache négatif : pas de retour
                try:
                    return _ligne_depuis(vu)
                except TypeError:
                    # Une entrée écrite par un SCHÉMA antérieur. Le
                    # renommage des horaires a changé la forme sans changer
                    # la clé, donc les anciennes entrées se relisent et
                    # faisaient planter la reconstruction — en plein run.
                    # Une entrée qu'on ne sait plus relire vaut une
                    # ABSENCE : perdre une entrée coûte une requête,
                    # planter coûte l'offre.
                    pass

        # AVANT la requête, jamais à l'écriture : voir `search_with_retry_async`.
        origine = origine_courante()
        legs = [
            sonde,
            TfsLeg(date=query_.retour.isoformat(),
                   from_iata=query_.destination, to_iata=query_.origine,
                   segments=()),
        ]
        html = await fetch(
            search_url(build_tfs(legs, trip="round-trip"), locale="en-US"),
            ROWS_READY)
        lignes = [r for r in parse_itinerary_rows(html)
                  if r.depart_date_heure and r.arrivee_date_heure]
        if not lignes:
            if USE_CACHE:
                save_return_cache(cle, {}, origine=origine)
            return None
        # Le moins cher LISIBLE, et jamais une donnée absente déguisée en
        # donnée favorable. Traiter `price=None` comme 0 € faisait gagner
        # systématiquement la ligne sans prix — donc des horaires
        # arbitraires, donc une correspondance jugée sur le mauvais
        # itinéraire. Même règle que `resolve_return_segments_async` : un
        # seul candidat se prend tel quel, plusieurs se départagent sur un
        # prix lisible, et aucun prix lisible échoue plutôt que de trancher.
        if len(lignes) == 1:
            meilleure = lignes[0]
        else:
            tarifees = [r for r in lignes if r.price is not None]
            if not tarifees:
                if USE_CACHE:
                    save_return_cache(cle, {}, origine=origine)
                return None
            meilleure = min(tarifees, key=lambda r: r.price)
        # Les SEGMENTS voyagent aussi, et ce n'est pas optionnel : sans
        # eux le tronçon retour n'est jamais épinglable, donc
        # `self_transfer_segments_field` rend "" et AUCUNE offre
        # self-transfer ne porte de billets. Mesuré : 0 sur 32.
        #
        # Un `SegmentRef` n'est pas sérialisable en JSON tel quel : on
        # l'encode en liste de ses cinq champs, tous des chaînes.
        donnees = {"depart_date_heure": meilleure.depart_date_heure,
                   "arrivee_date_heure": meilleure.arrivee_date_heure,
                   "name": "",
                   "segments": [
                       [g.from_iata, g.to_iata, g.carrier, g.number, g.date]
                       for g in (meilleure.segments or ())
                   ]}
        if USE_CACHE:
            save_return_cache(cle, donnees, origine=origine)
        return _ligne_depuis(donnees)

    return await resolve_long_haul_async(
        query, options, k=k, resoudre=une)


async def fetch_legs_async(
    queries: set[LegQuery], *, search=None, resoudre=None,
) -> tuple[dict[LegQuery, list], list[str]]:
    """Résout chaque clé exactement une fois, en parallèle.

    Deuxième passe. Le throttle et le cache disque restent ceux de
    `search_leg` ; ce qui change, c'est qu'une clé n'est demandée qu'une
    fois et que les requêtes se recouvrent au lieu de s'enchaîner.

    Un échec isolé donne une liste vide pour cette clé, jamais une exception
    propagée : une combinaison manquante vaut mieux qu'un run perdu.
    """
    search = search or search_leg
    resoudre = resoudre or _resoudre_long_courrier
    semaphore = asyncio.Semaphore(PARALLEL_WORKERS)
    results: dict[LegQuery, list] = {}
    avertissements: list[str] = []
    errors: list[str] = []
    lock = asyncio.Lock()

    async def resolve(key: LegQuery):
        # Le try englobe TOUT le corps, pas seulement l'appel réseau. Une
        # exception dans le throttle (random.uniform sur des bornes mal
        # configurées) ou dans l'écriture sous verrou s'échapperait vers
        # asyncio.gather — appelé sans return_exceptions=True — et perdrait
        # toutes les clés déjà résolues, pas seulement celle-ci. La fonction
        # sœur probe_leg1_prices_async porte la même structure pour la même
        # raison ; elle n'a pas de throttle, donc ce risque est propre à ici.
        try:
            async with semaphore:
                flights = await asyncio.to_thread(
                    search, key, SELF_TRANSFER_LEGS_PER_SEARCH,
                )
                # Throttle dans le sémaphore : le worker reste occupé pendant
                # la pause, comme fast_flights_scraper.process_combo.
                await asyncio.sleep(random.uniform(THROTTLE_MIN, THROTTLE_MAX))
            if key.est_aller_retour:
                # Les options A/R ne sont pas consommables telles quelles :
                # il leur manque l'horaire du retour.
                options, warns = await resoudre(
                    key, flights or [], k=2)
                async with lock:
                    results[key] = options
                    avertissements.extend(warns)
            else:
                async with lock:
                    results[key] = flights or []
        except Exception as exc:
            async with lock:
                results[key] = []
                sens = "⇄" if key.est_aller_retour else "→"
                errors.append(
                    f"{key.origine}{sens}{key.destination} "
                    f"{key.depart} ({exc!r})")

    await asyncio.gather(*(resolve(key) for key in queries))

    # Agrégé, pas un message par clé : un balayage sur un scraper connu pour
    # ses timeouts en produirait des dizaines (le run live de Phase 0 en a
    # loggé ~60 depuis les aéroports low-cost).
    if errors:
        apercu = ", ".join(sorted(errors)[:10])
        reste = f" … (+{len(errors) - 10})" if len(errors) > 10 else ""
        print(f"⚠️  {len(errors)} recherche(s) en erreur, "
              f"ignorée(s) : {apercu}{reste}")

    return results, avertissements


def combine_offers(
    combos: list[tuple],
    hubs: list[str],
    legs: dict[LegQuery, list],
    request,
) -> list[FlightOffer]:
    """Meilleure offre self-transfer par (combo, hub) — zéro appel réseau.

    Troisième passe. Reproduit la combinatoire d'origine : 4 croisements
    (leg1 jour J / veille) × (leg4 jour R / lendemain), puis sélection au score.
    Étant pure, elle est testable — ce qui était impossible tant que les appels
    réseau étaient enchâssés dans les boucles.
    """
    results: list[FlightOffer] = []

    for date_aller, date_retour, duration, dep, arrival in combos:
        for hub in hubs:
            if hub == dep or hub == arrival:
                continue

            day_before = date_aller - timedelta(days=1)
            day_after = date_retour + timedelta(days=1)

            legs1_same_day = legs.get(LegQuery(date_aller, None, dep, hub), [])
            legs1_day_before = (
                legs.get(LegQuery(day_before, None, dep, hub), [])
                if SELF_TRANSFER_TEST_DAY_BEFORE else []
            )
            long_courriers = legs.get(
                LegQuery(date_aller, date_retour, hub, arrival), [])
            legs4_same_day = legs.get(LegQuery(date_retour, None, hub, dep), [])
            legs4_day_after = (
                legs.get(LegQuery(day_after, None, hub, dep), [])
                if SELF_TRANSFER_TEST_DAY_BEFORE else []
            )

            if not long_courriers:
                continue
            if not legs1_same_day and not legs1_day_before:
                continue
            if not legs4_same_day and not legs4_day_after:
                continue

            # (legs1, date du leg1) × (legs4, date du leg4)
            outbound_variants = [(legs1_same_day, date_aller), (legs1_day_before, day_before)]
            inbound_variants = [(legs4_same_day, date_retour),
                                (legs4_day_after, day_after)]

            candidates: list[FlightOffer] = []
            for legs1, leg1_date in outbound_variants:
                if not legs1:
                    continue
                for legs4, leg4_date in inbound_variants:
                    if not legs4:
                        continue
                    candidates.extend(try_combinations(
                        legs1, long_courriers, legs4,
                        leg1_date, leg4_date,
                        date_aller, date_retour,
                        duration, dep, arrival, hub, request,
                    ))

            if candidates:
                results.append(min(candidates, key=lambda o: o.score))

    return results


def search_leg(query: LegQuery, max_results: int) -> list:
    """Cherche les vols d'un tronçon, aller simple ou aller-retour.

    L'aller simple devient un CAS PARTICULIER plutôt qu'une fonction à
    part : une seule `FlightData` et `trip="one-way"` au lieu de deux et
    `"round-trip"`. Tout le reste — cache, plafond, tri, troncature — est
    commun, donc il n'y a pas deux chemins à garder en phase.

    Pour un aller-retour, `result.flights` rend les itinéraires ALLER,
    chacun étiqueté du prix TOTAL du voyage. Le retour n'est pas encore
    choisi : c'est la résolution du retour qui le découvre.
    """
    if USE_CACHE:
        cached = get_leg_cache(query)
        if cached is not None:
            return cached[:max_results]

    trajets = [FlightData(date=query.depart.isoformat(),
                          from_airport=query.origine,
                          to_airport=query.destination)]
    if query.est_aller_retour:
        trajets.append(FlightData(date=query.retour.isoformat(),
                                  from_airport=query.destination,
                                  to_airport=query.origine))

    # AVANT la requête, jamais à l'écriture : voir `search_with_retry_async`.
    origine = origine_courante()
    try:
        result = get_flights(
            flight_data=trajets,
            trip="round-trip" if query.est_aller_retour else "one-way",
            seat="economy",
            passengers=Passengers(adults=1),
            fetch_mode="local",
        )
        if not result.flights:
            if USE_CACHE:
                save_leg_cache(query, [], origine=origine)
            return []

        # Plafond de BRUIT et non critère utilisateur : il écarte les
        # aberrations de parsing, pas les offres chères. À 5000 € il joue le
        # même rôle sur un segment et sur un aller-retour complet.
        valid = [
            f for f in result.flights
            if 30 < parse_price(f.price) < SELF_TRANSFER_LEG_PRICE_CEILING
        ]
        for f in valid:
            f.origine_prix = origine
        valid.sort(key=lambda f: parse_price(f.price))
        result_list = valid[:max_results * 2]   # cache un peu plus

        if USE_CACHE:
            save_leg_cache(query, result_list, origine=origine)
        return result_list[:max_results]
    except Exception as e:
        sens = "⇄" if query.est_aller_retour else "→"
        print(f"      ⚠️  {query.origine}{sens}{query.destination} "
              f"{query.depart}: {type(e).__name__}: {str(e)[:60]}")
        return []


def build_offer_from_legs(
    leg1, long_courrier, leg4,
    date_aller_leg1: date, date_retour_leg4: date,
    date_aller_long: date, date_retour_long: date,
    duration: int, dep: str, arrival: str, hub: str,
    request,
) -> FlightOffer | None:
    """Construit une offre à partir de trois BILLETS.

    Le voyage garde ses quatre tronçons — l'aller et le retour du
    long-courrier sont `long_courrier.aller` et `long_courrier.retour` —
    mais il ne s'achète plus qu'en trois contrats. `long_courrier.prix_total`
    est le prix de l'ALLER-RETOUR : y ajouter un prix de retour le
    compterait deux fois, ce qui est exactement le défaut corrigé ici.
    """
    try:
        leg2 = long_courrier.aller
        leg3 = long_courrier.retour
        # Les dates du long-courrier viennent de SA requête A/R et non de
        # celles du court-courrier : leg1 peut partir la VEILLE et leg4
        # revenir le LENDEMAIN, auquel cas les dériver décalait le
        # long-courrier d'un jour — dans `legs_detail` lu par l'utilisateur
        # et, plus grave, dans `retour_date` qui part au classement.
        date_aller_leg2 = date_aller_long
        date_retour_leg3 = date_retour_long
        layover_aller = calculate_layover_minutes(leg1.arrival, leg2.departure)
        layover_retour = calculate_layover_minutes(leg3.arrival, leg4.departure)
        
        if layover_aller is None or layover_retour is None:
            return None

        floor = min_layover_minutes(request.baggage)
        if not (floor <= layover_aller <= MAX_LAYOVER_HOURS * 60):
            return None
        if not (floor <= layover_retour <= MAX_LAYOVER_HOURS * 60):
            return None
        
        prix_total_billet = (parse_price(leg1.price)
                             + long_courrier.prix_total
                             + parse_price(leg4.price))
        
        if not request.accepts_price(prix_total_billet):
            return None
        
        duree_aller_min = (
            parse_duration_to_minutes(leg1.duration) +
            layover_aller +
            parse_duration_to_minutes(leg2.duration)
        )
        
        if not request.accepts_duration(duree_aller_min):
            return None
        
        airlines = [leg1.name, leg2.name, leg3.name, leg4.name]
        unique_airlines = list(dict.fromkeys(airlines))
        compagnies = " + ".join(unique_airlines)[:60]
        
        nuit_aller = "🛏️ " if layover_aller > 10 * 60 else ""
        nuit_retour = "🛏️ " if layover_retour > 10 * 60 else ""
        
        escale = f"{hub} (self-transfer{' - nuit aller' if nuit_aller else ''})"
        nb_escales = 1
        
        
        legs_detail = (
            f"Aller leg1 ({date_aller_leg1.isoformat()}): {dep}→{hub} ({leg1.name}, €{parse_price(leg1.price):.0f}, {leg1.departure}→{leg1.arrival}) "
            f"+ {nuit_aller}{layover_aller//60}h{layover_aller%60:02d} escale "
            f"+ leg2 ({date_aller_leg2.isoformat()}): {hub}→{arrival} ({leg2.name}, €{parse_price(leg2.price):.0f}, {leg2.departure}→{leg2.arrival}) | "
            f"Retour leg3 ({date_retour_leg3.isoformat()}): {arrival}→{hub} "
            f"({leg3.name}, inclus dans l'A/R) "
            f"+ {nuit_retour}{layover_retour//60}h{layover_retour%60:02d} escale "
            f"+ leg4 ({date_retour_leg4.isoformat()}): {hub}→{dep} ({leg4.name}, €{parse_price(leg4.price):.0f})"
        )

        # Quatre billets one-way : chacun porte sa propre franchise bagage, et
        # chacun décroche sa propre remise OTA.
        from scrapers.booking_enrichment import self_transfer_segments_field
        from scrapers.booking_panel import TfsLeg

        # Un groupe par tronçon : la FORME change, le découpage en billets
        # non. Le regroupement de leg2 et leg3 en un seul contrat suit,
        # quand la construction d'offre saura les recevoir appariés.
        def _tfs(leg, leg_date, frm, to):
            return TfsLeg(date=leg_date.isoformat(), from_iata=frm,
                          to_iata=to,
                          segments=tuple(getattr(leg, "segments", ()) or ()))

        # TROIS billets : le long-courrier en forme un seul, puisque son
        # aller et son retour sont le même contrat.
        segments_field = self_transfer_segments_field([
            [_tfs(leg1, date_aller_leg1, dep, hub)],
            [_tfs(leg2, date_aller_leg2, hub, arrival),
             _tfs(leg3, date_retour_leg3, arrival, hub)],
            [_tfs(leg4, date_retour_leg4, hub, dep)],
        ])

        from scrapers.booking_panel import format_segment_facts

        # Trou connu : la fusion ne garde pas l'attente ENTRE les tronçons.
        # Le dernier segment de chaque tronçon porte `layover_after_min=None`
        # par construction, donc rien n'enregistre l'escale réelle au hub.
        # Un affichage ne doit PAS lire ce None comme « pas d'attente » : c'est
        # précisément à cette correspondance que se tient le risque
        # self-transfer.
        merged_facts = {}
        for leg in (leg1, leg2, leg3, leg4):
            merged_facts.update(getattr(leg, "segment_facts", {}) or {})
        facts_field = format_segment_facts(merged_facts)

        return FlightOffer(
            source="self_transfer_built",
            depart_date=date_aller_leg1.isoformat(),
            depart_jour=date_aller_leg1.strftime("%a"),
            retour_date=date_retour_leg3.isoformat(),
            retour_jour=date_retour_leg3.strftime("%a"),
            nuits=duration - 1,
            from_airport=dep,
            to_airport=arrival,
            prix_billet=prix_total_billet,
            prix_str=f"€{prix_total_billet:.0f}",
            compagnies=compagnies,
            escale=escale,
            duree_min=duree_aller_min,
            duree_fmt=format_duration(duree_aller_min),
            nb_escales=nb_escales,
            depart_h=leg1.departure,
            arrivee_h=leg2.arrival,
            j_plus="",
            is_best=False,
            self_transfer=True,
            booking_url="",
            tendance="",
            legs_detail=legs_detail,
            segments=segments_field,
            segments_facts=facts_field,
            score=calculate_score(
                prix_total_billet, duree_aller_min, nb_escales,
                self_transfer=True,
            ),
            # Une somme de quatre prix n'est d'agence que si les quatre le sont.
            origine_prix=origine_commune(
                getattr(leg, "origine_prix", "") or origine_courante()
                for leg in (leg1, leg2, leg3, leg4)
            ),
        )
    except Exception:
        return None


def try_combinations(
    legs1_list, long_courriers, legs4_list,
    leg1_date, leg4_date, date_aller_long, date_retour_long,
    duration, dep, arrival, hub, request,
) -> list[FlightOffer]:
    """Croise leg1 × long-courrier × leg4.

    Trois boucles et non quatre : leg2 et leg3 arrivent APPARIÉS d'un même
    billet, donc ils ne se croisent plus entre eux. Le produit passe de
    8⁴ = 4096 à 8 × 2 × 8 = 128 par couple (combo, hub) — moins de
    combinaisons explorées, mais correctement tarifées.
    """
    valid_offers = []
    for l1 in legs1_list:
        for lc in long_courriers:
            for l4 in legs4_list:
                offer = build_offer_from_legs(
                    l1, lc, l4, leg1_date, leg4_date,
                    date_aller_long, date_retour_long,
                    duration, dep, arrival, hub, request,
                )
                if offer:
                    valid_offers.append(offer)
    return valid_offers


def _target_combos(
    google_flights_results: list[FlightOffer] | None, request,
) -> list[tuple]:
    """Combos à explorer : les meilleurs du run Google, ou un échantillon."""
    if not google_flights_results:
        combos = to_legacy_combos(
            request.candidates())[:SELF_TRANSFER_MAX_COMBOS]
        print(f"📊 {len(combos)} combinaisons (échantillon)\n")
        return combos

    unique: dict[tuple, FlightOffer] = {}
    for offer in sorted(google_flights_results, key=lambda x: x.score):
        key = (offer.depart_date, offer.retour_date,
               offer.from_airport, offer.to_airport)
        if key not in unique:
            unique[key] = offer
            if len(unique) >= SELF_TRANSFER_MAX_COMBOS:
                break

    combos = [
        (date.fromisoformat(depart), date.fromisoformat(retour),
         offer.nuits + 1, dep, arrival)
        for (depart, retour, dep, arrival), offer in unique.items()
    ]
    print(f"📊 {len(combos)} meilleures combinaisons sélectionnées du run Google\n")
    return combos


async def run_self_transfer_builder_async(
    google_flights_results: list[FlightOffer] | None,
    request,
    hubs: list[str],
) -> list[FlightOffer]:
    """Trois passes : collect (pur) → fetch (réseau, parallèle) → combine (pur)."""
    print("\n" + "═" * 80)
    print(f"{'🔀 SELF-TRANSFER BUILDER':^80}")
    print("═" * 80 + "\n")

    if not hubs:
        print("⚠️  Aucun hub fourni → self-transfer sauté.")
        return []
    print(f"🛰️  Hubs : {hubs}")

    combos = _target_combos(google_flights_results, request)
    if not combos:
        print("⚠️  Aucun combo à explorer → self-transfer sauté.")
        return []

    queries = collect_leg_queries(combos, hubs)
    issued_before_dedup = len(combos) * len(hubs) * (
        5 if SELF_TRANSFER_TEST_DAY_BEFORE else 3
    )
    ar = sum(1 for q in queries if q.est_aller_retour)
    print(f"🔍 {len(queries)} recherches uniques "
          f"({ar} aller-retour long-courrier, {len(queries) - ar} allers "
          f"simples court-courrier) contre {issued_before_dedup} sans "
          f"déduplication | {PARALLEL_WORKERS} workers\n")

    legs, avertissements_retour = await fetch_legs_async(queries)
    for avertissement in avertissements_retour:
        print(f"⚠️  {avertissement}")
    found = sum(1 for v in legs.values() if v)
    # Dénominateur = len(queries), pas len(legs) : fetch_legs_async garantit
    # déjà que legs couvre exactement queries (cf. test_fetch_legs_*), mais
    # compter sur son propre résultat serait auto-certifiant — une clé
    # perdue en route n'apparaîtrait alors jamais comme un manque.
    print(f"📥 {found}/{len(queries)} clés avec au moins un vol")

    results = combine_offers(combos, hubs, legs, request)
    print(f"\n✅ Self-transfer builder terminé : {len(results)} offres construites")
    if not results:
        print("ℹ️  Aucune combinaison ne respecte les contraintes d'escale "
              f"({min_layover_minutes(request.baggage) / 60:g}h-"
              f"{MAX_LAYOVER_HOURS}h), de prix "
              f"({request.min_price}-{request.max_price} €) ou de durée "
              f"({request.max_duration_hours}h).")
    return results


def run_self_transfer_builder(
    google_flights_results: list[FlightOffer] | None,
    request,
    *,
    hubs: list[str] | None = None,
) -> list[FlightOffer]:
    """Wrapper sync. `hubs=None` → `SELF_TRANSFER_HUBS` s'il est défini, sinon []."""
    if hubs is None:
        hubs = list(SELF_TRANSFER_HUBS or [])
    return asyncio.run(
        run_self_transfer_builder_async(google_flights_results, request, hubs))
