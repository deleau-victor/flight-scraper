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


async def test_un_gabarit_appauvri_est_accepte_sans_reprise():
    """Un panneau pauvre est une RÉPONSE, pas une panne à rejouer.

    Il sort avec ses quatre vendeurs et son étiquette : le lecteur doit
    savoir qu'il n'en a pas treize, mais redemander ne les lui donnera
    pas.
    """
    appels = []

    async def fetch(url, ready):
        appels.append(url)
        return PAUVRE

    resultat = await fetch_panel_async(
        _legs(), trip="round-trip", locale="en-US", fetch=fetch,
        pause=_sans_attente)

    assert len(appels) == 1, (
        f"le gabarit pauvre ne se redemande pas : {len(appels)} appels")
    assert resultat.panel is not None
    assert "appauvri" in resultat.stage


async def test_aucune_reprise_appauvri_n_est_comptee():
    """Le plancher ne doit plus rapporter une cause qui n'existe plus."""
    from scrapers import booking_panel as bp

    async def fetch(url, ready):
        return PAUVRE

    await fetch_panel_async(_legs(), trip="round-trip", locale="en-US",
                            fetch=fetch, pause=_sans_attente)

    assert "appauvri" not in bp.reprises_de_panneau()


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
