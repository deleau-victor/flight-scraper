"""Une session qui meurt en cours de run cesse de le faire en silence.

Avec une session Google vivante le scraper lit des prix d'AGENCE ; sans elle,
des prix COMPAGNIE, jusqu'à 37 % plus chers. Rien ne casse quand la session
meurt : les prix montent, et une hausse de 100 € par ligne ressemble à une
hausse du marché. Ces tests défendent le garde-fou :

  * la mort de session se CONSTATE (myaccount.google.com), elle ne s'infère pas ;
  * l'origine se lit AVANT la requête, jamais à l'écriture ;
  * le contrôle a lieu à chaque frontière de phase ;
  * un run ENTIÈREMENT pauvre le dit aussi (aucune bascule, donc aucune alerte
    de transition).

Aucun test ne touche le réseau (cf. la doublure autouse de conftest).
"""

import asyncio
import json
from datetime import date

import pytest

import cache
import fast_flights_patch as ffp
from fast_flights_patch import (
    _noter_regime, basculements, controler_session, rapport_regime,
    regime_courant,
)
from scrapers import prix
from self_transfer_query import LegQuery
from tests.test_search_request import requete_aller_retour

VIVANTE = "https://myaccount.google.com/"
MORTE = "https://accounts.google.com/v3/signin/identifier?continue=x"


@pytest.fixture(autouse=True)
def _cache_isole(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_DIR", str(tmp_path / "c"))
    for nom in ("ROUND_TRIP_CACHE", "ONE_WAY_CACHE", "CALENDAR_CACHE"):
        monkeypatch.setattr(cache, nom, str(tmp_path / nom.lower()))
    monkeypatch.setattr(cache, "_dirs_ensured", False)
    cache._ensure_cache_dirs()


def _sonde(monkeypatch, *urls):
    """Une sonde de session qui rend `urls` tour à tour (le dernier se répète)."""
    suite = list(urls)
    appels = []

    async def faux(profil, **_):      # `gardien=` ignoré : rien n'est ouvert
        appels.append(profil)
        url = suite.pop(0) if len(suite) > 1 else suite[0]
        if isinstance(url, Exception):
            raise url
        return url

    monkeypatch.setattr(ffp, "_sonder_session", faux)
    return appels


# ---------- la détection : annoncée, une fois, même sans bascule ----------

def test_une_bascule_vers_le_regime_pauvre_est_annoncee(capsys):
    _noter_regime("ota"); _noter_regime("compagnie")
    assert "régime" in capsys.readouterr().out.lower()
    assert basculements() == 1


def test_le_regime_est_annonce_UNE_fois_par_bascule(capsys):
    for r in ("ota", "compagnie", "compagnie", "compagnie"):
        _noter_regime(r)
    assert capsys.readouterr().out.count("régime") == 1


def test_un_run_entierement_en_regime_pauvre_le_dit_aussi(capsys):
    """Le cas le plus dangereux : jamais de bascule, donc jamais d'alerte
    si l'on ne surveille que les transitions."""
    for _ in range(5):
        _noter_regime("compagnie")
    sortie = capsys.readouterr().out
    assert "compagnie" in sortie
    assert basculements() == 0
    assert sortie.count("PRIX COMPAGNIE") == 1     # une fois, pas cinq


def test_un_run_qui_reste_riche_est_silencieux(capsys):
    for _ in range(3):
        _noter_regime("ota")
    assert capsys.readouterr().out == ""
    assert basculements() == 0


def test_le_retour_au_prix_d_agence_est_annonce_et_compte(capsys):
    _noter_regime("ota"); _noter_regime("compagnie"); capsys.readouterr()
    _noter_regime("ota")
    assert "rétablie" in capsys.readouterr().out
    assert basculements() == 2


def test_l_alerte_nomme_le_remede(capsys):
    """Un diagnostic sans remède renvoie le propriétaire à l'enquête."""
    from check_profil import _REMEDE

    _noter_regime("ota"); _noter_regime("compagnie", phase="les tronçons")
    sortie = capsys.readouterr().out
    assert _REMEDE in sortie
    assert "avant les tronçons" in sortie


def test_l_alerte_d_un_run_pauvre_d_emblee_nomme_aussi_le_remede(capsys):
    from check_profil import _REMEDE

    _noter_regime("compagnie")
    assert _REMEDE in capsys.readouterr().out


def test_noter_le_regime_declare_l_origine_aux_ecrivains():
    """Sans cette déclaration tout le cache reste étiqueté compagnie, même
    obtenu en session vivante : les tâches précédentes ne serviraient à rien."""
    assert prix.origine_courante() == "compagnie"
    _noter_regime("ota")
    assert prix.origine_courante() == "ota"
    assert regime_courant() == "ota"
    _noter_regime("compagnie")
    assert prix.origine_courante() == "compagnie"
    assert regime_courant() == "compagnie"


def test_un_regime_inconnu_est_refuse():
    with pytest.raises(ValueError):
        _noter_regime("agence")


def test_le_regime_par_defaut_est_compagnie():
    assert regime_courant() == "compagnie"
    assert basculements() == 0


def test_le_rapport_de_fin_dit_le_regime_meme_sans_bascule():
    assert rapport_regime() == ""                   # rien constaté : muet
    _noter_regime("compagnie")
    assert "compagnie" in rapport_regime()
    assert "0 bascule" in rapport_regime()


def test_le_rapport_de_fin_d_un_run_riche_le_dit():
    _noter_regime("ota")
    assert "agence" in rapport_regime(panneaux_audites=1)


def test_le_rapport_de_fin_apres_bascule_compte_les_bascules():
    _noter_regime("ota"); _noter_regime("compagnie")
    assert "1 bascule" in rapport_regime()


# ---------- le contrôle de session : un constat, pas une inférence ----------

def test_une_session_vivante_declare_ota(monkeypatch, capsys):
    _sonde(monkeypatch, VIVANTE)
    assert asyncio.run(controler_session("le calendrier")) == "ota"
    assert prix.origine_courante() == "ota"
    assert capsys.readouterr().out == ""


def test_une_session_morte_declare_compagnie_et_nomme_le_remede(
        monkeypatch, capsys):
    from check_profil import _REMEDE

    _sonde(monkeypatch, VIVANTE, MORTE)
    asyncio.run(controler_session("la phase 1"))
    asyncio.run(controler_session("la phase 2 Google"))
    sortie = capsys.readouterr().out
    assert prix.origine_courante() == "compagnie"
    assert basculements() == 1
    assert "avant la phase 2 Google" in sortie
    assert "accounts.google.com" in sortie
    assert _REMEDE in sortie


@pytest.mark.parametrize("url", [
    "https://www.google.com/sorry/index?continue=x",   # captcha
    "https://consent.google.com/m?continue=x",         # interstitiel
    "about:blank",
])
def test_une_redirection_imprevue_n_est_pas_une_preuve_de_session(
        monkeypatch, url):
    """Seule myaccount.google.com atteste la session (même règle que
    `check_profil`) : ne pas la constater, c'est ne pas l'affirmer."""
    _sonde(monkeypatch, url)
    assert asyncio.run(controler_session("x")) == "compagnie"
    assert prix.origine_courante() == "compagnie"


def test_une_navigation_en_echec_declare_compagnie_et_ne_plante_pas(
        monkeypatch, capsys):
    _sonde(monkeypatch, TimeoutError("lent"))
    assert asyncio.run(controler_session("x")) == "compagnie"
    assert "TimeoutError" in capsys.readouterr().out


def test_un_profil_absent_declare_compagnie_sans_naviguer(
        monkeypatch, capsys):
    from scrapers.transport_connecte import PROFIL_ENV

    appels = _sonde(monkeypatch, VIVANTE)
    monkeypatch.delenv(PROFIL_ENV)
    assert asyncio.run(controler_session("x")) == "compagnie"
    assert appels == []
    assert PROFIL_ENV in capsys.readouterr().out


def test_la_session_rouverte_rend_ota(monkeypatch):
    # TROIS URL pour DEUX frontières : depuis le gardien, une session constatée
    # morte est ressemée depuis la graine et RE-sondée dans la même frontière
    # (cf. `test_controle_gardien`). La frontière « a » en consomme donc deux,
    # et c'est bien la bascule entre frontières qu'on compte ici.
    _sonde(monkeypatch, MORTE, MORTE, VIVANTE)
    asyncio.run(controler_session("a"))
    asyncio.run(controler_session("b"))
    assert prix.origine_courante() == "ota"
    assert basculements() == 1


def test_la_sonde_vise_myaccount_avec_le_transport_connecte(monkeypatch):
    """La sonde de production : bonne page, transport connecté, URL finale."""
    vues = {}

    class Page:
        url = VIVANTE

        async def goto(self, url, **k):
            vues["goto"] = url
            vues["timeout"] = k.get("timeout")

        async def wait_for_timeout(self, ms):
            pass

    class Ctx:
        async def new_page(self):
            return Page()

    class Contexte:
        def __init__(self, profil):
            vues["profil"] = profil

        async def __aenter__(self):
            return Ctx()

        async def __aexit__(self, *a):
            return False

    monkeypatch.undo()           # retire la doublure autouse de conftest
    monkeypatch.setattr(ffp, "contexte_connecte", Contexte)
    assert asyncio.run(ffp._sonder_session("/p", gardien=False)) == VIVANTE
    assert vues == {"profil": "/p", "goto": "https://myaccount.google.com/",
                    "timeout": ffp.NAVIGATION_FIREFOX_MS}


# ---------- l'origine se lit AVANT la requête ----------

class _Vol:
    name = "Iberia"
    price = "€84"
    departure = "6:00 AM on Wed, Apr 28"
    arrival = "8:10 AM on Wed, Apr 28"
    duration = "2 hr 10 min"
    stops = 0
    segments = ()


class _Reponse:
    current_price = "typical"

    def __init__(self):
        self.flights = [_Vol()]


def _sur_disque(chemin):
    with open(chemin, encoding="utf-8") as f:
        return json.load(f)[prix.CLE_ORIGINE]


@pytest.mark.parametrize("depart,bascule_vers", [("ota", "compagnie"),
                                                 ("compagnie", "ota")])
def test_une_reponse_obtenue_pendant_l_agonie_garde_l_origine_du_depart(
        monkeypatch, depart, bascule_vers):
    """LE piège de la tâche 6. La session meurt PENDANT l'appel : étiqueter à
    l'écriture dirait « compagnie » (prudent) pour une requête partie en ota
    — mais l'inverse, une requête partie en compagnie puis étiquetée « ota »
    parce que le régime a changé avant l'écriture, est la direction
    dangereuse. Dans les deux sens : l'origine du DÉPART de la requête."""
    from scrapers import fast_flights_scraper as ffs

    rt = (date(2027, 4, 28), date(2027, 5, 21), "CDG", "LIM")
    monkeypatch.setattr(ffs, "USE_CACHE", True)

    def reseau(*a, **k):
        _noter_regime(bascule_vers)            # PENDANT l'appel réseau
        return _Reponse()

    monkeypatch.setattr(ffs, "search_flights_sync", reseau)
    _noter_regime(depart)
    asyncio.run(ffs.search_with_retry_async(*rt))
    assert prix.origine_courante() == bascule_vers
    assert cache.get_round_trip_cache(*rt).origine_prix == depart


def test_le_vol_frais_porte_l_origine_du_depart_jusqu_a_l_offre(monkeypatch):
    from scrapers import fast_flights_scraper as ffs

    monkeypatch.setattr(ffs, "USE_CACHE", False)
    reponse = _Reponse()

    def reseau(*a, **k):
        _noter_regime("compagnie")
        return reponse

    monkeypatch.setattr(ffs, "search_flights_sync", reseau)
    _noter_regime("ota")
    asyncio.run(ffs.search_with_retry_async(
        date(2027, 4, 28), date(2027, 5, 21), "CDG", "LIM"))
    assert reponse.flights[0].origine_prix == "ota"


def test_un_troncon_obtenu_pendant_l_agonie_garde_l_origine_du_depart(
        monkeypatch):
    from scrapers import self_transfer_builder as stb

    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    monkeypatch.setattr(stb, "USE_CACHE", True)
    reponse = _Reponse()

    def reseau(**k):
        _noter_regime("compagnie")
        return reponse

    monkeypatch.setattr(stb, "get_flights", reseau)
    _noter_regime("ota")
    stb.search_leg(q, 8)
    assert _sur_disque(cache._chemin_leg(q)) == "ota"
    assert reponse.flights[0].origine_prix == "ota"


def test_un_troncon_vide_obtenu_pendant_l_agonie_garde_l_origine_du_depart(
        monkeypatch):
    from scrapers import self_transfer_builder as stb

    q = LegQuery(date(2027, 4, 28), None, "CDG", "MAD")
    monkeypatch.setattr(stb, "USE_CACHE", True)

    def reseau(**k):
        _noter_regime("ota")
        r = _Reponse()
        r.flights = []
        return r

    monkeypatch.setattr(stb, "get_flights", reseau)
    _noter_regime("compagnie")
    stb.search_leg(q, 8)
    assert _sur_disque(cache._chemin_leg(q)) == "compagnie"


@pytest.mark.parametrize("depart,bascule_vers", [("ota", "compagnie"),
                                                 ("compagnie", "ota")])
async def test_un_retour_obtenu_pendant_l_agonie_garde_l_origine_du_depart(
        monkeypatch, depart, bascule_vers):
    from scrapers import self_transfer_builder as stb
    from scrapers.self_transfer_builder import _resoudre_long_courrier
    from self_transfer_query import cle_retour
    from tests.test_resolveur_long_courrier import (
        REQUETE, Aller, _page, _seg)

    monkeypatch.setattr(stb, "USE_CACHE", True)

    async def fetch(url, ready):
        _noter_regime(bascule_vers)
        return _page([("1:00 PM on Fri, May 21",
                       "9:00 PM on Fri, May 21", "€420")])

    _noter_regime(depart)
    aller = Aller(_seg())
    await _resoudre_long_courrier(REQUETE, [aller], k=2, fetch=fetch)
    assert _sur_disque(
        cache._chemin_retour(cle_retour(REQUETE, aller))) == depart


def test_une_session_morte_a_mi_run_etiquette_la_suite_compagnie(monkeypatch):
    """Bout en bout : phase 1 en session vivante (ota), la session meurt,
    phase 2 écrit compagnie — les deux entrées coexistent, distinguables."""
    from scrapers import fast_flights_scraper as ffs

    monkeypatch.setattr(ffs, "USE_CACHE", True)
    monkeypatch.setattr(ffs, "search_flights_sync",
                        lambda *a, **k: _Reponse())
    _sonde(monkeypatch, VIVANTE, MORTE)
    rt1 = (date(2027, 4, 28), date(2027, 5, 21), "CDG", "LIM")
    rt2 = (date(2027, 4, 29), date(2027, 5, 22), "CDG", "LIM")

    asyncio.run(controler_session("phase 1"))
    asyncio.run(ffs.search_with_retry_async(*rt1))
    asyncio.run(controler_session("phase 2"))
    asyncio.run(ffs.search_with_retry_async(*rt2))
    assert cache.get_round_trip_cache(*rt1).origine_prix == "ota"
    assert cache.get_round_trip_cache(*rt2).origine_prix == "compagnie"


# ---------- le câblage : un contrôle à CHAQUE frontière de phase ----------

@pytest.fixture
def evenements(monkeypatch):
    """Journal où contrôles et travaux s'inscrivent dans l'ORDRE : un contrôle
    placé après le travail qu'il protège ne protège rien."""
    import main

    journal = []

    async def controle(phase):
        journal.append(("controle", phase))
        return "ota"

    monkeypatch.setattr(ffp, "controler_session", controle)

    def travail(nom, retour):
        def f(*a, **k):
            journal.append(("travail", nom))
            return retour
        return f

    monkeypatch.setattr(main, "run_google_flights_scraper",
                        travail("google", []))
    monkeypatch.setattr(main, "run_self_transfer_builder",
                        travail("troncons", []))
    monkeypatch.setattr(main, "resolve_hubs", lambda _r: [])
    monkeypatch.setattr(main, "save_flights_to_csv", lambda *a, **k: None)
    monkeypatch.setattr(main, "aggregate_and_rank", lambda *a, **k: [])
    monkeypatch.setattr(main, "enrich_with_booking_panels",
                        lambda final, _r: final)
    monkeypatch.setattr(main, "print_final_report", lambda *_: None)
    monkeypatch.setattr(main, "USE_CALENDAR_PHASE", False)
    return journal


def test_main_controle_avant_google_puis_avant_les_troncons(evenements):
    import main

    main.main(requete_aller_retour())
    assert evenements == [
        ("controle", "la recherche Google"), ("travail", "google"),
        ("controle", "les tronçons"), ("travail", "troncons"),
        ("controle", "la fin du run")]


def test_main_legacy_controle_avant_google_puis_avant_les_troncons(
        evenements):
    import main

    main.main_legacy(requete_aller_retour())
    assert evenements == [
        ("controle", "la recherche Google"), ("travail", "google"),
        ("controle", "les tronçons"), ("travail", "troncons"),
        ("controle", "la fin du run")]


def test_main_google_only_controle_avant_google(evenements, monkeypatch):
    import main

    monkeypatch.setattr(main, "load_flights_from_csv", lambda *a, **k: [])
    main.main_google_only(requete_aller_retour())
    assert evenements == [
        ("controle", "la recherche Google"), ("travail", "google"),
        ("controle", "la fin du run")]


def test_main_self_transfer_only_controle_avant_les_troncons(
        evenements, monkeypatch):
    import main

    monkeypatch.setattr(main, "load_flights_from_csv",
                        lambda *a, **k: ["un résultat"])
    monkeypatch.setattr(main, "filter_offers", lambda f, _r: f)
    main.main_self_transfer_only(requete_aller_retour())
    assert evenements == [
        ("controle", "les tronçons"), ("travail", "troncons"),
        ("controle", "la fin du run")]


def test_la_phase_calendaire_controle_avant_chaque_etape(
        evenements, monkeypatch):
    """Préfiltrage, calendrier, phase 2 Google : trois frontières."""
    import main
    import prefilter
    from scrapers import calendar_picker_scraper as cps

    async def prefiltre(_r):
        evenements.append(("travail", "prefiltre"))
        return {"routes"}

    async def calendrier(_routes, _r):
        evenements.append(("travail", "calendrier"))
        return ["cellule"]

    monkeypatch.setattr(main, "USE_CALENDAR_PHASE", True)
    monkeypatch.setattr(prefilter, "prefilter_routes_async", prefiltre)
    monkeypatch.setattr(cps, "run_calendar_picker_scraper_async", calendrier)
    monkeypatch.setattr(cps, "filter_and_select_top_n",
                        lambda *a, **k: ["combo"])
    main._run_phase1_then_phase2(requete_aller_retour())
    assert evenements == [
        ("controle", "le préfiltrage"), ("travail", "prefiltre"),
        ("controle", "le calendrier"), ("travail", "calendrier"),
        ("controle", "la phase 2 Google"), ("travail", "google")]


def test_les_modes_de_decouverte_et_de_prefiltrage_controlent_aussi(
        evenements, monkeypatch):
    import main
    import prefilter
    from scrapers import hub_discovery

    monkeypatch.setattr(prefilter, "prefilter_routes",
                        lambda *a, **k: evenements.append(("travail", "pf")))
    monkeypatch.setattr(
        hub_discovery, "discover_hubs",
        lambda *a, **k: evenements.append(("travail", "hubs")))
    r = requete_aller_retour()
    main.main_force_prefilter(r)
    main.main_discover_hubs(r)
    main.main_force_hubs(r)
    assert evenements == [
        ("controle", "le préfiltrage"), ("travail", "pf"),
        ("controle", "la découverte de hubs"), ("travail", "hubs"),
        ("controle", "la découverte de hubs"), ("travail", "hubs")]


def test_main_calendar_only_controle_avant_chaque_etape(
        evenements, monkeypatch, tmp_path):
    import main
    import prefilter
    from scrapers import calendar_picker_scraper as cps

    async def prefiltre(_r):
        evenements.append(("travail", "prefiltre"))
        return {}

    async def calendrier(_routes, _r):
        evenements.append(("travail", "calendrier"))
        return []

    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(prefilter, "prefilter_routes_async", prefiltre)
    monkeypatch.setattr(cps, "run_calendar_picker_scraper_async", calendrier)
    main.main_calendar_only(requete_aller_retour())
    assert evenements == [
        ("controle", "le préfiltrage"), ("travail", "prefiltre"),
        ("controle", "le calendrier"), ("travail", "calendrier")]


def test_main_from_csv_ne_controle_rien(evenements, monkeypatch):
    """Aucun réseau : rien à constater."""
    import main

    monkeypatch.setattr(main, "load_flights_from_csv", lambda *a, **k: [])
    monkeypatch.setattr(main, "filter_offers", lambda f, _r: f)
    main.main_from_csv(requete_aller_retour())
    assert evenements == []


def test_resolve_hubs_controle_avant_la_decouverte(monkeypatch):
    import config
    import main
    from scrapers import hub_discovery

    journal = []

    async def controle(phase):
        journal.append(("controle", phase))
        return "ota"

    monkeypatch.setattr(ffp, "controler_session", controle)
    monkeypatch.setattr(config, "SELF_TRANSFER_HUBS", None)
    monkeypatch.setattr(config, "USE_HUB_DISCOVERY", True)
    monkeypatch.setattr(
        hub_discovery, "discover_hubs",
        lambda _r, **k: journal.append(("travail", "hubs")) or ["MAD"])
    assert main.resolve_hubs(requete_aller_retour()) == ["MAD"]
    assert journal == [("controle", "la découverte de hubs"),
                       ("travail", "hubs")]


def test_des_hubs_forces_ne_controlent_rien(monkeypatch):
    """Pas de découverte, pas de réseau, pas de frontière."""
    import config
    import main

    appels = []

    async def controle(phase):
        appels.append(phase)

    monkeypatch.setattr(ffp, "controler_session", controle)
    monkeypatch.setattr(config, "SELF_TRANSFER_HUBS", ["YUL"])
    main.resolve_hubs(requete_aller_retour())
    assert appels == []


def test_un_run_mort_des_le_depart_le_dit_au_debut_et_a_la_fin(
        monkeypatch, capsys, evenements):
    """Bout en bout, vrais contrôles : aucune bascule, mais deux voix."""
    import main

    monkeypatch.setattr(ffp, "controler_session", controler_session)
    _sonde(monkeypatch, MORTE)
    main.main_legacy(requete_aller_retour())
    sortie = capsys.readouterr().out
    assert basculements() == 0
    assert "PRIX COMPAGNIE avant la recherche Google" in sortie
    assert "Régime de prix en fin de run : compagnie" in sortie


def _classement_audite(monkeypatch):
    """Un classement dont un panneau a été lu et concorde : la preuve de prix
    sans laquelle le certificat n'est plus délivré."""
    import main
    from tests.test_audit_equivalence import _offre

    monkeypatch.setattr(main, "aggregate_and_rank",
                        lambda *a, **k: [_offre(571.0, 571.0,
                                                origine_prix="ota")])


def test_un_run_riche_le_dit_en_fin_de_run(monkeypatch, capsys, evenements):
    import main

    monkeypatch.setattr(ffp, "controler_session", controler_session)
    _sonde(monkeypatch, VIVANTE)
    _classement_audite(monkeypatch)
    main.main_legacy(requete_aller_retour())
    assert "agence sur tout le run" in capsys.readouterr().out


@pytest.mark.parametrize("mode", ["main", "main_legacy", "main_google_only",
                                  "main_self_transfer_only"])
def test_chaque_mode_reseau_rapporte_le_regime_en_fin_de_run(
        monkeypatch, capsys, evenements, mode):
    import main

    monkeypatch.setattr(ffp, "controler_session", controler_session)
    monkeypatch.setattr(main, "load_flights_from_csv",
                        lambda *a, **k: ["un résultat"])
    monkeypatch.setattr(main, "filter_offers", lambda f, _r: f)
    _sonde(monkeypatch, MORTE)
    getattr(main, mode)(requete_aller_retour())
    assert "Régime de prix en fin de run : compagnie" in (
        capsys.readouterr().out)


@pytest.mark.parametrize("mode", ["main", "main_legacy", "main_google_only",
                                  "main_self_transfer_only"])
def test_jamais_agence_sans_controle_de_cloture(
        monkeypatch, capsys, evenements, mode):
    """La session meurt pendant la DERNIÈRE phase (tronçons) ou la lecture
    des panneaux : aucune frontière derrière. Sans sonde de clôture le run se
    clorait sur « agence sur tout le run », certificat faux. Les contrôles de
    phase voient une session vivante ; seul celui de clôture la voit morte."""
    import main

    monkeypatch.setattr(ffp, "controler_session", controler_session)
    monkeypatch.setattr(main, "load_flights_from_csv",
                        lambda *a, **k: ["un résultat"])
    monkeypatch.setattr(main, "filter_offers", lambda f, _r: f)
    avant = {"main": 2, "main_legacy": 2, "main_google_only": 1,
             "main_self_transfer_only": 1}[mode]
    _sonde(monkeypatch, *([VIVANTE] * avant), MORTE)
    getattr(main, mode)(requete_aller_retour())
    sortie = capsys.readouterr().out
    assert "agence sur tout le run" not in sortie
    assert "avant la fin du run" in sortie
    assert basculements() == 1
    assert regime_courant() == "compagnie"


def test_un_run_dont_la_cloture_est_vivante_dit_agence(
        monkeypatch, capsys, evenements):
    import main

    monkeypatch.setattr(ffp, "controler_session", controler_session)
    _sonde(monkeypatch, VIVANTE)
    _classement_audite(monkeypatch)
    main.main_legacy(requete_aller_retour())
    assert "agence sur tout le run" in capsys.readouterr().out
