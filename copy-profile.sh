#!/usr/bin/env bash
set -euo pipefail

# Ferme toutes les instances de firefox actives, nécessaire pour que Firefox lève le verrou sur le profil et permette de copier les fichiers de profil.
pkill firefox

# Recopie du profil firefox dans le répertoire de configuration de flight-scraper
uv run python copier_profil.py

# Définition de la variable d'environnement pour le profil Firefox de flight-scraper
FLIGHT_SCRAPER_FIREFOX_PROFILE=$HOME/.config/flight-scraper/ff-profil

# Vérification que le profil a bien été chargé, avec une vérification de le présence de tous les OTAs sur le panneau de réservation.
uv run python check_profil.py --panneau