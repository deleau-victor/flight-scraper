"""Le mémo de panneaux : ne pas relire ce qu'on vient de lire.

La §11 de la spec du panneau le réclamait — « une passe d'analyse ne
doit pas refetcher ce qu'elle vient de lire » — et le registre du
2026-10-08 le listait comme non implémenté.

Son coût a été chiffré le 2026-10-18 : **159 lectures pour 93 URL
distinctes**, soit 41 % de la charge en doublons, certaines URL
demandées quatre fois. C'est structurel — les offres self-transfer se
combinent depuis un même pool de tronçons.

Et son risque s'est matérialisé le même jour : ≈ 2 500 chargements de
panneau ont fait brider le compte pendant trois heures.
"""

import asyncio

from scrapers.booking_panel import MemoPanneaux


async def test_deux_demandes_de_la_meme_url_ne_chargent_qu_une_fois():
    appels = []

    async def charger():
        appels.append(1)
        return "panneau"

    memo = MemoPanneaux()
    assert await memo.obtenir("tfs-A", charger) == "panneau"
    assert await memo.obtenir("tfs-A", charger) == "panneau"
    assert len(appels) == 1


async def test_des_url_differentes_chargent_chacune():
    appels = []

    async def charger():
        appels.append(1)
        return "panneau"

    memo = MemoPanneaux()
    await memo.obtenir("tfs-A", charger)
    await memo.obtenir("tfs-B", charger)
    assert len(appels) == 2


async def test_deux_workers_SIMULTANES_ne_chargent_qu_une_fois():
    """Le point qui compte vraiment.

    Un mémo naïf — « si absent du dict, charger » — laisserait deux
    workers entrer ensemble avant que l'un ait écrit : la charge
    resterait doublée précisément sur les URL les plus demandées. Le
    mémo doit retenir la lecture EN COURS, pas seulement son résultat.
    """
    appels = []
    depart = asyncio.Event()

    async def charger():
        appels.append(1)
        await depart.wait()
        return "panneau"

    memo = MemoPanneaux()
    taches = [asyncio.create_task(memo.obtenir("tfs-A", charger))
              for _ in range(5)]
    await asyncio.sleep(0)       # les cinq entrent dans `obtenir`
    depart.set()

    assert await asyncio.gather(*taches) == ["panneau"] * 5
    assert len(appels) == 1, f"{len(appels)} chargements pour 5 demandes"


async def test_un_echec_est_memorise_lui_aussi():
    """Relire une URL qui vient d'échouer, c'est exactement le doublon
    qu'on retire. `fetch_panel_async` porte déjà sa propre reprise : si
    elle a renoncé, redemander dans la même passe ne ferait que payer la
    charge une seconde fois."""
    appels = []

    async def charger():
        appels.append(1)
        return None          # panneau illisible

    memo = MemoPanneaux()
    assert await memo.obtenir("tfs-A", charger) is None
    assert await memo.obtenir("tfs-A", charger) is None
    assert len(appels) == 1


async def test_une_exception_ne_fige_pas_le_memo():
    """Une exception n'est pas un résultat : la mémoriser ferait échouer
    toutes les offres suivantes qui partagent ce tronçon, alors que la
    cause peut être transitoire."""
    appels = []

    async def levant():
        appels.append(1)
        raise RuntimeError("le navigateur a fermé")

    async def ok():
        appels.append(1)
        return "panneau"

    memo = MemoPanneaux()
    try:
        await memo.obtenir("tfs-A", levant)
    except RuntimeError:
        pass
    assert await memo.obtenir("tfs-A", ok) == "panneau"
    assert len(appels) == 2


async def test_le_memo_compte_ce_qu_il_evite():
    """Sans ce compte, l'économie reste invisible et personne ne saura
    si le mécanisme sert encore."""
    async def charger():
        return "panneau"

    memo = MemoPanneaux()
    await memo.obtenir("tfs-A", charger)
    await memo.obtenir("tfs-A", charger)
    await memo.obtenir("tfs-B", charger)

    assert memo.lectures_evitees == 1


# ════════ câblage dans la passe d'enrichissement ════════

async def test_deux_offres_partageant_un_billet_ne_lisent_qu_une_fois():
    """Le cas réel : 159 lectures pour 93 URL distinctes au run du
    2026-10-18, parce que les offres self-transfer se combinent depuis
    un même pool de tronçons."""
    import tests.test_booking_enrichment_async as t
    from scrapers.booking_enrichment import enrich_offers_async

    urls = []

    async def fetch(url, ready):
        urls.append(url)
        return t.PANEL_HTML if "/booking?" in url else t.RETURN_HTML

    segments = t.outbound_segments_field(t.OUT_LEG)
    offres = [t.offer(segments=segments), t.offer(segments=segments)]

    await enrich_offers_async(offres, locale="en-US", requirement="checked",
                              fetch=fetch, throttle=t._no_throttle)

    panneaux = [u for u in urls if "/booking?" in u]
    assert len(panneaux) == len(set(panneaux)), (
        f"{len(panneaux)} lectures pour {len(set(panneaux))} URL distinctes")


async def test_la_passe_rapporte_les_lectures_evitees(capsys):
    """Sans ce compte, l'économie reste invisible."""
    import tests.test_booking_enrichment_async as t
    from scrapers.booking_enrichment import enrich_offers_async

    async def fetch(url, ready):
        return t.PANEL_HTML if "/booking?" in url else t.RETURN_HTML

    segments = t.outbound_segments_field(t.OUT_LEG)
    _, avertissements = await enrich_offers_async(
        [t.offer(segments=segments)] * 3, locale="en-US",
        requirement="checked", fetch=fetch, throttle=t._no_throttle)

    from scrapers import booking_enrichment as be
    assert be.lectures_evitees() > 0
