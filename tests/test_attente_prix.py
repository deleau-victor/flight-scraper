"""L'attente de stabilité des prix — sans réseau, sans fixture HTML.

La page de résultats est authentifiée : son HTML porte le nom et l'adresse du
propriétaire, il n'entre donc pas au dépôt. Les tests s'appuient sur une
DOUBLURE qui restitue la chronologie mesurée (MAD→LIM A/R, session vivante) :
560 € au marqueur `.eQ35Ce` (t+1,24 s), 548 € dès t+4,0 s, puis stable 25,7 s.
Un relevé = une pause de 0,5 s, donc le palier de 560 € dure six relevés.
"""

import asyncio
from contextlib import asynccontextmanager

import pytest

import fast_flights_patch as P
from fast_flights_patch import (
    FENETRE_STABLE_S, INTERVALLE_PRIX_S, PLAFOND_PRIX_S, attendre_prix_stables,
)
from scrapers import transport_connecte

#: Relevés nécessaires pour VOIR une fenêtre stable : le premier, plus un par
#: pause de la fenêtre.
RELEVES_FENETRE = int(FENETRE_STABLE_S / INTERVALLE_PRIX_S) + 1
RELEVES_PLAFOND = int(PLAFOND_PRIX_S / INTERVALLE_PRIX_S) + 1

#: Le palier mesuré : 560 € pendant 2,76 s avant la baisse, soit six relevés.
MESURE = [560] * 6 + [548]

#: CDG->LIM mesuré : quatre paliers, dont 701 EUR pendant 4,5 s (neuf relevés).
CDG = [733] * 4 + [711] * 9 + [701] * 10 + [698]


async def _sans_attente(_s):
    return None


class _Prix:
    def __init__(self, page):
        self.page = page

    async def all_text_contents(self):
        return self.page.lire()


class _PageFactice:
    """Un relevé par appel ; la chronologie se prolonge par sa dernière valeur
    (`suite=None`) ou par une pente (`suite=-1` : descend à l'infini)."""

    def __init__(self, minimums, suite=None, autres=("€900", "€1,234")):
        self.minimums = list(minimums)
        self.suite = suite
        self.autres = list(autres)
        self.lectures = 0
        self.selecteurs = []

    def locator(self, sel):
        self.selecteurs.append(sel)
        return _Prix(self)

    def minimum_courant(self):
        i = max(self.lectures - 1, 0)
        if i < len(self.minimums):
            return self.minimums[i]
        if self.suite is None:
            return self.minimums[-1]
        return self.minimums[-1] + self.suite * (i - len(self.minimums) + 1)

    def lire(self):
        self.lectures += 1
        m = self.minimum_courant()
        return [f"€{m}", *self.autres, "sans prix"]


# ---------------------------------------------------------------- la pièce --

def test_une_page_deja_stable_paie_la_fenetre_et_pas_un_relevé_de_plus():
    page = _PageFactice([571])
    assert asyncio.run(attendre_prix_stables(page, pause=_sans_attente)) is True
    assert page.lectures == RELEVES_FENETRE


def test_la_page_qui_baisse_une_fois_est_lue_apres_la_baisse():
    """Le cas mesuré : 560 € au marqueur, 548 € au relevé suivant le palier."""
    page = _PageFactice(MESURE)
    assert asyncio.run(attendre_prix_stables(page, pause=_sans_attente)) is True
    assert page.minimum_courant() == 548, "rendue sur le palier, pas sur 548"
    assert page.lectures == len(MESURE) - 1 + RELEVES_FENETRE


def test_la_fenetre_depasse_le_plus_long_palier_mesure():
    """Un calibrage, pas un comportement : la fenêtre doit enjamber le plus
    long palier observé (701 EUR pendant 4,5 s sur CDG->LIM) ; le comportement
    est prouvé par `test_un_palier_de_quatre_secondes_et_demie_ne_conclut_pas`."""
    assert FENETRE_STABLE_S > 4.5


def test_un_palier_de_quatre_secondes_et_demie_ne_conclut_pas():
    """CDG->LIM : la fenêtre de 4 s s'arrêtait sur 701 au lieu de 698."""
    page = _PageFactice(CDG)
    assert asyncio.run(attendre_prix_stables(
        page, plafond_s=30.0, pause=_sans_attente)) is True
    assert page.minimum_courant() == 698


def test_cdg_lim_aboutit_normalement_par_true_et_sans_avertissement(capsys):
    """Le pire itinéraire mesuré (dernière baisse à +11,6 s) conclut avant le
    plafond PAR DÉFAUT : l'avertissement ne doit pas crier sur une lecture
    correcte."""
    page = _PageFactice(CDG)
    assert asyncio.run(attendre_prix_stables(page, pause=_sans_attente)) is True
    assert page.minimum_courant() == 698
    assert capsys.readouterr().out == ""
    assert P.attentes_abandonnees() == 0


def test_le_nombre_de_prix_diminue_et_le_minimum_remonte():
    """La page REMPLACE son contenu (14 vols -> 10) : le moins cher a disparu,
    le minimum passe de 560 à 571 ; la fenêtre repart et l'on rend 571."""
    class Remplacee(_PageFactice):
        def lire(self):
            self.lectures += 1
            if self.lectures <= 4:
                return ["€560"] + ["€999"] * 13
            return ["€571"] + ["€999"] * 9

    page = Remplacee([0])
    assert asyncio.run(attendre_prix_stables(page, pause=_sans_attente)) is True
    assert page.lectures == 4 + RELEVES_FENETRE


def test_un_minimum_qui_monte_remet_la_fenetre_a_zero():
    """560 -> 548 -> 570 : un `<` au lieu de `!=` ignorerait la remontée et
    conclurait trop tôt, sur un prix qui n'est plus celui de la page."""
    page = _PageFactice([560] * 3 + [548] * 3 + [570])
    assert asyncio.run(attendre_prix_stables(page, pause=_sans_attente)) is True
    assert page.minimum_courant() == 570
    assert page.lectures == 6 + RELEVES_FENETRE


def test_une_baisse_en_cours_de_fenetre_remet_la_fenetre_a_zero():
    page = _PageFactice([571] * 5 + [560])
    asyncio.run(attendre_prix_stables(page, pause=_sans_attente))
    assert page.lectures == 5 + RELEVES_FENETRE


def test_une_page_qui_ne_se_stabilise_jamais_atteint_le_plafond_et_le_dit(
        capsys):
    page = _PageFactice([676], suite=-1)
    assert asyncio.run(attendre_prix_stables(page, pause=_sans_attente)) is False
    assert page.lectures == RELEVES_PLAFOND
    assert "⚠️  PRIX NON STABILISÉS" in capsys.readouterr().out
    assert P.attentes_abandonnees() == 1


def test_les_abandons_se_cumulent_sur_le_run():
    for _ in range(2):
        asyncio.run(attendre_prix_stables(
            _PageFactice([676], suite=-1), pause=_sans_attente))
    assert P.attentes_abandonnees() == 2


def test_la_pause_injectee_est_celle_qui_dort():
    vus = []

    async def dort(s):
        vus.append(s)

    asyncio.run(attendre_prix_stables(_PageFactice([571]), pause=dort))
    assert vus == [INTERVALLE_PRIX_S] * (RELEVES_FENETRE - 1)


def test_le_plafond_est_celui_qu_on_passe():
    page = _PageFactice([676], suite=-1)
    assert asyncio.run(attendre_prix_stables(
        page, plafond_s=1.0, pause=_sans_attente)) is False
    assert page.lectures == int(1.0 / INTERVALLE_PRIX_S) + 1


def test_l_abandon_nomme_un_remede_et_aucun_nombre_nu(capsys):
    asyncio.run(attendre_prix_stables(
        _PageFactice([676], suite=-1), pause=_sans_attente))
    lignes = capsys.readouterr().out.splitlines()
    assert any(P._remede() in l for l in lignes), "un remede, pas un constat"
    (constat,) = [l for l in lignes if "PRIX NON STABILISÉS" in l]
    assert not any(c.isdigit() for c in constat)


def test_une_page_stable_ne_dit_rien(capsys):
    asyncio.run(attendre_prix_stables(_PageFactice([571]), pause=_sans_attente))
    assert capsys.readouterr().out == ""
    assert P.attentes_abandonnees() == 0


def test_le_minimum_se_lit_dans_les_prix_et_ignore_le_reste():
    page = _PageFactice([548], autres=["548 €", "1.234 €", "€1,234", "gratuit"])
    assert asyncio.run(P._prix_minimum(page)) == 548
    assert page.selecteurs == [".YMlIz.FpEdX"]


def test_les_milliers_ne_se_lisent_pas_comme_des_centaines():
    class Seul:
        def locator(self, _):
            return self

        async def all_text_contents(self):
            return ["€1,234", "1\u202f234 €"]

    assert asyncio.run(P._prix_minimum(Seul())) == 1234


class _SansPrix:
    """Le sélecteur a dérivé : la page est là, aucun prix n'est lisible."""

    lectures = 0

    def locator(self, _):
        return self

    async def all_text_contents(self):
        self.lectures += 1
        return ["", "n/a"]


def test_sans_aucun_prix_la_page_n_est_pas_un_minimum_fantome():
    assert asyncio.run(P._prix_minimum(_SansPrix())) is None


def test_aucun_prix_lisible_est_un_abandon_et_nomme_le_selecteur(capsys):
    """`None == None` pendant la fenêtre ne doit JAMAIS se déclarer stable :
    c'est la classe obfusquée qui a dérivé, et la fonction ne serait plus
    qu'un sleep satisfait."""
    page = _SansPrix()
    assert asyncio.run(attendre_prix_stables(page, pause=_sans_attente)) is False
    out = capsys.readouterr().out
    assert P.attentes_abandonnees() == 1
    assert P.SELECTEUR_PRIX in out and "AUCUN PRIX LU" in out
    (constat,) = [l for l in out.splitlines() if "AUCUN PRIX LU" in l]
    assert not any(c.isdigit() for c in constat)
    assert page.lectures == RELEVES_FENETRE


def test_des_prix_qui_arrivent_apres_un_debut_vide_sont_une_stabilite():
    class Tardive(_PageFactice):
        def lire(self):
            self.lectures += 1
            return [] if self.lectures <= 3 else ["€571"]

    page = Tardive([0])
    assert asyncio.run(attendre_prix_stables(page, pause=_sans_attente)) is True
    assert page.lectures == 3 + RELEVES_FENETRE


def test_la_pause_par_defaut_est_un_vrai_sommeil_de_l_intervalle(monkeypatch):
    vus = []

    async def dort(s):
        vus.append(s)

    monkeypatch.setattr(P, "_pause_prix", None)
    monkeypatch.setattr(P.asyncio, "sleep", dort)
    asyncio.run(attendre_prix_stables(_PageFactice([571])))
    assert vus == [INTERVALLE_PRIX_S] * (RELEVES_FENETRE - 1)


# --------------------------------------------------------------- le montage --

class _Marqueur:
    def __init__(self, page):
        self.page = page
        self.first = self

    async def count(self):
        return 0

    async def wait_for(self, timeout=None):
        self.page.evenements.append("marqueur")


class _PageDeRecherche(_PageFactice):
    """La page de `fetch_with_playwright_patched` : le marqueur d'abord, puis
    des prix qui évoluent, puis `content()` qui reflète l'état COURANT."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.evenements = []

    def lire(self):
        # Chaque relevé de prix entre dans la MÊME liste que le marqueur et
        # `content()` : l'ordre complet est observable.
        self.evenements.append("releve")
        return super().lire()

    async def goto(self, url, timeout=None):
        pass

    def locator(self, sel):
        if sel == ".eQ35Ce":
            return _Marqueur(self)
        return super().locator(sel)

    async def content(self):
        self.evenements.append("content")
        return f"<html>minimum {self.minimum_courant()}</html>"


def _fetch_sur(monkeypatch, page):
    # Aucune graine posée ici : celle de `conftest` est utilisable, et SŒUR du
    # profil vivant. La poser sur `tmp_path` lui-même ferait semer un parent
    # dans son propre enfant depuis que la recherche ouvre le vivant —
    # `copytree` termine, mais fabrique un `vivant/vivant` dont le contenu
    # dépend de l'ordre de `scandir`.
    #
    # Le vivant, lui, est semé ici : la recherche est un worker, et un worker ne
    # sème jamais — sa résolution lève si le vivant manque. En production la
    # sonde de frontière l'a semé avant toute phase.
    transport_connecte.profil_de_travail()

    class Ctx:
        async def add_cookies(self, _c):
            pass

        async def new_page(self):
            return page

    @asynccontextmanager
    async def faux(_profil):
        yield Ctx()

    monkeypatch.setattr(P, "contexte_connecte", faux)
    return asyncio.run(P.fl_pw.fetch_with_playwright("https://x/search?tfs=A"))


def test_la_recherche_reelle_rend_la_page_apres_la_baisse(monkeypatch):
    """L'attente est APPELÉE depuis le chemin de récupération réel, après le
    marqueur et avant `content()` : le html rendu porte 548 €, pas 560 €."""
    page = _PageDeRecherche(MESURE)
    html = _fetch_sur(monkeypatch, page)
    assert html == "<html>minimum 548</html>"
    assert page.evenements == (
        ["marqueur"] + ["releve"] * page.lectures + ["content"])
    assert page.lectures > len(MESURE)


def test_la_recherche_reelle_rend_la_main_et_le_dit_au_plafond(
        monkeypatch, capsys):
    page = _PageDeRecherche([676], suite=-1)
    html = _fetch_sur(monkeypatch, page)
    assert html.startswith("<html>minimum ")
    assert page.lectures == RELEVES_PLAFOND
    assert "PRIX NON STABILISÉS" in capsys.readouterr().out
    assert P.attentes_abandonnees() == 1


def test_la_recherche_ne_lit_aucun_prix_avant_le_marqueur(monkeypatch):
    page = _PageDeRecherche([571])
    _fetch_sur(monkeypatch, page)
    assert page.evenements[0] == "marqueur"
    assert page.evenements[-1] == "content"
    assert page.evenements.count("marqueur") == 1


def test_la_recherche_reelle_rend_la_main_et_dit_l_absence_de_prix(
        monkeypatch, capsys):
    page = _PageDeRecherche([0])
    page.lire = lambda: (page.evenements.append("releve"), [""])[1]
    _fetch_sur(monkeypatch, page)
    assert "AUCUN PRIX LU" in capsys.readouterr().out
    assert P.attentes_abandonnees() == 1


def test_les_seuils_sont_ceux_des_quatre_mesures():
    """6 s > le plus long palier observé (4,5 s) ; 18 s de plafond (fenêtre + 11,6 s de CDG->LIM). Les
    changer demande de relire le commentaire des mesures."""
    assert (FENETRE_STABLE_S, PLAFOND_PRIX_S) == (6.0, 18.0)
    assert P.__dict__["attendre_prix_stables"].__kwdefaults__["plafond_s"] == 18.0
