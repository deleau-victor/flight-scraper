# Tarifs OTA du panneau — cause, éliminations et arbitrages

Extrait du registre d'exécution. Objet : le panneau de réservation ne rendait
que 4 vendeurs là où la page affichait 13, dont les meilleurs tarifs OTA —
c'est-à-dire précisément ce que le scraper existe pour trouver. Journée du
2026-10-10, quatre commits sur `fix/return-rows-dropped`.

## La cause, mesurée

Le nombre de vendeurs dépend d'une **interaction** entre deux facteurs. Aucun
des deux ne suffit seul.

| session Google | `navigator.webdriver` | vendeurs | meilleur prix       |
| -------------- | --------------------- | -------- | ------------------- |
| oui            | `True` (geckodriver)  | 4        | 571 €               |
| non            | `False` (stealth)     | 4        | 571 €               |
| **oui**        | **`False`** (stealth) | **13**   | **471 €** (eDreams) |

La configuration qui rend le panneau complet, et c'est la seule mesurée qui le
fasse : Playwright **firefox** + `launch_persistent_context` sur un profil
portant une session + **`playwright-stealth` appliqué au contexte** +
`hl=en-US`. Fonctionne en headless, donc sans serveur X — vérifié
explicitement, parce qu'un besoin de `Xvfb` aurait changé l'image du
conteneur pour le déploiement k3s.

Les neuf vendeurs manquants ne sont pas des doublons : le moins cher était
**100 € sous** le meilleur que nous voyions.

## L'erreur de méthode, à ne pas refaire

Huit hypothèses ont été éliminées une à une avant de trouver, et la plupart de
ces éliminations étaient **structurellement incapables** de conclure : elles
ont été mesurées **déconnecté**, régime où la sortie vaut 4 quoi qu'on fasse.
Un facteur ne peut être testé que là où les autres laissent la sortie libre de
varier. `navigator.webdriver` a ainsi été déclaré sans effet sur la foi d'une
comparaison stealth on/off faite hors session — alors qu'il était la moitié de
la réponse.

Deuxième travers, de la même famille : l'hypothèse correcte (la session) a été
tenue pour **morte** pendant une heure sur la foi d'un « je vois 471 € même en
navigation privée » qui était une impression visuelle. Le compteur
`querySelectorAll().length`, lui, rendait 4 en navigation privée. Une
observation qui **élimine** une piste mérite plus de rigueur qu'une
observation qui la suggère : elle supprime du travail futur, donc rien dans
les mesures suivantes ne peut la rouvrir.

Troisième travers, deux fois : conclure de la présence d'une **sous-chaîne**
dans un document de 1,9 Mo. `AnvSgb` y apparaît deux fois alors que l'élément
n'existe pas (règles CSS) ; `"471" in html` est vrai sur des pages qui
n'affichent aucun prix à 471 €. Seuls les compteurs d'éléments valent. C'est
la même faute que `_DOM_LAYOVER_RE`, déjà consignée.

## Éliminé par la mesure — ne pas refaire

Sous réserve du premier point ci-dessus : ces mesures ont été prises
déconnecté, donc elles établissent « sans effet **en l'absence de session** »,
ce qui suffit à les écarter comme explication unique mais pas à les écarter
comme co-facteurs.

- **Paramètres d'URL** — `tfu`, `hl=fr`/`en-US`, `curr`, `gl` : quatre
  combinaisons dont l'URL exacte du navigateur de l'utilisateur. Toutes 4.
- **Moteur** — Chromium et Firefox rendent le même document, les 32 mêmes prix.
- **Build** — Firefox système 151.0.2 via geckodriver : 4 lignes. Le build
  n'explique rien.
- **Version annoncée** — UA forcé en Firefox 140 / 151 / 152 : 4 lignes.
- **Consentement** — bannière réellement acceptée, cookies frais dont un
  `__Secure-BUCKET` : 4 lignes.
- **Viewport** — 1280×720, 1920×1080, 2560×1440, et en visible : 4 lignes.
- **Extensions** — mode de dépannage Firefox : toujours 13 lignes côté
  utilisateur. Ce ne sont pas elles.
- **Préférences** — diff des deux `prefs.js` (287 contre 176) : rien de
  pertinent, que du télémétrique, du Widevine et du nettoyage d'historique.
- **Attente** — 43 s de sondage à 1 Hz : les compteurs ne bougent plus après 7 s.
- **Expansion** — déplier tous les `aria-expanded=false` ajoute 5 Ko de
  balisage et **aucun** prix.

## Livré

- **`8fa54ca`** — `PANEL_READY` et `parse_booking_options` n'exigent plus
  l'ancêtre `div.UUyzUc`. Google sert la même classe de ligne (`div.gN1nAc`)
  sous des parents différents : `div.UUyzUc` sur le gabarit pauvre, `.AnvSgb`
  et `.VUq8W` sur le riche, où `querySelector("div.UUyzUc")` rend `null`.
  Avant ce correctif, le gabarit riche faisait **expirer l'attente** sur une
  page complète — échec présenté comme `panel:exception:TimeoutError`, donc
  comme une panne réseau — puis rendait 0 option. Le parseur lit désormais
  tout le document, donc les deux blocs.
- **`66aae27`** — `PANEL_WAIT_MS = 12000` et rattrapage par `reload()`.
  Mesuré sur 16 passes et 4 routes : quand le panneau arrive il arrive en
  1,0 à 6,4 s ; **31 % des réponses** (5/16) sont servies sans sa charge
  utile, reconnaissables à leur taille (1,73-1,75 Mo contre 1,83-1,93 Mo,
  sans recouvrement). Ce n'est pas un rendu lent : deux passes laissées à
  40 s n'ont rien rendu. Un `reload()` répare en ~4 s là où le code
  précédent laissait l'exception détruire tout le navigateur.
- **Transport** — Firefox + profil persistant + stealth, avec deux drapeaux
  d'avertissement distincts (`profil:absent`, `profil:introuvable`) et
  `_choisir_profil` extrait pour être testable, `fetch_html_async` étant
  toujours remplacé par l'injection `fetch=`.

### Décision prise : dégrader en l'annonçant, plutôt qu'échouer

Sans profil, le transport scrape en anonyme et **le dit** (`profil:absent`),
au lieu de lever. Motif : le scraper doit rester utilisable sans session, et
la dégradation est invisible autrement — le panneau est bien formé, les prix
lus sont justes, rien ne lève. C'est le même raisonnement que les sept autres
drapeaux du module. À rouvrir si l'usage montre que l'avertissement se perd
dans le bruit.

### Décision prise : la copie du profil reste hors du code

Le transport ne reçoit qu'un **chemin** via `FLIGHT_SCRAPER_FIREFOX_PROFILE`.
Il ne lit jamais `cookies.sqlite`. Trois raisons : copier un profil en cours
d'utilisation est intrinsèquement racé ; un profil porte une session vivante
et n'a rien à faire dans l'arbre de travail ; et la préparation est un geste
rare, pas une étape de chaque passe.

### Décision prise par le propriétaire : lire les deux blocs

Le panneau riche porte deux blocs (5 + 8 lignes). Les deux sont retenus, parce
que le second contient des OTAs aux prix voisins du meilleur mais à la
réputation différente — un arbitrage qui appartient à l'utilisateur. I4 est
préservé : son invariant porte sur la **cohérence** des portées du parseur et
du recompte, pas sur leur étendue, et les deux emploient désormais le même
sélecteur à la lettre.

## Non implémenté, demande une décision

- **Fraîcheur du profil.** Quand Google fera tourner les cookies, le panneau
  retombera à 4 vendeurs **sans rien dire** — ni exception, ni drapeau, le
  profil existant toujours. Seul le nombre de vendeurs trahirait la panne.
  `google_session.py --check` sait déjà faire cette vérification, à ceci près
  qu'il lui manque l'assertion de login écrite ce soir : visiter
  `myaccount.google.com` et regarder si l'URL finale contient
  `accounts.google.com`. Son `VENDEURS_ANONYME = 4` est par ailleurs **non
  fiable** comme référence, voir ci-dessous.
- **`VENDEURS_ANONYME = 4` est un tirage au sort.** Le nombre de lignes varie
  d'une réponse à l'autre — 3, 4, 10 et 13 observés, stables à l'intérieur
  d'un même chargement. Une constante calibrée sur une seule observation d'une
  quantité non déterministe ne peut pas servir de verdict, et c'est elle qui a
  fait conclure à tort « la session n'apporte RIEN ».
- **Portée multi-utilisateurs.** Le transport dépend d'un profil Firefox
  authentifié, ce qui ne se transpose pas à l'interface web prévue. Décision à
  prendre : session de service unique, session par utilisateur, ou panneau
  dégradé assumé pour l'interface — avec ce que chacune implique côté
  conditions d'utilisation. À brainstormer, pas à trancher en passant.
- **`google_session.py` n'est pas commité**, le classifieur de permissions
  refusant d'indexer ce fichier. Il porte en outre un vrai bug : l'`expiry`
  de Firefox est en **millisecondes** et est traité comme des secondes, donc
  toutes les dates tombent dans la branche « au-delà de 2038 » et sont
  écrêtées. Sans effet sur les requêtes — une date d'expiration n'est jamais
  transmise au serveur — mais faux.

## Mineures connues, non bloquantes

- **Deux verrous de locale dormants.** Le gabarit riche en `hl=fr` rend
  « Réserver avec eDreams » et « 471 € » / « 1 122 € » (espace insécable).
  `_VENDOR_LABEL_RE` exige `^Book with ` et `_PRICE_RE` le symbole devant :
  sur une page fr, le parseur rendrait **0 option** sur un panneau
  parfaitement lisible. Dormant parce qu'on interroge en `hl=en-US`, où les
  deux motifs conviennent tels quels. Étendre `_PRICE_RE` demanderait de
  revoir deux tests de retour qui exploitent sa limitation fr pour fabriquer
  un prix illisible — leurs intentions survivent, leurs montages non.
- **La ligne eSky.** Le gabarit riche porte une ligne
  « Book with eSkySeparate tickets booked together », le libellé self-transfer
  étant collé au nom du vendeur. `_VENDOR_LABEL_RE` en fera un nom aberrant et
  le prix sera probablement illisible, donc la ligne sera écartée — mais
  **nommée**, par le `panel:rows-dropped` construit le matin même. C'est le cas
  pour lequel il existe. À noter que Google nomme ainsi explicitement le
  self-transfer, et seulement sur ce gabarit : c'est une source de données que
  le travail sur Plus Ultra n'avait jamais vue.
- **Trois sous-projets différés** restent ouverts : découpe de
  `booking_panel.py` (~1500 lignes) en `segment_index.py` et
  `offer_links.py`, suppression de la double analyse de chaque réponse, et le
  biais de classement quand une offre non enrichie garde son prix affiché.

## Outils ajoutés à la machine, hors dépôt

`playwright install firefox` (148.0.2), `selenium` dans le venv, et
`geckodriver` 0.37.1 dans le répertoire de travail temporaire. Seul le premier
est utilisé par le code livré ; les deux autres ont servi à établir que le
build n'était pas la cause, et peuvent être retirés.
