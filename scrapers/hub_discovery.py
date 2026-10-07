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

import csv
import os
import re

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
