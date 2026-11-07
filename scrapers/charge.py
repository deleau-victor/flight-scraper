"""La charge que le run fait peser sur le compte Google connecté.

Chaque chargement de page depuis le profil connecté coûte au compte. Le
2026-10-18, environ 2 500 chargements en une journée l'ont fait brider
pendant trois heures : plus aucun prix d'agence, ni ici ni dans le navigateur
personnel du propriétaire. Un run pathologique en a coûté 636, et quatre de
suite ont suffi. Ce module rend la dérive visible AVANT qu'elle coûte trois
heures.

Les REPÈRES, tous mesurés ou dérivés de TTL du dépôt :

  * ~166 : le run à préfiltre ET hubs chauds (2 calendrier, 29 phase 2,
    105 tronçons, ~30 panneaux) ;
  * ~204 : le run en régime STABLE, moyenne lissée. Le préfiltrage (192
    pages tous les 7 jours) et les sondes de hubs (~315 à l'expiration du
    cache de 30 jours) passent eux aussi par le compte connecté : on les
    amortit au rythme d'un run par jour, soit 166 + 192/7 (27) + 315/30
    (10,5) = ~204. Un amortissement ne s'additionne PAS à son propre poste ;
    c'est le calcul du régime stable, pas celui d'un démarrage à froid ;
  * 192 + 166 = 358 un jour de préfiltre froid, 673 si les hubs expirent le
    même jour. Ces jours-là sont ANNONCÉS avant la dépense (`annoncer`).

Le budget AVERTIT, il n'INTERROMPT jamais : un run coupé au milieu laisse un
cache à moitié écrit et des offres sans prix, ce qui coûte plus cher que de
le laisser finir. C'est une décision, pas un oubli — ne pas lever d'exception
ici.

État de PROCESS, comme les autres compteurs du dépôt : il mesure un run.
"""

from __future__ import annotations

import contextlib
import itertools

#: Pages chargées par phase, run à caches chauds.
#:
#: MESURÉ le 2026-11-07 à 16 h par `charge.mesurer`, qui compte les blocs au
#: lieu de les estimer — la première décomposition réelle du dépôt :
#:
#:     🧾 charge mesurée : panneaux 139/30 prévu, tronçons 26/105 prévu
#:
#: Le modèle précédent se trompait DANS LES DEUX SENS, et les deux erreurs se
#: compensaient à moitié : l'agrégat tronçons+panneaux paraissait « 2× trop
#: bas » (135 prévus, 267 puis 304 mesurés), ce qui masquait complètement la
#: structure. Multiplier le bloc par deux, comme la tentation en était, aurait
#: rendu les DEUX postes plus faux.
#:
#: `panneaux` à 139 et non 30 : une offre n'émet pas une page mais deux à
#: quatre — épinglage du retour, puis panneau par billet (cf. la docstring de
#: `enrich_offer_async`). 53 offres affichées en ont coûté 139, soit ~2,6
#: chacune, et le mémo en avait déjà évité 32.
#:
#: `troncons` à 26 et non 105 : la valeur de 105 venait d'un run dont le cache
#: de pages était froid. UNE SEULE décomposition existe à ce jour ; le même
#: bloc a coûté 304 le matin même, cache invalidé par l'empreinte v3. L'écart
#: n'est donc pas du bruit, c'est la différence chaud/froid — et l'estimateur
#: ne sait PAS annoncer un cache de pages invalidé, seulement un préfiltre ou
#: des hubs périmés.
PAGES_PAR_PHASE = {
    "calendrier": 2,
    "phase2": 29,
    "troncons": 26,
    "panneaux": 139,
}
#: Le run à préfiltre et hubs chauds : la somme des phases.
RUN_CHAUD = sum(PAGES_PAR_PHASE.values())
#: Sondes de découverte de hubs quand leur cache (30 j) a expiré. Estimation
#: d'ordre de grandeur : le compte exact dépend des passerelles trouvées.
SONDES_HUBS = 315
#: Le run en régime stable : `RUN_CHAUD` + 192/7 (préfiltre, TTL
#: `ROUTE_VALIDITY_TTL_DAYS` = 7) + 315/30 (hubs, TTL `HUB_DISCOVERY_TTL_DAYS`
#: = 30), un run par jour. 192 = 16 routes x 12 dates
#: (`prefilter.TEST_DATES_PER_ROUTE`) ; 315 = estimation d'ordre de grandeur
#: des sondes.
#:
#: 196 + 27 + 10,5 = 233,5. ATTENTION : `BUDGET_PAR_RUN` ne laisse plus que
#: ~7 % de marge au-dessus, contre ~22 % avant la correction. Le relever est
#: une décision à prendre sur une seconde décomposition, pas sur celle-ci.
RUN_STABLE = 234

#: Au-delà, le run est anormalement lourd pour le compte. Entre le run stable
#: (~204) et le run pathologique mesuré (636), avec de la marge pour un
#: voyage plus large que d'ordinaire. Un préfiltre ou des hubs froids,
#: annoncés avant la dépense, RELÈVENT ce budget (cf. `budget`) : ils ne sont
#: pas une dérive.
BUDGET_PAR_RUN = 250

# `itertools.count().__next__` est UNE opération C, donc atomique sous le GIL :
# avec 5 workers, `n += 1` perdait des mises à jour, et un compteur
# anti-bridage se trompe toujours du mauvais côté, en sous-estimant.
def _nouveau_compteur():
    return itertools.count(1)


_compteur = _nouveau_compteur()
#: Pages d'un démarrage à froid, déjà ANNONCÉES avant la dépense.
_froid_annonce = 0


#: Ce que chaque BLOC a coûté, mesuré et non estimé. Le journal décompose
#: déjà les phases par leurs frontières de session, mais tronçons et panneaux
#: tombent entre deux frontières et restent agrégés — or c'est exactement là
#: que l'estimation déborde :
#:
#:     phase              modèle   6 nov   7 nov
#:     préfiltrage          12       49      13
#:     calendrier            2        1       1
#:     phase 2 Google       29       31      31
#:     hubs                  0        1       1
#:     tronçons+panneaux   135      267     304   ← 2× le modèle, deux fois
#:
#: Corriger `PAGES_PAR_PHASE` sans savoir lequel des deux déborde reviendrait
#: à ajuster deux nombres sur un seul agrégat. Une frontière de journal en
#: plus coûterait UNE PAGE (elle sonde la session) ; ce compteur n'en coûte
#: aucune, parce qu'il ne demande rien au réseau.
_pages_par_passe: dict[str, int] = {}


def pages_par_passe() -> dict[str, int]:
    """Ce que chaque bloc mesuré a chargé, dans ce process."""
    return dict(_pages_par_passe)


@contextlib.contextmanager
def mesurer(nom: str):
    """Compte les chargements d'un bloc, et CUMULE si on le rouvre.

    Cumuler plutôt qu'écraser : l'enrichissement est appelé plusieurs fois
    dans certains modes, et deux passes qui s'écrasent rendraient la
    deuxième invisible.

    `finally` : un run qui plante au milieu doit quand même dire ce qu'il a
    dépensé — c'est précisément là qu'on veut le savoir.
    """
    debut = chargements()
    try:
        yield
    finally:
        _pages_par_passe[nom] = (
            _pages_par_passe.get(nom, 0) + chargements() - debut)


class RegimeDegrade(RuntimeError):
    """Le régime a basculé : continuer écrirait de mauvaises données.

    DISTINCTE du dépassement de budget, qui AVERTIT sans interrompre. Ce
    module le dit : « un run coupé au milieu laisse un cache à moitié écrit
    et des offres sans prix, ce qui coûte plus cher que de le laisser
    finir ». Cet argument vise le COÛT. Ici la cause est la QUALITÉ, et
    finir produit des prix compagnie étiquetés « agence » — dans un cache
    valable 24 h et dans des CSV qui n'expirent jamais.
    """


#: Combien de temps laisser le compte se reposer après une dégradation.
#:
#: MESURÉ par le propriétaire après le bridage du 2026-10-18 : « environ 3 à
#: 4 heures après, j'avais pu relancer des runs sans problème ». On retient
#: la borne HAUTE : se tromper en attendant trop coûte une heure, se tromper
#: en relançant trop tôt peut rallonger le bridage.
FENETRE_DE_REPOS_H = 4

#: Hors du cache, qui est effacé quand un run se dégrade : la note doit
#: SURVIVRE à cet effacement, c'est tout son objet.
FICHIER_DEGRADATION = "data/degradation.json"


def noter_degradation(raison: str) -> dict:
    """Écrit QUAND le régime s'est dégradé, et à partir de quand reprendre.

    Le run qui s'arrête n'est pas celui qui lira cette note — d'où un
    fichier, et non un compteur de process.
    """
    import json
    import os
    from datetime import datetime, timedelta

    quand = datetime.now()
    note = {
        "quand": quand.isoformat(),
        "reprise_possible": (
            quand + timedelta(hours=FENETRE_DE_REPOS_H)).isoformat(),
        "raison": raison,
    }
    os.makedirs(os.path.dirname(FICHIER_DEGRADATION) or ".", exist_ok=True)
    with open(FICHIER_DEGRADATION, "w", encoding="utf-8") as fh:
        json.dump(note, fh, ensure_ascii=False, indent=2)
    return note


def derniere_degradation() -> dict | None:
    """La dernière dégradation notée, ou `None`.

    Une note ILLISIBLE se lit comme absente : un fichier corrompu doit faire
    perdre l'information, jamais empêcher le prochain run de démarrer.
    """
    import json

    try:
        with open(FICHIER_DEGRADATION, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None


def budget() -> int:
    """Le budget de CE run : le repère, plus le froid qu'on a annoncé."""
    return BUDGET_PAR_RUN + _froid_annonce


def compter_chargement() -> int:
    """Enregistre un chargement de page sur le compte connecté et rend son
    rang (1 pour le premier) : chaque appel reçoit un rang DISTINCT, ce qui
    est la forme testable de l'atomicité.

    Annonce le dépassement UNE fois, à l'instant où il survient — pas à
    chaque chargement suivant, ce qui noierait le journal.
    """
    n = next(_compteur)
    if n == budget() + 1:
        print(
            f"⚠️  Budget de chargements dépassé : plus de {budget()} "
            f"pages chargées sur le compte Google dans ce run (repères : "
            f"~{RUN_CHAUD} à caches chauds, ~{RUN_STABLE} en régime stable). "
            f"Le run continue, mais un run à 636 suivi de "
            f"trois autres a déjà fait brider le compte pendant 3 h : ne "
            f"relance pas tout de suite, et réduis la fenêtre ou les "
            f"aéroports."
        )
    return n


def chargements() -> int:
    # Lire SANS incrémenter. `copy.copy` d'un `itertools.count` est retiré
    # depuis Python 3.14 (TypeError), reste son `repr`, documenté : « count(N) »
    # avec N la prochaine valeur. `test_charge` épingle ce format.
    return int(repr(_compteur).removeprefix("count(").removesuffix(")")) - 1


def depassement() -> bool:
    return chargements() > budget()


def estimer(phases, *, prefiltre: int = 0, hubs_froids: bool = False) -> int:
    """Pages que le run va charger, d'après les phases qu'il exécute et l'état
    de ses caches. Pure : ne touche ni réseau ni état."""
    return (sum(PAGES_PAR_PHASE[p] for p in phases) + prefiltre
            + (SONDES_HUBS if hubs_froids else 0))


def annoncer(phases, *, prefiltre: int = 0, hubs_froids: bool = False,
             incomplet: bool = False) -> int:
    """Dit AVANT la dépense ce que le run va coûter au compte, et relève le
    budget du froid annoncé.

    `prefiltre` : pages de préfiltrage (0 si le cache de routes est chaud).
    `incomplet` : le mode a des recherches dont le nombre n'est pas connu
    d'avance (legacy : une par combinaison) ; l'estimation est un plancher.
    """
    global _froid_annonce
    total = estimer(phases, prefiltre=prefiltre, hubs_froids=hubs_froids)
    _froid_annonce = prefiltre + (SONDES_HUBS if hubs_froids else 0)
    if not total:
        return 0
    froids = []
    if prefiltre:
        froids.append(f"préfiltre froid : {prefiltre}")
    if hubs_froids:
        froids.append(f"hubs froids : ~{SONDES_HUBS}")
    detail = f" ({', '.join(froids)})" if froids else ""
    plancher = "au moins " if incomplet else ""
    note = (" Recherches Google de ce mode non comptées (une par "
            "combinaison)." if incomplet else "")
    conseil = (" Un démarrage à froid arrive après l'expiration d'un cache "
               "(7 j le préfiltre, 30 j les hubs) : ne pas en enchaîner un "
               "second avant que le compte se repose."
               if froids else "")
    print(f"📏 Ce run va charger {plancher}~{total} pages sur le compte "
          f"Google{detail} ; repères : ~{RUN_CHAUD} à caches chauds, "
          f"~{RUN_STABLE} en régime stable, budget {budget()}.{note}{conseil}")
    return total
