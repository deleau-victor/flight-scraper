"""Le modèle de voyage : validation, candidats, contrat. Aucun réseau."""

import re
from dataclasses import replace
from datetime import date, timedelta

import pytest

from search_request import (
    CONTRACT, WEEKDAY_INDEX, LegSpec, SearchRequest, SearchRequestError,
)

ALLER = LegSpec(
    origins=("CDG", "ORY"), destinations=("LIM",),
    weekdays=("wed", "thu"), nights=(21, 22),
)
RETOUR = LegSpec(
    origins=("LIM",), destinations=("CDG", "ORY"), weekdays=("fri", "sat"),
)


def requete_aller_retour(**surcharges) -> SearchRequest:
    """Un aller-retour valide, que chaque test modifie par `replace`."""
    base = SearchRequest(
        departure_from=date(2027, 4, 28), departure_to=date(2027, 5, 21),
        legs=(ALLER, RETOUR), max_duration_hours=30,
        min_price=200, max_price=5000, baggage="checked",
    )
    return replace(base, **surcharges) if surcharges else base


def fautes(**surcharges) -> list[str]:
    """Les fautes levées par une requête, ou [] si elle est valide."""
    try:
        requete_aller_retour(**surcharges)
    except SearchRequestError as e:
        return e.faults
    return []


def test_un_aller_retour_valide_ne_leve_pas():
    assert requete_aller_retour().baggage == "checked"


def test_la_table_des_jours_correspond_a_date_weekday():
    """LE test qui protège du décalage Python/.NET.

    Python compte lundi = 0 (`date.weekday()`), `System.DayOfWeek` en .NET
    compte dimanche = 0. Si le contrat transportait des entiers, les deux
    côtés décaleraient tout d'une case en silence, chacun trouvant ses
    valeurs parfaitement légales. La table est donc vérifiée contre une
    semaine réelle, pas contre elle-même.
    """
    lundi = date(2027, 4, 26)          # un lundi vérifiable
    assert lundi.weekday() == 0
    attendu = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    for decalage, nom in enumerate(attendu):
        jour = lundi + timedelta(days=decalage)
        assert WEEKDAY_INDEX[nom] == jour.weekday(), nom


def test_la_fenetre_a_l_envers_est_nommee():
    f = fautes(departure_to=date(2027, 3, 1))
    assert len(f) == 1
    assert "departure_to" in f[0] and "2027-03-01" in f[0]


def test_un_prix_max_sous_le_min_est_nomme():
    f = fautes(min_price=5000, max_price=150)
    assert len(f) == 1
    assert "max_price" in f[0] and "150" in f[0] and "5000" in f[0]


def test_un_bagage_inconnu_nomme_les_valeurs_admises():
    f = fautes(baggage="soute")
    assert len(f) == 1
    assert "baggage" in f[0] and "cabin" in f[0] and "checked" in f[0]


def test_aucun_troncon_est_une_faute():
    f = fautes(legs=())
    assert len(f) == 1
    assert "legs" in f[0]


def test_toutes_les_fautes_sont_nommees_ensemble():
    """Un service appelant doit apprendre ses erreurs en UN aller-retour.

    Les lever une par une le forcerait à un déploiement par faute.
    """
    f = fautes(departure_to=date(2027, 3, 1), max_price=100, baggage="soute")
    assert len(f) == 3
    assert any("departure_to" in x for x in f)
    assert any("max_price" in x for x in f)
    assert any("baggage" in x for x in f)


def test_le_message_porte_les_trois_fautes():
    with pytest.raises(SearchRequestError) as exc:
        requete_aller_retour(
            departure_to=date(2027, 3, 1), max_price=100, baggage="soute")
    texte = str(exc.value)
    assert "3 paramètres invalides" in texte
    assert texte.count("\n  - ") == 3


def test_un_jour_inconnu_est_nomme_avec_son_troncon():
    mauvais = replace(ALLER, weekdays=("mercredi",))
    f = fautes(legs=(mauvais, RETOUR))
    assert len(f) == 1
    assert "legs[0].weekdays" in f[0] and "mercredi" in f[0]


def test_un_code_iata_minuscule_est_refuse_sans_etre_normalise():
    """Refus explicite, jamais de normalisation silencieuse.

    Normaliser « cdg » en « CDG » masquerait aussi « CGD », qui est une
    faute de frappe et non une casse. Mieux vaut nommer la valeur.
    """
    f = fautes(legs=(replace(ALLER, origins=("cdg",)), RETOUR))
    assert len(f) == 1
    assert "legs[0].origins" in f[0] and "cdg" in f[0]


def test_un_code_iata_entoure_d_espaces_est_refuse():
    f = fautes(legs=(replace(ALLER, origins=(" CDG",)), RETOUR))
    assert len(f) == 1
    assert "legs[0].origins" in f[0]


def test_un_doublon_d_aeroport_est_refuse():
    """Un doublon produit des candidats identiques, donc du réseau payé
    deux fois pour le même vol."""
    f = fautes(legs=(replace(ALLER, origins=("CDG", "CDG")), RETOUR))
    assert len(f) == 1
    assert "legs[0].origins" in f[0] and "CDG" in f[0]


def test_un_doublon_de_sejour_est_refuse():
    f = fautes(legs=(replace(ALLER, nights=(21, 21)), RETOUR))
    assert len(f) == 1
    assert "legs[0].nights" in f[0]


def test_un_troncon_dont_l_origine_est_aussi_destination_est_refuse():
    """`CDG → CDG` est un vol de longueur nulle."""
    f = fautes(legs=(replace(ALLER, destinations=("CDG",)),
                     replace(RETOUR, origins=("CDG",))))
    assert any("legs[0]" in x and "CDG" in x for x in f)


def test_la_continuite_rompue_est_nommee():
    """Les origines du tronçon n doivent être un SOUS-ENSEMBLE des
    destinations du n−1 : on repart d'où l'on est arrivé."""
    f = fautes(legs=(ALLER, replace(RETOUR, origins=("YUL",))))
    assert len(f) == 1
    assert "legs[1].origins" in f[0] and "YUL" in f[0]


def test_des_sejours_sur_le_dernier_troncon_sont_refuses():
    """Le dernier tronçon n'a pas de séjour : on est rentré."""
    f = fautes(legs=(ALLER, replace(RETOUR, nights=(3,))))
    assert len(f) == 1
    assert "legs[1].nights" in f[0]


def test_des_sejours_absents_sur_un_troncon_intermediaire_sont_refuses():
    f = fautes(legs=(replace(ALLER, nights=()), RETOUR))
    assert len(f) == 1
    assert "legs[0].nights" in f[0]


def test_un_sejour_de_zero_nuit_est_accepte():
    """Une escale de même journée est un voyage légitime ; c'est à
    `max_duration_hours` de dire si le vol tient."""
    assert requete_aller_retour(
        legs=(replace(ALLER, nights=(0,)), RETOUR)).legs[0].nights == (0,)


def test_un_sejour_negatif_est_refuse():
    f = fautes(legs=(replace(ALLER, nights=(-1,)), RETOUR))
    assert len(f) == 1
    assert "legs[0].nights" in f[0]


def test_la_requete_est_immuable():
    r = requete_aller_retour()
    with pytest.raises(Exception):
        r.baggage = "cabin"


def test_les_bornes_de_prix_sont_exclues():
    """Fidélité au comportement actuel : `MIN_PRICE < p < MAX_PRICE` est
    écrit à l'identique dans aggregator et les deux scrapers."""
    r = requete_aller_retour(min_price=200, max_price=5000)
    assert r.accepts_price(201) is True
    assert r.accepts_price(4999) is True
    assert r.accepts_price(200) is False
    assert r.accepts_price(5000) is False


def test_la_duree_accepte_la_limite_exacte():
    r = requete_aller_retour(max_duration_hours=30)
    assert r.accepts_duration(30 * 60) is True
    assert r.accepts_duration(30 * 60 + 1) is False


def test_le_contrat_porte_son_numero_de_version():
    assert CONTRACT == "search/v1"


def test_un_aller_retour_est_servi():
    assert requete_aller_retour().unsupported_reason() is None


def test_un_aller_simple_est_refuse_par_une_etiquette():
    """Exprimable par le modèle, pas encore cherchable — sous-projet 2."""
    r = requete_aller_retour(legs=(replace(ALLER, nights=()),))
    assert r.unsupported_reason() == "search:unsupported:one-way"


def test_un_multi_destinations_est_refuse_et_porte_son_arite():
    yul = LegSpec(origins=("CDG",), destinations=("YUL",),
                  weekdays=("wed",), nights=(3,))
    lim = LegSpec(origins=("YUL",), destinations=("LIM",),
                  weekdays=("sat",), nights=(20,))
    rentree = LegSpec(origins=("LIM",), destinations=("CDG",),
                      weekdays=("fri",))
    r = requete_aller_retour(legs=(yul, lim, rentree))
    assert r.unsupported_reason() == "search:unsupported:multi-city:3"


def test_une_machoire_ouverte_est_refusee():
    """Arriver à LIM et repartir de LIM vers ORY quand on est parti de CDG :
    le dernier tronçon ne revient pas à l'origine du premier."""
    r = requete_aller_retour(
        legs=(replace(ALLER, origins=("CDG",)),
              replace(RETOUR, destinations=("ORY",))))
    assert r.unsupported_reason() == "search:unsupported:open-jaw"


def test_l_etiquette_suit_la_convention_des_tags_du_depot():
    """Même forme que les `panel:*` du panneau de réservation, pour qu'un
    tag se lise de la même façon d'un bout à l'autre du projet."""
    r = requete_aller_retour(legs=(replace(ALLER, nights=()),))
    assert re.match(r"^search:unsupported:[a-z-]+(:\d+)?$",
                    r.unsupported_reason())


def test_un_candidat_porte_une_date_et_deux_aeroports_par_troncon():
    r = requete_aller_retour(
        departure_from=date(2027, 4, 28), departure_to=date(2027, 4, 28),
        legs=(LegSpec(origins=("CDG",), destinations=("LIM",),
                      weekdays=("wed",), nights=(21,)),
              LegSpec(origins=("LIM",), destinations=("CDG",),
                      weekdays=("wed",))))
    assert date(2027, 4, 28).weekday() == WEEKDAY_INDEX["wed"]
    (candidat,) = r.candidates()
    assert candidat.legs == (
        (date(2027, 4, 28), "CDG", "LIM"),
        (date(2027, 5, 19), "LIM", "CDG"),
    )


def test_le_jour_du_second_troncon_filtre_le_candidat():
    """2027-04-28 + 21 nuits = 2027-05-19, un mercredi. Si le retour
    n'autorise que le jeudi, le candidat disparaît."""
    r = requete_aller_retour(
        departure_from=date(2027, 4, 28), departure_to=date(2027, 4, 28),
        legs=(LegSpec(origins=("CDG",), destinations=("LIM",),
                      weekdays=("wed",), nights=(21,)),
              LegSpec(origins=("LIM",), destinations=("CDG",),
                      weekdays=("thu",))))
    assert r.candidates() == ()


def test_une_fenetre_sans_jour_autorise_rend_zero_candidat_sans_lever():
    r = requete_aller_retour(
        departure_from=date(2027, 4, 26), departure_to=date(2027, 4, 27),
        legs=(LegSpec(origins=("CDG",), destinations=("LIM",),
                      weekdays=("sat",), nights=(21,)),
              LegSpec(origins=("LIM",), destinations=("CDG",),
                      weekdays=("sat",))))
    assert r.candidates() == ()


def test_les_aeroports_sont_apparies_a_l_identique_d_un_troncon_a_l_autre():
    """V1 : on revient de l'aéroport où l'on est arrivé, et vers celui dont
    on est parti. La mâchoire ouverte est refusée par unsupported_reason."""
    r = requete_aller_retour(
        departure_from=date(2027, 4, 28), departure_to=date(2027, 4, 28),
        legs=(LegSpec(origins=("CDG", "ORY"), destinations=("LIM", "CUZ"),
                      weekdays=("wed",), nights=(21,)),
              LegSpec(origins=("LIM", "CUZ"), destinations=("CDG", "ORY"),
                      weekdays=("wed",))))
    paires = {(c.legs[0][1], c.legs[0][2]) for c in r.candidates()}
    assert paires == {("CDG", "LIM"), ("CDG", "CUZ"),
                      ("ORY", "LIM"), ("ORY", "CUZ")}
    for c in r.candidates():
        assert c.legs[1][1] == c.legs[0][2]   # on repart d'où l'on arrive
        assert c.legs[1][2] == c.legs[0][1]   # on rentre d'où l'on part


def test_un_aller_simple_rend_un_candidat_a_un_troncon():
    """`candidates` sait déjà le faire, même si le pipeline le refuse : ça
    coûte deux lignes et c'est exercé, donc le sous-projet 2 n'aura rien à
    y reprendre."""
    r = requete_aller_retour(
        departure_from=date(2027, 4, 28), departure_to=date(2027, 4, 28),
        legs=(LegSpec(origins=("CDG",), destinations=("LIM",),
                      weekdays=("wed",)),))
    (candidat,) = r.candidates()
    assert candidat.legs == ((date(2027, 4, 28), "CDG", "LIM"),)


def test_trois_troncons_levent_plutot_que_de_rendre_un_resultat_tronque():
    yul = LegSpec(origins=("CDG",), destinations=("YUL",),
                  weekdays=("wed",), nights=(3,))
    lim = LegSpec(origins=("YUL",), destinations=("LIM",),
                  weekdays=("sat",), nights=(20,))
    rentree = LegSpec(origins=("LIM",), destinations=("CDG",),
                      weekdays=("fri",))
    r = requete_aller_retour(legs=(yul, lim, rentree))
    with pytest.raises(NotImplementedError) as exc:
        r.candidates()
    assert "multi-city" in str(exc.value)


def test_accepts_candidate_refuse_un_sejour_hors_liste():
    r = requete_aller_retour()
    from search_request import TripCandidate
    mauvais = TripCandidate(legs=(
        (date(2027, 4, 28), "CDG", "LIM"),
        (date(2027, 5, 1), "LIM", "CDG"),      # 3 nuits, hors (21, 22)
    ))
    assert r.accepts_candidate(mauvais) is False


def test_accepts_candidate_refuse_une_date_hors_fenetre():
    r = requete_aller_retour()
    from search_request import TripCandidate
    mauvais = TripCandidate(legs=(
        (date(2027, 1, 6), "CDG", "LIM"),      # avant departure_from
        (date(2027, 1, 27), "LIM", "CDG"),
    ))
    assert r.accepts_candidate(mauvais) is False


def test_accepts_candidate_accepte_ce_que_candidates_produit():
    """Le seul invariant qui compte entre les deux : tout ce qui est généré
    doit être accepté. Sans lui, un filtre pourrait jeter la production du
    générateur sans que rien ne le signale."""
    r = requete_aller_retour()
    produits = r.candidates()
    assert produits
    assert all(r.accepts_candidate(c) for c in produits)


def test_une_fenetre_entierement_passee_est_detectable():
    """Google ne rend rien pour des dates passées : le run serait perdu en
    silence. L'appelant doit pouvoir le dire avant de commencer."""
    r = requete_aller_retour(
        departure_from=date(2020, 1, 1), departure_to=date(2020, 2, 1))
    assert r.window_is_past(today=date(2027, 1, 1)) is True
    assert requete_aller_retour().window_is_past(
        today=date(2027, 1, 1)) is False


CONTRAT_VALIDE = {
    "contract": "search/v1",
    "departure_from": "2027-04-28",
    "departure_to": "2027-05-21",
    "legs": [
        {"origins": ["CDG", "ORY"], "destinations": ["LIM"],
         "weekdays": ["wed", "thu"], "nights": [21, 22]},
        {"origins": ["LIM"], "destinations": ["CDG", "ORY"],
         "weekdays": ["fri", "sat"]},
    ],
    "max_duration_hours": 30,
    "min_price": 200,
    "max_price": 5000,
    "baggage": "checked",
}


def test_un_contrat_valide_construit_la_requete():
    r = SearchRequest.from_dict(CONTRAT_VALIDE)
    assert r.departure_from == date(2027, 4, 28)
    assert r.legs[0].nights == (21, 22)
    assert r.legs[1].nights == ()
    assert isinstance(r.legs, tuple) and isinstance(r.legs[0].origins, tuple)


def test_le_round_trip_est_fidele():
    """Le seul test qui attrape une divergence entre lecture et écriture du
    contrat — et le sous-projet 4 écrira la recherche en base avec to_dict."""
    assert SearchRequest.from_dict(CONTRAT_VALIDE).to_dict() == CONTRAT_VALIDE


def test_une_version_de_contrat_inconnue_est_refusee():
    raw = {**CONTRAT_VALIDE, "contract": "search/v2"}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    assert "search/v2" in str(exc.value) and "search/v1" in str(exc.value)


def test_un_contrat_sans_version_est_refuse():
    raw = {k: v for k, v in CONTRAT_VALIDE.items() if k != "contract"}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    assert "contract" in str(exc.value)


def test_une_cle_racine_inconnue_est_refusee():
    """Sur un contrat entre deux dépôts, une clé que le lecteur ignore est
    presque toujours une clé que l'écrivain croyait prise en compte."""
    raw = {**CONTRAT_VALIDE, "currency": "EUR"}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    assert "currency" in str(exc.value)


def test_une_cle_de_troncon_inconnue_est_refusee():
    raw = {**CONTRAT_VALIDE,
           "legs": [{**CONTRAT_VALIDE["legs"][0], "cabin": "economy"},
                    CONTRAT_VALIDE["legs"][1]]}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    assert "cabin" in str(exc.value) and "legs[0]" in str(exc.value)


def test_une_cle_racine_manquante_est_nommee():
    raw = {k: v for k, v in CONTRAT_VALIDE.items() if k != "min_price"}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    assert "min_price" in str(exc.value)


def test_toutes_les_cles_manquantes_sont_nommees_ensemble():
    raw = {"contract": "search/v1"}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    texte = str(exc.value)
    for cle in ("departure_from", "departure_to", "legs", "max_duration_hours",
                "min_price", "max_price", "baggage"):
        assert cle in texte, cle


def test_une_date_mal_formee_est_nommee():
    raw = {**CONTRAT_VALIDE, "departure_from": "28/04/2027"}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    assert "departure_from" in str(exc.value) and "28/04/2027" in str(exc.value)


def test_un_fichier_absent_leve_une_erreur_de_requete():
    """Une seule famille d'erreurs pour l'appelant : pas d'OSError qui
    remonte."""
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_json_file("/n/existe/pas.json")
    assert "pas.json" in str(exc.value)


def test_un_json_mal_forme_leve_une_erreur_de_requete(tmp_path):
    f = tmp_path / "casse.json"
    f.write_text("{ ceci n'est pas du json", encoding="utf-8")
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_json_file(f)
    assert str(f) in str(exc.value)


def test_le_fichier_d_exemple_du_depot_est_valide():
    """L'exemple livré doit rester valide : c'est la première chose qu'un
    nouvel utilisateur copie."""
    r = SearchRequest.from_json_file("data/exemples/aller-retour.json")
    assert r.unsupported_reason() is None


def test_accepts_candidate_refuse_des_aeroports_inverses():
    """Un candidat dont l'origine et la destination sont échangées n'est pas
    un candidat que cette requête aurait pu produire.

    Trouvé par mutation : sans ce test, inverser les aéroports en
    construisant un candidat passait inaperçu, parce que le prédicat ne
    regardait que les dates.
    """
    from search_request import TripCandidate

    r = requete_aller_retour()
    # Jeudi 29 avril + 22 nuits = vendredi 21 mai : le seul appariement
    # jour/séjour que la fixture autorise des deux côtés.
    bon = TripCandidate(legs=(
        (date(2027, 4, 29), "CDG", "LIM"),
        (date(2027, 5, 21), "LIM", "CDG"),
    ))
    inverse = TripCandidate(legs=(
        (date(2027, 4, 29), "LIM", "CDG"),
        (date(2027, 5, 21), "CDG", "LIM"),
    ))
    assert r.accepts_candidate(bon) is True
    assert r.accepts_candidate(inverse) is False


def test_accepts_candidate_refuse_un_aeroport_hors_de_la_requete():
    from search_request import TripCandidate

    r = requete_aller_retour()
    hors = TripCandidate(legs=(
        (date(2027, 4, 29), "BVA", "LIM"),      # BVA n'est pas dans origins
        (date(2027, 5, 21), "LIM", "CDG"),
    ))
    assert r.accepts_candidate(hors) is False


# ─── Les fautes de TYPE sont des fautes de domaine, pas des plantages ───

def test_un_entier_entre_guillemets_est_une_faute_nommee():
    """L'erreur la plus banale d'un JSON écrit à la main ou produit par un
    générateur faiblement typé.

    Trouvée par la revue de branche : `from_dict` accumulait les fautes de
    FORME mais passait les valeurs sans contrôler leur TYPE, donc un
    `"min_price": "200"` levait un `TypeError` nu et sortait en code 1. Or le
    worker du sous-projet 4 se sert de la distinction 2/3 pour décider de ne
    JAMAIS réessayer : un code 1 est réessayable, donc il réessaierait
    indéfiniment un contrat qui ne pourra jamais aboutir.
    """
    for cle in ("min_price", "max_price", "max_duration_hours"):
        raw = {**CONTRAT_VALIDE, cle: str(CONTRAT_VALIDE[cle])}
        with pytest.raises(SearchRequestError) as exc:
            SearchRequest.from_dict(raw)
        assert cle in str(exc.value), cle
        assert "entier" in str(exc.value), cle


def test_un_sejour_scalaire_au_lieu_d_une_liste_est_nomme():
    legs = [{**CONTRAT_VALIDE["legs"][0], "nights": 21},
            CONTRAT_VALIDE["legs"][1]]
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict({**CONTRAT_VALIDE, "legs": legs})
    assert "legs[0].nights" in str(exc.value)
    assert "liste" in str(exc.value)


def test_un_sejour_non_entier_est_nomme():
    """`21.5` était accepté, puis `candidates()` tronquait à 21 jours et
    `accepts_candidate` rejetait tout : 105 candidats produits, 0 accepté.
    L'invariant entre les deux était rompu, et le run rendait zéro offre sans
    dire pourquoi. Trouvé par la revue."""
    legs = [{**CONTRAT_VALIDE["legs"][0], "nights": [21.5]},
            CONTRAT_VALIDE["legs"][1]]
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict({**CONTRAT_VALIDE, "legs": legs})
    assert "legs[0].nights" in str(exc.value) and "entier" in str(exc.value)


def test_une_liste_d_aeroports_scalaire_est_nommee():
    legs = [{**CONTRAT_VALIDE["legs"][0], "origins": 5},
            CONTRAT_VALIDE["legs"][1]]
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict({**CONTRAT_VALIDE, "legs": legs})
    assert "legs[0].origins" in str(exc.value) and "liste" in str(exc.value)


def test_les_fautes_de_type_s_accumulent_comme_les_autres():
    """Une faute de type ne doit pas tuer le rapport : l'appelant doit
    apprendre les trois d'un coup."""
    raw = {**CONTRAT_VALIDE, "min_price": "200", "max_price": "5000",
           "max_duration_hours": "30"}
    with pytest.raises(SearchRequestError) as exc:
        SearchRequest.from_dict(raw)
    assert len(exc.value.faults) == 3


def test_un_code_iata_suivi_d_un_saut_de_ligne_est_refuse():
    """`re.match` avec `$` accepte un saut de ligne final, donc `"CDG\\n"`
    passait — dans un validateur dont la raison d'être affichée est
    « aucune normalisation, parce qu'elle masquerait une faute de frappe ».
    Trouvé par la revue."""
    f = fautes(legs=(replace(ALLER, origins=("CDG\n",)), RETOUR))
    assert len(f) == 1
    assert "legs[0].origins" in f[0]
