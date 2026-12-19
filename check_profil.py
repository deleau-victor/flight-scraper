"""Le profil Firefox porte-t-il encore une session Google vivante ?

Le registre du 2026-10-10 nomme la fraîcheur du profil « le risque
résiduel, et il est silencieux ». Le 2026-10-17 il a coûté un run entier :
161 panneaux appauvris sur 161 lectures, toutes les offres enrichies
depuis quatre vendeurs au lieu de treize, et quatre diagnostics
successifs avant d'en trouver la cause. Ce script lui donne une voix.

Il vérifie les DEUX facteurs, parce que les treize vendeurs tiennent à
leur interaction et non à l'un d'eux (mesuré le 2026-10-10) :

    loggé   navigator.webdriver   vendeurs
    oui     True                        4
    non     False                       4
    oui     False                      13

À noter : `google_session.py` écrit un état dans `google-session.json`
que **le scraper ne lit jamais**. Le run lit le PROFIL VIVANT
(`FLIGHT_SCRAPER_LIVE_PROFILE`), dérivé de la graine désignée par
`FLIGHT_SCRAPER_FIREFOX_PROFILE`. C'est le vivant qu'on juge, ouvert
directement sous verrou exclusif non bloquant : hors run, ce script est donc
une passe de gardien à la main. Si un run tient le verrou, il attend, copie le
vivant sous verrou partagé et le dit.

    uv run python check_profil.py              # session seule
    uv run python check_profil.py --panneau    # + compte de vendeurs,
                                               # une seule page chargée
"""

from __future__ import annotations

import asyncio
import sys
import dataclasses
from dataclasses import dataclass

#: Le remède, nommé dans le verdict : un diagnostic sans remède fait
#: rouvrir la même enquête.
_REMEDE = (
    "Connecte-toi sur myaccount.google.com dans TON Firefox, FERME-le "
    "entièrement, puis recopie les fichiers de session vers ff-profil "
    "(procédure : docs/superpowers/2026-10-10-tarifs-ota-decouverte.md)."
)


#: En dessous de combien de vendeurs un panneau est jugé pauvre. Le
#: gabarit riche en sert 10 à 13 (mesuré le 2026-10-18 : 10, 11, 12), le
#: pauvre 1 à 4.
SEUIL_PANNEAU_RICHE = 6


@dataclass(frozen=True)
class Verdict:
    session_vivante: bool
    furtif_actif: bool
    resume: str
    #: `None` quand aucun panneau n'a été chargé : le mode rapide ne doit
    #: rien affirmer sur un compte qu'il n'a pas mesuré.
    vendeurs: int | None = None
    #: Quel gabarit Google a servi, mesuré et non déduit du compte. `None`
    #: quand aucun panneau n'a été chargé.
    gabarit_pauvre: bool | None = None

    @property
    def pret(self) -> bool:
        """Les treize vendeurs exigeaient DEUX facteurs — il y en a trois.

        Le 2026-10-18 au soir, le propriétaire était connecté dans son
        propre navigateur, non automatisé, et ne voyait plus que 2-4
        vendeurs. Session valide et panneau pauvre peuvent donc
        coexister : un contrôle qui ne regarderait que les deux premiers
        facteurs dirait « tout va bien » au moment précis où ça ne va
        pas.
        """
        if not (self.session_vivante and self.furtif_actif):
            return False
        if self.vendeurs is None:
            return True
        return self.vendeurs >= SEUIL_PANNEAU_RICHE


def _pourquoi_le_panneau_est_pauvre(vendeurs: int,
                                   gabarit_pauvre: bool | None) -> str:
    """Un panneau pauvre, DEUX causes, des remèdes opposés.

    L'ancien gabarit n'a jamais porté plus de ~4 vendeurs et il tombe ~20 %
    du temps avec une session parfaitement saine : attendre n'y changera rien
    s'il est devenu le régime, et une occurrence isolée ne prouve rien. Un
    gabarit RICHE rempli de 2 vendeurs n'est pas ce tirage — là, le bridage
    par volume redevient l'hypothèse vivante.

    Le message ne prescrit plus de délai chiffré. « Laisser reposer quelques
    heures » a envoyé le propriétaire attendre dix-neuf jours, après quoi le
    panneau rendait toujours 2 vendeurs sans qu'un seul run ait tourné. Un
    remède chiffré faux est pire que pas de remède : il ferme la question.
    """
    tete = (f"session vivante, navigateur non détecté, et pourtant "
            f"{vendeurs} vendeur(s)")
    if gabarit_pauvre:
        return (
            f"{tete} : Google a servi l'ANCIEN gabarit.\n"
            f"  → il n'a jamais porté plus de ~4 vendeurs, et il tombe ~20 % "
            f"du temps avec une session saine (mesuré le 2026-10-17 : 4, 13, "
            f"13, 13, 13). UNE occurrence ne prouve donc rien.\n"
            f"  → ce qui trancherait : refaire CE contrôle quelques fois, "
            f"espacé, un seul chargement chacun. L'ancien gabarit à chaque "
            f"fois = un RÉGIME, et l'attente n'y fera rien ; un retour à ~13 "
            f"= c'était le tirage.\n"
            f"  → le bridage par VOLUME (~2 500 chargements le 2026-10-18) "
            f"reste possible, mais rien ici ne l'établit.")
    if gabarit_pauvre is False:
        return (
            f"{tete} sur le gabarit RICHE : la structure est la bonne, le "
            f"contenu est dégradé. Ce n'est donc PAS le tirage connu à ~20 %, "
            f"qui ne concerne que l'ancien gabarit.\n"
            f"  → cause la plus probable : un bridage lié au VOLUME. Le "
            f"2026-10-18, ~2 500 chargements de panneau en une journée depuis "
            f"un seul compte ont précédé exactement ce symptôme, y compris "
            f"dans le navigateur personnel du propriétaire.\n"
            f"  → refaire CE contrôle avant de relancer un run complet.")
    return (
        f"{tete} : le panneau est PAUVRE malgré les deux facteurs, et le "
        f"gabarit servi n'a pas été mesuré.\n"
        f"  → cause possible : un bridage lié au VOLUME (~2 500 chargements "
        f"le 2026-10-18 ont précédé ce symptôme). Possible, pas établi.\n"
        f"  → refaire CE contrôle avant de relancer un run complet.")


def _pas_de_panneau_a_lire(captcha: bool, url_panneau: str | None) -> str:
    """Ni captcha ni panneau ne sont des MESURES de vendeurs : les nommer.

    Le 2026-11-30, un captcha est passé pour « 0 vendeur sur le gabarit riche »
    et le message accusait un volume qui n'existait pas (trois semaines sans
    run). Un zéro qui n'a rien lu ne doit pas recevoir de remède — seulement de
    quoi aller voir : l'URL, à ouvrir dans le Firefox du propriétaire.
    """
    voir = (f"\n  → comparer : ouvrir dans TON Firefox {url_panneau}"
            if url_panneau else "")
    if captcha:
        return (
            "session vivante, navigateur non détecté, mais Google a servi un "
            "CAPTCHA (« unusual traffic ») à la place du panneau : 0 vendeur "
            "n'est PAS une mesure.\n"
            "  → mesuré le 2026-11-30 : passager — la même sonde pilotée, "
            "refaite après coup, rendait 12 vendeurs. UNE occurrence ne prouve "
            "donc rien.\n"
            "  → ne PAS recopier le profil : la session est vivante, et la "
            "recopier coûte une déconnexion sans lever un captcha.\n"
            "  → refaire CE contrôle avant tout run ; le captcha à chaque fois "
            "= un RÉGIME, et c'est alors le pilotage qu'il faut examiner."
            f"{voir}")
    return (
        "session vivante, navigateur non détecté, mais AUCUN panneau reconnu : "
        "la page reçue ne porte ni l'ancien gabarit, ni le nouveau, ni la "
        "page « unusual traffic » connue. 0 vendeur n'est donc PAS une "
        "mesure.\n"
        "  → ce qui trancherait : regarder la page elle-même."
        f"{voir}")


def juger(url_finale: str, *, webdriver: bool,
          vendeurs: int | None = None,
          gabarit_pauvre: bool | None = None,
          captcha: bool = False,
          url_panneau: str | None = None) -> Verdict:
    """Le verdict, séparé de toute navigation — donc testable.

    Seule `myaccount.google.com` atteste la session. Une redirection
    ailleurs — `accounts.google.com`, un captcha `/sorry/`, un
    interstitiel — ne se lit PAS comme un succès : conclure à la validité
    sur une URL inattendue rendrait ce script aussi silencieux que le
    risque qu'il surveille.
    """
    vivante = url_finale.startswith("https://myaccount.google.com")
    furtif = not webdriver

    if not vivante:
        resume = (f"session EXPIRÉE (redirigé vers {url_finale[:60]})\n"
                  f"  → {_REMEDE}")
    elif not furtif:
        resume = ("session vivante, mais navigator.webdriver = True : "
                  "Google sert 4 vendeurs à un navigateur piloté.\n"
                  "  → le furtif n'est pas appliqué au contexte")
    elif vendeurs == 0 and gabarit_pauvre is None:
        # Le captcha en est un cas : il ne porte ni gabarit ni vendeur.
        resume = _pas_de_panneau_a_lire(captcha, url_panneau)
    elif vendeurs is not None and vendeurs < SEUIL_PANNEAU_RICHE:
        resume = _pourquoi_le_panneau_est_pauvre(vendeurs, gabarit_pauvre)
    elif vendeurs is not None:
        # Le gabarit est MESURÉ, plus déduit du compte. L'ancien message
        # affirmait « le gabarit riche est servi » dès que le compte passait
        # le seuil — vrai en pratique, mais une déduction là où on a la
        # mesure, et un mensonge sur des données contradictoires.
        if gabarit_pauvre:
            servi = (" — mais sur l'ANCIEN gabarit, ce qui est "
                     "contradictoire : à vérifier")
        elif gabarit_pauvre is False:
            servi = " sur le gabarit riche"
        else:
            servi = ""
        resume = (f"session vivante, navigateur non détecté, "
                  f"{vendeurs} vendeurs{servi}")
    else:
        resume = "session VIVANTE et navigateur non détecté — 13 vendeurs attendus"
    return Verdict(vivante, furtif, resume, vendeurs, gabarit_pauvre)


def legs_de_controle(offres):
    """Un itinéraire de contrôle, tiré du DERNIER classement.

    Codé en dur il se périmerait : les dates passent, les vols
    disparaissent, et le contrôle finirait par mesurer sa propre
    obsolescence plutôt que le compte de vendeurs. Le dernier
    `final_ranking.csv` est à jour par construction.

    On prend la première offre épinglable — une offre sans segments ne
    donnerait aucune URL de panneau. Rend `None` si aucune ne l'est :
    mieux vaut dire qu'on ne peut pas mesurer que mesurer autre chose.
    """
    from scrapers.booking_enrichment import tickets_for_offer

    for offre in offres:
        try:
            billets = tickets_for_offer(offre)
        except Exception:
            continue
        if billets and billets[0].legs:
            return list(billets[0].legs)
    return None


async def _mesurer(ctx, legs=None) -> Verdict:
    """Navigue sur un contexte déjà ouvert et rend le verdict.

    Séparé de l'ouverture du profil : c'est elle qui varie (vivant ou copie),
    pas ce qu'on y mesure.
    """
    page = await ctx.new_page()
    await page.goto("https://myaccount.google.com/",
                    wait_until="domcontentloaded", timeout=30000)
    await page.wait_for_timeout(3000)
    url_session = page.url
    automatise = await page.evaluate("() => navigator.webdriver")

    vendeurs = None
    gabarit_pauvre = None
    captcha = False
    url_panneau = None
    if legs is not None:
        # UNE page. Le contrôle doit pouvoir se refaire souvent sans peser :
        # c'est précisément le volume qui est en cause.
        from scrapers.booking_panel import (
            PANEL_READY, booking_url, build_tfs, captcha_servi,
            gabarit_pauvre_servi, gabarit_riche_servi, parse_booking_options,
        )

        url_panneau = booking_url(build_tfs(legs, trip="round-trip"),
                                  locale="en-US")
        await page.goto(url_panneau, wait_until="domcontentloaded",
                        timeout=30000)
        try:
            await page.locator(PANEL_READY).first.wait_for(timeout=15000)
        except Exception:
            pass
        # UN seul `content()` : le HTML sert au compte ET au gabarit. Le
        # relire coûterait un aller-retour, et deux lectures pourraient
        # tomber sur deux états de la page.
        html = await page.content()
        vendeurs = len(parse_booking_options(html))
        # Les DEUX gabarits constatés, chacun par ses marqueurs : ni l'un ni
        # l'autre (`None`) est un troisième cas, pas un gabarit riche.
        if gabarit_pauvre_servi(html):
            gabarit_pauvre = True
        elif gabarit_riche_servi(html):
            gabarit_pauvre = False
        captcha = captcha_servi(html)

    return juger(url_session, webdriver=automatise, vendeurs=vendeurs,
                 gabarit_pauvre=gabarit_pauvre, captcha=captcha,
                 url_panneau=url_panneau)


async def _sonder_sur_copie(vivant: str, legs=None) -> Verdict:
    """Le repli : une copie jetable du profil VIVANT, prise sous verrou PARTAGÉ.

    La graine ne convient pas : elle peut avoir expiré ce matin pendant que le
    gardien entretient le vivant depuis des heures, et le verdict dirait
    « EXPIRÉE » d'un run qui obtient ses prix d'agence. Le propriétaire se
    reconnecterait pour rien. On attend donc le verrou comme un worker, et
    `contexte_connecte` le fait pour nous : copie sous partagé bloquant (parce
    que `vivant` EST le vivant), lancement, furtif, et surtout le comptage du
    chargement de page, point unique du dépôt. Ne pas le réimplémenter ici : on
    y perdrait le comptage, et on s'appuierait sur des indirections de test.
    """
    from scrapers.transport_connecte import contexte_connecte

    async with contexte_connecte(vivant) as ctx:
        return await _mesurer(ctx, legs)


async def _sonder(legs=None) -> Verdict | None:
    """Juge le profil VIVANT, le même que le run, et dit comment.

    Trois cas, nommés dans la sortie :
    - exclusif libre : ouverture directe (`contexte_vivant`, la passe du
      gardien : semis si la graine est plus fraîche, élagage). Hors run, lancer
      ce script en est une, à la main : seul cas où quelque chose est entretenu ;
    - exclusif tenu : copie du vivant sous verrou partagé bloquant, verdict vrai,
      rien de renouvelé ;
    - vivant absent ou incomplet : `profil_de_travail_sans_semis` lève et nomme
      son remède. On ne retombe PAS sur la graine, qui ne prédit pas le run.

    Le message de `VerrouIndisponible` est neutre : il dit la cause et son remède,
    pas ce que l'appelant fait. On l'imprime donc tel quel, puis on dit ce que
    CE repli fait. Rend `None` quand le verrou est impossible à créer : il n'y a
    alors ni verdict ni repli, seulement le remède déjà imprimé.
    """
    from scrapers.transport_connecte import (
        VerrouIndisponible, chemin_profil_vivant, contexte_vivant,
        profil_de_travail_sans_semis,
    )

    ouvert = False
    try:
        async with contexte_vivant() as ctx:
            ouvert = True
            print(f"  jugé : le profil vivant {chemin_profil_vivant()}, ouvert "
                  f"directement (passe de gardien à la main : entretenu, élagué, "
                  f"resemé si la graine était plus fraîche).")
            return await _mesurer(ctx, legs)
    except VerrouIndisponible as refus:
        if ouvert:
            raise
        if not refus.tenu:
            # Verrou IMPOSSIBLE À CRÉER, pas tenu : personne n'est à attendre, et
            # la copie sous partagé passerait par le même fichier et échouerait.
            # On dit la cause et son remède, sans jouer la comédie du repli.
            print(f"  {refus}")
            return None
        # Résolu HORS de tout verrou (contrat), et avant de parler : si le
        # vivant manque, c'est le remède du résolveur qu'on veut lire.
        vivant = profil_de_travail_sans_semis()
        # `flush` : sous redirection stdout est bufferisé par blocs, et
        # l'annonce n'apparaîtrait qu'à la fin, quand elle ne sert plus.
        #
        # Deux fenêtres, mesurées sur les délais du code et non devinées : ~48 s
        # si une sonde de frontière tient l'exclusif (un `goto` de 45 s + 3 s), et
        # jusqu'à ~78 s si c'est un `check_profil --panneau` (`goto` 30 s + 3 s,
        # second `goto` 30 s, attente de panneau 15 s), plus le lancement de
        # Firefox et l'élagage. Annoncer ~48 s seulement serait faux de trente
        # secondes pour le second cas.
        print(f"  ⚠️  {refus}\n"
              f"  jugé : une COPIE du profil vivant, prise sous verrou partagé — "
              f"j'attends la fin de la passe en cours : ~48 s pour une sonde de "
              f"frontière, jusqu'à ~78 s pour un `check_profil --panneau`. "
              f"Rien ne sera renouvelé ; le verdict reste celui du vivant.",
              flush=True)
        return await _sonder_sur_copie(vivant, legs)


def main() -> int:
    # Le juge UNIQUE de la graine : la précondition, et ce que le remède nomme.
    # Ne pas en refaire les tests ici, ils divergeraient à la prochaine condition.
    from scrapers.transport_connecte import raison_profil_inutilisable

    raison = raison_profil_inutilisable()
    if raison is not None:
        print(f"profil:inutilisable — {raison}")
        return 1

    legs = None
    if "--panneau" in sys.argv:
        from models import load_flights_from_csv

        try:
            legs = legs_de_controle(
                load_flights_from_csv("data/final_ranking.csv"))
        except Exception as exc:
            print(f"  (pas d'itinéraire de contrôle : {type(exc).__name__})")
        if legs is None:
            print("  aucune offre épinglable dans data/final_ranking.csv : "
                  "le compte de vendeurs ne sera pas mesuré.")

    try:
        verdict = asyncio.run(_sonder(legs))
        if verdict is None:
            return 1
    except RuntimeError as erreur:
        # Chemin vivant inutilisable : erreur de configuration, son message
        # porte déjà le remède.
        print(f"  {erreur}")
        return 1
    print(f"\n  {verdict.resume}\n")
    return 0 if verdict.pret else 1


if __name__ == "__main__":
    sys.exit(main())
