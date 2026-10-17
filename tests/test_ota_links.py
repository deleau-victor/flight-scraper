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


# ============ sérialisation pour le CSV ============

def test_les_liens_font_un_aller_retour_par_le_champ_serialise():
    """Le champ traverse un CSV : il doit survivre au tour complet."""
    from scrapers.ota_links import format_liens, parse_liens

    liens = (
        LienVendeur("eDreams", "https://www.edreams.fr/b?x=1", "2027-04-28T10:00:00"),
        LienVendeur("Gotogate", "https://www.gotogate.fr/b?y=2", "2027-04-28T10:00:00"),
    )
    assert parse_liens(format_liens(liens)) == liens


def test_un_champ_vide_se_relit_en_rien():
    from scrapers.ota_links import parse_liens

    assert parse_liens("") == ()


def test_un_vendeur_contenant_le_separateur_ne_casse_pas_le_champ():
    """« Last Minute | Travel » existe : un séparateur nu couperait le
    champ au mauvais endroit et attribuerait une URL au MAUVAIS vendeur —
    une erreur silencieuse qui enverrait l'utilisateur ailleurs."""
    from scrapers.ota_links import format_liens, parse_liens

    liens = (LienVendeur("Last Minute | Travel", "https://x.fr/b",
                         "2027-04-28T10:00:00"),)
    assert parse_liens(format_liens(liens)) == liens


def test_une_url_contenant_le_separateur_survit():
    """Les URL d'OTA portent des paramètres encodés : le séparateur peut
    s'y trouver."""
    from scrapers.ota_links import format_liens, parse_liens

    liens = (LienVendeur("eDreams", "https://x.fr/b?q=a|b;c",
                         "2027-04-28T10:00:00"),)
    assert parse_liens(format_liens(liens)) == liens


def test_un_morceau_abime_est_ignore_sans_lever():
    """Un champ tronqué par un CSV mal écrit ne doit pas emporter la
    lecture de l'offre entière."""
    from scrapers.ota_links import parse_liens

    assert parse_liens("ceci-nest-pas-un-lien") == ()


# ============ la couture de production ============

async def test_le_capteur_de_production_ouvre_sa_propre_page():
    """La page du panneau n'existe PLUS au moment de cliquer.

    La spec justifiait l'économie du mécanisme en supposant que la passe
    d'enrichissement laissait sa page ouverte. C'est faux :
    `fetch_html_async` ferme son contexte dès qu'il a rendu le HTML.
    Capturer les liens coûte donc un chargement de page EN PLUS par
    offre — pas seulement des clics.

    `capturer_pour_url` l'assume : elle ouvre sa page, capture, et ferme.
    """
    from scrapers.ota_links import capturer_pour_url

    ouvertures = []

    async def ouvrir(url):
        ouvertures.append(url)

        class _Page:
            async def vendeurs(self):
                return ["eDreams", "Gotogate"]
        return _Page()

    async def cliquer(page, i):
        return f"https://v{i}.fr/b"

    liens, avertissements = await capturer_pour_url(
        "https://www.google.com/travel/flights/booking?tfs=XYZ",
        ouvrir=ouvrir, cliquer=cliquer,
        maintenant=lambda: "2027-04-28T10:00:00")

    assert ouvertures == [
        "https://www.google.com/travel/flights/booking?tfs=XYZ"]
    assert [l.vendeur for l in liens] == ["eDreams", "Gotogate"]
    assert avertissements == []


async def test_une_page_qui_ne_s_ouvre_pas_ne_coute_que_ses_liens():
    """Le chargement peut échouer comme n'importe quelle lecture : l'offre
    garde son prix, elle perd son raccourci."""
    from scrapers.ota_links import capturer_pour_url

    async def ouvrir(url):
        raise TimeoutError("panneau injoignable")

    liens, avertissements = await capturer_pour_url(
        "https://x", ouvrir=ouvrir, cliquer=None,
        maintenant=lambda: "2027-04-28T10:00:00")

    assert liens == []
    assert any("lien:irrecuperable" in w for w in avertissements)
