"""Modèle de données unifié pour tous les scrapers"""

from dataclasses import dataclass, asdict, fields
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
    # L'AMORCE : le premier segment d'une chaîne que `is_pinnable` a refusée.
    # Portée à côté et non dans `segments`, parce que `segments` non vide est
    # l'invariant « épinglable » dont dépendent `tickets_for_offer` et
    # `offer_booking_urls` — y mettre une chaîne tronquée les ferait tarifer
    # un AUTRE vol. Lue par le seul filet de résolution, qui a besoin de
    # quelque chose à apparier. Vide quand la chaîne couvrait le tronçon (rien
    # à récupérer) comme quand il n'y avait aucun segment du tout.
    segments_amorce: str = ""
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
    #: Liens de réservation vendeur, sérialisés par `ota_links.format_liens`.
    #: Vide quand la capture n'a pas eu lieu ou a échoué : un lien est
    #: ADDITIF, son absence ne retire jamais l'offre du classement.
    liens_ota: str = ""
    #: Un lien de réservation PAR BILLET, préfixé par la route du billet et
    #: joint par « | » — même format que `baggage_detail`, et pour la même
    #: raison : sur une offre self-transfer à trois billets, un lien sans sa
    #: route ne dit pas ce qu'il réserve. `booking_url` ci-dessus n'en porte
    #: que le PREMIER ; jusqu'au 2026-11-06 c'était le seul conservé, et une
    #: offre à trois achats n'était donc ni réservable ni vérifiable.
    liens_reservation: str = ""
    #: La SORTE du prix de `prix_billet` : « ota » (prix d'agence) ou
    #: « compagnie » (session morte, ou jeton absent) — cf. `scrapers/prix.py`.
    #: Vide quand elle est inconnue : une offre relue d'un CSV antérieur, par
    #: exemple. Vide ne veut JAMAIS dire « ota ».
    origine_prix: str = ""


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

    # Les colonnes inconnues sont IGNORÉES, contrairement au contrat JSON où
    # elles sont une erreur. Un CSV est une archive d'un format passé, dont
    # les colonnes périmées sont attendues ; un contrat est une requête
    # présente, dont une clé inconnue signale un malentendu. Sans ce filtre,
    # `FlightOffer(**row)` lève sur tout CSV écrit avant une suppression de
    # champ — et tous ceux de `data/` portent les trois champs retirés.
    connus = {f.name for f in fields(FlightOffer)}

    flights = []
    with open(filepath, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for brut in reader:
            row = {k: v for k, v in brut.items() if k in connus}
            row["nuits"] = int(row["nuits"])
            row["prix_billet"] = float(row["prix_billet"])
            row["prix_reservable"] = float(row.get("prix_reservable") or 0.0)
            row["baggage_penalty"] = float(row.get("baggage_penalty") or 0.0)
            row["duree_min"] = int(row["duree_min"])
            row["nb_escales"] = int(row["nb_escales"])
            row["is_best"] = row["is_best"] == "True"
            row["self_transfer"] = row["self_transfer"] == "True"
            row["score"] = float(row["score"])
            flights.append(FlightOffer(**row))

    return flights
