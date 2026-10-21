"""Le filtrage des offres rechargées : critères portés par la requête."""

from datetime import date

from models import FlightOffer
from tests.test_search_request import requete_aller_retour


def test_filter_offers_remplace_filter_flights_by_config():
    """Renommée parce qu'elle ne filtre plus « selon config »."""
    import aggregator

    assert hasattr(aggregator, "filter_offers")
    assert not hasattr(aggregator, "filter_flights_by_config")


def test_filter_offers_applique_les_predicats_de_la_requete():
    """Jeudi 29 avril + 22 nuits = vendredi 21 mai : le seul appariement
    jour/séjour que la fixture autorise des deux côtés. Avec un retour un
    mercredi, les deux offres seraient écartées pour la mauvaise raison et
    le test ne prouverait rien sur le prix."""
    from models import FlightOffer
    from aggregator import filter_offers
    from tests.test_search_request import requete_aller_retour

    requete = requete_aller_retour(min_price=200, max_price=800)
    offres = [
        FlightOffer(source="google", depart_date="2027-04-29",
                    depart_jour="jeu", retour_date="2027-05-21",
                    retour_jour="ven", nuits=22, from_airport="CDG",
                    to_airport="LIM", prix_billet=676.0, prix_str="€676",
                    compagnies="Plus Ultra", escale="Nonstop",
                    duree_min=900, duree_fmt="15 hr", nb_escales=0),
        FlightOffer(source="google", depart_date="2027-04-29",
                    depart_jour="jeu", retour_date="2027-05-21",
                    retour_jour="ven", nuits=22, from_airport="CDG",
                    to_airport="LIM", prix_billet=900.0, prix_str="€900",
                    compagnies="Plus Ultra", escale="Nonstop",
                    duree_min=900, duree_fmt="15 hr", nb_escales=0),
    ]
    assert [o.prix_billet for o in filter_offers(offres, requete)] == [676.0]


def test_filter_offers_ecarte_une_offre_au_bon_prix_mais_hors_criteres():
    """C'est la raison d'être de cette fonction : écarter des offres rechargées
    d'un CSV produit avec une autre fenêtre ou d'autres aéroports.

    Trouvé par mutation : le test précédent ne faisait varier que le PRIX, donc
    désactiver le filtre de candidat n'y changeait rien. Ici l'offre est dans
    la fourchette de prix et part un LUNDI, que la requête n'autorise pas.
    """
    from aggregator import filter_offers

    requete = requete_aller_retour(min_price=200, max_price=800)
    lundi = FlightOffer(
        source="google", depart_date="2027-04-26", depart_jour="lun",
        retour_date="2027-05-18", retour_jour="mar", nuits=22,
        from_airport="CDG", to_airport="LIM", prix_billet=676.0,
        prix_str="€676", compagnies="Plus Ultra", escale="Nonstop",
        duree_min=900, duree_fmt="15 hr", nb_escales=0)
    assert filter_offers([lundi], requete) == []


def test_filter_offers_ecarte_une_offre_dont_l_aeroport_n_est_plus_demande():
    """Même raison : un CSV peut porter un BVA que la requête courante ne
    demande plus."""
    from aggregator import filter_offers

    requete = requete_aller_retour(min_price=200, max_price=800)
    bva = FlightOffer(
        source="google", depart_date="2027-04-29", depart_jour="jeu",
        retour_date="2027-05-21", retour_jour="ven", nuits=22,
        from_airport="BVA", to_airport="LIM", prix_billet=676.0,
        prix_str="€676", compagnies="Plus Ultra", escale="Nonstop",
        duree_min=900, duree_fmt="15 hr", nb_escales=0)
    assert filter_offers([bva], requete) == []


# ---------- la déduplication ne confond pas deux sortes d'achat ----------

def _sosie(**kw):
    from models import FlightOffer

    base = dict(
        source="google_flights", depart_date="2027-04-28", depart_jour="Wed",
        retour_date="2027-05-21", retour_jour="Fri", nuits=23,
        from_airport="CDG", to_airport="LIM", prix_billet=800.0,
        prix_str="800 €", compagnies="Iberia", escale="1 stop",
        duree_min=900, duree_fmt="15h00", nb_escales=1, score=800.0,
    )
    base.update(kw)
    return FlightOffer(**base)


def test_un_billet_separe_n_est_pas_jete_au_profit_de_son_sosie_d_un_bloc():
    """Deux éléments en collision sur tout le reste (dates, aéroports, première
    compagnie, tranche de prix) : seul `self_transfer` les distingue."""
    from aggregator import deduplicate

    d_un_bloc = _sosie(source="google_flights", score=800.0)
    separe = _sosie(source="self_transfer", self_transfer=True, score=790.0)
    restants = deduplicate([d_un_bloc, separe])
    assert len(restants) == 2
    assert {bool(o.self_transfer) for o in restants} == {False, True}


def test_deux_offres_de_meme_sorte_en_collision_se_dedupliquent_toujours():
    """Témoin : la clé n'est pas devenue trop fine."""
    from aggregator import deduplicate

    a = _sosie(score=800.0)
    b = _sosie(score=795.0)
    assert deduplicate([a, b]) == [b]
