"""Réseau de vols directs d'un aéroport, lu depuis Wikipédia et Wikidata.

Ce module ne fait que de l'acquisition : il produit des `DirectRoute` et ne
décide rien. La logique d'écart et de classement vit dans `hub_discovery.py`.

Chaîne de résolution (vérifiée le 2026-10-07) :
    IATA  → Wikidata haswbstatement:P238=<code>  → QID
    QID   → wbgetentities sitelinks enwiki       → titre d'article
    titre → MediaWiki action=parse prop=text     → HTML de la table
    titres de destination → pageprops + P238     → codes IATA
"""

import re
from dataclasses import dataclass
from urllib.parse import unquote


@dataclass(frozen=True)
class DirectRoute:
    """Une liaison directe depuis une passerelle vers la destination étudiée."""
    carrier: str        # "Plus Ultra Líneas Aéreas"
    gateway: str        # "MAD"
    seasonal: bool


# Le marqueur saisonnier est balisé <b>Seasonal:</b> dans le HTML de la cellule
# (vérifié : 2 lignes sur 33 dans la table LIM). Tout ce qui suit est saisonnier.
_SEASONAL_SPLIT_RE = re.compile(r"<b>\s*Seasonal\s*:?\s*</b>", re.IGNORECASE)


def _titles_from_fragment(fragment_html: str) -> list[str]:
    """Titres d'articles des liens de destination d'un fragment de cellule.

    Ne garde que les `/wiki/...` sans `:` — exclut les `#cite_note-N` des
    références et les liens d'espace de noms (File:, Help:...).
    """
    titles = []
    for href in re.findall(r'href="([^"]+)"', fragment_html):
        if not href.startswith("/wiki/"):
            continue
        title = unquote(href[len("/wiki/"):]).replace("_", " ")
        if ":" in title:
            continue
        titles.append(title)
    return titles


def parse_destinations_table(html: str) -> list[tuple[str, str, bool]]:
    """Lignes `(compagnie, titre d'article de destination, saisonnier)`.

    `html` est le fragment `<table class="wikitable">` de la section
    « Airlines and destinations ». Rend une liste plate : une entrée par
    couple (compagnie, destination).
    """
    from selectolax.lexbor import LexborHTMLParser

    table = LexborHTMLParser(html).css_first("table")
    if table is None:
        # Aucune dégradation silencieuse (contrainte globale du projet) : un
        # fragment sans <table> n'est pas une table vide légitime, c'est un
        # signal perdu — l'appelant doit pouvoir le voir.
        print("⚠️  Aucune <table> trouvée dans le fragment HTML fourni : "
              "réseau de destinations vide.")
        return []

    out: list[tuple[str, str, bool]] = []
    for row in table.css("tr")[1:]:
        cells = row.css("td, th")
        if len(cells) < 2:
            continue
        carrier = cells[0].text(strip=True)
        if not carrier:
            continue
        inner = cells[1].html or ""
        parts = _SEASONAL_SPLIT_RE.split(inner)
        for index, part in enumerate(parts):
            seasonal = index > 0
            for title in _titles_from_fragment(part):
                out.append((carrier, title, seasonal))
    return out
