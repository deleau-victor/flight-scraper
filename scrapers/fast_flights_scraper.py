"""Scraper Google Flights — async + cache + préfiltrage"""

import asyncio
import random
import re
import time
from collections import deque
from datetime import date
from fast_flights import FlightData, Passengers, Result, get_flights

from rich.console import Console, Group
from rich.live import Live
from rich.text import Text

from config import (
    THROTTLE_MIN, THROTTLE_MAX, TOP_FLIGHTS_PER_COMBO,
    MAX_RETRIES,
    PARALLEL_WORKERS, USE_CACHE, USE_PREFILTER,
)
from models import FlightOffer
from trip_adapter import to_legacy_combos
from utils import (
    parse_price, parse_duration_to_minutes, format_duration,
    infer_layover,
    calculate_score,
)
from scrapers.prix import origine_courante
from cache import get_round_trip_cache, save_round_trip_cache, cache_stats
from prefilter import prefilter_routes_async, is_date_in_hot_zones


_semaphore: asyncio.Semaphore | None = None


class ScraperTracker:
    """Live tracker pour le scraper : barre + stats + 10 lignes roulantes.

    ETA pondéré : avg_per_test = avg_succès × P(succès) + avg_échec × P(échec).
    Wall-clock ETA = (total - done) × avg_per_test / workers.

    Définitions :
    - succès = combo a produit des vols utiles (cache_with_flights ou network ok)
    - échec  = combo n'a rien produit (vide, erreur)
    """

    MAX_RESULTS = 10
    BAR_WIDTH = 40

    def __init__(self, total: int, workers: int):
        self.total = total
        self.workers = workers
        self.done = 0
        self.success_count = 0
        self.fail_count = 0
        self.success_total_seconds = 0.0
        self.fail_total_seconds = 0.0
        self.start_time = time.perf_counter()
        self.lock = asyncio.Lock()

        self.from_cache = 0
        self.from_network = 0
        self.empty = 0
        self.errors = 0

        # Pré-rempli pour que la zone Live ait une hauteur constante dès t=0
        self.last_results: deque = deque(
            [Text(" ")] * self.MAX_RESULTS,
            maxlen=self.MAX_RESULTS,
        )

    async def record(self, *, line: Text, kind: str, success: bool, duration: float):
        async with self.lock:
            self.done += 1
            if success:
                self.success_count += 1
                self.success_total_seconds += duration
            else:
                self.fail_count += 1
                self.fail_total_seconds += duration

            if kind == "cache":
                self.from_cache += 1
            elif kind == "network":
                self.from_network += 1
            elif kind == "empty":
                self.empty += 1
            elif kind == "error":
                self.errors += 1

            self.last_results.append(line)

    @staticmethod
    def _fmt_time(seconds: float) -> str:
        if seconds < 60:
            return f"{seconds:.0f}s"
        m, s = divmod(int(seconds), 60)
        if m < 60:
            return f"{m}m{s:02d}s"
        h, m = divmod(m, 60)
        return f"{h}h{m:02d}m"

    def _eta_str(self) -> str:
        if self.done == 0:
            return "—"
        success_rate = self.success_count / self.done
        fail_rate = self.fail_count / self.done
        avg_success = (
            self.success_total_seconds / self.success_count
            if self.success_count else 0.0
        )
        avg_fail = (
            self.fail_total_seconds / self.fail_count
            if self.fail_count else 0.0
        )
        avg_per_test = avg_success * success_rate + avg_fail * fail_rate
        remaining = self.total - self.done
        eta_seconds = remaining * avg_per_test / self.workers if avg_per_test else 0
        return self._fmt_time(eta_seconds)

    def __rich__(self):
        pct = self.done / self.total if self.total else 1.0
        filled = int(self.BAR_WIDTH * pct)
        bar = "█" * filled + "░" * (self.BAR_WIDTH - filled)
        elapsed = self._fmt_time(time.perf_counter() - self.start_time)
        eta = self._eta_str()

        header = Text.assemble(
            "🛫 [",
            (bar, "cyan"),
            "] ",
            (f"{self.done}/{self.total}", "bold"),
            (f" ({pct * 100:.0f}%) ", "dim"),
            "| ",
            (f"écoulé {elapsed} ", "yellow"),
            "| ",
            (f"ETA {eta}", "bold green"),
        )

        stats = Text.assemble(
            "📦 ", (f"{self.from_cache}", "bold blue"), " cache  ",
            "🌐 ", (f"{self.from_network}", "bold cyan"), " net  ",
            "⚠️  ", (f"{self.empty}", "bold yellow"), " vides  ",
            "❌ ", (f"{self.errors}", "bold red"), " err",
        )

        # Snapshot atomique du deque pour éviter les races avec le refresh thread
        results_snapshot = list(self.last_results)
        return Group(header, stats, Text(""), *results_snapshot)


def search_flights_sync(
    date_aller: date, date_retour: date, 
    dep_airport: str, arrival_airport: str,
) -> Result:
    return get_flights(
        flight_data=[
            FlightData(
                date=date_aller.isoformat(),
                from_airport=dep_airport,
                to_airport=arrival_airport,
            ),
            FlightData(
                date=date_retour.isoformat(),
                from_airport=arrival_airport,
                to_airport=dep_airport,
            ),
        ],
        trip="round-trip",
        seat="economy",
        passengers=Passengers(adults=1),
        fetch_mode="local",
    )


def libelle_combinaison(dep, arrival, date_aller, date_retour=None) -> str:
    """La combinaison, telle qu'on peut la REJOUER.

    Le run du 2026-10-18 a perdu deux offres sur des expirations dont la
    ligne d'erreur ne portait que la date aller. On ne pouvait donc pas
    rejouer la combinaison — et c'est ce qu'il aurait fallu faire, parce
    que cette phase refuse de rejouer les timeouts en supposant qu'ils
    signifient « aucun résultat pour cette combinaison ». Un diagnostic
    irreproductible ne peut pas trancher son hypothèse.

    Accepte `date` comme chaîne : ce libellé sert surtout dans un
    rapport d'erreur, et lever là serait le pire moment.
    """
    texte = f"{dep}→{arrival} {date_aller}"
    return f"{texte} → {date_retour}" if date_retour else texte


async def search_with_retry_async(
    date_aller, date_retour, dep_airport, arrival_airport, 
    max_retries=MAX_RETRIES,
):
    """Retourne (result, from_cache)"""
    if USE_CACHE:
        # I/O ultra-rapide (0.14ms/hit mesuré) : pas la peine de wrapper en
        # to_thread, l'overhead de scheduler dépasse le gain.
        cached = get_round_trip_cache(date_aller, date_retour, dep_airport, arrival_airport)
        if cached is not None:
            return cached, True

    # L'origine se lit AVANT la requête, jamais à l'écriture : si le régime
    # bascule pendant l'appel, la réponse obtenue ici serait étiquetée d'après
    # le régime d'APRÈS — un prix compagnie se faisant passer pour un prix
    # d'agence. La réponse la porte ensuite jusqu'à l'offre.
    origine = origine_courante()
    last_error = None
    for attempt in range(max_retries + 1):
        try:
            result = await asyncio.to_thread(
                search_flights_sync, date_aller, date_retour, dep_airport, arrival_airport
            )
            for f in getattr(result, "flights", None) or []:
                f.origine_prix = origine
            if USE_CACHE and result:
                save_round_trip_cache(date_aller, date_retour, dep_airport, arrival_airport, result,
                                      origine=origine)
            return result, False
        except Exception as e:
            last_error = e
            error_name = type(e).__name__

            # Les timeouts SE REJOUENT. Ce code refusait de le faire, sur
            # l'hypothèse qu'un timeout signifiait « aucun résultat
            # round-trip pour cette combinaison, pas un blip transient ».
            #
            # MESURÉE FAUSSE le 2026-10-18. Le run avait perdu
            # ORY→LIM 2027-05-01 → 2027-05-23 sur un timeout ; rejouée à
            # la main, cette combinaison rend 103 vols, TROIS FOIS SUR
            # TROIS, minimum 1030 €. Le timeout était transitoire, et il
            # n'est apparu qu'à cache froid — c'est-à-dire sous charge
            # réseau réelle.
            #
            # L'hypothèse avait tenu parce qu'on ne pouvait pas la tester :
            # la ligne d'erreur ne portait pas la date retour, donc la
            # combinaison était irrejouable. C'est `libelle_combinaison`
            # qui a rendu la mesure possible.
            #
            # La reprise reste bornée par MAX_RETRIES : une combinaison
            # vraiment morte coûte au plus trois tentatives.

            if "TargetClosed" in error_name or "BrowserClosed" in error_name:
                wait = (attempt + 1) * 15
            else:
                wait = (attempt + 1) * 5

            if attempt < max_retries:
                await asyncio.sleep(wait)
    raise last_error


#: Source des offres que GOOGLE construit lui-même en deux billets séparés.
SOURCE_GOOGLE_SELF_TRANSFER = "google_self_transfer"

#: Motif qui reconnaît, dans le champ `name` d'un vol, une offre à billets
#: séparés construite par Google. À CONFIRMER — NE PAS LIRE COMME UNE CERTITUDE.
#:
#: Observé (2026-10-21, ORY→LIM, une seule fois) : « Correspondance autonome »,
#: en locale FRANÇAISE. Les recherches de production tournent en `hl=en`, où
#: la forme sera différente ; elle n'a jamais été vue. Les alternatives
#: anglaises ci-dessous sont des formes PLAUSIBLES, pas des formes mesurées.
#: Reste aussi à vérifier que le libellé arrive bien dans `name` et non dans un
#: autre champ du vol : cela demande une capture de page que nous ne pouvons
#: pas faire aujourd'hui. Le run d'intégration tranche — remède si le motif
#: ne reconnaît rien alors que Google en montre : relever le libellé en `hl=en`
#: sur une offre à 701 € ORY→LIM et l'ajouter ici.
#:
#: Sans casse. Le jour où le motif rate, ces offres redeviennent des vols
#: ordinaires : sans pénalité self-transfer et sans mise en garde au panneau.
MOTIF_CORRESPONDANCE_AUTONOME = re.compile(
    r"correspondance\s+autonome"
    r"|self[\s-]*transfer"
    r"|self[\s-]*connect"
    r"|separate\s+tickets?"
    r"|billets?\s+s[ée]par[ée]s?",
    re.IGNORECASE,
)


def est_correspondance_autonome(f) -> bool:
    """Vrai si Google annonce ce vol comme un montage à billets séparés."""
    name = getattr(f, "name", None)
    return isinstance(name, str) and bool(MOTIF_CORRESPONDANCE_AUTONOME.search(name))


def flight_to_offer(
    f, date_aller, date_retour, duration, 
    dep, arrival, current_price,
) -> FlightOffer:
    duree_min = parse_duration_to_minutes(getattr(f, 'duration', None))
    prix = parse_price(getattr(f, 'price', None))
    name = getattr(f, 'name', 'N/A')
    nb_escales = int(getattr(f, 'stops', 0)) if str(getattr(f, 'stops', 0)).isdigit() else 0

    # `getattr` : un objet servi par un cache antérieur à Phase 4 n'a pas
    # l'attribut. Le champ vide signifie « non enrichissable », ce qui est la
    # bonne réponse dans ce cas.
    from scrapers.booking_enrichment import outbound_segments_field
    from scrapers.booking_panel import TfsLeg, format_segment_refs

    bruts = tuple(getattr(f, "segments", ()) or ())
    segments_field = outbound_segments_field(TfsLeg(
        date=date_aller.isoformat(), from_iata=dep, to_iata=arrival,
        segments=bruts,
    ))
    # L'amorce, et SEULEMENT quand la chaîne vient d'être refusée. Sans elle,
    # le filet de résolution n'a rien à apparier et renonce sur toutes les
    # offres qu'il existe pour récupérer : mesuré 6 sur 6 au run du
    # 2026-11-06, où il était donc inerte. Elle NE VA PAS dans `segments`,
    # qui doit rester vide pour dire « non épinglable ».
    amorce_field = "" if segments_field or not bruts else format_segment_refs(
        [[TfsLeg(date=date_aller.isoformat(), from_iata=bruts[0].from_iata,
                 to_iata=bruts[-1].to_iata, segments=bruts)]])

    from scrapers.booking_panel import format_segment_facts

    # Même `getattr` défensif que pour `segments` juste au-dessus, et pour la
    # même raison : un objet servi par un cache antérieur à ce plan n'a pas
    # l'attribut. Dictionnaire vide = aucun fait, ce qui est exact.
    facts_field = format_segment_facts(getattr(f, "segment_facts", {}) or {})

    # Un montage à billets séparés se paie comme les nôtres : sans la
    # pénalité, il devancerait de SELF_TRANSFER_PENALTY nos propres
    # constructions, qui sont le même genre d'itinéraire.
    auto = est_correspondance_autonome(f)

    return FlightOffer(
        source=SOURCE_GOOGLE_SELF_TRANSFER if auto else "google_flights",
        depart_date=date_aller.isoformat(),
        depart_jour=date_aller.strftime("%a"),
        retour_date=date_retour.isoformat(),
        retour_jour=date_retour.strftime("%a"),
        nuits=duration - 1,
        from_airport=dep,
        to_airport=arrival,
        prix_billet=prix,
        prix_str=getattr(f, 'price', 'N/A'),
        compagnies=name,
        escale=infer_layover(name),
        duree_min=duree_min,
        duree_fmt=format_duration(duree_min),
        nb_escales=nb_escales,
        depart_h=getattr(f, 'departure', ''),
        arrivee_h=getattr(f, 'arrival', ''),
        j_plus=getattr(f, 'arrival_time_ahead', ''),
        is_best=getattr(f, 'is_best', False),
        self_transfer=auto,
        tendance=current_price or "",
        segments=segments_field,
        segments_amorce=amorce_field,
        segments_facts=facts_field,
        score=calculate_score(prix, duree_min, nb_escales, self_transfer=auto),
        # Un vol relu du cache porte l'origine de son ENTRÉE ; un vol frais,
        # celle du run en cours.
        origine_prix=getattr(f, "origine_prix", "") or origine_courante(),
    )


async def process_combo(
    combo_idx: int, total: int,
    date_aller, date_retour, duration, dep, arrival,
    request,
    results_lock: asyncio.Lock,
    results: list,
    tracker: "ScraperTracker",
):
    """Pipeline :
    1. Cache check HORS sémaphore (lecture disque locale, pas besoin de rate-limit)
    2. Si miss : sémaphore + network call + throttle (workers serialisent ici)
    3. Post-process (filter + sort + build offers) HORS sémaphore (CPU local)

    Effet : les cache hits ne sont plus bloqués derrière les errors qui occupent
    les 4 slots workers pendant 12-25s. Ils flushent en parallèle via l'event loop.
    """
    t0 = time.perf_counter()
    progress_str = f"[{combo_idx:>3}/{total}]"

    # === Phase 1 : cache check (hors sémaphore) ===
    cached = (
        get_round_trip_cache(date_aller, date_retour, dep, arrival)
        if USE_CACHE else None
    )
    from_cache = cached is not None
    res = cached
    error: Exception | None = None

    # === Phase 2 : si miss, network call (sémaphore + throttle) ===
    if not from_cache:
        async with _semaphore:
            try:
                res, _ = await search_with_retry_async(
                    date_aller, date_retour, dep, arrival
                )
            except Exception as e:
                error = e
            # Throttle dans le sémaphore : le worker reste occupé pendant la pause
            await asyncio.sleep(random.uniform(THROTTLE_MIN, THROTTLE_MAX))

    # === Phase 3 : post-process (hors sémaphore) ===
    if error is not None:
        kind = "error"
        success = False
        first_line = (str(error).splitlines() or [""])[0]
        err_msg = f"{type(error).__name__}: {first_line[:80]}"
        line = Text(
            f"{progress_str} ❌ "
            f"{libelle_combinaison(dep, arrival, date_aller, date_retour)}"
            f": {err_msg}",
            style="red", no_wrap=True, overflow="ellipsis",
        )
    elif res and res.flights:
        valid = []
        for f in res.flights:
            prix = parse_price(getattr(f, "price", None))
            duree_min = parse_duration_to_minutes(getattr(f, "duration", None))
            if (request.accepts_price(prix)
                    and request.accepts_duration(duree_min)):
                valid.append(f)

        if not valid:
            cache_marker = "📦" if from_cache else "🌐"
            kind = "empty"
            success = False
            line = Text(
                f"{progress_str} {cache_marker} ⚠️  "
                f"{libelle_combinaison(dep, arrival, date_aller, date_retour)}"
                f": aucun vol valide",
                style="yellow", no_wrap=True, overflow="ellipsis",
            )
        else:
            valid.sort(key=lambda f: calculate_score(
                parse_price(f.price),
                parse_duration_to_minutes(f.duration),
                int(f.stops) if str(f.stops).isdigit() else 0,
                self_transfer=est_correspondance_autonome(f),
            ))

            offers_to_add = [
                flight_to_offer(f, date_aller, date_retour, duration, dep, arrival, res.current_price)
                for f in valid[:TOP_FLIGHTS_PER_COMBO]
            ]

            async with results_lock:
                results.extend(offers_to_add)

            best = valid[0]
            cache_marker = "📦" if from_cache else "🌐"
            kind = "cache" if from_cache else "network"
            success = True
            line = Text(
                f"{progress_str} {cache_marker} ✅ {dep}→{arrival} "
                f"{date_aller}({date_aller.strftime('%a')}) → "
                f"{date_retour}({date_retour.strftime('%a')}) ({duration}j) | "
                f"min: {best.price} ({best.duration}, {best.stops}esc)",
                style="green", no_wrap=True, overflow="ellipsis",
            )
    else:
        kind = "empty"
        success = False
        line = Text(
            f"{progress_str} ⚠️  {dep}→{arrival} {date_aller}: aucun vol",
            style="yellow", no_wrap=True, overflow="ellipsis",
        )

    elapsed = time.perf_counter() - t0
    await tracker.record(line=line, kind=kind, success=success, duration=elapsed)


def ligne_correspondances_autonomes(results) -> str:
    """Dit si le motif a reconnu quelque chose — la seule preuve qu'il sert.

    Zéro MÉRITE une ligne : c'est exactement ce que donnerait un motif faux
    (ou un libellé rangé dans un autre champ que `name`), et dans ce cas ces
    offres redeviennent des vols ordinaires, sans pénalité ni mise en garde.
    Le silence ne distinguerait pas « Google n'en montre pas » de « on ne les
    reconnaît pas ». Retirer le cas zéro, ou toute la ligne, une fois le motif
    confirmé par un run réel.
    """
    noms = sorted({o.compagnies for o in results
                   if o.source == SOURCE_GOOGLE_SELF_TRANSFER})
    if not noms:
        return ("🔀 Aucune offre Google à billets séparés reconnue : si Google "
                "en affiche (relevé fr : « Correspondance autonome »), le motif "
                "est à corriger — voir MOTIF_CORRESPONDANCE_AUTONOME")
    return (f"🔀 Offres Google à billets séparés reconnues "
            f"(source {SOURCE_GOOGLE_SELF_TRANSFER}) : "
            f"{len([o for o in results if o.source == SOURCE_GOOGLE_SELF_TRANSFER])}"
            f" — libellés : {', '.join(noms[:3])}. Motif encore à confirmer : "
            f"comparer à ce que Google affiche, puis lever la réserve sur "
            f"MOTIF_CORRESPONDANCE_AUTONOME")


async def run_google_flights_scraper_async(
    request,
    combos_override: list | None = None,
) -> list[FlightOffer]:
    global _semaphore
    _semaphore = asyncio.Semaphore(PARALLEL_WORKERS)

    print("\n" + "═" * 80)
    print(f"{'🛫 SCRAPER GOOGLE FLIGHTS (async + cache)':^80}")
    print("═" * 80 + "\n")

    if combos_override is not None:
        combos = combos_override
        print(f"🎯 Mode ciblé : {len(combos)} combos passés en override (skip prefilter)\n")
    else:
        valid_routes = {}
        if USE_PREFILTER:
            valid_routes = await prefilter_routes_async(request)

        all_combos = to_legacy_combos(request.candidates())

        if valid_routes:
            combos = []
            eliminated_invalid = 0
            eliminated_cold = 0
            for c in all_combos:
                date_aller, _, _, dep, arrival = c
                info = valid_routes.get((dep, arrival))
                if info is None:
                    combos.append(c)
                    continue
                if not info["is_valid"]:
                    eliminated_invalid += 1
                    continue
                if info["hot_zones"] and not is_date_in_hot_zones(date_aller, info["hot_zones"]):
                    eliminated_cold += 1
                    continue
                combos.append(c)
            eliminated = eliminated_invalid + eliminated_cold
            if eliminated:
                print(
                    f"\n🔪 {eliminated} combinaisons éliminées par le préfiltrage "
                    f"({eliminated_invalid} routes mortes + {eliminated_cold} hors hot zones)"
                )
        else:
            combos = all_combos

    total = len(combos)
    estimated_time = total * 8 / PARALLEL_WORKERS / 60
    print(f"\n🔍 {total} combinaisons | {PARALLEL_WORKERS} workers")
    print(f"⏱️  Estimation initiale : ~{estimated_time:.1f} min (raffinée en live)")

    if USE_CACHE:
        cache_stats()
    print()

    results: list[FlightOffer] = []
    results_lock = asyncio.Lock()
    tracker = ScraperTracker(total=total, workers=PARALLEL_WORKERS)

    tasks = [
        process_combo(
            idx, total, date_aller, date_retour, duration, dep, arrival,
            request, results_lock, results, tracker,
        )
        for idx, (date_aller, date_retour, duration, dep, arrival) in enumerate(combos, 1)
    ]

    console = Console()
    with Live(tracker, refresh_per_second=8, console=console):
        await asyncio.gather(*tasks)

    print(f"\n✅ Google Flights terminé : {len(results)} offres")
    print(
        f"📊 Stats : 📦 {tracker.from_cache} cache | 🌐 {tracker.from_network} réseau | "
        f"⚠️  {tracker.empty} vides | ❌ {tracker.errors} erreurs"
    )
    print(ligne_correspondances_autonomes(results))

    return results


def run_google_flights_scraper(
    request, *, combos_override: list | None = None,
) -> list[FlightOffer]:
    """Wrapper sync"""
    return asyncio.run(
        run_google_flights_scraper_async(request, combos_override))