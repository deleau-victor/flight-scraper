"""La fraîcheur du profil ne doit plus être silencieuse.

Le registre du 2026-10-10 la nomme « le risque résiduel, et il est
silencieux ». Le 2026-10-17 il a coûté un run entier : 161 panneaux
appauvris sur 161 lectures, 100 % des offres étiquetées `degraded:`, et
quatre diagnostics successifs avant d'en trouver la cause.
"""

from check_profil import Verdict, juger


def test_une_redirection_vers_accounts_dit_expiree():
    """La vérification prescrite par le registre : si l'URL finale porte
    `accounts.google.com`, la session est morte."""
    v = juger("https://accounts.google.com/v3/signin/accountchooser",
              webdriver=False)
    assert v.session_vivante is False
    assert "EXPIRÉE" in v.resume


def test_rester_sur_myaccount_dit_valide():
    v = juger("https://myaccount.google.com/", webdriver=False)
    assert v.session_vivante is True


def test_le_drapeau_d_automatisation_est_jugé_aussi():
    """Les 13 vendeurs exigent une INTERACTION : loggé ET non-automatisé.
    Un verdict qui ne regarderait que la session laisserait passer l'autre
    moitié — et c'est exactement l'erreur qui a coûté une journée le
    2026-10-10."""
    v = juger("https://myaccount.google.com/", webdriver=True)
    assert v.session_vivante is True
    assert v.furtif_actif is False
    assert not v.pret, "loggé mais automatisé : Google sert 4 vendeurs"


def test_les_deux_facteurs_reunis_donnent_pret():
    v = juger("https://myaccount.google.com/", webdriver=False)
    assert v.pret


def test_le_resume_nomme_le_remede_quand_la_session_est_morte():
    """Un diagnostic sans remède fait rouvrir la même enquête."""
    v = juger("https://accounts.google.com/signin", webdriver=False)
    assert "ff-profil" in v.resume or "profil" in v.resume.lower()


def test_une_url_inattendue_ne_conclut_pas_a_la_validite():
    """Prudence : seule `myaccount.google.com` atteste la session. Une
    redirection ailleurs — captcha, interstitiel, panne — ne doit pas se
    lire comme un succès."""
    v = juger("https://www.google.com/sorry/index", webdriver=False)
    assert v.session_vivante is False


# ════════ le compte de vendeurs entre dans le verdict ════════
#
# Le 2026-10-18 au soir, le propriétaire était CONNECTÉ dans son propre
# navigateur, non automatisé, et ne voyait plus que 2-4 vendeurs au lieu
# de 13. La règle du 2026-10-10 — « loggé × non-automatisé = 13 » — ne
# tenait plus. Session valide et panneau pauvre peuvent donc coexister :
# un contrôle qui ne regarderait que la session dirait « tout va bien ».


def test_une_session_valide_avec_un_panneau_pauvre_n_est_PAS_prete():
    v = juger("https://myaccount.google.com/", webdriver=False, vendeurs=3)
    assert v.session_vivante is True
    assert v.furtif_actif is True
    assert not v.pret, "3 vendeurs : le panneau est pauvre malgré la session"
    assert "3" in v.resume


def test_un_panneau_riche_avec_les_deux_facteurs_est_pret():
    v = juger("https://myaccount.google.com/", webdriver=False, vendeurs=11)
    assert v.pret
    assert "11" in v.resume


def test_sans_mesure_de_panneau_le_verdict_reste_celui_des_deux_facteurs():
    """Le mode rapide ne charge aucun panneau : il ne doit rien inventer
    sur un compte qu'il n'a pas mesuré."""
    v = juger("https://myaccount.google.com/", webdriver=False)
    assert v.pret
    assert v.vendeurs is None, "aucun panneau chargé, aucun compte mesuré"
    assert "attendus" in v.resume, (
        "le mode rapide annonce une ATTENTE, pas une mesure")


def test_le_resume_nomme_le_bridage_comme_cause_possible():
    """Un diagnostic sans cause plausible renvoie le propriétaire à
    l'enquête qu'on vient de faire."""
    v = juger("https://myaccount.google.com/", webdriver=False, vendeurs=2)
    assert "volume" in v.resume.lower() or "bridage" in v.resume.lower()


# ════════ l'itinéraire de contrôle vient du dernier classement ════════

def _offre_avec(segments, retour=""):
    """Une offre telle que `load_flights_from_csv` la construit."""
    from models import FlightOffer

    return FlightOffer(
        source="google_flights", depart_date="2027-04-27", depart_jour="Tue",
        retour_date="2027-05-24", retour_jour="Mon", nuits=25,
        from_airport="CDG", to_airport="LIM", prix_billet=700.0,
        prix_str="€700", compagnies="Iberia", escale="MAD", duree_min=1365,
        duree_fmt="22h45", nb_escales=1, segments=segments,
        segments_retour=retour,
    )


def test_l_itineraire_de_controle_vient_du_dernier_classement():
    """Un itinéraire codé en dur se périmerait : les dates passent, les
    vols disparaissent, et le contrôle finirait par mesurer sa propre
    obsolescence au lieu du compte de vendeurs."""
    from check_profil import legs_de_controle

    legs = legs_de_controle([
        _offre_avec("CDG-MAD-IB-590-20270427+MAD-LIM-AV-47-20270428",
                    "LIM-MAD-AV-48-20270524+MAD-CDG-IB-591-20270525"),
    ])
    assert legs is not None
    assert legs[0].from_iata == "CDG"
    assert len(legs[0].segments) == 2


def test_une_offre_sans_segments_est_passee(_=None):
    """Plutôt rien qu'un itinéraire inventé : le contrôle doit dire
    qu'il ne peut pas mesurer. Et il prend la PREMIÈRE épinglable, pas
    forcément la première tout court."""
    from check_profil import legs_de_controle

    assert legs_de_controle([_offre_avec("")]) is None
    assert legs_de_controle([]) is None

    legs = legs_de_controle([
        _offre_avec(""),
        _offre_avec("CDG-MAD-IB-590-20270427+MAD-LIM-AV-47-20270428",
                    "LIM-MAD-AV-48-20270524+MAD-CDG-IB-591-20270525"),
    ])
    assert legs is not None, "la seconde offre est épinglable"
