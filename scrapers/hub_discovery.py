"""Phase 0 — découverte automatique des hubs self-transfer.

Principe : un hub utile est un écart, pas une connaissance.

    écart = réseau(destination) − compagnies vues en billet unique

Une compagnie qui dessert la destination en direct sans jamais apparaître dans
nos résultats billet-unique est, par construction, une compagnie que Google ne
peut pas nous vendre depuis nos aéroports de départ — donc sans accord
d'interline, donc du long-courrier low-cost. Son aéroport de départ est un hub
self-transfer à fort rendement.

Ce module décide ; l'acquisition des données vit dans `wiki_network.py`.
"""

import asyncio
import csv
import json
import os
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from config import SELF_TRANSFER_LEGS_PER_SEARCH
from scrapers.wiki_network import DirectRoute

# Suffixes purement commerciaux : « Delta » et « Delta Air Lines » sont la même
# compagnie. Liste volontairement courte — un rapprochement erroné ferait
# disparaître une compagnie de l'écart, donc perdrait un hub silencieusement.
_CARRIER_SUFFIXES = (
    "lineas aereas", "líneas aéreas",
    "air lines", "airlines", "airways", "air",
)
_NON_ALPHANUM_RE = re.compile(r"[^a-z0-9]+")


def normalize_carrier(name: str) -> str:
    """Clé de comparaison d'un nom de compagnie.

    Casefold, retrait des suffixes commerciaux usuels, repli des diacritiques
    puis compactage. Aucun fuzzy matching : en cas de doute, ne pas rapprocher.

    Le repli (NFKD puis suppression des seules marques combinantes) garde la
    lettre de base et jette l'accent : sans ça, « Perú » perdrait aussi son
    « u » puisque `_NON_ALPHANUM_RE` efface « ú » en entier, donnant
    "latamper" au lieu de "latamperu".
    """
    if not name:
        return ""
    key = name.casefold().strip()
    for suffix in _CARRIER_SUFFIXES:
        if key.endswith(" " + suffix):
            key = key[: -len(suffix) - 1].strip()
            break
    folded = unicodedata.normalize("NFKD", key)
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return _NON_ALPHANUM_RE.sub("", folded)


def compute_gap(
    network: list[DirectRoute], seen_carriers: set[str],
) -> list[DirectRoute]:
    """Routes du réseau dont la compagnie n'apparaît jamais en billet unique.

    `seen_carriers` vide (premier run, pas de CSV) → tout le réseau est rendu.
    C'est le comportement sûr : on n'élimine aucun candidat par ignorance.
    """
    seen = {normalize_carrier(c) for c in seen_carriers if c}
    return [r for r in network if normalize_carrier(r.carrier) not in seen]


def seen_carriers_from_csv(path: str) -> set[str]:
    """Compagnies déjà observées en billet unique, lues d'un CSV de résultats.

    La colonne `compagnies` contient soit « Air France, KLM » (Google), soit
    « Delta + LATAM » (self-transfer). On éclate sur les deux séparateurs.

    Fichier absent (premier run) → set() silencieux, c'est le cas attendu.
    Fichier présent mais illisible — encodage non UTF-8 (ex. ré-enregistré
    depuis Excel), permission refusée, ou CSV malformé — → set() aussi, mais
    avec un avertissement visible nommant la cause réelle : ce n'est pas la
    même situation, et un set() muet serait indiscernable du premier run alors
    que la cause est un fichier inaccessible ou corrompu.
    """
    if not os.path.exists(path):
        return set()
    out: set[str] = set()
    try:
        with open(path, "r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                raw = (row.get("compagnies") or "").replace(" + ", ",")
                for name in raw.split(","):
                    name = name.strip()
                    if name:
                        out.add(name)
    except UnicodeDecodeError as exc:
        # Capturé spécifiquement (pas ValueError au sens large, pas
        # errors="replace") : on nomme la cause réelle plutôt que
        # d'élargir la capture à des erreurs qu'on ne veut pas masquer, et
        # sans mutiler silencieusement les noms accentués (Líneas Aéreas).
        print(f"⚠️  CSV illisible (encodage non UTF-8) : {path} ({exc})")
        return set()
    except (OSError, csv.Error) as exc:
        # Même logique que ci-dessus pour les deux autres causes distinctes
        # d'illisibilité : permission refusée (OSError) ou CSV malformé
        # (csv.Error). Un set() muet ici serait indiscernable du "premier
        # run" ci-dessus alors que `discover_hubs_async` en tirerait une
        # conclusion fausse (tout le réseau redevient candidat, ~63 sondes
        # au lieu de ~11) en l'annonçant comme un run normal.
        print(f"⚠️  CSV illisible ({type(exc).__name__}) : {path} ({exc})")
        return set()
    return out


def prune_domestic_gateways(
    gap: list[DirectRoute], destination_countries: set[str],
) -> tuple[list[DirectRoute], int]:
    """Écarte les passerelles situées dans un pays de destination.

    Un aéroport péruvien ne peut pas être un hub self-transfer vers le Pérou :
    l'écart est dominé par le réseau intérieur de la destination (~52 des 63
    passerelles mesurées pour LIM), et chacune coûterait une sonde Playwright
    de ~10 s pour être éliminée par le filtre prix.

    Rend `(écart élagué, nombre de passerelles distinctes écartées)` — le
    compte porte sur les passerelles, pas sur les liaisons (une passerelle
    écartée peut porter plusieurs compagnies de l'écart, donc plusieurs
    `DirectRoute`) : c'est ce qui le rend comparable au nombre de passerelles
    affiché par ailleurs. Élaguer est une perte d'information volontaire et
    doit rester visible.

    Plusieurs destinations pouvant être dans des pays différents, une passerelle
    n'est écartée que si elle est dans l'un d'eux.

    `destination_countries` vide (P17 absent partout) → aucun élagage : on
    préfère sonder pour rien que risquer d'écarter une passerelle valide.
    """
    if not destination_countries:
        return gap, 0
    kept = [r for r in gap if r.country not in destination_countries]
    dropped_gateways = {r.gateway for r in gap} - {r.gateway for r in kept}
    return kept, len(dropped_gateways)


@dataclass(frozen=True)
class HubCandidate:
    """Une passerelle retenue, avec ce qui a motivé sa sélection."""
    gateway: str
    gap_carriers: tuple[str, ...]   # compagnies de l'écart desservies via elle
    observed_layovers: int          # signal B : escales Google observées
    best_leg1_price: float
    best_leg1_from: str


def count_observed_layovers() -> dict[str, int]:
    """Fréquence des codes d'escale présents dans le cache round-trip.

    Signal B. Vide tant que le cache n'a pas été réécrit après l'ajout de
    `layover_codes` — c'est assumé : le signal A porte la découverte, B n'est
    qu'une pondération qui s'enrichit aux runs suivants. Répertoire absent =
    même situation, silencieuse. Un fichier présent mais illisible/corrompu
    est différent (cf. `seen_carriers_from_csv`) : on l'écarte sans perdre
    les autres, mais on le signale — un avertissement groupé plutôt qu'un
    par fichier, pour ne pas noyer la sortie si tout un répertoire est touché.
    """
    from cache import ROUND_TRIP_CACHE

    if not os.path.isdir(ROUND_TRIP_CACHE):
        return {}
    counter: dict[str, int] = defaultdict(int)
    corrupted: list[str] = []
    for name in os.listdir(ROUND_TRIP_CACHE):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(ROUND_TRIP_CACHE, name), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            corrupted.append(name)
            continue
        for flight in data.get("flights") or []:
            for code in flight.get("layover_codes") or []:
                counter[code] += 1
    if corrupted:
        print(
            f"⚠️  {len(corrupted)} fichier(s) de cache round-trip illisible(s), "
            f"ignoré(s) : {', '.join(sorted(corrupted))}"
        )
    return dict(counter)


def _layover_bucket(observed_layovers: int) -> int:
    """Bucket du signal B : 0 (aucune escale observée) ou 1 (au moins une).

    `min(count, 1)` plutôt que la valeur brute : B ne fait que valider qu'une
    connexion existe opérationnellement (Google l'a déjà montrée en escale
    au moins une fois) — il n'y a pas plus de sens à préférer une passerelle
    vue 40 fois à une vue 1 fois qu'à en préférer une vue 2 fois à une vue 1
    fois, les deux affirment la même chose. Pas de paliers intermédiaires.

    Borner B à {0, 1} n'empêche pas B de dominer le prix si B reste le
    premier critère de tri (une erreur corrigée dans `rank_candidates` :
    border la plage ne suffit pas, il faut aussi border son POIDS dans le
    tri). B ne doit jamais promouvoir une passerelle, seulement départager
    deux passerelles à prix égal — cf. `rank_candidates`.
    """
    return min(observed_layovers, 1)


def rank_candidates(
    gap: list[DirectRoute],
    layover_counts: dict[str, int],
    leg1_prices: dict[str, tuple[float, str]],
    *,
    max_leg1_price: float,
    max_hubs: int,
) -> list[HubCandidate]:
    """Filtre dur puis tri lexicographique, pas de somme pondérée.

    Filtre : la passerelle doit avoir un leg-1 sondé avec succès et sous
    `max_leg1_price`. Tri : prix du leg-1 croissant D'ABORD, puis bucket du
    signal B décroissant (0 ou 1), puis gateway. Cap à `max_hubs`.

    B NE PROMEUT PAS — il ne fait que départager deux passerelles à prix
    égal. Le sens de B est à l'opposé de ce qu'on pourrait croire : un B
    élevé signifie que Google vend déjà cette escale sur un billet unique
    (c'est littéralement ce que compte `count_observed_layovers` — des
    escales lues dans *nos propres résultats* round-trip), donc que le
    self-transfer n'y ajoute rien. B = 0 est au contraire la signature d'une
    compagnie non-interline — exactement le profil que l'écart existe pour
    trouver (la spec note que B ne verra **jamais** BCN/Level ni MAD/Plus
    Ultra, puisque le non-interlining est la cause même de leur absence des
    itinéraires Google). Mettre B en premier critère — même borné à {0,1} —
    ferait donc évincer les deux hubs que toute la fonctionnalité existe
    pour trouver au profit des hubs d'interline de Google dès que le cap
    `max_hubs` serre : border la PLAGE de B ne suffit pas tant que son POIDS
    dans le tri reste premier. D'où le prix en premier critère : B ne sert
    plus qu'à départager une égalité de prix, où "Google a déjà démontré que
    cette connexion existe" est un vrai critère de fiabilité.

    Pas de poids arbitraires : chaque critère est vérifiable séparément.
    """
    by_gateway: dict[str, list[str]] = defaultdict(list)
    for route in gap:
        by_gateway[route.gateway].append(route.carrier)

    candidates: list[HubCandidate] = []
    for gateway, carriers in by_gateway.items():
        price_info = leg1_prices.get(gateway)
        if price_info is None:
            continue
        prix, from_ap = price_info
        if prix > max_leg1_price:
            continue
        candidates.append(HubCandidate(
            gateway=gateway,
            gap_carriers=tuple(dict.fromkeys(carriers)),
            observed_layovers=layover_counts.get(gateway, 0),
            best_leg1_price=prix,
            best_leg1_from=from_ap,
        ))

    candidates.sort(
        key=lambda c: (
            c.best_leg1_price, -_layover_bucket(c.observed_layovers), c.gateway,
        )
    )
    return candidates[:max_hubs]


# SELF_TRANSFER_LEGS_PER_SEARCH : ce même nombre de résultats est demandé par
# Phase 3 pour une passerelle retenue comme hub, sur la même clé de cache
# disque (`search_leg`, qui ne stocke que `valid[:max_results*2]`). Sonder
# avec moins ici plafonnerait silencieusement ce que Phase 3 peut lire du
# cache pendant 24 h.
_LEG1_PROBE_RESULTS = SELF_TRANSFER_LEGS_PER_SEARCH


def _default_leg1_search(date_dep, from_ap: str, to_ap: str, max_results: int):
    """Sonde par défaut : réutilise le chemin one-way existant, donc son cache."""
    from scrapers.self_transfer_builder import search_leg
    from self_transfer_query import LegQuery

    return search_leg(
        LegQuery(date_dep, None, from_ap, to_ap), max_results)


async def probe_leg1_prices_async(
    gateways: list[str],
    departures: list[str],
    probe_date,
    *,
    search=None,
) -> dict[str, tuple[float, str]]:
    """`{gateway: (meilleur prix leg-1, aéroport de départ correspondant)}`.

    Filtre C du design : une passerelle ne vaut que si on l'atteint à bas coût.
    Une passerelle absente du résultat est une passerelle sans vol trouvé — elle
    sera éliminée par `rank_candidates`.

    Zéro vol trouvé est un résultat ordinaire (la plupart des ~63 candidats du
    signal A le seront, c'est attendu) : silencieux, comme pour une passerelle
    absente du dict. Une sonde qui lève une exception est une situation
    différente — pas « rien trouvé » mais « on n'a pas pu savoir » — donc
    visible : avertissement agrégé une fois le balayage terminé, même motif
    que `count_observed_layovers` (un print groupé plutôt qu'un par échec,
    pour ne pas noyer la sortie si le scraper traverse une mauvaise passe sur
    une partie des ~315 sondes).
    """
    from config import PARALLEL_WORKERS
    from utils import parse_price

    search = search or _default_leg1_search
    semaphore = asyncio.Semaphore(PARALLEL_WORKERS)
    best_by_gateway: dict[str, tuple[float, str]] = {}
    errors: list[str] = []
    lock = asyncio.Lock()

    async def probe(from_ap: str, gateway: str):
        # Le try englobe tout le corps de la sonde, pas seulement l'appel
        # réseau : une exception dans parse_price ou dans l'écriture sous
        # verrou doit être traitée exactement comme une exception réseau,
        # sinon elle remonterait non capturée jusqu'à asyncio.gather (appelé
        # sans return_exceptions=True) et ferait échouer tout le balayage —
        # perdant les résultats déjà obtenus par les autres sondes.
        try:
            async with semaphore:
                flights = await asyncio.to_thread(
                    search, probe_date, from_ap, gateway, _LEG1_PROBE_RESULTS,
                )
            prix = min(
                (parse_price(getattr(v, "price", None)) for v in flights or []),
                default=float("inf"),
            )
            if prix == float("inf"):
                return
            async with lock:
                current = best_by_gateway.get(gateway)
                if current is None or prix < current[0]:
                    best_by_gateway[gateway] = (prix, from_ap)
        except Exception as exc:
            async with lock:
                errors.append(f"{from_ap}→{gateway} ({exc!r})")

    tasks = [
        probe(from_ap, gateway)
        for gateway in gateways
        for from_ap in departures
        if gateway != from_ap
    ]
    await asyncio.gather(*tasks)
    if errors:
        # Tronqué comme `self_transfer_builder.fetch_legs_async` : avec ~315
        # sondes possibles, joindre toutes les erreurs produirait une ligne de
        # plusieurs kilo-octets.
        apercu = ", ".join(sorted(errors)[:10])
        reste = f" … (+{len(errors) - 10})" if len(errors) > 10 else ""
        print(
            f"⚠️  {len(errors)} sonde(s) leg-1 en erreur, ignorée(s) : "
            f"{apercu}{reste}"
        )
    return best_by_gateway


HUB_DISCOVERY_FILE = "data/hub_discovery.json"


def _load_discovery(
    arrival_airports: list[str],
    *,
    departure_airports: list[str],
    max_leg1_price: float,
    max_hubs: int,
    probe_date,
    ignore_ttl: bool = False,
) -> list[str] | None:
    """Hubs en cache, ou None si absent / expiré / périmètre changé.

    La liste mise en cache ne dépend pas que des arrivées : les aéroports de
    départ (source des sondes leg-1), le plafond de prix, le cap du nombre de
    hubs et la date témoin en sont tout autant des entrées — les changer
    invalide le cache même avant son TTL (l'utilisateur édite précisément ces
    paramètres ; un run avec un nouveau START_DATE ne doit pas hériter des
    hubs calculés pour l'ancien). Même pattern que `prefilter._load_validity` /
    `_is_entry_usable` : un fichier JSON dédié avec son propre TTL, pas
    `cache.py` câblé sur CACHE_TTL_HOURS. Un fichier d'un format antérieur à
    ces clés (sans `departures`/`max_leg1_price`/`max_hubs`/`probe_date`) ne
    peut égaler aucune valeur courante — `.get()` y rend `None` — donc se lit
    comme un simple miss, pas une exception.

    `ignore_ttl=True` : utilisé en repli quand le réseau Wikipédia est
    indisponible (HTTP 429 déjà vu deux fois) — un cache expiré vaut mieux
    qu'aucun signal.
    """
    from config import HUB_DISCOVERY_TTL_DAYS

    if not os.path.exists(HUB_DISCOVERY_FILE):
        return None
    try:
        with open(HUB_DISCOVERY_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None

    expected = {
        "arrivals": sorted(arrival_airports),
        "departures": sorted(departure_airports),
        "max_leg1_price": max_leg1_price,
        "max_hubs": max_hubs,
        "probe_date": probe_date.isoformat(),
    }
    for field, value in expected.items():
        if data.get(field) != value:
            return None

    if not ignore_ttl:
        try:
            age = datetime.now() - datetime.fromisoformat(data.get("checked_at", ""))
        except (TypeError, ValueError):
            return None
        if age >= timedelta(days=HUB_DISCOVERY_TTL_DAYS):
            return None

    hubs = data.get("hubs")
    return hubs if isinstance(hubs, list) else None


def _cle_de_cache(request) -> tuple[list[str], dict]:
    """`(arrivées, clé du cache)` de la découverte, lus de la REQUÊTE.

    Date témoin au milieu de la fenêtre de voyage, jamais à son bord (cf.
    commentaire de config.py). La fenêtre et les aéroports viennent de la
    requête : la découverte lit les origines du premier tronçon pour ses
    passerelles, et la fenêtre dont elle tire sa date témoin.

    Partagée avec `hubs_en_cache` : l'annonce de charge d'avant-run doit
    interroger le cache avec EXACTEMENT la clé que le run utilisera.
    """
    from config import HUB_MAX_LEG1_PRICE, MAX_DISCOVERED_HUBS

    probe_date = request.departure_from + (
        request.departure_to - request.departure_from) // 2
    return list(request.legs[0].destinations), dict(
        departure_airports=list(request.legs[0].origins),
        max_leg1_price=HUB_MAX_LEG1_PRICE,
        max_hubs=MAX_DISCOVERED_HUBS,
        probe_date=probe_date,
    )


def hubs_en_cache(request) -> bool:
    """Vrai si la découverte répondra depuis son cache (zéro sonde). Ne touche
    pas le réseau."""
    arrivees, cle = _cle_de_cache(request)
    return _load_discovery(arrivees, **cle) is not None


def _save_discovery(
    hubs: list[str],
    arrival_airports: list[str],
    *,
    departure_airports: list[str],
    max_leg1_price: float,
    max_hubs: int,
    probe_date,
) -> None:
    os.makedirs(os.path.dirname(HUB_DISCOVERY_FILE), exist_ok=True)
    payload = {
        "checked_at": datetime.now().isoformat(),
        "arrivals": sorted(arrival_airports),
        "departures": sorted(departure_airports),
        "max_leg1_price": max_leg1_price,
        "max_hubs": max_hubs,
        "probe_date": probe_date.isoformat(),
        "hubs": hubs,
    }
    try:
        with open(HUB_DISCOVERY_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except OSError as e:
        print(f"⚠️  Écriture de {HUB_DISCOVERY_FILE} impossible : {e}")


def render_candidates_table(candidates: list[HubCandidate]):
    """Tableau Rich des passerelles retenues et de ce qui les a motivées."""
    from rich.table import Table

    table = Table(
        title="🛰️  Hubs découverts",
        title_style="bold cyan", header_style="bold", padding=(0, 1),
    )
    table.add_column("Hub", style="bold")
    table.add_column("Compagnies de l'écart")
    table.add_column("Escales vues", justify="right")
    table.add_column("Leg-1", justify="right")
    for c in candidates:
        table.add_row(
            c.gateway,
            ", ".join(c.gap_carriers)[:52],
            str(c.observed_layovers),
            f"{c.best_leg1_price:.0f} € depuis {c.best_leg1_from}",
        )
    return table


async def discover_hubs_async(
    request,
    *,
    force_refresh: bool = False,
    fetch_network=None,
    probe=None,
) -> list[str]:
    """Hubs self-transfer calculés pour ces aéroports d'arrivée.

    Ordre : cache → réseau Wikipédia → écart → signal B → sonde leg-1 →
    ranking → cache. Tout signal perdu est annoncé.

    `fetch_network` et `probe` sont des seams d'injection pour les tests
    (transport réel par défaut sinon) : `fetch_network` remplace
    `wiki_network.fetch_destination_network` (même signature,
    `(iata, *, lang)`), `probe` est transmis tel quel au paramètre `search`
    de `probe_leg1_prices_async`.
    """
    from rich.console import Console

    from config import (
        GOOGLE_FLIGHTS_CSV, HUB_MAX_LEG1_PRICE,
        MAX_DISCOVERED_HUBS, WIKIPEDIA_LANG,
    )
    from scrapers.wiki_network import fetch_destination_network

    fetch_network = fetch_network or fetch_destination_network

    console = Console()
    print("\n" + "═" * 80)
    print(f"{'🛰️  PHASE 0 — DÉCOUVERTE DES HUBS':^80}")
    print("═" * 80 + "\n")

    # Date témoin au milieu de la fenêtre de voyage, jamais à son bord (cf.
    # commentaire de config.py) — calculée avant tout accès au cache puisque,
    # avec les aéroports de départ, le prix plafond et le cap, elle fait
    # maintenant partie de sa clé.
    # La fenêtre et les aéroports viennent de la REQUÊTE : `discover_hubs`
    # prend l'objet entier et non une liste d'arrivées, parce qu'il lit deux
    # choses — les origines du premier tronçon pour ses passerelles, et la
    # fenêtre dont il tire sa date témoin.
    arrival_airports, cache_key = _cle_de_cache(request)
    departures = cache_key["departure_airports"]
    probe_date = cache_key["probe_date"]

    if not force_refresh:
        cached = _load_discovery(arrival_airports, **cache_key)
        if cached is not None:
            print(f"📦 Hubs en cache ({HUB_DISCOVERY_FILE}) : {cached}")
            return cached

    # 1. réseau de vols directs de chaque destination
    network = []
    total_unresolved = 0
    destination_countries: set[str] = set()
    for arrival in arrival_airports:
        try:
            routes, unresolved, country = await asyncio.to_thread(
                fetch_network, arrival, lang=WIKIPEDIA_LANG,
            )
        except Exception as e:
            print(f"⚠️  Réseau Wikipédia indisponible pour {arrival} : "
                  f"{type(e).__name__}. Signal A perdu pour cette destination.")
            continue
        if not routes:
            print(f"⚠️  Aucune table de destinations exploitable pour {arrival}. "
                  f"Signal A perdu pour cette destination.")
        network.extend(routes)
        total_unresolved += unresolved
        if country:
            destination_countries.add(country)
        else:
            print(f"⚠️  Pays inconnu pour {arrival} (P17 absent) : pas d'élagage "
                  f"par pays pour cette destination.")
    if total_unresolved:
        print(f"⚠️  {total_unresolved} destination(s) non résolues en code IATA "
              f"(ignorées)")
    print(f"🌐 Réseau direct : {len(network)} liaisons, "
          f"{len({r.gateway for r in network})} passerelles")

    if not network:
        print("❌ Aucun réseau obtenu par cette voie (toutes les destinations "
              "ont échoué).")
        # Spec : « Réseau Wikipédia indisponible → repli sur le cache même
        # expiré s'il existe ». C'est le mode de panne déjà vu deux fois
        # (HTTP 429) — sauter Phase 3 alors qu'un cache valide (hors TTL)
        # existe serait une dégradation évitable.
        fallback = _load_discovery(arrival_airports, ignore_ttl=True, **cache_key)
        if fallback is not None:
            print(f"♻️  Repli sur le cache de découverte même expiré "
                  f"({HUB_DISCOVERY_FILE}) : {fallback}")
            return fallback
        print("   Aucun cache de repli disponible pour ce périmètre. "
              "Phase 3 sera sautée.")
        return []

    # 2. écart avec ce qu'on voit déjà en billet unique
    seen = seen_carriers_from_csv(GOOGLE_FLIGHTS_CSV)
    if not seen:
        print(f"ℹ️  {GOOGLE_FLIGHTS_CSV} absent ou vide → aucune compagnie connue, "
              f"tout le réseau est candidat (comportement du premier run)")
    gap = compute_gap(network, seen)
    print(f"🔍 Écart : {len(gap)} liaisons portées par des compagnies jamais "
          f"vues en billet unique ({len(seen)} compagnies connues)")

    gap, pruned = prune_domestic_gateways(gap, destination_countries)
    if pruned:
        print(f"🔪 {pruned} passerelle(s) écartée(s) : même pays que la "
              f"destination, donc inutilisables comme hub self-transfer")

    # 3. signal B
    layovers = count_observed_layovers()
    if not layovers:
        print("ℹ️  Aucune escale en cache → signal B vide, le ranking repose "
              "sur le prix du leg-1 (normal au premier run après la mise à jour)")

    # 4. filtre C
    gateways = sorted({r.gateway for r in gap})
    print(f"💰 Sonde leg-1 vers {len(gateways)} passerelles "
          f"depuis {len(departures)} départs (date témoin {probe_date})")
    leg1_prices = await probe_leg1_prices_async(
        gateways, departures, probe_date, search=probe,
    )

    # 5. ranking
    candidates = rank_candidates(
        gap, layovers, leg1_prices,
        max_leg1_price=HUB_MAX_LEG1_PRICE, max_hubs=MAX_DISCOVERED_HUBS,
    )
    if not candidates:
        print(f"❌ Aucune passerelle sous {HUB_MAX_LEG1_PRICE} € de leg-1. "
              f"Augmente HUB_MAX_LEG1_PRICE ou vérifie les sondes.")
        return []

    console.print(render_candidates_table(candidates))
    hubs = [c.gateway for c in candidates]
    _save_discovery(hubs, arrival_airports, **cache_key)
    print(f"\n💾 {len(hubs)} hubs sauvés dans {HUB_DISCOVERY_FILE} : {hubs}")
    return hubs


def discover_hubs(request, *, force_refresh: bool = False):
    """Wrapper sync, comme `prefilter_routes` / `run_calendar_picker_scraper`."""
    return asyncio.run(
        discover_hubs_async(request, force_refresh=force_refresh))
