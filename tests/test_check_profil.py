"""La fraîcheur du profil ne doit plus être silencieuse.

Le registre du 2026-10-10 la nomme « le risque résiduel, et il est
silencieux ». Le 2026-10-17 il a coûté un run entier : 161 panneaux
appauvris sur 161 lectures, 100 % des offres étiquetées `degraded:`, et
quatre diagnostics successifs avant d'en trouver la cause.
"""

from check_profil import Verdict, juger


def test_une_redirection_vers_accounts_dit_expiree():
    """La vérification prescrite par le registre : si l'URL finale porte
    `accounts.google.com`, la session est morte."""
    v = juger("https://accounts.google.com/v3/signin/accountchooser",
              webdriver=False)
    assert v.session_vivante is False
    assert "EXPIRÉE" in v.resume


def test_rester_sur_myaccount_dit_valide():
    v = juger("https://myaccount.google.com/", webdriver=False)
    assert v.session_vivante is True


def test_le_drapeau_d_automatisation_est_jugé_aussi():
    """Les 13 vendeurs exigent une INTERACTION : loggé ET non-automatisé.
    Un verdict qui ne regarderait que la session laisserait passer l'autre
    moitié — et c'est exactement l'erreur qui a coûté une journée le
    2026-10-10."""
    v = juger("https://myaccount.google.com/", webdriver=True)
    assert v.session_vivante is True
    assert v.furtif_actif is False
    assert not v.pret, "loggé mais automatisé : Google sert 4 vendeurs"


def test_les_deux_facteurs_reunis_donnent_pret():
    v = juger("https://myaccount.google.com/", webdriver=False)
    assert v.pret


def test_le_resume_nomme_le_remede_quand_la_session_est_morte():
    """Un diagnostic sans remède fait rouvrir la même enquête."""
    v = juger("https://accounts.google.com/signin", webdriver=False)
    assert "ff-profil" in v.resume or "profil" in v.resume.lower()


def test_une_url_inattendue_ne_conclut_pas_a_la_validite():
    """Prudence : seule `myaccount.google.com` atteste la session. Une
    redirection ailleurs — captcha, interstitiel, panne — ne doit pas se
    lire comme un succès."""
    v = juger("https://www.google.com/sorry/index", webdriver=False)
    assert v.session_vivante is False


# ════════ le compte de vendeurs entre dans le verdict ════════
#
# Le 2026-10-18 au soir, le propriétaire était CONNECTÉ dans son propre
# navigateur, non automatisé, et ne voyait plus que 2-4 vendeurs au lieu
# de 13. La règle du 2026-10-10 — « loggé × non-automatisé = 13 » — ne
# tenait plus. Session valide et panneau pauvre peuvent donc coexister :
# un contrôle qui ne regarderait que la session dirait « tout va bien ».


def test_une_session_valide_avec_un_panneau_pauvre_n_est_PAS_prete():
    v = juger("https://myaccount.google.com/", webdriver=False, vendeurs=3)
    assert v.session_vivante is True
    assert v.furtif_actif is True
    assert not v.pret, "3 vendeurs : le panneau est pauvre malgré la session"
    assert "3" in v.resume


def test_un_panneau_riche_avec_les_deux_facteurs_est_pret():
    v = juger("https://myaccount.google.com/", webdriver=False, vendeurs=11)
    assert v.pret
    assert "11" in v.resume


def test_sans_mesure_de_panneau_le_verdict_reste_celui_des_deux_facteurs():
    """Le mode rapide ne charge aucun panneau : il ne doit rien inventer
    sur un compte qu'il n'a pas mesuré."""
    v = juger("https://myaccount.google.com/", webdriver=False)
    assert v.pret
    assert v.vendeurs is None, "aucun panneau chargé, aucun compte mesuré"
    assert "attendus" in v.resume, (
        "le mode rapide annonce une ATTENTE, pas une mesure")


def test_le_resume_nomme_le_bridage_comme_cause_possible():
    """Un diagnostic sans cause plausible renvoie le propriétaire à
    l'enquête qu'on vient de faire."""
    v = juger("https://myaccount.google.com/", webdriver=False, vendeurs=2)
    assert "volume" in v.resume.lower() or "bridage" in v.resume.lower()


# ════════ l'itinéraire de contrôle vient du dernier classement ════════

def _offre_avec(segments, retour=""):
    """Une offre telle que `load_flights_from_csv` la construit."""
    from models import FlightOffer

    return FlightOffer(
        source="google_flights", depart_date="2027-04-27", depart_jour="Tue",
        retour_date="2027-05-24", retour_jour="Mon", nuits=25,
        from_airport="CDG", to_airport="LIM", prix_billet=700.0,
        prix_str="€700", compagnies="Iberia", escale="MAD", duree_min=1365,
        duree_fmt="22h45", nb_escales=1, segments=segments,
        segments_retour=retour,
    )


def test_l_itineraire_de_controle_vient_du_dernier_classement():
    """Un itinéraire codé en dur se périmerait : les dates passent, les
    vols disparaissent, et le contrôle finirait par mesurer sa propre
    obsolescence au lieu du compte de vendeurs."""
    from check_profil import legs_de_controle

    legs = legs_de_controle([
        _offre_avec("CDG-MAD-IB-590-20270427+MAD-LIM-AV-47-20270428",
                    "LIM-MAD-AV-48-20270524+MAD-CDG-IB-591-20270525"),
    ])
    assert legs is not None
    assert legs[0].from_iata == "CDG"
    assert len(legs[0].segments) == 2


def test_une_offre_sans_segments_est_passee(_=None):
    """Plutôt rien qu'un itinéraire inventé : le contrôle doit dire
    qu'il ne peut pas mesurer. Et il prend la PREMIÈRE épinglable, pas
    forcément la première tout court."""
    from check_profil import legs_de_controle

    assert legs_de_controle([_offre_avec("")]) is None
    assert legs_de_controle([]) is None

    legs = legs_de_controle([
        _offre_avec(""),
        _offre_avec("CDG-MAD-IB-590-20270427+MAD-LIM-AV-47-20270428",
                    "LIM-MAD-AV-48-20270524+MAD-CDG-IB-591-20270525"),
    ])
    assert legs is not None, "la seconde offre est épinglable"


# ════════ le GABARIT servi entre dans le verdict ════════
#
# Le 2026-11-06, `--panneau` a rendu « 2 vendeurs → cause la plus probable :
# un bridage lié au VOLUME → laisser reposer quelques heures ». Dix-neuf
# jours s'étaient écoulés depuis le 2026-10-18 sans qu'un run tourne, et le
# panneau rendait encore 2 vendeurs : le remède chiffré était faux.
#
# Deux causes se cachaient derrière un seul nombre, avec des remèdes
# OPPOSÉS : l'ancien gabarit (qui n'a jamais porté plus de ~4 vendeurs, et
# qui tombe ~20 % du temps avec une session saine) ou le gabarit riche
# rempli de 2 vendeurs (qui n'est pas ce tirage). Le discriminant était
# déjà calculé dans `booking_panel` et jeté une ligne trop tôt.


def test_le_gabarit_entre_dans_le_verdict():
    v = juger("https://myaccount.google.com/", webdriver=False, vendeurs=2,
              gabarit_pauvre=True)
    assert v.gabarit_pauvre is True


def test_le_gabarit_pauvre_est_nomme_et_le_tirage_avec():
    """Nommer l'ancien gabarit sans nommer le tirage ferait sur-lire une
    occurrence isolée — c'est 20 % des réponses sur une session saine."""
    v = juger("https://myaccount.google.com/", webdriver=False, vendeurs=2,
              gabarit_pauvre=True)
    assert "ancien gabarit" in v.resume.lower()
    assert "20" in v.resume, "le taux du tirage doit être chiffré"


def test_le_gabarit_pauvre_ne_prescrit_plus_une_attente_chiffree():
    """« laisser reposer quelques heures » a envoyé le propriétaire
    attendre dix-neuf jours. Un remède chiffré faux est pire que pas de
    remède : il ferme la question."""
    v = juger("https://myaccount.google.com/", webdriver=False, vendeurs=2,
              gabarit_pauvre=True)
    assert "heures" not in v.resume.lower()


def test_un_gabarit_riche_avec_peu_de_vendeurs_ecarte_le_tirage():
    """Le tirage à ~20 % porte sur le GABARIT. Un gabarit riche rempli de
    2 vendeurs n'en est donc pas un, et le bridage redevient l'hypothèse
    vivante — sur un seul échantillon."""
    v = juger("https://myaccount.google.com/", webdriver=False, vendeurs=2,
              gabarit_pauvre=False)
    assert "riche" in v.resume.lower()
    assert "volume" in v.resume.lower() or "bridage" in v.resume.lower()
    assert "tirage" in v.resume.lower(), (
        "le tirage doit être explicitement ÉCARTÉ, pas passé sous silence")
    assert "a servi l'ancien gabarit" not in v.resume.lower(), (
        "l'ancien gabarit n'a PAS été servi : ne pas l'affirmer")


def test_le_verdict_ne_deduit_plus_le_gabarit_du_compte():
    """L'ancien message AFFIRMAIT « le gabarit riche est servi » dès que le
    compte dépassait le seuil — une déduction, alors que le gabarit est
    désormais mesuré. Sur des données contradictoires elle mentirait."""
    v = juger("https://myaccount.google.com/", webdriver=False, vendeurs=11,
              gabarit_pauvre=True)
    assert "le gabarit riche est servi" not in v.resume.lower()


def test_sans_panneau_charge_aucun_gabarit_n_est_affirme():
    """Le mode rapide ne charge rien : il ne doit rien dire du gabarit."""
    v = juger("https://myaccount.google.com/", webdriver=False)
    assert v.gabarit_pauvre is None
    assert "gabarit" not in v.resume.lower()


# ════════ le CÂBLAGE : le gabarit sort bien du HTML du panneau ════════
#
# `_mesurer` n'était exercé par AUCUN test — seulement remplacé par une
# doublure dans `test_outils_proprietaire`. Mutation vérifiée le
# 2026-11-06 : remplacer `gabarit_pauvre_servi(html)` par `None` laissait
# les 1231 tests verts avec la fonctionnalité MORTE en production. C'est le
# motif qui a traversé cette branche — un test qui a l'air d'épingler un
# comportement et ne l'épingle pas.


class _CtxDePanneau:
    """Un contexte dont la page rend une capture de panneau fixée.

    Aucun réseau : `goto` n'ouvre rien, `content` rend la capture. L'URL
    reste sur myaccount, donc la session est jugée vivante et le verdict ne
    varie que sur le facteur mesuré ici — le gabarit.
    """

    def __init__(self, html):
        self._html = html

    async def new_page(self):
        html = self._html

        class Locator:
            @property
            def first(self):
                return self

            async def wait_for(self, **k):
                pass

        class Page:
            url = "https://myaccount.google.com/"

            async def goto(self, url, **k):
                pass

            async def wait_for_timeout(self, ms):
                pass

            async def evaluate(self, script):
                return False

            def locator(self, selector):
                return Locator()

            async def content(self):
                return html

        return Page()


def test_le_gabarit_du_verdict_est_derive_du_HTML_du_panneau():
    """Les DEUX gabarits dans le même test, et c'est voulu : un seul cas
    serait tué par une constante (`gabarit_pauvre = True`). Le couple exige
    que la valeur SORTE du HTML."""
    import asyncio
    import pathlib

    import check_profil
    from scrapers.booking_panel import TfsLeg

    legs = [TfsLeg(date="2027-04-28", from_iata="MAD", to_iata="LIM")]
    pauvre = (pathlib.Path(__file__).parent / "fixtures"
              / "booking_panel_vendors.html").read_text(encoding="utf-8")
    riche = pauvre.replace("UUyzUc", "AnvSgb")

    v_pauvre = asyncio.run(check_profil._mesurer(_CtxDePanneau(pauvre), legs))
    v_riche = asyncio.run(check_profil._mesurer(_CtxDePanneau(riche), legs))

    assert v_pauvre.gabarit_pauvre is True
    assert v_riche.gabarit_pauvre is False
    assert v_pauvre.vendeurs == v_riche.vendeurs, (
        "même contenu parsable : seul le marqueur de gabarit change")
    assert "ancien gabarit" in v_pauvre.resume.lower()


def _fixture(nom):
    import pathlib

    return (pathlib.Path(__file__).parent / "fixtures" / nom).read_text(
        encoding="utf-8")


def _mesurer_sur(html):
    import asyncio

    import check_profil
    from scrapers.booking_panel import TfsLeg

    legs = [TfsLeg(date="2027-04-28", from_iata="MAD", to_iata="LIM")]
    return asyncio.run(check_profil._mesurer(_CtxDePanneau(html), legs))


# ════════ le 2026-11-30 : un CAPTCHA lu comme « gabarit riche, 0 vendeur » ════
#
# Après trois semaines SANS run, `--panneau` a rendu « 0 vendeur(s) sur le
# gabarit RICHE → bridage lié au VOLUME ». La page servie était un reCAPTCHA
# « unusual traffic ». « Riche » se déduisait de l'ABSENCE du marqueur pauvre :
# toute page sans panneau devenait riche, et le remède nommé était faux.


def test_un_captcha_a_la_place_du_panneau_est_nomme_comme_tel():
    """La capture réelle du 2026-11-30, lavée. Casse si le captcha n'est pas
    détecté, OU si « riche » redevient l'absence du pauvre."""
    v = _mesurer_sur(_fixture("booking_panel_captcha.html"))
    resume = v.resume.lower()
    assert "captcha" in resume
    assert v.gabarit_pauvre is None, "aucun gabarit n'a été servi"
    assert "riche" not in resume
    assert "volume" not in resume, "aucun volume n'établit ce symptôme"
    assert "travel/flights/booking?tfs=" in resume, (
        "l'URL du panneau, pour la comparer dans le Firefox du propriétaire")
    assert not v.pret


def test_une_page_sans_panneau_n_est_pas_un_gabarit_riche():
    """Ni panneau, ni captcha — l'enveloppe d'une page Flights dont le panneau
    n'est pas venu. Deux pièges de CHAÎNE, tous deux réels :
    - les noms de classe des gabarits figurent dans les feuilles de style de
      toute page Google (mesuré le 2026-10-10) ;
    - un script de la page réelle cite `/recaptcha/challenge` dans une liste
      de routes (extrait VERBATIM du panneau riche du 2026-11-30).
    Un détecteur à la chaîne y verrait un gabarit riche, ou un captcha."""
    html = ("<html><head><style>.AnvSgb{display:block}.VUq8W{margin:0}"
            ".UUyzUc{padding:0}</style>"
            '<script>var r=["/producer","/producer/*",'
            '"/recaptcha/challenge","/recaptcha/challenge/*"];</script>'
            "</head><body></body></html>")
    v = _mesurer_sur(html)
    resume = v.resume.lower()
    assert v.gabarit_pauvre is None
    assert "aucun panneau" in resume
    assert "riche" not in resume
    assert "volume" not in resume
    assert "captcha" not in resume, "ce n'en est pas un : ne pas l'affirmer"
    assert "travel/flights/booking?tfs=" in resume
    assert not v.pret


def test_le_gabarit_riche_reel_est_reconnu_par_ses_propres_marqueurs():
    """Le panneau riche RÉEL du 2026-11-30 (12 vendeurs, réduit à ses options
    puis lavé), et non plus l'ancien fabriqué par `replace`. Casse si le
    détecteur positif vise une classe que le vrai gabarit ne porte pas."""
    v = _mesurer_sur(_fixture("booking_panel_riche.html"))
    assert v.gabarit_pauvre is False
    assert v.vendeurs == 12
    assert v.pret


def test_sans_legs_aucun_panneau_n_est_charge_ni_juge():
    """Le mode rapide : pas de panneau, donc ni compte ni gabarit."""
    import asyncio

    import check_profil

    v = asyncio.run(check_profil._mesurer(_CtxDePanneau("<html></html>")))
    assert v.vendeurs is None
    assert v.gabarit_pauvre is None
