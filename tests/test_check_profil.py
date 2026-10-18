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
