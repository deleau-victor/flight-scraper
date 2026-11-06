import re
"""Rendu du rapport final — aucun réseau, aucune mutation du modèle.

`reporting.py` n'avait aucun test avant cette revue (T11-b). C1 et I1 l'ont
forcé à changer une table de 19 colonnes : ce fichier cible précisément les
deux points où une régression serait invisible à l'œil — le bandeau qui
choisit le « meilleur prix total », et l'alignement en-tête ↔ valeur des
colonnes de prix, le genre d'endroit où une permutation se glisse en
silence.
"""
from models import FlightOffer
from reporting import (
    _render_arrival_stats,
    _render_dashboard,
    _render_departure_stats,
    _render_route_stats,
    _render_self_transfer_blocks,
    _render_top_price,
    _render_top_score,
)


def offer(**overrides):
    base = dict(
        source="google_flights",
        depart_date="2027-04-28", depart_jour="Wed",
        retour_date="2027-05-21", retour_jour="Fri", nuits=23,
        from_airport="MAD", to_airport="LIM",
        prix_billet=676.0, prix_str="€676",
        compagnies="Plus Ultra", escale="Nonstop",
        duree_min=730, duree_fmt="12h10", nb_escales=0,
        score=676.0,
    )
    base.update(overrides)
    return FlightOffer(**base)


# ─── C1 : le bandeau doit choisir l'offre au meilleur RÉSERVABLE ───

def test_dashboard_banner_picks_the_offer_with_the_best_bookable_total():
    """Reproduit la paire Plus Ultra / LEVEL de la revue de branche : prix
    affichés 676 €/650 €, prix réservables 571 €/650 € (remise nulle mesurée
    pour LEVEL, pas une invention). Le bandeau « Meilleur prix total » doit
    annoncer Plus Ultra à 571 €, pas LEVEL à 650 € — c'est l'inversion exacte
    que cette branche existe pour corriger (C1).

    Depuis la suppression du coût d'acheminement, reporting.py DÉRIVE
    lui-même l'assiette (`_prix_retenu` : le réservable quand un panneau a
    été lu, l'affiché sinon). Le test ne dépend donc plus d'un recalcul
    amont, ce qui le rend plus solide qu'avant.
    """
    plus_ultra = offer(
        compagnies="Plus Ultra", from_airport="MAD", to_airport="LIM",
        prix_billet=676.0, prix_reservable=571.0,
        score=571.0, nuits=23,
    )
    level = offer(
        compagnies="LEVEL", from_airport="BCN", to_airport="LIM",
        prix_billet=650.0, prix_reservable=650.0,
        score=650.0, nuits=20,
    )

    panel = _render_dashboard([plus_ultra, level])
    text = panel.renderable.plain

    i = text.index("Meilleur prix retenu : ")
    line = text[i:i + 60]
    assert "€571" in line
    assert "MAD → LIM" in line
    assert "€650" not in line


# ─── T11-b : alignement en-tête ↔ valeur des colonnes de prix ───

def test_top_score_table_price_columns_align_header_to_value():
    """Colonnes « Total », « Billet », « Réserv. », « Vendeur », « Bag. » du
    TOP (19 colonnes) : vérifie à la fois le `header` ET le `_cells` de
    chaque index. C'est exactement le genre d'endroit où une permutation
    entre `add_column` et `add_row` se glisse sans qu'aucun test ne la voie.

    Les 3 lignes couvrent aussi les 3 branches du badge bagage (I1) :
    inclus (🧳), facturé (+35€), inconnu (?) — piloté sur `baggage_penalty`,
    pas sur une sous-chaîne de `baggage_detail`.
    """
    flights = [
        offer(
            compagnies="Plus Ultra", prix_billet=676.0, prix_str="€676",
            prix_reservable=571.0, score=600.0,
            vendeur="lastminute.com",
            baggage_detail="MAD→LIM:cabine=1,soute=1", baggage_penalty=0.0,
        ),
        offer(
            compagnies="Iberia", prix_billet=800.0, prix_str="€800",
            prix_reservable=800.0, score=835.0,
            vendeur="Iberia",
            baggage_detail="MAD→LIM:cabine=1,soute=0", baggage_penalty=35.0,
        ),
        offer(
            compagnies="KLM", prix_billet=900.0, prix_str="€900",
            prix_reservable=0.0, score=900.0,
            vendeur="",
            baggage_detail="", baggage_penalty=0.0,
        ),
    ]

    table = _render_top_score(flights)
    headers = [c.header for c in table.columns]
    assert headers[2:7] == ["Retenu", "Billet", "Réserv.", "Vendeur", "Bag."]

    assert [cell.plain for cell in table.columns[2]._cells] == [
        "€571", "€800", "€900",
    ]
    assert table.columns[3]._cells == ["€676", "€800", "€900"]
    assert table.columns[4]._cells == ["571", "800", "—"]
    assert table.columns[5]._cells == ["lastminute.com", "Iberia", "—"]
    assert table.columns[6]._cells == ["🧳", "+35€", "?"]


# ─── I3 : le badge bagage ne doit pas confondre une date et « soute=-1 » ───

def test_baggage_badge_ignores_a_date_that_happens_to_contain_dash_one():
    """`"2027-10-28"` contient `"-1"` (dans `"-10"`), mais ni `"cabine=-1"`
    ni `"soute=-1"`. Avant I3, le test `"-1" in f.baggage_detail` l'aurait
    lu comme une franchise inconnue (« ? ») alors que cabine et soute sont
    connues et incluses (`baggage_penalty == 0`, donc 🧳 attendu).

    `baggage_detail` ne porte pas de date aujourd'hui (seulement un préfixe
    de route IATA) — ce test anticipe le jour où ce serait le cas (cf. I3),
    comme l'a fait la revue de branche qui l'a signalé.
    """
    flights = [
        offer(
            baggage_detail="2027-10-28:cabine=1,soute=1", baggage_penalty=0.0,
        ),
    ]
    table = _render_top_score(flights)
    assert table.columns[6]._cells == ["🧳"]


def test_baggage_badge_still_flags_an_actual_unknown_franchise():
    """Non-régression : `BAGGAGE_UNKNOWN` (`-1`) doit toujours produire « ? »
    quand il est bien `cabine=-1` ou `soute=-1`."""
    flights = [
        offer(baggage_detail="MAD→LIM:cabine=-1,soute=-1", baggage_penalty=0.0),
    ]
    table = _render_top_score(flights)
    assert table.columns[6]._cells == ["?"]


# ─── I1 : TOP 15 par prix total doit aussi porter Réserv./Vendeur ───

def test_top_price_table_shows_the_bookable_price_and_vendor():
    """Même défaut que le TOP par score avant I1 : « Total » (réservable
    depuis C1) et « Billet » (affiché) côte à côte sans rien pour combler
    l'écart. Vérifie en-tête ET cellules, comme T11-b pour _render_top_score.
    """
    flights = [
        offer(
            compagnies="Plus Ultra", prix_billet=676.0, prix_str="€676",
            prix_reservable=571.0,
            vendeur="lastminute.com",
        ),
        offer(
            compagnies="KLM", prix_billet=900.0, prix_str="€900",
            prix_reservable=0.0,
            vendeur="",
        ),
    ]
    table = _render_top_price(flights)
    headers = [c.header for c in table.columns]
    assert headers[1:4] == ["Retenu", "Billet", "Réserv."]
    assert headers[4] == "Vendeur"

    assert [c.plain for c in table.columns[1]._cells] == ["€571", "€900"]
    assert table.columns[2]._cells == ["€676", "€900"]
    assert table.columns[3]._cells == ["571", "—"]
    assert table.columns[4]._cells == ["lastminute.com", "—"]


# ─── I1 : bloc self-transfer, l'addition doit retomber sur le total du titre ───

def test_self_transfer_block_shows_the_bookable_price_and_vendor_in_the_sum():
    """Le titre et la ligne de prix du MÊME panneau doivent concorder.

    Le bug de revue de branche (I1) était une contradiction visible dans un
    seul panel : le titre annonçait 621 € tandis que l'addition en dessous
    montrait billet + transports = 726 €. Le coût d'acheminement supprimé,
    il n'y a plus rien à additionner — la contradiction est devenue
    structurellement impossible, et c'est la meilleure forme de correction.
    Le test garde la garantie : le réservable et son vendeur restent
    visibles, et le chiffre du titre est celui du corps.
    """
    f = offer(
        self_transfer=True,
        compagnies="Vueling + Plus Ultra",
        prix_billet=676.0, prix_reservable=571.0, vendeur="lastminute.com",
    )
    panels = _render_self_transfer_blocks([f])
    # panels[0] = en-tête, panels[1] = cette offre, panels[2] = avertissement.
    body_text = panels[1].renderable.plain
    title = panels[1].title

    assert "€571 retenu" in title
    assert "676€ billet" in body_text
    assert "571€ réservable" in body_text
    assert "(lastminute.com)" in body_text
    assert "571€" in body_text
    assert "dep" not in body_text and "dest" not in body_text


def test_self_transfer_block_falls_back_to_the_displayed_price_without_a_vendor():
    """Sans panneau exploitable (`vendeur` vide, `prix_reservable` resté à
    0 — valeurs par défaut quand l'enrichissement n'a rien trouvé pour cette
    offre précise), l'addition doit retomber sur le prix AFFICHÉ, pas
    afficher un réservable fantôme à 0€."""
    f = offer(
        self_transfer=True,
        prix_billet=676.0, prix_reservable=0.0, vendeur="",
    )
    panels = _render_self_transfer_blocks([f])
    body_text = panels[1].renderable.plain

    assert "réservable" not in body_text
    assert "676€ billet" in body_text
    assert "676€" in body_text


# ─── I1 : tableaux de stats — le total agrégé doit nommer sa base ───

def test_arrival_stats_names_the_bookable_basis_of_its_total_column():
    """La colonne ne doit pas PROMETTRE un total, puisqu'il n'y en a plus.

    I1 avait renommé « TOTAL min » en « TOTAL min (réserv.) » pour nommer
    l'assiette, le mot « TOTAL » laissant croire à une somme que la ligne ne
    permettait pas de refaire. Le coût d'acheminement supprimé, il n'y a plus
    de somme du tout : « Retenu min » est le nom honnête, et il ne peut plus
    être lu comme une addition. L'assertion garde l'intention d'I1 —
    aucune colonne n'annonce un total.
    """
    flights = [offer(to_airport="LIM", prix_billet=676.0)]
    table = _render_arrival_stats(flights)
    headers = [c.header for c in table.columns]
    assert "Retenu min" in headers
    assert not any("TOTAL" in h.upper() for h in headers)


def test_departure_stats_names_the_bookable_basis_of_its_total_column():
    flights = [offer(from_airport="MAD", prix_billet=676.0)]
    table = _render_departure_stats(flights)
    headers = [c.header for c in table.columns]
    assert "Retenu min" in headers
    assert not any("TOTAL" in h.upper() for h in headers)


def test_route_stats_names_the_bookable_basis_of_its_total_column():
    flights = [offer(prix_billet=676.0)]
    table = _render_route_stats(flights)
    headers = [c.header for c in table.columns]
    assert "Retenu min" in headers
    assert not any("TOTAL" in h.upper() for h in headers)


def test_le_tableau_de_bord_compte_les_offres_self_transfer():
    """Le compteur comparait `source` à « self_transfer » alors que la valeur
    écrite est « self_transfer_built ».

    Il valait donc TOUJOURS zéro. Le run du 2026-10-17 affichait
    « Sources : 41 GF + 0 ST » juste au-dessus d'une table « STATS PAR
    SOURCE » qui listait `self_transfer_built  24` : deux compteurs sur le
    même écran, se contredisant, et aucun des deux ne criant. 41 + 0 ≠ 65,
    mais les deux nombres restaient assez plausibles pour qu'on ne les
    additionne jamais.

    Le correctif ne répare pas la chaîne, il la SUPPRIME : `self_transfer`
    est un booléen de `FlightOffer`, donc la propriété sémantique, et il
    n'y a plus de littéral à désynchroniser.
    """
    gf = offer(compagnies="Avianca", prix_billet=704.0, score=704.0)
    st = offer(compagnies="LEVEL + Vueling", prix_billet=1209.0,
               score=1209.0, source="self_transfer_built",
               self_transfer=True)

    texte = _render_dashboard([gf, st, st]).renderable.plain

    i = texte.index("Sources      : ")
    ligne = texte[i:i + 40]
    assert "1 GF" in ligne, ligne
    assert "2 ST" in ligne, ligne


def test_le_tableau_de_bord_ne_perd_aucune_offre_entre_ses_sources():
    """L'invariante qui aurait attrapé le défaut au premier run.

    Un compteur par source qui ne somme pas au total annonce une perte.
    L'assertion porte sur la cohérence interne du panneau, donc elle tient
    même si une troisième source apparaît un jour — auquel cas elle
    échouera, ce qui est précisément le service rendu.
    """
    offres = [
        offer(compagnies="Avianca", prix_billet=704.0, score=704.0),
        offer(compagnies="Iberia", prix_billet=1074.0, score=1074.0),
        offer(compagnies="LEVEL", prix_billet=1209.0, score=1209.0,
              source="self_transfer_built", self_transfer=True),
    ]
    texte = _render_dashboard(offres).renderable.plain

    total = int(re.search(r"Total offres : (\d+)", texte).group(1))
    gf = int(re.search(r"(\d+) GF", texte).group(1))
    st = int(re.search(r"(\d+) ST", texte).group(1))
    assert gf + st == total, f"{gf} GF + {st} ST ≠ {total} au total"


def test_une_source_inconnue_reste_comptee_du_cote_billet_unique():
    """Ce qui rend l'invariante discriminante.

    Les deux tests précédents passent AUSSI avec un `n_gf` calculé par
    comparaison de chaîne, parce que leurs offres portent toutes
    « google_flights ». Il faut une troisième source pour séparer les deux
    formulations — et le sous-projet de la base de données en introduira
    une (les offres rejouées depuis l'historique).

    Le complément est la bonne forme : le panneau oppose les billets
    UNIQUES aux constructions à billets séparés, et c'est cette distinction
    qui compte pour qui lit. Une source nouvelle doit donc tomber du côté
    « billet unique » plutôt que de disparaître du décompte.
    """
    offres = [
        offer(compagnies="Avianca", prix_billet=704.0, score=704.0),
        offer(compagnies="Iberia", prix_billet=900.0, score=900.0,
              source="historique"),                      # ni GF ni ST
        offer(compagnies="LEVEL", prix_billet=1209.0, score=1209.0,
              source="self_transfer_built", self_transfer=True),
    ]
    texte = _render_dashboard(offres).renderable.plain

    total = int(re.search(r"Total offres : (\d+)", texte).group(1))
    gf = int(re.search(r"(\d+) GF", texte).group(1))
    st = int(re.search(r"(\d+) ST", texte).group(1))
    assert (gf, st, total) == (2, 1, 3), f"{gf} GF + {st} ST sur {total}"


# ─── I4 : les correspondances autonomes de Google échappent aux planchers ───

def test_une_offre_google_self_transfer_porte_la_mention_d_escale_non_verifiee():
    """Google n'expose pas le temps au sol : ces offres apparaissent sous le
    même en-tête que les nôtres sans avoir passé les planchers 2,5 h / 4 h."""
    f = offer(self_transfer=True, source="google_self_transfer")
    corps = _render_self_transfer_blocks([f])[1].renderable.plain
    assert "temps d'escale non vérifié" in corps
    assert "2.5 h (cabine)" in corps and "4 h (soute)" in corps


def test_la_mention_est_PAR_offre_et_seulement_pour_cette_source():
    nos = offer(self_transfer=True, source="self_transfer", prix_billet=600.0)
    google = offer(self_transfer=True, source="google_self_transfer",
                   prix_billet=700.0)
    panels = _render_self_transfer_blocks([nos, google])
    # panels[0] en-tête, [1] la moins chère (la nôtre), [2] Google, [3] À LIRE
    assert "non vérifié" not in panels[1].renderable.plain
    assert "non vérifié" in panels[2].renderable.plain
    assert "non vérifié" not in panels[3].renderable.plain


def test_deux_offres_google_ont_chacune_leur_mention():
    a = offer(self_transfer=True, source="google_self_transfer",
              prix_billet=600.0)
    b = offer(self_transfer=True, source="google_self_transfer",
              prix_billet=700.0)
    panels = _render_self_transfer_blocks([a, b])
    assert sum("non vérifié" in p.renderable.plain for p in panels[1:3]) == 2


# ════════ les liens de réservation, un par billet ════════
#
# L'encadré « À LIRE » dit depuis toujours « à réserver en 2 billets
# séparés » — sans jamais donner de quoi le faire. Le propriétaire devait
# ouvrir le CSV, où il ne trouvait qu'un lien sur trois (2026-11-06).


def test_les_liens_de_reservation_sont_rendus_un_par_billet():
    f = offer(self_transfer=True, source="self_transfer", prix_billet=600.0,
              liens_reservation=("CDG→MAD:https://exemple.test/1 | "
                                 "MAD→LIM:https://exemple.test/2 | "
                                 "MAD→CDG:https://exemple.test/3"))
    corps = _render_self_transfer_blocks([f])[1].renderable.plain
    for route, url in (("CDG→MAD", "https://exemple.test/1"),
                       ("MAD→LIM", "https://exemple.test/2"),
                       ("MAD→CDG", "https://exemple.test/3")):
        assert route in corps, corps
        assert url in corps, corps


def test_sans_liens_aucune_section_de_reservation_n_est_rendue():
    """Une section vide ferait croire à une panne de capture."""
    f = offer(self_transfer=True, source="self_transfer", prix_billet=600.0)
    corps = _render_self_transfer_blocks([f])[1].renderable.plain
    assert "Réservation" not in corps
