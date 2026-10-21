"""Aggrège les résultats des scrapers et fait le ranking final"""

from collections import defaultdict
from datetime import date

from rich.rule import Rule

from models import FlightOffer
from search_request import TripCandidate
from display import get_console


def filter_offers(flights: list[FlightOffer], request) -> list[FlightOffer]:
    """Filtre des FlightOffer (typiquement rechargés d'un CSV) selon la REQUÊTE.

    Renommée depuis `filter_flights_by_config` : elle ne filtre plus « selon
    config », et garder l'ancien nom aurait fait mentir chaque site d'appel.

    Nécessaire après `load_flights_from_csv`, car le CSV peut porter des
    données historiques produites avec une autre fenêtre ou d'autres
    aéroports. Le pipeline live génère déjà de la donnée filtrée à la source
    (via `request.candidates()` ou `filter_and_select_top_n`), donc le filtre
    n'a pas à y être appelé.

    Les critères sont ceux de l'objet, et c'était le quatrième et dernier
    endroit à les recopier.
    """
    out = []
    for f in flights:
        try:
            da = date.fromisoformat(f.depart_date)
            dr = date.fromisoformat(f.retour_date)
        except (ValueError, TypeError):
            continue
        if not request.accepts_price(f.prix_billet):
            continue
        if not request.accepts_candidate(TripCandidate(legs=(
                (da, f.from_airport, f.to_airport),
                (dr, f.to_airport, f.from_airport),
        ))):
            continue
        out.append(f)
    return out


def deduplicate(flights: list[FlightOffer]) -> list[FlightOffer]:
    grouped = defaultdict(list)

    for f in flights:
        first_airline = f.compagnies.split(",")[0].split("+")[0].strip().lower()
        price_bucket = round(f.prix_billet / 20) * 20
        key = (
            f.depart_date, f.retour_date,
            f.from_airport, f.to_airport,
            first_airline, price_bucket,
            # Un billet vendu d'un bloc et son sosie « billets séparés » ne
            # sont PAS le même achat : sans cette composante, l'un était
            # jeté au profit de l'autre et l'utilisateur croyait acheter un
            # seul billet (sans protection de correspondance, ni bagage
            # enregistré de bout en bout).
            bool(f.self_transfer),
        )
        grouped[key].append(f)

    deduplicated = []
    for key, group in grouped.items():
        if len(group) == 1:
            deduplicated.append(group[0])
        else:
            google_versions = [f for f in group if f.source == "google_flights"]
            if google_versions:
                deduplicated.append(min(google_versions, key=lambda x: x.score))
            else:
                deduplicated.append(min(group, key=lambda x: x.score))

    return deduplicated


def aggregate_and_rank(
    google_flights: list[FlightOffer],
    self_transfer_flights: list[FlightOffer],
    request,
) -> list[FlightOffer]:
    console = get_console()
    console.print()
    console.print(Rule("🔀 AGGREGATION & RANKING", style="bold cyan"))

    console.print(f"📥 Google Flights         : [cyan]{len(google_flights)}[/cyan] offres")
    console.print(f"📥 Self-transfer construit : [magenta]{len(self_transfer_flights)}[/magenta] offres")

    all_flights = google_flights + self_transfer_flights
    console.print(f"📊 Total avant dédup : [cyan]{len(all_flights)}[/cyan]")

    deduplicated = deduplicate(all_flights)
    n_dups = len(all_flights) - len(deduplicated)
    console.print(
        f"✨ Total après dédup : [green bold]{len(deduplicated)}[/green bold]"
        f" ([dim]{n_dups} doublons[/dim])"
    )

    deduplicated.sort(key=lambda f: f.score)

    return deduplicated
