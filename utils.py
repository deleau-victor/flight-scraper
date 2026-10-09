"""Helpers partagés"""

import re
from datetime import date, datetime, timedelta
from config import (
    START_DATE, END_DATE, TRIP_DURATIONS,
    ALLOWED_DEPARTURE_WEEKDAYS, ALLOWED_RETURN_WEEKDAYS,
    DEPARTURE_AIRPORTS, DEPARTURE_AIRPORTS_COST,
    ARRIVAL_AIRPORTS, ARRIVAL_AIRPORTS_TRANSPORT_COST,
    COST_PER_HOUR_OVER_REF, DURATION_REFERENCE_HOURS,
    COST_PER_EXTRA_STOP, SELF_TRANSFER_PENALTY,
)


AIRLINE_HUBS = {
    "Iberia": "Madrid (MAD)",
    "Air Europa": "Madrid (MAD)",
    "Vueling": "Barcelone (BCN)",
    "LEVEL": "Barcelone (BCN)",
    "KLM": "Amsterdam (AMS)",
    "Air France": "Paris (CDG)",
    "Lufthansa": "Francfort (FRA) / Munich (MUC)",
    "United": "Houston (IAH) / Newark (EWR)",
    "Aeromexico": "Mexico (MEX)",
    "LATAM": "Madrid (MAD) / São Paulo (GRU)",
    "Avianca": "Bogotá (BOG)",
    "Air Canada": "Montréal (YUL) / Toronto (YYZ)",
    "Air Transat": "Montréal (YUL)",
    "Delta": "Atlanta (ATL) / NYC (JFK)",
    "American": "Miami (MIA) / Dallas (DFW)",
    "TAP": "Lisbonne (LIS)",
    "Copa": "Panama (PTY)",
    "British Airways": "Londres (LHR)",
    "Iberojet": "Madrid (MAD)",
    "Brussels Airlines": "Bruxelles (BRU)",
    "Ryanair": "Low-cost",
    "Wizz Air": "Low-cost",
    "easyJet": "Low-cost",
    "Transavia": "Low-cost",
    "TUI": "Low-cost",
    "Air Serbia": "Belgrade (BEG)",
}


def infer_layover(airline_name: str) -> str:
    if not airline_name:
        return "?"
    
    airlines = [a.strip() for a in airline_name.split(",")]
    
    hubs = []
    for airline in airlines:
        for known, hub in AIRLINE_HUBS.items():
            if known.lower() in airline.lower():
                hubs.append(hub)
                break
    
    unique_hubs = list(dict.fromkeys(hubs))
    
    if not unique_hubs:
        return f"? ({airline_name})"
    return " → ".join(unique_hubs)


def parse_price(price_str) -> float:
    if not price_str or price_str == 0:
        return float('inf')
    if isinstance(price_str, (int, float)):
        return float(price_str)
    cleaned = str(price_str).replace(',', '').replace(' ', '')
    match = re.search(r'[\d.]+', cleaned)
    return float(match.group()) if match else float('inf')


def parse_duration_to_minutes(duration_str) -> int:
    if not duration_str:
        return 0
    if isinstance(duration_str, (int, float)):
        return int(duration_str)
    h_match = re.search(r'(\d+)\s*(?:hr|h)', str(duration_str))
    m_match = re.search(r'(\d+)\s*(?:min|m)', str(duration_str))
    h = int(h_match.group(1)) if h_match else 0
    m = int(m_match.group(1)) if m_match else 0
    return h * 60 + m


def format_duration(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    return f"{h}h{m:02d}" if m else f"{h}h"


def parse_time_str(time_str: str, year: int = 2026) -> datetime | None:
    if not time_str:
        return None
    try:
        parts = str(time_str).split(" on ")
        if len(parts) != 2:
            return None
        time_part, date_part = parts
        date_clean = date_part.split(", ", 1)[1] if ", " in date_part else date_part
        full_str = f"{time_part.strip()} {date_clean.strip()} {year}"
        return datetime.strptime(full_str, "%I:%M %p %b %d %Y")
    except (ValueError, IndexError):
        return None


def calculate_layover_minutes(arrival_str: str, departure_str: str) -> int | None:
    arr = parse_time_str(arrival_str)
    dep = parse_time_str(departure_str)
    if not arr or not dep:
        return None
    delta = dep - arr
    minutes = int(delta.total_seconds() / 60)
    if minutes < 0:
        return None
    return minutes


def derive_layover_minutes(before, after) -> int | None:
    """Minutes au sol entre deux segments, dates comprises.

    `before` et `after` sont des `SegmentFacts`. Les DATES comptent : un vol
    de nuit arrive à 23:40 et repart à 06:15 le lendemain, soit 6 h 35 au
    sol. Une soustraction d'heures seules rendrait −17 h 25, et
    `calculate_layover_minutes` — qui ne voit que des heures — rend déjà None
    sur un négatif : l'escale disparaîtrait au lieu d'être juste.

    Rend None dès qu'une donnée manque ou que l'ordre est impossible. None
    signifie « inconnue », jamais « nulle » : les confondre ferait passer un
    enchaînement irréalisable pour une correspondance serrée.
    """
    from datetime import datetime

    if not all((before.arr_date, before.arr_time, after.dep_date, after.dep_time)):
        return None
    try:
        arr = datetime.fromisoformat(
            f"{before.arr_date}T{before.arr_time[0]:02d}:{before.arr_time[1]:02d}"
        )
        dep = datetime.fromisoformat(
            f"{after.dep_date}T{after.dep_time[0]:02d}:{after.dep_time[1]:02d}"
        )
    except (ValueError, TypeError):
        return None
    minutes = int((dep - arr).total_seconds() / 60)
    return minutes if minutes >= 0 else None


def get_transport_cost(dep_airport: str) -> int:
    return DEPARTURE_AIRPORTS_COST.get(dep_airport, 0)


def get_arrival_transport_cost(arrival_airport: str) -> int:
    return ARRIVAL_AIRPORTS_TRANSPORT_COST.get(arrival_airport, 0)


#: Ce que chaque valeur de BAGGAGE_REQUIREMENT implique d'emporter.
#: « checked » inclut le cabine : personne ne voyage avec une soute et rien en
#: cabine. L'hypothèse est ici explicite plutôt que tacite.
_BAGGAGE_REQUIREMENTS = {
    "cabin": frozenset({"cabin"}),
    "checked": frozenset({"cabin", "checked"}),
}


def compute_baggage_penalty(allowances, requirement: str) -> float:
    """Coût du bagage manquant, sommé sur les directions de l'offre.

    `allowances` associe à chaque billet le nombre de directions qu'il couvre :
    2 pour un aller-retour, 1 pour un one-way. Une offre self-transfer en
    compte quatre — si la soute manque sur plusieurs billets, elle se paie
    plusieurs fois.

    Une franchise inconnue (`BAGGAGE_UNKNOWN`, soit `-1`) ne coûte rien, et
    c'est une conséquence directe des comparaisons ci-dessous : on ne pénalise
    que sur l'égalité à `0`, c'est-à-dire sur une exclusion POSITIVEMENT
    reconnue. `-1` n'étant pas `0`, l'inconnu ne contribue rien sans qu'aucune
    branche n'ait à le dire. Ne pas remplacer ces `== 0` par des `!= 1` ou des
    tests de fausseté : `-1` deviendrait pénalisable, et une donnée manquante
    se déguiserait en donnée défavorable.

    Les coûts sont lus dans `config` À L'APPEL, et non liés à l'import : sans
    ça, `monkeypatch.setattr(config, ...)` n'aurait aucun effet.
    """
    import config

    needed = _BAGGAGE_REQUIREMENTS.get(requirement)
    if needed is None:
        raise ValueError(
            f"BAGGAGE_REQUIREMENT inconnu : {requirement!r} "
            f"(attendu l'un de {sorted(_BAGGAGE_REQUIREMENTS)})"
        )

    total = 0.0
    for allowance, directions in allowances:
        if "cabin" in needed and allowance.carry_on == 0:
            total += directions * config.BAGGAGE_CABIN_COST_ONE_WAY
        if "checked" in needed and allowance.checked == 0:
            total += directions * config.BAGGAGE_CHECKED_COST_ONE_WAY
    return total


def min_layover_minutes() -> int:
    """Plancher d'escale en self-transfer, selon ce que l'utilisateur emporte.

    `import config` ici et lecture par attribut, exactement comme
    `compute_baggage_penalty` : `from config import X` au niveau module
    FIGERAIT le nom à l'import, et `monkeypatch.setattr(config, ...)`
    n'aurait plus aucun effet — ni le réglage par requête que le
    multi-utilisateur demandera.
    """
    import config

    if config.BAGGAGE_REQUIREMENT not in _BAGGAGE_REQUIREMENTS:
        # Même message que `compute_baggage_penalty`. Un repli silencieux sur
        # le plancher CABIN (2 h 30, le plus court donc le plus risqué)
        # écrirait des offres self-transfer que le réglage de l'utilisateur
        # aurait dû exclure.
        raise ValueError(
            f"BAGGAGE_REQUIREMENT inconnu : {config.BAGGAGE_REQUIREMENT!r} "
            f"(attendu l'un de {sorted(_BAGGAGE_REQUIREMENTS)})"
        )
    hours = (
        config.MIN_LAYOVER_HOURS_CHECKED
        if config.BAGGAGE_REQUIREMENT == "checked"
        else config.MIN_LAYOVER_HOURS_CABIN
    )
    return int(hours * 60)


def calculate_score(
    prix: float, duree_min: int, escales: int,
    dep_airport: str, arrival_airport: str = None,
    self_transfer: bool = False,
    baggage_penalty: float = 0.0,
) -> float:
    """Coût généralisé, tout en euros.

    `prix` reçoit le prix RÉSERVABLE dès qu'un panneau a été lu, sinon le prix
    affiché par Google. `baggage_penalty` est déjà sommée sur les directions de
    l'offre par `compute_baggage_penalty` — ici c'est un coût de plus, au même
    titre que `transport_cost`. Sa valeur par défaut neutre est ce qui permet
    aux sites d'appel antérieurs à Phase 4 de rester inchangés.
    """
    if prix == float('inf'):
        return float('inf')

    duree_h = duree_min / 60

    duree_penalty = max(0, (duree_h - DURATION_REFERENCE_HOURS) * COST_PER_HOUR_OVER_REF)
    escale_penalty = max(0, escales - 1) * COST_PER_EXTRA_STOP
    transport_cost = get_transport_cost(dep_airport)
    arrival_cost = get_arrival_transport_cost(arrival_airport) if arrival_airport else 0
    self_transfer_pen = SELF_TRANSFER_PENALTY if self_transfer else 0

    return (
        prix + duree_penalty + escale_penalty +
        transport_cost + arrival_cost + self_transfer_pen +
        baggage_penalty
    )


def generate_combinations() -> list[tuple]:
    """Génère les (date_aller, date_retour, duration, dep, arrival) valides"""
    combos = []
    current = START_DATE
    while current <= END_DATE:
        if current.weekday() in ALLOWED_DEPARTURE_WEEKDAYS:
            for duration in TRIP_DURATIONS:
                return_date = current + timedelta(days=duration)
                if return_date.weekday() in ALLOWED_RETURN_WEEKDAYS:
                    for dep in DEPARTURE_AIRPORTS:
                        for arrival in ARRIVAL_AIRPORTS:
                            combos.append((current, return_date, duration, dep, arrival))
        current += timedelta(days=1)
    return combos


# Google concatène « <durée> <IATA><nom complet de l'aéroport> » dans la cellule
# d'escale. On s'ancre sur l'unité de durée à gauche et sur la majuscule du nom
# à droite : `\b([A-Z]{3})\b` ne marche PAS, il n'y a pas de frontière de mot
# entre « AMS » et « Amsterdam ». Regex validée sur 14 formats réels.
_LAYOVER_CODE_RE = re.compile(r"(?:hr|min)\s*([A-Z]{3})(?=[A-Z])")


def extract_layover_codes(stop_cell_text: str | None) -> list[str]:
    """Codes IATA des escales lus dans le texte d'une cellule `.BbR8Ec`.

    '1 stop2 hr 15 min AMSAmsterdam Airport Schiphol' → ['AMS']
    'Nonstop'                                        → []

    Ne lève jamais : un format inconnu rend une liste vide. Le signal est une
    pondération de hub, pas une donnée critique.
    """
    if not stop_cell_text:
        return []
    return _LAYOVER_CODE_RE.findall(str(stop_cell_text))
