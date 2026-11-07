"""Distinguer « aucun vol » de « on n'a pas pu mesurer ».

MESURÉ au run du 2026-11-07. BVA→LIM expire au bout de 12 s parce que le
sélecteur de résultats n'arrive jamais — et pour cause : Google répond une
page COMPLÈTE qui dit « No options matching your search ». Vérifié à l'œil
par le propriétaire, capture d'écran à l'appui.

Le timeout est donc classé « on n'a pas pu tester », donc rien n'est
mémorisé, donc la route est resondée à chaque run. BVA→LIM était pourtant
connue MORTE depuis le 2026-10-17 (0 date valide sur 12) : la connaissance a
été perdue quand son entrée a expiré. Coût : ~13 chargements par run,
indéfiniment.

Le message lui-même n'est PAS dans le HTML qu'on capture — il est rendu plus
tard par JS. Le signal est donc structurel : l'application a rendu (la grille
de dates est là) ET il n'y a aucun résultat.
"""

from pathlib import Path

from fast_flights_patch import page_sans_vols

FIXTURES = Path(__file__).parent / "fixtures"


def _lire(nom: str) -> str:
    return (FIXTURES / nom).read_text(encoding="utf-8")


def test_une_page_rendue_SANS_resultat_est_une_absence_de_vol():
    """BVA→LIM 2027-04-28, capturée le 2026-11-07 : 365 éléments de grille de
    dates, 55 boutons, 8 champs — et zéro ligne de vol."""
    assert page_sans_vols(_lire("recherche_sans_vol.html")) is True


def test_une_page_AVEC_des_vols_n_est_pas_une_absence():
    for nom in ("recherche_regime_riche.html", "recherche_regime_pauvre.html",
                "recherche_chaines_completes.html", "google_flights_chains.html"):
        assert page_sans_vols(_lire(nom)) is False, nom


def test_une_reponse_TRONQUEE_ne_prouve_PAS_une_absence():
    """La propriété de sûreté, et la seule qui compte vraiment.

    Un faux négatif coûte ce qu'on paie déjà aujourd'hui — une route
    resondée. Un faux POSITIF écrirait « route morte » dans un cache à TTL
    de 7 jours sur une simple panne de réseau, et se lirait une semaine
    comme seize routes mortes. La fonction exige donc une PREUVE que
    l'application a rendu, jamais une absence de preuve du contraire.
    """
    assert page_sans_vols("") is False
    assert page_sans_vols("<html><body></body></html>") is False
    assert page_sans_vols("<html><body><div>Error 500</div></body></html>") is False


def test_le_marqueur_de_rendu_est_cherche_comme_ELEMENT_et_non_comme_TEXTE():
    """Le piège que ce dépôt a déjà payé : sur la page vide, `li.pIav2d`
    apparaît NEUF fois dans le HTML — en JavaScript — pour ZÉRO élément.
    Compter la chaîne aurait conclu « il y a des vols ».
    """
    html = _lire("recherche_sans_vol.html")
    from selectolax.lexbor import LexborHTMLParser

    assert len(LexborHTMLParser(html).css("li.pIav2d")) == 0
    assert page_sans_vols(html) is True
