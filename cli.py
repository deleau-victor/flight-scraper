"""L'adaptateur de ligne de commande vers `SearchRequest`.

Deux chemins d'entrée — un fichier de contrat et des drapeaux de surcharge —
mais UN seul chemin de validation : la fusion se fait sur des dictionnaires,
et `SearchRequest.from_dict` valide une fois.

Les tronçons ne sont pas exprimables en drapeaux : une structure imbriquée de
longueur variable n'a pas de syntaxe de ligne de commande lisible, et toutes
celles qu'on inventerait seraient pires que le JSON. `--search` est donc
obligatoire, et les drapeaux ne servent qu'à varier une recherche existante
sans éditer son fichier.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date

import config
from search_request import SearchRequest, SearchRequestError

#: Convention d'`argparse` pour une erreur d'usage.
EXIT_INVALID = 2
#: Requête bien formée que le moteur ne sait pas encore servir. DISTINCT de
#: `EXIT_INVALID`, et la distinction est pour le worker : une requête invalide
#: doit repartir vers l'utilisateur, une requête non servie redeviendra
#: servable après une livraison, sans qu'il ait rien à corriger.
EXIT_UNSUPPORTED = 3
#: Run réseau refusé faute de profil Firefox connecté utilisable. Distinct
#: des deux autres : la requête est bonne, c'est l'environnement qui manque.
EXIT_PROFIL = 4

_fenetre_passee_annoncee = False
_volume_annonce = False


class UnsupportedSearch(Exception):
    """Une requête valide que le moteur ne sait pas encore servir."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(
            f"{reason} — le contrat l'exprime, le moteur ne le sert pas "
            f"encore. Rien à corriger de votre côté.")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="main.py",
        description="Recherche de vols. Les critères viennent d'un contrat "
                    "JSON ; les drapeaux surchargent ses champs globaux.")
    p.add_argument("--search", required=True, metavar="FICHIER",
                   help="contrat search/v1 (voir data/exemples/)")
    p.add_argument("--departure-from", metavar="YYYY-MM-DD")
    p.add_argument("--departure-to", metavar="YYYY-MM-DD")
    p.add_argument("--max-duration-hours", type=int)
    p.add_argument("--min-price", type=int)
    p.add_argument("--max-price", type=int)
    p.add_argument("--baggage", choices=("cabin", "checked"))
    return p


#: Drapeau → clé du contrat. Les tronçons n'y figurent pas, par conception.
_SURCHARGES = {
    "departure_from": "departure_from",
    "departure_to": "departure_to",
    "max_duration_hours": "max_duration_hours",
    "min_price": "min_price",
    "max_price": "max_price",
    "baggage": "baggage",
}


def build_request(argv: list[str]) -> SearchRequest:
    """Le contrat fusionné et validé, ou une exception.

    `--search` manquant sort par `SystemExit(2)`, via `argparse` : c'est une
    erreur d'usage et non une requête invalide, et le code est le même.
    """
    args = parser().parse_args(argv)

    # UN seul chargeur, celui de `SearchRequest` : cette fonction avait sa
    # propre copie, et c'est elle qui avait perdu le garde sur un contrat qui
    # n'est pas un objet JSON.
    brut = SearchRequest.load_contract(args.search)

    for attribut, cle in _SURCHARGES.items():
        valeur = getattr(args, attribut)
        if valeur is not None:
            brut[cle] = valeur

    request = SearchRequest.from_dict(brut)

    raison = request.unsupported_reason()
    if raison is not None:
        raise UnsupportedSearch(raison)

    _warn_window_past(request)
    _warn_volume(request)
    return request


def _warn_window_past(request: SearchRequest) -> None:
    """Annonce une fenêtre entièrement derrière nous.

    Google ne rend rien pour des dates passées : le run tournerait des heures
    pour zéro offre, sans que rien ne dise pourquoi. Un avertissement et non
    un refus — rejouer une recherche passée pour comparer est légitime.
    """
    global _fenetre_passee_annoncee
    if _fenetre_passee_annoncee or not request.window_is_past(date.today()):
        return
    _fenetre_passee_annoncee = True
    print(f"⚠️  search:window:past — la fenêtre de départ s'arrête le "
          f"{request.departure_to.isoformat()}, déjà passée. Google ne rend "
          f"rien pour des dates passées : attends-toi à zéro offre "
          f"(avertissement unique par process).")


def _warn_volume(request: SearchRequest) -> None:
    """Annonce un volume de candidats qui coûtera des heures.

    Lu PAR ATTRIBUT (`config.MAX_CANDIDATES_WARN`) et non figé par
    `from config import …` : un `from` au sommet du module figerait le nom à
    l'import et rendrait tout `monkeypatch.setattr` inopérant — même
    distinction que pour les constantes du panneau de réservation.
    """
    global _volume_annonce
    n = len(request.candidates())
    if _volume_annonce or n <= config.MAX_CANDIDATES_WARN:
        return
    _volume_annonce = True
    print(f"ℹ️  search:candidates:large — {n} combinaisons à explorer, "
          f"au-delà du seuil de {config.MAX_CANDIDATES_WARN}. Le run durera "
          f"d'autant plus longtemps ; resserre la fenêtre, les séjours ou "
          f"les aéroports pour aller plus vite (information unique par "
          f"process).")


def main(argv: list[str]) -> int:
    """Construit la requête et rend un code de sortie. Ne lance rien."""
    try:
        build_request(argv)
    except SearchRequestError as e:
        print(str(e), file=sys.stderr)
        return EXIT_INVALID
    except UnsupportedSearch as e:
        print(str(e), file=sys.stderr)
        return EXIT_UNSUPPORTED
    return 0
