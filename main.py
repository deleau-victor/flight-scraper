"""Orchestrateur principal"""

import fast_flights_patch  # noqa: F401  — DOIT être en premier (monkey-patch)

import asyncio
import os
import sys
from contextlib import contextmanager
from config import (
    GOOGLE_FLIGHTS_CSV, SELF_TRANSFER_CSV, FINAL_RANKING_CSV, DATA_DIR,
    USE_CALENDAR_PHASE, USE_PREFILTER, TOP_COMBOS_PHASE2,
)
from models import save_flights_to_csv, load_flights_from_csv
from scrapers.fast_flights_scraper import run_google_flights_scraper
from scrapers.self_transfer_builder import run_self_transfer_builder
from aggregator import aggregate_and_rank, filter_offers
from reporting import print_final_report
from scrapers import charge, prix


def _exiger_profil() -> None:
    """ABORTE le run si aucun profil Firefox connecté n'est utilisable.

    À appeler en TÊTE de tout mode qui touche le réseau, avant la première
    dépense. Sans profil, chaque recherche lève ; le préfiltrage, qui
    mémorisait ces échecs comme « route morte », écrivait seize routes
    mortes dans un cache de sept jours que les runs suivants, profil
    correctement posé, subissaient. `controler_session` diagnostique la même
    chose mais se contente de le dire : ici on refuse.

    DEUX JUGES, DANS CET ORDRE. La GRAINE d'abord
    (`raison_profil_inutilisable`), qui reste la source unique du diagnostic de
    précondition : c'est elle que le propriétaire prépare et ce que le remède
    nomme. Le profil VIVANT ensuite, et c'est neuf : son chemin inutilisable
    (un fichier, un parent qui refuse l'écriture) fait lever `profil_de_travail`
    avec un `RuntimeError` NU qui traverse `controler_session` et les quatorze
    sites d'appel sans rattrapage — `main` n'a pas de garde de tête et
    `cli.main` n'attrape que ses deux exceptions. Le propriétaire obtenait donc
    une TRACE là où le plan exigeait « un refus qui nomme le remède, pas une
    trace d'exception ».

    La phrase du plan « les huit modes réseau appellent `_exiger_profil()` en
    première instruction : ce comportement ne change pas » a été écrite AVANT
    que `raison_vivant_inutilisable` existe : elle visait la STRUCTURE des modes
    réseau, pas le refus d'un contrôle neuf. Rien n'est dépensé sur le réseau
    avant ce point, et les deux juges ne lisent que l'environnement et le
    disque.
    """
    from scrapers.transport_connecte import (
        raison_profil_inutilisable, raison_vivant_inutilisable)

    raison = raison_profil_inutilisable()
    # Le remède de la graine, et seulement pour elle : celui du vivant est déjà
    # DANS sa raison (« → supprime ce fichier, ou pointe … »), et lui coller
    # « prépare le profil » enverrait le propriétaire recopier une session qui
    # n'est pas en cause.
    remede = " Préparer le profil (copier_profil.py, puis check_profil.py)."
    if raison is None:
        raison, remede = raison_vivant_inutilisable(), ""
    if raison:
        import cli

        print(f"❌ Run refusé avant toute dépense réseau : {raison}{remede}",
              file=sys.stderr)
        sys.exit(cli.EXIT_PROFIL)


def _controler_session(phase: str) -> None:
    """Constate la session Google avant `phase` et déclare l'origine des prix.

    À chaque frontière de phase, jamais en cours : le dommage d'une session
    morte reste borné à une phase. Sans cette déclaration tout le cache est
    étiqueté « compagnie » (défaut de `prix`), même obtenu en session vivante.
    Synchrone : à n'appeler que HORS d'une boucle d'événements.
    """
    asyncio.run(fast_flights_patch.controler_session(phase))


def _rapporter_origines(final) -> tuple[int, int, int]:
    """Dit la SORTE de prix de chaque ligne du classement, et la rend.

    Le champ `origine_prix` voyage jusqu'au CSV ; sans lecteur, un run sain
    qui réutilise le cache d'un run dégradé classe prix d'agence et prix
    compagnie dans la même colonne et les imprime côte à côte. Comme les
    autres lignes de ce projet, elle nomme un remède, jamais un nombre nu.
    """
    agence, compagnie, inconnue = prix.repartition_origines(final)
    total = agence + compagnie + inconnue
    if not total:
        return agence, compagnie, inconnue
    if not (compagnie or inconnue):
        print(f"💳 {total} lignes : toutes étiquetées prix d'agence.")
        return agence, compagnie, inconnue
    parts = [f"{agence} agence"]
    if compagnie:
        parts.append(f"{compagnie} compagnie")
    if inconnue:
        parts.append(f"{inconnue} d'origine inconnue")
    print(f"⚠️  {total} lignes : {', '.join(parts)} — entrées d'un run "
          f"antérieur dégradé (session morte), ou prix de ce run après la "
          f"mort de sa session ; ces prix ne se comparent pas à ceux "
          f"d'agence. `--clear-cache` puis un run avec session vivante "
          f"(check_profil.py) les remplace.")
    return agence, compagnie, inconnue


def _rapporter_regime(final=None) -> None:
    """Dit en fin de run sous quel régime de prix il s'est terminé — y compris
    quand il n'y a eu AUCUNE bascule, cas où les alertes de transition n'ont
    rien dit.

    `final` est le classement : sans lui (`None`, run mort avant de le
    produire) rien ne prouve la sorte des prix, et le certificat « agence »
    n'est pas délivré.
    """
    # Sonde de CLÔTURE : sans elle le régime affiché serait celui du dernier
    # contrôle, et une session morte pendant les tronçons ou la lecture des
    # panneaux (aucune frontière derrière) se clôturerait sur « agence sur
    # tout le run » — un certificat de conformité faux. Jamais de rapport
    # « agence » sans ce contrôle.
    _controler_session("la fin du run")
    if final is None:
        hors_agence, equivalence_hors, auditees = None, 0, 0
    else:
        agence, compagnie, inconnue = _rapporter_origines(final)
        hors_agence = compagnie + inconnue
        from scrapers.booking_enrichment import audit_equivalence

        auditees, equivalence_hors = audit_equivalence(final)
    ligne = fast_flights_patch.rapport_regime(
        lignes_hors_agence=hors_agence, equivalence_hors=equivalence_hors,
        panneaux_audites=auditees)
    if ligne:
        print(ligne)
    _rapporter_charge()


#: Les phases d'un run complet à phase calendaire (cf. `scrapers.charge`).
_PHASES_COMPLET = ("calendrier", "phase2", "troncons", "panneaux")


class _Bilan:
    """Ce que le run sait de lui-même au moment de se rapporter."""

    def __init__(self, avec_regime: bool):
        self.final = None          # le classement, tant qu'il n'existe pas
        self._avec_regime = avec_regime
        self._rapporte = False

    def rapporter(self) -> None:
        """Rapporte régime et charge, UNE fois. Le chemin normal l'appelle
        lui-même AVANT d'imprimer les tables (la mise en garde qui les
        invalide doit les précéder) ; sinon la sortie du bloc s'en charge."""
        if self._rapporte:
            return
        self._rapporte = True
        if self._avec_regime:
            _rapporter_regime(self.final)
        else:
            _rapporter_charge()


@contextmanager
def _bilan_de_run(avec_regime: bool = True):
    """Garantit le rapport de charge et de régime, y compris sur une exception.

    Un run qui meurt en route ne rapportait ni charge ni régime — or c'est le
    run pathologique qui a le plus de chances de mourir en route, et c'est de
    celui-là qu'il faut connaître la dépense. Un échec du rapport lui-même ne
    masque jamais l'exception d'origine.
    """
    bilan = _Bilan(avec_regime)
    try:
        yield bilan
    finally:
        try:
            bilan.rapporter()
        except Exception as exc:
            print(f"⚠️  rapport de fin de run impossible "
                  f"({type(exc).__name__}: {exc}).")


def _rapporter_charge() -> None:
    """Dit en fin de run ce qu'il a coûté au compte Google en chargements.

    Le nombre porte son repère : « 204 » seul ne dit rien, « 204 sur un budget
    de 250 » dit qu'il reste de la marge. Les repères sont ceux de
    `scrapers.charge` : ~166 à caches chauds, ~204 en régime stable (le
    préfiltrage et les hubs passent eux aussi par le compte connecté).
    Muet sans réseau (zéro chargement).
    """
    n = charge.chargements()
    if not n:
        return
    reperes = (f"~{charge.RUN_CHAUD} à caches chauds, "
               f"~{charge.RUN_STABLE} en régime stable")
    if charge.depassement():
        print(f"🚨 {n} chargements de page sur le compte Google, au-delà du "
              f"budget de {charge.budget()} ({reperes}) : "
              f"laisse le compte se reposer avant de relancer — 4 runs de "
              f"suite l'ont déjà fait brider 3 h.")
    else:
        print(f"🌐 {n} chargements de page sur le compte Google "
              f"(budget {charge.budget()} ; {reperes}).")


def _annoncer_charge(request, phases, *, prefiltre: bool = False,
                     hubs: bool = False, forcer_prefiltre: bool = False,
                     forcer_hubs: bool = False,
                     incomplet: bool = False) -> None:
    """Dit AVANT toute dépense ce que ce run va charger sur le compte.

    `main` sait si le préfiltre et les hubs sont chauds : il interroge leurs
    caches avec les clés mêmes que le run utilisera, sans réseau. Un run à
    préfiltre froid coûte ~192 pages de plus que le repère, et mieux vaut le
    savoir avant de le lancer que dans le rapport de fin.
    """
    import config

    pages_prefiltre = 0
    if prefiltre or forcer_prefiltre:
        from prefilter import chargements_a_prevoir

        pages_prefiltre = chargements_a_prevoir(
            request, force_refresh=forcer_prefiltre)
    hubs_froids = False
    if ((hubs or forcer_hubs) and not config.SELF_TRANSFER_HUBS
            and config.USE_HUB_DISCOVERY):
        from scrapers import hub_discovery

        hubs_froids = forcer_hubs or not hub_discovery.hubs_en_cache(request)
    charge.annoncer(phases, prefiltre=pages_prefiltre,
                    hubs_froids=hubs_froids, incomplet=incomplet)

    # Le TROISIÈME froid, et le plus coûteux des trois. L'annonce savait
    # nommer un préfiltre froid et des hubs périmés ; elle ignorait un cache
    # de PAGES invalidé. MESURÉ le 2026-11-07 : l'empreinte passe à v3, 219
    # entrées deviennent illisibles, et le run charge 351 pages là où le même
    # travail en coûte 183 une fois le cache reconstruit — pendant que
    # l'annonce disait « ~178 ».
    #
    # On NE GONFLE PAS le budget avec ce nombre, contrairement au préfiltre
    # froid : une entrée périmée ne coûte une page que si le run en a besoin,
    # et on ne sait pas lesquelles. 219 périmées n'ont coûté que ~138 pages
    # de plus. Annoncer ce qu'on sait, ne pas inventer ce qu'on ignore —
    # l'alarme de budget sonnera, et cette ligne-ci dira pourquoi.
    import cache

    perimees = cache.entrees_perimees()
    if perimees:
        print(f"📦 Cache de pages INVALIDÉ : {perimees} entrée(s) ignorée(s) "
              f"(empreinte v{cache.CACHE_VERSION}). Ce run rechargera celles "
              f"dont il a besoin — compte nettement plus que le repère "
              f"ci-dessus, et le budget sonnera sans que ce soit une dérive.")


def _run_self_transfer(google_results, request):
    """Hubs (découverte), puis tronçons : deux frontières, deux contrôles."""
    from scrapers import charge

    hubs = resolve_hubs(request)
    _controler_session("les tronçons")
    # MESURÉ et non estimé : tronçons et panneaux tombent entre deux
    # frontières de journal et restaient agrégés — le seul bloc où
    # l'estimation déborde, 2× les deux runs.
    with charge.mesurer("tronçons"):
        return run_self_transfer_builder(google_results, request, hubs=hubs)


def resolve_hubs(request) -> list[str]:
    """Hubs self-transfer : override explicite de config, sinon Phase 0.

    `SELF_TRANSFER_HUBS` non vide court-circuite la découverte — utile en debug
    ou pour reproduire un run passé.
    """
    from config import SELF_TRANSFER_HUBS, USE_HUB_DISCOVERY

    if SELF_TRANSFER_HUBS:
        print(f"🛰️  Hubs forcés par config : {list(SELF_TRANSFER_HUBS)}")
        return list(SELF_TRANSFER_HUBS)
    if not USE_HUB_DISCOVERY:
        print("ℹ️  USE_HUB_DISCOVERY=False et SELF_TRANSFER_HUBS vide "
              "→ self-transfer sauté")
        return []
    from scrapers.hub_discovery import discover_hubs
    _controler_session("la découverte de hubs")
    return discover_hubs(request)


# Les tailles des listes que `reporting.py` imprime. Dupliquées ici parce que
# le calcul de « quoi afficher » appartient à `main`, pas à l'afficheur ; un
# test les compare aux valeurs par défaut de `reporting` pour qu'elles ne
# dérivent pas en silence.
N_TOP_SCORE = 30
# La liste par score est lue sur 45 rangs, pas 30 : c'est une MARGE contre un
# déplacement de rang, pas une taille d'affichage. La pénalité bagage ne
# s'applique qu'aux offres lues, donc elle ne peut que les faire reculer, et
# une offre non lue remonte alors dans les 30 imprimés. 15 rangs couvrent
# largement ce que la pénalité peut provoquer. Une marge peut un jour être
# insuffisante : `enrich_with_booking_panels` le DIT (cf. `_imprimees_sans_lecture`).
N_SCORE_LU = 45
N_TOP_PRIX = 15
N_TOP_RAPIDES = 10
N_SELF_TRANSFER = 10


def offres_a_afficher(final: list, n_score: int = N_SCORE_LU) -> list:
    """L'UNION, dédupliquée, de ce que `print_final_report` imprime.

    Ce sont ces offres, et elles seules, dont le panneau vaut d'être lu : il
    donne le vendeur, la franchise bagage et les liens, que le rapport
    affiche. Le classement, lui, ne dépend plus du panneau.

    Calculée sur le classement tel qu'il arrive (prix de recherche), donc
    avant que la pénalité bagage ne le remue : une offre qui n'entre dans un
    top qu'après cette pénalité s'imprimera sans vendeur.
    """
    from reporting import _prix_retenu

    listes = [
        final[:n_score],
        sorted(final, key=_prix_retenu)[:N_TOP_PRIX],
        sorted((f for f in final if f.duree_min > 0),
               key=lambda f: f.duree_min)[:N_TOP_RAPIDES],
        sorted((f for f in final if f.self_transfer),
               key=_prix_retenu)[:N_SELF_TRANSFER],
    ]
    # Par identité : on part de `final`, et les listes en tirent leurs
    # éléments. Ordre du classement conservé.
    retenus = {id(f) for liste in listes for f in liste}
    return [f for f in final if id(f) in retenus]


def _arreter_sur_degradation(exc) -> None:
    """Les trois gestes d'une coupure, au même endroit.

    EFFACER ce que ce run a écrit : une entrée de cache écrite pendant la
    dégradation vaut 24 h de mauvais prix, et les CSV qui en découlent
    n'expirent jamais. Les entrées des runs PRÉCÉDENTS restent — elles ont
    été écrites dans un régime sain.

    NOTER l'heure, parce que c'est elle qui dit quand reprendre. Le run qui
    s'arrête n'est pas celui qui lira la note, d'où un fichier.

    NE RIEN LIVRER : les CSV précédents restent en place. Mieux vaut la
    mesure d'hier, saine, qu'un classement d'aujourd'hui bâti sur des prix
    compagnie étiquetés « agence ».
    """
    from scrapers import charge

    import cache

    efface = cache.oublier_ce_run()
    note = charge.noter_degradation(str(exc))
    print(f"\n🛑 RUN INTERROMPU — {exc}")
    print(f"   {efface} entrée(s) de cache écrite(s) par ce run ont été "
          f"effacée(s) : elles portaient des prix lus en régime dégradé.")
    print(f"   Les CSV précédents sont intacts et restent la dernière mesure "
          f"saine.")
    print(f"   Dégradation notée à {note['quand'][:19]}. Reprise possible à "
          f"partir de {note['reprise_possible'][:19]} "
          f"(~{charge.FENETRE_DE_REPOS_H} h, mesuré après le bridage du "
          f"2026-10-18).")
    print(f"   Vérifier d'abord : uv run python check_profil.py --panneau")


def livrer_ranking(final: list) -> None:
    """Écrit le classement livré, et lui seul.

    UN point d'écriture et non cinq. Mesuré le 2026-11-07 : le filtre
    `offres_a_livrer` était appelé sur les cinq `save_flights_to_csv` du
    module, et la mutation qui remettait `final` brut n'était tuée que sur UN
    d'entre eux — les quatre autres vivent dans des modes à réseau, hors de
    portée des tests. Réduire à un seul site rend la garde réelle au lieu de
    la multiplier par cinq.
    """
    save_flights_to_csv(offres_a_livrer(final), FINAL_RANKING_CSV)


def offres_a_livrer(final: list) -> list:
    """Les offres dont le prix a RÉELLEMENT été lu sur une page de réservation.

    Décision du propriétaire, le 2026-11-07 : le prix affiché sert à classer
    et à décider quels panneaux lire, mais il ne sort pas dans les données —
    « même s'il est peut-être proche du prix réservable, ce n'est pas le prix
    réservable, qui lui est réel ».

    Le critère est le VENDEUR, et non `prix_reservable > 0` : une offre
    `not-pinnable` se voit recopier le prix affiché dans `prix_reservable`
    par `apply_panels`, et la colonne dirait « vérifié » sur un prix qui ne
    l'est pas. Le vendeur, lui, n'existe que si un panneau a été lu.

    Une lecture `degraded:` est livrée : le panneau a bien été lu, une ligne
    vendeur s'est perdue, et l'étiquette le dit. C'est un prix réel et moins
    complet, pas un prix affiché déguisé.

    On FILTRE sans retrier : le fichier livré garde l'ordre du classement.

    MESURÉ au run du 2026-11-07 : 53 offres sur 135. Les 82 autres n'étaient
    pas destinées à être lues — on ne paie pas une page pour une offre qu'on
    ne retient pas, et leur prix affiché ne vaut donc rien à la livraison.
    """
    return [o for o in final if o.vendeur]


def _imprimees_sans_lecture(enrichies: list) -> list:
    """Les offres que le rapport imprimera SANS que leur panneau ait été tenté.

    On recalcule l'union sur le classement APRÈS enrichissement, aux tailles
    réellement imprimées (`n_score=N_TOP_SCORE`, sans marge). Une offre y est
    « non lue » si `enrichment_stage` est vide : toute tentative, réussie ou
    non (`ok`, `degraded:`, `partial:`, `not-pinnable:`), pose une étiquette,
    et seule la garde de `enrich_offers_async` laisse l'offre INTACTE. On
    ne compare surtout pas à l'offre d'avant : un panneau échoué la
    modifie, et signalerait à tort une marge insuffisante (~20 % de panneaux
    appauvris, même session valide).
    """
    return [o for o in offres_a_afficher(enrichies, n_score=N_TOP_SCORE)
            if not o.enrichment_stage and not o.vendeur]


def enrich_with_booking_panels(final: list, request) -> list:
    """Reclasse les finalistes sur le prix réservable.

    Rend `final` inchangé si la passe est désactivée, n'a rien enrichi, ou si
    sa validation de configuration échoue (I2) : mieux vaut un classement sur
    les prix affichés qu'un run qui plante.

    Les 4 constantes sont lues PAR ATTRIBUT (`config.XXX`), jamais gelées par
    `from config import ...` : un `from config import USE_BOOKING_PANEL` au
    sommet du module figerait le nom à l'import et rendrait tout
    `monkeypatch.setattr(config, "USE_BOOKING_PANEL", ...)` inopérant — même
    distinction que Task 5 et Task 10 sur ce dépôt.
    """
    import asyncio

    import config
    from scrapers import booking_enrichment, booking_panel
    from scrapers.booking_enrichment import enrich_offers_async

    if not config.USE_BOOKING_PANEL:
        return final

    from scrapers import charge

    a_afficher = offres_a_afficher(final)
    try:
        with charge.mesurer("panneaux"):
            enriched, warnings = asyncio.run(enrich_offers_async(
                final,
                locale=config.BOOKING_PANEL_LOCALE,
                requirement=request.baggage,
                a_afficher=a_afficher,
            ))
    except ValueError as e:
        # I2 — `_validate_before_spending_network` échoue AVANT le premier
        # fetch, mais ce point d'appel arrive APRÈS Phase 1/2 et le
        # self-transfer : des heures de scraping sont déjà payées. Sans ce
        # garde-fou, le ValueError remontait par `asyncio.run` jusqu'à
        # `main()`, qui mourait avant d'écrire FINAL_RANKING_CSV ni d'appeler
        # `print_final_report` — en contradiction directe avec la docstring
        # ci-dessus. Le message est diagnostique (il nomme la valeur fautive
        # et les valeurs admises) : on l'imprime et on repart sur les prix
        # affichés, comme pour une passe désactivée ou vide.
        print(f"⚠️  {e} — classement sur les prix affichés.")
        return final
    for warning in warnings:
        # Un `*:exception:` peut venir d'un hoquet réseau OU d'un vrai bug de
        # code, que les deux couches de garde de l'enrichissement attrapent
        # désormais au lieu de le laisser planter. Le marquer différemment
        # évite qu'il se perde parmi les avertissements de routine.
        marker = "❌" if ":exception:" in warning else "⚠️ "
        print(f"{marker} {warning}")
    # Compter les panneaux LUS, et non les lignes du classement. Depuis que
    # l'enrichissement rend AUSSI les offres hors coupe et celles dont le
    # panneau a échoué, `len(enriched)` est la taille du classement entier :
    # l'afficher annoncerait « 55/25 offres enrichies ». C'est `vendeur` qui
    # atteste qu'un panneau a réellement été lu.
    lus = sum(1 for o in enriched if o.vendeur)
    # Jamais silencieux : une marge qu'on croit suffisante est la forme
    # exacte d'une dégradation silencieuse.
    sans_lecture = _imprimees_sans_lecture(enriched)
    if sans_lecture:
        print(f"⚠️  marge:insuffisante {len(sans_lecture)} offre(s) imprimée(s) "
              f"sans panneau lu (vendeur, bagage et liens absents) — la "
              f"pénalité bagage a déplacé le classement au-delà des "
              f"{N_SCORE_LU} rangs lus ; élargir N_SCORE_LU.")
    if not lus:
        # `if not enriched` ne pouvait plus l'attraper : la liste n'est
        # désormais jamais vide quand `final` ne l'est pas, donc un run à
        # zéro panneau lu se serait présenté comme un succès.
        print("⚠️  Aucun panneau de réservation lisible → classement sur les "
              "prix affichés par Google (remise OTA non appliquée).")
        return enriched
    # Le dénominateur est ce qu'on a DEMANDÉ de lire : les offres que le
    # rapport imprime. Les autres sont classées sur leur prix de recherche.
    demandes = len(a_afficher)
    print(f"💳 {lus}/{demandes} panneaux lus pour les {demandes} offres "
          f"affichées (sur {len(final)} classées)")
    _rapporter_equivalence(enriched)
    # Le TAUX de gabarits appauvris, et seulement s'il y en a eu. C'est la
    # seule forme interprétable : « 3 sur 25 » se lit comme de la variance
    # — mesurée à ~20 % avec une session valide — là où l'ancien
    # avertissement binaire se lisait comme une panne et a coûté une
    # repréparation de profil inutile. Zéro ne mérite pas de ligne : le
    # silence est l'information.
    appauvris = booking_panel.panneaux_appauvris()
    if appauvris:
        # Le dénominateur compte des LECTURES, pas des offres : un
        # panneau se lit par billet, et un self-transfer en demande
        # jusqu'à quatre. Comparer à `len(final)` rendait l'heuristique
        # inutilisable — 161 appauvris contre « 75 lectures demandées ».
        lectures = booking_panel.lectures_de_panneau()
        part = f" ({appauvris}/{lectures})" if lectures else ""
        print(f"📉 {appauvris} panneau(x) appauvri(s) sur {lectures} "
              f"lecture(s){part} — ne soupçonner la session que si cette "
              f"part approche la totalité.")
    # L'économie du mémo, rapportée : sans ce compte elle est invisible,
    # et personne ne saura si le mécanisme sert encore. Le 2026-10-18,
    # 41 % de la charge était du doublon — et 2 500 chargements en une
    # journée ont fait brider le compte pendant trois heures.
    evitees = booking_enrichment.lectures_evitees()
    if evitees:
        print(f"♻️  {evitees} lecture(s) de panneau évitée(s) par le mémo")

    _rapporter_plancher()
    return enriched


def _rapporter_plancher() -> None:
    """Le PLANCHER, par cause : ce que le run a réellement PERDU.

    Extrait de `enrich_with_booking_panels` pour être testable seul, comme
    `_rapporter_equivalence` ci-dessous. Ne lit que des compteurs de process,
    d'où l'absence d'argument.

    « 12 sur 73 » ne dit pas quoi corriger ; « 6 chaînes absentes, 8 reprises
    appauvri, 4 reprises timeout » le dit. Une offre perdue en silence est un
    échec du critère d'acceptation, même si le taux global est bon.

    Depuis le 2026-11-07, une chaîne que le blob `ds:1` ne résout pas n'entre
    ICI que si le repli ne porte pas le voyage entier (`_repli_degrade`) :
    `parse_segment_refs` lit désormais la chaîne complète de la ligne, donc
    un blob muet ne coûte plus rien. Le compter faisait annoncer 4 pertes sur
    une page dont les dix lignes étaient entières.
    """
    import fast_flights_patch

    from scrapers import booking_panel

    # Les chaînes portent leur PART. Le compteur dénombre des lignes de
    # vol analysées sur toutes les pages du run — plusieurs milliers —
    # et la plupart ne concourent jamais au classement. Au run du
    # 2026-10-18 il annonçait « 3308 ambiguës » pendant que 97 % des
    # offres étaient enrichies : les deux étaient vrais, mais un
    # numérateur seul se lit comme une catastrophe.
    examinees = fast_flights_patch.chaines_examinees()
    postes = [
        f"{n} chaîne(s) {cause}"
        + (f" sur {examinees} ({100 * n // examinees} %)" if examinees else "")
        for cause, n in sorted(fast_flights_patch.chaines_sans_appariement().items())
    ] + [
        f"{n} reprise(s) {cause}"
        for cause, n in sorted(booking_panel.reprises_de_panneau().items())
    ]
    if postes:
        print(f"📉 plancher : {', '.join(postes)}")

    # Ce que chaque bloc a RÉELLEMENT chargé, en face de ce que le modèle
    # prévoyait. Sans cette ligne, l'écart reste un agrégat et `PAGES_PAR_PHASE`
    # ne peut être corrigé qu'au jugé.
    from scrapers import charge

    mesure = charge.pages_par_passe()
    if mesure:
        postes_charge = [
            f"{nom} {reel}"
            + (f"/{charge.PAGES_PAR_PHASE[cle]} prévu"
               if (cle := nom.replace("ç", "c")) in charge.PAGES_PAR_PHASE
               else "")
            for nom, reel in sorted(mesure.items())
        ]
        print(f"🧾 charge mesurée : {', '.join(postes_charge)} "
              f"(total run {charge.chargements()})")



def _rapporter_equivalence(enrichies: list) -> None:
    """Dit combien de panneaux lus coïncident avec le prix de recherche.

    Le taux porte son dénominateur ET son biais : les panneaux lus sont ceux
    des offres AFFICHÉES, donc les moins chères. Ce n'est pas un taux du
    classement entier, et la ligne le dit plutôt que de laisser le croire.
    """
    from scrapers.booking_enrichment import audit_equivalence

    auditees, hors = audit_equivalence(enrichies)
    if not auditees:
        return
    if hors:
        print(f"🔎 équivalence : {hors}/{auditees} panneau(x) lu(s) hors "
              f"tolérance entre minimum du panneau et prix de recherche — "
              f"lire les price-equivalence ci-dessus ; si la plupart des "
              f"panneaux s'écartent, soupçonner le jeton d'URL avant "
              f"l'itinéraire. Échantillon biaisé : offres affichées, donc "
              f"les moins chères, pas le classement entier.")
    else:
        print(f"🔎 équivalence : {auditees}/{auditees} panneaux lus coïncident "
              f"avec le prix de recherche. Échantillon biaisé : offres "
              f"affichées, donc les moins chères, pas le classement entier.")


def _run_phase1_then_phase2(request) -> list:
    """Phase 1 (calendar matrix) → filter → top-N → Phase 2 (fast-flights ciblé)."""
    from prefilter import prefilter_routes_async
    from scrapers.calendar_picker_scraper import (
        run_calendar_picker_scraper_async, filter_and_select_top_n,
    )

    async def _phase1():
        await fast_flights_patch.controler_session("le préfiltrage")
        valid_routes = await prefilter_routes_async(request)
        await fast_flights_patch.controler_session("le calendrier")
        cells = await run_calendar_picker_scraper_async(
            valid_routes, request)
        return cells

    cells = asyncio.run(_phase1())

    if not cells:
        print("\n⚠️  Phase 1 a retourné 0 cellule pour TOUTES les routes.")
        print("    Le DOM Google a peut-être changé. Relance en mode legacy :")
        print("        python main.py --legacy")
        return []

    combos = filter_and_select_top_n(
        cells, request, top_n=TOP_COMBOS_PHASE2)
    print(f"\n🎯 Phase 1 → Phase 2 : {len(combos)} combos sélectionnés "
          f"(top-{TOP_COMBOS_PHASE2}/route après filtre weekday/durée/prix)")

    if not combos:
        print("⚠️  0 combo après filtrage. Vérifie, dans ton contrat : "
              "legs[].weekdays, legs[].nights, min_price/max_price, "
              "et la fenêtre departure_from/departure_to.")
        return []

    _controler_session("la phase 2 Google")
    return run_google_flights_scraper(request, combos_override=combos)


def main(request):
    """Run complet : Phase 1 calendar → Phase 2 fast-flights → self-transfer → ranking"""
    _exiger_profil()
    os.makedirs(DATA_DIR, exist_ok=True)
    _annoncer_charge(request, _PHASES_COMPLET if USE_CALENDAR_PHASE
                     else ("troncons", "panneaux"),
                     prefiltre=USE_PREFILTER, hubs=True,
                     incomplet=not USE_CALENDAR_PHASE)

    with _bilan_de_run() as bilan:
        if USE_CALENDAR_PHASE:
            google_results = _run_phase1_then_phase2(request)
        else:
            _controler_session("la recherche Google")
            google_results = run_google_flights_scraper(request)

        save_flights_to_csv(google_results, GOOGLE_FLIGHTS_CSV)
        print(f"💾 Google Flights sauvé : {GOOGLE_FLIGHTS_CSV}")

        self_transfer_results = _run_self_transfer(google_results, request)
        save_flights_to_csv(self_transfer_results, SELF_TRANSFER_CSV)
        print(f"💾 Self-transfer sauvé : {SELF_TRANSFER_CSV}")

        final = aggregate_and_rank(
            google_results, self_transfer_results, request)
        final = enrich_with_booking_panels(final, request)
        bilan.final = final
        livrer_ranking(final)
        print(f"💾 Ranking final sauvé : {FINAL_RANKING_CSV}")

        bilan.rapporter()
        print_final_report(final)
        print(f"\n\n✅ Terminé. CSVs disponibles dans {DATA_DIR}/")


def main_legacy(request):
    """Pipeline legacy : skip Phase 1, fast-flights sur toutes les combinaisons."""
    _exiger_profil()
    os.makedirs(DATA_DIR, exist_ok=True)
    _annoncer_charge(request, ("troncons", "panneaux"), hubs=True,
                     prefiltre=USE_PREFILTER, incomplet=True)
    with _bilan_de_run() as bilan:
        _controler_session("la recherche Google")
        google_results = run_google_flights_scraper(request)
        save_flights_to_csv(google_results, GOOGLE_FLIGHTS_CSV)

        self_transfer_results = _run_self_transfer(google_results, request)
        save_flights_to_csv(self_transfer_results, SELF_TRANSFER_CSV)

        final = aggregate_and_rank(
            google_results, self_transfer_results, request)
        final = enrich_with_booking_panels(final, request)
        bilan.final = final
        livrer_ranking(final)
        bilan.rapporter()
        print_final_report(final)


def main_calendar_only(request):
    """Phase 1 seule. Dump CSV des cellules brutes (debug / scouting)."""
    _exiger_profil()
    import csv
    from prefilter import prefilter_routes_async
    from scrapers.calendar_picker_scraper import run_calendar_picker_scraper_async

    os.makedirs(DATA_DIR, exist_ok=True)
    _annoncer_charge(request, ("calendrier",), prefiltre=True)

    async def _go():
        await fast_flights_patch.controler_session("le préfiltrage")
        valid_routes = await prefilter_routes_async(request)
        await fast_flights_patch.controler_session("le calendrier")
        return await run_calendar_picker_scraper_async(
            valid_routes, request)

    with _bilan_de_run(avec_regime=False):
        cells = asyncio.run(_go())

    out_path = f"{DATA_DIR}/calendar_matrix.csv"
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "dep", "arrival", "date_aller", "date_retour", "duration",
            "prix", "weekday_aller", "weekday_retour", "deeplink_token",
        ])
        for c in cells:
            writer.writerow([
                c.dep, c.arrival, c.date_aller.isoformat(), c.date_retour.isoformat(),
                (c.date_retour - c.date_aller).days, c.prix,
                c.date_aller.weekday(), c.date_retour.weekday(), c.deeplink_token,
            ])
    print(f"\n💾 {len(cells)} cellules sauvées dans {out_path}")


def main_google_only(request):
    _exiger_profil()
    os.makedirs(DATA_DIR, exist_ok=True)
    _annoncer_charge(request, ("calendrier", "phase2", "panneaux")
                     if USE_CALENDAR_PHASE else ("panneaux",),
                     prefiltre=USE_PREFILTER,
                     incomplet=not USE_CALENDAR_PHASE)

    with _bilan_de_run() as bilan:
        if USE_CALENDAR_PHASE:
            google_results = _run_phase1_then_phase2(request)
        else:
            _controler_session("la recherche Google")
            google_results = run_google_flights_scraper(request)

        save_flights_to_csv(google_results, GOOGLE_FLIGHTS_CSV)
        print(f"💾 Google Flights sauvé : {GOOGLE_FLIGHTS_CSV}")

        self_transfer_results = load_flights_from_csv(SELF_TRANSFER_CSV)
        if self_transfer_results:
            before = len(self_transfer_results)
            self_transfer_results = filter_offers(self_transfer_results, request)
            dropped = before - len(self_transfer_results)
            msg = f"📂 Self-transfer rechargé depuis CSV : {len(self_transfer_results)} offres"
            if dropped:
                msg += f" ({dropped} filtrées hors requête)"
            print(msg)
        else:
            print("ℹ️  Pas de self-transfer.csv, ranking basé uniquement sur Google Flights")

        final = aggregate_and_rank(
            google_results, self_transfer_results, request)
        final = enrich_with_booking_panels(final, request)
        bilan.final = final
        livrer_ranking(final)
        print(f"💾 Ranking final sauvé : {FINAL_RANKING_CSV}")
        bilan.rapporter()
        print_final_report(final)


def main_self_transfer_only(request):
    _exiger_profil()
    google_results = load_flights_from_csv(GOOGLE_FLIGHTS_CSV)
    if not google_results:
        print("❌ Pas de CSV Google Flights, lance d'abord le run complet ou --google-only")
        return
    before = len(google_results)
    google_results = filter_offers(google_results, request)
    dropped = before - len(google_results)
    msg = f"📂 {len(google_results)} résultats Google chargés"
    if dropped:
        msg += f" ({dropped} filtrés hors requête)"
    print(msg)

    _annoncer_charge(request, ("troncons", "panneaux"), hubs=True)
    with _bilan_de_run() as bilan:
        self_transfer_results = _run_self_transfer(google_results, request)
        save_flights_to_csv(self_transfer_results, SELF_TRANSFER_CSV)

        final = aggregate_and_rank(
            google_results, self_transfer_results, request)
        final = enrich_with_booking_panels(final, request)
        bilan.final = final
        livrer_ranking(final)
        bilan.rapporter()
        print_final_report(final)


def main_from_csv(request):
    google_results = load_flights_from_csv(GOOGLE_FLIGHTS_CSV)
    self_transfer_results = load_flights_from_csv(SELF_TRANSFER_CSV)

    before_g, before_st = len(google_results), len(self_transfer_results)
    google_results = filter_offers(google_results, request)
    self_transfer_results = filter_offers(self_transfer_results, request)
    dropped = (before_g - len(google_results)) + (before_st - len(self_transfer_results))
    print(
        f"📂 Rechargement : {len(google_results)} Google + {len(self_transfer_results)} Self-transfer "
        f"(à partir de {before_g} + {before_st} dans les CSVs)"
    )
    if dropped:
        print(f"🔪 {dropped} offres filtrées hors requête (fenêtre / jours / séjours / aéroports / prix)")

    final = aggregate_and_rank(
        google_results, self_transfer_results, request)
    # Pas d'enrichissement ici : les deux côtés viennent du CSV, donc tous les
    # `prix_billet` sont périmés. Un `prix_reservable` lu maintenant contre un
    # prix affiché d'il y a plusieurs heures rendrait le garde-fou de remise
    # dénué de sens — ce projet a mesuré +12 % de
    # dérive en deux heures. Le classement reste donc sur les prix affichés.
    print("ℹ️  Rechargement CSV : classement sur les prix affichés, sans "
          "enrichissement — les prix du CSV ne sont plus contemporains d'un "
          "panneau lu maintenant.")
    livrer_ranking(final)
    # Les deux côtés viennent du CSV : c'est le cas où les sortes de prix se
    # mélangent le plus facilement, et aucune session n'a été constatée.
    _rapporter_origines(final)
    print_final_report(final)


def main_clear_cache():
    from cache import clear_cache
    clear_cache()


def main_force_prefilter(request):
    _exiger_profil()
    from prefilter import prefilter_routes
    _annoncer_charge(request, (), forcer_prefiltre=True)
    with _bilan_de_run(avec_regime=False):
        _controler_session("le préfiltrage")
        prefilter_routes(request, force_refresh=True)


def main_discover_hubs(request):
    """Phase 0 seule : affiche les hubs calculés et ce qui les motive."""
    _exiger_profil()
    from scrapers.hub_discovery import discover_hubs
    _annoncer_charge(request, (), hubs=True)
    with _bilan_de_run(avec_regime=False):
        _controler_session("la découverte de hubs")
        discover_hubs(request)


def main_force_hubs(request):
    """Recalcule les hubs en ignorant le cache."""
    _exiger_profil()
    from scrapers.hub_discovery import discover_hubs
    _annoncer_charge(request, (), forcer_hubs=True)
    with _bilan_de_run(avec_regime=False):
        _controler_session("la découverte de hubs")
        discover_hubs(request, force_refresh=True)


def main_cache_stats():
    from cache import cache_stats
    cache_stats()


def print_usage():
    """L'aide des MODES, qui complète celle d'`argparse` sur les paramètres.

    Les deux sont imprimées ensemble : l'ancienne version interceptait
    `--help` avant argparse, donc l'utilisateur ne voyait jamais `--search`
    — désormais obligatoire — ni les six drapeaux de surcharge. C'est le
    premier texte que lit quelqu'un, et il annonçait une invocation qui sort
    maintenant en code 2.
    """
    import cli

    cli.parser().print_help()
    print()
    print("Modes (combinables avec les paramètres ci-dessus) :")
    print("  --legacy              pipeline legacy, sans la phase calendaire")
    print("  --calendar-only       phase 1 seule, dump calendar_matrix.csv")
    print("  --google-only         Google Flights seul")
    print("  --self-transfer-only  self-transfer seul")
    print("  --from-csv            re-classement depuis les CSV, sans réseau")
    print("  --discover-hubs       phase 0 seule : hubs et leur justification")
    print("  --force-hubs          recalcul des hubs, cache ignoré")
    print("  --force-prefilter     nouveau préfiltrage, cache ignoré")
    print()
    print("Modes sans paramètres (ni --search ni réseau) :")
    print("  --clear-cache         vide le cache")
    print("  --cache-stats         statistiques du cache")
    print()
    print("Exemple :")
    print("  python main.py --search data/exemples/aller-retour.json "
          "--max-price 3000")


if __name__ == "__main__":
    import cli
    from search_request import SearchRequestError

    # La requête est construite et validée AVANT toute dépense réseau, puis
    # transmise à la phase choisie. `config.py` ne porte plus aucun paramètre
    # de recherche : il n'y a qu'une source de vérité.
    modes = {
        "--from-csv": main_from_csv,
        "--self-transfer-only": main_self_transfer_only,
        "--google-only": main_google_only,
        "--legacy": main_legacy,
        "--calendar-only": main_calendar_only,
        "--clear-cache": main_clear_cache,
        "--force-prefilter": main_force_prefilter,
        "--cache-stats": main_cache_stats,
        "--discover-hubs": main_discover_hubs,
        "--force-hubs": main_force_hubs,
    }
    argv = sys.argv[1:]
    # Ces modes ne prennent NI requête ni réseau. Ils sont reconnus où qu'ils
    # soient sur la ligne : les chercher seulement en première position créait
    # une dépendance à l'ordre des drapeaux que rien n'annonçait, et
    # `--search x.json --cache-stats` plantait en TypeError.
    sans_requete = {"--clear-cache", "--cache-stats", "-h", "--help"}
    nu = next((a for a in argv if a in sans_requete), None)
    if nu is not None:
        if nu in ("-h", "--help"):
            print_usage()
        else:
            modes[nu]()
        sys.exit(0)

    try:
        request = cli.build_request(
            [a for a in argv if a not in modes])
    except SearchRequestError as e:
        print(str(e), file=sys.stderr)
        sys.exit(cli.EXIT_INVALID)
    except cli.UnsupportedSearch as e:
        print(str(e), file=sys.stderr)
        sys.exit(cli.EXIT_UNSUPPORTED)

    mode = next((a for a in argv if a in modes), None)
    # LE seul site de coupure. Le fusible lève depuis la lecture d'un
    # panneau ; `main` n'attrape que `ValueError` et les deux `except
    # Exception` de l'enrichissement entourent l'épinglage et les liens,
    # donc l'exception remonte intacte jusqu'ici.
    from scrapers.charge import RegimeDegrade

    try:
        (modes[mode] if mode else main)(request)
    except RegimeDegrade as exc:
        _arreter_sur_degradation(exc)
        sys.exit(1)
    sys.exit(0)
