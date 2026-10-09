"""Modèle de données unifié pour tous les scrapers"""

from dataclasses import dataclass, asdict
import csv
import os


@dataclass
class FlightOffer:
    source: str
    
    depart_date: str
    depart_jour: str
    retour_date: str
    retour_jour: str
    nuits: int
    
    from_airport: str
    to_airport: str
    
    prix_billet: float
    transport_cost: int
    arrival_transport_cost: int
    prix_total: float
    prix_str: str
    
    compagnies: str
    escale: str
    duree_min: int
    duree_fmt: str
    nb_escales: int
    
    depart_h: str = ""
    arrivee_h: str = ""
    j_plus: str = ""
    
    is_best: bool = False
    self_transfer: bool = False
    booking_url: str = ""
    tendance: str = ""
    legs_detail: str = ""

    # ─── Panneau de réservation (Phase 4) ───
    # `prix_billet` conserve TOUJOURS le prix affiché par Google : l'écart avec
    # `prix_reservable` est ce qui rend la remise OTA auditable, et il alimente
    # le garde-fou de la coupe au top-N.
    # `segments` porte de quoi reconstruire le tfs : le patch attache les
    # segments aux objets Flight, mais ceux-ci sont jetés à la construction de
    # l'offre. Sans ce champ, l'enrichissement n'aurait rien à épingler.
    segments: str = ""
    # Faits d'affichage, en JSON et indexés par identité de segment — pas
    # dans `segments`, dont le format joint ses valeurs par « - » et porte
    # l'épinglage (cf. spec §3.3).
    segments_facts: str = ""
    # Les segments du RETOUR, découverts par `resolve_return_segments_async`
    # pendant l'enrichissement. Sans ce champ ils étaient jetés, et le lien
    # reconstructible ne pouvait mener qu'à la page de résultats.
    segments_retour: str = ""
    # Pourquoi cette offre est, ou n'est pas, enrichie. Jeu de valeurs réel :
    #   ""             enrichissement jamais tenté (ex. coupée au top-N) ;
    #   "ok"           tous les billets lus, sans perte ;
    #   "degraded:…"   lue, mais une ligne vendeur perdue — prix possiblement haut ;
    #   "partial:…"    billets manquants, prix affiché conservé ;
    #   "not-pinnable:…"  itinéraire non épinglable, jamais lu.
    # Une seule étiquette agrégée par offre. Les causes par billet
    # (`panel:no-vendors`, `return-segments:mismatch`, `pin:exception:…`)
    # vivent dans les avertissements, PAS dans ce champ. L'interface traduit ;
    # elle n'a pas à deviner.
    enrichment_stage: str = ""
    prix_reservable: float = 0.0
    vendeur: str = ""
    booking_options: str = ""
    baggage_penalty: float = 0.0
    baggage_detail: str = ""

    score: float = 0.0


def save_flights_to_csv(flights: list[FlightOffer], filepath: str):
    if not flights:
        return
    
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    
    with open(filepath, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=asdict(flights[0]).keys())
        writer.writeheader()
        for flight in flights:
            writer.writerow(asdict(flight))


def load_flights_from_csv(filepath: str) -> list[FlightOffer]:
    if not os.path.exists(filepath):
        return []
    
    flights = []
    with open(filepath, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            row["nuits"] = int(row["nuits"])
            row["prix_billet"] = float(row["prix_billet"])
            row["transport_cost"] = int(row["transport_cost"])
            row["arrival_transport_cost"] = int(row.get("arrival_transport_cost", 0))
            # `or 0.0` couvre deux cas distincts : colonne absente (CSV
            # antérieur à Phase 4) et colonne présente mais vide.
            row["prix_reservable"] = float(row.get("prix_reservable") or 0.0)
            row["baggage_penalty"] = float(row.get("baggage_penalty") or 0.0)
            row["vendeur"] = row.get("vendeur", "")
            row["booking_options"] = row.get("booking_options", "")
            row["baggage_detail"] = row.get("baggage_detail", "")
            row["segments"] = row.get("segments", "")
            row["segments_facts"] = row.get("segments_facts", "")
            row["segments_retour"] = row.get("segments_retour", "")
            row["enrichment_stage"] = row.get("enrichment_stage", "")
            row["prix_total"] = float(row["prix_total"])
            row["duree_min"] = int(row["duree_min"])
            row["nb_escales"] = int(row["nb_escales"])
            row["is_best"] = row["is_best"] == "True"
            row["self_transfer"] = row["self_transfer"] == "True"
            row["score"] = float(row["score"])
            flights.append(FlightOffer(**row))
    
    return flights