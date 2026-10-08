# Comment ce logiciel fonctionne

Document de travail pour concevoir une interface. Il décrit le pipeline tel
qu'il est, pas tel qu'il devrait être — les chiffres marqués **mesuré** viennent
d'exécutions réelles, ceux marqués *estimé* d'un calcul sur les constantes de
`config.py`.

---

## 1. Les six points d'entrée

Une interface devra choisir lesquels exposer. Ils ne coûtent pas la même chose.

| Commande | Ce qu'elle fait | Réseau | Durée |
|---|---|---|---|
| `main.py` | Tout : Phase 1 → 2 → 3 → 4 → classement | Lourd | *~15-30 min à froid* |
| `--google-only` | Phases 1, 2, 4. Self-transfer rechargé du CSV | Moyen | *~5-8 min* |
| `--self-transfer-only` | Phase 3 et 4. Google rechargé du CSV | Lourd | *~10-20 min* |
| `--from-csv` | Recharge les deux CSV, refiltre, reclasse. **Aucun réseau** | Nul | < 1 s |
| `--calendar-only` | Phase 1 seule, affiche la matrice de prix | Léger | *~20-60 s* |
| `--legacy` | Saute Phase 1, scrape toutes les combinaisons directement | Très lourd | *heures* |

Plus trois utilitaires : `--discover-hubs`, `--force-hubs`, `--clear-cache`,
`--cache-stats`, `--force-prefilter`.

**Conséquence pour l'interface.** `--from-csv` est le seul mode synchrone. Tous
les autres sont des travaux de fond de plusieurs minutes : il faut une file de
jobs et un flux de progression, pas une requête HTTP qui attend.

---

## 2. Vue d'ensemble

```mermaid
flowchart TB
    subgraph entree["Points d'entrée"]
        CLI["main.py + flags"]
    end

    subgraph p0["Phase 0 — Découverte de hubs"]
        WIKI["wiki_network.py<br/>Wikipédia + Wikidata"]
        HUB["hub_discovery.py<br/>classement des passerelles"]
    end

    subgraph pre["Préfiltre"]
        PF["prefilter.py<br/>quelles routes existent"]
    end

    subgraph p1["Phase 1 — Calendrier"]
        CAL["calendar_picker_scraper.py<br/>RPC GetCalendarGrid"]
    end

    subgraph p2["Phase 2 — Recherche ciblée"]
        FF["fast_flights_scraper.py<br/>fast-flights monkey-patché"]
    end

    subgraph p3["Phase 3 — Self-transfer"]
        ST["self_transfer_builder.py<br/>collect → fetch → combine"]
    end

    subgraph p4["Phase 4 — Panneau de réservation"]
        BP["booking_panel.py<br/>acquisition"]
        BE["booking_enrichment.py<br/>décision"]
    end

    subgraph sortie["Classement et sortie"]
        AGG["aggregator.py<br/>dédup + tri au score"]
        REP["reporting.py<br/>tables Rich"]
        CSV[("3 CSV<br/>google / self-transfer / final")]
    end

    CACHE[("3 caches sur disque<br/>calendar · round_trip · one_way")]

    CLI --> PF --> CAL --> FF
    CLI --> WIKI --> HUB --> ST
    FF --> ST
    FF --> AGG
    ST --> AGG
    AGG --> BE
    BE <--> BP
    BE --> REP
    BE --> CSV
    CAL <-.-> CACHE
    FF <-.-> CACHE
    ST <-.-> CACHE
```

Deux chaînes se rejoignent : la chaîne Google (préfiltre → calendrier →
recherche) et la chaîne self-transfer (hubs → tronçons → combinaison). Le
panneau de réservation s'applique **après** l'agrégation, sur les finalistes des
deux chaînes.

---

## 3. Phase 0 — Découverte de hubs

Trouve automatiquement les aéroports de correspondance intéressants, au lieu de
les coder à la main. L'idée : une compagnie absente de Google depuis Paris
(Plus Ultra, LEVEL, Condor) est souvent présente depuis Madrid ou Barcelone,
faute d'accord interligne.

```mermaid
sequenceDiagram
    autonumber
    participant M as main.resolve_hubs
    participant HD as hub_discovery
    participant WN as wiki_network
    participant WP as Wikipédia
    participant WD as Wikidata
    participant FF as fast-flights
    participant D as data/hub_discovery.json

    M->>HD: discover_hubs(["LIM","CUZ","AQP"])
    HD->>D: cache frais ? (TTL 30 jours)
    alt cache valide
        D-->>HD: candidats mémorisés
    else cache périmé
        HD->>WN: fetch_destination_network("LIM")
        WN->>WD: haswbstatement:P238=LIM → QID
        WN->>WD: wbgetentities → titre d'article + P17 pays
        WN->>WP: article « Jorge Chávez Airport »
        WP-->>WN: table des destinations
        WN->>WD: résoudre les titres en codes IATA (par lots)
        Note over WN,WD: P238 (IATA) et P17 (pays) voyagent<br/>dans la MÊME réponse → coût nul
        WN-->>HD: routes directes + pays de destination
        HD->>HD: normalize_carrier, compute_gap
        HD->>HD: prune_domestic_gateways (via P17)
        Note over HD: 63 passerelles → ~28 après élagage
        HD->>HD: count_observed_layovers (lit les CSV passés)
        HD->>FF: probe_leg1_prices_async (prix du 1er tronçon)
        FF-->>HD: prix one-way vers chaque passerelle
        HD->>HD: rank_candidates → tri (prix, -bucket, code)
        HD->>D: sauver
    end
    HD-->>M: ["MAD","BCN",...] (max 6)
```

**Pour l'interface.** Aucune requête Google sauf la sonde de prix. Caché 30
jours. C'est l'étape la plus sûre à exposer en interactif : « découvre les
hubs pour Lima » tient en quelques secondes et se prête à une démo.

Vérifié en vrai : sans aucun code d'aéroport en config, la découverte sort
`BCN` (LEVEL) et `MAD` (Plus Ultra, LATAM Perú).

---

## 4. Préfiltre — quelles routes existent

Évite de scraper 15 paires de routes dont certaines n'ont aucun vol.

```mermaid
sequenceDiagram
    autonumber
    participant M as main
    participant PF as prefilter
    participant V as data/route_validity.json
    participant G as Google Flights

    M->>PF: prefilter_routes_async()
    PF->>V: charger les validités connues
    loop pour chaque paire dep × arr
        PF->>PF: entrée fraîche ? (TTL 7 jours)
        alt périmée ou absente
            PF->>G: sonder quelques dates de test
            G-->>PF: vols trouvés / aucun
            PF->>PF: _compute_hot_zones (périodes porteuses)
        end
    end
    PF->>V: sauver validités + zones chaudes
    PF-->>M: {route: valide} + zones
```

**Pour l'interface.** Caché 7 jours. Produit aussi des « zones chaudes » —
les périodes où une route a des vols — ce qui est une information directement
affichable : un calendrier grisant les semaines sans vol.

⚠️ **Piège constaté** : un run restreint à une seule route **réécrit** ce
fichier et efface la validité des autres. Une interface multi-utilisateur devra
soit cloisonner ce fichier par scan, soit le fusionner au lieu de l'écraser.

---

## 5. Phase 1 — Le calendrier des prix

L'étape la plus rentable : une requête RPC donne une matrice entière de prix
(aller × retour), au lieu d'une recherche par combinaison.

```mermaid
sequenceDiagram
    autonumber
    participant M as main._run_phase1_then_phase2
    participant CP as calendar_picker_scraper
    participant C as cache/calendar (TTL 24 h)
    participant PW as Playwright + stealth
    participant G as Google Flights

    M->>CP: run_calendar_picker_scraper_async(routes_valides)
    loop par route, 4 workers max
        CP->>C: cellules en cache ?
        alt cache frais
            C-->>CP: cellules
        else
            CP->>PW: ouvrir un contexte furtif
            PW->>G: charger /travel/flights + cookies de consentement
            CP->>PW: page.on("response") filtrant /GetCalendarGrid
            CP->>PW: cliquer « Date grid »
            G-->>PW: réponse RPC GetCalendarGrid
            loop glisser la fenêtre
                CP->>PW: avancer d'une période
                G-->>PW: nouvelle réponse RPC
                Note over CP,PW: temporisation 1,0-2,5 s entre glissements
            end
            CP->>CP: strip_xssi_prefix → iter_frames → extract_cells
            CP->>C: sauver
        end
    end
    CP-->>M: toutes les cellules
    M->>CP: filter_and_select_top_n(cells, top_n=25)
    Note over CP: filtre weekday, durée, prix,<br/>puis date_aller ≥ START et date_retour ≤ END
    CP-->>M: 25 combos à scraper
```

**Mesuré** : 49 cellules pour une route CDG→LIM, en une seule requête réseau.

**Pour l'interface.** C'est la matrice qu'un utilisateur veut *voir* : une
heatmap aller × retour, prix en couleur, avant de décider quoi approfondir.
Caché 24 h, donc rejouable sans coût. C'est le meilleur candidat pour un mode
démo réaliste.

⚠️ **Subtilité qui a coûté deux runs à blanc** : ici `END_DATE` borne le
**retour**, alors que `utils.generate_combinations()` (chemin legacy) borne le
**départ**. Les deux chemins interprètent la même constante différemment. Une
interface qui expose « du … au … » doit dire lequel des deux elle veut dire.

---

## 6. Phase 2 — La recherche ciblée

```mermaid
sequenceDiagram
    autonumber
    participant M as main
    participant FS as fast_flights_scraper
    participant C as cache/round_trip (TTL 24 h)
    participant FP as fast_flights_patch
    participant FF as fast-flights
    participant G as Google Flights

    Note over FP: 4 monkey-patches appliqués à l'import
    FP->>FF: délais + consentement + locale en-US + stealth
    FP->>FF: Airport.type=1 (IATA) → corrige CUZ/AQP
    FP->>FF: Flight.layover_codes (escales réelles)
    FP->>FF: Flight.segments (numéros de vol)

    M->>FS: run_google_flights_scraper(combos_override=25 combos)
    loop par combo, 4 workers max
        FS->>C: résultat en cache ?
        alt cache frais
            C-->>FS: vols
        else
            FS->>FF: get_flights(tfs)
            FF->>G: recherche aller-retour
            G-->>FF: HTML
            FF->>FP: parse_response patché
            FP->>FP: extraire escales + segments du DOM
            FP-->>FS: Flight[] enrichis
            FS->>C: sauver
            Note over FS: temporisation 1-3 s, 2 retries max
        end
        FS->>FS: garder les 3 meilleurs au score
        FS->>FS: flight_to_offer → FlightOffer
        Note over FS: calcule `segments` via outbound_segments_field :<br/>vide si le vol n'est pas épinglable
    end
    FS-->>M: FlightOffer[]
```

**Pour l'interface.** C'est l'étape qui domine la durée d'un run. *Estimé* :
25 combos × (10-15 s + 1-3 s de temporisation) ÷ 4 workers ≈ **2 minutes**.
`PARALLEL_WORKERS = 4` porte le commentaire « plus = risque blocage Google » —
donc on ne peut pas accélérer en élargissant.

---

## 7. Phase 3 — Le constructeur self-transfer

Le cœur de la valeur : assembler soi-même un vol bon marché vers un hub puis un
long-courrier direct, là où Google ne propose pas la combinaison.

```mermaid
sequenceDiagram
    autonumber
    participant M as main
    participant ST as self_transfer_builder
    participant C as cache/one_way (TTL 24 h)
    participant FF as fast-flights

    M->>ST: run_self_transfer_builder(résultats_google, hubs)
    ST->>ST: _target_combos → 30 combos max
    Note over ST: PASSE 1 — pure, zéro réseau
    ST->>ST: collect_leg_queries(combos, hubs)
    Note over ST: déduplique les tronçons partagés :<br/>N combos × 6 hubs × 4-6 tronçons → bien moins de clés

    Note over ST: PASSE 2 — réseau, parallèle
    loop par clé de tronçon, 4 workers max
        ST->>C: one-way en cache ?
        alt cache frais
            C-->>ST: vols
        else
            ST->>FF: recherche one-way
            FF-->>ST: vols
            ST->>C: sauver
            Note over ST: temporisation 1-3 s
        end
    end

    Note over ST: PASSE 3 — pure, zéro réseau
    loop par (combo, hub)
        ST->>ST: try_combinations(leg1 × leg2 × leg3 × leg4)
        ST->>ST: contrôler les escales (MIN/MAX_LAYOVER_HOURS)
        ST->>ST: additionner les 4 prix, sommer les durées
        ST->>ST: calculate_score(+ SELF_TRANSFER_PENALTY)
        ST->>ST: garder la meilleure par (combo, hub)
    end
    ST-->>M: FlightOffer[] (self_transfer=True)
```

**Pour l'interface.** La séparation en trois passes est précieuse : la passe 1
dit *exactement* combien de requêtes seront nécessaires **avant** d'en lancer
une. Une interface peut donc afficher « ce scan demandera 184 recherches,
≈ 12 minutes — continuer ? » et laisser l'utilisateur arbitrer.

Une offre self-transfer porte **4 billets one-way distincts**, chacun avec sa
propre franchise bagage et sa propre remise d'agence. C'est ce que `legs_detail`
sérialise.

---

## 8. Phase 4 — Le panneau de réservation

Le prix affiché par Google n'est pas le moins cher réservable. **Mesuré** sur
MAD↔LIM Plus Ultra, trois fois : 15,5 %, 14,4 % et 14,4 % d'écart — stable
alors que les prix absolus bougeaient de +12 % en deux heures.

```mermaid
sequenceDiagram
    autonumber
    participant M as main.enrich_with_booking_panels
    participant BE as booking_enrichment
    participant BP as booking_panel
    participant G as Google Flights

    M->>BE: enrich_offers_async(final, top_n=25)
    BE->>BE: _validate_before_spending_network(requirement, locale)
    Note over BE: échoue AVANT le premier fetch si la config est mauvaise
    BE->>BE: select_finalists → (finalistes, reste)

    loop par finaliste, 4 workers max
        BE->>BE: tickets_for_offer(offre)
        alt offre non épinglable (segments vide)
            Note over BE: ⚠️ not-pinnable — escale, Google n'expose<br/>que le 1er segment de chaque tronçon
        else aller-retour classique — 1 billet, 2 directions
            BE->>BE: await throttle()
            BE->>BP: resolve_return_segments_async(aller épinglé, retour nu)
            BP->>G: GET /travel/flights/search?tfs=…
            G-->>BP: page des retours
            BP-->>BE: segment retour découvert
            BE->>BE: is_pinnable(retour + segment) ?
            Note over BE: ⚠️ return-segments:mismatch si le segment<br/>ne couvre pas le tronçon (retour avec escale)
            BE->>BE: await throttle()
            BE->>BP: fetch_panel_async(tfs complet)
            BP->>G: GET /travel/flights/booking?tfs=…
            G-->>BP: panneau
            BP->>BP: parse_booking_options (div.UUyzUc > gN1nAc)
            BP->>BP: parse_baggage (div.DGndNd)
            BP-->>BE: PanelResult(panel, stage)
        else self-transfer — 4 billets one-way
            loop par billet
                BE->>BE: await throttle()
                BE->>BP: fetch_panel_async(tfs one-way)
                Note over BE,BP: 1 seul fetch par billet :<br/>un one-way a son segment complet
            end
        end
    end

    BE->>BE: tous les billets lus ? sinon ⚠️ partial:k/n
    Note over BE: TOUT OU RIEN : sommer 3 panneaux sur 4<br/>donnerait un prix artificiellement bas
    BE->>BE: apply_panels → prix_reservable, vendeur,<br/>booking_options, baggage_penalty, score, prix_total
    BE->>BE: max_observed_discount → D_max mesuré
    BE->>BE: cut_may_have_excluded → ⚠️ coupe-top-N
    BE-->>M: (offres enrichies seulement, avertissements)
```

**Mesuré en vrai** : un `tfs` de contrôle rend 4 vendeurs — Plus Ultra 756 €,
lastminute 647 €, Logitravel 681 €, Gotogate 701 €.

**Coût** : 2 fetchs par aller-retour, 4 par self-transfer. *Estimé* : 25
finalistes × 2 × (20 s + temporisation) ÷ 4 workers ≈ **4-5 minutes**.

**Pour l'interface.** C'est ici que vit la fonctionnalité « choisis ton
agence » : `booking_options` sérialise la liste complète des vendeurs avec leurs
prix. C'est le champ que l'interface affichera à l'utilisateur pour réserver.

⚠️ **Deux limites qui se voient à l'usage.** Seules les offres **sans escale**
sont enrichissables en v1. Et la liste de vendeurs dépend de la session : 4 en
anonyme contre 13 en session connectée — le minimum a coïncidé 3 fois sur 3,
mais le prix capturé doit être présenté comme une **borne supérieure** du prix
atteignable, jamais comme une promesse.

---

## 9. Agrégation, score et sortie

```mermaid
sequenceDiagram
    autonumber
    participant M as main
    participant A as aggregator
    participant U as utils
    participant R as reporting

    M->>A: aggregate_and_rank(google, self_transfer)
    A->>A: filter_flights_by_config (date, durée, weekday, prix)
    A->>A: deduplicate — même trajet, garde le meilleur score
    A->>A: trier par score croissant
    A-->>M: classement
    M->>M: enrich_with_booking_panels (Phase 4)
    M->>R: print_final_report(final)
    R->>U: color_price, format_duration
    R->>R: tableau de bord, TOP par score, TOP par prix total,<br/>stats par arrivée / départ / route / source,<br/>blocs self-transfer détaillés
```

Le score est un **coût généralisé**, tout en euros :

```
score = prix_reservable
      + max(0, (durée_h − 16)) × 30      ← pénalité de durée
      + max(0, escales − 1) × 100        ← pénalité d'escale
      + transport_cost                   ← acheminement au départ
      + arrival_transport_cost           ← acheminement à l'arrivée
      + 80 si self_transfer              ← risque de correspondance autonome
      + baggage_penalty                  ← bagage manquant, par direction
```

**Pour l'interface.** Ces sept termes sont la matière d'un panneau de réglages :
chacun est un curseur, et le classement se recalcule sans aucun réseau. C'est
une interactivité gratuite et immédiate — et probablement la fonctionnalité la
plus satisfaisante à exposer.

---

## 10. Le modèle de données

`FlightOffer` est le seul type que l'interface a besoin de connaître. 33 champs,
tous sérialisables en CSV.

```mermaid
erDiagram
    FlightOffer {
        string source "google_flights | self_transfer_built"
        string depart_date "ISO"
        string retour_date "ISO"
        int nuits
        string from_airport "IATA"
        string to_airport "IATA"
        float prix_billet "prix AFFICHÉ par Google — toujours conservé"
        float prix_reservable "minimum RÉSERVABLE chez une agence"
        string vendeur "qui propose ce minimum"
        string booking_options "*Cie:676;lastminute.com:571 — pour l'UI"
        float baggage_penalty "coût du bagage manquant, déjà sommé"
        string baggage_detail "MAD→LIM:cabine=1,soute=0 par billet"
        int transport_cost
        int arrival_transport_cost
        float prix_total "réservable + acheminements"
        string compagnies
        string escale
        int duree_min
        int nb_escales
        bool self_transfer
        string legs_detail "les 4 tronçons, pour un self-transfer"
        string segments "MAD-LIM-PU-301-20270428 — de quoi rebâtir l'URL"
        float score "coût généralisé"
    }
```

Deux champs méritent l'attention d'un concepteur d'interface :

- **`prix_billet` et `prix_reservable` coexistent volontairement.** Le premier
  est ce que Google montre, le second ce qu'on paiera. L'écart est la valeur
  ajoutée du logiciel : il doit être *visible*, pas masqué.
- **`segments` est une poignée durable.** Il contient de quoi reconstruire
  l'URL de réservation plus tard. Une interface peut donc rafraîchir le prix
  d'une offre archivée en un seul fetch, sans refaire un scan.

---

## 11. Les trois caches

```mermaid
flowchart LR
    subgraph disque["data/cache/"]
        CAL[("calendar/<br/>DEP_ARR_ancre.json")]
        RT[("round_trip/<br/>DEP_ARR_aller_retour.json")]
        OW[("one_way/<br/>DEP_ARR_date.json")]
    end
    subgraph autres["data/"]
        RV[("route_validity.json<br/>TTL 7 jours")]
        HD[("hub_discovery.json<br/>TTL 30 jours")]
    end
    P1["Phase 1"] <--> CAL
    P2["Phase 2"] <--> RT
    P3["Phase 3"] <--> OW
    PRE["Préfiltre"] <--> RV
    P0["Phase 0"] <--> HD
```

| Cache | TTL | Clé | Pourquoi ce TTL |
|---|---|---|---|
| `calendar/` | 24 h | route + date d'ancrage | les prix bougent dans la journée |
| `round_trip/` | 24 h | route + les deux dates | idem |
| `one_way/` | 24 h | route + date | idem |
| `route_validity.json` | 7 jours | paire de routes | une route n'apparaît pas en un jour |
| `hub_discovery.json` | 30 jours | aéroports d'arrivée | « un réseau aérien bouge en semaines, pas en heures » |

**Mesuré** : +12 % de dérive de prix en deux heures. Donc un TTL de 24 h est un
compromis, pas une garantie — et c'est précisément pourquoi `--from-csv`
n'enrichit pas : mélanger un prix affiché vieux de plusieurs heures avec un prix
réservable lu à l'instant rendrait toute remise calculée dénuée de sens.

**Pour l'interface.** Le cache est la clé du mode démo. Un visiteur non
authentifié peut recevoir un run complet servi depuis le cache — réaliste,
instantané, sans toucher Google. Les utilisateurs de confiance déclenchent de
vrais scans.

---

## 12. Machine à états d'un scan

Ce qu'une interface doit savoir modéliser.

```mermaid
stateDiagram-v2
    [*] --> EnAttente: l'utilisateur demande un scan
    EnAttente --> Estimation: la passe 1 compte les requêtes
    Estimation --> Refuse: l'utilisateur voit le coût et renonce
    Refuse --> [*]
    Estimation --> Hubs: découverte (ou cache 30 j)
    Hubs --> Prefiltre: validité des routes (ou cache 7 j)
    Prefiltre --> Calendrier: matrice de prix (ou cache 24 h)
    Calendrier --> AucunCombo: 0 combo après filtrage
    AucunCombo --> [*]: config auto-contradictoire — expliquer pourquoi
    Calendrier --> Recherche: 25 combos retenus
    Recherche --> SelfTransfer
    SelfTransfer --> Agregation
    Agregation --> Enrichissement: panneaux de réservation
    Enrichissement --> Partiel: certaines offres non enrichies
    Enrichissement --> Complet
    Partiel --> Rapport
    Complet --> Rapport
    Rapport --> [*]

    note right of AucunCombo
        Arrivé deux fois pendant les tests.
        L'interface doit dire LAQUELLE des
        contraintes bloque, pas « 0 résultat ».
    end note
```

---

## 13. Le canal d'avertissements

Le pipeline produit **13 causes d'échec distinctes**, délibérément non
fusionnées — le principe du projet est qu'une donnée manquante ne se déguise
jamais en donnée défavorable, et que deux causes différentes ne partagent jamais
un message.

| Tag | Ce qui s'est passé | Ce que l'utilisateur doit comprendre |
|---|---|---|
| `not-pinnable` | l'offre a une escale | limite v1, normal |
| `return-segments:empty` | la page des retours n'a rien d'exploitable | réessayer plus tard |
| `return-segments:mismatch` | le retour a une escale | limite v1, normal |
| `pin:exception:<Type>` | l'épinglage a levé | réseau |
| `panel:no-vendors` | panneau rendu mais vide | le DOM Google a peut-être changé |
| `panel:rows-dropped:k/n` | une ligne vendeur perdue | le prix peut être trop haut |
| `panel:exception:<Type>` | le fetch du panneau a levé | réseau, throttling, ou schéma |
| `offer:exception:<Type>` | **bug de code** | à remonter au développeur |
| `partial:k/n` | billets partiellement lus | prix affiché conservé, honnête |
| `baggage-unknown` | formulation de bagage inconnue | aucune pénalité appliquée |
| `price-above-displayed` | réservable > affiché | autre itinéraire, ou CSV périmé |
| `price-implausible` | remise > 40 % | itinéraire douteux, ou CSV périmé |
| `coupe-top-N` | une offre coupée aurait pu gagner | élargir `BOOKING_PANEL_TOP_N` |

**Pour l'interface.** Ce n'est pas une liste de logs à cacher dans une console.
Trois familles méritent trois traitements :

- **Limites assumées** (`not-pinnable`, `return-segments:mismatch`) → une note
  discrète sur l'offre : « prix réservable non vérifiable : vol avec escale ».
- **Incidents transitoires** (`*:exception`, `panel:no-vendors`) → un bandeau
  « N offres n'ont pas pu être vérifiées », avec un bouton réessayer.
- **`offer:exception`** → c'est un bug. Il devrait remonter au développeur avec
  sa trace, pas à l'utilisateur.

---

## 14. Ce que ça implique pour une interface

### Les contraintes dures

1. **Rien n'est instantané sauf `--from-csv`.** Un scan complet est de l'ordre
   de la dizaine de minutes. L'architecture est donc : file de jobs + flux de
   progression + résultat persisté. Pas de requête/réponse.
2. **On ne peut pas accélérer en parallélisant.** `PARALLEL_WORKERS = 4` et une
   temporisation de 1-3 s par requête sont là parce que Google bloque au-delà.
   Dix utilisateurs simultanés lançant de vrais scans se bloqueront mutuellement
   — il faut une file **globale**, pas une file par utilisateur.
3. **Le scraping est fragile par nature.** Treize tags d'échec existent parce
   que treize choses peuvent mal tourner. L'interface doit traiter l'échec
   partiel comme le cas normal, pas comme l'exception.
4. **Les fichiers d'état sont globaux.** `route_validity.json`,
   `hub_discovery.json` et les trois caches ne sont pas cloisonnés par
   utilisateur. Un scan restreint peut en écraser le contenu — constaté.

### Les cadeaux

1. **Le score se recalcule sans réseau.** Sept curseurs, reclassement
   instantané. C'est la meilleure interactivité du produit et elle est gratuite.
2. **La passe 1 du self-transfer estime le coût avant de le payer.** On peut
   afficher « 184 recherches, ≈ 12 min » et demander confirmation.
3. **La matrice calendaire est déjà une visualisation.** 49 cellules de prix
   aller × retour en une requête : c'est une heatmap toute faite.
4. **`segments` permet de rafraîchir une offre archivée** en un fetch, sans
   rescan. Utile pour « ce prix a-t-il bougé depuis ? ».
5. **Le cache rend le mode démo honnête.** Un visiteur voit de vraies données
   déjà collectées, pas des fausses.

### Esquisse d'architecture possible

```mermaid
flowchart TB
    subgraph nav["Navigateur"]
        UI["Interface"]
    end
    subgraph api["API"]
        REST["REST / tRPC"]
        WS["WebSocket — progression"]
    end
    subgraph back["Arrière-plan"]
        Q["File GLOBALE<br/>1 scan à la fois"]
        W["Worker — le pipeline actuel"]
    end
    subgraph pers["Persistance"]
        DB[("Scans + offres<br/>par utilisateur")]
        CACHE[("Caches partagés<br/>— à cloisonner ?")]
    end

    UI -->|"régler les curseurs<br/>reclasser"| REST
    REST -->|"instantané, sans réseau"| DB
    UI -->|"lancer un scan"| REST
    REST --> Q --> W
    W -.->|"étape, progression,<br/>avertissements"| WS --> UI
    W --> DB
    W <--> CACHE
    UI -->|"mode démo"| REST
    REST -->|"dernier scan public"| DB
```

---

## 15. Questions ouvertes, pour le brainstorming

Celles-ci ne se tranchent pas en lisant le code — ce sont des choix de produit.

1. **Que signifie « un scan » pour l'utilisateur ?** Un couple origine ×
   destination ? Une fenêtre de dates ? Tout son `config.py` ? Le pipeline
   actuel pense en termes de listes d'aéroports et de fenêtres globales, ce qui
   ne correspond pas forcément à « je cherche un vol ».

2. **Les caches doivent-ils être partagés ou cloisonnés ?** Partagés, deux
   utilisateurs cherchant CDG→LIM se rendent service. Cloisonnés, aucun ne
   corrompt l'état de l'autre. Le constat du préfiltre écrasé penche pour un
   cloisonnement — ou pour une fusion au lieu d'un écrasement.

3. **Jusqu'où montrer la plomberie ?** Les treize tags d'échec sont une
   richesse pour un développeur et un bruit pour un voyageur. Où placer la
   frontière ?

4. **Le mode démo sert-il le dernier scan réel, ou un jeu figé ?** Le dernier
   scan réel est plus impressionnant mais varie ; un jeu figé est reproductible
   et se raconte mieux.

5. **Qui porte le `BAGGAGE_REQUIREMENT` ?** C'est une préférence de voyageur
   (« j'emporte une soute »), donc elle appartient à l'utilisateur, pas au
   serveur. Mais elle change le classement — donc le reclassement doit être
   par utilisateur.

6. **Faut-il exposer la découverte de hubs ?** C'est la fonctionnalité la plus
   singulière du logiciel — « on a trouvé Plus Ultra via Madrid, que Google ne
   te montrait pas » — et la moins coûteuse en réseau. Elle mériterait peut-être
   d'être une page à elle seule plutôt qu'une étape invisible.

7. **Que fait-on des escales ?** La v1 n'enrichit que les vols directs, donc
   une offre avec escale n'a pas de prix réservable. Faut-il les afficher
   quand même, les masquer, ou implémenter la couture vers le JSON embarqué
   décrite dans `docs/superpowers/2026-10-08-booking-panel-suivi.md` ?

---

## Annexe — fichiers par responsabilité

| Fichier | Rôle |
|---|---|
| `main.py` | orchestration, 6 points d'entrée, câblage |
| `config.py` | toutes les constantes de réglage |
| `models.py` | `FlightOffer` + persistance CSV |
| `utils.py` | `calculate_score`, `compute_baggage_penalty`, parseurs de format |
| `fast_flights_patch.py` | 4 monkey-patches sur `fast-flights` |
| `cache.py` | les trois caches disque |
| `prefilter.py` | validité des routes, zones chaudes |
| `aggregator.py` | filtrage, déduplication, tri |
| `reporting.py` | toutes les tables Rich |
| `scrapers/wiki_network.py` | acquisition Wikipédia / Wikidata |
| `scrapers/hub_discovery.py` | décision sur les hubs |
| `scrapers/calendar_picker_scraper.py` | RPC `GetCalendarGrid` |
| `scrapers/fast_flights_scraper.py` | recherche aller-retour ciblée |
| `scrapers/self_transfer_builder.py` | 3 passes de combinaison |
| `scrapers/booking_panel.py` | acquisition du panneau, encodeur `tfs` |
| `scrapers/booking_enrichment.py` | décision d'enrichissement |

Le motif récurrent : **acquisition et décision séparées**. `wiki_network` /
`hub_discovery`, puis `booking_panel` / `booking_enrichment`. Les modules
d'acquisition touchent le réseau et ne décident rien ; les modules de décision
sont purs et testables. C'est la frontière à respecter si une interface vient
s'y greffer.
