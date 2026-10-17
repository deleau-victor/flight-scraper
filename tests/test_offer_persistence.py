"""Les 6 champs du panneau survivent à un aller-retour CSV."""
from models import FlightOffer, load_flights_from_csv, save_flights_to_csv


def _offer(**overrides):
    base = dict(
        source="google_flights", depart_date="2027-04-28", depart_jour="Wed",
        retour_date="2027-05-21", retour_jour="Fri", nuits=23,
        from_airport="MAD", to_airport="LIM",
        prix_billet=676.0, prix_str="€676", compagnies="Plus Ultra",
        escale="Nonstop", duree_min=730, duree_fmt="12h10", nb_escales=0,
    )
    base.update(overrides)
    return FlightOffer(**base)


def test_panel_fields_survive_a_csv_round_trip(tmp_path):
    path = tmp_path / "offers.csv"
    offer = _offer(
        prix_reservable=571.0,
        vendeur="lastminute.com",
        booking_options="*Plus Ultra:676;lastminute.com:571",
        baggage_penalty=70.0,
        baggage_detail="MAD→LIM:cabine=1,soute=0",
    )
    save_flights_to_csv([offer], str(path))
    (reloaded,) = load_flights_from_csv(str(path))

    assert reloaded.prix_reservable == 571.0
    assert reloaded.vendeur == "lastminute.com"
    assert reloaded.booking_options == "*Plus Ultra:676;lastminute.com:571"
    assert reloaded.baggage_penalty == 70.0
    assert reloaded.baggage_detail == "MAD→LIM:cabine=1,soute=0"


def test_panel_fields_are_floats_not_strings_after_reload(tmp_path):
    """Sans conversion, prix_reservable reviendrait en str et toute comparaison
    de prix lèverait TypeError au classement."""
    path = tmp_path / "offers.csv"
    save_flights_to_csv([_offer(prix_reservable=571.0, baggage_penalty=70.0)], str(path))
    (reloaded,) = load_flights_from_csv(str(path))
    assert isinstance(reloaded.prix_reservable, float)
    assert isinstance(reloaded.baggage_penalty, float)


def test_a_csv_written_before_these_columns_still_loads(tmp_path):
    """Rétrocompatibilité : les CSV antérieurs doivent rester lisibles, comme
    pour `arrival_transport_cost` à son introduction."""
    path = tmp_path / "legacy.csv"
    path.write_text(
        "source,depart_date,depart_jour,retour_date,retour_jour,nuits,"
        "from_airport,to_airport,prix_billet,transport_cost,"
        "arrival_transport_cost,prix_total,prix_str,compagnies,escale,"
        "duree_min,duree_fmt,nb_escales,depart_h,arrivee_h,j_plus,is_best,"
        "self_transfer,booking_url,tendance,legs_detail,score\n"
        "google_flights,2027-04-28,Wed,2027-05-21,Fri,23,MAD,LIM,676.0,0,0,"
        "676.0,€676,Plus Ultra,Nonstop,730,12h10,0,,,,False,False,,,,676.0\n",
        encoding="utf-8",
    )
    (reloaded,) = load_flights_from_csv(str(path))
    assert reloaded.prix_reservable == 0.0
    assert reloaded.vendeur == ""
    assert reloaded.baggage_penalty == 0.0


def test_un_csv_portant_les_colonnes_supprimees_se_charge_encore(tmp_path):
    """Tous les CSV de `data/` portent transport_cost, arrival_transport_cost
    et prix_total, et `--from-csv` est un vrai flux de travail.

    `load_flights_from_csv` fait `FlightOffer(**row)`, donc il passe TOUTES
    les colonnes en arguments nommés : sans filtrage, une colonne supprimée
    lève `TypeError: unexpected keyword argument`. Les colonnes inconnues
    sont ignorées EN SILENCE, contrairement au contrat JSON où elles sont
    une erreur — un CSV est une archive d'un format passé, dont les colonnes
    périmées sont attendues ; un contrat est une requête présente, dont une
    clé inconnue signale un malentendu.
    """
    import csv

    from models import load_flights_from_csv

    f = tmp_path / "ancien.csv"
    with open(f, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[
            "source", "depart_date", "depart_jour", "retour_date",
            "retour_jour", "nuits", "from_airport", "to_airport",
            "prix_billet", "transport_cost", "arrival_transport_cost",
            "prix_total", "prix_str", "compagnies", "escale", "duree_min",
            "duree_fmt", "nb_escales", "is_best", "self_transfer", "score",
        ])
        w.writeheader()
        w.writerow({
            "source": "google", "depart_date": "2027-04-28",
            "depart_jour": "mer", "retour_date": "2027-05-19",
            "retour_jour": "mer", "nuits": "21", "from_airport": "CDG",
            "to_airport": "LIM", "prix_billet": "676.0",
            "transport_cost": "155", "arrival_transport_cost": "0",
            "prix_total": "831.0", "prix_str": "€676",
            "compagnies": "Plus Ultra", "escale": "Nonstop",
            "duree_min": "900", "duree_fmt": "15 hr", "nb_escales": "0",
            "is_best": "False", "self_transfer": "False", "score": "676.0",
        })
    (offre,) = load_flights_from_csv(str(f))
    assert offre.prix_billet == 676.0
    assert not hasattr(offre, "transport_cost")
    assert not hasattr(offre, "prix_total")
