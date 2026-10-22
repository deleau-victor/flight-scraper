"""Le jeton OTA et le transport connecté, ensemble — sans réseau.

Google n'affiche les prix des agences qu'avec le jeton `tfu` ET une session
connectée. Le jeton seul fait passer 157 vols à 11 sans améliorer un prix ;
la session seule rend 676 € là où les deux réunis rendent 571 €.
"""

import asyncio
import inspect
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlparse

import pytest

import fast_flights_patch as P
from fast_flights_patch import JETON_PRIX_OTA, url_avec_jeton
from scrapers import transport_connecte
from scrapers.transport_connecte import PROFIL_ENV

URL = "https://x/search?tfs=ABC&hl=en&tfu=EgQIABABIgA&curr=EUR"


def _fetch():
    # Le transport patché est installé sur fast-flights à l'import.
    return P.fl_pw.fetch_with_playwright


@pytest.fixture
def vivant_seme():
    """Le profil vivant, semé comme la sonde de frontière le fait avant toute
    phase. Les tests qui traversent le site de la recherche en ont besoin : un
    worker ne sème JAMAIS, et sa résolution lève si le vivant manque."""
    return transport_connecte.profil_de_travail()


def test_le_jeton_de_production_est_remplace():
    u = url_avec_jeton(URL)
    assert "tfu=EgYIACACKAkiAA" in u
    assert "EgQIABABIgA" not in u


def test_le_jeton_est_la_valeur_demandee():
    assert JETON_PRIX_OTA == "EgYIACACKAkiAA"


def test_une_url_sans_jeton_en_recoit_un():
    assert "tfu=EgYIACACKAkiAA" in url_avec_jeton("https://x/search?tfs=ABC")


def test_les_autres_parametres_survivent():
    u = url_avec_jeton(URL)
    assert "tfs=ABC" in u and "hl=en" in u and "curr=EUR" in u


def test_un_autre_jeton_de_production_est_aussi_remplace():
    """Pas de substitution de chaîne : la valeur ancienne importe peu."""
    u = url_avec_jeton("https://x/search?tfs=ABC&tfu=AUTRE")
    assert parse_qs(urlparse(u).query)["tfu"] == [JETON_PRIX_OTA]
    assert "AUTRE" not in u


def test_un_seul_tfu_et_la_base_de_l_url_est_intacte():
    u = url_avec_jeton("https://x/travel/flights/search?tfs=A&tfu=1&tfu=2#f")
    p = urlparse(u)
    assert parse_qs(p.query)["tfu"] == [JETON_PRIX_OTA]
    assert (p.netloc, p.path, p.fragment) == ("x", "/travel/flights/search", "f")


def test_une_valeur_encodee_survit_au_aller_retour():
    u = url_avec_jeton("https://x/s?q=a%20b%26c&tfu=1")
    assert parse_qs(urlparse(u).query)["q"] == ["a b&c"]


def test_sans_profil_le_transport_REFUSE_de_se_rabattre_en_anonyme(monkeypatch):
    """Se rabattre rendrait des prix compagnie sans le dire — l'anti-objectif
    principal de la spec.

    Le refus doit aussi DIRE pourquoi : seul le `raise` était épinglé, donc
    vider le message en « Recherche refusée » tout court survivait à la suite
    entière, alors que le plan exige qu'une alarme nomme son remède. On épingle
    le texte du JUGE UNIQUE, pas une paraphrase : c'est lui qui porte le remède,
    et le comparer en entier interdit d'en garder la moitié.
    """
    monkeypatch.delenv(PROFIL_ENV, raising=False)
    appels = []

    @asynccontextmanager
    async def espion(profil):
        appels.append(profil)
        yield None

    monkeypatch.setattr(P, "contexte_connecte", espion)
    with pytest.raises(RuntimeError, match="profil") as capture:
        asyncio.run(_fetch()("https://x/search?tfs=A"))
    message = str(capture.value)
    assert "Recherche refusée" in message
    assert transport_connecte.raison_profil_inutilisable() in message, (
        "le refus ne porte pas le diagnostic du juge unique")
    assert PROFIL_ENV in message, "ni le nom de la variable à poser"
    assert appels == []  # ni None, ni quoi que ce soit : jamais ouvert


def test_un_profil_vide_est_traite_comme_absent(monkeypatch):
    monkeypatch.setenv(PROFIL_ENV, "")
    with pytest.raises(RuntimeError, match="profil"):
        asyncio.run(_fetch()("https://x/search?tfs=A"))


def test_un_profil_inexistant_leve_aussi(monkeypatch, tmp_path):
    monkeypatch.setenv(PROFIL_ENV, str(tmp_path / "absent"))
    with pytest.raises(RuntimeError, match="profil"):
        asyncio.run(_fetch()("https://x/search?tfs=A"))


class _Loc:
    async def count(self):
        return 0

    async def all_text_contents(self):
        return ["€571"]

    @property
    def first(self):
        return self

    async def wait_for(self, timeout=None):
        return None


class _Page:
    def __init__(self):
        self.urls = []

    async def goto(self, url, timeout=None):
        self.urls.append(url)
        self.delais = getattr(self, "delais", []) + [timeout]

    def locator(self, sel):
        return _Loc()

    async def content(self):
        return "<html>ok</html>"


class _Ctx:
    def __init__(self):
        self.page = _Page()
        self.cookies = []

    async def add_cookies(self, c):
        self.cookies.extend(c)

    async def new_page(self):
        return self.page


def test_avec_profil_la_page_charge_l_url_au_jeton_dans_le_contexte_connecte(
        monkeypatch, vivant_seme):
    """Le profil ouvert est le VIVANT, pas la graine : c'est lui que les sondes
    de frontière entretiennent, et une graine morte rendrait des prix compagnie
    étiquetés « agence » (cf. `test_copie_sous_verrou`).

    La graine vient de `conftest`, SŒUR du profil vivant : la poser sur
    `tmp_path` lui-même ferait semer un parent dans son propre enfant, et
    `copytree` y fabrique un `vivant/vivant` dont le contenu dépend de l'ordre
    de `scandir`.
    """
    ctx = _Ctx()
    profils = []

    @asynccontextmanager
    async def faux(profil):
        profils.append(profil)
        yield ctx

    monkeypatch.setattr(P, "contexte_connecte", faux)
    html = asyncio.run(_fetch()(URL))
    assert html == "<html>ok</html>"
    assert profils == [transport_connecte.chemin_profil_vivant()]
    (charge,) = ctx.page.urls
    assert parse_qs(urlparse(charge).query)["tfu"] == [JETON_PRIX_OTA]
    assert {c["name"] for c in ctx.cookies} == {"CONSENT", "SOCS"}


def test_le_delai_de_navigation_est_celui_du_transport_partage(
        monkeypatch, vivant_seme):
    """La recherche et le panneau tournent sur le même Firefox à copie de
    profil : un seul délai, défini dans `transport_connecte`. Deux littéraux
    divergeraient sans bruit."""
    # La graine utilisable vient de `conftest` : la poser ici sur `tmp_path`
    # ferait semer le profil vivant, son propre enfant, DANS son parent.
    ctx = _Ctx()

    @asynccontextmanager
    async def faux(profil):
        yield ctx

    monkeypatch.setattr(P, "contexte_connecte", faux)
    asyncio.run(_fetch()(URL))
    (delai,) = ctx.page.delais
    assert delai == transport_connecte.NAVIGATION_FIREFOX_MS


def test_le_panneau_consomme_la_meme_constante():
    """Le panneau ne doit plus coder le délai en dur : ni `goto`, ni `reload`."""
    import re
    from scrapers import booking_panel

    assert booking_panel.NAVIGATION_FIREFOX_MS is \
        transport_connecte.NAVIGATION_FIREFOX_MS
    src = inspect.getsource(booking_panel)
    assert not re.search(r"(goto|reload)\([^)]*timeout=\d+", src)
    assert src.count("timeout=NAVIGATION_FIREFOX_MS") == 2
