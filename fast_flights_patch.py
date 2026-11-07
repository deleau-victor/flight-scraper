"""
Monkey-patch fast-flights pour :
1. Remplacer son transport par `contexte_connecte` (Firefox, copie privée d'un
   profil Google connecté, playwright-stealth appliqué au contexte) et lui
   donner des timeouts dissociés. Le profil vient de FLIGHT_SCRAPER_FIREFOX_PROFILE ;
   sans lui la recherche LÈVE, elle ne se rabat jamais sur un contexte anonyme
   (elle rendrait des prix compagnie sans le dire).
2. Réécrire le jeton `tfu` de l'URL (`url_avec_jeton`) : les prix des agences
   n'apparaissent qu'avec ce jeton ET la session connectée, jamais l'un sans l'autre.
3. Pré-positionner le consent RGPD Google (cause de 99% des timeouts en France)
4. Injecter `type=1` (IATA) dans chaque Airport du protobuf TFS — fast-flights v2
   sérialise `Airport{airport=code}` mais Google attend `Airport{type=1, airport=code}`.
   Pour les hubs majeurs (CDG/LIM/MAD) Google infère le type. Pour les exotiques
   (CUZ/AQP/...) sans le discriminateur, Google retombe sur "no results" → timeout.

À importer AVANT toute utilisation de fast-flights.
"""

import asyncio
import os
import re
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import fast_flights.local_playwright as fl_pw
import fast_flights.flights_impl as fl_impl

from scrapers import journal_session, prix
from scrapers.transport_connecte import (
    CONSENTEMENT, NAVIGATION_FIREFOX_MS, PROFIL_ENV, VerrouIndisponible,
    chemin_profil_vivant, contexte_connecte, contexte_vivant, fraicheur_graine,
    graine_plus_fraiche, profil_de_travail_sans_semis,
    raison_profil_inutilisable, semer, semis_incomplet, verrou_profil_async,
)


#: Navigation : la valeur du transport Firefox, partagée avec le panneau
#: (`NAVIGATION_FIREFOX_MS`). C'est le transport qui a changé, pas le réseau :
#: les 12 s d'avant étaient réglées pour un Chromium anonyme. Que Firefox sur
#: copie de profil soit plus lent à charger est une CONJECTURE, non mesurée
#: (voir `transport_connecte`) ; ramener ce délai à 12 s sans l'avoir
#: mesuré risque de faire expirer des recherches qui aboutissent.
GOTO_TIMEOUT_MS = NAVIGATION_FIREFOX_MS
WAIT_FOR_TIMEOUT_MS = 12000    # sélecteur de résultats : pages chargent en 3-5s
                               # quand stealth marche, et timeout = CAPTCHA quand
                               # stealth échoue (rallonger ne sauve rien).

# User-Agent Chrome récent réaliste (Windows 10 x64, le plus banal possible).
# N'est PLUS utilisé par le transport des recherches (Firefox/Gecko : un UA
# Chrome y serait incohérent). Reste exporté pour `google_session.py`, qui
# lance encore un Chromium. Le furtif, lui, est désormais appliqué par `contexte_connecte`,
# pas ici. Stealth lit un UA depuis le context et patche
# `navigator.userAgent`, `navigator.userAgentData`, `Sec-CH-UA` en cohérence.
REALISTIC_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

#: Le jeton `tfu` sans lequel Google Flights n'affiche pas les prix des
#: agences. Mesuré, même itinéraire, même minute : anonyme, les deux jetons
#: rendent 676 € ; connecté, le jeton de production rend 676 € et celui-ci
#: 571 €. Il ne suffit pas seul (157 vols tombent à 11) : il va avec la
#: session de `contexte_connecte`.
JETON_PRIX_OTA = "EgYIACACKAkiAA"


def url_avec_jeton(url: str) -> str:
    """Rend `url` avec `tfu` forcé à `JETON_PRIX_OTA`.

    L'URL arrive assemblée avec le jeton de production. Réécriture par
    analyse de la requête et non par substitution de chaîne : ce jeton
    pourrait changer, et une URL qui n'en porte pas doit en recevoir un.
    """
    p = urlparse(url)
    q = parse_qs(p.query, keep_blank_values=True)
    q["tfu"] = [JETON_PRIX_OTA]
    return urlunparse(p._replace(query=urlencode(q, doseq=True)))


# ============ Régime de prix : la session vit-elle encore ? ============
#
# Avec une session Google vivante le scraper lit des prix d'AGENCE ; sans elle,
# des prix COMPAGNIE, jusqu'à 37 % plus chers. Si la session meurt au milieu
# d'un run, rien ne casse : les prix montent, et une hausse de 100 € par ligne
# ressemble à une hausse du marché. Ce bloc est le garde-fou.
#
# Il constate la MORT DE SESSION (une navigation vers myaccount.google.com), il
# n'infère pas le régime d'après les prix : le jeton d'URL est le nôtre et ne
# bouge pas, la session est donc la seule variable, et elle se constate.
#
# Le contrôle a lieu aux FRONTIÈRES DE PHASE (cf. `main.py`), jamais en cours de
# phase : le dommage d'une session morte reste borné à une phase, et le coût
# est de quelques pages par run. Chaque phase écrit donc avec l'origine
# déclarée à SA frontière ; les écrivains la lisent AVANT leur appel réseau
# (jamais à l'écriture, où une bascule survenue pendant la requête étiquetterait
# « ota » un prix compagnie).

_PAGE_SESSION = "https://myaccount.google.com/"

_regime: str | None = None
_basculements = 0


def regime_courant() -> str:
    """Le régime de la dernière vérification ; `compagnie` tant qu'aucune n'a
    prouvé la session vivante (même défaut que `prix.origine_courante`)."""
    return _regime or prix.COMPAGNIE


def basculements() -> int:
    """Nombre de changements de régime constatés dans ce run."""
    return _basculements


def _remede() -> str:
    # Une seule source du remède : celui de `check_profil`, que le propriétaire
    # connaît déjà.
    from check_profil import _REMEDE

    return _REMEDE


def _noter_regime(regime: str, *, phase: str = "", detail: str = "") -> None:
    """Enregistre le régime constaté, le DÉCLARE aux écrivains de cache, et
    l'annonce — une fois par bascule, et une fois si le run commence pauvre.

    Un run ENTIÈREMENT en régime pauvre ne produit aucune bascule : un
    détecteur de transitions resterait muet au pire moment, d'où l'annonce
    dès la première observation. Un run qui commence riche est silencieux.
    """
    global _regime, _basculements
    prix.declarer_origine(regime)          # lève sur une origine inconnue
    precedent, _regime = _regime, regime
    if regime == precedent:
        return
    avant = f" avant {phase}" if phase else ""
    if precedent is not None:
        _basculements += 1
    if regime == prix.COMPAGNIE:
        if precedent is None:
            print(f"⚠️  PRIX COMPAGNIE{avant} : le run démarre sans session "
                  f"Google vivante — tous les prix sont des prix compagnie, "
                  f"jusqu'à 37 % plus chers que ceux d'agence.")
        else:
            print(f"⚠️  La session Google est morte{avant} : bascule de "
                  f"régime vers les prix COMPAGNIE (jusqu'à 37 % plus chers). "
                  f"Les prix d'avant et d'après ne se comparent pas ; une "
                  f"hausse n'est pas celle du marché. Les prix de la phase "
                  f"précédente, vérifiée vivante à son début, peuvent "
                  f"contenir des prix compagnie étiquetés d'agence.")
        if detail:
            print(f"  {detail}")
        print(f"  → {_remede()}")
    elif precedent is not None:
        print(f"✅ Session Google rétablie{avant} : retour au prix d'agence. "
              f"Les phases faites sans session restent au prix compagnie.")


def rapport_regime(*, lignes_hors_agence: int | None = 0,
                   equivalence_hors: int = 0,
                   panneaux_audites: int = 0) -> str:
    """Une ligne de fin de run : le régime sous lequel il s'est terminé.

    Vide si le run n'a jamais constaté de régime (modes sans réseau).

    « Agence sur tout le run » est un CERTIFICAT, et il exige une preuve côté
    PRIX : le régime se déduit de la session, jamais du contenu de la page.
    Session vivante et prix OTA pas encore descendus donnent 676 € étiqueté
    `ota`, session vivante à chaque frontière. Le certificat est donc refusé
    dès que :

      * une ligne du classement n'est pas au prix d'agence
        (`lignes_hors_agence` : `compagnie` ou origine absente), ou que
        le classement n'est pas connu (`None`) ;
      * l'audit d'équivalence a signalé quoi que ce soit (`equivalence_hors`) ;
      * aucun panneau n'a été audité (`panneaux_audites` < 1) : sans un
        panneau lu ET concordant avec le prix de recherche, rien ne prouve
        côté prix, et le silence vaut mieux que l'affirmation.

    Faute de preuve, la ligne dit ce qui est SU — la session — et non ce qui
    ne l'est pas. Un certificat de conformité faux est pire qu'un silence.
    """
    if _regime is None:
        return ""
    if _regime == prix.OTA and not _basculements:
        motifs = []
        if lignes_hors_agence is None:
            motifs.append("aucun classement n'a été produit pour les lire")
        elif lignes_hors_agence:
            motifs.append(f"{lignes_hors_agence} ligne(s) du classement ne "
                          f"sont pas au prix d'agence")
        if equivalence_hors:
            motifs.append(f"l'audit d'équivalence a signalé "
                          f"{equivalence_hors} panneau(x) hors tolérance")
        if not motifs and panneaux_audites < 1:
            motifs.append("aucun panneau audité (lu et comparé au prix de "
                          "recherche)")
        if not motifs:
            return "💳 Régime de prix : agence sur tout le run."
        return ("💳 Régime de prix : session vivante à chaque frontière, "
                "prix non vérifiés — " + " ; ".join(motifs) + ". Une session "
                "vivante ne prouve pas que le jeton agisse : ouvrir le lien "
                "d'une offre pour comparer avec le prix affiché.")
    return (f"💳 Régime de prix en fin de run : {_regime}, "
            f"{_basculements} bascule(s) — voir les alertes ci-dessus.")


async def _sonder_session(profil: str, *, gardien: bool) -> str:
    """URL finale d'une navigation vers myaccount.google.com (indirection de
    test : c'est la SEULE fonction du contrôle qui touche le réseau).

    `gardien=True` ouvre le profil VIVANT lui-même (`contexte_vivant`, verrou
    exclusif, aucune copie) : ce que Google écrit pendant ce chargement reste
    sur le disque, au lieu de mourir avec un répertoire temporaire. Le
    diagnostic et l'entretien deviennent le même geste, et c'est pourquoi le
    gardien ne coûte aucun chargement de page de plus.

    `gardien=False` garde le chemin d'hier, une copie privée de `profil`
    supprimée à la sortie : c'est le repli de l'appelant quand le verrou
    exclusif n'est pas prenable, et le verdict ne concerne alors que la graine.

    PAS de défaut pour `gardien` : un défaut laisserait un appelant obtenir en
    silence le chemin qui jette le renouvellement, c'est-à-dire la panne même
    qu'on corrige. Le mot-clé oblige chaque site d'appel à dire lequel il veut.
    """
    ouverture = contexte_vivant() if gardien else contexte_connecte(profil)
    async with ouverture as context:
        page = await context.new_page()
        await page.goto(_PAGE_SESSION, wait_until="domcontentloaded",
                        timeout=NAVIGATION_FIREFOX_MS)
        # Même attente que `check_profil` : la redirection vers
        # accounts.google.com peut arriver après le premier chargement.
        await page.wait_for_timeout(3000)
        return page.url


#: Les trois issues d'une sonde de frontière. TROIS et non deux : une session
#: CONSTATÉE morte appelle le ressemis, une navigation en panne ne constate
#: rien et ne l'autorise pas — ressemer là jetterait le renouvellement
#: accumulé et coûterait un chargement de plus sur un compte déjà bridé une
#: fois, pour une hypothèse.
_VIVANTE, _MORTE, _INDETERMINEE = "vivante", "morte", "indéterminée"

#: De l'issue constatée au verdict du JOURNAL, qui n'est pas le régime. Le
#: régime n'a que deux valeurs, parce que `prix.declarer_origine` n'en connaît
#: que deux et qu'on n'affirme jamais `ota` sans l'avoir constaté ; le journal,
#: lui, distingue « session expirée » de « on n'a pas pu savoir ». Les
#: confondre revenait à donner le même « point de mort » à une session morte et
#: à un `goto` expiré, sur l'axe même que ce journal existe pour mesurer.
_VERDICT_DU_JOURNAL = {
    _VIVANTE: prix.OTA,
    _MORTE: prix.COMPAGNIE,
    _INDETERMINEE: journal_session.INDETERMINE,
}


async def _constater_session(profil: str, *, gardien: bool) -> tuple[str, str]:
    """Constate la session : une sonde (`_sonder_session`) et son verdict
    (`juger`). Rend `(issue, détail pour l'alarme)`.

    QUELLES EXCEPTIONS SORTENT, et c'est là que cette tâche peut échouer en
    silence. Le cycle de vie du profil vivant lève un `RuntimeError` NU sur
    trois conditions qui peuvent remonter jusqu'ici — profil étranger, chemin
    vivant inutilisable, graine absente (les deux gardes de propriété
    d'`elaguer` lèvent le même type, mais le gardien les avale et les DIT) —,
    et UNE SEULE veut dire « rabats-toi sur la graine » : `VerrouIndisponible`,
    qui a son type pour cela. On relaie donc tous les `RuntimeError` à
    l'appelant : un `except RuntimeError` ferait d'un « tu as pointé la
    variable sur le profil Firefox de quelqu'un d'autre » un repli muet, donc
    un verdict sur autre chose que ce que l'appelant croit. Le reste
    (navigation expirée, Firefox qui ne démarre pas) est une panne de
    navigation : elle se note.
    """
    try:
        url = await _sonder_session(profil, gardien=gardien)
    except RuntimeError:
        raise
    except Exception as exc:
        return _INDETERMINEE, (f"session indéterminée, la navigation de "
                               f"contrôle a échoué ({type(exc).__name__}).")

    from check_profil import juger

    if juger(url, webdriver=False).session_vivante:
        return _VIVANTE, ""
    return _MORTE, f"session EXPIRÉE : redirigé vers {url[:60]}"


def _noter_frontiere(phase: str, issue: str, detail: str, *,
                     profil_juge: str) -> str:
    """Déclare le régime de la phase à venir, consigne la frontière, rend le régime.

    Les deux gestes au même endroit, et un seul endroit : un chemin qui
    noterait sans consigner laisserait le journal borgne précisément là où il
    compte, et c'est le journal — pas la sortie standard, muette quand le
    régime ne change pas — qui permettra à l'hypothèse du projet de perdre.

    La déclaration d'abord, la trace ensuite : `prix.declarer_origine` est
    l'acte de production (les écrivains de cache le lisent), le journal est
    l'instrument. Si l'instrument était en panne au point de lever, il ne
    faudrait pas que la déclaration en dépende.

    LE RÉGIME ET LE VERDICT NE SONT PLUS LE MÊME MOT, et c'est ce qui rend la
    mesure honnête. Le régime garde deux valeurs — tout ce qui n'est pas une
    session constatée vivante vaut `compagnie`, la seule direction sûre. Le
    journal, lui, écrit la troisième issue telle qu'elle a été constatée
    (`_VERDICT_DU_JOURNAL`) : sans elle, une navigation en panne et une session
    expirée donnaient la même ligne, donc le même « point de mort ».
    """
    regime = prix.OTA if issue == _VIVANTE else prix.COMPAGNIE
    _noter_regime(regime, phase=phase, detail=detail)
    journal_session.noter(phase, verdict=_VERDICT_DU_JOURNAL[issue],
                          profil_juge=profil_juge)
    return regime_courant()


def _vivant_a_jour(graine: str) -> bool:
    """Le vivant porte-t-il ce que la graine porte ? C'est ce qui rend juste un
    repli sur une copie de la graine.

    Deux causes de décalage, indépendantes (`profil_de_travail` les traite déjà
    comme telles) : un semis incomplet laisse une marque absente mais une graine
    immobile ; une graine retouchée laisse un vivant complet. Que des `stat`.

    Une `OSError` rend `True` — « à jour », donc pas d'attente. On ne fait pas
    attendre un run entier sur une preuve qu'on n'a pas pu lire ; le juge unique
    (`raison_profil_inutilisable`) parlera à la frontière suivante.
    """
    vivant = chemin_profil_vivant()
    try:
        return not (semis_incomplet(graine, vivant)
                    or graine_plus_fraiche(graine, vivant))
    except OSError:
        return True


async def _attendre_le_verrou_du_vivant(vivant: str) -> bool:
    """Attend que l'exclusif du vivant se libère, puis le relâche aussitôt ;
    rend s'il a été obtenu.

    ATTENDRE PLUTÔT QUE SE RABATTRE, et seulement quand le vivant n'est pas à
    jour avec la graine (voir `controler_session`). La borne est la passe de
    l'autre processus : ~48 s pour une sonde de frontière (`_retirer_verrous`,
    lancement de Firefox, `goto` plafonné à 45 s, 3 s d'attente de redirection)
    et jusqu'à ~78 s pour un `check_profil --panneau`, qui enchaîne deux `goto`
    de 30 s et 18 s d'attente. Un worker paie déjà cette attente pour la même
    raison de coût (`_copier_sous_verrou`).

    `verrou_profil_async` et non `verrou_profil` : quatre sondes `await` dans
    une boucle déjà en marche (`main.py` 458, 460, 557, 559), et un `flock`
    bloquant appelé là figerait la boucle entière. Seule l'acquisition passe par
    un thread.

    ON NE GARDE PAS LE VERROU, et c'est le prix de l'attente : `semer` et
    `contexte_vivant` prennent le LEUR, et deux `open()` du même fichier dans un
    même processus s'excluent — le tenir ici gèlerait la passe qu'on attend de
    pouvoir faire. Reste donc une fenêtre de quelques microsecondes entre le
    relâchement et la reprise, où un troisième processus peut gagner la course :
    l'appelant se rabat alors comme avant, en le disant.
    """
    async with verrou_profil_async(vivant, exclusif=True, bloquant=True) as pris:
        # `pris` est toujours vrai en bloquant. On le rend quand même : ignorer
        # la valeur ferait, le jour où quelqu'un passe ce verrou en non
        # bloquant, une attente qui n'attend pas et ne le dit pas — la faute
        # déjà commise deux fois sur cette branche.
        return pris


#: La fraîcheur de la graine depuis laquelle un ressemis a DÉJÀ été fait sans
#: rendre la session vivante, ou `None`. État de PROCESS, remis à zéro entre
#: deux tests par la fixture autouse de `tests/conftest.py` — sans quoi la suite
#: deviendrait verte par ORDRE DE COLLECTE, ce qui est arrivé pour de vrai ici.
_ressemis_sterile: int | None = None


def _ressemis_utile(graine: str) -> bool:
    """Faux si un ressemis depuis CETTE graine a déjà échoué à rendre la session
    vivante : la copie ne peut plus rien changer, et elle coûte une sonde.

    LE RESSEMIS DE LA PREMIÈRE FRONTIÈRE EST SANS EFFET, mesuré à la revue de
    branche : `profil_de_travail` vient de dériver le vivant de la graine, la
    sonde trouve CETTE session morte, et l'on ressème depuis la MÊME graine
    inchangée avant de re-sonder. Le vrai coût est la généralisation — dans un
    run dont la graine a expiré, CHAQUE frontière payait deux sondes, jusqu'à
    ~14 chargements de plus face au budget de 250 (`charge.BUDGET_PAR_RUN`), le
    seul dispositif qui ait vu venir le bridage du 2026-10-18. La spec chiffrait
    l'exception comme « UNE sonde de plus, et seulement quand une session
    meurt » : « assumée et bornée » n'a pas de borne quand la condition est
    vraie à toutes les frontières. C'est un défaut du raisonnement de la spec
    autant que du code.

    CE QUI RESTE : le premier verdict mort ressème toujours. C'est le remède au
    profil déchiré que la table des risques prescrit — un vivant qu'un Firefox
    mort en cours d'écriture a déchiré guérit par une copie neuve, même depuis
    une graine inchangée. Ce qui part est la RÉPÉTITION, qui ne peut rien
    guérir : après un ressemis, le vivant EST la graine.

    Une graine retouchée (le propriétaire s'est reconnecté et a recopié) redonne
    droit au ressemis : autre session, autre essai. Un `stat`, aucun contenu lu.
    """
    try:
        return fraicheur_graine(graine) != _ressemis_sterile
    except OSError:
        # Graine illisible : on laisse le ressemis tenter et DIRE sa panne,
        # plutôt que de le sauter sur une comparaison qu'on n'a pas pu faire.
        return True


def _retenir_le_ressemis(graine: str, issue: str) -> None:
    """Retient la graine dont le ressemis vient d'échouer — ou oublie la
    précédente quand il a réussi : une session redevenue vivante rouvre le droit
    au remède du déchirement pour le reste du run."""
    global _ressemis_sterile
    try:
        _ressemis_sterile = (None if issue == _VIVANTE
                             else fraicheur_graine(graine))
    except OSError:
        _ressemis_sterile = None


async def _passe_de_frontiere(phase: str, graine: str) -> str:
    """Une passe sur le profil VIVANT : sonde, ressemis si la session est
    CONSTATÉE morte, re-sonde, notation. Rend le régime.

    Extraite de `controler_session` pour que l'attente du verrou puisse la
    REJOUER entière : une attente qui ne rejouerait que la sonde perdrait le
    ressemis, et un second corps de ressemis finirait par diverger du premier.

    Laisse sortir `VerrouIndisponible` : l'arbitrage « attendre ou se rabattre »
    appartient à l'appelant, qui est le seul à savoir si le vivant est à jour.
    """
    issue, detail = await _constater_session(graine, gardien=True)
    if issue == _MORTE and _ressemis_utile(graine):
        try:
            semer(graine, chemin_profil_vivant())
        except (VerrouIndisponible, OSError) as refus:
            # LE REMÈDE PEUT MANQUER ; LE CONSTAT RESTE VRAI. Deux refus
            # distincts sont traités ici, et aucun des deux ne doit sortir :
            #
            #   * le verrou perdu ENTRE la sonde et le ressemis. Il ne se
            #     traite pas comme un verrou perdu AVANT la sonde : ici la
            #     session du vivant a été CONSTATÉE morte, et c'est le
            #     vivant que les copieurs liront (tâche 6). Juger la graine
            #     à la place pourrait déclarer `ota` sur un profil dont on
            #     sait la session morte — la direction coûteuse, celle qui
            #     laisse une étiquette fausse dans des CSV qui n'expirent
            #     pas ;
            #   * une `OSError` du semis : `copytree` (dont `shutil.Error`
            #     dérive), `makedirs`, `chmod`, l'écriture de la marque.
            #     AUCUN des quatorze sites d'appel n'enveloppe
            #     `controler_session`, donc la laisser sortir tuerait le run
            #     — et la sonde de clôture tourne dans le `rapporter()`
            #     garanti du bilan, où elle masquerait l'exception
            #     d'origine d'un run déjà en échec. Même arbitrage qu'un
            #     étage plus bas, où `elaguer` est avalé et DIT : une panne
            #     de l'entretien ne jette pas un verdict obtenu.
            #
            # On n'élargit PAS à `Exception` : le `RuntimeError` nu de
            # `_refuser_un_profil_etranger` doit continuer de remonter, une
            # erreur de propriété n'étant pas une panne de disque.
            #
            # IMPRIMÉ ICI, ET INCONDITIONNELLEMENT. Cette alarme passait par
            # `detail`, que `_noter_regime` JETTE quand le régime n'a pas
            # changé : le propriétaire la lisait à la première frontière et plus
            # jamais ensuite, et la ligne de journal devenait indistinguable de
            # « ressemé, toujours mort ». Même classe que la panne d'élagage, et
            # même remède qu'elle : une panne d'ENTRETIEN n'est pas une
            # observation de RÉGIME, et la discipline de silence — juste pour le
            # régime — l'étouffe.
            print(f"⚠️  Ressemis du profil vivant impossible ({refus}) : la "
                  f"session constatée morte n'a pas pu être soignée, donc "
                  f"« {phase} » part au prix compagnie (jusqu'à 37 % plus "
                  f"chers). → libère de l'espace et vérifie les droits de "
                  f"« {os.path.dirname(os.path.normpath(chemin_profil_vivant()))} »,"
                  f" ou laisse finir le processus qui tient le verrou ; la "
                  f"frontière suivante réessaiera.")
            return _noter_frontiere(phase, issue, detail, profil_juge="vivant")
        issue, detail = await _constater_session(graine, gardien=True)
        # APRÈS la re-sonde, et jamais avant : ce qu'on retient est le RÉSULTAT
        # du ressemis, pas le fait de l'avoir tenté. Un ressemis qui n'a pas eu
        # lieu (verrou, disque) ne retient rien et sera retenté : il n'a rien
        # copié, donc rien ne dit qu'il serait vain.
        _retenir_le_ressemis(graine, issue)
    return _noter_frontiere(phase, issue, detail, profil_juge="vivant")


async def controler_session(phase: str) -> str:
    """Constate la session, déclare l'origine des prix à venir, rend le régime.

    Appelé à chaque frontière de phase. Tout ce qui n'est pas la preuve d'une
    session vivante (profil absent, navigation en échec, redirection
    imprévue) donne `compagnie` : affirmer « ota » sans l'avoir constaté est
    la direction dangereuse, un prix compagnie se faisant passer pour un prix
    d'agence.

    LE RESSEMIS PASSE AVANT LA NOTATION. `_noter_regime` n'est pas un `print` :
    il déclare l'origine aux écrivains de cache (`prix.declarer_origine`) et
    incrémente un compteur de bascules qui ne redescend jamais, donc qui refuse
    le certificat « agence sur tout le run » pour tout le reste du run. Noter
    une session morte avant de la soigner étiquetterait une phase entière
    `compagnie` pour 24 h dans le cache de prix (`CACHE_TTL_HOURS`) et
    DÉFINITIVEMENT dans les CSV, qui n'expirent pas ; imprimerait le remède
    pour un profil qu'on vient de remplacer ; et perdrait le certificat. Le
    ressemis coûte une sonde de plus, et seulement quand une session est
    CONSTATÉE morte : c'est l'exception assumée au « zéro chargement de plus »
    du gardien.

    Le repli copie la GRAINE et jamais le vivant : si le verrou exclusif n'est
    pas prenable parce qu'un autre processus le tient, un verrou PARTAGÉ sur le
    même profil échouerait pour la même raison et le repli serait mort-né. La
    graine n'est jamais écrite, donc sa copie ne demande aucun verrou. Le
    verdict ne concerne alors que la graine, et c'est le journal qui le dit
    (`profil_juge`).

    MAIS CE REPLI N'EST JUSTE QUE SI LE VIVANT EST À JOUR AVEC LA GRAINE, et
    c'est ce que la revue de branche a mesuré. Quand il ne l'est pas, le repli
    rend normalement et laisse DEUX pannes derrière lui : la phase qui suit
    repose sur l'invariante « la frontière a semé avant qu'aucun worker ne
    tourne » (un worker ne sème jamais), donc chaque recherche lève et chaque
    panneau rend `panel:exception` ; et `declarer_origine` étiquette 24 h de
    cache de prix et DÉFINITIVEMENT les CSV sur la foi d'une graine fraîche,
    alors que les workers copieront un vivant plus ancien. L'arbitrage R2
    chiffrait ce coût du côté inoffensif (vivant renouvelé depuis) ; c'est le cas
    INVERSE, celui où la règle de fraîcheur voulait ressemer et où le verrou l'en
    a empêché. Donc : dans les deux cas où le vivant n'est pas à jour (semis
    incomplet, graine plus fraîche), la frontière ATTEND l'exclusif et rejoue sa
    passe. R1 reste entier — le non bloquant reste la règle quand le vivant est à
    jour, c'est-à-dire le cas ordinaire.

    Ne prend aucun verrou lui-même : `_sonder_session(gardien=True)`, `semer` et
    l'attente prennent le leur, et deux `open()` du même fichier dans un même
    processus s'excluent.
    """
    raison = raison_profil_inutilisable()
    if raison:
        # Pas de ligne de journal ici : rien n'a été ouvert, et `profil_juge`
        # n'a que deux valeurs, « vivant » et « graine ». Aucune ne décrit « on
        # n'a rien pu juger » ; en inventer une troisième corromprait en
        # silence la colonne d'analyse, mentir sur l'une des deux serait pire.
        # L'alarme, elle, parle fort : la frontière n'est pas muette.
        _noter_regime(prix.COMPAGNIE, phase=phase,
                      detail=f"aucune session à constater : {raison}")
        return regime_courant()
    graine = os.environ[PROFIL_ENV]
    try:
        return await _passe_de_frontiere(phase, graine)
    except VerrouIndisponible as refus:
        # La RE-sonde aussi peut tomber ici, et le repli y reste juste — à un
        # détail près qu'il faut dire : le vivant vient d'être dérivé de la
        # graine, donc la copie de la graine porte la même session que lui À
        # L'INSTANT DU RESSEMIS. Que le verrou ait été perdu entre-temps
        # signifie qu'un autre processus a pu écrire dans le vivant depuis ;
        # l'écart est au plus ce que SA passe y a fait écrire par Google, et il
        # ne part pas d'une autre session, puisque la graine est la seule chose
        # dont on sème. Le verdict porte donc sur la graine, et c'est
        # exactement ce que la colonne `profil_juge` consigne.
        if refus.tenu and not _vivant_a_jour(graine):
            # ATTENDRE, parce qu'ici le repli serait faux et coûteux : voir la
            # docstring. Rien n'a encore été chargé — un vivant périmé fait
            # échouer `semer` AVANT que Firefox ne démarre —, donc l'attente ne
            # dépense aucune page du budget anti-bridage.
            print(f"ℹ️  {refus}\n"
                  f"   Le profil vivant n'est pas à jour avec la graine, donc "
                  f"j'attends l'exclusif au lieu de me rabattre : un repli "
                  f"laisserait « {phase} » sans profil de travail et "
                  f"étiquetterait ses prix sur la graine. L'attente est bornée "
                  f"par la passe de l'autre processus — ~48 s pour une sonde de "
                  f"frontière, jusqu'à ~78 s pour un `check_profil --panneau`. "
                  f"→ si cela dure plus longtemps, un second run ou un outil "
                  f"lancé à la main tient « {os.path.normpath(chemin_profil_vivant())}"
                  f".verrou » : laisse-le finir ou arrête-le.")
            if await _attendre_le_verrou_du_vivant(chemin_profil_vivant()):
                try:
                    return await _passe_de_frontiere(phase, graine)
                except VerrouIndisponible as encore:
                    # La course perdue dans la fenêtre de quelques
                    # microsecondes du relâchement. On se rabat comme avant
                    # plutôt que de boucler : une attente qui se rejoue sans
                    # borne tiendrait le run en otage, et le cas est rare.
                    refus = encore
        # Le message du leveur est neutre : c'est ICI qu'on dit ce que CE repli
        # fait, et que son verdict ne parle que de la graine.
        print(f"ℹ️  {refus}\n"
              f"   Session contrôlée sur une copie de la GRAINE avant {phase} : "
              f"ce verdict ne concerne que la graine.")
        if not _vivant_a_jour(graine):
            # L'attente n'a pas pu avoir lieu (verrou non CRÉABLE) ou a perdu la
            # course. Le repli rend quand même un verdict vrai sur la graine,
            # mais il faut dire ce qu'il ne couvre pas, sinon la panne est
            # silencieuse — c'est I1 et I2 tels qu'ils ont été mesurés.
            print(f"⚠️  Et le profil vivant n'est pas à jour avec la graine : "
                  f"les recherches de « {phase} » liront un vivant plus ancien "
                  f"que ce verdict, ou le refuseront s'il est incomplet (un "
                  f"worker ne sème jamais). → relance quand le processus qui "
                  f"tient le verrou aura fini ; `check_profil` dira ce qui "
                  f"manque.")
        issue, detail = await _constater_session(graine, gardien=False)
        return _noter_frontiere(phase, issue, detail, profil_juge="graine")


#: Les prix d'une page de résultats.
SELECTEUR_PRIX = ".YMlIz.FpEdX"

#: Mesuré sur le réseau réel, même session, jeton OTA. Instants relatifs au
#: marqueur `.eQ35Ce` (t+1,1 à 1,3 s) ; paliers du minimum en euros :
#:   MAD->LIM a/r    stable à +4,0 s    560 -> 548
#:   BCN->LIM a/r    stable à +2,0 s    748 -> 661
#:   MAD->LIM simple stable à +4,0 s    518 -> 485 -> 471 -> 459
#:   CDG->LIM a/r    stable à +11,6 s   733 -> 711 -> 701 -> 698
#: Le minimum descend en PLUSIEURS paliers : la fenêtre repart à chaque
#: changement. Le plus long palier observé est 4,5 s (701 EUR, de +6,6 à
#: +11,1 s sur CDG->LIM) : la fenêtre doit le dépasser, d'où 6 s (4 s s'y
#: arrêtait et rendait 701 au lieu de 698).
#: Coût, trois nombres distincts : PLANCHER 6 s x 136 ~ 14 min (jamais moins) ;
#: ATTENDU ~ 20 min (stabilisation + 6 s : pages à 8-10 s, CDG à 17,6 s) ;
#: BORNE pathologique 18 s x 136 ~ 41 min (une borne, pas une prévision, et
#: l'horloge est virtuelle : le temps réel la dépasse un peu). La durée de vie
#: de la session n'est pas mesurée.
INTERVALLE_PRIX_S = 0.5
FENETRE_STABLE_S = 6.0
#: Plafond = la fenêtre (6 s) + la stabilisation la plus profonde mesurée
#: (+11,6 s, CDG->LIM) : le pire itinéraire connu aboutit NORMALEMENT, pas
#: par l'abandon. Un avertissement qui se déclenche sur une lecture correcte
#: est du bruit (l'annonce de charge criait sur des démarrages à froid
#: légitimes) : avec 18 s, « PRIX NON STABILISÉS » ne signale plus que des
#: pages plus lentes que tout ce qui a été mesuré. Pire cas pathologique,
#: tout abandonné : 18 s x 136 ~ 41 min (une borne, pas une prévision).
PLAFOND_PRIX_S = 18.0

#: Pause de l'attente ; `None` = `asyncio.sleep`. La suite la neutralise
#: (conftest), comme `_PAUSE_REPRISE_BASE` pour le panneau.
_pause_prix = None

_attentes_abandonnees = 0


def attentes_abandonnees() -> int:
    """Pages rendues au plafond sans que le minimum se soit stabilisé."""
    return _attentes_abandonnees


_PRIX_RE = re.compile(r"\d{1,3}(?:[,.\u00a0\u202f]\d{3})+|\d+")


def _prix_en_euros(texte: str) -> int | None:
    m = _PRIX_RE.search(texte)
    if not m:
        return None
    return int(re.sub(r"\D", "", m.group()))


async def _prix_minimum(page) -> int | None:
    textes = await page.locator(SELECTEUR_PRIX).all_text_contents()
    prix_lus = [p for p in map(_prix_en_euros, textes) if p is not None]
    return min(prix_lus) if prix_lus else None


def _abandonner(constat: str, remede: str) -> None:
    global _attentes_abandonnees
    _attentes_abandonnees += 1
    print(f"⚠️  {constat}")
    print(f"  → {remede}")


async def attendre_prix_stables(page, *, plafond_s: float = PLAFOND_PRIX_S,
                                pause=None) -> bool:
    """Scrute le prix minimum de la page jusqu'à ce qu'il cesse de bouger.

    Le marqueur `.eQ35Ce` marque la fin du chargement, pas celle des offres
    d'agence : le minimum baisse après lui (560 € -> 548 € mesuré). Rend
    `True` quand le minimum est resté inchangé pendant `FENETRE_STABLE_S`,
    `False` si `plafond_s` est atteint avant — et le DIT : un minimum encore
    en mouvement est peut-être un prix compagnie. Aucun prix lisible de toute
    la fenêtre est aussi un abandon (sélecteur dérivé), jamais une stabilité.

    Le temps est celui des pauses (`INTERVALLE_PRIX_S` chacune), pas l'horloge
    murale : la suite, qui injecte une pause nulle, voit le même plafond. En
    réel le temps de lecture s'ajoute : l'attente dépasse un peu le plafond.
    """
    dormir = pause or _pause_prix or asyncio.sleep
    ecoule = 0.0
    dernier = await _prix_minimum(page)
    depuis = 0.0
    while True:
        if ecoule - depuis >= FENETRE_STABLE_S:
            if dernier is None:
                # Aucun prix lisible pendant toute la fenêtre : un `None`
                # constant n'est pas une stabilité. `.YMlIz.FpEdX` est une
                # classe obfusquée de Google qui dérivera ; sans ceci, la
                # fonction deviendrait un sleep qui se déclare satisfait.
                _abandonner(
                    "AUCUN PRIX LU : la page a été rendue sans qu'un seul "
                    "prix soit lisible — le sélecteur des prix a sans doute "
                    "dérivé, et le prix lu n'est pas fiable.",
                    f"Inspecte un prix dans Firefox et corrige SELECTEUR_PRIX "
                    f"({SELECTEUR_PRIX}) dans fast_flights_patch.py.")
                return False
            return True
        if ecoule >= plafond_s:
            _abandonner(
                "PRIX NON STABILISÉS : la page a été rendue avant que le prix "
                "minimum cesse de bouger — il peut être un prix compagnie, "
                "plus cher que celui d'agence.", _remede())
            return False
        await dormir(INTERVALLE_PRIX_S)
        ecoule += INTERVALLE_PRIX_S
        courant = await _prix_minimum(page)
        if courant != dernier:
            dernier, depuis = courant, ecoule


def patch_fast_flights_timeout(
    goto_timeout_ms: int = GOTO_TIMEOUT_MS,
    wait_timeout_ms: int = WAIT_FOR_TIMEOUT_MS,
):
    """Patch fast-flights avec timeouts dissociés (navigation rapide, attente résultats longue)
    + bypass consent RGPD."""

    async def fetch_with_playwright_patched(url: str) -> str:
        # Le profil VIVANT, et non la graine : c'est lui que les sondes de
        # frontière entretiennent. Copier la graine laissait les workers lire
        # une session que personne ne renouvelle, pendant que le verdict de la
        # frontière portait sur le vivant — des prix compagnie étiquetés
        # « agence », donc 24 h de cache de prix et des lignes de CSV fausses
        # pour toujours.
        #
        # SANS SEMIS : une recherche est un worker. Semer ici prendrait
        # l'exclusif pendant que d'autres workers copient, pour un
        # rafraîchissement sans urgence — le vivant porte toujours une session.
        profil = profil_de_travail_sans_semis()
        if profil is None:
            # Le refus du repli anonyme vit ICI, chez l'appelant :
            # `contexte_connecte(None)` rend volontairement un contexte
            # anonyme (le panneau en a l'usage), donc ne pas lui passer `None`
            # est notre affaire. Un repli silencieux rendrait des prix
            # compagnie sans le dire — une hausse invisible de ~100 € par
            # ligne, indiscernable d'une hausse du marché. `None` arrive
            # exactement quand le juge unique parle, et on le lit ICI pour le
            # message plutôt que de l'interroger AVANT : interroger d'abord
            # laisserait, le jour où les deux divergeraient, un `None` filer
            # jusqu'au contexte anonyme.
            raise RuntimeError(
                f"Recherche refusée : {raison_profil_inutilisable()}")

        # Les deux ensemble, ou rien : le jeton seul fait passer 157 vols à
        # 11 sans améliorer un prix, la session seule rend les prix compagnie.
        url = url_avec_jeton(url)

        async with contexte_connecte(profil) as context:
            # Pré-positionne le consentement pour éviter la page RGPD, dans
            # tous les cas : un profil incomplet partirait sinon sur
            # consent.google.com. Réécrire un consentement déjà accordé est
            # sans effet.
            await context.add_cookies(list(CONSENTEMENT))

            page = await context.new_page()
            await page.goto(url, timeout=goto_timeout_ms)

            # Fallback : si le consent apparaît quand même, le cliquer
            try:
                consent_selectors = [
                    'button:has-text("Accept all")',
                    'button:has-text("Tout accepter")',
                    'button[aria-label*="Accept"]',
                    'button[aria-label*="Accepter"]',
                ]
                for selector in consent_selectors:
                    btn = page.locator(selector)
                    if await btn.count() > 0:
                        await btn.first.click(timeout=2000)
                        await page.wait_for_load_state("networkidle", timeout=5000)
                        break
            except Exception:
                pass

            # Attente du sélecteur de résultats Google Flights (timeout long
            # car AQP/CUZ peuvent demander 15-20s de compute serveur)
            await page.locator(".eQ35Ce").wait_for(timeout=wait_timeout_ms)
            # Le marqueur vient trop tôt : les prix d'agence arrivent après.
            await attendre_prix_stables(page)

            async def relire() -> str:
                """Recharge la recherche et la relit, marqueurs compris.

                Un SECOND chargement sur le compte, que `contexte_connecte`
                n'a pas vu — il ne compte qu'à l'OUVERTURE du contexte. Même
                geste et même raison que `_recharger` pour les panneaux, qui
                compte aussi explicitement.

                Ré-attendre `.eQ35Ce` PUIS les prix stables : une page
                rechargée repart sans résultats, et lire son contenu tout de
                suite rendrait une page vide — qu'on prendrait pour une
                réponse plus pauvre, donc qu'on écarterait, rendant le
                rechargement inutile en silence.
                """
                from scrapers.charge import compter_chargement

                compter_chargement()
                await page.reload(timeout=goto_timeout_ms)
                await page.locator(".eQ35Ce").wait_for(timeout=wait_timeout_ms)
                await attendre_prix_stables(page)
                return await page.content()

            return await page_appariee(await page.content(), relire=relire)

    fl_pw.fetch_with_playwright = fetch_with_playwright_patched
    print(
        f"⚙️  fast-flights patché : goto {goto_timeout_ms}ms + wait_for {wait_timeout_ms}ms "
        f"+ transport Firefox connecté (profil {PROFIL_ENV}, sans repli anonyme) "
        f"+ jeton OTA + consent RGPD"
    )


# ============ Patch protobuf : Airport.type=1 (IATA) ============

def _parse_varint(data: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        b = data[pos]
        result |= (b & 0x7F) << shift
        pos += 1
        if not (b & 0x80):
            break
        shift += 7
    return result, pos


def _encode_varint(n: int) -> bytes:
    out = bytearray()
    while n > 127:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n & 0x7F)
    return bytes(out)


def _patch_flight_data(fd_bytes: bytes) -> bytes:
    """Walk FlightData, préfixe \\x08\\x01 (type=1, IATA) à chaque Airport
    dans les fields 13 (from_flight) et 14 (to_flight)."""
    out = bytearray()
    pos = 0
    while pos < len(fd_bytes):
        tag, pos = _parse_varint(fd_bytes, pos)
        field_num = tag >> 3
        wire_type = tag & 7

        if wire_type == 2:  # length-delimited
            length, pos = _parse_varint(fd_bytes, pos)
            payload = fd_bytes[pos:pos + length]
            pos += length
            if field_num in (13, 14):
                payload = b"\x08\x01" + payload
            out += _encode_varint(tag)
            out += _encode_varint(len(payload))
            out += payload
        elif wire_type == 0:  # varint
            value, pos = _parse_varint(fd_bytes, pos)
            out += _encode_varint(tag)
            out += _encode_varint(value)
        else:
            raise ValueError(f"wire type {wire_type} non géré dans FlightData")
    return bytes(out)


def _patch_protobuf_add_airport_type(raw: bytes) -> bytes:
    """Top-level walk Info : pour chaque FlightData (field 3), patche ses Airports.
    Les autres fields (passengers, seat, trip) sont préservés tels quels."""
    out = bytearray()
    pos = 0
    while pos < len(raw):
        tag, pos = _parse_varint(raw, pos)
        field_num = tag >> 3
        wire_type = tag & 7

        if wire_type == 2:
            length, pos = _parse_varint(raw, pos)
            payload = raw[pos:pos + length]
            pos += length
            if field_num == 3:  # FlightData repeated
                payload = _patch_flight_data(payload)
            out += _encode_varint(tag)
            out += _encode_varint(len(payload))
            out += payload
        elif wire_type == 0:
            value, pos = _parse_varint(raw, pos)
            out += _encode_varint(tag)
            out += _encode_varint(value)
        else:
            raise ValueError(f"wire type {wire_type} non géré dans Info")
    return bytes(out)


def patch_fast_flights_protobuf():
    """Monkey-patche TFSData.to_string pour injecter type=1 (IATA) dans chaque Airport.

    Sans ce patch, le protobuf généré par fast-flights v2 manque le field
    discriminator que Google utilise pour résoudre IATA → city/airport. Pour les
    aéroports rares (Cusco CUZ, Arequipa AQP, etc.) le parser Google échoue et
    retourne "no results" → timeout sur le sélecteur `.eQ35Ce`.
    """
    _original_to_string = fl_impl.TFSData.to_string

    def to_string_patched(self):
        raw = _original_to_string(self)
        return _patch_protobuf_add_airport_type(raw)

    fl_impl.TFSData.to_string = to_string_patched
    print("⚙️  fast-flights patché : Airport.type=1 (IATA) injecté → fixe CUZ/AQP/exotiques")


# ============ Patch escales : capturer les codes IATA jetés par parse_response ============

def extract_layovers_from_html(html: str) -> list[list[str]]:
    """Codes d'escale par vol, DÉDUITS de la chaîne quand elle est connue.

    La chaîne `CDG-AMS + AMS-LIM` dit que l'escale est AMS : c'est plus
    fiable que de lire un libellé que Google change sans préavis, et c'est
    le parti que ce dépôt prend déjà ailleurs (« 110 min dérivée des heures
    contre 465 min annoncées par le DOM, la dérivée est retenue »).

    La cellule `.BbR8Ec` reste le REPLI quand la chaîne n'a qu'un segment —
    vol direct, ou chaîne non appariée. Mieux vaut une escale lue
    imparfaitement que pas d'escale du tout.

    L'ordre est celui d'`extract_segments_from_html`, dont cette fonction
    consomme la sortie : elles ne peuvent plus se désaligner, ce qui était
    précisément le risque que la duplication d'itération servait à éviter.
    """
    from selectolax.lexbor import LexborHTMLParser

    from utils import extract_layover_codes

    # `compter=False` : le patch des segments compte cette même
    # réponse, et les deux patches de `parse_response` sont chaînés.
    chaines = extract_segments_from_html(html, compter=False)
    parser = LexborHTMLParser(html)
    cellules: list[str] = []
    for i, section in enumerate(
        parser.css('div[jsname="IWWDBc"], div[jsname="YdtKid"]')
    ):
        items = section.css("ul.Rk10dc li")
        if i != 0:
            items = items[:-1]
        for item in items:
            cell = item.css_first(".BbR8Ec")
            cellules.append(cell.text() if cell else "")

    out: list[list[str]] = []
    for i, chaine in enumerate(chaines):
        if len(chaine) > 1:
            # Les escales sont les arrivées de tous les segments sauf le
            # dernier : `CDG-AMS + AMS-LIM` → ['AMS'].
            out.append([s.to_iata for s in chaine[:-1]])
        else:
            out.append(extract_layover_codes(
                cellules[i] if i < len(cellules) else ""))
    return out


# Source : l'aria-label des `div.sSHqwe` de la cellule, par exemple
# « Layover (1 of 1) is a 4 hr 40 min layover at El Dorado International
# Airport in Bogotá. ». Heures et minutes sont chacune optionnelles (« 25 hr
# layover » existe). MESURÉ : le texte plat de la cellule n'annonce « layover »
# que sur le badge « Long layover » (4 lignes sur 18) ; l'aria-label, lui,
# couvre les 18, porte l'indice « (N of M) » et ne double pas le badge.
# Deux regex : l'indice se lit même quand la durée est illisible, pour que
# l'escale N reste à sa place au lieu de décaler les suivantes.
_DOM_LAYOVER_INDEX_RE = re.compile(r"Layover\s*\((\d+)\s+of\s+(\d+)\)", re.IGNORECASE)
_DOM_LAYOVER_RE = re.compile(
    r"is\s+an?\s+(?:(\d+)\s*hr)?\s*(?:(\d+)\s*min)?\s*layover",
    re.IGNORECASE,
)


def extract_dom_layover_minutes(row_html: str) -> list[int | None]:
    """Durées d'escale annoncées en clair par le DOM, en minutes.

    Deuxième source pour une grandeur que `utils.derive_layover_minutes`
    calcule déjà depuis les heures. Elle ne sert pas à produire la valeur
    retenue : elle sert à CONTRÔLER celle qu'on produit. C'est la classe de
    garde-fou qui aurait attrapé plus tôt l'attribution d'un retour LIM→BOG
    à un tronçon déclaré LIM→CDG.

    Lit l'`aria-label` des `div.sSHqwe` de la cellule. Rend une liste de
    longueur M (le « of M » du label), indexée par N : l'escale N est à
    l'index N-1, et `None` marque une position dont le label est illisible.
    Ainsi une durée ne peut jamais être offerte pour une autre escale que la
    sienne. Aucun label lisible : liste vide.

    Contrat : `row_html` est le HTML d'UNE SEULE ligne (un `li`). Seule la
    PREMIÈRE cellule `.BbR8Ec` est lue ; les suivantes sont ignorées. Le
    seul appelant, `_with_layovers`, reçoit `item.html` et respecte ce
    contrat. Aucune garde ne somme plusieurs cellules, volontairement :
    elle masquerait une erreur de câblage au lieu de la révéler.
    """
    from selectolax.lexbor import LexborHTMLParser

    cell = LexborHTMLParser(row_html).css_first(".BbR8Ec")
    if cell is None:
        return []
    by_index: dict[int, int | None] = {}
    total = 0
    for node in cell.css("div.sSHqwe"):
        label = node.attributes.get("aria-label") or ""
        idx = _DOM_LAYOVER_INDEX_RE.search(label)
        if idx is None:
            continue
        n, m = int(idx.group(1)), int(idx.group(2))
        total = max(total, m, n)
        dur = _DOM_LAYOVER_RE.search(label)
        if dur is None or (dur.group(1) is None and dur.group(2) is None):
            minutes = None
        else:
            minutes = int(dur.group(1) or 0) * 60 + int(dur.group(2) or 0)
        # Un index N en double : on garde la PREMIÈRE valeur lisible, comme
        # `_chain_collision_warned` pour les chaînes. Dernier-gagne écraserait
        # sans rien dire, la longueur de la liste resterait juste, aucun None
        # n'apparaîtrait — et `_with_layovers` ne dirait rien non plus.
        previous = by_index.get(n)
        if previous is None:
            by_index[n] = minutes
        elif minutes is not None and minutes != previous:
            _warn_dom_layover_duplicate(n, previous, minutes)
    return [by_index.get(n) for n in range(1, total + 1)]


# Drapeau du doublon d'index : deux `div.sSHqwe` portant le même N avec deux
# durées lisibles DIFFÉRENTES. Une cause, un drapeau.
_dom_layover_duplicate_warned = False


def _warn_dom_layover_duplicate(n: int, kept: int, ignored: int) -> None:
    global _dom_layover_duplicate_warned

    if _dom_layover_duplicate_warned:
        return
    _dom_layover_duplicate_warned = True
    print(
        f"⚠️  escale : le DOM annonce deux fois l'escale n°{n} avec des "
        f"durées différentes ({kept} min puis {ignored} min) — la première "
        f"est retenue (avertissement unique par process)."
    )


# Drapeau propre à l'arbitrage des escales : il ne consomme aucun de ceux des
# patchs d'escales ou de segments, et réciproquement.
_layover_disagreement_warned = False

# Drapeau du recoupement muet : une ligne à correspondances dont le DOM ne
# rend aucune durée. Sans lui, une reformulation côté Google tuerait le
# recoupement en silence sur toutes les lignes.
_dom_layover_missing_warned = False
# Deux autres causes de recoupement dégradé, chacune son drapeau : le DOM
# n'annonce qu'une partie des escales (ou les désaligne), et le DOM annonce
# des escales sur une ligne que le blob dit directe.
_dom_layover_partial_warned = False
_dom_layover_unexpected_warned = False


_layover_disagreement_count = 0


def reconcile_layover_minutes(
    *, derived: int | None, from_dom: int | None, where: str = "",
) -> int | None:
    """Arbitre entre les deux sources d'une durée d'escale.

    La dérivée gagne quand les deux existent et diffèrent, QUELLE QUE SOIT
    l'ampleur : un grand écart signale plus probablement que la ligne du DOM
    et la chaîne du blob décrivent deux itinéraires différents que
    l'arithmétique du blob soit fausse — et cette arithmétique est confirmée
    19/19 contre sg[11]. Le DOM sert de repli quand la dérivation a manqué de
    données — ce n'est pas un désaccord, donc pas un avertissement.

    `where` nomme l'itinéraire et l'escale, pour que l'avertissement unique
    suffise à enquêter. Les désaccords sont comptés dans
    `_layover_disagreement_count` ; seul le premier est affiché.
    """
    global _layover_disagreement_warned, _layover_disagreement_count

    if derived is None:
        return from_dom
    if from_dom is not None and derived != from_dom:
        _layover_disagreement_count += 1
        if not _layover_disagreement_warned:
            _layover_disagreement_warned = True
            print(
                f"⚠️  escale{' ' + where if where else ''} : {derived} min "
                f"dérivée des heures contre {from_dom} min annoncées par le "
                f"DOM (écart {abs(derived - from_dom)} min) — la dérivée est "
                f"retenue. 1er désaccord de ce process ; les suivants sont "
                f"comptés (_layover_disagreement_count), pas affichés."
            )
    return derived


# Avertissements de dégradation : affichés une seule fois par process (et non à
# chaque réponse parsée) pour ne pas noyer la console sur un run de centaines de
# combos — mais jamais silencieux : "aucune dégradation silencieuse" (contrainte
# globale du projet).
_layover_exception_warned = False
_layover_mismatch_warned = False


def patch_fast_flights_layovers():
    """Ajoute `Flight.layover_codes: list[str]`.

    `.BbR8Ec` contient déjà « N stop<durée> <IATA><nom> » ; parse_response n'en
    retient que le nombre d'arrêts puis jette le HTML. Patch strictement
    additif : les champs existants sont inchangés. Si le comptage diverge
    (DOM Google modifié), on attache des listes vides — mieux vaut perdre le
    signal B que désaligner les escales sur les vols.
    """
    import fast_flights.core as fl_core

    _original_parse_response = fl_core.parse_response

    def parse_response_patched(r, **kwargs):
        global _layover_exception_warned, _layover_mismatch_warned
        result = _original_parse_response(r, **kwargs)
        try:
            layovers = extract_layovers_from_html(r.text)
        except Exception as e:
            # Cause distincte du mismatch ci-dessous : ici on sait que
            # extract_layovers_from_html a planté, pas que son compte diverge
            # de celui de parse_response. Le `else` qui suit exclut les deux
            # branches l'une de l'autre — sans lui, une exception déclenchait
            # AUSSI l'avertissement de mismatch (len(layovers)=0 ≠ len(flights))
            # et armait son flag "déjà averti", rendant muet un vrai
            # changement de DOM survenant plus tard dans le même process.
            layovers = [[] for _ in result.flights]
            if not _layover_exception_warned:
                _layover_exception_warned = True
                print(
                    f"⚠️  extract_layovers_from_html a levé une exception "
                    f"({type(e).__name__}: {e}) : escales non capturées, "
                    f"layover_codes=[] pour tous les vols (avertissement unique par process)."
                )
        else:
            if len(layovers) != len(result.flights):
                if not _layover_mismatch_warned:
                    _layover_mismatch_warned = True
                    print(
                        f"⚠️  Décompte d'escales ({len(layovers)}) ≠ nombre de vols "
                        f"({len(result.flights)}) : le DOM Google a probablement changé — "
                        f"layover_codes=[] pour tous les vols de cette réponse "
                        f"(avertissement unique par process)."
                    )
                layovers = [[] for _ in result.flights]
        for flight, codes in zip(result.flights, layovers):
            object.__setattr__(flight, "layover_codes", codes)
        return result

    fl_core.parse_response = parse_response_patched
    print("⚙️  fast-flights patché : Flight.layover_codes (escales réelles capturées)")


# ============ Patch segments : numéros de vol pour construire le tfs ============

#: Pourquoi des chaînes n'ont pas été appariées, par cause. Public parce
#: que le plancher doit être RAPPORTÉ : une offre inenrichissable comptée
#: nulle part se range en silence avec les succès.
_chaines_sans_appariement: dict[str, int] = {}


_chaines_examinees = 0


def chaines_examinees() -> int:
    """Combien de chaînes ont été TENTÉES dans ce process.

    Le dénominateur du plancher. Sans lui, « 3 308 ambiguës » se lit
    comme une catastrophe alors que le même run enrichit 97 % des
    offres : le compteur dénombre des lignes de vol analysées sur toutes
    les pages, et la plupart ne concourent jamais au classement.

    Un numérateur seul est le même piège que le voyant binaire que ce
    projet a déjà payé deux fois.
    """
    return _chaines_examinees


def chaines_sans_appariement() -> dict[str, int]:
    """Compte des chaînes non appariées de ce process, par cause."""
    return dict(_chaines_sans_appariement)


def extract_segments_from_html(
    html: str, *, compter: bool = True,
) -> list[tuple]:
    """Segments par vol, dans l'ordre exact où `parse_response` les produit.

    Réplique volontairement l'itération de `fast_flights.core.parse_response`
    (sections `IWWDBc`/`YdtKid`, `ul.Rk10dc li`, troncature de la dernière
    ligne hors première section), pour la même raison que
    `extract_layovers_from_html` : toute divergence d'ordre attribuerait le vol
    d'un itinéraire à un autre.

    Chaque ligne rend sa chaîne COMPLÈTE quand le blob `ds:1` de la page en
    porte une qui correspond à son premier segment (lu par
    `booking_panel.parse_segment_refs`, qui sert ici de clé) ; sinon elle
    garde ce seul premier segment — comportement d'avant, toujours correct
    pour un vol direct. L'index des chaînes (`parse_segment_chains`) est
    construit UNE SEULE FOIS pour toute la page, avant la boucle : il décrit
    la page entière, pas une ligne en particulier.
    """
    from selectolax.lexbor import LexborHTMLParser

    from scrapers import booking_panel
    from scrapers.booking_panel import parse_segment_refs
    from utils import extract_layover_codes

    index = booking_panel.parse_segment_index(html)
    parser = LexborHTMLParser(html)
    out: list[tuple] = []
    for i, section in enumerate(
        parser.css('div[jsname="IWWDBc"], div[jsname="YdtKid"]')
    ):
        items = section.css("ul.Rk10dc li")
        if i != 0:
            items = items[:-1]
        for item in items:
            first_segments = parse_segment_refs(item.html or "")
            if not first_segments:
                out.append(first_segments)
                continue
            # La suite des escales fait partie de la clé : deux itinéraires
            # réels peuvent partager leur premier segment et diverger ensuite
            # (`CDG-BCN VY8061` puis `BCN-LIM LL2611` ou `IB2611`, mesuré).
            # La cellule `.BbR8Ec` est lue ici, sur la MÊME ligne que le
            # premier segment, exactement comme `extract_layovers_from_html`
            # la lit pour les escales.
            cell = item.css_first(".BbR8Ec")
            chaine, cause = booking_panel.resoudre_chaine(
                index, first_segments[0],
                extract_layover_codes(cell.text() if cell else ""),
            )
            if compter:
                global _chaines_examinees
                _chaines_examinees += 1
            if chaine is None and compter:
                # Le comptage a UN propriétaire. Les deux patches de
                # `parse_response` sont CHAÎNÉS : sur une seule réponse
                # HTTP, celui des escales et celui des segments
                # appellent chacun cette fonction. Compter des deux
                # côtés doublait le plancher rapporté — et le plancher
                # sert à décider quoi corriger ensuite.
                _chaines_sans_appariement[cause] = (
                    _chaines_sans_appariement.get(cause, 0) + 1)
            # Repli sur le premier segment : comportement d'avant, toujours
            # correct pour un vol direct, et `is_pinnable` refusera le reste
            # plutôt que d'épingler un itinéraire différent.
            out.append(chaine if chaine is not None else first_segments)
    return out


# Compteurs de PROCESS, comme ceux du filet. Sans eux, un rechargement qui ne
# gagne rien est une page dépensée EN SILENCE — c'est exactement ce qui est
# arrivé au premier tir réel, le 2026-11-07, sur la capture du régime riche.
# Un gain est une bonne nouvelle ; une dépense inutile est un coût, et c'est
# le coût qui doit remonter.
_rechargements_tentes = 0
_rechargements_sans_gain = 0

# Deux drapeaux et non un : avec un seul, un premier rechargement RÉUSSI
# aurait consommé l'annonce et tous les échecs suivants seraient muets — le
# défaut qu'on répare ici, déplacé d'un cran.
_recherche_rechargee_warned = False
_recherche_sans_gain_warned = False


def rechargements_tentes() -> int:
    """Combien de recherches ont été rechargées dans ce run."""
    return _rechargements_tentes


def rechargements_sans_gain() -> int:
    """Combien de ces rechargements n'ont rien récupéré — des pages payées
    pour rien, sur un compte déjà bridé une fois par le volume."""
    return _rechargements_sans_gain


def _warn_recherche_rechargee(avant: int, apres: int) -> None:
    """Annonce qu'une réponse sans chaînes a été rattrapée par rechargement.

    Le taux vient du SERVEUR et peut changer sans nous : il mérite d'être
    visible, comme celui des panneaux. Un rattrapage réussi n'est pas une
    dégradation — les chaînes récupérées sont les bonnes — donc `ℹ️` et non
    `⚠️`. Une seule fois par process, comme les sept autres drapeaux.
    """
    global _recherche_rechargee_warned
    if _recherche_rechargee_warned:
        return
    _recherche_rechargee_warned = True
    print(
        f"ℹ️  recherche:rechargee — réponse dont le blob ds:1 ne portait pas "
        f"les chaînes de ses lignes ({avant} tronquée(s)), rattrapée par "
        f"rechargement ({apres} après). MESURÉ le 2026-11-06 : 6 offres sur "
        f"60 perdues en `not-pinnable` faute de chaîne ; le 2026-11-07 la "
        f"même route au même jour se résout 17 fois sur 17. C'est la RÉPONSE "
        f"qui varie, pas le lecteur (information unique par process)."
    )


def _warn_rechargement_sans_gain(avant: int, apres: int) -> None:
    """Annonce qu'un rechargement a coûté une page sans rien récupérer.

    `⚠️` et non `ℹ️`, contrairement au rattrapage réussi : une page payée
    pour rien est une dépense, pas une information neutre. Si ce cas domine,
    c'est le remède lui-même qu'il faut remettre en cause — le compte de fin
    de run (`rechargements_sans_gain`) est là pour le dire.
    """
    global _recherche_sans_gain_warned
    if _recherche_sans_gain_warned:
        return
    _recherche_sans_gain_warned = True
    print(
        f"⚠️  recherche:rechargement-sans-gain — une page rechargée n'a rien "
        f"récupéré ({avant} ligne(s) tronquée(s) avant, {apres} après) : la "
        f"première réponse est conservée. Le chargement est dépensé quand "
        f"même (avertissement unique par process ; le compte complet est en "
        f"fin de run)."
    )


def lignes_tronquees(html: str) -> int:
    """Combien de lignes de vol n'atteignent pas la destination cherchée.

    Une ligne est TRONQUÉE quand le blob `ds:1` ne porte pas sa chaîne :
    `extract_segments_from_html` se replie alors sur le premier segment
    seul, et l'itinéraire s'arrête à l'escale.

    La règle est la DESTINATION, pas le compte des escales. MESURÉ le
    2026-11-07 sur la page que la production reçoit : 4 lignes sur 10
    s'arrêtent à `ORY-MAD` alors que la recherche va à `LIM`, et TROIS
    d'entre elles ont une cellule d'escale vide — dont `ORY-MAD IB576`,
    l'amorce exacte que le run du 2026-11-06 n'a pas su résoudre. Comparer
    segments et escales (`len(s) <= len(e)`) n'en voyait qu'une : une ligne
    tronquée dont l'escale est illisible a exactement la forme d'un vol
    direct, et c'est le cas le plus trompeur, pas un cas limite.

    La destination se DÉDUIT de la page : les chaînes complètes du blob
    finissent toutes au même aéroport. La lire là plutôt que de la recevoir
    en paramètre garde la fonction utilisable partout où l'on n'a qu'un
    HTML — et c'est le même parti que `extract_layovers_from_html`, qui
    déduit les escales de la chaîne plutôt que de lire un libellé.

    Le VOL DIRECT est traité par construction : il atteint la destination,
    donc il n'est pas compté. L'ancienne règle devait l'exclure à la main,
    et le compter ferait recharger presque toutes les pages.

    REPLI quand aucune destination unique ne se déduit — blob absent, ou
    page qui mélange plusieurs arrivées : on retombe sur la comparaison des
    escales, qui reste franche sur une page sans blob (deux lignes
    tronquées sur `google_flights_segments.html`).

    `compter=False` : le comptage du plancher a UN propriétaire, l'appel de
    `parse_response`. Compter ici doublerait un chiffre qui sert à décider
    quoi corriger ensuite.
    """
    from scrapers.booking_panel import parse_segment_index

    segments = extract_segments_from_html(html, compter=False)
    arrivees = {chaine[-1].to_iata
                for chaine in parse_segment_index(html).refs.values() if chaine}
    if len(arrivees) == 1:
        arrivee = arrivees.pop()
        return sum(1 for s in segments if not s or s[-1].to_iata != arrivee)
    escales = extract_layovers_from_html(html)
    return sum(1 for s, e in zip(segments, escales) if len(s) <= len(e))


async def page_appariee(premiere: str, *, relire, compter=None) -> str:
    """La page de recherche, relue UNE fois si son blob est incomplet.

    MESURÉ : le run du 2026-11-06 a perdu 6 offres sur 60 faute de chaîne,
    et la même route le lendemain s'est résolue 17 fois sur 17. Le défaut
    est dans la réponse, pas dans le lecteur — même phénomène que les 31 %
    de réponses sans panneau, dont le remède mesuré est le rechargement
    (fiabilité 2/9 → 8/9), pas l'attente.

    On garde la MEILLEURE des deux et jamais la dernière : un rechargement
    peut rendre une réponse plus pauvre, et garder la seconde parce qu'elle
    est seconde perdrait des chaînes déjà acquises.

    UNE relecture, jamais deux : chaque chargement coûte au compte Google,
    déjà bridé une fois par le volume (`scrapers.charge`).

    `compter` est la couture de test, résolue AU MOMENT DE L'APPEL comme
    ailleurs dans le dépôt : liée à l'import, elle échapperait au
    monkeypatch.
    """
    compter = compter or lignes_tronquees
    manquantes = compter(premiere)
    if not manquantes:
        return premiere
    global _rechargements_tentes, _rechargements_sans_gain

    seconde = await relire()
    _rechargements_tentes += 1
    apres = compter(seconde)
    if apres < manquantes:
        _warn_recherche_rechargee(manquantes, apres)
        return seconde
    # PIRE et PAREIL se comptent ensemble : ce qui se compte est la PAGE
    # dépensée, et elle l'est identiquement dans les deux cas.
    _rechargements_sans_gain += 1
    _warn_rechargement_sans_gain(manquantes, apres)
    return premiere


def extract_segment_facts_from_html(html: str) -> list[dict]:
    """Faits d'affichage par vol, dans le même ordre que
    `extract_segments_from_html`.

    Réplique volontairement son itération (sections IWWDBc/YdtKid, ul.Rk10dc
    li, troncature de la dernière ligne hors première section) : toute
    divergence d'ordre attribuerait les faits d'un itinéraire à un autre, ce
    qui est exactement la classe d'erreur que ce projet existe à éviter.
    """
    from selectolax.lexbor import LexborHTMLParser

    from scrapers.booking_panel import (
        chain_key, identity_key, parse_segment_index, parse_segment_refs,
    )
    from utils import extract_layover_codes

    index = parse_segment_index(html)
    parser = LexborHTMLParser(html)
    out: list[dict] = []
    for i, section in enumerate(
        parser.css('div[jsname="IWWDBc"], div[jsname="YdtKid"]')
    ):
        items = section.css("ul.Rk10dc li")
        if i != 0:
            items = items[:-1]
        for item in items:
            first_segments = parse_segment_refs(item.html or "")
            if not first_segments:
                out.append({})
                continue
            cell = item.css_first(".BbR8Ec")
            key = chain_key(
                first_segments[0],
                extract_layover_codes(cell.text() if cell else ""),
            )
            refs = index.refs.get(key)
            facts = index.facts.get(key)
            if refs is None or facts is None:
                out.append({})
                continue
            facts = _with_layovers(facts, item.html or "", refs)
            out.append({identity_key(r): f for r, f in zip(refs, facts)})
    return out


def _with_layovers(facts: tuple, row_html: str, refs: tuple = ()) -> tuple:
    """Pose `layover_after_min` sur chaque segment sauf le dernier.

    C'est ICI que le recoupement de la spec §4.4 a lieu, et nulle part
    ailleurs : c'est le seul endroit qui tient à la fois les faits — donc les
    heures, donc la dérivée — et le HTML de la ligne, donc le texte du DOM.
    Les deux fonctions de la tâche 4 seraient du code mort sans cet appel.
    """
    from dataclasses import replace as dc_replace

    from utils import derive_layover_minutes

    if not facts:
        return ()
    global _dom_layover_missing_warned, _dom_layover_partial_warned
    global _dom_layover_unexpected_warned

    dom = extract_dom_layover_minutes(row_html)
    expected = len(facts) - 1
    readable = sum(d is not None for d in dom)
    # Trois causes, trois drapeaux : la première à tirer ne doit pas consommer
    # les deux autres.
    if expected == 0 and dom:
        if not _dom_layover_unexpected_warned:
            _dom_layover_unexpected_warned = True
            print(
                f"⚠️  escale : la ligne est un vol direct mais le DOM annonce "
                f"{len(dom)} escale(s) — la chaîne du blob et la ligne "
                f"affichée ne décrivent peut-être pas le même itinéraire "
                f"(avertissement unique par process)."
            )
    elif expected > 0 and not dom:
        if not _dom_layover_missing_warned:
            _dom_layover_missing_warned = True
            print(
                f"⚠️  escale : la ligne a {expected} correspondance(s) mais le "
                f"DOM n'annonce aucune durée (aria-label « Layover (N of M) … "
                f"») — le recoupement est inopérant, probablement un "
                f"changement de forme côté Google "
                f"(avertissement unique par process)."
            )
    elif expected > 0 and (len(dom) != expected or None in dom):
        if not _dom_layover_partial_warned:
            _dom_layover_partial_warned = True
            print(
                f"⚠️  escale : la ligne a {expected} correspondance(s) mais le "
                f"DOM n'en annonce lisiblement que {readable} sur {len(dom)} "
                f"— recoupement partiel ou désaligné "
                f"(avertissement unique par process)."
            )
    out = []
    for i, f in enumerate(facts[:-1]):
        where = ""
        if refs and i < len(refs):
            airport = f" ({f.to_airport})" if f.to_airport else ""
            where = (
                f"[{refs[0].from_iata}-{refs[0].to_iata} "
                f"{refs[0].carrier}{refs[0].number} {refs[0].date}, "
                f"escale n°{i + 1} à {refs[i].to_iata}{airport}]"
            )
        out.append(dc_replace(
            f,
            layover_after_min=reconcile_layover_minutes(
                derived=derive_layover_minutes(f, facts[i + 1]),
                from_dom=dom[i] if i < len(dom) else None,
                where=where,
            ),
        ))
    return tuple(out) + (facts[-1],)


# Drapeaux propres à ce patch : un avertissement de segments ne doit jamais
# consommer celui des escales, et réciproquement.
_segment_exception_warned = False
_segment_mismatch_warned = False
# Drapeaux des faits : une cause, un drapeau. Ils ne consomment ni ceux des
# segments ni ceux des escales, et réciproquement.
_facts_exception_warned = False
_facts_mismatch_warned = False


def patch_fast_flights_segments():
    """Ajoute `Flight.segments: tuple[SegmentRef, ...]`.

    Strictement additif. En cas de divergence de comptage, on attache des
    tuples vides : mieux vaut perdre la capacité d'épingler le vol que
    d'épingler le mauvais.
    """
    import fast_flights.core as fl_core

    _previous_parse_response = fl_core.parse_response

    def parse_response_patched(r, **kwargs):
        global _segment_exception_warned, _segment_mismatch_warned
        global _facts_exception_warned, _facts_mismatch_warned
        result = _previous_parse_response(r, **kwargs)
        try:
            segments = extract_segments_from_html(r.text)
        except Exception as e:
            segments = [() for _ in result.flights]
            if not _segment_exception_warned:
                _segment_exception_warned = True
                print(
                    f"⚠️  extract_segments_from_html a levé une exception "
                    f"({type(e).__name__}: {e}) : segments non capturés, "
                    f"segments=() pour tous les vols — le panneau de "
                    f"réservation sera inaccessible (avertissement unique par process)."
                )
        else:
            if len(segments) != len(result.flights):
                if not _segment_mismatch_warned:
                    _segment_mismatch_warned = True
                    print(
                        f"⚠️  Décompte de segments ({len(segments)}) ≠ nombre de "
                        f"vols ({len(result.flights)}) : le DOM Google a "
                        f"probablement changé — segments=() pour tous les vols "
                        f"de cette réponse (avertissement unique par process)."
                    )
                segments = [() for _ in result.flights]
        try:
            facts = extract_segment_facts_from_html(r.text)
        except Exception as e:
            facts = [{} for _ in result.flights]
            if not _facts_exception_warned:
                _facts_exception_warned = True
                print(
                    f"⚠️  extract_segment_facts_from_html a levé "
                    f"({type(e).__name__}: {e}) : faits non capturés pour "
                    f"cette réponse. Les SEGMENTS, eux, restent intacts — "
                    f"l'épinglage et le prix réservable ne sont pas affectés "
                    f"(avertissement unique par process)."
                )
        else:
            if len(facts) != len(result.flights):
                if not _facts_mismatch_warned:
                    _facts_mismatch_warned = True
                    print(
                        f"⚠️  Décompte de faits ({len(facts)}) ≠ nombre de "
                        f"vols ({len(result.flights)}) : faits vides pour tous "
                        f"les vols de cette réponse. Attacher des faits "
                        f"décalés attribuerait l'appareil d'un itinéraire à un "
                        f"autre (avertissement unique par process)."
                    )
                facts = [{} for _ in result.flights]
        for flight, segs, segment_facts in zip(
            result.flights, segments, facts
        ):
            object.__setattr__(flight, "segments", segs)
            object.__setattr__(flight, "segment_facts", segment_facts)
        return result

    fl_core.parse_response = parse_response_patched
    print("⚙️  fast-flights patché : Flight.segments (numéros de vol capturés)")


# Application au moment de l'import
patch_fast_flights_timeout()
patch_fast_flights_protobuf()
patch_fast_flights_layovers()
patch_fast_flights_segments()