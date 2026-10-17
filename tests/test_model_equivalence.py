"""Le modèle à N tronçons reproduit-il exactement l'ancien générateur ?

La spec §10 exigeait ce test : « qu'un aller-retour reproduise EXACTEMENT les
combinaisons de `generate_combinations` sur les paramètres actuels (c'est le
test de non-régression du modèle) ». Je l'avais omis sans le consigner ; la
revue de branche l'a relevé, et a noté que l'équivalence devenait
irrécupérable après fusion puisque la fonction est supprimée.

Elle ne l'est pas : l'algorithme d'origine fait six lignes et vit dans
l'historique git (`c11f9bd:utils.py:263-276`). Il est recopié ici À
L'IDENTIQUE, avec les valeurs de `config.py` de ce même commit, pour que la
comparaison soit réelle et non une caractérisation de ce que le nouveau code
produit aujourd'hui.

Ce fichier n'est pas destiné à vivre : le jour où le modèle gagne l'aller
simple (sous-projet 2) ou le multi-destinations (sous-projet 5), l'ancien
générateur cessera d'être une référence. Il documente une transition.
"""

from datetime import date, timedelta

from search_request import LegSpec, SearchRequest
from trip_adapter import to_legacy_combos

# ─── Les valeurs de config.py à c11f9bd, le commit précédant la branche ───
START_DATE = date(2027, 4, 28)
END_DATE = date(2027, 5, 21)
TRIP_DURATIONS = [21, 22, 23, 24, 25, 26, 27]
ALLOWED_DEPARTURE_WEEKDAYS = [2, 3, 4, 5]   # mer, jeu, ven, sam
ALLOWED_RETURN_WEEKDAYS = [4, 5, 6, 0]      # ven, sam, dim, lun
DEPARTURE_AIRPORTS = ["CDG", "ORY", "BVA", "CRL", "BRU"]
ARRIVAL_AIRPORTS = ["LIM", "CUZ", "AQP"]


def generate_combinations_historique() -> list[tuple]:
    """Copie littérale de `utils.generate_combinations` à c11f9bd.

    Ne pas « améliorer » : sa valeur tient à son identité avec l'original.
    """
    combos = []
    current = START_DATE
    while current <= END_DATE:
        if current.weekday() in ALLOWED_DEPARTURE_WEEKDAYS:
            for duration in TRIP_DURATIONS:
                return_date = current + timedelta(days=duration)
                if return_date.weekday() in ALLOWED_RETURN_WEEKDAYS:
                    for dep in DEPARTURE_AIRPORTS:
                        for arrival in ARRIVAL_AIRPORTS:
                            combos.append(
                                (current, return_date, duration, dep, arrival))
        current += timedelta(days=1)
    return combos


_JOURS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def requete_equivalente() -> SearchRequest:
    """La même recherche, exprimée comme un voyage à deux tronçons.

    C'est la projection que le découpage annonce : les onze paramètres
    d'alors SONT un aller-retour dont le second tronçon miroite le premier.
    """
    return SearchRequest(
        departure_from=START_DATE,
        departure_to=END_DATE,
        legs=(
            LegSpec(
                origins=tuple(DEPARTURE_AIRPORTS),
                destinations=tuple(ARRIVAL_AIRPORTS),
                weekdays=tuple(_JOURS[i] for i in ALLOWED_DEPARTURE_WEEKDAYS),
                nights=tuple(TRIP_DURATIONS),
            ),
            LegSpec(
                origins=tuple(ARRIVAL_AIRPORTS),
                destinations=tuple(DEPARTURE_AIRPORTS),
                weekdays=tuple(_JOURS[i] for i in ALLOWED_RETURN_WEEKDAYS),
            ),
        ),
        max_duration_hours=30, min_price=200, max_price=5000,
        baggage="checked",
    )


def test_le_modele_reproduit_exactement_l_ancien_generateur():
    """Même ENSEMBLE de combinaisons, à l'identique.

    Comparé en ensembles et non en listes : l'ordre d'itération diffère
    (l'ancien bouclait date → durée → départ → arrivée, le nouveau apparie
    les aéroports d'abord), et l'ordre ne porte aucune information pour ce
    générateur — c'est `filter_and_select_top_n` qui classe, par prix.
    """
    ancien = set(generate_combinations_historique())
    nouveau = set(to_legacy_combos(requete_equivalente().candidates()))

    assert nouveau == ancien, (
        f"perdues : {sorted(ancien - nouveau)[:5]}\n"
        f"inventées : {sorted(nouveau - ancien)[:5]}"
    )


def test_le_modele_ne_produit_aucun_doublon():
    """L'ancien générateur n'en produisait pas ; le nouveau apparie les
    aéroports dans une boucle séparée, ce qui est la façon classique d'en
    fabriquer."""
    combos = to_legacy_combos(requete_equivalente().candidates())
    assert len(combos) == len(set(combos))


def test_le_compte_est_celui_mesure_a_la_main():
    """900 combinaisons, le chiffre relevé au registre de la tâche 7. Épinglé
    pour qu'un changement de modèle le fasse remarquer plutôt que de passer."""
    assert len(generate_combinations_historique()) == 900
