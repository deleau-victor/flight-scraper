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
from collections import defaultdict
from dataclasses import dataclass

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

    Casefold, retrait des suffixes commerciaux usuels, compactage. Aucun fuzzy
    matching : en cas de doute, ne pas rapprocher.
    """
    if not name:
        return ""
    key = name.casefold().strip()
    for suffix in _CARRIER_SUFFIXES:
        if key.endswith(" " + suffix):
            key = key[: -len(suffix) - 1].strip()
            break
    return _NON_ALPHANUM_RE.sub("", key)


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
    Fichier présent mais illisible (encodage non UTF-8, ex. ré-enregistré
    depuis Excel) → set() aussi, mais avec un avertissement visible : ce
    n'est pas la même situation, et un set() muet serait indiscernable du
    premier run alors que la cause est un fichier corrompu.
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
    except (OSError, csv.Error):
        return set()
    return out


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
    `max_leg1_price`. Tri : escales observées décroissantes (signal B), puis
    prix du leg-1 croissant. Cap à `max_hubs`.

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

    candidates.sort(key=lambda c: (-c.observed_layovers, c.best_leg1_price, c.gateway))
    return candidates[:max_hubs]


_LEG1_PROBE_RESULTS = 3     # 3 suffit pour connaître l'ordre de grandeur du prix


def _default_leg1_search(date_dep, from_ap: str, to_ap: str, max_results: int):
    """Sonde par défaut : réutilise le chemin one-way existant, donc son cache."""
    from scrapers.self_transfer_builder import search_one_way

    return search_one_way(date_dep, from_ap, to_ap, max_results)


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
        print(
            f"⚠️  {len(errors)} sonde(s) leg-1 en erreur, ignorée(s) : "
            f"{', '.join(sorted(errors))}"
        )
    return best_by_gateway
