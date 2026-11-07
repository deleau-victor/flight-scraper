"""La CABINE et le TRANSPORTEUR OPÉRANT, lus dès la page de recherche.

Les deux ont été déclarés « introuvables » avant de l'être, et pour la même
raison : j'avais décidé de la FORME de la réponse avant de chercher.

  * la CABINE : j'ai écarté `sg[16]` parce qu'il était constant. Or toutes
    les captures portaient `seat="economy"` — un champ cabine DEVAIT y être
    constant. La constance était l'attendu, pas une preuve d'absence. Une
    capture en `seat="business"` a tranché : `sg[16]` passe de 1 à 3, seul
    champ à bouger, et 3 est la valeur ENVOYÉE dans le `tfs`.

  * l'OPÉRANT : j'ai cherché « un code compagnie ailleurs que sg[15] et
    sg[22] » sur 103 segments. `sg[2]` porte un NOM — « Latam Airlines
    Brasil » — que mon motif à deux lettres ignorait. Il a fallu une capture
    contenant un aller réellement opéré par un tiers pour le voir.

Les deux sont donc en PHASE 1, disponibles pour TOUTES les offres listées et
pas seulement pour celles dont le panneau est lu.
"""

from pathlib import Path

import pytest

from scrapers import booking_panel as bp

FIXTURES = Path(__file__).parent / "fixtures"


def _segments(nom):
    index = bp.parse_segment_index((FIXTURES / nom).read_text(encoding="utf-8"))
    for cle, chaine in index.refs.items():
        for s, f in zip(chaine, index.facts.get(cle, ())):
            yield s, f


def _trouver(nom, carrier, number):
    for s, f in _segments(nom):
        if s.carrier == carrier and s.number == number:
            return s, f
    raise AssertionError(f"{carrier}{number} absent de {nom}")


# ─────────────────────────── le transporteur OPÉRANT ───────────────────────────

@pytest.mark.parametrize("carrier,number,operant", [
    ("LA", "8067", "Latam Airlines Brasil"),
    ("LA", "8122", "Latam Airlines Brasil"),
    ("IB", "2611", "Level"),
])
def test_un_vol_opere_par_un_tiers_le_dit(carrier, number, operant):
    """`IB 2611 → Level` est le vol dont le propriétaire a lu « Avion et
    équipage Level » à l'écran : la page de recherche le sait déjà."""
    _, faits = _trouver("recherche_operant_tiers.html", carrier, number)
    assert faits.operating_carrier_name == operant


def test_un_vol_opere_par_SA_compagnie_ne_dit_rien():
    """`sg[2]` n'est rempli que lorsque l'opérant DIFFÈRE du commercial.
    Mesuré : 3 segments sur 21 ici, 0 sur 20 et 0 sur 18 ailleurs."""
    remplis = [f for _, f in _segments("recherche_regime_riche.html")
               if f.operating_carrier_name]
    assert remplis == []


def test_l_operant_est_un_NOM_et_jamais_un_code():
    """« Level », « Latam Airlines Brasil » — pas `LL` ni `JJ`. Le résoudre en
    code relève d'une table de référence, pas d'une lecture de page. C'est
    cette forme qui m'a échappé pendant 103 segments."""
    _, faits = _trouver("recherche_operant_tiers.html", "IB", "2611")
    assert faits.operating_carrier_name == "Level"
    assert len(faits.operating_carrier_name) > 2


# ───────────────────────────────── la CABINE ─────────────────────────────────

def test_une_recherche_en_ECONOMIE_rend_la_cabine_1():
    codes = {f.cabin_code for _, f in _segments("recherche_regime_riche.html")}
    assert codes == {1}


def test_une_recherche_en_BUSINESS_rend_la_cabine_3():
    """Le contre-exemple qui a tout tranché. 3 est la valeur envoyée dans le
    champ 9 du `tfs` : Google code la cabine du segment avec le même alphabet
    que la question."""
    codes = {f.cabin_code for _, f in _segments("recherche_business.html")}
    assert codes == {3}


def test_la_cabine_est_un_CODE_et_non_un_libelle():
    """Un entier, donc insensible à la locale — contrairement à l'opérant.
    Seuls 1 et 3 sont MESURÉS ; 2 et 4 sont extrapolés de l'alphabet du
    `tfs` et n'ont jamais été observés."""
    _, faits = _trouver("recherche_regime_riche.html", "IB", "570")
    assert faits.cabin_code == 1
    assert isinstance(faits.cabin_code, int)


# ──────────────────────── la traversée de la sérialisation ────────────────────

def test_les_deux_champs_SURVIVENT_a_la_serialisation():
    """Ils traversent `segments_facts` dans les CSV. Perdus au passage, ils ne
    valent rien pour le modèle qui les lira."""
    segment, faits = _trouver("recherche_operant_tiers.html", "IB", "2611")
    cle = bp.identity_key(segment)
    relu = bp.parse_segment_facts_field(
        bp.format_segment_facts({cle: faits}))[cle]
    assert relu.operating_carrier_name == "Level"
    assert relu.cabin_code == faits.cabin_code
