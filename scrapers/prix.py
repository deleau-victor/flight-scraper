"""La SORTE d'un prix : d'agence ou de compagnie.

Google Flights affiche des prix d'AGENCE (OTA) quand la session Google est
vivante et que le jeton `tfu` est posé, et des prix COMPAGNIE sinon. L'écart
mesuré va de 3 % à 37 %. Sans marqueur, deux prix de sortes différentes se
comparent comme s'ils étaient de même sorte — et le cache en contient déjà
deux, sans rien pour les distinguer. Chaque prix écrit doit donc dire d'où il
vient ; ce module en tient le vocabulaire.
"""

from typing import Literal

#: Prix d'agence : session vivante ET jeton OTA.
OTA = "ota"
#: Prix de la compagnie : session morte, ou jeton absent.
COMPAGNIE = "compagnie"

OrigineePrix = Literal["ota", "compagnie"]

ORIGINES = frozenset({OTA, COMPAGNIE})

#: Clé sous laquelle l'origine est écrite dans une entrée de cache. Préfixée
#: d'un souligné comme `cache.CLE_VERSION`, pour ne jamais heurter un champ de
#: données.
CLE_ORIGINE = "_o"

# La sorte du prix que le run EN COURS obtient. Par défaut COMPAGNIE : tant
# que personne n'a prouvé la session vivante, affirmer « ota » serait
# affirmer ce qu'on ignore. Qui détecte le régime (cf. détection de la mort de
# session) le déclare ici ; les écrivains de cache et la construction d'offre
# lisent ici, et nulle part ailleurs.
_origine_courante: str = COMPAGNIE


def origine_courante() -> str:
    return _origine_courante


def declarer_origine(origine: str) -> None:
    global _origine_courante
    verifier_origine(origine)
    _origine_courante = origine


def verifier_origine(origine) -> str:
    """Rend `origine` si c'est une sorte connue, sinon lève.

    Écrire une origine inconnue produirait une entrée que plus aucun lecteur
    n'accepte : autant échouer à l'écriture, où la faute est visible.
    """
    if origine not in ORIGINES:
        raise ValueError(
            f"origine de prix inconnue : {origine!r} "
            f"(attendu : {sorted(ORIGINES)})")
    return origine


def origine_commune(origines) -> str:
    """Origine d'un prix COMPOSÉ de plusieurs : `ota` seulement si TOUTES le
    sont. Une somme dont un terme est au prix compagnie n'est pas un prix
    d'agence ; la sorte la plus faible l'emporte. Une origine absente ("")
    compte comme faible : on ne l'a pas prouvée."""
    origines = list(origines)
    return OTA if origines and all(o == OTA for o in origines) else COMPAGNIE


def repartition_origines(offres) -> tuple[int, int, int]:
    """`(agence, compagnie, inconnue)` : l'origine de chaque offre, comptée.

    `inconnue` est l'origine absente (`""`) : une ligne écrite avant que le
    marqueur existe, ou rechargée d'un CSV qui n'en portait pas. Elle n'est
    pas prouvée « agence », et ne compte donc jamais comme telle.
    """
    agence = compagnie = inconnue = 0
    for o in offres:
        origine = getattr(o, "origine_prix", "")
        if origine == OTA:
            agence += 1
        elif origine == COMPAGNIE:
            compagnie += 1
        else:
            inconnue += 1
    return agence, compagnie, inconnue
