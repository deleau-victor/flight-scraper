"""Le retour d'un aller-retour long-courrier, résolu et borné."""

from datetime import date

from scrapers.long_haul import resolve_long_haul_async
from self_transfer_query import LegQuery

REQUETE = LegQuery(date(2027, 4, 28), date(2027, 5, 21), "MAD", "LIM")


class VolAller:
    """Imite un `Flight` fast-flights."""
    def __init__(self, prix, nom="Plus Ultra"):
        self.price = prix
        self.name = nom
        self.departure = "11:00 AM on Wed, Apr 28"
        self.arrival = "5:35 PM on Wed, Apr 28"
        self.duration = "12 hr 35 min"
        self.segments = ()


class Ligne:
    """Une ligne de retour, avec ses horaires COMPLETS et DATÉS."""
    def __init__(self, depart, arrivee, nom="Plus Ultra"):
        self.depart_date_heure = depart
        self.arrivee_date_heure = arrivee
        self.segments = ()
        self.name = nom


async def _async(valeur):
    return valeur


async def test_seules_k_options_sont_completees():
    """Le budget réseau est la contrainte dure : huit options complétées
    coûteraient 360 requêtes de plus sur un run."""
    options = [VolAller("€600"), VolAller("€650"), VolAller("€700")]
    appels = []

    async def resoudre(query, aller):
        appels.append(aller.price)
        return Ligne("1:40 PM on Fri, May 21", "9:20 PM on Fri, May 21")

    completees, _ = await resolve_long_haul_async(
        REQUETE, options, k=2, resoudre=resoudre)

    assert len(completees) == 2
    assert appels == ["€600", "€650"]      # les DEUX moins chères


async def test_le_prix_total_vient_de_l_aller_retour_et_non_du_troncon():
    """Une recherche A/R étiquette chaque itinéraire aller du prix TOTAL.
    Le compter une seule fois est tout l'objet du sous-projet : l'ajouter
    au retour doublerait le long-courrier."""
    completees, _ = await resolve_long_haul_async(
        REQUETE, [VolAller("€600")], k=2,
        resoudre=lambda q, a: _async(Ligne("1:40 PM on Fri, May 21", "9:20 PM on Fri, May 21")))

    assert completees[0].prix_total == 600.0
    assert completees[0].retour.price == "€0"


async def test_les_horaires_dates_traversent_tels_quels():
    """Ils arrivent DÉJÀ datés de `parse_itinerary_rows` : les recomposer
    à partir d'une date unique produisait une arrivée antérieure au départ
    sur tout long-courrier vers l'est, donc une correspondance à l'envers."""
    completees, _ = await resolve_long_haul_async(
        REQUETE, [VolAller("€600")], k=2,
        resoudre=lambda q, a: _async(
            Ligne("1:40 PM on Fri, May 21", "9:20 PM on Fri, May 21")))

    assert completees[0].retour.departure == "1:40 PM on Fri, May 21"
    assert completees[0].retour.arrival == "9:20 PM on Fri, May 21"
    from utils import parse_time_str
    assert parse_time_str(completees[0].retour.arrival) is not None


async def test_un_retour_qui_atterrit_le_lendemain_est_accepte():
    """Le cas NORMAL d'un long-courrier vers l'est, pas le cas limite.

    Capture réelle du dépôt (`booking_return_options.html`) : LIM→MAD part
    le 21 mai et arrive le 22. Une arrivée recomposée depuis la date de
    départ aurait placé l'atterrissage AVANT le décollage.
    """
    completees, _ = await resolve_long_haul_async(
        REQUETE, [VolAller("€600")], k=2,
        resoudre=lambda q, a: _async(
            Ligne("6:10 PM on Fri, May 21", "1:05 PM on Sat, May 22")))

    assert len(completees) == 1
    assert completees[0].retour.arrival == "1:05 PM on Sat, May 22"


async def test_un_retour_dont_l_arrivee_precede_le_depart_est_rejete():
    """L'invariant qui n'existait pas, et qui aurait signalé le défaut.

    Un `RetourResolu` incohérent ne doit pas atteindre la construction
    d'offre : là-bas, `calculate_layover_minutes` rend `None` sur un delta
    négatif, ce qui ressemble à « horaires illisibles » et masque la vraie
    cause. Rejeter ici nomme le problème au bon endroit.
    """
    completees, avertissements = await resolve_long_haul_async(
        REQUETE, [VolAller("€600")], k=2,
        resoudre=lambda q, a: _async(
            Ligne("9:20 PM on Fri, May 21", "1:40 PM on Fri, May 21")))

    assert completees == []
    assert any("incohérent" in w for w in avertissements)


async def test_une_resolution_qui_echoue_retire_son_option_et_pas_les_autres():
    """Leçon du run du 2026-10-17 : une étape facultative qui échoue ne doit
    jamais emporter ce qui a réussi."""
    async def resoudre(query, aller):
        if aller.price == "€600":
            raise RuntimeError("timeout")
        return Ligne("1:40 PM on Fri, May 21", "9:20 PM on Fri, May 21")

    completees, avertissements = await resolve_long_haul_async(
        REQUETE, [VolAller("€600"), VolAller("€650")], k=2,
        resoudre=resoudre)

    assert len(completees) == 1
    assert completees[0].prix_total == 650.0
    assert any(w.startswith("retour:irresolu") for w in avertissements)


async def test_aucune_option_resolue_est_signale_distinctement():
    """« Pas de vol » et « pas lu » appellent des actions différentes : une
    seule étiquette les confondrait."""
    async def resoudre(query, aller):
        raise RuntimeError("timeout")

    completees, avertissements = await resolve_long_haul_async(
        REQUETE, [VolAller("€600"), VolAller("€650")], k=2,
        resoudre=resoudre)

    assert completees == []
    assert any(w.startswith("retour:aucun") for w in avertissements)


async def test_une_liste_d_options_vide_ne_leve_pas():
    """Une recherche A/R sans itinéraire."""
    completees, avertissements = await resolve_long_haul_async(
        REQUETE, [], k=2,
        resoudre=lambda q, a: _async(Ligne("1:40 PM on Fri, May 21", "9:20 PM on Fri, May 21")))

    assert completees == []
    assert any(w.startswith("retour:aucun") for w in avertissements)


async def test_une_ligne_sans_horaire_est_ecartee():
    """Sans horaire, la correspondance au hub n'est pas calculable, donc
    l'option est inutile."""
    completees, avertissements = await resolve_long_haul_async(
        REQUETE, [VolAller("€600")], k=2,
        resoudre=lambda q, a: _async(Ligne(None, None)))

    assert completees == []
    assert any("retour:" in w for w in avertissements)
