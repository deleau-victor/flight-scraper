# Les tarifs OTA du panneau — ce qu'on a découvert

Journée du 2026-10-10. Document de reprise : ce qui a été trouvé, comment s'en
servir, et par quoi commencer demain. Les arbitrages d'ingénierie et les items
différés sont dans [le registre](2026-10-10-tarifs-ota-suivi.md) ; celui-ci
raconte la découverte et donne le mode d'emploi.

## Le problème

Le panneau de réservation rendait **4 vendeurs** pour l'itinéraire témoin
MAD↔LIM (Plus Ultra 301/302), meilleur prix **571 €**. La même page, dans le
navigateur Firefox de l'utilisateur, en affichait **13**, dont **eDreams à
471 €** — soit 100 € sous tout ce que le scraper pouvait voir.

C'est l'objet même du projet : ce sont ces tarifs qui rendent Plus Ultra
imbattable en self-transfer, et le scraper ne les voyait pas.

## La réponse

Le nombre de vendeurs dépend d'une **interaction** entre deux facteurs.
Aucun des deux ne suffit seul — et c'est pour ça que la journée a été longue.

| session Google | `navigator.webdriver` | vendeurs | meilleur prix |
| -------------- | --------------------- | -------- | ------------- |
| oui            | `True` (geckodriver)  | 4        | 571 €         |
| non            | `False` (stealth)     | 4        | 571 €         |
| **oui**        | **`False`** (stealth) | **13**   | **471 €**     |

La configuration qui marche, et la seule mesurée qui le fasse :

- Playwright **firefox** (pas Chromium)
- `launch_persistent_context` sur un **profil portant une session Google**
- **`playwright-stealth` appliqué au contexte** — il met `navigator.webdriver`
  à `False`
- `hl=en-US`

Fonctionne **en headless**, vérifié explicitement : pas de serveur X à prévoir
dans l'image du conteneur.

## Comment on l'a trouvée, et pourquoi c'était long

Dix hypothèses ont été éliminées avant la bonne. Le détail des mesures est
dans le registre ; ce qui compte ici, ce sont les trois erreurs de méthode,
parce qu'elles ont coûté bien plus cher que le correctif.

**1. Éliminer un facteur dans un régime saturé.** La plupart des éliminations
ont été mesurées **déconnecté** — régime où la sortie vaut 4 quoi qu'on fasse.
`navigator.webdriver` a ainsi été déclaré « sans effet » sur une comparaison
stealth on/off faite hors session, alors qu'il était **la moitié de la
réponse**. On ne peut tester un facteur que là où les autres laissent la
sortie libre de varier.

**2. Tuer une hypothèse sur une impression.** La bonne piste a été tenue pour
morte pendant une heure sur un « je vois 471 € même en navigation privée » qui
était une observation visuelle. Le compteur `querySelectorAll().length`, lui,
rendait 4 en navigation privée. Une observation qui **élimine** mérite plus de
rigueur qu'une observation qui **suggère** : elle supprime du travail futur,
donc rien dans les mesures suivantes ne peut la rouvrir.

**3. Conclure d'une sous-chaîne.** Deux fois, dans 1,9 Mo de HTML : `AnvSgb`
y apparaît deux fois alors que l'élément n'existe pas (règles CSS), et
`"471" in html` est vrai sur des pages qui n'affichent aucun prix à 471 €.
Seuls les compteurs d'éléments valent — `locator(...).count()`.

## Ce que ça change dans le code

Trois commits, six au total sur la branche `fix/return-rows-dropped`.

- **`8fa54ca`** — `PANEL_READY` et `parse_booking_options` n'exigent plus
  l'ancêtre `div.UUyzUc`. Google sert la même classe de ligne (`div.gN1nAc`)
  sous des parents différents : `div.UUyzUc` sur le gabarit pauvre, `.AnvSgb`
  et `.VUq8W` sur le riche, où `querySelector("div.UUyzUc")` rend `null`.
  **Sans ce correctif, le gabarit riche faisait expirer l'attente sur une
  page complète puis rendait 0 option** — une panne totale et muette,
  présentée comme un `TimeoutError`, donc comme un problème réseau.
  Le parseur lit les deux blocs : ta décision, parce que le second contient
  des OTAs mieux notés à prix voisin.
- **`66aae27`** — `PANEL_WAIT_MS = 12000` et rattrapage par `reload()`.
  31 % des réponses arrivent sans la charge utile du panneau ; un rechargement
  répare en ~4 s là où l'ancien code détruisait tout le navigateur au bout
  de 30 s.
- **`a4020a5`** — le transport Firefox + profil persistant, les deux drapeaux
  `profil:absent` / `profil:introuvable`, et le nettoyage du nom de vendeur
  pour les offres à billets séparés.

466 tests, chaque test nouveau prouvé par mutation ciblée.

## Mode d'emploi

### Préparer le profil (à refaire quand la session expire)

```bash
mkdir -p $HOME/.config/flight-scraper/ff-profil
chmod 700 $HOME/.config/flight-scraper/ff-profil
for f in cookies.sqlite cookies.sqlite-wal webappsstore.sqlite \
         permissions.sqlite cert9.db key4.db prefs.js; do
  cp -p $HOME/.mozilla/firefox/m19k99l1.default-release/$f \
        $HOME/.config/flight-scraper/ff-profil/
done
```

Ce répertoire porte une **session Google vivante**. Il est volontairement hors
du dépôt, en 0700, à côté de `google-session.json` — et il ne doit jamais y
entrer.

### Lancer

```bash
export FLIGHT_SCRAPER_FIREFOX_PROFILE=$HOME/.config/flight-scraper/ff-profil
```

Sans cette variable, le scraper tourne quand même, en anonyme, et l'annonce
une fois par process :

```
ℹ️  profil:absent — aucune session Google (…) : ~4 vendeurs au lieu de ~13.
```

C'est un choix : le scraper doit rester utilisable sans session, mais ne doit
jamais faire passer 4 vendeurs pour la liste complète.

### Vérifier

```
stage: ok        vendeurs: 13        minimum: 471.0 (eDreams)
```

## Ce qu'il faut surveiller

**La fraîcheur du profil est le risque résiduel, et il est silencieux.**
Quand Google fera tourner les cookies, le panneau retombera à 4 vendeurs sans
qu'aucun drapeau ne se déclenche — le profil existe toujours. Seul le nombre
de vendeurs trahira la panne. On vient donc d'introduire exactement la forme
de dégradation muette qu'on a passé la journée à débusquer.

**Le nombre de vendeurs fluctue.** 3, 4, 10 et 13 ont été observés sur la même
URL, stables à l'intérieur d'un même chargement. Toute vérification qui
compare à une constante est un tirage au sort — c'est ce qui a fait conclure à
tort « la session n'apporte RIEN ». `VENDEURS_ANONYME = 4` dans
`google_session.py` est à supprimer pour cette raison.

**Deux verrous de locale dormants.** En `hl=fr`, le panneau rend « Réserver
avec eDreams » et « 471 € » : `_VENDOR_LABEL_RE` et `_PRICE_RE` rendraient
**0 option** sur une page parfaitement lisible. Inoffensif tant qu'on demande
`hl=en-US`.

## Demain, par quoi commencer

1. **Le sort de la branche.** `fix/return-rows-dropped` porte six commits non
   fusionnés et son nom ne décrit plus que le premier. Fusion locale, PR, ou
   découpage.
2. **La vérification de fraîcheur du profil**, qui est le seul risque
   silencieux introduit aujourd'hui. `google_session.py --check` en est à deux
   lignes : il lui manque l'assertion de login trouvée ce soir — visiter
   `myaccount.google.com` et regarder si l'URL finale contient
   `accounts.google.com` — et il faut lui retirer `VENDEURS_ANONYME`.
3. **`google_session.py` n'est toujours pas commité**, le classifieur de
   permissions refusant d'indexer ce fichier. Il porte en outre un vrai bug :
   l'`expiry` de Firefox est en millisecondes et traité comme des secondes.
   Sans effet sur les requêtes, mais faux.
4. **La portée multi-utilisateurs**, à brainstormer et non à trancher en
   passant : le transport dépend d'un profil Firefox authentifié, ce qui ne se
   transpose pas à l'interface web prévue. Session de service unique, session
   par utilisateur, ou panneau dégradé assumé — les trois ont des
   implications différentes, y compris côté conditions d'utilisation.
5. **Une donnée nouvelle à exploiter** : le gabarit riche nomme explicitement
   le self-transfer (« Separate tickets booked together »), ce que le gabarit
   pauvre ne faisait jamais. C'est une source que tout le travail sur Plus
   Ultra n'avait jamais vue, et `BookingOption` ne la modélise pas encore.

## Outils ajoutés à la machine

`playwright install firefox` (148.0.2) est **utilisé par le code livré**.
`selenium` dans le venv et `geckodriver` 0.37.1 dans le scratchpad ont servi à
établir que le build du navigateur n'était pas la cause, et peuvent être
retirés.
