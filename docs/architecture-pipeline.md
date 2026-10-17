# Comment ce logiciel fonctionne

Document de travail pour concevoir une interface. Il décrit le pipeline tel
qu'il est, pas tel qu'il devrait être — les chiffres marqués **mesuré** viennent
d'exécutions réelles, ceux marqués _estimé_ d'un calcul sur les constantes de
`config.py`.

---

## 1. Les six points d'entrée

Une interface devra choisir lesquels exposer. Ils ne coûtent pas la même chose.

| Commande               | Ce qu'elle fait                                             | Réseau     | Durée                |
| ---------------------- | ----------------------------------------------------------- | ---------- | -------------------- |
| `main.py`              | Tout : Phase 1 → 2 → 3 → 4 → classement                     | Lourd      | _~15-30 min à froid_ |
| `--google-only`        | Phases 1, 2, 4. Self-transfer rechargé du CSV               | Moyen      | _~5-8 min_           |
| `--self-transfer-only` | Phase 3 et 4. Google rechargé du CSV                        | Lourd      | _~10-20 min_         |
| `--from-csv`           | Recharge les deux CSV, refiltre, reclasse. **Aucun réseau** | Nul        | < 1 s                |
| `--calendar-only`      | Phase 1 seule, affiche la matrice de prix                   | Léger      | _~20-60 s_           |
| `--legacy`             | Saute Phase 1, scrape toutes les combinaisons directement   | Très lourd | _heures_             |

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

**Pour l'interface.** C'est la matrice qu'un utilisateur veut _voir_ : une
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
        Note over FS: calcule `segments` via outbound_segments_field :<br/>aujourd'hui tronqué au 1er segment (§14.4)
    end
    FS-->>M: FlightOffer[]
```

**Pour l'interface.** C'est l'étape qui domine la durée d'un run. _Estimé_ :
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
dit _exactement_ combien de requêtes seront nécessaires **avant** d'en lancer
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
    Note over BE: PLUS DE COUPE : toute offre qui concourt au classement<br/>est enrichie, sinon on la classe sur un prix qu'on sait faux

    loop par offre, 4 workers max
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
    BE->>BE: capturer_pour_url → liens_ota (additif, jamais bloquant)
    BE-->>M: (offres enrichies seulement, avertissements)
```

**Mesuré en vrai** : un `tfs` de contrôle rend 4 vendeurs — Plus Ultra 756 €,
lastminute 647 €, Logitravel 681 €, Gotogate 701 €.

**Coût** : 2 fetchs par aller-retour, 4 par self-transfer. _Estimé_ : 25
finalistes × 2 × (20 s + temporisation) ÷ 4 workers ≈ **4-5 minutes**.

**Pour l'interface.** C'est ici que vit la fonctionnalité « choisis ton
agence » : `booking_options` sérialise la liste complète des vendeurs avec leurs
prix. C'est le champ que l'interface affichera à l'utilisateur pour réserver.

⚠️ **Deux choses à savoir.** Aujourd'hui, seules les offres **sans escale**
obtiennent un prix réservable — non pas parce que Google l'interdirait, mais
parce que notre extraction ne lit qu'une source qui ne porte qu'un segment par
tronçon. Le format `tfs` accepte les correspondances et `build_tfs()` sait déjà
les encoder ; il manque la lecture de la chaîne complète. C'est le chantier
décrit en §14.4, item 1.

Et la liste de vendeurs dépend de la session : 4 en anonyme contre 13 en session
connectée. Le minimum a coïncidé 3 fois sur 3, mais le prix capturé doit être
présenté comme une **borne supérieure** du prix atteignable, jamais comme une
promesse.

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
  ajoutée du logiciel : il doit être _visible_, pas masqué.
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

| Cache                 | TTL      | Clé                    | Pourquoi ce TTL                                       |
| --------------------- | -------- | ---------------------- | ----------------------------------------------------- |
| `calendar/`           | 24 h     | route + date d'ancrage | les prix bougent dans la journée                      |
| `round_trip/`         | 24 h     | route + les deux dates | idem                                                  |
| `one_way/`            | 24 h     | route + date           | idem                                                  |
| `route_validity.json` | 7 jours  | paire de routes        | une route n'apparaît pas en un jour                   |
| `hub_discovery.json`  | 30 jours | aéroports d'arrivée    | « un réseau aérien bouge en semaines, pas en heures » |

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

| Tag                        | Ce qui s'est passé                         | Ce que l'utilisateur doit comprendre |
| -------------------------- | ------------------------------------------ | ------------------------------------ |
| `not-pinnable`             | l'offre a une escale                       | extraction incomplète, chantier en cours |
| `return-segments:empty`    | la page des retours n'a rien d'exploitable | réessayer plus tard                  |
| `return-segments:mismatch` | le retour a une escale                     | idem — même cause, même chantier     |
| `pin:exception:<Type>`     | l'épinglage a levé                         | réseau                               |
| `panel:no-vendors`         | panneau rendu mais vide                    | le DOM Google a peut-être changé     |
| `panel:rows-dropped:k/n`   | une ligne vendeur perdue                   | le prix peut être trop haut          |
| `panel:exception:<Type>`   | le fetch du panneau a levé                 | réseau, throttling, ou schéma        |
| `offer:exception:<Type>`   | **bug de code**                            | à remonter au développeur            |
| `partial:k/n`              | billets partiellement lus                  | prix affiché conservé, honnête       |
| `baggage-unknown`          | formulation de bagage inconnue             | aucune pénalité appliquée            |
| `price-above-displayed`    | réservable > affiché                       | autre itinéraire, ou CSV périmé      |
| `price-implausible`        | remise > 40 %                              | itinéraire douteux, ou CSV périmé    |
| `chaine:ambigue`           | deux chaînes partagent leur premier segment| escales illisibles : on refuse de deviner |
| `panneau:appauvri`         | gabarit à 4 vendeurs après N tentatives    | tirage à ~20 % ; ne soupçonner la session que si le compte approche les lectures demandées |
| `lien:irrecuperable`       | aucun lien vendeur capturé pour cette offre| l'offre garde prix et classement : un lien est additif |

**Pour l'interface.** Ce n'est pas une liste de logs à cacher dans une console.
Trois familles méritent trois traitements :

- **Limites assumées** (`not-pinnable`, `return-segments:mismatch`) → une note
  discrète sur l'offre : « prix réservable non vérifiable : vol avec escale ».
- **Incidents transitoires** (`*:exception`, `panel:no-vendors`) → un bandeau
  « N offres n'ont pas pu être vérifiées », avec un bouton réessayer.
- **`offer:exception`** → c'est un bug. Il devrait remonter au développeur avec
  sa trace, pas à l'utilisateur.

---
## 14. L'interface telle que tu la décris

Trois écrans. L'utilisateur pose ses contraintes, attend, reçoit des vols
réservables. Tout le reste de ce document est de la plomberie qu'il ne doit
jamais voir.

```mermaid
sequenceDiagram
    autonumber
    actor U as Utilisateur
    participant UI as Interface
    participant API as API
    participant Q as File globale
    participant P as Pipeline
    participant DB as Base

    U->>UI: pose ses contraintes
    UI->>API: POST /scans
    API->>P: passe 1 — compter, sans réseau
    P-->>API: « 184 recherches, ≈ 12 min »
    API-->>UI: estimation
    U->>UI: confirme
    UI->>Q: mettre en file
    Note over Q: 1 scan à la fois, globalement
    Q->>P: exécuter
    loop pendant l'exécution
        P-->>UI: étape atteinte (pas de pourcentage)
    end
    P->>DB: offres enrichies + avertissements
    P-->>UI: terminé
    U->>UI: consulte les résultats
    UI->>API: GET /scans/:id/offers
    API->>DB: lire
    DB-->>UI: offres classées + OTA par offre
    U->>UI: choisit une offre
    UI-->>U: lien de réservation
```

### 14.1 Écran 1 — le paramétrage

Chaque question se traduit en constantes de `config.py`. L'utilisateur ne voit
jamais les noms de gauche.

| Question posée à l'utilisateur | Constantes visées | Défaut à retenir |
| --- | --- | --- |
| « Je part(irais) de » | `DEPARTURE_AIRPORTS` | ses aéroports proches, multi-sélection |
| « Pour aller à » | `ARRIVAL_AIRPORTS` | une ville, pas un aéroport — résoudre en IATA |
| « Entre le … et le … » | `START_DATE`, `END_DATE` | ⚠️ voir ci-dessous |
| « Pour … nuits, à ± … près » | `TRIP_DURATIONS` | une durée centrale + une tolérance |
| « Jours de départ / retour » | `ALLOWED_*_WEEKDAYS` | ⚠️ **tous les jours** par défaut |
| « J'emporte » | `BAGGAGE_REQUIREMENT` | cabine seule / cabine + soute |
| « Budget maximum » | `MAX_PRICE` | facultatif |
| « Durée de vol maximum » | `MAX_DURATION_HOURS` | facultatif |
| « Accepter de racheter un billet à l'escale ? » | self-transfer on/off | **oui** — c'est là qu'est la valeur |

⚠️ **Deux pièges qui nous ont coûté deux exécutions à blanc aujourd'hui**, et
qu'une interface doit absorber plutôt que transmettre :

**`END_DATE` ne veut pas dire la même chose dans les deux chemins de code.** Le
chemin calendaire borne le **retour** (`date_retour <= END_DATE`), le chemin
legacy borne le **départ**. Une fenêtre « du 28 avril au 21 mai » lue comme une
borne de retour ne peut contenir aucun séjour de 21 nuits : il faut partir au
plus tard le 30 avril, et les retours atteignables tombent alors en dehors des
jours autorisés. Résultat : zéro combinaison, deux fois. **L'interface devrait
demander « je pars autour du … » + « je reste … nuits »** et calculer les bornes
elle-même, au lieu d'exposer une fenêtre dont la sémantique est ambiguë.

**Les jours autorisés par défaut doivent être les sept.** La config livrée
n'autorise que jeudi-vendredi-samedi au départ, ce qui rendait invisible un
trajet partant un mercredi — alors que la cellule existait chez Google à 891 €.
Un filtre de jours est une optimisation d'expert, pas un défaut raisonnable.

### 14.2 Écran 2 — l'attente

Le scan dure des minutes. Ce qu'il faut montrer, et ce qu'il faut taire.

**Montrer** l'étape atteinte en langage d'utilisateur :

> Recherche des aéroports de correspondance intéressants…
> Repérage des périodes où cette route a des vols…
> Comparaison des dates…
> Construction de correspondances alternatives…
> Vérification des prix chez les agences…

**Ne pas montrer** un pourcentage. Le pipeline ne sait pas combien de temps il
reste : les durées dépendent du cache, des retries, et de l'humeur de Google.
Une barre qui stagne à 80 % est pire qu'une liste d'étapes qui avance.

**Montrer l'estimation AVANT de lancer.** La passe 1 du self-transfer compte
les requêtes nécessaires sans en émettre aucune. C'est un vrai cadeau : « ce
scan demandera 184 recherches, environ 12 minutes » permet à l'utilisateur de
réduire ses critères avant d'attendre pour rien.

### 14.3 Écran 3 — le résultat

C'est l'écran qui compte. Anatomie d'une offre, champ par champ :

```
┌──────────────────────────────────────────────────────────────┐
│  ① 1 130 €   CDG → LIM   28 avr → 21 mai   23 nuits          │ prix_total
│                                                               │ from/to_airport
│  Vueling + Plus Ultra · 1 escale à Madrid · 20 h 05           │ compagnies
│  🔀 Correspondance à racheter — 2 billets séparés             │ escale, duree_fmt
│  🧳 Soute incluse                                             │ self_transfer
│                                                               │ baggage_penalty
│  ─ Réserver à partir de 975 € ─────────────────────────────── │
│    lastminute.com      975 €   ← le moins cher                │ booking_options
│    Mytrip              982 €                                  │
│    Gotogate            991 €                                  │
│    Plus Ultra        1 046 €   (la compagnie)                 │
│                                                               │
│  ▸ Détail des 2 billets                                       │ legs_detail
│    CDG → MAD  Vueling 8061  06 h 55 → 08 h 50     118 €       │
│    MAD → LIM  Plus Ultra 301  11 h 00 → 16 h 10   857 €       │
│                                                               │
│  + 155 € d'acheminement (train vers CDG, taxi depuis LIM)     │ transport_cost
└──────────────────────────────────────────────────────────────┘
```

Le champ qui porte ta fonctionnalité phare est **`booking_options`**, sérialisé
`*Plus Ultra:1046;lastminute.com:975;Mytrip:982`. L'astérisque marque la ligne
de la compagnie. `scrapers/booking_panel.parse_booking_options_field()` le relit
en objets — l'interface n'a pas à parser à la main.

**Ce qu'il ne faut PAS mettre sur cet écran** : la matrice calendaire, les noms
de hubs découverts, les treize tags d'avertissement, le score et ses sept
termes, l'état du cache. Rien de tout ça n'aide à choisir un vol.

Une exception qui mérite d'être racontée : quand une offre vient du
self-transfer, le fait que **Google ne proposait pas cette combinaison** est un
argument de vente. Pas « hub découvert via Wikidata », mais « nous avons trouvé
Plus Ultra via Madrid, que les comparateurs ne vous montraient pas ».

### 14.4 Les cinq manques à combler pour cette interface

Par ordre de gravité pour ton objectif. Le premier a été mal décrit dans une
version antérieure de ce document — la correction est ci-dessous.

**1. Les prix d'agence sur les correspondances — FAIT.** C'était le manque le
plus grave, et il est levé. Son histoire vaut d'être gardée : j'ai d'abord
décrit la limite comme un mur côté Google, ce qui était faux — une URL de
réservation réelle prouvait que le `tfs` accepte plusieurs segments par
tronçon. La limite était dans notre EXTRACTION, et `build_tfs()` comme
`is_pinnable()` savaient déjà faire leur part.

Les quatre points qui bloquaient sont levés, et l'inconnu du code-share est
tranché : `sg[22]` porte le vol **tel que Google le nomme pour le `tfs`** — il
mêle les conventions commerciale et opérante d'un segment à l'autre
(`CDG-AMS AF1340` puis `AMS-LIM KL743`).

`sg[15]` porte, lui, le transporteur **OPÉRANT** : `[['LL','5161',None,'LEVEL']]`
sur un `CDG-BCN VY8061` commercialisé par Vueling, et `None` quand l'opérant est
le commercial. Une version antérieure de ce document le décrivait comme « la
liste des numéros marketing/code-share, ignorée » — c'est l'inverse. Ce qu'il
faut envoyer dans le `tfs` reste `sg[22]`, mais parce que c'est le vol tel que
Google le nomme, pas parce que `sg[15]` serait du bruit.

La chaîne se lit dans le blob `AF_initDataCallback` `key:'ds:1'`, à l'aller
comme au retour.

Vérifié par un run `main.py` ininterrompu sur CDG→LIM : **3 offres enrichies
sur 3**, dont un prix d'agence sur une correspondance.

| Chaîne aller | Réservable | Vendeur |
| --- | --- | --- |
| `CDG-YUL AC871 + YUL-LIM AC88` | 733 € | Air Canada |
| `CDG-BOG AV55 + BOG-LIM AV51` | 945 € | Justfly.com |

Ce qui reste à savoir pour l'interface, et qui n'est pas un manque mais une
propriété : une offre dont la chaîne n'apparaît pas dans le blob n'est **pas**
enrichie. `is_pinnable` refuse, et c'est lui la garantie de correction — jamais
un prix attribué au mauvais itinéraire. L'interface doit donc traiter « sans
prix d'agence » comme un état normal et durable, pas transitoire (cf. question
3 de la section 15).

**2. Il n'y a pas de lien par vendeur.** Vérifié sur la fixture : les lignes du
panneau portent des `<button jsname="LgbsSe">`, aucun `href`. Google fait la
redirection au clic côté client. On peut donc afficher « lastminute.com, 975 € »
mais pas y envoyer l'utilisateur directement. Le lien réalisable est celui vers
**la page de réservation Google**, où il choisira son agence — reconstructible
depuis `segments` via `build_tfs()` puis `booking_url()`.

**3. `booking_url` n'est jamais peuplé.** Le champ existe sur `FlightOffer`,
codé en dur à `""`. Or `segments` contient tout ce qu'il faut pour le
reconstruire. C'est quelques lignes, et ça donne un lien cliquable par offre —
le minimum pour que l'écran de résultat soit actionnable.

**4. `baggage_detail` n'a pas de parseur inverse.** Contrairement à
`booking_options`, il faudra le parser à la main contre une convention tenue par
deux littéraux de chaîne dans des modules différents.

**5. Les fichiers d'état sont globaux.** `route_validity.json`,
`hub_discovery.json` et les trois caches ne sont pas cloisonnés. **Constaté
aujourd'hui** : un scan restreint à une route a réécrit `route_validity.json` et
effacé la validité des quatorze autres. En multi-utilisateur, c'est à cloisonner
par scan ou à fusionner au lieu d'écraser.

### 14.5 Les contraintes dures

1. **Rien n'est instantané.** Un scan complet est de l'ordre de la dizaine de
   minutes. File de jobs, résultat persisté, notification. Pas de
   requête/réponse.
2. **On ne peut pas accélérer en parallélisant.** `PARALLEL_WORKERS = 4` et la
   temporisation de 1-3 s existent parce que Google bloque au-delà. Dix
   utilisateurs lançant de vrais scans se bloqueraient mutuellement : il faut
   une file **globale**, pas une file par utilisateur. C'est la contrainte qui
   limite le plus la montée en charge.
3. **L'échec partiel est le cas normal.** Treize tags existent parce que treize
   choses peuvent mal tourner. Une offre sans prix d'agence n'est pas un bug :
   l'interface doit l'afficher quand même, sans sa liste d'OTA.
4. **Le cache rend le mode démo honnête.** Un visiteur non authentifié peut
   recevoir un scan réel déjà collecté — vraies données, zéro requête Google.

### 14.6 Esquisse d'architecture

```mermaid
flowchart TB
    subgraph nav["Navigateur"]
        F["Formulaire de contraintes"]
        A["Attente — étapes"]
        R["Résultats — offres + OTA"]
    end
    subgraph api["API"]
        REST["REST"]
        SSE["SSE / WebSocket"]
    end
    subgraph back["Arrière-plan"]
        EST["Estimation — passe 1, sans réseau"]
        Q["File GLOBALE, 1 scan à la fois"]
        W["Worker — le pipeline actuel"]
    end
    subgraph pers["Persistance"]
        DB[("Scans + offres, par utilisateur")]
        CACHE[("Caches — à cloisonner")]
    end

    F --> REST --> EST --> F
    F -->|confirme| REST --> Q --> W
    W -.-> SSE --> A
    W --> DB
    W <--> CACHE
    R --> REST --> DB
```

---

## 15. Questions ouvertes

Ce qui ne se tranche pas en lisant le code.

1. **Mettre les offres self-transfer en avant ?** C'est là que les prix
   d'agence existent, et c'est la singularité du produit. Mais c'est aussi la
   formule la plus engageante pour l'utilisateur : deux billets séparés, pas de
   protection en cas de retard. Comment présenter ce risque sans l'enterrer ni
   effrayer ?

2. ~~**Quand implémenter l'extraction complète des segments ?**~~ **Tranché —
   fait.** Les prix d'agence apparaissent maintenant sur les correspondances
   (cf. 14.4, item 1). Ce qui reste ouvert à la place, et qui compte pour
   l'interface : **faut-il persister les segments du RETOUR ?** Aujourd'hui le
   champ `segments` d'un aller-retour ne porte que l'aller — le retour est
   résolu pendant l'enrichissement puis jeté. Conséquence directe sur l'écran
   de résultat : le lien reconstructible mène à la page de résultats avec
   l'aller épinglé, pas à la page de réservation finale. Les persister est
   peu coûteux et rendrait le lien exact.

3. **Que fait l'interface d'une offre sans prix d'agence ?** La masquer trahit
   le classement. L'afficher sans liste d'OTA demande d'expliquer pourquoi — et
   « Google n'expose qu'un segment par tronçon » n'est pas une explication
   d'utilisateur.

4. **Le mode démo sert-il le dernier scan réel, ou un jeu figé ?** Le dernier
   scan impressionne mais varie ; un jeu figé se raconte mieux et ne casse pas.

5. **Les caches sont-ils partagés ou cloisonnés ?** Partagés, deux utilisateurs
   cherchant la même route se rendent service. Cloisonnés, aucun ne corrompt
   l'état de l'autre. Le préfiltre écrasé penche pour le cloisonnement — ou
   pour une fusion.

6. **Un scan, c'est quoi pour l'utilisateur ?** Le pipeline pense en listes
   d'aéroports et fenêtres globales. « Je cherche un vol pour Lima en avril »
   n'a pas la même forme. C'est la question dont découle tout le formulaire.

---
## Annexe — fichiers par responsabilité

| Fichier                               | Rôle                                                             |
| ------------------------------------- | ---------------------------------------------------------------- |
| `main.py`                             | orchestration, 6 points d'entrée, câblage                        |
| `config.py`                           | toutes les constantes de réglage                                 |
| `models.py`                           | `FlightOffer` + persistance CSV                                  |
| `utils.py`                            | `calculate_score`, `compute_baggage_penalty`, parseurs de format |
| `fast_flights_patch.py`               | 4 monkey-patches sur `fast-flights`                              |
| `cache.py`                            | les trois caches disque                                          |
| `prefilter.py`                        | validité des routes, zones chaudes                               |
| `aggregator.py`                       | filtrage, déduplication, tri                                     |
| `reporting.py`                        | toutes les tables Rich                                           |
| `scrapers/wiki_network.py`            | acquisition Wikipédia / Wikidata                                 |
| `scrapers/hub_discovery.py`           | décision sur les hubs                                            |
| `scrapers/calendar_picker_scraper.py` | RPC `GetCalendarGrid`                                            |
| `scrapers/fast_flights_scraper.py`    | recherche aller-retour ciblée                                    |
| `scrapers/self_transfer_builder.py`   | 3 passes de combinaison                                          |
| `scrapers/booking_panel.py`           | acquisition du panneau, encodeur `tfs`                           |
| `scrapers/booking_enrichment.py`      | décision d'enrichissement                                        |

Le motif récurrent : **acquisition et décision séparées**. `wiki_network` /
`hub_discovery`, puis `booking_panel` / `booking_enrichment`. Les modules
d'acquisition touchent le réseau et ne décident rien ; les modules de décision
sont purs et testables. C'est la frontière à respecter si une interface vient
s'y greffer.
