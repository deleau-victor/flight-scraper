import pytest
import sys
from pathlib import Path

# Make project root importable so tests can `import scrapers.calendar_picker_scraper`
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _reprise_sans_attente(monkeypatch):
    """Neutralise la temporisation de reprise pour TOUTE la suite.

    `fetch_panel_async` attend 2 s puis 4 s entre ses tentatives — c'est
    délibéré en production, où une reprise immédiate aggraverait la charge
    qui a causé le timeout. Mais un seul test qui déclenche un timeout
    sans injecter sa propre `pause` ajoute six secondes à la suite, et
    l'expérience de ce dépôt montre qu'une suite lente finit par ne plus
    être lancée.

    Les tests qui vérifient la CROISSANCE de la pause injectent leur
    propre `pause` et ne sont pas concernés.
    """
    from scrapers import booking_panel
    monkeypatch.setattr(booking_panel, "_PAUSE_REPRISE_BASE", 0)


@pytest.fixture(autouse=True)
def _attente_prix_sans_sommeil(monkeypatch):
    """L'attente de stabilité des prix ne dort jamais en test : elle coûte
    plusieurs secondes par recherche en production. Le temps de l'attente est
    compté en pauses, pas en horloge murale : le plafond reste observable."""
    import fast_flights_patch

    async def sans_attente(_s):
        return None

    monkeypatch.setattr(fast_flights_patch, "_pause_prix", sans_attente)


@pytest.fixture(autouse=True)
def _compteurs_globaux_propres(monkeypatch):
    """Isole les compteurs de process entre deux tests.

    Ces compteurs vivent pour tout le process, par conception : ils
    mesurent un TAUX sur un run entier. Mais en test, un fichier collecté
    tôt laisse son compte derrière lui, et un test d'un autre fichier
    assertie sur ce que `main` imprime — la suite devient alors verte par
    ORDRE DE COLLECTE, et le jour où elle casse, le message d'échec ne
    pointe pas vers la cause.

    Observé pour de vrai : `test_les_timeouts_se_rejouent_toujours` voyait
    21 reprises au lieu de 2 dans la suite complète, et 2 en isolation.

    Les tests qui mesurent délibérément un cumul posent leur propre
    valeur de départ ; ce fixture ne leur retire rien.
    """
    from scrapers import booking_panel
    import fast_flights_patch

    monkeypatch.setattr(booking_panel, "_reprises", {})
    # Le fusible de reprise est un état de PROCESS : un test qui le fait
    # griller désarmerait la reprise de tous les suivants.
    monkeypatch.setattr(booking_panel, "_echecs_appauvri_consecutifs", 0)
    monkeypatch.setattr(booking_panel, "_fusible_annonce", False)
    monkeypatch.setattr(booking_panel, "_session_inoperante_count", 0)
    # Les compteurs du filet : globaux de process, donc un test qui en
    # consomme le bornage le retirerait aux suivants.
    from scrapers import booking_enrichment as _be
    monkeypatch.setattr(_be, "_filet_tentatives", 0)
    monkeypatch.setattr(_be, "_filet_resolutions", 0)
    monkeypatch.setattr(_be, "_filet_sautees", 0)
    monkeypatch.setattr(fast_flights_patch, "_chaines_sans_appariement", {})
    # Le rechargement de recherche : compteurs ET drapeaux. Un test qui
    # consomme un drapeau rendrait muets tous les suivants.
    monkeypatch.setattr(fast_flights_patch, "_rechargements_tentes", 0)
    monkeypatch.setattr(fast_flights_patch, "_rechargements_sans_gain", 0)
    monkeypatch.setattr(fast_flights_patch, "_recherche_rechargee_warned", False)
    monkeypatch.setattr(fast_flights_patch, "_recherche_sans_gain_warned", False)
    from scrapers import booking_enrichment
    monkeypatch.setattr(booking_enrichment, "_lectures_evitees", 0)
    from scrapers import charge
    monkeypatch.setattr(charge, "_compteur", charge._nouveau_compteur())
    monkeypatch.setattr(charge, "_froid_annonce", 0)
    monkeypatch.setattr(fast_flights_patch, "_attentes_abandonnees", 0)


@pytest.fixture(autouse=True)
def _regime_sans_navigateur(monkeypatch, tmp_path):
    """Aucun test ne lance Firefox pour constater la session Google.

    `controler_session` est appelé à chaque frontière de phase de `main.py` ;
    sans cette doublure, tout test qui traverse `main.main*` ouvrirait un vrai
    navigateur. La doublure rend « session vivante » (sortie silencieuse) ;
    les tests du régime posent la leur. L'état de régime et l'origine déclarée
    sont des états de PROCESS : ils sont remis à zéro à chaque test.
    """
    import fast_flights_patch
    from scrapers import prix

    # `**_` : la sonde reçoit `gardien=` (le mot-clé est obligatoire en
    # production, pour qu'aucun site d'appel n'obtienne en silence le chemin
    # qui jette le renouvellement). La doublure ne choisit pas de chemin, elle
    # n'ouvre rien.
    async def vivante(_profil, **_):
        return "https://myaccount.google.com/"

    from scrapers.transport_connecte import PROFIL_ENV

    # La graine est un SOUS-répertoire de `tmp_path`, jamais `tmp_path`
    # lui-même : le profil vivant est `tmp_path/vivant` (cf.
    # `_profil_vivant_isole`), donc poser la graine sur le parent ferait semer
    # un répertoire dans son propre enfant. `copytree(parent, parent/enfant,
    # dirs_exist_ok=True)` termine, mais fabrique un `vivant/vivant` dont le
    # contenu dépend de l'ordre de `scandir` : un non-déterminisme par
    # construction, dans une suite qui a déjà été verte par ordre de collecte.
    # Les deux profils sont donc des FRÈRES.
    graine = tmp_path / "graine"
    graine.mkdir(exist_ok=True)
    monkeypatch.setenv(PROFIL_ENV, str(graine))
    monkeypatch.setattr(fast_flights_patch, "_sonder_session", vivante)
    monkeypatch.setattr(fast_flights_patch, "_regime", None)
    monkeypatch.setattr(fast_flights_patch, "_basculements", 0)
    # La graine dont un ressemis s'est déjà révélé vain : état de PROCESS, donc
    # un test qui la retient ferait sauter le ressemis des suivants et la suite
    # deviendrait verte par ordre de collecte.
    monkeypatch.setattr(fast_flights_patch, "_ressemis_sterile", None)
    monkeypatch.setattr(prix, "_origine_courante", prix.COMPAGNIE)


@pytest.fixture(autouse=True)
def _caches_de_donnees_isoles(monkeypatch, tmp_path):
    """Aucun test ne lit les caches réels de `data/`.

    L'annonce de charge d'avant-run (`main._annoncer_charge`) interroge le
    cache de validité des routes et celui des hubs pour savoir s'ils sont
    chauds. Sans cette isolation, ce que `main` imprime dépendrait du dernier
    run du développeur — verte chez l'un, rouge chez l'autre.

    Le journal de frontière y est aussi : sans cela, chaque test qui note une
    frontière ajouterait des lignes au VRAI `data/journal-session.csv`, et la
    trace d'un vrai run se noierait dans celles de la suite.
    """
    import prefilter
    from scrapers import hub_discovery, journal_session

    monkeypatch.setattr(prefilter, "ROUTE_VALIDITY_FILE",
                        str(tmp_path / "route_validity.json"))
    monkeypatch.setattr(hub_discovery, "HUB_DISCOVERY_FILE",
                        str(tmp_path / "hub_discovery.json"))
    monkeypatch.setattr(journal_session, "JOURNAL",
                        str(tmp_path / "journal-session.csv"))
    # L'annonce de panne est « une fois par run » : état de process, remis à
    # zéro, sinon l'ordre des tests déciderait de qui voit l'annonce.
    monkeypatch.setattr(journal_session, "_panne_annoncee", False)


@pytest.fixture(autouse=True)
def _profil_vivant_isole(monkeypatch, tmp_path):
    """Aucun test ne sème ni n'écrit le profil vivant du propriétaire.

    Sans cette fixture, un test atteindrait le VRAI
    `~/.config/flight-scraper/profil-vivant` (ou `ff-profil`, que
    `copier_profil.main()` écrase) : on détruirait la session Google du
    propriétaire depuis la suite, sans qu'aucun test ne rougisse. C'est la
    même classe de faute que le test qui a atteint Google le 2026-10-21.

    Ce qu'elle couvre : le code qui lit `PROFIL_VIVANT_ENV`, et
    `copier_profil.SOURCE` / `CIBLE`, constantes `Path.home()` de niveau
    module hors de portée de tout `setenv`. Ce qu'elle NE couvre PAS : un
    chemin réel écrit en dur ailleurs, ni `google_session.ETAT` (jamais
    importé par les tests). Tout nouveau chemin vers le home doit être
    ajouté ici.
    """
    import copier_profil
    from scrapers.transport_connecte import PROFIL_VIVANT_ENV

    monkeypatch.setenv(PROFIL_VIVANT_ENV, str(tmp_path / "vivant"))
    monkeypatch.setattr(copier_profil, "SOURCE", tmp_path / "ff-source")
    monkeypatch.setattr(copier_profil, "CIBLE", tmp_path / "ff-profil")


class ReseauInterdit(BaseException):
    """Dérive de `BaseException`, et NON d'`Exception`, à dessein.

    `prefilter._test_route_async` rattrape `Exception` pour distinguer une
    sonde en panne d'une route morte — sans quoi un profil absent faisait
    mémoriser les 16 routes « mortes » pour sept jours. Un garde dérivé
    d'`Exception` serait donc avalé là : le réseau resterait bloqué, mais
    l'alarme serait muette et le test vert. C'est arrivé.
    """


@pytest.fixture(autouse=True)
def _prefiltre_sans_reseau(monkeypatch):
    """Le préfiltrage ne sonde jamais Google en test.

    Il lisait le cache REEL de `data/` : un test qui traversait `main()` ne
    sondait rien tant que ce cache était chaud (ou empoisonné par un profil
    absent, cf. test_profil_absent). Dès que le cache est isolé, le même test
    lancerait de vraies sondes — sur un compte déjà bridé une fois. Ce garde
    transforme ce faux pas en échec immédiat et sans réseau.
    """
    import prefilter

    def interdit(*_a, **_k):
        raise ReseauInterdit("get_flights appelé en test : réseau interdit")

    monkeypatch.setattr(prefilter, "get_flights", interdit)
