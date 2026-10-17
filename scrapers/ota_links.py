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
