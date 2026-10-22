"""Le transport connecté : Firefox, profil Google copié, furtif appliqué.

Les prix des agences n'apparaissent qu'avec une session ET un jeton d'URL ;
ce module est la moitié « session », partagée entre le panneau de
réservation et les recherches de vols. Le copier-coller de la copie de
profil, du verrou exclusif et du furtif ferait diverger les deux transports
en silence — d'où cette extraction.

`_copie_de_travail`, `_HORS_SESSION`, `_VERROUS` et `PROFIL_ENV` vivent ici
et non dans `booking_panel` : celui-ci importe ce module, et l'inverse
formerait un cycle. `booking_panel` les ré-exporte.

Y vivent aussi `PROFIL_VIVANT_ENV` et les deux verrous du profil vivant,
`verrou_profil` (synchrone) et `verrou_profil_async` (depuis une boucle en
cours) : la surface que les sondes de session et le gardien appellent.
"""

from __future__ import annotations

import asyncio
import fcntl
import os
import shutil
import tempfile
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager

from scrapers.charge import compter_chargement


#: Chemin d'un profil Firefox portant une session Google. Une variable
#: d'environnement, pas une constante du dépôt : ce profil porte une session
#: VIVANTE, donc il vit dehors, et le préparer reste un geste manuel — copier
#: un profil en cours d'utilisation est intrinsèquement racé, et ce n'est pas
#: au scraper de le faire à chaque passe.
PROFIL_ENV = "FLIGHT_SCRAPER_FIREFOX_PROFILE"

#: Chemin du profil VIVANT : celui que les sondes ouvrent directement, pour que
#: les renouvellements de cookies de Google survivent au lieu de mourir avec une
#: copie jetée. Une variable d'environnement pour la même raison que
#: `PROFIL_ENV` : il porte une session vivante, donc il vit hors du dépôt.
PROFIL_VIVANT_ENV = "FLIGHT_SCRAPER_LIVE_PROFILE"


def _prendre_verrou(chemin: str, exclusif: bool, bloquant: bool) -> int | None:
    """Ouvre `<chemin>.verrou` et y pose un `flock` ; rend le descripteur.

    Rend `None` si le verrou est tenu et que `bloquant` est faux. Le verrou
    appartient au DESCRIPTEUR ouvert, pas au processus : le fermer le relâche,
    et deux `open()` du même fichier dans un même processus s'excluent.

    Le fichier est À CÔTÉ du profil et jamais dedans : l'élagage et le ressemis
    touchent au contenu du profil, et un verrou supprimé pendant qu'on le tient
    cesse d'exclure (le descripteur survit à l'`unlink`, mais le suivant ouvre
    un fichier neuf). Le `.parentlock` de Firefox n'y suffit pas : il arrête un
    second Firefox, il ne dit rien à un lecteur qui copie pendant que Firefox
    écrit — la faute qui a falsifié trois diagnostics le 2026-10-18.
    """
    # `normpath` : `chemin` vient d'une variable d'environnement posée à la
    # main, et la complétion du shell y ajoute un `/` final. Sans lui,
    # `"/p/profil/" + ".verrou"` tombe DANS le profil (là où l'élagage le
    # supprime), et `"/p/profil"` et `"/p/profil/"` verrouilleraient deux
    # fichiers différents, donc ne s'exclueraient plus.
    fd = os.open(os.path.normpath(chemin) + ".verrou", os.O_RDWR | os.O_CREAT, 0o600)
    mode = fcntl.LOCK_EX if exclusif else fcntl.LOCK_SH
    if not bloquant:
        mode |= fcntl.LOCK_NB
    try:
        fcntl.flock(fd, mode)
    except BlockingIOError:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise
    return fd


@contextmanager
def verrou_profil(chemin: str, *, exclusif: bool,
                  bloquant: bool = True) -> Iterator[bool]:
    """Verrou partagé ou exclusif sur le profil `chemin` ; rend s'il est tenu.

    Rend `True` si on tient le verrou, `False` sinon — ce qui n'arrive qu'avec
    `bloquant=False`. SYNCHRONE : depuis une boucle en cours, utiliser
    `verrou_profil_async`, sans quoi l'attente fige la boucle entière.
    """
    fd = _prendre_verrou(chemin, exclusif, bloquant)
    try:
        yield fd is not None
    finally:
        if fd is not None:
            os.close(fd)


@asynccontextmanager
async def verrou_profil_async(chemin: str, *, exclusif: bool,
                              bloquant: bool = True) -> AsyncIterator[bool]:
    """Même contrat que `verrou_profil`, pour une boucle déjà en marche.

    Quatre sondes de session `await` dans une boucle en cours : un `flock`
    bloquant appelé là figerait tout. Seule l'ACQUISITION passe par un thread ;
    le verrou appartenant au descripteur, le tenir hors du thread est correct.
    """
    acquisition = asyncio.ensure_future(
        asyncio.to_thread(_prendre_verrou, chemin, exclusif, bloquant))
    try:
        fd = await asyncio.shield(acquisition)
    except asyncio.CancelledError:
        # Le thread ne s'interrompt pas : il finira par prendre le verrou, et
        # sans cette relève personne ne fermerait le descripteur — le verrou
        # resterait tenu jusqu'à la fin du processus. Meilleur effort : le
        # rappel passe par la boucle (`call_soon`), donc si elle meurt avant
        # le thread, le descripteur fuit quand même.
        acquisition.add_done_callback(
            lambda f: (not f.cancelled() and f.exception() is None
                       and f.result() is not None and os.close(f.result())))
        raise
    try:
        yield fd is not None
    finally:
        if fd is not None:
            os.close(fd)


def raison_profil_inutilisable() -> str | None:
    """Pourquoi aucun profil connecté n'est utilisable, ou `None` s'il l'est.

    UNE seule source du diagnostic : le garde-fou de tête de run, le refus
    de la recherche et la sonde de session disaient chacun la même chose
    avec leur propre test, et pouvaient diverger. Ne fait que regarder
    l'environnement et le disque — jamais de réseau.
    """
    profil = os.environ.get(PROFIL_ENV)
    if not profil:
        return (f"aucun profil Firefox connecté ({PROFIL_ENV} absent). Sans "
                f"session Google, les prix d'agences n'apparaissent pas et "
                f"les prix compagnie seraient rendus sans le dire.")
    if not os.path.isdir(profil):
        return (f"le profil Firefox « {profil} » ({PROFIL_ENV}) n'est pas "
                f"un répertoire.")
    return None

#: Les cookies de consentement RGPD de Google, posés dans TOUS les contextes
#: connectés — panneau de réservation ET recherches, même domaine, même
#: transport. Une seule définition : deux copies finiraient par diverger, et
#: l'une des deux voies repartirait sur consent.google.com. Sans eux,
#: /booking redirige vers consent.google.com et le panneau n'existe jamais
#: (mesuré : 0 ligne vendeur) ; une recherche y perd ses résultats (la page
#: RGPD était la cause de 99 % des timeouts de recherche en France).
CONSENTEMENT = (
    {"name": "CONSENT", "value": "YES+cb.20210720-07-p0.en+FX+410",
     "domain": ".google.com", "path": "/"},
    {"name": "SOCS", "value": "CAESEwgDEgk0ODE3Nzk3MjQaAmVuIAEaBgiA_LyaBg",
     "domain": ".google.com", "path": "/"},
)

#: Délai de navigation (`goto`, `reload`) de tout ce qui charge une page
#: Google dans ce transport : le panneau ET les recherches. Une seule valeur,
#: parce que les deux tournent sur le même Firefox à copie de profil, et que
#: deux littéraux finiraient par diverger sans que personne ne le remarque.
#: Conjecture, non mesurée : ce démarrage est plus lent que celui de l'ancien
#: Chromium anonyme des recherches (qui tenait 12 s). À confirmer au premier
#: vrai run ; la valeur vient du panneau, qui l'a déjà éprouvée.
NAVIGATION_FIREFOX_MS = 45000

#: Ce que la copie de travail NE reprend PAS, mesuré sur le profil réel du
#: 2026-10-17 (41,5 Mo au total) et non deviné :
#:
#:   startupCache  16,3 Mo │ cache2         9,5 Mo
#:   places        5,2 Mo  │ favicons       5,2 Mo
#:
#: soit 36,7 Mo de cache, d'historique et de favicons qui ne portent
#: aucune session. Ce qui reste — cookies, préférences, certificats — tient
#: sous 5 Mo, ce qui rend abordable une copie par contexte.
#:
#: `logins.*` est écarté pour une raison de SÛRETÉ et non de taille : une
#: session portée par cookie n'a aucun besoin du magasin de mots de passe,
#: et le copier en déposerait un exemplaire dans /tmp à chaque contexte.
#: `key4.db` et `cert9.db` restent, eux : Firefox s'en sert pour déchiffrer
#: des valeurs de cookies, donc les écarter casserait la session même.
#:
#: C'est une liste de REFUS et non d'autorisation, délibérément : oublier
#: un cache coûte des octets, oublier un fichier de session coûte le
#: login — l'erreur par défaut doit pencher du côté qui ne casse rien.
_HORS_SESSION = (
    "cache2", "startupCache", "shader-cache", "thumbnails", "minidumps",
    "crashes", "datareporting", "saved-telemetry-pings", "weave",
    "bookmarkbackups", "sessionstore-backups",
    # Historique et favicons : 10,5 Mo mesurés, zéro valeur de session.
    # Les suffixes `-wal` et `-shm` de SQLite doivent suivre, sans quoi la
    # copie emporterait un journal sans sa base.
    "places.sqlite*", "favicons.sqlite*",
    # Mots de passe enregistrés — voir la note de sûreté ci-dessus.
    "logins.db", "logins.json", "logins-backup.json",
    # L'empreinte de version. Un profil préparé depuis un Firefox système
    # plus récent que celui qu'embarque Playwright fait échouer le
    # lancement sur « This profile was last used with a newer version of
    # this application » — un message qui ne nomme ni cookie ni session,
    # donc qui se diagnostique mal. Firefox régénère ce fichier.
    "compatibility.ini",
)

#: Les verrous de Firefox. Recopiés tels quels, ils reproduiraient dans
#: CHAQUE exemplaire le blocage qu'on cherche justement à lever.
_VERROUS = ("lock", ".parentlock", "parent.lock")


def _copie_de_travail(profil: str, cible: str) -> str:
    """Sème en `cible` une copie privée et inscriptible de `profil`.

    Pourquoi copier plutôt qu'ouvrir le profil directement — les deux
    raisons ont été mesurées sur le run du 2026-10-17 :

    1. `launch_persistent_context` prend un verrou EXCLUSIF sur le
       répertoire. Quatre workers sur un profil partagé, et trois
       contextes sur quatre échouent sur « Firefox is already running ».
       Vingt-cinq occurrences dans ce run, vingt-trois panneaux perdus.
    2. Il ÉCRIT dans le répertoire. Le profil préparé par l'utilisateur
       était passé de 7 fichiers à 51, et de quelques Mo à 41. Un profil
       de référence doit rester une source, pas devenir un plan de
       travail.

    `symlinks=True` est load-bearing : le verrou de Firefox est un lien
    vers `hôte:+pid` qui ne résout nulle part, et suivre les liens ferait
    échouer la copie sur ce lien pendant au lieu de le recopier.
    """
    shutil.copytree(
        profil, cible, symlinks=True, dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(*_HORS_SESSION),
    )
    for nom in _VERROUS:
        chemin = os.path.join(cible, nom)
        # `islink` d'ABORD, et non `exists` seul : un lien pendant est
        # bien présent alors qu'`exists` rend False. Ne tester qu'`exists`
        # laisserait passer exactement le verrou qu'on a mesuré.
        if os.path.islink(chemin) or os.path.exists(chemin):
            os.unlink(chemin)
    return cible


async def _lancer(p, travail: str):
    """Lance Firefox sur le répertoire `travail` (indirection de test).

    `locale="en-US"` est OBLIGATOIRE, pas cosmétique : `parse_booking_options`
    ne comprend que la virgule des milliers et les ordinaux anglais (cf.
    `config.BOOKING_PANEL_LOCALE`). Une autre locale ferait lire « 1.234 »
    pour 1,234 € sans que rien ne lève.

    `timezone_id="Europe/Paris"` est le fuseau du PANNEAU, repris tel quel. Il
    a CHANGÉ pour les recherches, qui tournaient sous `America/New_York`. Si
    Google adapte son affichage au fuseau (NON MESURÉ), des heures lues avant
    et après cette bascule ne se comparent pas à l'heure près : le savoir
    avant de chercher un « bug » dans un écart avec d'anciens CSV.
    """
    return await p.firefox.launch_persistent_context(
        travail, headless=True,
        locale="en-US", timezone_id="Europe/Paris",
        viewport={"width": 1920, "height": 1080},
    )


async def _appliquer_furtif(context) -> None:
    """Applique `playwright-stealth` au CONTEXTE (indirection de test).

    Load-bearing, pas décoratif : `navigator.webdriver` passe à `False`, et
    c'est la moitié de l'interaction qui fait apparaître les prix des
    agences. Sans lui, Google sert des prix compagnie.
    """
    from playwright_stealth import Stealth

    await Stealth().apply_stealth_async(context)


@asynccontextmanager
async def contexte_connecte(profil: str | None):
    """Rend un contexte Playwright Firefox, furtif appliqué, puis le ferme.

    `profil` est une SOURCE : le contexte travaille sur sa propre copie
    privée, supprimée à la sortie — voir `_copie_de_travail`. `None` donne
    un contexte anonyme sur un répertoire vide (un profil persistant exige
    un répertoire, même quand on ne veut rien y conserver).

    Ni `user_agent` ni `--disable-blink-features` : `REALISTIC_UA` est un UA
    Chrome, incohérent avec Gecko, et le flag est propre à Chromium.
    """
    from playwright.async_api import async_playwright

    # `TemporaryDirectory` est SYNCHRONE : il enveloppe `async_playwright`
    # au lieu de partager son `async with`.
    with tempfile.TemporaryDirectory() as neuf:
        travail = (
            _copie_de_travail(profil, os.path.join(neuf, "profil"))
            if profil else neuf
        )
        async with async_playwright() as p:
            context = await _lancer(p, travail)
            try:
                await _appliquer_furtif(context)
                # Un contexte = une page chargée sur le compte, pour les
                # recherches comme pour le panneau et les sondes. Compté ICI,
                # en un seul point : compter aussi dans l'appelant ferait
                # double compte.
                compter_chargement()
                yield context
            finally:
                await context.close()
