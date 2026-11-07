"""Le fichier livré ne porte que des prix VÉRIFIÉS.

Décision du propriétaire, le 2026-11-07 : « Le prix affiché doit servir de
référence pour le ranking, pour savoir quel prix réservable aller regarder,
mais ne doit pas sortir dans les données — il n'a pas de valeur, car même
s'il est peut-être proche du prix réservable, ce n'est pas le prix
réservable, qui lui est réel. »

Le prix affiché reste donc INTERNE : il classe, il décide quels panneaux
lire, il alimente les caches. Il ne sort plus dans `final_ranking.csv`.

MESURÉ sur le run du 2026-11-07 : 53 offres sur 135 ont un panneau lu. Les
82 autres n'étaient de toute façon pas destinées à être lues — on ne paie
pas une page pour une offre qu'on ne retient pas.
"""

from models import FlightOffer
from main import offres_a_livrer


def _offre(vendeur="", reservable=0.0, billet=700.0, stage="ok"):
    return FlightOffer(
        source="google_flights", depart_date="2027-04-28", depart_jour="Wed",
        retour_date="2027-05-21", retour_jour="Fri", nuits=23,
        from_airport="CDG", to_airport="LIM", prix_billet=billet,
        prix_str=f"€{billet:.0f}", compagnies="Iberia", escale="MAD",
        duree_min=900, duree_fmt="15h", nb_escales=1, prix_reservable=reservable,
        vendeur=vendeur, enrichment_stage=stage, score=1.0,
    )


def test_une_offre_au_panneau_LU_est_livree():
    lue = _offre(vendeur="Expedia", reservable=683.0)
    assert offres_a_livrer([lue]) == [lue]


def test_une_offre_SANS_panneau_n_est_PAS_livree():
    """Son `prix_billet` n'a pas de valeur dans le fichier : il n'a jamais
    été confronté à une page de réservation."""
    assert offres_a_livrer([_offre()]) == []


def test_une_offre_NON_EPINGLABLE_n_est_pas_livree():
    """`apply_panels` lui recopie le prix affiché dans `prix_reservable` —
    la colonne dirait « vérifié » sur un prix qui ne l'est pas. C'est le
    piège exact que cette livraison écarte."""
    faux_verifie = _offre(reservable=700.0, stage="not-pinnable:CDG→LIM")
    assert faux_verifie.prix_reservable == faux_verifie.prix_billet
    assert offres_a_livrer([faux_verifie]) == []


def test_une_lecture_DEGRADEE_est_livree_quand_meme():
    """Le panneau a bien été lu ; une ligne vendeur s'est perdue, et
    l'étiquette le dit. C'est un prix réel, moins complet — pas un prix
    affiché déguisé."""
    degradee = _offre(vendeur="Air France", reservable=988.0,
                      stage="degraded:1/1 billets")
    assert offres_a_livrer([degradee]) == [degradee]


def test_l_ORDRE_du_classement_est_conserve():
    """On filtre, on ne retrie pas : le fichier livré doit rester dans
    l'ordre que le classement a produit."""
    a = _offre(vendeur="A", reservable=600.0)
    b = _offre(vendeur="B", reservable=500.0)
    assert offres_a_livrer([a, _offre(), b]) == [a, b]


# ----------------------------------------------------- LE SITE D'ÉCRITURE
#
# `offres_a_livrer` peut être parfaite et n'être appelée nulle part : la
# mutation qui remet `final` brut dans UN des cinq `save_flights_to_csv` a
# laissé 1293 tests verts. Troisième fois de la journée que le défaut se cache
# au site d'appel — on teste donc l'ÉCRITURE, pas la fonction.

def test_le_fichier_livre_ne_contient_que_les_prix_verifies(tmp_path, monkeypatch):
    import csv as _csv

    import main
    from models import save_flights_to_csv

    lue = _offre(vendeur="Expedia", reservable=683.0)
    muette = _offre()
    cible = tmp_path / "final_ranking.csv"

    monkeypatch.setattr(main, "FINAL_RANKING_CSV", str(cible))
    monkeypatch.setattr(main, "load_flights_from_csv", lambda _p: [])
    monkeypatch.setattr(main, "filter_offers", lambda offres, _r: offres)
    monkeypatch.setattr(main, "aggregate_and_rank",
                        lambda _g, _s, _r: [lue, muette])
    monkeypatch.setattr(main, "print_final_report", lambda *_a, **_k: None)
    monkeypatch.setattr(main, "save_flights_to_csv", save_flights_to_csv)

    main.main_from_csv(object())

    lignes = list(_csv.DictReader(cible.open(encoding="utf-8")))
    assert len(lignes) == 1, [l["vendeur"] for l in lignes]
    assert lignes[0]["vendeur"] == "Expedia"
