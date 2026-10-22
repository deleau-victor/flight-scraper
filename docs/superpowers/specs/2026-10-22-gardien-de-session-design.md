# Le gardien de session — conception

*2026-10-22. Sous-projet issu du run de mesures du 2026-10-21, hors des douze
tâches du plan « prix OTA dès la recherche ».*

## Intention

Trois faits mesurés, dans l'ordre où ils ont été établis.

**1. La session Google du profil meurt.** Le 2026-10-21, des cookies copiés à
11h54 donnaient `EXPIRÉE` à la sonde de 18h47. (Mesure confondue : les runs de
l'après-midi ont aussi consommé du volume, donc elle ne sépare pas le temps de
la charge. Voir « Comment on saura », qui fait de cette confusion un problème
résolu plutôt qu'une limite reconduite.)

**2. Aucun chargement de page authentifiée n'écrit dans un profil qui
survit.** `contexte_connecte` copie le profil dans un `TemporaryDirectory`,
travaille sur la copie, et la supprime en sortant. C'est vrai des recherches,
du panneau de réservation **et** des sondes de session.

**3. Firefox écrit 557 Ko pendant un seul chargement, et tout part à la
poubelle.** Mesuré le 2026-10-21 (`sonde_gardien.py`, qui espionne
`_copie_de_travail` pour saisir le chemin de la copie avant sa suppression) :

```
profil SOURCE avant       cookies.sqlite      2 097 152 o   somme cb253fb0b4ff
                          cookies.sqlite-wal          0 o
COPIE après UN chargement cookies.sqlite                    somme a29cc0f05903
                          cookies.sqlite-wal    557 496 o
```

**Ce que ces faits établissent, et ce qu'ils n'établissent pas.** Établi :
l'architecture rend le renouvellement *impossible par construction*, quoi que
Google envoie. Non établi : que ces 557 Ko *contiennent* le renouvellement de
session — une partie est du brassage de cookiejar ordinaire. L'hypothèse se
teste en conservant les écritures et en regardant si la session dépasse la
durée d'aujourd'hui.

**Pourquoi maintenant.** Le propriétaire veut des runs longs, qui attendent
les résultats des agences : les mesures du 2026-10-21 donnent ~100 € de remise
d'agence par chaîne self-transfer (aller-retour +12 €, long-courrier +59 €,
tronçon d'apport +41 €). Un run long est exactement le cas où une session
meurt en cours de route. Et la question posée explicitement était celle du
serveur : « quand on sera déployé sur serveur, je ne vais pas aller copier
toutes les 5 mn mon profil firefox ».

## Objectifs

1. **Le renouvellement devient possible** : tout chargement de page
   authentifiée fait par une sonde de session se fait sur un profil qui
   **survit** au chargement.
2. **Zéro chargement de page supplémentaire sur le chemin normal.** Le gardien
   n'est pas un nouveau mécanisme : ce sont les sondes de frontière qui
   existent déjà, à qui l'on cesse de jeter leur bénéfice. *Une* exception,
   assumée : un ressemis coûte une sonde de plus (voir « Le ressemis »).
   CORRECTION DU 2026-10-22, après la revue de branche : j'avais écrit
   « assumée et BORNÉE », et elle ne l'était pas. La condition de
   déclenchement — une session morte — est vraie à TOUTES les frontières
   d'un run dont la graine a expiré, donc le coût n'était pas « une sonde »
   mais jusqu'à quatorze, face à un budget de 250. Borne rétablie dans le
   code : on ne ressème pas depuis une graine inchangée qui a déjà échoué.
3. **Le profil de référence du propriétaire n'est plus jamais écrit.** Il
   devient une *graine*, en lecture seule. (Leçon du 2026-10-17 : le profil
   préparé était passé de 7 fichiers à 51 et de quelques Mo à 41.)
4. **Copier une fois, pas toutes les 5 minutes.** Sur un serveur, semer est un
   geste unique.
5. **La durée de vie de la session devient mesurable, et démêlée de la
   charge** : un journal de frontière porte l'heure *et* le nombre de
   chargements cumulés (voir « Le journal »).
6. **Un instantané déchiré devient impossible** : aucun worker ne copie le
   profil vivant pendant que le gardien l'a ouvert.

## Non-objectifs

- **Un battement périodique du gardien à l'intérieur d'une phase.** Les
  frontières ne coûtent rien ; un battement coûte des chargements, et son
  intervalle demanderait une demi-vie de session que le journal n'a pas encore
  mesurée. On mesure d'abord, on décide ensuite. Laissé dehors *nommément*,
  pour ne pas l'oublier. (`check_profil.py` devient de fait un battement
  manuel — voir « L'outil de vérification ».)
- **La connexion automatique au compte Google.** Écartée sur des motifs
  d'ingénierie : contrôles d'appareil, CAPTCHA, 2FA, signalement du compte —
  et il faudrait stocker le mot de passe, ce qui est strictement pire que de
  stocker des cookies.
- **Ne plus jamais copier.** Si Google révoque vraiment la session (changement
  de mot de passe, nouveau défi 2FA), ressemer reste un geste manuel. La
  promesse est « une fois », pas « jamais ».
- **Lire les dates d'expiration des cookies pour prouver le renouvellement
  directement.** Faisable et plus rapide que d'attendre, mais cela touche au
  stockage d'identifiants : voir les contraintes.
- **Deux runs simultanés sur un hôte.** Le profil vivant est un état mutable
  partagé par compte : un run à la fois. Le verrou fait *attendre* le second
  au lieu de le laisser corrompre — la panne sûre. Le sous-projet d'interface
  web, qui est multi-utilisateur, demandera un profil vivant par compte ;
  c'est une contrainte connue, pas une surprise à découvrir.
- **Toucher à `google_session.py`.** Ce module écrit un état que le scraper ne
  lit jamais. Il reste hors du sujet.

## Anti-objectifs

Ce qui ferait de ce projet un échec même en fonctionnant.

- **Un profil vivant qui porte une session morte alors que la graine en porte
  une vivante.** La fraîcheur du profil est déjà « le risque résiduel, et il
  est silencieux » (registre du 2026-10-10) ; elle a coûté un run entier le
  2026-10-17. Un gardien qui épingle une session morte en place aggraverait
  exactement ce risque.
- **Un `cookies.sqlite` déchiré.** C'est la panne que `copier_profil.py` a été
  écrit pour empêcher, et qui a faussé trois diagnostics le 2026-10-18.
- **Une suite verte qui ne prouve rien sur la graine.** « On n'écrit pas dans
  la graine » doit être un test de montage qui échoue si on y écrit, pas une
  affirmation relue à l'œil.
- **Un gardien qui annonce un renouvellement qu'il n'a pas constaté.** C'est
  l'erreur du faux certificat de la tâche 7 : une déclaration sans preuve
  positive. Le gardien dit ce qu'il observe — le verdict de session — et
  jamais « session renouvelée ».
- **Une fausse alarme `compagnie`.** `_noter_regime(COMPAGNIE)` n'imprime pas
  seulement : il appelle `prix.declarer_origine(COMPAGNIE)`, que les écrivains
  de cache lisent (24 h dans le cache de prix, `CACHE_TTL_HOURS`, et
  DÉFINITIVEMENT dans les CSV via `models.py` — vérifié le 2026-10-22 ;
  l'attribution initiale « 7 et 30 jours » était fausse, ces TTL sont ceux de
  la validité des routes et de la découverte de hubs, qui ne portent aucune
  origine de prix), et il incrémente `_basculements`, qui ne redescend jamais et
  fait refuser le certificat « agence sur tout le run » pour tout le reste du
  run. Déclarer `compagnie` pour un profil qu'on vient de remplacer, ou parce
  qu'un verrou était pris, étiquette le cache de prix pour 24 h et les CSV
  pour toujours. Toute
  décision de cette spec penche de ce côté-là.

## Contraintes

- Python 3.14, `uv`, pytest (`asyncio_mode = "auto"`), **aucune bibliothèque
  de doublure** : injection de transport et `monkeypatch`. Le test de mutation
  est l'étalon de preuve (restauration par `cp` + `cmp -s`, jamais
  `git checkout` ; `__pycache__` vidé avant et après chaque mutation).
- Le profil vivant porte des **cookies de session vivants** : hors du dépôt,
  mode `0700`, jamais versionné — mêmes règles que la graine.
- **Le classifieur de mode automatique refuse** le code qui lit ou copie
  `cookies.sqlite` (motifs « [Credential Exploration] » / « [Credential
  Materialization] »). L'implémentation n'a pas besoin de lire un cookie :
  `_copie_de_travail` copie un *répertoire*, et Firefox fait le reste. En
  revanche, toute étape de vérification qui lirait les **dates d'expiration**
  des cookies sort de ce que je peux faire sans permission explicite ; la
  section « Comment on saura » nomme donc une commande que le propriétaire
  lance lui-même.
- **Les sondes sont quatorze, et pas toutes synchrones.** Dix passent par
  `_controler_session`, qui appelle `asyncio.run` (`main.py` 96, 214, 234,
  484, 501, 530, 594, 692, 702, 712). **Quatre attendent
  `fast_flights_patch.controler_session` directement, à l'intérieur d'une
  boucle déjà en cours** (458, 460 dans `_run_phase1_then_phase2._phase1` ;
  557, 559 dans `main_calendar_only._go`). Conséquence directe : **la prise de
  verrou doit fonctionner depuis une boucle d'événements** — `to_thread`, ou
  non bloquante avec réessai — sans quoi un `flock` bloquant y figerait la
  boucle. Et l'argument « les sondes sont synchrones, donc aucun worker n'est
  vivant » ne couvre pas ces quatre-là : l'exclusivité se tient par le verrou,
  jamais par la convention.
- **Le Firefox de Playwright est le seul à ouvrir le profil vivant** ; celui du
  propriétaire ne l'ouvre jamais. C'est ce qui retire la panne de version
  (`compatibility.ini`, « This profile was last used with a newer version »)
  de la liste des risques.
- `raison_profil_inutilisable()` reste **l'unique source du diagnostic de
  précondition** et continue de juger la **graine** : c'est ce que le
  propriétaire contrôle et ce que le remède nomme. L'état du profil vivant est
  une autre question, à laquelle répond le verdict de frontière.

## La conception

Trois rôles de profil là où il y en a deux aujourd'hui.

| rôle | chemin | qui écrit | durée de vie |
|---|---|---|---|
| **graine** | `FLIGHT_SCRAPER_FIREFOX_PROFILE` | le propriétaire, par `copier_profil.py` | d'une connexion manuelle à la suivante |
| **profil vivant** | `FLIGHT_SCRAPER_LIVE_PROFILE`, défaut `~/.config/flight-scraper/profil-vivant` | le gardien (Firefox de Playwright) | tant que la session vit |
| **copie de travail** | un `TemporaryDirectory` | le worker | un contexte, puis supprimée |

Le trajet d'un run :

```
graine ──(semis)──> profil vivant ──(copie, verrou partagé)──> copie de travail ──> worker
                         ▲                                                          (supprimée)
                         └──(gardien : ouverture DIRECTE sous verrou exclusif,
                            page authentifiée, fermeture propre, élagage)
```

**Le gardien.** `controler_session(phase)` cesse de passer par
`contexte_connecte` (qui copie et jette) et ouvre le **profil vivant
directement**, sous verrou exclusif. Elle charge `myaccount.google.com` comme
aujourd'hui, juge la session comme aujourd'hui, et ferme proprement : Firefox
reporte alors ses écritures dans un répertoire qui reste. Diagnostic et
entretien deviennent le même geste — c'est ce qui rend le gardien gratuit.

**Le verrou.** Un `flock` sur un fichier de verrou : le gardien le prend en
**exclusif**, et toute copie du profil vivant le prend en **partagé**
(plusieurs workers copient simultanément sans se gêner). Ce n'est pas le
verrou de Firefox, qui ne protège que contre un second Firefox : il ne dit
rien à un lecteur qui copie un `cookies.sqlite` en cours d'écriture — la panne
du 2026-10-18. `_copie_de_travail` reste **générique** (« copie ce
répertoire ») ; c'est l'appelant qui, lorsque la source est le profil vivant,
le fait sous verrou partagé.

**Repli quand le verrou est pris — et seulement si le vivant est À JOUR.**
CORRECTION DU 2026-10-22, après la revue de branche : ce paragraphe disait, sans
condition, « le gardien sonde alors sur une copie jetable : le verdict reste
**vrai**, seul le renouvellement est perdu ». C'était faux dans les deux cas où
le vivant n'est pas à jour avec la graine (semis incomplet, ou graine plus
fraîche) : le repli laissait alors un vivant non semé — donc une phase entière
sans résultat, chaque recherche levant — et pouvait étiqueter `ota`
DÉFINITIVEMENT dans les CSV sur la foi d'une graine fraîche, pendant que les
workers copieraient un vivant plus ancien. Mesuré, les deux.
Donc : si le vivant est à jour, le gardien sonde sur une copie jetable, le
verdict reste vrai, seul le renouvellement est perdu, et une ligne le dit. S'il
ne l'est pas, la frontière **attend** l'exclusif — borné par la passe de l'autre
processus, ~48 s pour une sonde et jusqu'à ~78 s pour un `check_profil
--panneau`. Renoncer en déclarant `compagnie` serait une
fausse alarme — voir l'anti-objectif correspondant : des CSV étiquetés
« compagnie » pour toujours parce qu'un verrou était pris. `_sonder_session` conserve donc **deux chemins**, et
reste la couture de test que `test_bascule_regime`, `test_bilan_de_run` et
`test_certificat_regime` monkeypatchent.

**Le ressemis.** Il se place **avant** la notation du verdict, et il est suivi
d'une seconde sonde dont le résultat seul est noté :

```
sonder le vivant ─ vivant ─> noter ota
                 └─ mort ──> ressemer depuis la graine ─> re-sonder ─> noter le verdict final
```

Coût : une sonde de plus par graine nouvelle dont la session est morte, **ou
par retour à la vie** — un verdict vivant rouvre le droit au ressemis, de sorte
qu'une base déchirée plus tard dans le run se soigne encore (deux ressemis
depuis la même graine inchangée sont donc possibles, et épinglés). Et non une
par frontière : ressemer depuis une graine inchangée qui vient de
rendre un verdict mort ne peut structurellement rien soigner, et la répétition
coûterait jusqu'à quatorze chargements par run. Le prix de
l'ordre inverse serait une phase entière étiquetée `compagnie` dans le cache
de prix et dans les CSV, l'alarme et son remède imprimés pour un profil qu'on vient
justement de remplacer, et le certificat perdu pour tout le reste du run. Le
ressemis se déclenche sur un **verdict**, jamais sur une horloge : un ressemis
périodique écraserait les cookies renouvelés, c'est-à-dire le projet.

**Une graine plus fraîche gagne.** `copier_profil.py` écrit dans un `CIBLE`
codé en dur et ne touche pas au profil vivant : sans règle, le geste du
propriétaire (se reconnecter, fermer Firefox, recopier) resterait sans effet
tant que le vivant « passe ». Donc : le gardien compare la fraîcheur de la
graine à la génération du profil vivant, et **ressème quand la graine est plus
récente**, avant même de sonder. C'est un `stat`, pas un chargement. Un
mécanisme de fraîcheur plutôt qu'un drapeau dans `copier_profil.py`, parce
qu'une graine peut aussi arriver par `rsync` sur un serveur.

**L'outil de vérification.** `check_profil.py` juge désormais le **profil
vivant** — celui que le run utilise — et non plus la graine : un vert sur la
graine qui ne prédit pas la session du run serait exactement le piège
silencieux que le registre du 2026-10-10 nomme. Il l'ouvre **directement**,
sous verrou exclusif **non bloquant** : si un run tient le verrou, il se
rabat sur une copie et le dit, pour ne jamais geler les workers du run en
cours. Hors run, c'est donc une passe de gardien à la main — la réponse
pratique à « je ne vais pas aller copier toutes les 5 mn ». Son mode
`--panneau` s'exerce sur ce même profil vivant, donc le troisième facteur (le
bridage par volume) se mesure là où il agit.

### Décisions que je prends

- **Le profil vivant se range à côté de la graine**, dans
  `~/.config/flight-scraper/`, et non dans un répertoire d'état XDG : le
  propriétaire connaît et protège déjà ce répertoire (`0700`), et « efface et
  ressème » reste un seul chemin.
- **Le gardien vit dans `scrapers/transport_connecte.py`**, pas dans un
  module neuf : le protocole de verrou doit être partagé avec les copieurs,
  et un module séparé formerait le cycle d'import que la docstring de ce
  fichier a précisément été écrite pour éviter. Sa responsabilité déclarée —
  « la moitié *session* » — couvre le cycle de vie du profil.
- **Le gardien appelle `compter_chargement()` lui-même.** Le point de comptage
  unique est dans `contexte_connecte`, que le gardien n'emprunte plus : sans
  cet appel, le run perdrait dix à quatorze unités au compteur anti-bridage,
  qui est le dispositif de sûreté du projet. `charge.py` ne change pas pour
  autant : le nombre de pages chargées est le même.
- **Le gardien réutilise `_lancer` et `_appliquer_furtif`.** Le furtif est
  load-bearing (`controler_session` passe `webdriver=False` en dur à `juger`),
  et `_lancer` est la couture d'injection sans laquelle le test de montage
  « graine octet pour octet » n'écrirait rien, donc ne prouverait rien.
- **Le gardien efface `_VERROUS` du profil vivant avant de lancer.** Un
  `.parentlock` pendant laissé par un Firefox mort rend « Firefox is already
  running » à la passe suivante ; `_copie_de_travail` ne protège que les
  copies, pas l'ouverture directe.
- **La résolution est explicite, jamais implicite.** Une fonction rend le
  profil de travail (en le semant s'il manque ou si la graine est plus
  fraîche), et les deux sites qui copient un profil pour un worker
  l'appellent : `fast_flights_patch.py:380` (la recherche) et
  `scrapers/booking_panel.py:1831` (le panneau). `contexte_connecte` reste
  bête — « copie ce répertoire » — pour qu'une session morte reste
  diagnosticable.
- **Élagage après fermeture.** Le gardien ouvrant le profil vivant
  directement, Firefox y écrira ses caches (`cache2`, `startupCache`,
  `places`, `favicons` : 36,7 Mo mesurés sur le profil du 2026-10-17). Après
  fermeture, le gardien supprime du profil vivant les entrées qui portent les
  motifs de `_HORS_SESSION` — **la même liste unique**.
- **La branche.** Tout ce que le gardien touche n'existe que sur
  `feat/prix-ota-recherche` (`transport_connecte.py`, `charge.py`, `prix.py`
  y sont créés ; `main.py` et `fast_flights_patch.py` y sont réécrits). Le
  gardien se construit donc là : une branche fille n'achèterait rien et
  rendrait la validation dépendante de deux déblocages au lieu d'un.

### Ce qui reste au constructeur

Les corps de fonction, le placement des tests, la marche exacte de l'élagage,
le choix d'un fichier de verrou dans le profil vivant ou à côté, la politique
d'attente exacte quand un verrou partagé est pris (délai, réessai, ou renoncer
en le disant), et la forme du marqueur de génération du profil vivant. Les
huit modes réseau de `main.py` appellent `_exiger_profil()` en première
instruction : ce comportement ne change pas.

## Le journal

**La trace sur laquelle repose la falsifiabilité n'existe pas aujourd'hui.**
`_noter_regime` sort immédiatement quand le régime n'a pas changé, et sa
docstring assume le choix : « Un run qui commence riche est silencieux ». Un
run sain n'imprime donc rien aux frontières, et rien dans le dépôt n'horodate
quoi que ce soit côté session. Sans trace, les niveaux 1 et 2 ci-dessous sont
des intentions.

Donc : **une ligne de journal par frontière, à chaque frontière, y compris
quand rien ne change**, portant au minimum

| champ | pourquoi |
|---|---|
| heure murale | l'axe du temps |
| `charge.chargements()` cumulés | **démêle la charge du temps** — c'est ce qui manquait à la mesure du 2026-10-21 |
| âge de la graine | pour comparer à âge égal |
| quel profil a été jugé (vivant / graine / copie de repli) | sans quoi un verdict ne se rattache à rien |
| le verdict, et le nom de la phase | l'observable |

**Dans un fichier, pas sur la sortie standard.** La discipline « un run qui
commence riche est silencieux » est un choix délibéré de ce projet, épinglé
par des tests ; le journal la respecte entièrement. Si le propriétaire veut
aussi une ligne visible, c'est une ligne à ajouter, pas une décision à
reprendre.

Le journal remplace la tâche 1 du plan OTA (« mesurer la durée de vie d'une
session »), **qui n'a jamais été exécutée** — ni `mesurer_session.py` ni le
document de mesure n'existent. Il fait mieux qu'elle : il mesure *in situ*,
sur les vrais runs, et il enregistre les deux facteurs au lieu d'un.

## Comment on saura (l'hypothèse est falsifiable)

Trois niveaux, du gratuit au décisif.

1. **Gratuit, immédiat.** Le journal dit, run après run, si la session tient
   jusqu'au bout là où elle basculait en cours de route.
2. **Décisif : la durée de vie, à charge ET âge comparables.** C'est le
   journal qui le permet : deux runs de charge voisine et d'âge de graine
   voisin, l'un sous gardien, l'autre non, se comparent. **Si elle meurt au
   même point, l'hypothèse est réfutée** : le gardien n'aura rien coûté et ne
   servira à rien — un résultat qui vaut d'être connu, et qui clôt la question
   au lieu de la laisser traîner.
3. **Confirmation rapide, demande le propriétaire.** Lire l'expiration des
   cookies de session avant et après une passe de gardien prouverait le
   renouvellement directement, sans attendre. Je n'écris pas de code qui lit
   `cookies.sqlite` sans qu'on me le demande : c'est au propriétaire de lancer
   la commande ou de m'en donner la permission.

**Le livrable et la mesure sont deux temps.** Ce projet livre l'instrument —
le gardien, le verrou, le journal, les tests de montage — et la mesure vient
après, sur des runs réels. Elle demande un run long, qui demande une surface
panneau non bridée (au contrôle du 2026-10-21 : 2 vendeurs sur 13). Le plan ne
prétendra pas conclure ; il livrera de quoi conclure.

Et un garde-fou qui n'attend pas : **un test de montage qui assertionne que la
graine est octet pour octet identique avant et après un cycle complet de
gardien, ressemis compris.** C'est l'anti-objectif « une suite verte qui ne
prouve rien sur la graine », rendu exécutable.

## Risques

| risque | remède | coût s'il arrive | détection |
|---|---|---|---|
| Firefox meurt en cours d'écriture → base déchirée dans le vivant | ressemis depuis la graine, qui **vide** le vivant avant de copier | une sonde de plus | le verdict de frontière |
| le profil vivant gonfle sans borne | élagage après fermeture | de l'espace disque | la taille du répertoire |
| un worker copie pendant que le gardien écrit | verrou partagé / exclusif | une attente, bruyante | le verrou bloque au lieu de déchirer |
| le gardien épingle une session morte | ressemis sur verdict et sur fraîcheur de graine | un run dégradé | le verdict de frontière |
| le verrou est pris au moment de la sonde, et le vivant est À JOUR | repli sur copie jetable, dit en une ligne | le renouvellement de cette passe | la ligne de journal (`profil_juge`) |
| le verrou est pris et le vivant N'EST PAS à jour (semis incomplet, ou graine plus fraîche) | **attendre** l'exclusif, ~48 s pour une sonde et jusqu'à ~78 s pour un `check_profil --panneau` | du temps | la ligne de journal |
