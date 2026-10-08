"""Réseau de vols directs d'un aéroport, lu depuis Wikipédia et Wikidata.

Ce module ne fait que de l'acquisition : il produit des `DirectRoute` et ne
décide rien. La logique d'écart et de classement vit dans `hub_discovery.py`.

Chaîne de résolution (vérifiée le 2026-10-07) :
    IATA  → Wikidata haswbstatement:P238=<code>  → QID
    QID   → wbgetentities sitelinks enwiki       → titre d'article
    titre → MediaWiki action=parse prop=text     → HTML de la table
    titres de destination → pageprops + P238     → codes IATA
"""

import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from urllib.parse import unquote


@dataclass(frozen=True)
class DirectRoute:
    """Une liaison directe depuis une passerelle vers la destination étudiée."""
    carrier: str        # "Plus Ultra Líneas Aéreas"
    gateway: str        # "MAD"
    seasonal: bool
    country: str = ""   # QID Wikidata du pays de la passerelle, "" si inconnu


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


# Wikimedia renvoie 403 sans User-Agent descriptif. Vérifié le 2026-10-07.
WIKI_UA = "flight-scraper/0.1 (projet personnel; comparateur de vols)"

_WIKIDATA_HOST = "www.wikidata.org"
_BATCH_SIZE = 50          # limite de l'API pour titles= et ids=
_HTTP_TIMEOUT_S = 30


def wiki_api_get(host: str, params: dict) -> dict:
    """GET sur une API MediaWiki/Wikidata. Transport par défaut, injectable."""
    url = f"https://{host}/w/api.php?" + urllib.parse.urlencode(
        {**params, "format": "json", "formatversion": "2"}
    )
    req = urllib.request.Request(url, headers={"User-Agent": WIKI_UA})
    with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT_S) as resp:
        return json.load(resp)


def _batches(items: list, size: int = _BATCH_SIZE):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def resolve_airport_article(iata: str, *, fetch=wiki_api_get) -> str | None:
    """Titre de l'article Wikipédia (en) de l'aéroport de code `iata`."""
    search_result = fetch(_WIKIDATA_HOST, {
        "action": "query", "list": "search",
        "srsearch": f"haswbstatement:P238={iata}", "srlimit": "1",
    })
    hits = (search_result.get("query") or {}).get("search") or []
    if not hits:
        return None
    qid = hits[0]["title"]

    entities = fetch(_WIKIDATA_HOST, {
        "action": "wbgetentities", "ids": qid,
        "props": "sitelinks", "sitefilter": "enwiki",
    })
    sitelinks = ((entities.get("entities") or {}).get(qid) or {}).get("sitelinks") or {}
    title = (sitelinks.get("enwiki") or {}).get("title")
    return title or None


def resolve_titles_to_iata(
    titles: list[str], *, fetch=wiki_api_get, lang: str = "en",
) -> dict[str, tuple[str, str]]:
    """`{titre d'origine: (code IATA, QID du pays)}` pour les titres qui résolvent.

    Le pays vient de la revendication `P17`, présente dans la même réponse
    `wbgetentities` que `P238` — aucune requête supplémentaire. Il sert à écarter
    les passerelles situées dans le pays de la destination, qui ne peuvent pas
    être des hubs self-transfer.

    `redirects=1` est obligatoire : les variantes de titre (trait d'union vs
    tiret demi-cadratin pour Madrid-Barajas) doivent converger, sinon une même
    passerelle compte deux fois. Les titres sans P238 sont simplement absents
    du résultat ; un P17 manquant donne `""`, pas une exception.
    """
    if not titles:
        return {}

    host = f"{lang}.wikipedia.org"
    unique = list(dict.fromkeys(titles))
    aliases: dict[str, str] = {}        # titre demandé -> titre canonique
    canonical_to_qid: dict[str, str] = {}

    for batch in _batches(unique):
        response = fetch(host, {
            "action": "query", "prop": "pageprops",
            "ppprop": "wikibase_item", "titles": "|".join(batch),
            "redirects": "1",
        })
        query = response.get("query") or {}
        for step in ("normalized", "redirects"):
            for item in query.get(step) or []:
                aliases[item["from"]] = item["to"]
        for page in query.get("pages") or []:
            qid = (page.get("pageprops") or {}).get("wikibase_item")
            if qid:
                canonical_to_qid[page["title"]] = qid

    qid_to_iata: dict[str, tuple[str, str]] = {}
    for batch in _batches(sorted(set(canonical_to_qid.values()))):
        response = fetch(_WIKIDATA_HOST, {
            "action": "wbgetentities", "ids": "|".join(batch), "props": "claims",
        })
        for qid, entity in (response.get("entities") or {}).items():
            claims = (entity.get("claims") or {})
            iata_claims = claims.get("P238") or []
            if not iata_claims:
                continue
            try:
                iata = iata_claims[0]["mainsnak"]["datavalue"]["value"]
            except (KeyError, TypeError):
                continue
            # P17 est optionnel : une entité sans pays rend "" plutôt que de lever.
            country = ""
            country_claims = claims.get("P17") or []
            if country_claims:
                try:
                    country = country_claims[0]["mainsnak"]["datavalue"]["value"]["id"]
                except (KeyError, TypeError):
                    country = ""
            qid_to_iata[qid] = (iata, country)

    out: dict[str, tuple[str, str]] = {}
    for title in unique:
        # Suivre la chaîne normalized → redirects (2 sauts suffisent en pratique)
        canonical = title
        for _ in range(2):
            canonical = aliases.get(canonical, canonical)
        resolved = qid_to_iata.get(canonical_to_qid.get(canonical, ""))
        if resolved:
            out[title] = resolved
    return out


def fetch_destination_network(
    iata: str, *, fetch=wiki_api_get, lang: str = "en",
) -> tuple[list[DirectRoute], int, str]:
    """`(routes directes vers `iata`, nombre de destinations distinctes non
    résolues, QID du pays de la destination)`.

    Le deuxième membre alimente l'affichage : une destination non résolue est un
    signal perdu, il doit être visible. Compté par destination distincte, pas
    par ligne (compagnie, destination) — une même destination desservie par
    deux compagnies et non résolue par les deux ne doit compter qu'une fois,
    sinon le compte affiché surestime le nombre de destinations réellement
    perdues. Le troisième permet d'écarter les passerelles du même pays que
    la destination.
    """
    article = resolve_airport_article(iata, fetch=fetch)
    if article is None:
        # Aucune dégradation silencieuse : un code IATA sans article résolu
        # n'est pas un aéroport sans destinations, c'est un signal perdu —
        # sinon indiscernable d'un ([], 0, "") légitime pour l'appelant.
        print(f"⚠️  Aucun article Wikipédia résolu pour le code IATA {iata} : "
              "réseau de destinations introuvable.")
        return [], 0, ""

    page = fetch(f"{lang}.wikipedia.org", {
        "action": "parse", "page": article, "prop": "text",
    })
    html = (page.get("parse") or {}).get("text") or ""
    rows = parse_destinations_table(_destinations_table(html))

    titles = [title for _, title, _ in rows]
    title_to_iata = resolve_titles_to_iata(
        titles + [article], fetch=fetch, lang=lang,
    )
    destination_country = title_to_iata.get(article, ("", ""))[1]

    routes: list[DirectRoute] = []
    unresolved_titles: set[str] = set()
    for carrier, title, seasonal in rows:
        resolved = title_to_iata.get(title)
        if resolved is None:
            unresolved_titles.add(title)
            continue
        gateway, country = resolved
        if gateway == iata:        # la destination elle-même, pas une passerelle
            continue
        routes.append(DirectRoute(
            carrier=carrier, gateway=gateway, seasonal=seasonal, country=country,
        ))
    return routes, len(unresolved_titles), destination_country


def _destinations_table(html: str) -> str:
    """Isole la `table.wikitable` d'en-têtes « Airlines » + « Destinations ».

    Un article d'aéroport en contient plusieurs (trafic annuel, classement des
    liaisons). Rend une chaîne vide si aucune ne correspond.
    """
    from selectolax.lexbor import LexborHTMLParser

    for table in LexborHTMLParser(html).css("table.wikitable"):
        headers = [th.text(strip=True).lower() for th in table.css("tr th")][:3]
        if any("airline" in h for h in headers) and any(
            "destination" in h for h in headers
        ):
            return table.html or ""
    return ""
