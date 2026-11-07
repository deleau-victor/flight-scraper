"""Cache des résultats de recherche fast-flights"""

import json
import os
from datetime import date, datetime, timedelta
from config import CACHE_TTL_HOURS
from scrapers.prix import CLE_ORIGINE, ORIGINES, verifier_origine


CACHE_DIR = "data/cache"
ROUND_TRIP_CACHE = f"{CACHE_DIR}/round_trip"
ONE_WAY_CACHE = f"{CACHE_DIR}/one_way"
CALENDAR_CACHE = f"{CACHE_DIR}/calendar"

_dirs_ensured = False


def _ensure_cache_dirs():
    """Idempotent + memoized. makedirs(exist_ok=True) coûte 2 stat() syscalls à
    chaque appel — sur des milliers de cache hits ça représente ~100-200ms inutiles."""
    global _dirs_ensured
    if _dirs_ensured:
        return
    os.makedirs(ROUND_TRIP_CACHE, exist_ok=True)
    os.makedirs(ONE_WAY_CACHE, exist_ok=True)
    os.makedirs(CALENDAR_CACHE, exist_ok=True)
    _dirs_ensured = True


def _round_trip_key(date_aller: date, date_retour: date, dep: str, arrival: str) -> str:
    return f"{dep}_{arrival}_{date_aller.isoformat()}_{date_retour.isoformat()}"


#: Empreinte de version des entrées de cache. **À INCRÉMENTER** dès que
#: change la forme ou la SIGNIFICATION de ce qu'on écrit : un champ
#: ajouté, un champ dont le sens bouge, un correctif d'extraction qui
#: rend les anciennes entrées incomplètes.
#:
#: Pourquoi ce mécanisme existe. Le 2026-10-18, un cache écrit avant le
#: correctif d'appariement des chaînes a coûté 48 points de couverture
#: d'enrichissement — 49 % au lieu de 97 %. Ses entrées étaient fraîches
#: au sens du TTL et pourtant inexploitables : tout itinéraire à deux
#: escales y était tronqué à son premier segment, et RIEN ne le
#: signalait. Il a fallu trois runs et une mesure du cache pour le voir.
#:
#: Le TTL répond à « ces prix sont-ils encore d'actualité ? ».
#: L'empreinte répond à « ce code sait-il encore lire ce qu'il a
#: écrit ? ». Deux questions distinctes ; une entrée doit passer les
#: deux.
#:
#: Historique :
#:   1 — pose de l'empreinte (2026-10-18). Invalide tout ce qui précède,
#:       dont les entrées sans chaînes de segments complètes.
#:   2 — chaque entrée de prix porte l'ORIGINE de son prix (`_o` : « ota »
#:       ou « compagnie », 2026-10-21). Le sens de `prix_billet` change : le
#:       cache contenait déjà deux sortes de prix, d'agence et de compagnie,
#:       sans rien pour les distinguer. Le propriétaire a accepté de perdre
#:       le cache plutôt que d'en garder des entrées dont on ignore le sens.
#:   3 — `parse_segment_refs` lit la CHAÎNE ENTIÈRE (2026-11-07). Toute entrée
#:       antérieure porte des `segments` tronqués au premier vol : le lecteur
#:       d'alors n'en voyait qu'un, parce que seul le premier segment du
#:       paramètre `itinerary=` porte le préfixe que son motif exigeait.
#:       MESURÉ avant le bump : 341 vols sur 1640 en cache (20 %) avaient une
#:       chaîne repliée. Les resservir rendrait le correctif INVISIBLE pour
#:       eux, et ferait croire qu'il ne sert à rien — exactement la question
#:       à laquelle l'empreinte existe pour répondre, et le même motif que
#:       la version 1.
CACHE_VERSION = 3

#: La clé sous laquelle l'empreinte est écrite. Préfixée d'un souligné
#: pour ne jamais entrer en collision avec un champ de données.
CLE_VERSION = "_v"


def entree_utilisable(data: dict, exiger_origine: bool = True) -> bool:
    """Cette entrée est-elle à la fois RÉCENTE et LISIBLE par ce code ?

    Public parce que c'est un contrat, pas un détail : les quatre
    lecteurs du module passent par ici, et c'est le seul endroit où se
    décide qu'une entrée vaut mieux qu'un appel réseau.

    Une entrée sans empreinte est inutilisable : ce sont toutes celles
    écrites avant ce mécanisme, et on ne sait pas ce qu'elles contiennent.
    Au premier run, le cache se vide donc de lui-même — pas besoin de se
    souvenir d'un `rm`.

    Une entrée d'une version POSTÉRIEURE l'est aussi : après un retour en
    arrière sur le code, on ne sait pas davantage les lire.

    Une entrée de PRIX sans origine l'est aussi, au même titre : un prix
    dont on ignore s'il est d'agence ou de compagnie est un prix dont on
    ignore le sens, et mieux vaut un run plus lent. `exiger_origine=False`
    n'est pour qui ne stocke aucun prix de vol — le cache de calendrier,
    cf. `save_calendar_cache`.
    """
    if not isinstance(data, dict):
        return False
    if data.get(CLE_VERSION) != CACHE_VERSION:
        return False
    if exiger_origine and data.get(CLE_ORIGINE) not in ORIGINES:
        return False
    return _is_cache_valid(data.get("cached_at", ""))


def _is_cache_valid(cached_at_str: str) -> bool:
    try:
        cached_at = datetime.fromisoformat(cached_at_str)
        age = datetime.now() - cached_at
        return age < timedelta(hours=CACHE_TTL_HOURS)
    except (ValueError, TypeError):
        return False


def _flight_obj_to_dict(f) -> dict:
    from scrapers.booking_panel import format_segment_facts

    return {
        "name": getattr(f, "name", ""),
        "price": getattr(f, "price", ""),
        "departure": getattr(f, "departure", ""),
        "arrival": getattr(f, "arrival", ""),
        "duration": getattr(f, "duration", ""),
        "stops": getattr(f, "stops", 0),
        "arrival_time_ahead": getattr(f, "arrival_time_ahead", ""),
        "delay": getattr(f, "delay", ""),
        "is_best": getattr(f, "is_best", False),
        "layover_codes": list(getattr(f, "layover_codes", []) or []),
        # Format de Google, le même que dans `FlightOffer.segments` : une
        # grammaire de moins à maintenir.
        "segments": [
            f"{s.from_iata}-{s.to_iata}-{s.carrier}-{s.number}"
            f"-{s.date.replace('-', '')}"
            for s in (getattr(f, "segments", ()) or ())
        ],
        # Les faits traversent le cache : MESURÉ, un run complet peut être à
        # 3 cache / 0 réseau. Sans cette clé, la frise serait vide sur la
        # majorité des scans, et ce vide ressemblerait à un défaut
        # d'extraction alors que l'extraction avait réussi la première fois.
        "segment_facts": format_segment_facts(
            getattr(f, "segment_facts", {}) or {}
        ),
    }


class CachedFlightObj:
    """Recrée un objet Flight-like depuis un dict cache"""
    def __init__(self, data: dict, origine: str = ""):
        # La sorte du prix, héritée de l'ENTRÉE : le vol seul ne la porte pas.
        self.origine_prix = origine
        self.name = data.get("name", "")
        self.price = data.get("price", "")
        self.departure = data.get("departure", "")
        self.arrival = data.get("arrival", "")
        self.duration = data.get("duration", "")
        self.stops = data.get("stops", 0)
        self.arrival_time_ahead = data.get("arrival_time_ahead", "")
        self.delay = data.get("delay", "")
        self.is_best = data.get("is_best", False)
        # .get() : rétrocompatible avec les fichiers de cache antérieurs au champ
        self.layover_codes = data.get("layover_codes", [])
        # .get() : rétrocompatible avec les caches antérieurs au champ
        from scrapers.booking_panel import (
            parse_segment_facts_field, parse_segment_refs_field,
        )

        # `raw_segments` porte TOUS les segments d'UN SEUL tronçon (`f.segments`
        # est l'attribut d'un seul vol, posé par `patch_fast_flights_segments`)
        # — jamais plusieurs tronçons. Les joindre par « , » (le séparateur de
        # TRONÇON) les relirait comme autant de tronçons à un seul segment ;
        # « + » (le séparateur de SEGMENT au sein d'un même tronçon, cf.
        # `scrapers/booking_panel.py`) les relit comme la chaîne complète d'un
        # unique tronçon. `[0][0]` : premier (et seul) billet, premier (et
        # seul) tronçon de ce billet.
        raw_segments = data.get("segments", [])
        self.segments = (
            parse_segment_refs_field("+".join(raw_segments))[0][0]
            if raw_segments else ()
        )
        # Le `.get(..., "")` couvre les entrées écrites avant ce plan : elles
        # rendent {}, donc aucun fait, ce qui est exact — elles n'en portaient
        # pas.
        self.segment_facts = parse_segment_facts_field(
            data.get("segment_facts", "")
        )


class CachedResultObj:
    """Recrée un objet Result-like depuis un dict cache"""
    def __init__(self, data: dict):
        self.current_price = data.get("current_price", "")
        self.origine_prix = data.get(CLE_ORIGINE, "")
        self.flights = [
            CachedFlightObj(f, self.origine_prix)
            for f in data.get("flights", [])
        ]


# ============== ROUND TRIP CACHE ==============

def get_round_trip_cache(date_aller: date, date_retour: date, dep: str, arrival: str):
    _ensure_cache_dirs()
    key = _round_trip_key(date_aller, date_retour, dep, arrival)
    filepath = f"{ROUND_TRIP_CACHE}/{key}.json"
    
    if not os.path.exists(filepath):
        return None
    
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)
        
        if not entree_utilisable(data):
            return None
        
        return CachedResultObj(data)
    except (json.JSONDecodeError, IOError):
        return None


def save_round_trip_cache(date_aller: date, date_retour: date, dep: str, arrival: str, result, *, origine: str):
    """`origine` est obligatoire : un prix écrit sans sa sorte est illisible."""
    verifier_origine(origine)
    _ensure_cache_dirs()
    key = _round_trip_key(date_aller, date_retour, dep, arrival)
    filepath = f"{ROUND_TRIP_CACHE}/{key}.json"
    
    data = {
        CLE_VERSION: CACHE_VERSION,
        CLE_ORIGINE: origine,
        "cached_at": datetime.now().isoformat(),
        "current_price": getattr(result, "current_price", "") or "",
        "flights": [_flight_obj_to_dict(f) for f in result.flights] if result and result.flights else [],
    }
    
    try:
        _ecrire_entree(filepath, data)
    except IOError as e:
        print(f"      ⚠️  Erreur cache write {key}: {e}")


# ============== ONE WAY CACHE ==============

def _chemin_leg(query) -> str:
    """Fichier d'une requête de tronçon.

    La clé vient du TYPE (`LegQuery.cle_cache`) et non d'une composition
    locale : c'est ce qui garantit qu'un aller simple et un aller-retour de
    mêmes dates ne peuvent pas se percuter. Les `:` sont remplacés parce
    qu'ils ne sont pas portables en nom de fichier.
    """
    return f"{ONE_WAY_CACHE}/{query.cle_cache.replace(':', '_')}.json"


def get_leg_cache(query):
    """Vols en cache pour cette requête, ou `None` si jamais écrite.

    `None` et `[]` sont DISTINCTS : « aucun vol » est un résultat qui a
    coûté une requête, et le recacher évite de la repayer.
    """
    _ensure_cache_dirs()
    filepath = _chemin_leg(query)
    if not os.path.exists(filepath):
        return None
    try:
        with open(filepath, encoding="utf-8") as f:
            data = json.load(f)
        if not entree_utilisable(data):
            return None
        # RÉHYDRATÉS, pas rendus bruts : les consommateurs lisent `.price`,
        # `.departure`, `.segments`. Rendre le JSON ferait planter le run au
        # premier cache hit — et aucun test ne le verrait, puisque les
        # doublures de test fournissent déjà des objets.
        return [CachedFlightObj(fd, data[CLE_ORIGINE])
                for fd in data.get("flights", [])]
    except (json.JSONDecodeError, IOError):
        # Un fichier tronqué vaut une absence de cache, jamais un run perdu.
        return None


def _chemin_retour(cle: str) -> str:
    return f"{ONE_WAY_CACHE}/{cle.replace(':', '_')}.json"


def get_return_cache(cle: str):
    """Retour résolu en cache, ou `None`. Mêmes règles que `get_leg_cache`.

    Le contenu est un simple dict d'horaires et non un vol : un
    `ItineraryRow` porte des `SegmentRef`, qui ne se sérialisent pas tels
    quels, et seuls les horaires servent au calcul de correspondance.
    """
    _ensure_cache_dirs()
    filepath = _chemin_retour(cle)
    if not os.path.exists(filepath):
        return None
    try:
        with open(filepath, encoding="utf-8") as f:
            data = json.load(f)
        if not entree_utilisable(data):
            return None
        return data.get("retour")
    except (json.JSONDecodeError, IOError):
        return None


def save_return_cache(cle: str, donnees, *, origine: str) -> None:
    verifier_origine(origine)
    _ensure_cache_dirs()
    try:
        _ecrire_entree(_chemin_retour(cle), {
            CLE_VERSION: CACHE_VERSION,
            CLE_ORIGINE: origine,
            "cached_at": datetime.now().isoformat(),
            "retour": donnees})
    except IOError as e:
        print(f"      ⚠️  Erreur cache write {cle}: {e}")


def save_leg_cache(query, flights: list, *, origine: str) -> None:
    """Écrit les vols d'une requête. Symétrique de `get_leg_cache`.

    Sérialise par `_flight_obj_to_dict` et NON par `default=str` : un vol
    est un objet, et `default=str` en écrirait la repr — illisible à la
    relecture, et silencieusement. Une erreur d'écriture est signalée puis
    ignorée : perdre une entrée de cache ne vaut pas de perdre le run.

    `origine` (« ota » ou « compagnie ») est obligatoire : c'est la sorte
    des prix écrits, et sans elle l'entrée est illisible.
    """
    verifier_origine(origine)
    _ensure_cache_dirs()
    data = {
        CLE_VERSION: CACHE_VERSION,
        CLE_ORIGINE: origine,
        "cached_at": datetime.now().isoformat(),
        "flights": [_flight_obj_to_dict(f) for f in flights] if flights else [],
    }
    try:
        _ecrire_entree(_chemin_leg(query), data)
    except IOError as e:
        print(f"      ⚠️  Erreur cache write {query.cle_cache}: {e}")


#: Les entrées que CE process a écrites. Sert à les RETIRER si le run se
#: révèle dégradé : une entrée écrite pendant un régime pauvre vaut 24 h de
#: mauvais prix (`CACHE_TTL_HOURS`), et les CSV qui en découlent n'expirent
#: jamais. On retient les chemins plutôt que de filtrer sur `cached_at` :
#: une date ne distingue pas NOTRE écriture de celle d'un autre process.
_ecrites_par_ce_run: set[str] = set()


def _ecrire_entree(filepath: str, data: dict) -> None:
    """Écrit une entrée de cache et retient son chemin.

    UN seul point d'écriture pour les quatre `save_*_cache` : sans ça, le
    suivi serait à recopier quatre fois et un oubli ne se verrait pas.
    """
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    _ecrites_par_ce_run.add(filepath)


def oublier_ce_run() -> int:
    """Efface les entrées écrites par ce process, et rend leur nombre.

    Appelée quand le run se coupe sur une dégradation : ce qu'il a écrit
    pendant qu'il se dégradait ne doit pas resservir. Les entrées des runs
    PRÉCÉDENTS restent — elles ont été écrites dans un régime sain.

    Un fichier déjà disparu ne fait pas échouer l'effacement : on compte ce
    qu'on a réellement retiré, pas ce qu'on a tenté.
    """
    efface = 0
    for chemin in sorted(_ecrites_par_ce_run):
        try:
            os.remove(chemin)
            efface += 1
        except OSError:
            pass
    _ecrites_par_ce_run.clear()
    return efface


def entrees_perimees() -> int:
    """Combien d'entrées de cache le code ne sait PLUS lire.

    Le run devra les recharger. Extraite de `cache_stats`, qui calculait déjà
    ce nombre mais se contentait de l'imprimer — or c'est AVANT la dépense
    qu'il sert.

    MESURÉ le 2026-11-07 : l'empreinte est passée à v3 (la lecture des
    chaînes avait changé) et 219 entrées sont devenues illisibles d'un coup.
    Le run suivant a chargé 351 pages là où le même travail en a coûté 183
    une fois le cache reconstruit.

    Un fichier ILLISIBLE compte comme une entrée périmée : ce qui importe est
    ce que le run devra repayer, pas la raison pour laquelle il le paiera.
    """
    _ensure_cache_dirs()
    perimees = 0
    for repertoire, exiger in ((ROUND_TRIP_CACHE, True), (ONE_WAY_CACHE, True),
                               (CALENDAR_CACHE, False)):
        if not os.path.exists(repertoire):
            continue
        for nom in os.listdir(repertoire):
            if not nom.endswith(".json"):
                continue
            try:
                with open(os.path.join(repertoire, nom), encoding="utf-8") as fh:
                    if not entree_utilisable(json.load(fh),
                                             exiger_origine=exiger):
                        perimees += 1
            except (json.JSONDecodeError, IOError):
                perimees += 1
    return perimees


def cache_stats():
    _ensure_cache_dirs()
    rt_files = [f for f in os.listdir(ROUND_TRIP_CACHE) if f.endswith(".json")] if os.path.exists(ROUND_TRIP_CACHE) else []
    ow_files = [f for f in os.listdir(ONE_WAY_CACHE) if f.endswith(".json")] if os.path.exists(ONE_WAY_CACHE) else []
    cal_files = [f for f in os.listdir(CALENDAR_CACHE) if f.endswith(".json")] if os.path.exists(CALENDAR_CACHE) else []

    total_size = sum(
        os.path.getsize(os.path.join(ROUND_TRIP_CACHE, f)) for f in rt_files
    ) + sum(
        os.path.getsize(os.path.join(ONE_WAY_CACHE, f)) for f in ow_files
    ) + sum(
        os.path.getsize(os.path.join(CALENDAR_CACHE, f)) for f in cal_files
    )

    # On compte ce qui est LISIBLE, pas ce qui traîne sur le disque. Le
    # propriétaire lit cette ligne pour décider s'il doit purger : lui
    # annoncer des fichiers que le code refuse lui ferait croire à un
    # cache chaud et lui cacherait la cause de son prochain run lent.
    # C'est le défaut qui a coûté 48 points de couverture le 2026-10-18.
    def _lisibles(repertoire, fichiers, exiger_origine):
        n = 0
        for nom in fichiers:
            try:
                with open(os.path.join(repertoire, nom), encoding="utf-8") as fh:
                    # Le calendrier est exempté d'origine, cf.
                    # `save_calendar_cache` : c'est l'APPELANT qui le dit,
                    # par un drapeau, et non cette fonction qui le devine en
                    # comparant des chemins.
                    if entree_utilisable(
                            json.load(fh), exiger_origine=exiger_origine):
                        n += 1
            except (json.JSONDecodeError, IOError):
                pass
        return n

    rt, ow, cal = (
        _lisibles(ROUND_TRIP_CACHE, rt_files, exiger_origine=True),
        _lisibles(ONE_WAY_CACHE, ow_files, exiger_origine=True),
        _lisibles(CALENDAR_CACHE, cal_files, exiger_origine=False),
    )
    perimees = len(rt_files) + len(ow_files) + len(cal_files) - rt - ow - cal

    suffixe = (f", {perimees} ignorée(s) — empreinte v{CACHE_VERSION} "
               f"absente ou dépassée" if perimees else "")
    print(
        f"📦 Cache : {rt} round-trip + {ow} one-way + "
        f"{cal} calendar ({total_size / 1024:.1f} KB{suffixe})"
    )


def clear_cache():
    import shutil
    if os.path.exists(CACHE_DIR):
        shutil.rmtree(CACHE_DIR)
    _ensure_cache_dirs()
    print("🗑️  Cache vidé")


# ============== CALENDAR CACHE ==============

def _calendar_key(dep: str, arrival: str, anchor: date) -> str:
    return f"{dep}_{arrival}_{anchor.isoformat()}"


def get_calendar_cache(dep: str, arrival: str, anchor: date):
    """Retourne list[CalendarCell] ou None si miss/expiré.

    Import local de CalendarCell pour éviter cycle d'import (cache importé
    par calendar_picker_scraper).
    """
    _ensure_cache_dirs()
    filepath = f"{CALENDAR_CACHE}/{_calendar_key(dep, arrival, anchor)}.json"
    if not os.path.exists(filepath):
        return None
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)
        # Exemptée d'origine : cf. `save_calendar_cache`.
        if not entree_utilisable(data, exiger_origine=False):
            return None
        from scrapers.calendar_picker_scraper import CalendarCell
        return [
            CalendarCell(
                date_aller=date.fromisoformat(c["date_aller"]),
                date_retour=date.fromisoformat(c["date_retour"]),
                dep=c["dep"],
                arrival=c["arrival"],
                prix=float(c["prix"]),
                deeplink_token=c.get("deeplink_token", ""),
            )
            for c in data.get("cells", [])
        ]
    except (json.JSONDecodeError, IOError, KeyError):
        return None


def save_calendar_cache(dep: str, arrival: str, anchor: date, cells: list):
    """Écrit les cellules d'un calendrier de prix.

    SEULE écrivaine à ne PAS poser l'origine du prix (`_o`), et c'est voulu :
    ces cellules viennent d'une autre page, que le jeton d'URL ne traverse
    pas, donc la question « prix d'agence ou de compagnie ? » n'a pas de
    réponse qui lui soit propre. Elles servent à CHOISIR des dates, jamais à
    classer des offres — un écart de sorte n'y fausse aucun classement.
    Les lecteurs de ce cache passent donc `exiger_origine=False`.
    """
    _ensure_cache_dirs()
    filepath = f"{CALENDAR_CACHE}/{_calendar_key(dep, arrival, anchor)}.json"
    data = {
        CLE_VERSION: CACHE_VERSION,
        "cached_at": datetime.now().isoformat(),
        "cells": [
            {
                "date_aller": c.date_aller.isoformat(),
                "date_retour": c.date_retour.isoformat(),
                "dep": c.dep,
                "arrival": c.arrival,
                "prix": c.prix,
                "deeplink_token": c.deeplink_token,
            }
            for c in cells
        ],
    }
    try:
        _ecrire_entree(filepath, data)
    except IOError as e:
        print(f"      ⚠️  Erreur calendar cache write {_calendar_key(dep, arrival, anchor)}: {e}")