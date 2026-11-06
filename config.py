"""Réglages de DÉPLOIEMENT, partagés par tous les scrapers.

Aucun paramètre de recherche ici : ils vivent dans le contrat
`search/v1` et dans `SearchRequest`, et arrivent par argument. La règle
qui a servi à trancher : un paramètre de recherche est ce qu'un
utilisateur choisit, un réglage de déploiement est ce que la réalité
impose.
"""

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
PARALLEL_WORKERS = 5  # 3-4 optimal, plus = risque blocage Google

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
# Plafond de salubrité sur UN tronçon brut, avant tout assemblage. Ce n'est
# PAS un critère d'utilisateur : le critère de prix s'applique au total du
# voyage (`SearchRequest.accepts_price`), et imposer un `min_price` de voyage
# à un vol isolé écarterait un CDG-MAD à 45 €. Reste en déploiement parce
# qu'il borne ce que le scraper accepte de lire, pas ce que l'utilisateur veut.
SELF_TRANSFER_LEG_PRICE_CEILING = 5000
SELF_TRANSFER_MAX_COMBOS = 30
SELF_TRANSFER_LEGS_PER_SEARCH = 8
SELF_TRANSFER_TEST_DAY_BEFORE = True

# ============ PHASE 0 — HUB DISCOVERY ============
USE_HUB_DISCOVERY = True
HUB_DISCOVERY_TTL_DAYS = 30   # un réseau aérien bouge en semaines, pas en heures
MAX_DISCOVERED_HUBS = 6       # au-delà, Phase 3 devient trop longue
HUB_MAX_LEG1_PRICE = 150      # € ; sonde one-way, au-delà la passerelle ne se rentabilise pas
# Date témoin leg-1 = milieu de la fenêtre de départ de la REQUÊTE, jamais à
# son bord (calculée dans hub_discovery.discover_hubs_async — pas de décalage
# fixe ici : un décalage constant peut tomber hors fenêtre si celle-ci est
# courte).
WIKIPEDIA_LANG = "en"         # les tables EN sont les mieux tenues

# ─── Poids du score ───
# Ce sont de vraies PRÉFÉRENCES utilisateur — « combien vaut une heure de
# trajet pour toi » — laissées ici par YAGNI. Ce sont les premières
# candidates au contrat search/v* si l'interface propose un jour un curseur
# « privilégier le prix / la rapidité ». Écrit pour qu'on sache que leur
# présence ici est un choix et non un oubli.
COST_PER_HOUR_OVER_REF = 30
DURATION_REFERENCE_HOURS = 16
COST_PER_EXTRA_STOP = 100
SELF_TRANSFER_PENALTY = 80

# ─── Bagages : comparer à franchise équivalente ───
# Ce que l'utilisateur emporte est désormais dans le contrat (`baggage`) : en
# "cabin", la soute cesse de compter dans les deux sens — ni crédit quand elle
# est incluse, ni pénalité quand elle manque.
#
# Ces deux COÛTS restent ici parce que ce sont des estimations de marché et
# non des choix : l'utilisateur décide s'il emporte une soute, pas ce qu'elle
# coûte. Par TRAJET SIMPLE, les compagnies facturant par direction, et une
# offre self-transfer regroupant quatre billets one-way.
BAGGAGE_CABIN_COST_ONE_WAY = 20
BAGGAGE_CHECKED_COST_ONE_WAY = 35

# ─── Panneau de réservation (Phase 4) ───
USE_BOOKING_PANEL = True
BOOKING_PANEL_LOCALE = "en-US"    # figée : les parseurs ne gèrent que l'en-US,
                                  # et le patch force déjà cette locale pour
                                  # éviter les variations régionales de format
# Tolérance de l'AUDIT D'ÉQUIVALENCE : écart relatif admis entre le prix de
# recherche et le minimum du panneau avant de douter. Deux itinéraires mesurés
# (2026-10-21) donnent un écart nul au centime ; cette valeur n'est PAS une
# mesure, c'est une marge pour laisser vivre un écart faible (arrondi, quelques
# euros) sans crier.
#
# Deux bornes, dans deux sens :
#   * PAR LE HAUT, 5,23 % exactement, pas « ~5 % » : le seul défaut d'identité
#     jamais mesuré (CDG→LIM, mauvais retour épinglé) valait 945 € au panneau
#     contre 898 € de recherche, soit (945 - 898) / 898 = 5,234 %. Une
#     tolérance de 5,23 % ou plus ferait taire exactement le défaut que ce
#     garde-fou existe pour attraper. 0,05 laisse 0,23 point de marge.
#   * PAR LE BAS, ce choix a un coût qu'il faut LIRE : 5 % est AU-DESSUS du bas
#     de la fourchette de remises OTA mesurée (3 % à 37 %). Un jeton d'URL qui
#     cesserait d'agir fait remonter le prix de recherche de la remise OTA ;
#     si cette remise est inférieure à 5 %, l'écart reste sous la tolérance et
#     l'audit ne dit RIEN. L'audit est donc AVEUGLE aux faibles remises : un
#     silence de sa part ne prouve pas que le jeton agisse. Le certificat
#     « agence sur tout le run » ne vaut donc que par ce qu'il EXCLUT (cf.
#     `fast_flights_patch.rapport_regime`), jamais comme preuve positive.
# À resserrer ou élargir selon le taux que rapporte le run.
BOOKING_PANEL_EQUIVALENCE_TOLERANCE = 0.05

# ============ FICHIERS ============
DATA_DIR = "data"
GOOGLE_FLIGHTS_CSV = f"{DATA_DIR}/google_flights.csv"
SELF_TRANSFER_CSV = f"{DATA_DIR}/self_transfer.csv"
FINAL_RANKING_CSV = f"{DATA_DIR}/final_ranking.csv"

#: Combien de chaînes absentes le filet tente de résoudre par run.
#:
#: Une tentative coûte UNE page, mais une tentative qui RÉUSSIT en coûte
#: TROIS : la recherche du filet, puis la résolution du retour, puis le
#: panneau — deux chargements que cette offre ne payait pas du tout quand
#: elle était abandonnée sans être lue. Douze récupérations valent donc ~36
#: chargements, pas douze (revue du 2026-11-06, Importante 5).
#:
#: Et il n'y a pas de marge où en prendre : le run du 2026-11-06 a chargé 350
#: pages pour un budget de 298, soit 52 de trop, sur un compte déjà bridé une
#: fois par le volume. `charge` avertit mais n'arrête rien. D'où 4, qui plafonne
#: le filet à ~12 chargements. Au-delà, l'offre garde son étiquette
#: `not-pinnable` et le run dit combien ont été sautées.
FILET_MAX_RESOLUTIONS = 4

# ============ PHASE 1 — CALENDAR PICKER ============
USE_CALENDAR_PHASE = True
TOP_COMBOS_PHASE2 = 25
CALENDAR_SLIDE_THROTTLE_MIN = 1.0
CALENDAR_SLIDE_THROTTLE_MAX = 2.5
CALENDAR_WAIT_FOR_MATRIX_MS = 8000
CALENDAR_GOTO_TIMEOUT_MS = 12000
CALENDAR_RESULTS_TIMEOUT_MS = 12000