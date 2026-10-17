"""La capture des liens vendeur. Le clic est injecté, donc testable.

Sondé le 2026-10-17 : le lien n'existe NULLE PART avant le clic — zéro
`href`, zéro `data-url`, zéro `action` dans les lignes de vendeur. Il est
construit par JavaScript au clic, ouvert en onglet, et résolu en deux sauts
dont seul le second est utilisable.
"""

from scrapers.ota_links import LienVendeur, capturer_liens


class _Page:
    """Une page de panneau réduite à ce que la capture lui demande."""
    def __init__(self, vendeurs):
        self._v = vendeurs

    async def vendeurs(self):
        return list(self._v)


async def _async(v):
    return v


async def test_chaque_vendeur_recoit_son_lien_horodate():
    page = _Page(["eDreams", "Gotogate"])
    urls = {0: "https://www.edreams.fr/booking?x=1",
            1: "https://www.gotogate.fr/book?y=2"}

    liens, avertissements = await capturer_liens(
        page, cliquer=lambda i: _async(urls[i]),
        maintenant=lambda: "2027-04-28T10:00:00")

    assert liens == [
        LienVendeur("eDreams", "https://www.edreams.fr/booking?x=1",
                    "2027-04-28T10:00:00"),
        LienVendeur("Gotogate", "https://www.gotogate.fr/book?y=2",
                    "2027-04-28T10:00:00"),
    ]
    assert avertissements == []


async def test_un_clic_sans_onglet_ne_retire_que_son_lien():
    """L'offre garde prix et classement. Un lien est ADDITIF : aucune
    panne de clic ne doit coûter une offre — c'est la règle qui distingue
    un raccourci d'une donnée."""
    page = _Page(["eDreams", "Gotogate"])

    async def cliquer(i):
        if i == 0:
            return None          # aucun onglet ne s'est ouvert
        return "https://www.gotogate.fr/book?y=2"

    liens, avertissements = await capturer_liens(
        page, cliquer=cliquer, maintenant=lambda: "2027-04-28T10:00:00")

    assert [l.vendeur for l in liens] == ["Gotogate"]
    assert any(w.startswith("lien:irrecuperable") for w in avertissements)


async def test_un_clic_qui_leve_ne_retire_que_son_lien():
    page = _Page(["eDreams", "Gotogate"])

    async def cliquer(i):
        if i == 0:
            raise TimeoutError("rien n'a bougé")
        return "https://www.gotogate.fr/book?y=2"

    liens, avertissements = await capturer_liens(
        page, cliquer=cliquer, maintenant=lambda: "2027-04-28T10:00:00")

    assert [l.vendeur for l in liens] == ["Gotogate"]
    assert any("TimeoutError" in w for w in avertissements)


async def test_une_offre_sans_aucun_vendeur_ne_leve_pas():
    """La capture ne doit pas supposer qu'il y en ait au moins un."""
    liens, avertissements = await capturer_liens(
        _Page([]), cliquer=lambda i: _async("x"),
        maintenant=lambda: "2027-04-28T10:00:00")

    assert liens == []
    assert avertissements == []


async def test_une_url_restee_chez_google_n_est_pas_un_lien_vendeur():
    """Le premier saut n'est PAS le lien utile : `travel/clk/f?t=…` est
    lié à la session de la page et rend un 404 rejoué à froid — vérifié
    par le propriétaire. Le retenir donnerait à l'utilisateur un lien mort
    présenté comme valide, ce qui est pire qu'une absence de lien."""
    liens, avertissements = await capturer_liens(
        _Page(["eDreams"]),
        cliquer=lambda i: _async("https://www.google.com/travel/clk/f?t=179"),
        maintenant=lambda: "2027-04-28T10:00:00")

    assert liens == []
    assert any(w.startswith("lien:irrecuperable") for w in avertissements)


async def test_une_url_vide_ou_malformee_est_ecartee():
    """Une chaîne qui n'est pas une URL ne doit pas devenir un lien."""
    liens, _ = await capturer_liens(
        _Page(["eDreams", "Gotogate"]),
        cliquer=lambda i: _async("" if i == 0 else "pas-une-url"),
        maintenant=lambda: "2027-04-28T10:00:00")

    assert liens == []
