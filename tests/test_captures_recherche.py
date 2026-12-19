"""Les captures réelles de pages de recherche, et ce qu'elles prouvent.

Trois pages, MÊME URL (ORY→LIM 2027-04-29 / retour 2027-05-21) et même
instant (2026-11-07), dans les trois régimes possibles :

  * `recherche_regime_pauvre.html`     — anonyme, sans jeton
  * `recherche_chaines_completes.html` — session ouverte, SANS jeton
  * `recherche_regime_riche.html`      — session + jeton, ce que la
                                         production reçoit

Elles rendent vérifiable SANS RÉSEAU ce que seul le site vivant disait, sur
un compte déjà bridé une fois par le volume.

Réduites à ce que les lecteurs consomment (blob `ds:1` + sections de
résultats, ~10 % de l'original) après vérification que les lecteurs rendent
une sortie identique à celle de la page entière, puis lavées, puis la même
équivalence revérifiée — un gommage qui change une sortie aurait touché du
porteur.
"""

from pathlib import Path

import fast_flights_patch as ffp
from scrapers import booking_panel as bp

FIXTURES = Path(__file__).parent / "fixtures"


def _lire(nom: str) -> str:
    return (FIXTURES / nom).read_text(encoding="utf-8")


def _lignes_incompletes(html: str) -> int:
    """Combien de lignes affichées n'atteignent PAS la destination cherchée.

    Le prédicat vit dans le test et non en production : depuis que
    `parse_segment_refs` lit la chaîne entière, plus rien n'a besoin d'en
    décider quoi que ce soit. Le garder ici garde la GARDE sans garder du
    code que personne n'appelle.

    La destination se déduit de la page — les chaînes complètes finissent
    toutes au même aéroport — et le vol direct est traité par construction :
    il l'atteint, donc il n'est pas compté.
    """
    segments = ffp.extract_segments_from_html(html, compter=False)
    arrivees = {c[-1].to_iata for c in bp.parse_segment_index(html).refs.values() if c}
    if len(arrivees) != 1:  # page sans blob : on déduit des lignes elles-mêmes
        arrivees = {s[-1].to_iata for s in segments if s}
    if len(arrivees) != 1:
        return 0
    arrivee = arrivees.pop()
    return sum(1 for s in segments if not s or s[-1].to_iata != arrivee)


# --------------------------------- LA GARDE CONTRE LA FAUSSE PRÉMISSE

def test_AUCUNE_page_reelle_ne_montre_de_ligne_tronquee():
    """La garde du correctif de lecture du 2026-11-07, sur les cinq captures.

    `parse_segment_refs` ne lisait que le PREMIER segment du paramètre
    `itinerary=`, parce que seul lui porte le préfixe que le motif exigeait.
    De cette limite inventée découlait tout un sous-système : le blob `ds:1`,
    `resoudre_chaine`, l'étiquette `not-pinnable`, un filet de résolution à
    trois chargements par récupération, et un rechargement de recherche.

    Ce test mord si quelqu'un refait `search()` là où il faut tout lire : la
    page riche repasserait à 4 lignes tronquées, celle sans blob à 2.
    """
    pages = sorted(FIXTURES.glob("recherche_*.html")) + [
        FIXTURES / "google_flights_chains.html",
        FIXTURES / "google_flights_segments.html",
    ]
    # HUIT : six captures de page plus `recherche_operant_tiers.html` et
    # `recherche_business.html`, réduites au seul blob `ds:1` — elles n'ont
    # donc aucune ligne, et zéro tronquée y est vrai trivialement. Le compte
    # est épinglé pour qu'une fixture supprimée par accident fasse tomber la
    # garde plutôt que de la vider en silence.
    assert len(pages) == 8, [p.name for p in pages]
    incompletes = {p.name: _lignes_incompletes(p.read_text(encoding="utf-8"))
                   for p in pages}
    assert incompletes == {p.name: 0 for p in pages}, incompletes


def test_la_page_du_lendemain_resout_ses_DIX_SEPT_lignes():
    """Le contre-exemple du défaut, figé.

    Le run du 2026-11-06 a perdu une offre sur CETTE route à CETTE date en
    `not-pinnable`. La page du lendemain résout tout — et on sait maintenant
    que la veille non plus Google n'était en cause.
    """
    html = _lire("recherche_chaines_completes.html")
    assert len(ffp.extract_segments_from_html(html, compter=False)) == 17
    assert _lignes_incompletes(html) == 0


def test_la_chaine_LUE_PAR_UN_HUMAIN_est_bien_celle_qu_on_extrait():
    """Vérité terrain, et la seule du dépôt qui vienne d'un œil.

    Le propriétaire a lu sur cette page, capture d'écran à l'appui :
    ORY→MAD en `IB 570`, puis MAD→LIM en `IB 125`.
    """
    index = bp.parse_segment_index(_lire("recherche_chaines_completes.html"))
    par_numeros = {tuple(f"{s.carrier}{s.number}" for s in c): c
                   for c in index.refs.values()}
    assert ("IB570", "IB125") in par_numeros, sorted(par_numeros)

    chaine = par_numeros[("IB570", "IB125")]
    assert (chaine[0].from_iata, chaine[0].to_iata) == ("ORY", "MAD")
    assert (chaine[-1].from_iata, chaine[-1].to_iata) == ("MAD", "LIM")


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
    """MESURÉ : sans jeton, 18 vols à partir de 897 € ; avec jeton et
    session, 10 vols à partir de 701 €. Le jeton RESSERRE la liste et
    DÉCOUVRE les prix d'agence."""
    pauvre = _prix_des_resultats(_lire("recherche_regime_pauvre.html"))
    riche = _prix_des_resultats(_lire("recherche_regime_riche.html"))

    assert len(pauvre) == 18 and len(riche) == 10, "le jeton resserre la liste"
    assert min(pauvre) == 897
    assert min(riche) == 701
    assert min(riche) < min(pauvre), "et il découvre un prix que l'autre ignore"


def test_la_session_SEULE_ne_change_aucun_prix():
    """« Les deux ensemble, ou rien » — et c'est la moitié qui comptait.

    Même URL, même moment, session ouverte mais sans jeton : les prix sont
    ceux de l'anonyme à l'unité près. La session seule n'achète rien.
    """
    anonyme = _prix_des_resultats(_lire("recherche_regime_pauvre.html"))
    session_sans_jeton = _prix_des_resultats(
        _lire("recherche_chaines_completes.html"))
    assert session_sans_jeton == anonyme


# ------------------------------------------- LA GARDE SUR LES DONNÉES PERSONNELLES

def test_aucune_capture_ne_porte_de_donnee_personnelle():
    """Une page authentifiée porte le nom et l'adresse de son propriétaire —
    MESURÉ sur l'original : 11 fois le prénom, 7 fois l'e-mail, 3 URL de
    photo de profil. `tests/fixtures/` part dans git, publiquement.

    Elle itère un répertoire plutôt qu'une liste écrite à la main, pour
    couvrir aussi les captures qu'on ajoutera.
    """
    import re

    captures = sorted(FIXTURES.glob("recherche_*.html"))
    assert len(captures) >= 3, "les captures de recherche ont disparu"
    # Les panneaux capturés SOUS SESSION (2026-11-30) : le riche est une page
    # authentifiée réduite, le captcha imprime l'IP du demandeur en clair.
    captures += [FIXTURES / "booking_panel_riche.html",
                 FIXTURES / "booking_panel_captcha.html"]

    for capture in captures:
        html = capture.read_text(encoding="utf-8")
        for nom, motif in (
            ("e-mail", r"[\w.+-]+@[\w-]+\.[\w.]+"),
            ("photo de profil", r"lh\d\.googleusercontent\.com/[\w\-/=]+"),
            ("jeton de session", r"(?i)\b(?:SAPISID|APISID|SSID|HSID)\b"),
            ("jeton xsrf", r'"(?:at|xsrf|FdrFJe|SNlM0e)"\s*:\s*"[^"]{10,}"'),
            ("identifiant de compte", r"(?i)authuser|gaia|obfuscated"),
            # 2001:db8::/32 est le préfixe RÉSERVÉ à la documentation.
            ("adresse IP", r"IP address:\s*(?!2001:db8::)\S+"),
        ):
            assert not re.search(motif, html), f"{nom} dans {capture.name}"
