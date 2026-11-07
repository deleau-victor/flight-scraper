"""Une réponse de recherche dont le blob ne porte pas les chaînes de ses lignes.

MESURÉ le 2026-11-07. Le run du 2026-11-06 a perdu 6 offres sur 60 en
`not-pinnable` : leur chaîne n'a pas pu être appariée, donc aucune URL de
réservation, donc aucun prix réservable. Le lendemain, la MÊME route à la
MÊME date (ORY→LIM 2027-04-29) se résout 17 fois sur 17, zéro troncature —
et le propriétaire a lu `IB570 + IB125` sur la page, exactement ce que le
lecteur en extrait.

Le défaut n'est donc pas dans le code, il est dans la RÉPONSE : certaines
arrivent sans les chaînes du blob `ds:1`. Ce dépôt connaît déjà ce phénomène
pour les panneaux — « 31 % des réponses sont servies SANS la charge utile ;
ce n'est pas un rendu lent, c'est une autre réponse » — et son remède est le
RECHARGEMENT, qui y a fait passer la fiabilité de 2/9 à 8/9.

Même remède ici, et même forme que `_await_panel` : fonction pure, callables
injectés, testable sans navigateur.
"""

from pathlib import Path

import fast_flights_patch as ffp
from fast_flights_patch import lignes_tronquees, page_appariee

FIXTURES = Path(__file__).parent / "fixtures"


def _lire(nom: str) -> str:
    return (FIXTURES / nom).read_text(encoding="utf-8")


class Relecture:
    """Relecture injectée : compte ses appels et rend des pages scriptées."""

    def __init__(self, *pages: str):
        self.pages = list(pages)
        self.appels = 0

    async def __call__(self) -> str:
        self.appels += 1
        return self.pages.pop(0)


# ---------------------------------------------------------------- le compte

def test_une_page_dont_chaque_ligne_porte_sa_chaine_n_annonce_rien():
    """`google_flights_chains.html` : 4 lignes, dont UN VOL DIRECT.

    Le vol direct est le cas qui discrimine. Il n'a qu'un segment et aucune
    escale — exactement la forme d'une chaîne repliée — et le compter
    déclencherait un rechargement sur toutes les pages qui en portent un,
    c'est-à-dire presque toutes.
    """
    assert lignes_tronquees(_lire("google_flights_chains.html")) == 0


def test_une_page_sans_blob_annonce_ses_lignes_tronquees():
    """`google_flights_segments.html` ne porte AUCUN blob ds:1 (documenté
    dans `test_booking_parsers`). Ses lignes à escale ne peuvent donc pas
    être appariées : c'est la forme exacte du défaut mesuré le 2026-11-06."""
    assert lignes_tronquees(_lire("google_flights_segments.html")) == 2


# ------------------------------------------------------------- la relecture

async def test_une_page_complete_n_est_PAS_relue(capsys):
    """Le cas majoritaire doit rester gratuit : pas de second chargement,
    et pas de bruit dans le journal."""
    relire = Relecture()
    rendue = await page_appariee("<complète>", relire=relire,
                                 compter=lambda _: 0)
    assert rendue == "<complète>"
    assert relire.appels == 0, "aucun chargement de plus"
    assert capsys.readouterr().out == ""


async def test_une_page_aux_chaines_manquantes_est_relue_UNE_fois(capsys):
    comptes = {"<tronquée>": 3, "<complète>": 0}
    relire = Relecture("<complète>")
    rendue = await page_appariee("<tronquée>", relire=relire,
                                 compter=comptes.__getitem__)
    assert rendue == "<complète>"
    assert relire.appels == 1
    assert "recherche:rechargee" in capsys.readouterr().out


async def test_une_relecture_PIRE_est_ECARTEE():
    """Un rechargement peut rendre une réponse plus pauvre que la première.

    Garder la seconde parce qu'elle est seconde perdrait des chaînes qu'on
    avait déjà : on garde la MEILLEURE, jamais la dernière.
    """
    comptes = {"<première>": 1, "<pire>": 5}
    relire = Relecture("<pire>")
    rendue = await page_appariee("<première>", relire=relire,
                                 compter=comptes.__getitem__)
    assert rendue == "<première>"
    assert relire.appels == 1


async def test_on_ne_relit_JAMAIS_deux_fois():
    """Le bornage est la raison d'être de cette fonction : chaque relecture
    coûte une page au compte Google, déjà bridé une fois par le volume."""
    comptes = {"<a>": 4, "<b>": 2}
    relire = Relecture("<b>", "<c-jamais-lue>")
    rendue = await page_appariee("<a>", relire=relire,
                                 compter=comptes.__getitem__)
    assert rendue == "<b>"
    assert relire.appels == 1, "une seule relecture, même si <b> reste tronquée"


async def test_l_avertissement_ne_sort_qu_une_fois_par_process(capsys):
    """Comme les sept autres drapeaux du dépôt : le taux mérite d'être vu,
    pas de noyer le journal une fois par recherche."""
    ffp._recherche_rechargee_warned = False
    comptes = {"<t>": 2, "<ok>": 0}
    for _ in range(2):
        await page_appariee("<t>", relire=Relecture("<ok>"),
                            compter=comptes.__getitem__)
    assert capsys.readouterr().out.count("recherche:rechargee") == 1


# ------------------------------------------------- LE SITE D'APPEL (câblage)
#
# La leçon la plus chère de ce dépôt : un défaut se cache au SITE D'APPEL, pas
# dans la fonction. `page_appariee` peut être parfaite et n'être jamais
# appelée — c'est exactement ce qui a rendu le filet inerte en production
# pendant que ses douze tests passaient. Muter l'APPEL, pas la fonction.

class _Locator:
    def __init__(self, n=0):
        self._n = n

    async def count(self):
        return self._n

    async def wait_for(self, timeout=None):
        return None

    @property
    def first(self):
        return self


class _PageFactice:
    """Un page object minimal : rend des contenus scriptés, compte ses
    rechargements."""

    def __init__(self, *contenus):
        self.contenus = list(contenus)
        self.rechargements = 0

    def locator(self, _selector):
        return _Locator()

    async def goto(self, _url, timeout=None):
        return None

    async def reload(self, timeout=None):
        self.rechargements += 1
        self.contenus.pop(0)

    async def content(self):
        return self.contenus[0]


class _ContexteFactice:
    def __init__(self, page):
        self._page = page

    async def add_cookies(self, _c):
        return None

    async def new_page(self):
        return self._page


async def _rien():
    return None


async def test_le_transport_RELIT_une_reponse_dont_les_chaines_manquent(
    monkeypatch, capsys,
):
    """Le câblage : la recherche réelle doit passer par `page_appariee`.

    Sans cet appel, `lignes_tronquees` et `page_appariee` restent du code
    mort pendant que leurs sept tests passent — l'état exact du filet hier.
    """
    import fast_flights.local_playwright as fl_pw

    page = _PageFactice("<tronquée>", "<complète>")
    monkeypatch.setattr(ffp, "profil_de_travail_sans_semis", lambda: "/profil")
    monkeypatch.setattr(ffp, "url_avec_jeton", lambda u: u)
    monkeypatch.setattr(ffp, "attendre_prix_stables", lambda _p, **_k: _rien())
    monkeypatch.setattr(ffp, "lignes_tronquees",
                        lambda h: {"<tronquée>": 3, "<complète>": 0}[h])

    import contextlib

    @contextlib.asynccontextmanager
    async def faux_contexte(_profil):
        yield _ContexteFactice(page)

    monkeypatch.setattr(ffp, "contexte_connecte", faux_contexte)
    ffp.patch_fast_flights_timeout()

    html = await fl_pw.fetch_with_playwright("https://exemple/search?tfs=X")

    assert html == "<complète>", "la réponse rattrapée doit être celle rendue"
    assert page.rechargements == 1, "UN rechargement, pas zéro, pas deux"


# ------------------------------------------- LA PAGE QUI A RÉFUTÉ LE SOUPÇON
#
# `recherche_chaines_completes.html` est ORY→LIM 2027-04-29 / retour
# 2027-05-21, capturée le 2026-11-07 sur la session connectée. La veille, le
# run a perdu une offre de CETTE route à CETTE date en `not-pinnable`.
#
# Réduite à ce que les lecteurs consomment — le blob `ds:1` et les quatre
# sections de résultats, 11,5 % de l'original — après vérification que les
# cinq lecteurs rendent une sortie IDENTIQUE à celle de la page entière.
# Lavée ensuite, et la même équivalence revérifiée après lavage : un gommage
# qui change une sortie aurait touché du porteur.
#
# ATTENTION à ce qu'elle N'EST PAS : capturée par le transport des PANNEAUX,
# qui ouvre la session mais n'ajoute pas le jeton OTA. Ce n'est donc pas une
# capture du régime riche, et elle ne peut pas servir à éprouver les prix
# d'agence.

def test_la_page_du_lendemain_resout_ses_DIX_SEPT_lignes():
    """Le contre-exemple, gardé.

    Si un jour `lignes_tronquees` se met à compter sur cette page, c'est le
    lecteur qui aura régressé — et plus la réponse, puisque celle-ci est
    figée.
    """
    html = _lire("recherche_chaines_completes.html")
    assert len(ffp.extract_segments_from_html(html, compter=False)) == 17
    assert lignes_tronquees(html) == 0


def test_la_chaine_LUE_PAR_UN_HUMAIN_est_bien_celle_qu_on_extrait():
    """Vérité terrain, et la seule du dépôt qui vienne d'un œil.

    Le propriétaire a lu sur cette page, capture d'écran à l'appui :
    ORY→MAD en `IB 570`, puis MAD→LIM en `IB 125`. Le run de la veille avait
    produit l'amorce `ORY-MAD-IB-576` — un chiffre d'écart — et ne trouvait
    aucune continuation. Ce test épingle l'accord entre la page et nous.
    """
    from scrapers import booking_panel as bp

    index = bp.parse_segment_index(_lire("recherche_chaines_completes.html"))
    par_numeros = {tuple(f"{s.carrier}{s.number}" for s in c): c
                   for c in index.refs.values()}
    assert ("IB570", "IB125") in par_numeros, sorted(par_numeros)

    chaine = par_numeros[("IB570", "IB125")]
    assert (chaine[0].from_iata, chaine[0].to_iata) == ("ORY", "MAD")
    assert (chaine[-1].from_iata, chaine[-1].to_iata) == ("MAD", "LIM")


def test_la_fixture_ne_porte_aucune_donnee_personnelle():
    """Une page authentifiée porte le nom et l'adresse de son propriétaire —
    MESURÉ sur l'original : 11 fois le prénom, 7 fois l'e-mail, 3 URL de
    photo de profil. `tests/fixtures/` part dans git, publiquement.

    Ce test est la garde qui survit à la mémoire : il échouera si quelqu'un
    remplace un jour cette fixture par une capture non lavée.
    """
    import re

    # TOUTES les captures authentifiées, pas seulement la première : la garde
    # doit couvrir celles qu'on ajoutera, et c'est pour ça qu'elle itère un
    # répertoire plutôt qu'une liste écrite à la main.
    captures = sorted(FIXTURES.glob("recherche_*.html"))
    assert len(captures) >= 3, "les captures de recherche ont disparu"

    for capture in captures:
        html = capture.read_text(encoding="utf-8")
        for nom, motif in (
            ("e-mail", r"[\w.+-]+@[\w-]+\.[\w.]+"),
            ("photo de profil", r"lh\d\.googleusercontent\.com/[\w\-/=]+"),
            ("jeton de session", r"(?i)\b(?:SAPISID|APISID|SSID|HSID)\b"),
            ("jeton xsrf", r'"(?:at|xsrf|FdrFJe|SNlM0e)"\s*:\s*"[^"]{10,}"'),
            ("identifiant de compte", r"(?i)authuser|gaia|obfuscated"),
        ):
            assert not re.search(motif, html), f"{nom} dans {capture.name}"


# ------------------------------- LA LIGNE QUI S'ARRÊTE AVANT LA DESTINATION
#
# MESURÉ le 2026-11-07 sur `recherche_regime_riche.html`, la page que la
# PRODUCTION reçoit : 4 lignes sur 10 s'arrêtent à ORY-MAD alors que la
# recherche va à LIM — dont `ORY-MAD IB576`, l'amorce exacte que le run du
# 2026-11-06 n'a pas su résoudre.
#
# Trois d'entre elles ont une cellule d'escale VIDE, donc la première règle
# (`len(segments) <= len(escales)`) les prenait pour des vols directs et n'en
# comptait qu'une. Une ligne tronquée dont l'escale est illisible est
# pourtant le cas le plus trompeur, pas un cas limite.

def test_une_ligne_arretee_a_l_escale_est_tronquee_MEME_sans_escale_lue():
    """Le défaut que la première règle laissait passer.

    `ORY-MAD IB576` avec une cellule d'escale vide a exactement la forme
    d'un vol direct. Ce qui la trahit n'est pas le compte des escales, c'est
    qu'elle n'atteint pas LIM — et la page le dit, puisque ses chaînes
    complètes y arrivent toutes.
    """
    assert lignes_tronquees(_lire("recherche_regime_riche.html")) == 4


def test_un_vol_direct_qui_ATTEINT_la_destination_n_est_pas_tronque():
    """`google_flights_chains.html` porte `CDG-LIM AF500`, un direct réel.

    La règle par destination le traite par construction, là où la règle par
    escales devait l'exclure à la main. Un direct compté ferait recharger
    presque toutes les pages, puisque presque toutes en portent un.
    """
    assert lignes_tronquees(_lire("google_flights_chains.html")) == 0


def test_sans_blob_on_se_replie_sur_la_comparaison_des_escales():
    """`google_flights_segments.html` ne porte aucun blob `ds:1`, donc aucune
    destination n'en est dérivable. Le repli doit rester franc : ses deux
    lignes à escale sont tronquées, et la page mérite un rechargement."""
    assert lignes_tronquees(_lire("google_flights_segments.html")) == 2


# ------------------------------------------------------ LE JETON OTA, MESURÉ

def _prix_des_resultats(html: str) -> list[int]:
    import re

    from selectolax.lexbor import LexborHTMLParser

    prix = []
    for section in LexborHTMLParser(html).css(
            'div[jsname="IWWDBc"], div[jsname="YdtKid"]'):
        for li in section.css("ul.Rk10dc li"):
            t = re.findall(r"€\s?([\d,]+)", li.text() or "")
            if t:
                prix.append(int(t[0].replace(",", "")))
    return sorted(prix)


def test_le_jeton_OTA_est_ce_qui_change_les_prix():
    """Les deux régimes, même URL, même instant (2026-11-07, ORY→LIM).

    MESURÉ : sans jeton, 18 vols à partir de 897 € ; avec jeton et session,
    10 vols à partir de 701 €. Le jeton RESSERRE la liste et DÉCOUVRE les
    prix d'agence — c'est tout l'enjeu de `JETON_PRIX_OTA`, et sans ces deux
    captures il n'était vérifiable que contre le site vivant, ce que le
    budget de charge interdit.
    """
    pauvre = _prix_des_resultats(_lire("recherche_regime_pauvre.html"))
    riche = _prix_des_resultats(_lire("recherche_regime_riche.html"))

    assert len(pauvre) == 18 and len(riche) == 10, "le jeton resserre la liste"
    assert min(pauvre) == 897
    assert min(riche) == 701
    assert min(riche) < min(pauvre), "et il découvre un prix que l'autre ignore"


def test_la_session_SEULE_ne_change_aucun_prix():
    """« Les deux ensemble, ou rien » — mesuré, et c'est la moitié qui comptait.

    `recherche_chaines_completes.html` est la MÊME URL au MÊME moment, prise
    par le transport des panneaux : session ouverte, mais sans jeton. Ses
    prix sont ceux de l'anonyme, à l'unité près. La session seule n'achète
    rien ; c'est le jeton qui travaille, et il a besoin d'elle.
    """
    anonyme = _prix_des_resultats(_lire("recherche_regime_pauvre.html"))
    session_sans_jeton = _prix_des_resultats(
        _lire("recherche_chaines_completes.html"))
    assert session_sans_jeton == anonyme


# ------------------------------------ LE RECHARGEMENT QUI NE GAGNE RIEN
#
# MESURÉ le 2026-11-07 : la capture du régime riche est passée par le
# transport de production, donc par `page_appariee`. Elle a rechargé, la
# seconde réponse n'était pas meilleure, la première a été gardée — et RIEN
# n'a été dit, parce que le message ne sortait que sur un gain. Une page
# dépensée en silence sur un compte déjà bridé une fois par le volume.

async def test_un_rechargement_qui_GAGNE_est_compte_comme_tente():
    await page_appariee("<t>", relire=Relecture("<ok>"),
                        compter={"<t>": 3, "<ok>": 0}.__getitem__)
    assert ffp.rechargements_tentes() == 1
    assert ffp.rechargements_sans_gain() == 0


async def test_un_rechargement_SANS_GAIN_ne_disparait_PAS(capsys):
    """Le défaut : un gain se voyait, une dépense inutile non.

    C'est l'inverse de ce qu'il faut. Un gain est une bonne nouvelle ; une
    page dépensée pour rien est un coût, et c'est le coût qui doit remonter.
    """
    await page_appariee("<t>", relire=Relecture("<pareil>"),
                        compter={"<t>": 4, "<pareil>": 4}.__getitem__)
    assert ffp.rechargements_tentes() == 1
    assert ffp.rechargements_sans_gain() == 1
    assert "recherche:rechargement-sans-gain" in capsys.readouterr().out


async def test_une_page_complete_ne_compte_AUCUN_rechargement():
    await page_appariee("<ok>", relire=Relecture(), compter=lambda _: 0)
    assert ffp.rechargements_tentes() == 0
    assert ffp.rechargements_sans_gain() == 0


async def test_une_relecture_PIRE_compte_aussi_comme_sans_gain():
    """Pire que la première est un cas de « sans gain », pas un cas à part :
    ce qui se compte est la PAGE dépensée, et elle l'est pareillement."""
    await page_appariee("<p>", relire=Relecture("<pire>"),
                        compter={"<p>": 1, "<pire>": 5}.__getitem__)
    assert ffp.rechargements_sans_gain() == 1


async def test_un_rattrapage_REUSSI_ne_rend_pas_muets_les_echecs_suivants(capsys):
    """Deux drapeaux, et non un partagé.

    Avec un seul, le premier rechargement RÉUSSI consommerait l'annonce, et
    toutes les pages dépensées pour rien ensuite seraient muettes — le
    défaut qu'on répare ici, simplement déplacé d'un cran. Un run commence
    rarement par son échec.
    """
    await page_appariee("<a>", relire=Relecture("<ok>"),
                        compter={"<a>": 3, "<ok>": 0}.__getitem__)
    assert "recherche:rechargee" in capsys.readouterr().out, "le gain parle"

    await page_appariee("<b>", relire=Relecture("<pareil>"),
                        compter={"<b>": 2, "<pareil>": 2}.__getitem__)
    assert "recherche:rechargement-sans-gain" in capsys.readouterr().out, (
        "et l'échec qui SUIT un gain doit parler aussi")
