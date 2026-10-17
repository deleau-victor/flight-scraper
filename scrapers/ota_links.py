"""Les liens de réservation vendeur, capturés par clic.

Sondé le 2026-10-17 : le lien n'existe NULLE PART avant le clic — zéro
`href`, zéro `data-url`, zéro `action` dans les lignes de vendeur. Il est
construit par JavaScript au clic et ouvert dans un onglet, puis résolu en
deux sauts :

    https://www.google.com/travel/clk/f?t=<jeton>
          ↓
    https://www.plusultra.com/es-es/booking/select/?adt1&…

Le jeton du premier saut est lié à la SESSION de la page : rejoué à froid,
il rend un 404 — vérifié par le propriétaire. Seul le second saut est un
lien utilisable.

Le clic est injecté (`cliquer`), donc toute cette logique se teste sans
navigateur. C'est la même couture que `fetch` ailleurs dans ce dépôt.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass(frozen=True)
class LienVendeur:
    """Un lien de réservation, et QUAND il a été capturé.

    L'horodatage n'est pas décoratif : on ne sait pas combien de temps un
    lien reste valide, et prétendre le contraire exposerait l'utilisateur
    à un lien mort présenté comme sûr. L'interface pourra dire « capturé
    il y a N heures » et le laisser juger.
    """
    vendeur: str
    url: str
    capture_le: str


def _est_vendeur(url: str) -> bool:
    """Un lien resté chez Google n'est pas un lien vendeur.

    Le premier saut (`travel/clk/f?t=…`) RESSEMBLE à un lien et n'en est
    pas un : son jeton est lié à la session de la page. Le retenir
    donnerait un lien mort présenté comme valide — pire qu'une absence de
    lien, parce que l'utilisateur ne saurait pas qu'il doit chercher
    ailleurs.
    """
    if not url:
        return False
    decoupe = urlparse(url)
    if decoupe.scheme not in ("http", "https") or not decoupe.netloc:
        return False
    return not decoupe.netloc.endswith("google.com")


async def capturer_liens(
    page, *, cliquer, maintenant,
) -> tuple[list[LienVendeur], list[str]]:
    """Un lien par vendeur du panneau, avec son instant de capture.

    `cliquer(index)` rend l'URL finale atteinte, ou `None` si aucun onglet
    ne s'est ouvert. Une panne sur un vendeur ne retire QUE son lien : un
    lien est additif, et aucune panne de clic ne doit coûter une offre.
    """
    vendeurs = await page.vendeurs()
    liens: list[LienVendeur] = []
    avertissements: list[str] = []
    for i, vendeur in enumerate(vendeurs):
        try:
            url = await cliquer(i)
        except Exception as exc:
            avertissements.append(
                f"lien:irrecuperable {vendeur} ({type(exc).__name__})")
            continue
        if not _est_vendeur(url):
            avertissements.append(
                f"lien:irrecuperable {vendeur} — aucune destination hors Google")
            continue
        liens.append(LienVendeur(vendeur, url, maintenant()))
    return liens, avertissements


#: Séparateurs du champ sérialisé. Les deux parties encodées en
#: percent-encoding ne peuvent pas les contenir, ce qui rend la découpe
#: sûre : un nom de vendeur comme « Last Minute | Travel » existe, et un
#: séparateur nu couperait le champ au mauvais endroit — l'URL
#: atterrirait chez le mauvais vendeur, ce qui est pire que pas de lien.
_SEP_CHAMP = ";"
_SEP_PARTIE = "|"


def format_liens(liens) -> str:
    """Sérialise pour le CSV : `vendeur|url|horodatage`, séparés par `;`.

    Vendeur ET url sont percent-encodés : les URL d'OTA portent des
    paramètres qui peuvent contenir n'importe quel caractère.
    """
    from urllib.parse import quote

    return _SEP_CHAMP.join(
        _SEP_PARTIE.join((quote(l.vendeur, safe=""),
                          quote(l.url, safe=""),
                          l.capture_le))
        for l in liens)


def parse_liens(champ: str) -> tuple[LienVendeur, ...]:
    """Inverse de `format_liens`. Un champ vide rend un tuple vide.

    Un morceau abîmé est IGNORÉ, jamais une exception : un champ tronqué
    par un CSV mal écrit ne doit pas emporter la lecture de l'offre
    entière.
    """
    from urllib.parse import unquote

    if not champ:
        return ()
    out = []
    for morceau in champ.split(_SEP_CHAMP):
        parties = morceau.split(_SEP_PARTIE)
        if len(parties) != 3:
            continue
        vendeur, url, quand = parties
        out.append(LienVendeur(unquote(vendeur), unquote(url), quand))
    return tuple(out)


async def cliquer_playwright(page, index: int, *, delai_ms: int = 6000):
    """Clique la ligne `index` et rend l'URL hors Google atteinte.

    On laisse la redirection de Google se dérouler et on INTERROMPT avant
    d'entrer chez l'OTA : on veut l'adresse, pas la page. Sondé le
    2026-10-17, la chaîne fait deux sauts et le second est le lien utile.

    Rend `None` si aucun onglet ne s'ouvre ou si rien ne sort de chez
    Google — l'appelant en fait un `lien:irrecuperable`, jamais une panne.
    """
    atteintes: list[str] = []

    async def route(r):
        url = r.request.url
        if r.request.is_navigation_request():
            atteintes.append(url)
        if urlparse(url).netloc.endswith("google.com"):
            await r.continue_()
        else:
            # On n'entre pas chez le vendeur : on veut son adresse, pas sa
            # page. Charger coûterait des secondes par vendeur, et des
            # centaines sur un run.
            await r.abort()

    await page.context.route("**/*", route)
    try:
        ligne = page.locator("div.gN1nAc").nth(index)
        await ligne.locator("a, button, [role='button']").first.click(
            timeout=delai_ms)
        await page.wait_for_timeout(delai_ms // 2)
    finally:
        await page.context.unroute("**/*", route)

    for url in reversed(atteintes):
        if _est_vendeur(url):
            return url
    return None


async def capturer_pour_url(
    url: str, *, ouvrir, cliquer, maintenant,
) -> tuple[list[LienVendeur], list[str]]:
    """Capture les liens d'un panneau en ouvrant SA PROPRE page.

    La spec justifiait l'économie du mécanisme en supposant que la passe
    d'enrichissement laissait sa page ouverte. C'est faux :
    `fetch_html_async` ferme son contexte dès qu'il a rendu le HTML, et la
    page n'existe plus au moment où l'on voudrait cliquer.

    Capturer les liens coûte donc **un chargement de page en plus par
    offre**, pas seulement des clics. C'est exactement ce que la spec
    avait écarté sous le nom de « passe séparée » — mais elle l'écartait
    au motif que la page survivait, ce qui n'est pas le cas.

    Un échec de chargement ne coûte que les liens : l'offre garde son
    prix et son classement.
    """
    try:
        page = await ouvrir(url)
    except Exception as exc:
        return [], [f"lien:irrecuperable — panneau injoignable "
                    f"({type(exc).__name__})"]
    return await capturer_liens(
        page, cliquer=lambda i: cliquer(page, i), maintenant=maintenant)
