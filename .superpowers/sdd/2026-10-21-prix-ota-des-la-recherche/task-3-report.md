# Tâche 3 — transport connecté extrait

## Fait
- `scrapers/transport_connecte.py` : `contexte_connecte(profil)` (gestionnaire asynchrone : TemporaryDirectory, copie privée, `async_playwright`, `_lancer`, `_appliquer_furtif` sur le CONTEXTE, fermeture en `finally`), plus `_lancer` et `_appliquer_furtif` (indirections de test).
- `fetch_html_async` passe par `contexte_connecte`; consentement, navigation, attente du panneau et diagnostic de session restent dans le panneau, inchangés.

## Écarts au brief (à relire)
1. **Cycle d'import évité** : le brief dit que le nouveau module consomme `booking_panel._copie_de_travail`/`_HORS_SESSION`, mais `booking_panel` doit importer `PROFIL_ENV` du nouveau module. J'ai donc DÉPLACÉ `PROFIL_ENV`, `_HORS_SESSION`, `_VERROUS`, `_copie_de_travail` (docstrings et commentaires intacts) dans `transport_connecte`; `booking_panel` les ré-exporte (`check_profil.py` et `tests/test_booking_panel_profil.py` importent encore `booking_panel._copie_de_travail`, ça marche). Conséquence : monkeypatcher `booking_panel._copie_de_travail` n'affecterait plus le transport (aucun test ne le fait).
2. `contexte_connecte(profil: str | None)` : `None` = contexte anonyme sur répertoire vide, pour préserver le comportement sans profil de `fetch_html_async`.
3. `Stealth()` est désormais instancié à l'intérieur de `_appliquer_furtif` (même méthode : `apply_stealth_async(context)`).

## Tests
- `uv run pytest tests/ -q` : 741 passed (736 + 5 nouveaux). Aucun test ne touche le réseau; Playwright est simulé via `sys.modules`.
- Nouveaux : copie sans toucher l'original et Firefox lancé sur la copie; furtif appliqué au contexte; anonyme sans copie; fermeture si le corps lève; `PROFIL_ENV` défini une seule fois.
- RED : non rejoué séparément (module absent = ImportError trivial); tests écrits avant l'implémentation du module mais pas exécutés en rouge.

## Fichiers
scrapers/transport_connecte.py (nouveau), scrapers/booking_panel.py, tests/test_transport_connecte.py (nouveau)

## Mutations (remplacent le rouge manqué)
Méthode : copie de référence, mutation, `uv run pytest tests/ -q`, restauration par `cp` + `cmp -s` (jamais `git checkout`). Suite finale : 741 passed.

| # | Mutation | Tests qui tombent |
|---|----------|-------------------|
| 1 | `_copie_de_travail` n'est plus appelée (profil original ouvert) | test_le_contexte_copie_le_profil_et_ne_touche_pas_l_original |
| 2 | furtif non appliqué | test_le_furtif_est_applique_au_contexte |
| 3 | verrous non retirés (`for nom in ()`) | test_booking_panel_profil::test_un_verrou_mort_n_est_pas_recopie |
| 4 | `_HORS_SESSION` n'exclut plus rien | 4 tests de test_booking_panel_profil (caches, historique/favicons, mots de passe, empreinte de version) |
| 5 | contexte non fermé | test_le_contexte_copie_... et test_le_contexte_est_ferme_meme_si_le_corps_leve |

Les cinq mutations sont attrapées ; aucun test manquant à ajouter. Les garanties 3 et 4 sont défendues par les tests préexistants du panneau, qui visent la même fonction déplacée.

## Question d'interface : refus du repli anonyme
Le refus doit vivre chez l'appelant : `None` reste un mode légitime du panneau (anonyme voulu, `_choisir_profil` annonce déjà l'absence), et c'est l'appelant seul qui sait si l'anonymat est acceptable dans son contexte. Aucune raison de le mettre ici.

- Correction de revue : le test `is` ne pouvait pas échouer (internement des littéraux); réécrit par AST (aucune affectation `PROFIL_ENV` dans booking_panel). Mutation : affectation ajoutée à booking_panel -> le test tombe; restauré (cmp -s), 18 verts.
