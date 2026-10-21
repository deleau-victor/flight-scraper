# Le prix OTA dès la recherche

## Ce qu'on a découvert

Le scraper lit le **prix compagnie** sur chaque ligne de chaque
recherche, depuis le début du projet. Pas le prix réservable.

La cause tient en un paramètre d'URL. Google Flights accepte un jeton
`tfu` qui encode l'onglet, le tri et les filtres. Nos URL de recherche
n'en portent aucun, donc Google sert l'onglet par défaut — celui des
prix compagnie. Avec le jeton `EgYIACACKAkiAA`, la même URL rend les
prix des agences.

Mesuré le 2026-10-21, trois itinéraires, avec et sans le jeton :

| Itinéraire | sans `tfu` | avec `tfu` | écart |
|---|---|---|---|
| MAD→LIM 06/05–28/05 | 560 € | **548 €** | −2 % |
| CDG→LIM 29/04–21/05 | 733 € | **701 €** | −4,4 % |
| ORY→LIM 28/04–22/05 | 1108 € | **701 €** | **−37 %** |

Et sur Plus Ultra, le cas qui a motivé tout le travail OTA de ce
projet : **676 € sans le jeton, 571 € avec**.

### Le fait qui décide de tout

Le prix affiché avec le jeton **est** le minimum du panneau de
réservation. Vérifié sur deux itinéraires, au centime :

| Itinéraire | recherche avec `tfu` | minimum du panneau | écart |
|---|---|---|---|
| MAD→LIM Plus Ultra PU301/302 | 571 € | 571 € (6 vendeurs) | **0** |
| CDG→LIM Air Canada AC871/88 | 701 € | 701 € (12 vendeurs) | **0** |

La page de recherche connaît donc déjà le meilleur prix réservable. La
passe d'enrichissement par panneau — construite précisément pour aller
le chercher — répète un travail que la recherche avait déjà fait.

### Ce qui a été réfuté en chemin

Trois hypothèses plausibles, chacune éliminée par la mesure. Elles sont
consignées pour que personne ne les réexplore :

- **« Deux variantes tirées au hasard »**, comme les deux gabarits du
  panneau. Faux : sans `tfu`, le prix ne descend jamais, même après 12
  secondes et sur 13 chargements.
- **« Les prix descendent pendant le chargement »** (hypothèse du
  propriétaire, la plus proche du vrai). Partiellement vrai, mais
  seulement AVEC le jeton : sans lui, aucune attente ne fait descendre
  le prix. L'attente est nécessaire au premier chargement, pas aux
  suivants.
- **« La session Google en est la cause »**, comme pour le gabarit
  riche. Faux : sept cycles avec session vérifiée vivante, 14 pages, le
  prix reste à 676 € sans jeton.

### Un marqueur de fin de chargement, et sa limite

`.IrPQJb` est présent pendant le chargement et disparaît ensuite, à
t+1,5 s, sur 6 chargements et 2 itinéraires sans exception. Le
sélecteur d'attente actuel (`.eQ35Ce`) apparaît à t+0,8–1,1 s : le
scraper capture donc **avant** cette bascule.

Mais le marqueur ne suffit pas : il bascule à 1,5 s alors que les prix
OTA arrivent parfois à t+4–6 s. **Il marque la fin du chargement, pas
l'arrivée des offres.** Toute attente fondée sur lui seul capturerait
encore trop tôt.

## Intention

Que `prix_billet` porte le **meilleur prix réservable** dès la phase de
recherche, au lieu du prix compagnie. Tout le reste en découle : les
coupes trieront sur le bon nombre, le classement sera honnête sans
enrichissement, et la charge de panneau — qui a fait brider le compte
pendant trois heures le 2026-10-18 — s'effondre.

## Objectifs

1. **Les URL de recherche portent le jeton**, et le prix lu est le prix
   OTA.
2. **L'équivalence est vérifiée en continu**, pas supposée. Les
   panneaux qu'on lit encore servent d'échantillon d'audit : si le prix
   de recherche et le minimum du panneau divergent, le run le dit.
3. **La lecture de panneau se réduit aux offres affichées** — pour le
   nom du vendeur, la franchise bagage et les liens. Décision du
   propriétaire.
4. **Les offres à billets séparés que Google construit lui-même**
   (« Correspondance autonome », apparues avec le jeton) sont capturées
   comme une source d'offres à part entière, comparable à notre
   constructeur. Décision du propriétaire.

## Non-objectifs

- Le **filet de résolution** des chaînes tronquées : sous-projet
  suivant, décidé avec le propriétaire.
- Le **rangement des fichiers de cache** (les aller-retour de tronçon
  vivent dans un dossier `one_way`) : sous-projet d'après.
- **Décoder** le jeton `tfu`. On connaît son effet, pas sa grammaire, et
  l'effet suffit.
- Retirer les coupes de `search_leg`. Une fois l'entrée corrigée, elles
  trient sur le bon nombre ; leur largeur est une question distincte.

## Anti-objectifs

Ce qui ferait échouer le projet même s'il fonctionne :

- **Remélanger deux sortes de prix dans la même colonne.** Le cache
  actuel contient des prix compagnie et des prix OTA sans marqueur. Si
  le nouveau code en ajoute une troisième sorte sans le dire, on aura
  aggravé le mal qu'on soigne.
- **Faire confiance au jeton sans détecteur.** Il est opaque et
  appartient à Google. Le jour où il cesse d'agir, le scraper doit le
  DIRE — pas revenir silencieusement aux prix compagnie, ce qui
  ressemblerait à une hausse des tarifs.
- **Supprimer la passe panneau avant d'avoir chiffré l'équivalence.**
  Deux itinéraires ne font pas une loi.

## Contraintes

- **Volume.** ≈ 2 500 chargements de panneau en une journée ont bridé le
  compte pendant trois heures le 2026-10-18. Toute conception qui
  augmente la charge est à rejeter ; celle-ci doit la réduire.
- **Fraîcheur de session.** Une copie de profil meurt en ~30 minutes
  d'usage. Les mesures longues doivent la vérifier en cours de route —
  `check_profil.py --panneau`.
- **Verrou de locale.** `parse_booking_options` n'accepte que `en-US` :
  `_VENDOR_LABEL_RE` attend « Book with » et `_PRICE_RE` le `€` devant.
  Une page en `hl=fr` rend zéro option. Les URL de recherche, elles,
  tolèrent `hl=fr`.
- **Empreinte de cache.** Changer le SENS de `prix_billet` change le
  sens des entrées : `CACHE_VERSION` doit être incrémentée, sinon les
  entrées existantes se reliront comme si elles portaient un prix OTA.
- **Le cache actuel est à jeter** pour la même raison.

## Ce qui est décidé

- Le jeton employé est `EgYIACACKAkiAA`, **portable** : vérifié sur
  trois itinéraires différents de celui qui l'a produit.
- Le classement se fait sur le prix de recherche. Le panneau ne sert
  plus à classer.
- Les offres « Correspondance autonome » de Google deviennent une
  source, à côté de `self_transfer_built`.
- L'audit d'équivalence est **permanent**, pas une campagne de mesure :
  chaque panneau lu compare son minimum au prix de recherche et le run
  rapporte l'écart. C'est gratuit — ces panneaux sont lus de toute
  façon.

## Ce qui est laissé au constructeur

- **Où poser le jeton.** Les URL de recherche naissent dans
  `fast_flights`, patché par `fast_flights_patch.py`. Le jeton peut
  s'ajouter au patch de transport ou à la construction d'URL ; à voir
  sur le code.
- **Comment attendre.** Le marqueur `.IrPQJb` ne suffit pas. Une piste :
  attendre que le prix minimum cesse de descendre, avec un plafond de
  temps. Le mécanisme est à concevoir et à mesurer.
- **Comment détecter la panne du jeton.** L'audit d'équivalence en est
  la matière première ; le seuil et la forme de l'alerte restent à
  définir.
- **Comment représenter une offre « Correspondance autonome »** : elle a
  les garanties de correspondance de Google, différentes des nôtres, et
  `BookingOption` ne les distingue pas encore — un avertissement du run
  le signale déjà.

## Comment on saura que c'est réussi

1. Sur la fenêtre de recherche habituelle, le `prix_billet` de Plus
   Ultra MAD→LIM vaut **571 €** et non 676 €.
2. Le classement final change : des offres aujourd'hui coupées
   apparaissent, et le meilleur prix baisse.
3. Les lectures de panneau par run passent d'environ 93 à quelques
   dizaines.
4. Le run rapporte un taux d'équivalence entre prix de recherche et
   minimum de panneau, et ce taux est élevé.
