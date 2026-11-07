"""Quelles routes la phase calendaire scanne, et pourquoi.

MESURÉ au run du 2026-11-07. Le préfiltre a annoncé « 1 route NON TESTÉE
(toutes leurs sondes ont levé) — écartées pour ce run », et la phase
calendaire a quand même scanné BVA→LIM, qui a expiré à son tour.

La cause : une route non testée est ABSENTE du résultat du préfiltre — c'est
le dispositif voulu, `prefilter.py` l'écrit, « absente du résultat … donc non
scannée pour CE run seulement ». Mais la sélection ne sautait une route que
si elle était PRÉSENTE et marquée morte ; l'absence valait feu vert.

Coût mesuré du cycle : BVA→LIM était connue MORTE depuis le 2026-10-17
(0 date valide sur 12). Son entrée a expiré (TTL 7 j), le retest a produit 12
timeouts, donc « non testée », donc rien de mémorisé — et 13 chargements
dépensés par run, indéfiniment.
"""

from scrapers.calendar_picker_scraper import routes_a_scanner


def _vivante():
    return {"is_valid": True, "hot_zones": []}


def _morte():
    return {"is_valid": False, "hot_zones": []}


def test_une_route_vivante_est_scannee():
    assert routes_a_scanner(["CDG"], ["LIM"],
                            {("CDG", "LIM"): _vivante()}) == [("CDG", "LIM")]


def test_une_route_morte_est_sautee():
    assert routes_a_scanner(["BVA"], ["LIM"],
                            {("BVA", "LIM"): _morte()}) == []


def test_une_route_NON_TESTEE_est_sautee():
    """Le correctif. Absente du préfiltre = on n'a pas pu la mesurer, donc on
    ne la scanne pas pour CE run — exactement ce que le préfiltre annonce à
    l'utilisateur. La traiter comme vivante dépensait une page sur une route
    dont les douze sondes venaient d'échouer.
    """
    assert routes_a_scanner(["ORY", "BVA"], ["LIM"],
                            {("ORY", "LIM"): _vivante()}) == [("ORY", "LIM")]


def test_sans_prefiltre_tout_est_scanne():
    """`None` ne veut pas dire « rien de connu », il veut dire « pas de
    préfiltre » — deux situations opposées qu'un dict vide ne distingue pas.
    """
    assert routes_a_scanner(["CDG", "ORY"], ["LIM"], None) == [
        ("CDG", "LIM"), ("ORY", "LIM")]


def test_un_prefiltre_qui_ne_sait_RIEN_ne_fait_rien_scanner():
    """Toutes les sondes ont levé : le dict est vide. Ne rien scanner est
    bruyant (« Phase 1 a retourné 0 cellule ») et ne coûte RIEN, là où tout
    scanner coûterait une page par route pour échouer pareil.
    """
    assert routes_a_scanner(["CDG", "ORY", "BVA"], ["LIM"], {}) == []


def test_l_ordre_des_origines_est_conserve():
    """L'ordre du contrat, et non celui d'un dict : il décide quelle route
    part en premier, donc ce qui est lu si le run est interrompu."""
    valides = {(d, "LIM"): _vivante() for d in ("ORY", "CDG", "CRL")}
    assert routes_a_scanner(["CDG", "CRL", "ORY"], ["LIM"], valides) == [
        ("CDG", "LIM"), ("CRL", "LIM"), ("ORY", "LIM")]


def test_plusieurs_destinations_sont_croisees():
    valides = {("CDG", "LIM"): _vivante(), ("CDG", "CUZ"): _morte()}
    assert routes_a_scanner(["CDG"], ["LIM", "CUZ"], valides) == [("CDG", "LIM")]
