"""L'appariement d'une chaîne ne doit pas dépendre d'un libellé.

515 vols à une escale avaient leur chaîne tronquée au premier segment, tous
avec `layover_codes = []`. La cause est dans la docstring
d'`extract_layover_codes` : « Ne lève jamais : un format inconnu rend une
liste vide. Le signal est une pondération de hub, pas une donnée critique. »
Elle l'était devenue — sa regex exige `hr`/`min` juste avant le code IATA et
une majuscule juste après, donc une escale de nuit ou une durée en heures
rondes rend `[]` et l'offre devient inenrichissable.

Même cause, deux autres symptômes mesurés le 2026-10-17 : 74 allers
aller-retour sur 176 (42 %) sont inépinglables, et aucune des 32 offres
self-transfer ne porte de billets.
"""

from scrapers.booking_panel import ChainIndex, SegmentRef, chain_key, resoudre_chaine


def _seg(frm, to, c, n, d="2027-04-29"):
    return SegmentRef(from_iata=frm, to_iata=to, carrier=c, number=n, date=d)


def _index(*chaines):
    """Un ChainIndex bâti depuis des chaînes et leurs escales."""
    refs = {}
    for chaine, escales in chaines:
        refs[chain_key(chaine[0], escales)] = chaine
    return ChainIndex(refs=refs, facts={})


def test_un_premier_segment_unique_suffit_sans_lire_aucune_escale():
    """Le cas majoritaire, et celui qui corrige les 515.

    Quand une seule chaîne du blob commence par ce segment, il n'y a rien à
    départager : les escales illisibles n'empêchent plus rien.
    """
    chaine = (_seg("MAD", "EZE", "AR", "1133"), _seg("EZE", "LIM", "AR", "1300"))
    index = _index((chaine, ["EZE"]))

    # Escales VIDES, comme sur les 515 vols perdus.
    trouvee, cause = resoudre_chaine(index, chaine[0], [])
    assert trouvee == chaine
    assert cause is None


def test_deux_chaines_partageant_leur_premier_segment_se_departagent():
    """L'ambiguïté est réelle et mesurée : `CDG-BCN VY8061` continue tantôt
    en `BCN-LIM LL2611`, tantôt en `BCN-LIM IB2611`."""
    a = (_seg("CDG", "BCN", "VY", "8061"), _seg("BCN", "LIM", "LL", "2611"))
    b = (_seg("CDG", "BCN", "VY", "8061"), _seg("BCN", "LIM", "IB", "2611"))
    index = ChainIndex(refs={chain_key(a[0], ["BCN"]): a,
                             chain_key(b[0], ["BCN", "MAD"]): b}, facts={})

    trouvee, cause = resoudre_chaine(index, a[0], ["BCN"])
    assert trouvee == a
    assert cause is None


def test_une_ambiguite_sans_escales_lisibles_est_nommee_jamais_tranchee():
    """Choisir au hasard produirait un prix JUSTE sur un itinéraire FAUX —
    l'erreur la plus coûteuse possible ici, puisqu'elle est invisible."""
    a = (_seg("CDG", "BCN", "VY", "8061"), _seg("BCN", "LIM", "LL", "2611"))
    b = (_seg("CDG", "BCN", "VY", "8061"), _seg("BCN", "LIM", "IB", "2611"))
    index = ChainIndex(refs={chain_key(a[0], ["BCN"]): a,
                             chain_key(b[0], ["BCN", "MAD"]): b}, facts={})

    trouvee, cause = resoudre_chaine(index, a[0], [])
    assert trouvee is None
    assert cause == "ambigue"


def test_un_blob_vide_rend_une_cause_absente_sans_lever():
    """Une page de panneau n'a pas de blob `ds:1` : cas bénin documenté."""
    trouvee, cause = resoudre_chaine(ChainIndex(refs={}, facts={}),
                                     _seg("CDG", "BOG", "AV", "55"), ["BOG"])
    assert trouvee is None
    assert cause == "absente"


def test_un_premier_segment_inconnu_rend_absente():
    chaine = (_seg("MAD", "EZE", "AR", "1133"), _seg("EZE", "LIM", "AR", "1300"))
    index = _index((chaine, ["EZE"]))

    trouvee, cause = resoudre_chaine(index, _seg("CDG", "BOG", "AV", "55"), ["BOG"])
    assert trouvee is None
    assert cause == "absente"
