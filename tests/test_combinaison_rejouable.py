"""Une combinaison qui échoue doit pouvoir être rejouée.

Le run du 2026-10-18 a perdu deux offres sur deux expirations :

    ❌ CDG→LIM 2027-05-01: TimeoutError: Locator.wait_for: Timeout 12000ms

La date RETOUR n'y figure pas. Impossible, donc, de rejouer la
combinaison pour savoir si elle rend des résultats — et c'est
précisément ce qu'il faudrait savoir, parce que la phase 2 refuse de
rejouer les timeouts sur l'hypothèse qu'ils signifient « aucun résultat
pour cette combinaison » (`fast_flights_scraper.py:198`). Un diagnostic
qu'on ne peut pas reproduire ne peut pas trancher son hypothèse.

Les lignes de SUCCÈS portent déjà les deux dates. L'asymétrie est le
défaut : c'est la ligne d'échec qui en a le plus besoin.
"""

from datetime import date

from scrapers.fast_flights_scraper import libelle_combinaison


def test_le_libelle_porte_les_deux_dates():
    assert libelle_combinaison("CDG", "LIM",
                               date(2027, 5, 1), date(2027, 5, 23)) == (
        "CDG→LIM 2027-05-01 → 2027-05-23")


def test_un_aller_simple_n_invente_pas_de_retour():
    assert libelle_combinaison("MAD", "LIM", date(2027, 5, 1), None) == (
        "MAD→LIM 2027-05-01")


def test_le_libelle_accepte_des_chaines_comme_des_dates():
    """Les appelants ne passent pas tous des `date` : le libellé ne doit
    pas lever au milieu d'un rapport d'erreur, là où il est le plus
    attendu."""
    assert libelle_combinaison("CDG", "LIM", "2027-05-01", "2027-05-23") == (
        "CDG→LIM 2027-05-01 → 2027-05-23")
