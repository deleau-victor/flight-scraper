"""`sg[15]` porte les numéros en PARTAGE DE CODE, pas le transporteur opérant.

CORRIGÉ le 2026-11-07. Le champ s'appelait `operating`, sa fonction de
lecture `_operating_from`, et son docstring affirmait « sg[15] n'est rempli
que lorsque l'opérant diffère du commercial ».

RÉFUTÉ par le propriétaire, capture d'écran à l'appui : sur ORY→LIM
2027-04-29, la page affiche `MAD-LIM IB 125` SANS ligne « Avion et équipage »
— donc opéré par Iberia — alors que `sg[15]` rend `LA 5392`. Le champ ne peut
donc pas être l'opérant.

Le motif s'est confirmé sur neuf segments : Iberia→LA, Vueling→LL,
Iberia→AA. Ce sont les numéros sous lesquels le MÊME vol se vend chez un
partenaire. Et le propre avertissement du code le disait sans qu'on l'écoute :
« sg[15] porte 2 transporteurs opérants, la première entrée est retenue » —
un segment n'a qu'UN opérant ; une liste de deux est une liste de partenaires.

Un champ mal LU finit par lever ou rendre du vide. Un champ mal NOMMÉ rend
une valeur plausible, bien typée, stable, et se retrouve dans un modèle sous
le nom `OperatingCarrier` — où il affiche « opéré par LATAM » sur un vol
Iberia. Aucun test ne l'attrape ; seule la confrontation à ce que la page
AFFICHE l'a trouvé.
"""

from pathlib import Path

from scrapers import booking_panel as bp

FIXTURES = Path(__file__).parent / "fixtures"


def _facts_de(nom_fixture, carrier, number):
    html = (FIXTURES / nom_fixture).read_text(encoding="utf-8")
    index = bp.parse_segment_index(html)
    for cle, chaine in index.refs.items():
        for s, f in zip(chaine, index.facts.get(cle, ())):
            if s.carrier == carrier and s.number == number:
                return s, f
    raise AssertionError(f"{carrier}{number} absent de {nom_fixture}")


def test_IB125_porte_LA5392_en_PARTAGE_DE_CODE_et_non_en_operant():
    """Le cas qui a réfuté l'ancien nom. La page affiche ce vol sans aucune
    mention d'équipage tiers : il est opéré par Iberia."""
    segment, faits = _facts_de("recherche_regime_riche.html", "IB", "125")

    assert segment.carrier == "IB", "le numéro COMMERCIAL reste celui du vol"
    numeros = [f"{r.carrier}{r.number}" for r in faits.codeshare_numbers]
    assert "LA5392" in numeros, numeros


def test_un_segment_sans_partage_rend_une_liste_VIDE():
    """Vide, et non `None` : une absence de partenaire est une liste sans
    élément, pas une donnée manquante. Mesuré : 11 segments sur 20."""
    _, faits = _facts_de("recherche_regime_riche.html", "IB", "570")
    assert faits.codeshare_numbers == ()


def test_la_liste_n_est_pas_TRONQUEE_a_la_premiere_entree():
    """L'ancien code gardait la première entrée et avertissait. C'était le
    symptôme : on ne tronque pas un opérant, on tronque une liste."""
    from scrapers.booking_panel import _codeshare_numbers_from

    node = [None] * 16
    node[15] = [["LL", "5161", None, "LEVEL"], ["IB", "2611", None, "Iberia"]]
    numeros = _codeshare_numbers_from(node, "2027-04-29")
    assert [f"{r.carrier}{r.number}" for r in numeros] == ["LL5161", "IB2611"]


def test_les_partages_SURVIVENT_a_la_serialisation():
    """Le champ traverse `segments_facts` dans les CSV : s'il se perd au
    passage, il ne vaut rien pour le modèle qui le lira."""
    from scrapers.booking_panel import (
        format_segment_facts, identity_key, parse_segment_facts_field,
    )

    segment, faits = _facts_de("recherche_regime_riche.html", "IB", "125")
    cle = identity_key(segment)
    champ = format_segment_facts({cle: faits})
    relu = parse_segment_facts_field(champ)[cle]
    assert [f"{r.carrier}{r.number}" for r in relu.codeshare_numbers] == \
           [f"{r.carrier}{r.number}" for r in faits.codeshare_numbers]
