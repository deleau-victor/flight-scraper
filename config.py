"""Configuration partagée entre tous les scrapers"""

from datetime import date

# ============ DATES & DURÉES ============
START_DATE = date(2027, 4, 28)
END_DATE = date(2027, 5, 21)
TRIP_DURATIONS = [21, 22, 23, 24, 25, 26, 27]

# 0=lundi
# 1=mardi
# 2=mercredi
# 3=jeudi
# 4=vendredi
# 5=samedi
# 6=dimanche
ALLOWED_DEPARTURE_WEEKDAYS = [2, 3, 4, 5]  # mer, jeu, ven, sam
ALLOWED_RETURN_WEEKDAYS = [4, 5, 6, 0]  # ven, sam, dim, lun

# ============ AÉROPORTS ============
DEPARTURE_AIRPORTS = ["CDG", "ORY", "BVA", "CRL", "BRU"]
ARRIVAL_AIRPORTS = ["LIM", "CUZ", "AQP"]

# Coût d'acheminement A/R depuis ton domicile (€)
# ESSENCE | PÉAGE | PARKING (29 jours)
DEPARTURE_AIRPORTS_COST = {
    "CDG": 155, #  50 | 10 | 120
    "ORY": 180, #  70 | 15 | 130
    "BVA": 110, #  20 | 00 | 100
    "CRL": 280, # 100 | 30 | 150
    "BRU": 180, # 100 | 30 |  50
}

# Coût d'acheminement local depuis l'aéroport d'arrivée (€)
ARRIVAL_AIRPORTS_TRANSPORT_COST = {
    "LIM": 0,
    "CUZ": 0,
    "AQP": 0,
}

# ============ FILTRES ============
MAX_DURATION_HOURS = 30
MIN_PRICE = 200
MAX_PRICE = 5000

# ============ SCRAPING ============
THROTTLE_MIN = 1
THROTTLE_MAX = 3
TOP_FLIGHTS_PER_COMBO = 3
MAX_RETRIES = 2
SKIP_AIRPORT_AFTER_FAILURES = 3

# Au-delà de ce nombre de combinaisons, le run durera des heures et on le
# dit avant de commencer. Un seuil, pas une limite : une recherche large
# reste légitime, elle doit juste être annoncée.
MAX_CANDIDATES_WARN = 5000

# ============ PARALLÉLISATION ============
PARALLEL_WORKERS = 4  # 3-4 optimal, plus = risque blocage Google

# ============ CACHE & PRÉFILTRAGE ============
USE_CACHE = True
USE_PREFILTER = True
CACHE_TTL_HOURS = 24
ROUTE_VALIDITY_TTL_DAYS = 7

# ============ SELF-TRANSFER ============
# None → hubs calculés par Phase 0. Liste non vide → override explicite, Phase 0
# sautée (utile en debug ou pour reproduire un run passé).
SELF_TRANSFER_HUBS = None
# Deux planchers, parce que le temps au sol d'un self-transfer ne contient pas
# les mêmes opérations selon ce qu'on emporte (cf. spec §5.3) : avec une soute
# il faut le tapis, le dépôt, et le couperet d'enregistrement du second billet
# à T−60 — soit ~2 h 35 sans le moindre retard. Sans soute, rien que le
# couperet.
MIN_LAYOVER_HOURS_CABIN = 2.5
MIN_LAYOVER_HOURS_CHECKED = 4
MAX_LAYOVER_HOURS = 28
SELF_TRANSFER_MAX_COMBOS = 30
SELF_TRANSFER_LEGS_PER_SEARCH = 8
SELF_TRANSFER_TEST_DAY_BEFORE = True

# ============ PHASE 0 — HUB DISCOVERY ============
USE_HUB_DISCOVERY = True
HUB_DISCOVERY_TTL_DAYS = 30   # un réseau aérien bouge en semaines, pas en heures
MAX_DISCOVERED_HUBS = 6       # au-delà, Phase 3 devient trop longue
HUB_MAX_LEG1_PRICE = 150      # € ; sonde one-way, au-delà la passerelle ne se rentabilise pas
# Date témoin leg-1 = milieu de la fenêtre START_DATE..END_DATE, jamais à son
# bord (calculée dans hub_discovery.discover_hubs_async — pas de décalage fixe
# ici : un décalage constant peut tomber après END_DATE si la fenêtre est
# courte).
WIKIPEDIA_LANG = "en"         # les tables EN sont les mieux tenues

# ============ SCORING ============
COST_PER_HOUR_OVER_REF = 30
DURATION_REFERENCE_HOURS = 16
COST_PER_EXTRA_STOP = 100
SELF_TRANSFER_PENALTY = 80

# ─── Bagages : comparer à franchise équivalente ───
# Ce que l'utilisateur emporte. En "cabin", la soute cesse de compter dans les
# deux sens : ni crédit quand elle est incluse, ni pénalité quand elle manque.
BAGGAGE_REQUIREMENT = "checked"      # "cabin" | "checked"
# Coûts PAR TRAJET SIMPLE : les compagnies facturent par direction, et une
# offre self-transfer regroupe quatre billets one-way.
BAGGAGE_CABIN_COST_ONE_WAY = 20
BAGGAGE_CHECKED_COST_ONE_WAY = 35

# ─── Panneau de réservation (Phase 4) ───
USE_BOOKING_PANEL = True
BOOKING_PANEL_TOP_N = 25          # aligné sur TOP_COMBOS_PHASE2
BOOKING_PANEL_LOCALE = "en-US"    # figée : les parseurs ne gèrent que l'en-US,
                                  # et le patch force déjà cette locale pour
                                  # éviter les variations régionales de format
# Au-delà de ce seuil, on doute de l'identité de l'itinéraire rendu plutôt
# que de croire à l'aubaine : les remises mesurées plafonnent à 15,5 %.
BOOKING_PANEL_MAX_PLAUSIBLE_DISCOUNT = 0.40

# ============ FICHIERS ============
DATA_DIR = "data"
GOOGLE_FLIGHTS_CSV = f"{DATA_DIR}/google_flights.csv"
SELF_TRANSFER_CSV = f"{DATA_DIR}/self_transfer.csv"
FINAL_RANKING_CSV = f"{DATA_DIR}/final_ranking.csv"

# ============ PHASE 1 — CALENDAR PICKER ============
USE_CALENDAR_PHASE = True
TOP_COMBOS_PHASE2 = 25
CALENDAR_SLIDE_THROTTLE_MIN = 1.0
CALENDAR_SLIDE_THROTTLE_MAX = 2.5
CALENDAR_WAIT_FOR_MATRIX_MS = 8000
CALENDAR_GOTO_TIMEOUT_MS = 12000
CALENDAR_RESULTS_TIMEOUT_MS = 12000