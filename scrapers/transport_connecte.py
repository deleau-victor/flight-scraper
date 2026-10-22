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

DEUX transports, et le choix n'est pas cosmétique : `contexte_connecte` COPIE
le profil et jette la copie (les workers, qui tournent à plusieurs), tandis que
`contexte_vivant` ouvre le profil vivant LUI-MÊME sous verrou exclusif (les
sondes de frontière, seules à ce moment-là) pour que ce que Google écrit pendant
le chargement reste sur le disque.

Trois rôles de profil, à ne pas confondre : la GRAINE (`PROFIL_ENV`, préparée
à la main, strictement en lecture seule), le profil VIVANT (dérivé de la graine
une fois, puis entretenu — son cycle de vie est ici) et les copies de travail
(`_copie_de_travail`, un répertoire temporaire par contexte).
"""

from __future__ import annotations

import asyncio
import fcntl
import fnmatch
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


class VerrouIndisponible(RuntimeError):
    """Le verrou exclusif du profil vivant n'est ni prenable ni créable.

    Le SEUL refus du cycle de vie du profil vivant qui soit une indisponibilité
    PASSAGÈRE plutôt qu'une erreur de configuration, et c'est pourquoi il a son
    type : l'appelant a un repli, et chacun a le sien (la sonde de frontière
    copie la graine, `check_profil` copie le vivant sous verrou partagé). Le
    message dit donc CE QUI S'EST PASSÉ et le remède de sa cause, jamais ce que
    l'appelant doit faire : un leveur qui parle au nom d'un appelant ment chez
    les autres. `tenu` distingue les deux causes — verrou tenu par un autre
    processus (`True`, un repli qui attend ou copie a un sens) ou fichier de
    verrou impossible à créer (`False`, personne ne le tient, et tout repli qui
    passerait par ce même fichier échouerait pareillement). Les autres
    (profil étranger, vivant non inscriptible, les deux gardes de propriété
    d'`elaguer`) lèvent un `RuntimeError` nu : ce sont des erreurs de
    configuration ou de propriété, elles doivent rester bruyantes. Distinguer
    sur le TYPE, jamais sur le message.

    Un refus qui DIT, donc — et surtout pas une session déclarée `compagnie`,
    qu'on n'aurait pas constatée : ce verdict est lu par les écrivains de cache
    (`prix.declarer_origine`), donc une fausse alarme étiquette des prix au
    prix compagnie pour 24 h dans le cache de prix (`CACHE_TTL_HOURS` = 24) et
    DÉFINITIVEMENT dans les CSV, qui n'expirent pas (`models.origine_prix` ->
    `save_flights_to_csv`). Ce n'était pas « 7 et 30 jours » :
    `ROUTE_VALIDITY_TTL_DAYS` et `HUB_DISCOVERY_TTL_DAYS` ne stockent aucune
    origine de prix.

    Levée par `semer` (son verrou non pris) et par `contexte_vivant` (le sien,
    non pris ou non créable). Définie ICI, avec la surface du verrou et
    au-dessus de ses deux leveurs.
    """

    def __init__(self, message: str, *, tenu: bool = True):
        super().__init__(message)
        self.tenu = tenu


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


def _retirer_verrous(repertoire: str) -> None:
    """Retire de `repertoire` les `_VERROUS` que Firefox y aurait laissés.

    Deux appelants, une seule implémentation : la copie de travail (où les
    recopier reproduirait dans chaque exemplaire le blocage qu'on cherche
    justement à lever) et le gardien, où c'est le `.parentlock` d'une passe
    dont Firefox est mort qui arrêterait toutes les suivantes sur « Firefox is
    already running » — un profil vivant garde ce qu'on y laisse.
    """
    for nom in _VERROUS:
        chemin = os.path.join(repertoire, nom)
        # `islink` d'ABORD, et non `exists` seul : un lien pendant est
        # bien présent alors qu'`exists` rend False. Ne tester qu'`exists`
        # laisserait passer exactement le verrou qu'on a mesuré.
        if os.path.islink(chemin) or os.path.exists(chemin):
            os.unlink(chemin)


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
    _retirer_verrous(cible)
    return cible


#: Où vit le profil vivant quand `PROFIL_VIVANT_ENV` est absent : à côté de
#: l'état Google du dépôt, hors du dépôt lui-même (il porte une session vivante).
_VIVANT_DEFAUT = "~/.config/flight-scraper/profil-vivant"


def chemin_profil_vivant() -> str:
    """Le profil vivant : `PROFIL_VIVANT_ENV`, sinon `_VIVANT_DEFAUT`.

    Rendu par `realpath`, qui absolutise, normalise ET résout les liens. Les
    deux premiers d'abord : un chemin relatif ferait lever `makedirs("")`, et la
    marque de semence comme le fichier de verrou se construisent par SUFFIXE de
    ce chemin, donc un `/` final les ferait tomber DANS le profil, là où
    l'élagage et le ressemis passent.

    La résolution des liens ensuite, et c'est la raison la plus coûteuse à
    oublier : UNE seule notion du vivant. Deux chemins pour un même répertoire
    — un lien et sa cible — donneraient deux fichiers de verrou qui ne
    s'excluent pas, et deux marques dont l'une manquerait toujours. Un worker
    qui copie par l'un pendant que le gardien écrit par l'autre est exactement
    l'instantané déchiré du 2026-10-18, en silence, puisque les deux `flock`
    réussiraient. C'est pourquoi ce chemin reste la source UNIQUE : comparer un
    chemin reçu au vivant se fait par `realpath` des deux côtés, jamais par
    `abspath`.

    `realpath` d'un chemin inexistant résout ce qui existe et normalise le
    reste, donc le semis d'un vivant pas encore créé continue de marcher. Un
    profil semé AVANT ce changement sous un `PROFIL_VIVANT_ENV` pointé sur un
    lien porte sa marque à côté du lien : elle sera jugée illisible, donc le
    profil ressemé une fois, puis tout s'aligne.
    """
    brut = os.environ.get(PROFIL_VIVANT_ENV) or os.path.expanduser(_VIVANT_DEFAUT)
    return os.path.realpath(brut)


def raison_vivant_inutilisable() -> str | None:
    """Pourquoi le profil vivant ne peut pas être créé ou ouvert, ou `None`.

    Ne juge QUE le vivant. La graine reste jugée par
    `raison_profil_inutilisable` : c'est elle que le propriétaire prépare, et
    c'est elle que tous les remèdes nomment.
    """
    vivant = chemin_profil_vivant()
    if os.path.lexists(vivant) and not os.path.isdir(vivant):
        return (f"le profil vivant « {vivant} » ({PROFIL_VIVANT_ENV}) existe "
                f"mais n'est pas un répertoire. → supprime ce fichier, ou "
                f"pointe {PROFIL_VIVANT_ENV} vers un autre chemin.")
    # Le plus proche ancêtre EXISTANT : `makedirs` créera le reste, donc c'est
    # lui qui doit être inscriptible.
    existant = (vivant if os.path.isdir(vivant)
                else os.path.dirname(vivant) or ".")
    while existant and not os.path.lexists(existant):
        existant = os.path.dirname(existant)
    if not os.path.isdir(existant) or not os.access(existant, os.W_OK | os.X_OK):
        return (f"le profil vivant « {vivant} » ({PROFIL_VIVANT_ENV}) n'est "
                f"pas inscriptible : « {existant} » refuse l'écriture. → "
                f"corrige ses droits, ou pointe {PROFIL_VIVANT_ENV} vers un "
                f"répertoire que tu possèdes.")
    return None


def _entrees_copiables(graine: str) -> list[str]:
    """Les entrées de premier niveau que `_copie_de_travail` reprendrait.

    Déduite de `_HORS_SESSION` et `_VERROUS` au lieu d'être listée : une liste
    de plus se périmerait à côté de la première, et nommerait des fichiers que
    ce module n'a aucune raison de connaître.
    """
    return [nom for nom in os.listdir(graine)
            if nom not in _VERROUS
            and not any(fnmatch.fnmatch(nom, m) for m in _HORS_SESSION)]


def semis_incomplet(graine: str, vivant: str) -> bool:
    """Vrai si le vivant n'existe pas, ou s'il lui manque une entrée copiable.

    Un semis interrompu ne se répare pas par la règle de fraîcheur : la graine
    n'a pas bougé. Seul ce constat de manque le rattrape. Les entrées de
    `_HORS_SESSION` ne comptent PAS : jamais copiées, elles seraient « absentes »
    à chaque run et le profil serait ressemé à chaque run. Premier niveau
    seulement : un manque plus profond échappe à ce test.
    """
    if not os.path.isdir(vivant):
        return True
    return any(not os.path.lexists(os.path.join(vivant, nom))
               for nom in _entrees_copiables(graine))


def _semence(vivant: str) -> str:
    """La marque de semence : À CÔTÉ du vivant, jamais dedans (l'élagage)."""
    return os.path.normpath(vivant) + ".semence"


def fraicheur_graine(graine: str) -> int:
    """L'heure (ns) de la dernière écriture de la graine, accesseur PUBLIC de
    `_fraicheur_graine` : le journal de session la lit sans atteindre un nom
    privé. Le `mtime` du seul répertoire ne convient pas, voir ci-dessous."""
    return _fraicheur_graine(graine)


def date_du_semis(vivant: str) -> float | None:
    """Le `mtime` (s) de la marque de semence du vivant, ou `None` si elle
    manque : depuis quand CE vivant accumule des renouvellements. Un ressemis
    remet cette horloge à zéro sans toucher l'âge de la graine. Un `stat`,
    aucun contenu lu."""
    try:
        return os.stat(_semence(vivant)).st_mtime
    except OSError:
        return None


def _fraicheur_graine(graine: str) -> int:
    """L'heure de la dernière écriture de la graine : le plus récent `mtime`
    entre le répertoire et ses entrées copiables de premier niveau.

    Le `mtime` d'un répertoire ne change qu'à la création, la suppression ou
    le renommage d'une entrée. Or `copier_profil.main()` fait un `copy2` PAR-
    DESSUS des fichiers qui existent déjà : le répertoire ne bouge pas, et le
    ressemis n'aurait jamais lieu. `copy2` préserve le `mtime` de la source,
    donc les entrées portent l'âge des données de session elles-mêmes. Que des
    métadonnées (`stat`) : aucun contenu lu, aucun nom de fichier écrit ici.
    Mêmes entrées que la copie : un cache réécrit ne porte aucune session.
    """
    plus_recent = os.stat(graine).st_mtime_ns
    for nom in _entrees_copiables(graine):
        plus_recent = max(
            plus_recent,
            os.stat(os.path.join(graine, nom), follow_symlinks=False).st_mtime_ns)
    return plus_recent


def _refuser_un_profil_etranger(vivant: str) -> None:
    """Lève si `vivant` existe, sans marque, avec une entrée de `_HORS_SESSION`.

    `_copie_de_travail` ne copie JAMAIS ce que `_HORS_SESSION` nomme : l'absence
    de ces entrées est l'empreinte de notre semis. Un répertoire sans marque qui
    en porte une (`places.sqlite`, `bookmarkbackups`, `cache2`…) n'a pas pu être
    produit par nous : c'est le profil de quelqu'un d'autre, typiquement le vrai
    profil Firefox sur lequel `PROFIL_VIVANT_ENV` a été pointé par erreur. Le
    semer lui poserait la marque, donc fournirait à `elaguer` la preuve de
    propriété qu'il exige, et l'élagage y détruirait l'historique et les
    sauvegardes de marque-pages. La marque PRIME : un vivant à nous, où Firefox
    a refabriqué ses caches, doit pouvoir être ressemé. Un répertoire vide, ou
    un semis interrompu (nos fichiers, aucune entrée exclue), passent.
    """
    if os.path.isfile(_semence(vivant)) or not os.path.isdir(vivant):
        return
    if any(fnmatch.fnmatch(nom, m) for nom in os.listdir(vivant)
           for m in _HORS_SESSION):
        raise RuntimeError(
            f"semis refusé : « {vivant} » ({PROFIL_VIVANT_ENV}) existe sans "
            f"marque de semence mais porte des caches ou un historique que "
            f"notre semis ne produit jamais : ce n'est pas le profil vivant, "
            f"c'est un profil qui sert à autre chose. → efface ce répertoire "
            f"si c'est bien un reste à toi, ou pointe {PROFIL_VIVANT_ENV} "
            f"vers un autre chemin.")


def _vider_le_vivant(vivant: str) -> None:
    """Vide `vivant` de TOUTES ses entrées ; ce qui est à côté reste.

    LE RESSEMIS REMPLACE, IL NE FUSIONNE PAS — et il fusionnait. Mesuré à la
    revue de branche : `_copie_de_travail` est un `copytree(dirs_exist_ok=True)`,
    donc il écrase ce que la graine porte et CONSERVE tout le reste. Après une
    passe de gardien, le vivant porte les journaux et les segments partagés que
    Firefox y a écrits ; un ressemis y remettait des bases neuves SANS retirer
    les anciens — la base remplacée par celle de la graine, et un journal de
    557 496 octets de la génération précédente survivant à côté d'elle. C'est,
    sur le vivant, l'état mixte que `copier_profil` REFUSE de produire sur la
    graine (« des écritures n'ont pas été reportées dans la base. Les copier
    séparément peut les désynchroniser »), fabriqué par le remède que la spec
    prescrit CONTRE le déchirement.

    Et « une fermeture propre vide le journal » ne bornerait rien : les `-wal`
    et les `-shm` de `permissions` et de `webappsstore` ne sont JAMAIS dans
    `copier_profil.FICHIERS`, donc leur version périmée survivait à CHAQUE
    ressemis, quelle que soit la réponse sur la fermeture.

    PREUVE DE PROPRIÉTÉ : la même qu'`elaguer`, au même endroit et sous le même
    verrou — `semer` vient d'appeler `_refuser_un_profil_etranger`. Ce qui
    autorise les suppressions de l'élagage autorise celle-ci.

    La marque de semence et le fichier de verrou vivent À CÔTÉ du répertoire
    (décision de la tâche 1) : le vidage ne les touche pas. Il ouvre en revanche
    une fenêtre, et il faut la dire : un processus qui meurt entre le vidage et
    la copie laisse un vivant VIDE sous une marque intacte. La règle de
    fraîcheur ne rattrape pas ce cas (la graine n'a pas bougé) ; `semis_incomplet`
    le rattrape, et c'est exactement ce pour quoi il existe — vérifié par
    exécution, pas supposé.

    Premier niveau, comme l'élagage, mais la suppression est RÉCURSIVE : un
    sous-répertoire part avec son contenu, sans quoi un fichier de la génération
    précédente survivrait sous un répertoire que la graine porte aussi. Un lien
    est délié sans être suivi : on ne détruit pas ce qu'il vise.

    ET LA MARQUE EST EXIGÉE, car la preuve n'a pas suivi la casse. Relevé à la
    re-revue de la passe finale : `_refuser_un_profil_etranger` est une
    empreinte de *profil Firefox*, pas une preuve d'authorship. Un répertoire
    qui n'est ni un profil Firefox ni le nôtre — aucune marque, aucune entrée
    de `_HORS_SESSION`, un répertoire de travail sur lequel `PROFIL_VIVANT_ENV`
    a été pointé par erreur — la passe. Avant ce correctif cela coûtait sept
    fichiers en trop ; le vidage le DÉTRUIRAIT. Donc on ne vide que ce qu'on a
    semé : sans marque, `semer` copie par-dessus comme avant, sept fichiers en
    trop et jamais une perte. Un PREMIER semis n'a de toute façon rien à vider.
    """
    if not os.path.isfile(_semence(vivant)):
        return
    for nom in os.listdir(vivant):
        chemin = os.path.join(vivant, nom)
        if os.path.isdir(chemin) and not os.path.islink(chemin):
            shutil.rmtree(chemin)
        else:
            os.unlink(chemin)


def semer(graine: str, vivant: str) -> None:
    """Dérive le vivant de la graine, sous verrou exclusif, puis marque la date.

    Le vivant est VIDÉ avant la copie (`_vider_le_vivant`) : un ressemis
    REMPLACE, il ne fusionne pas — voir là-bas ce que la fusion fabriquait.

    Le vivant est créé en `0700` : il porte des cookies de session vivants.
    `chmod` APRÈS la copie, car `copytree` recopie les droits du répertoire
    source sur la cible.

    CONTRAT DE VERROU : `semer` et `profil_de_travail` PRENNENT le verrou ;
    `elaguer` EXIGE qu'il soit déjà tenu. Ne jamais appeler l'un sous l'autre :
    deux `open()` du même fichier dans un même processus s'excluent, donc un
    appelant qui tient déjà l'exclusif et appelle `semer` gèlerait en silence.
    Le verrou est pris NON BLOQUANT pour cette raison : un gel muet devient une
    `VerrouIndisponible` qui se lit (verrou tenu par une sonde qui copie, ou par
    l'appelant lui-même) — ce type-là et non un `RuntimeError` nu, parce que
    c'est le seul refus d'ici dont la réponse soit « rabats-toi sur la graine »,
    et qu'un appelant doit pouvoir le distinguer des refus de propriété. S'il
    n'est pas tenu, on lève au lieu de semer à découvert (`verrou_profil` rend
    `False` et exécute quand même son corps).

    La marque est écrite en DERNIER : un semis interrompu n'en laisse pas, et
    se refait. Elle porte la fraîcheur lue AVANT la copie : une graine
    retouchée pendant le semis paraîtra plus fraîche au run suivant.
    """
    fraicheur = _fraicheur_graine(graine)
    os.makedirs(os.path.dirname(os.path.normpath(vivant)) or ".", exist_ok=True)
    with verrou_profil(vivant, exclusif=True, bloquant=False) as pris:
        if not pris:
            raise VerrouIndisponible(
                f"verrou exclusif du profil vivant « {vivant} » non pris : "
                f"semis refusé. → relance ; si cela persiste, un processus "
                f"tient « {os.path.normpath(vivant)}.verrou » (ou l'appelant "
                f"le tient déjà : `semer` prend son verrou lui-même, ne "
                f"l'appelle pas sous `verrou_profil`).")
        _refuser_un_profil_etranger(vivant)
        os.makedirs(vivant, mode=0o700, exist_ok=True)
        # APRÈS la preuve de propriété, et jamais avant : c'est elle qui
        # autorise une suppression, ici comme dans l'élagage.
        _vider_le_vivant(vivant)
        _copie_de_travail(graine, vivant)
        os.chmod(vivant, 0o700)
        marque = _semence(vivant)
        os.makedirs(os.path.dirname(marque) or ".", exist_ok=True)
        tmp = marque + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(str(fraicheur))
        os.replace(tmp, marque)


def graine_plus_fraiche(graine: str, vivant: str) -> bool:
    """Vrai si la graine a bougé depuis le dernier semis, ou si la marque manque.

    C'est le geste du propriétaire — se reconnecter, recopier la graine — qui
    doit prendre effet au run suivant, pas à la mort de la session. Une marque
    illisible vaut une marque absente : on ressème, le coût d'une erreur.
    """
    try:
        with open(_semence(vivant)) as f:
            vu = int(f.read().strip())
    except (OSError, ValueError):
        return True
    return _fraicheur_graine(graine) > vu


def elaguer(vivant: str) -> int:
    """Supprime du vivant les caches de `_HORS_SESSION` ; rend leur nombre.

    DESTRUCTIF, contrairement à la copie : `_HORS_SESSION` était une liste de
    refus de copie, où y oublier un fichier de session coûtait des octets. Ici
    elle devient une liste de suppression dans un profil qui RESTE, et la même
    erreur coûte le login. Même liste, jamais une seconde ; premier niveau
    seulement, et un lien est délié sans être suivi.

    CONTRAT DE VERROU : ne prend PAS le verrou, l'appelant (le gardien) doit
    déjà tenir l'exclusif — un second `flock` sur un autre descripteur
    s'attendrait lui-même. Donc jamais sous `semer` ni `profil_de_travail`,
    qui prennent le leur.

    PREUVE DE PROPRIÉTÉ : `vivant` vient d'une variable d'environnement posée à
    la main ; pointée sur le vrai profil Firefox du propriétaire, l'élagage y
    détruirait historique et sauvegardes de marque-pages, sans retour. La
    marque que `semer` écrit en DERNIER dit que ce répertoire est le nôtre : sans
    elle, on refuse. Un lien est refusé aussi : on ne détruit pas ce qu'il vise.

    LA GARDE DE LIEN EST DEVENUE INATTEIGNABLE DEPUIS LA PRODUCTION, et il faut
    le dire plutôt que de laisser croire qu'elle protège encore quelque chose
    ici : `chemin_profil_vivant` rend un `realpath`, donc tout appelant du dépôt
    passe un chemin déjà résolu, jamais un lien. Elle reste pour un appel direct
    (ses deux tests), et la preuve de propriété ne dépend pas d'elle : un
    `PROFIL_VIVANT_ENV` pointé sur un lien vers le vrai profil Firefox est
    refusé par la marque absente ici, et par `_refuser_un_profil_etranger` au
    semis. Ne pas la retirer pour autant — elle ne coûte qu'un `islink`, et une
    garde destructrice se retire en dernier, pas en premier.
    """
    # `islink("lien/")` suit le lien et rend False : normaliser d'abord.
    vivant = os.path.normpath(vivant)
    if os.path.islink(vivant):
        raise RuntimeError(
            f"élagage refusé : « {vivant} » est un lien. → pointe "
            f"{PROFIL_VIVANT_ENV} vers le répertoire lui-même.")
    if not os.path.isfile(_semence(vivant)):
        raise RuntimeError(
            f"élagage refusé : « {vivant} » ne porte pas la marque de semence "
            f"« {_semence(vivant)} », donc rien ne prouve que ce répertoire "
            f"soit le profil vivant. → vérifie que {PROFIL_VIVANT_ENV} ne "
            f"pointe pas sur ton profil Firefox ; sinon relance un run pour "
            f"qu'il le sème.")
    supprimes = 0
    for nom in os.listdir(vivant):
        if not any(fnmatch.fnmatch(nom, m) for m in _HORS_SESSION):
            continue
        chemin = os.path.join(vivant, nom)
        if os.path.isdir(chemin) and not os.path.islink(chemin):
            shutil.rmtree(chemin)
        else:
            os.unlink(chemin)
        supprimes += 1
    return supprimes


def profil_de_travail() -> str | None:
    """Le profil vivant, semé s'il le faut ; `None` si la graine est inutilisable.

    LA RÉSOLUTION DE LA SONDE DE FRONTIÈRE, et d'elle seule. Les workers
    passent par `profil_de_travail_sans_semis`, qui ne sème jamais : voir
    là-bas pourquoi le semis appartient à la frontière.

    Ressème si le semis est incomplet OU si la graine est plus fraîche : deux
    causes indépendantes (un semis interrompu laisse une marque absente mais
    une graine immobile ; une graine retouchée laisse un vivant complet).
    `None` exactement quand `raison_profil_inutilisable` parle : un seul juge.
    Ne prend le verrou exclusif que s'il sème (via `semer`) ; ne pas l'appeler
    sous un verrou déjà tenu sur le vivant.

    SÉQUENCE DU GARDIEN : `profil_de_travail()` d'abord (il sème et pose la
    marque), PUIS le verrou exclusif, PUIS `elaguer`. `elaguer` exige la marque
    que seul un semis a pu poser, et le verrou que `semer` ne peut pas prendre
    en dessous.

    Deux conditions DISTINCTES, deux réponses : une graine inutilisable est une
    situation prévue (`None`, le repli anonyme que le panneau tolère) ; un
    chemin vivant inutilisable est une erreur de configuration, et lève
    `RuntimeError` avec le remède de `raison_vivant_inutilisable` plutôt que de
    laisser sortir une `OSError` nue de `makedirs`.
    """
    if raison_profil_inutilisable() is not None:
        return None
    raison = raison_vivant_inutilisable()
    if raison is not None:
        raise RuntimeError(raison)
    graine = os.environ[PROFIL_ENV]
    vivant = chemin_profil_vivant()
    if semis_incomplet(graine, vivant) or graine_plus_fraiche(graine, vivant):
        semer(graine, vivant)
    return vivant


def profil_de_travail_sans_semis() -> str | None:
    """Le profil vivant pour un WORKER : jamais semé, aucun verrou pris.

    UN WORKER NE SÈME JAMAIS, et ce n'est pas une prudence, c'est le découpage
    même : le semis est le travail de la sonde de frontière, le seul moment où
    aucun worker ne tourne et où l'exclusivité est donc gratuite. Semer au
    milieu d'une phase, c'est muter le répertoire que trois autres workers
    copient — précisément ce que ce découpage existe pour éviter.

    Et il n'y a RIEN À GAGNER à le faire là. Si la graine devient plus fraîche
    en cours de run (le propriétaire recopie son profil), le vivant reste
    parfaitement utilisable : il porte une session, simplement un peu plus
    ancienne, et la frontière suivante la rafraîchira. La ressemer ici prendrait
    l'exclusif NON BLOQUANT de `semer` pendant que des workers tiennent leur
    partagé, donc offrirait une `VerrouIndisponible` à une recherche — une offre
    perdue pour un rafraîchissement sans urgence. La fraîcheur de la graine
    n'est donc même pas consultée.

    UNE FONCTION DISTINCTE et non un drapeau sur `profil_de_travail` : ce n'est
    pas le même CONTRAT. L'autre sème et prend le verrou exclusif, celle-ci lève
    et ne verrouille rien ; un drapeau rendrait conditionnelle la phrase
    « `profil_de_travail` PREND le verrou », donc illisible au site d'appel, là
    où le nom se lit sans ouvrir le module.

    `None` exactement quand `raison_profil_inutilisable` parle — identique à
    `profil_de_travail`, et c'est load-bearing : c'est ce `None` que
    `_choisir_profil` tolère pour le repli anonyme DÉLIBÉRÉ du panneau.

    Un vivant absent ou incomplet LÈVE, bruyamment. Le cas ne peut pas arriver
    dans un run nominal, la sonde de frontière semant avant toute phase : s'il
    arrive, c'est une anomalie qu'il faut dire, et la rattraper en silence
    serait justement le semis qu'on vient d'interdire.
    """
    if raison_profil_inutilisable() is not None:
        return None
    # Même juge que `profil_de_travail`, pour la même raison : un chemin vivant
    # inutilisable est une erreur de configuration, et son remède vaut mieux
    # qu'une `OSError` nue — ici celle d'`os.open` sur le fichier de verrou,
    # que la copie ouvrira juste après.
    raison = raison_vivant_inutilisable()
    if raison is not None:
        raise RuntimeError(raison)
    graine = os.environ[PROFIL_ENV]
    vivant = chemin_profil_vivant()
    if semis_incomplet(graine, vivant):
        raise RuntimeError(
            f"profil vivant « {vivant} » ({PROFIL_VIVANT_ENV}) absent ou "
            f"incomplet au milieu d'une phase, et un worker ne sème jamais : "
            f"le semis appartient à la sonde de frontière, seul moment où "
            f"aucun worker ne copie. → relance un run, sa première frontière "
            f"sèmera ; si cela persiste, `check_profil` dira ce qui manque.")
    return vivant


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


async def _copier_sous_verrou(profil: str, cible: str) -> str:
    """Copie `profil` vers `cible`, sous verrou PARTAGÉ si c'est le vivant.

    SEULEMENT si c'est le vivant : `contexte_connecte` reçoit aussi la graine
    (le repli de la sonde de session, quand l'exclusif du vivant n'est pas
    prenable), et la graine est strictement en lecture seule — rien n'y écrit,
    donc rien n'y est à protéger, et un verrou de plus y ferait attendre pour
    rien. `_copie_de_travail` reste GÉNÉRIQUE : c'est l'appelant qui verrouille.

    PARTAGÉ, et c'est l'inverse du choix du gardien, délibérément : lui refuse
    d'attendre, parce qu'un run entier se garerait derrière le verrou d'un autre
    processus et qu'il a un vrai repli. Un worker n'a aucun repli et rien
    d'autre à faire, et ce que le verrou empêche est l'instantané déchiré — un
    magasin copié pendant que Firefox y écrit, la faute qui a faussé trois
    diagnostics le 2026-10-18.

    DONC BLOQUANT, et voici la vraie fenêtre d'attente — la première version de
    ce commentaire disait « moins d'une seconde », faux d'un facteur ~50. Le
    seul tenant possible est une sonde de frontière (`contexte_vivant`), et elle
    tient son exclusif pendant TOUTE sa passe : `_retirer_verrous`, le lancement
    de Firefox, le `page.goto` plafonné par `NAVIGATION_FIREFOX_MS` (45 s) et
    les 3 s d'attente de redirection, soit jusqu'à ~48 s. `check_profil` en est un
    aussi, hors run, sous le même exclusif non bloquant (`contexte_vivant`), et
    sa fenêtre est PLUS LONGUE : avec `--panneau`, sa mesure enchaîne un `goto`
    de 30 s, 3 s d'attente, un second `goto` de 30 s et 15 s d'attente du
    panneau, soit jusqu'à ~78 s. La première version de cette phrase disait
    « la durée d'une passe de sonde, pas davantage » : faux de ~30 s pour
    l'invocation que `copier_profil` recommande.

    Attendre ~48 s vaut quand même mieux qu'échouer, et pour une raison de
    COÛT, pas de confort : un worker qui renonce perd l'offre, donc le
    chargement de page déjà dépensé sur un compte bridé une fois, et il faudra
    en dépenser un autre pour la refaire. Attendre ne coûte que du temps, et
    aboutit. L'attente est sans borne et MUETTE, et c'est assumé : la mesurer
    demanderait un non-bloquant avec réessai, de la mécanique pour un cas que le
    séquencement de `main.py` rend rare — la contention est inter-processus
    seulement (deux runs simultanés, ou un outil du propriétaire), aucune phase
    de workers ne chevauchant une frontière dans un même processus.

    Le verrou n'enveloppe QUE la copie, et le tenir plus longtemps serait une
    régression silencieuse : l'exclusif du gardien est non bloquant, donc un
    partagé tenu pendant toute la passe d'un worker le ferait se rabattre sur
    la graine à chaque frontière de phase — le projet n'aurait plus d'effet.

    `verrou_profil_async` et non `verrou_profil` : quatre sondes de session
    `await` dans une boucle déjà en marche, et les recherches tournent sous
    `asyncio` ; un `flock` bloquant appelé là figerait la boucle entière.
    """
    # `realpath` des DEUX côtés, et le verrou posé sur le chemin canonique et
    # non sur celui reçu. Deux fautes distinctes, un seul symptôme : un vivant
    # désigné par un lien ne serait pas reconnu (donc copié sans verrou), ou
    # serait verrouillé sur « lien.verrou », un fichier que le gardien ne
    # regarde pas — un `flock` qui réussit et n'exclut personne.
    vivant = chemin_profil_vivant()
    if os.path.realpath(profil) != vivant:
        return _copie_de_travail(profil, cible)
    async with verrou_profil_async(vivant, exclusif=False) as pris:
        if not pris:
            # Inatteignable tant que le verrou est BLOQUANT ci-dessus : seul
            # `bloquant=False` rend `False`. Mais `verrou_profil_async` exécute
            # son corps dans les deux cas, donc ignorer la valeur rendue ferait
            # copier à découvert en silence le jour où quelqu'un le passerait
            # en non bloquant — une faute déjà commise sur cette branche.
            raise RuntimeError(
                f"verrou partagé du profil vivant « {vivant} » "
                f"({PROFIL_VIVANT_ENV}) non pris : copie refusée, car Firefox "
                f"pourrait y écrire pendant la copie. → relance ; si cela "
                f"persiste, le verrou de la copie a été passé en non bloquant, "
                f"alors qu'un worker doit ATTENDRE (il n'a aucun repli).")
        return _copie_de_travail(profil, cible)


@asynccontextmanager
async def contexte_connecte(profil: str | None):
    """Rend un contexte Playwright Firefox, furtif appliqué, puis le ferme.

    `profil` est une SOURCE : le contexte travaille sur sa propre copie
    privée, supprimée à la sortie — voir `_copie_de_travail`. `None` donne
    un contexte anonyme sur un répertoire vide (un profil persistant exige
    un répertoire, même quand on ne veut rien y conserver), et ne prend AUCUN
    verrou : il n'y a aucun profil à protéger.

    Ni `user_agent` ni `--disable-blink-features` : `REALISTIC_UA` est un UA
    Chrome, incohérent avec Gecko, et le flag est propre à Chromium.
    """
    from playwright.async_api import async_playwright

    # `TemporaryDirectory` est SYNCHRONE : il enveloppe `async_playwright`
    # au lieu de partager son `async with`.
    with tempfile.TemporaryDirectory() as neuf:
        travail = (
            await _copier_sous_verrou(profil, os.path.join(neuf, "profil"))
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


@asynccontextmanager
async def contexte_vivant():
    """Rend un contexte Playwright Firefox ouvert SUR le profil vivant.

    Aucune copie, et c'est tout le propos. Mesuré le 2026-10-21 : Firefox écrit
    557 Ko dans le journal de son magasin de cookies pendant UN chargement de
    page, et `contexte_connecte` travaille sur une copie supprimée à la sortie
    — ces 557 Ko partaient donc intégralement à la poubelle. Ici le profil
    reste. Ce gestionnaire n'affirme PAS pour autant que la session soit
    renouvelée : les 557 Ko prouvent que Firefox ÉCRIT, pas que ces écritures
    PROLONGENT quoi que ce soit. C'est le journal de frontière, sur de vrais
    runs, qui répondra.

    Ne prend aucun argument : le chemin vient de `profil_de_travail`, comme
    partout ailleurs, et un paramètre inviterait un appelant à ouvrir un autre
    répertoire que le vivant — donc à élaguer ailleurs.

    SÉQUENCE DE VERROU, dans cet ordre et pas un autre : `profil_de_travail`
    HORS de tout verrou (il prend le sien pour semer), PUIS le verrou
    exclusif, PUIS `elaguer` SOUS ce verrou (il l'EXIGE, et il exige aussi la
    marque de semence que seul `profil_de_travail` a pu poser). Intervertir les
    deux premiers gèlerait sans message ni trace : deux `open()` du même
    fichier dans un même processus s'excluent.

    Le verrou est pris NON BLOQUANT. À une frontière de phase aucun worker ne
    tourne, donc un verrou tenu l'est par un AUTRE processus (un `check_profil`
    lancé à la main) : l'attendre garerait le run entier derrière lui, et
    rendrait le repli de l'appelant inatteignable.
    """
    vivant = profil_de_travail()
    if vivant is None:
        # Pas `VerrouIndisponible` : celle-ci invite l'appelant à copier la
        # graine, et c'est précisément la graine qui manque — le repli serait
        # mort-né. Le remède vient du juge unique.
        raise RuntimeError(f"profil vivant impossible : "
                           f"{raison_profil_inutilisable()}")
    acquis = False
    try:
        async with verrou_profil_async(vivant, exclusif=True,
                                       bloquant=False) as pris:
            # Posé APRÈS l'acquisition : il distingue une `OSError` du verrou
            # (traduite ci-dessous) d'une `OSError` du corps, qui doit sortir
            # telle quelle. Les confondre ferait d'un disque plein pendant
            # l'élagage un « verrou indisponible », donc un faux repli.
            acquis = True
            if not pris:
                raise VerrouIndisponible(
                    f"verrou exclusif du profil vivant « {vivant} » déjà tenu, "
                    f"donc ouverture refusée. → il se libère à la fin de la "
                    f"passe de l'autre processus (une sonde de frontière, un "
                    f"`check_profil` lancé à la main ou un second run).")
            # Le `.parentlock` d'une passe dont Firefox est mort : sur une
            # copie jetée la question ne se posait pas, sur un profil qui
            # reste il arrêterait toutes les passes suivantes.
            _retirer_verrous(vivant)
            from playwright.async_api import async_playwright

            async with async_playwright() as p:
                context = await _lancer(p, vivant)
                try:
                    await _appliquer_furtif(context)
                    # Même point de comptage que `contexte_connecte`, que le
                    # gardien n'emprunte plus : sans cet appel le run perd dix
                    # à quatorze unités au compteur anti-bridage, le seul
                    # dispositif qui ait vu venir le bridage du 2026-10-18.
                    compter_chargement()
                    yield context
                finally:
                    await context.close()
                    # APRÈS la fermeture, et JAMAIS avant : élaguer pendant que
                    # Firefox tourne lui retirerait ses fichiers sous les pieds.
                    # Dans le `finally`, parce que le profil RESTE : les caches
                    # d'une passe qui a levé — une session morte, le cas
                    # ordinaire — s'accumuleraient sans borne.
                    #
                    # Et dans son propre `try` : l'élagage est de l'ENTRETIEN
                    # alors que le corps produit un VERDICT, et la sonde fait
                    # son `return page.url` DANS ce `async with`. Une exception
                    # d'ici jetterait donc un verdict déjà obtenu, que
                    # `controler_session` convertirait en `compagnie` : la
                    # fausse alarme même que `VerrouIndisponible` existe pour
                    # éviter, au prix de 24 h de cache de prix étiqueté et de
                    # lignes de CSV étiquetées pour toujours. Le
                    # déclencheur n'est pas exotique — un fichier qui disparaît
                    # sous `rmtree` donne une `OSError`. On avale et on DIT.
                    # Le verrou exclusif est encore tenu ici (le `async with`
                    # du verrou englobe ce `finally`), donc le contrat
                    # d'`elaguer` reste satisfait. L'alarme passe par `print`
                    # et non par le journal de session : celui-ci importe ce
                    # module, l'inverse formerait un cycle.
                    try:
                        elaguer(vivant)
                    except Exception as panne:
                        print(f"⚠️  Élagage du profil vivant "
                              f"« {vivant} » impossible ({panne}) : ses caches "
                              f"vont grossir sans borne. Le verdict de session "
                              f"de cette passe, lui, est intact. → vérifie que "
                              f"{PROFIL_VIVANT_ENV} pointe bien sur le profil "
                              f"vivant, puis relance un run pour qu'il le "
                              f"resème ; `check_profil` le dira.")
    except OSError as erreur:
        if acquis:
            raise
        raise VerrouIndisponible(
            f"verrou exclusif du profil vivant « {vivant} » impossible à "
            f"créer ({erreur}) : rien ne garantirait qu'un autre processus "
            f"n'écrive dans le profil pendant que Firefox y écrit. → vérifie "
            f"que « {os.path.dirname(os.path.normpath(vivant))} » existe et "
            f"t'appartient, ou pointe {PROFIL_VIVANT_ENV} ailleurs.",
            tenu=False) from erreur
