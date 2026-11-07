import pytest
"""Un gabarit appauvri est un TIRAGE, pas un état.

Cinq sondes consécutives sur le même profil et la même URL ont donné
4, 13, 13, 13, 13 vendeurs. Il se rejoue donc, et une seule tentative
jette 20 à 30 % des lectures — soit, à ce taux, une large part de la
valeur du produit.
"""

from scrapers.booking_panel import SegmentRef, TfsLeg, fetch_panel_async

import pathlib

#: La capture RÉELLE du dépôt est déjà le gabarit appauvri : elle porte
#: `div.UUyzUc` et quatre vendeurs. On en dérive le gabarit riche en
#: remplaçant ce seul marqueur — même contenu parsable, autre template.
#: Une fixture écrite à la main ne passerait pas `parse_booking_options`,
#: et mesurerait le test au lieu de l'artefact.
PAUVRE = (pathlib.Path(__file__).parent / "fixtures"
          / "booking_panel_vendors.html").read_text(encoding="utf-8")
RICHE = PAUVRE.replace("UUyzUc", "AnvSgb")


async def _sans_attente(_secondes):
    """Une pause qui n attend rien."""


def _legs():
    return [TfsLeg(date="2027-04-28", from_iata="MAD", to_iata="LIM",
                   segments=(SegmentRef("MAD", "LIM", "PU", "301",
                                        "2027-04-28"),))]






async def test_un_gabarit_riche_du_premier_coup_ne_rejoue_rien():
    """La reprise ne doit pas tripler le coût du cas nominal."""
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        return RICHE

    await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                            fetch=fetch)
    assert len(appels) == 1




# ============ reprise des timeouts, temporisation croissante ============

async def test_un_timeout_est_rejoue_avec_une_pause_croissante(monkeypatch):
    """La temporisation DOIT croître, et ce n'est pas un détail.

    Les 4 timeouts du run du 2026-10-17 sont arrivés APRÈS environ 195
    appels de phase 3 : plus on reprend vite, plus on charge, plus on
    provoque de reprises. Une reprise immédiate transformerait une panne
    de débit en effondrement.
    """
    # Le conftest neutralise la base pour que la suite ne dorme pas ; ce
    # test-ci mesure précisément la CROISSANCE, donc il la restaure. Sa
    # `pause` injectée n'attend toujours rien : elle enregistre.
    from scrapers import booking_panel as bp
    monkeypatch.setattr(bp, "_PAUSE_REPRISE_BASE", 2)

    appels = []
    pauses = []

    async def fetch(url, ready):
        appels.append(url)
        if len(appels) < 3:
            raise TimeoutError("Timeout 12000ms exceeded")
        return RICHE

    async def pause(secondes):
        pauses.append(secondes)

    res = await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                                  fetch=fetch, pause=pause)
    assert len(appels) == 3
    assert res.panel is not None
    assert len(pauses) == 2
    assert pauses[1] > pauses[0], f"la pause doit croître : {pauses}"


async def test_un_timeout_persistant_rend_son_etiquette():
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        raise TimeoutError("Timeout 12000ms exceeded")

    async def pause(secondes):
        pass

    res = await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                                  fetch=fetch, pause=pause, tentatives=3)
    assert len(appels) == 3
    assert res.panel is None
    assert "TimeoutError" in res.stage


async def test_une_exception_qui_n_est_pas_un_timeout_ne_se_rejoue_pas():
    """Rejouer une erreur de PROGRAMMATION la masquerait et triplerait son
    coût. Seules les pannes de DÉBIT se rejouent."""
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        raise ValueError("tfs malformé")

    res = await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                                  fetch=fetch)
    assert len(appels) == 1
    assert "ValueError" in res.stage


async def test_la_derniere_pause_n_est_pas_payee_pour_rien():
    """Attendre après la DERNIÈRE tentative coûte du temps sans jamais
    servir : il n'y a plus d'essai derrière."""
    pauses = []

    async def fetch(url, ready):
        raise TimeoutError("Timeout 12000ms exceeded")

    async def pause(secondes):
        pauses.append(secondes)

    await fetch_panel_async(_legs(), trip="one-way", locale="en-US",
                            fetch=fetch, pause=pause, tentatives=3)
    assert len(pauses) == 2, "trois tentatives, deux pauses"




async def test_une_exception_sans_aucun_html_en_main_rend_toujours_sa_cause():
    """Le chemin inverse ne régresse pas."""
    async def fetch(url, ready):
        raise ValueError("rien n'a jamais été lu")

    resultat = await fetch_panel_async(
        _legs(), trip="round-trip", locale="en-US", fetch=fetch,
        pause=_sans_attente)

    assert resultat.panel is None
    assert "ValueError" in resultat.stage


async def test_un_panneau_durablement_pauvre_ne_compte_qu_une_fois(monkeypatch):
    """Le compteur compte des LECTURES, pas des tentatives.

    `main` imprime : « ne soupçonner la session que si ce nombre approche
    les N lectures demandées ». Si chaque tentative comptait, un panneau
    durablement pauvre vaudrait 3, et le compte pourrait DÉPASSER son
    dénominateur sur un run parfaitement sain — rallumant le voyant collé
    que `_warn_session_inoperante` a justement été réécrit pour éteindre,
    et qui avait déjà coûté une repréparation de profil inutile.
    """
    from scrapers import booking_panel as bp

    monkeypatch.setattr(bp, "_session_inoperante_count", 0)

    async def fetch(url, ready):
        return PAUVRE

    await fetch_panel_async(_legs(), trip="round-trip", locale="en-US",
                            fetch=fetch, pause=_sans_attente)

    assert bp.panneaux_appauvris() == 1, (
        f"3 tentatives d'une même lecture = 1 panneau appauvri, "
        f"pas {bp.panneaux_appauvris()}")


async def test_le_denominateur_compte_des_lectures_pas_des_offres():
    """`main` oppose le nombre de panneaux appauvris à un dénominateur.

    Ce dénominateur était `len(final)` — des OFFRES. Or un panneau se lit
    par BILLET : un self-transfer en demande jusqu'à quatre. Comparer les
    deux rendait l'heuristique inutilisable, et le run du 2026-10-17 a
    rapporté 161 panneaux appauvris contre « 75 lectures demandées ».
    """
    from scrapers import booking_panel as bp

    depart = bp.lectures_de_panneau()

    async def fetch(url, ready):
        return RICHE

    for _ in range(3):
        await fetch_panel_async(_legs(), trip="round-trip", locale="en-US",
                                fetch=fetch, pause=_sans_attente)

    assert bp.lectures_de_panneau() - depart == 3


class _TimeoutPlaywright(Exception):
    """Imite la hiérarchie réelle de Playwright.

    `playwright._impl._errors.TimeoutError` dérive de `Error` → `Exception`,
    PAS du `TimeoutError` natif de Python — vérifié le 2026-10-17 :
    `issubclass(PwTimeout, TimeoutError)` est False.

    C'est pourquoi la reprise des timeouts n'a jamais fonctionné en
    production : elle attrapait le natif. Le run du 2026-10-17 le montre
    noir sur blanc — « reprise interrompue : TimeoutError: Locator.wait_for »,
    étiquette que seul le chemin `except Exception` sait poser.
    """
    __name__ = "TimeoutError"


_TimeoutPlaywright.__name__ = "TimeoutError"


async def test_un_timeout_playwright_est_rejoue_comme_un_timeout_natif():
    """La classe qui compte est celle que Playwright lève, pas celle que
    Python définit."""
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        if len(appels) < 3:
            raise _TimeoutPlaywright("Locator.wait_for: Timeout 12000ms exceeded.")
        return RICHE

    resultat = await fetch_panel_async(
        _legs(), trip="round-trip", locale="en-US", fetch=fetch,
        pause=_sans_attente)

    assert len(appels) == 3, f"le timeout Playwright doit être rejoué : {appels}"
    assert resultat.panel is not None
    assert "reprise interrompue" not in resultat.stage, (
        "un timeout n'est pas une interruption : il se rejoue")


async def test_la_vraie_classe_de_playwright_est_reconnue():
    """Garde-fou contre un renommage interne de Playwright : si le chemin
    d'import change, ce test tombe au lieu de laisser la reprise muette."""
    from playwright.async_api import TimeoutError as PwTimeout

    from scrapers.booking_panel import _est_timeout

    assert _est_timeout(PwTimeout("Timeout 12000ms exceeded")), (
        "la classe publique de Playwright doit être reconnue")
    assert _est_timeout(TimeoutError("natif"))
    assert not _est_timeout(ValueError("autre chose"))


# ════════ le gabarit pauvre ne se rejoue PLUS ════════
#
# Mesuré sur le run du 2026-10-17 : 120 reprises « appauvri » pour 40
# lectures finies appauvries après 3 tentatives, soit exactement 3,0 par
# lecture. AUCUNE lecture n'a récupéré. Si le gabarit pauvre était un
# tirage indépendant à ~20 %, une trentaine des 40 auraient récupéré au 2e
# ou 3e essai.
#
# La sonde du 2026-10-10 (4, 13, 13, 13, 13 vendeurs) portait sur UNE
# seule URL : elle a mesuré un transitoire, pas une loi. Le gabarit est
# déterministe par requête, et rejouer triple le réseau pour rien — 120
# chargements de page sur ce seul run.






async def test_les_timeouts_se_rejouent_toujours():
    """Le nettoyage ne retire que la reprise du gabarit. Les timeouts sont
    des pannes de DÉBIT, et celles-là se rejouent vraiment."""
    from scrapers import booking_panel as bp

    appels = []

    async def fetch(url, ready):
        appels.append(url)
        if len(appels) < 3:
            raise TimeoutError("Timeout 12000ms exceeded")
        return RICHE

    resultat = await fetch_panel_async(
        _legs(), trip="round-trip", locale="en-US", fetch=fetch,
        pause=_sans_attente)

    assert len(appels) == 3
    assert resultat.panel is not None
    assert bp.reprises_de_panneau().get("timeout", 0) == 2


# ════════ le gabarit pauvre se rejoue — mesuré en session VIVANTE ════════
#
# Le 2026-10-17 cette reprise a été RETIRÉE sur la foi de « 120 reprises
# pour 40 lectures, zéro récupération ». Cette mesure était prise sur une
# session Google EXPIRÉE : sans session, Google sert le gabarit pauvre à
# tous les coups, et rejouer ne reconnecte personne.
#
# Remesuré le 2026-10-18 avec une session vivante, six lectures sur trois
# itinéraires :
#
#   ORY→LIM via MAD : essai 1 → 3 vendeurs (UUyzUc)
#                     essai 2 → 10 vendeurs (.AnvSgb + .VUq8W)   ← RÉCUPÈRE
#   CDG→LIM via YUL : 11 puis 12 vendeurs (riche deux fois)
#   CDG→LIM via BOG : 1 puis 2 vendeurs (pauvre deux fois)
#
# Le tirage est donc réel, et il se rattrape. Une seule lecture aurait
# coûté sept vendeurs sur l'itinéraire MAD — dont, d'après la mesure du
# 2026-10-10, les moins chers.


async def test_un_gabarit_appauvri_est_rejoue():
    """Mesuré : ORY→MAD rend 3 vendeurs puis 10 à la lecture suivante."""
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        return PAUVRE if len(appels) == 1 else RICHE

    resultat = await fetch_panel_async(
        _legs(), trip="round-trip", locale="en-US", fetch=fetch,
        pause=_sans_attente)

    assert len(appels) == 2, "le gabarit pauvre se redemande une fois"
    assert resultat.panel is not None
    assert "appauvri" not in resultat.stage, (
        "la seconde lecture est riche : l'étiquette ne doit pas rester")


async def test_la_reprise_s_arrete_apres_trois_tentatives():
    """CDG→BOG est resté pauvre deux fois de suite : la reprise ne peut
    pas être infinie. Après trois tentatives, l'offre sort avec ce qu'on
    a et son étiquette — un panneau pauvre vaut mieux que pas de panneau.
    """
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        return PAUVRE

    resultat = await fetch_panel_async(
        _legs(), trip="round-trip", locale="en-US", fetch=fetch,
        pause=_sans_attente)

    assert len(appels) == 3
    assert resultat.panel is not None
    assert "appauvri" in resultat.stage


async def test_les_reprises_sont_comptees_par_cause():
    """Le plancher distingue ses causes : « 8 appauvri, 4 timeout » dit
    quoi corriger, « 12 reprises » ne dit rien."""
    from scrapers import booking_panel as bp

    async def fetch(url, ready):
        return PAUVRE

    await fetch_panel_async(_legs(), trip="round-trip", locale="en-US",
                            fetch=fetch, pause=_sans_attente)

    assert bp.reprises_de_panneau().get("appauvri", 0) == 3


async def test_un_panneau_pauvre_deja_lu_survit_a_une_exception_suivante():
    """La reprise ne doit jamais rendre l'issue pire que son absence."""
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        if len(appels) == 1:
            return PAUVRE
        raise ValueError("le DOM a changé sous nous")

    resultat = await fetch_panel_async(
        _legs(), trip="round-trip", locale="en-US", fetch=fetch,
        pause=_sans_attente)

    assert resultat.panel is not None, "le panneau pauvre déjà lu survit"
    assert "appauvri" in resultat.stage
    assert "ValueError" in resultat.stage


# ════════ le fusible : la reprise s'arrête quand elle ne sert plus ════════
#
# Le run du 2026-10-18 (3e) a fait 636 chargements de panneau pour 159
# nécessaires : 477 reprises, ZÉRO récupération, parce que le gabarit
# pauvre était universel ce jour-là et non un tirage.
#
# La reprise suppose un TIRAGE. Quand elle se trompe, elle triple la
# charge sur un compte qui est peut-être déjà freiné — une boucle de
# rétroaction. Le fusible détecte le régime au lieu de le supposer.


async def test_le_fusible_COUPE_LE_RUN_apres_des_echecs_consecutifs(monkeypatch):
    """CORRIGÉ le 2026-11-07. Ce test attendait « on cesse de rejouer pour le
    reste du run ». C'était trop peu : le run continuait à lire des panneaux
    pauvres et à écrire leurs prix — des prix COMPAGNIE étiquetés « agence »,
    dans un cache valable 24 h et des CSV qui n'expirent jamais.

    Décision du propriétaire : couper. La Nième lecture appauvrie lève
    maintenant, et le dispatcher efface le cache de ce run puis note l'heure
    de la dégradation.
    """
    from scrapers import booking_panel as bp
    from scrapers.charge import RegimeDegrade

    monkeypatch.setattr(bp, "_echecs_appauvri_consecutifs", 0)
    monkeypatch.setattr(bp, "_fusible_annonce", False)

    async def fetch(url, ready):
        return PAUVRE

    for _ in range(bp.SEUIL_FUSIBLE_APPAUVRI - 1):
        await fetch_panel_async(_legs(), trip="round-trip", locale="en-US",
                                fetch=fetch, pause=_sans_attente)

    with pytest.raises(RegimeDegrade):
        await fetch_panel_async(_legs(), trip="round-trip", locale="en-US",
                                fetch=fetch, pause=_sans_attente)


async def test_une_lecture_riche_rearme_le_fusible(monkeypatch):
    """Un run normal ne doit pas perdre sa reprise à cause de quelques
    tirages pauvres groupés."""
    from scrapers import booking_panel as bp

    monkeypatch.setattr(bp, "_echecs_appauvri_consecutifs",
                        bp.SEUIL_FUSIBLE_APPAUVRI - 1)
    monkeypatch.setattr(bp, "_fusible_annonce", False)

    async def riche(url, ready):
        return RICHE

    await fetch_panel_async(_legs(), trip="round-trip", locale="en-US",
                            fetch=riche, pause=_sans_attente)

    assert bp._echecs_appauvri_consecutifs == 0, (
        "une lecture riche prouve que le tirage existe encore")


async def test_sous_le_seuil_la_reprise_fonctionne_toujours(monkeypatch):
    """Le fusible ne doit pas désarmer le mécanisme qu'il protège."""
    from scrapers import booking_panel as bp

    monkeypatch.setattr(bp, "_echecs_appauvri_consecutifs", 0)
    monkeypatch.setattr(bp, "_fusible_annonce", False)

    appels = []

    async def fetch(url, ready):
        appels.append(url)
        return PAUVRE if len(appels) == 1 else RICHE

    resultat = await fetch_panel_async(
        _legs(), trip="round-trip", locale="en-US", fetch=fetch,
        pause=_sans_attente)

    assert len(appels) == 2, "la reprise reste active sous le seuil"
    assert "appauvri" not in resultat.stage


async def test_le_fusible_ne_grille_QU_UNE_FOIS(monkeypatch):
    """Le drapeau survit à la levée.

    Si quelque chose attrape `RegimeDegrade` et poursuit — un mode qui
    enchaîne, un test — le fusible ne doit pas relever à chaque lecture
    suivante : la première levée est le signal, les suivantes du bruit.
    """
    from scrapers import booking_panel as bp
    from scrapers.charge import RegimeDegrade

    monkeypatch.setattr(bp, "_echecs_appauvri_consecutifs",
                        bp.SEUIL_FUSIBLE_APPAUVRI)
    monkeypatch.setattr(bp, "_fusible_annonce", False)

    with pytest.raises(RegimeDegrade):
        bp._griller_le_fusible_si_le_regime_a_bascule()
    # La seconde fois, plus rien : le drapeau est posé.
    bp._griller_le_fusible_si_le_regime_a_bascule()


# ════════ le gabarit servi, nommable par qui n'est pas du module ════════
#
# `check_profil` doit pouvoir DIRE quel gabarit Google a servi, au lieu de
# le déduire du nombre de vendeurs. Le prédicat existait déjà en privé ;
# ce nom public est son seul point d'entrée pour un autre module, parce
# qu'importer un nom privé entre modules est une dette déjà consignée
# ailleurs dans ce dépôt (`check_profil._REMEDE`).


def test_le_gabarit_pauvre_est_reconnu():
    from scrapers.booking_panel import gabarit_pauvre_servi

    assert gabarit_pauvre_servi(PAUVRE) is True


def test_le_gabarit_riche_n_est_pas_pauvre():
    from scrapers.booking_panel import gabarit_pauvre_servi

    assert gabarit_pauvre_servi(RICHE) is False


def test_le_nom_de_classe_dans_une_feuille_de_style_ne_suffit_pas():
    """La faute du 2026-10-10, qui a coûté deux conclusions fausses.

    `UUyzUc` figure dans les feuilles de style des DEUX gabarits, donc un
    test de CHAÎNE est vrai partout. Seul l'ÉLÉMENT discrimine.
    """
    from scrapers.booking_panel import gabarit_pauvre_servi

    riche_avec_la_classe_en_style = (
        '<html><head><style>.UUyzUc{display:none}</style></head>'
        '<body><div class="AnvSgb"><div class="gN1nAc">x</div></div></body>'
        '</html>')
    assert "UUyzUc" in riche_avec_la_classe_en_style, (
        "la fixture doit bien porter la chaîne, sinon le test ne prouve rien")
    assert gabarit_pauvre_servi(riche_avec_la_classe_en_style) is False
