"""Le profil préparé est une SOURCE, jamais un répertoire de travail.

Pourquoi ce fichier existe : le run d'intégration du 2026-10-17 a produit
vingt-cinq fois « Firefox is already running, but is not responding », et
aucun test ne pouvait l'attraper. `launch_persistent_context` prend un
verrou EXCLUSIF sur le répertoire qu'on lui donne, et il y ÉCRIT. Pointé
sur un profil partagé entre workers parallèles, il fait donc échouer tous
les contextes sauf un ; pointé sur le profil préparé par l'utilisateur, il
le transforme en répertoire de travail — mesuré sur place : les 7 fichiers
copiés étaient devenus 51 fichiers et 41 Mo — et y laisse un verrou qui
SURVIT au processus.

Les deux pannes sont distinctes et chacune a son test : la contention entre
contextes simultanés, et le verrou mort d'un run précédent.
"""

import os
import pathlib

from scrapers.booking_panel import _copie_de_travail


def _profil_minimal(racine: pathlib.Path) -> pathlib.Path:
    """Un profil crédible : de la session, du cache, et rien d'autre."""
    source = racine / "source"
    (source / "cache2" / "entries").mkdir(parents=True)
    (source / "cache2" / "entries" / "gros").write_bytes(b"0" * 4096)
    (source / "cookies.sqlite").write_bytes(b"session")
    (source / "prefs.js").write_text('user_pref("x", 1);\n')
    (source / "cert9.db").write_bytes(b"cert")
    return source


def test_un_verrou_mort_n_est_pas_recopie(tmp_path):
    """Le cas exact mesuré : `lock -> 192.168.1.105:+263497`.

    C'est un lien symbolique PENDANT — sa cible n'existe pas. Donc
    `os.path.exists` rend False alors que l'entrée est bien là, et un
    nettoyage écrit `if os.path.exists(...)` échouerait en silence à le
    retirer. Ce test épingle précisément ce piège.
    """
    source = _profil_minimal(tmp_path)
    (source / "lock").symlink_to("192.168.1.105:+263497")
    assert not os.path.exists(source / "lock")      # pendant, par construction
    assert os.path.islink(source / "lock")          # mais bien présent

    cible = tmp_path / "copie"
    _copie_de_travail(str(source), str(cible))

    assert (cible / "cookies.sqlite").read_bytes() == b"session"
    assert not os.path.islink(cible / "lock")
    assert not os.path.exists(cible / "lock")


def test_la_source_reste_intacte(tmp_path):
    """Le profil préparé ne doit pas gagner un fichier ni en perdre un."""
    source = _profil_minimal(tmp_path)
    avant = sorted(p.relative_to(source).as_posix()
                   for p in source.rglob("*"))

    _copie_de_travail(str(source), str(tmp_path / "copie"))

    apres = sorted(p.relative_to(source).as_posix()
                   for p in source.rglob("*"))
    assert apres == avant


def test_deux_emprunts_ne_partagent_pas_de_repertoire(tmp_path):
    """La contention : deux contextes simultanés doivent écrire ailleurs.

    Sans cette séparation, le second `launch_persistent_context` échoue sur
    le verrou pris par le premier — les 23 panneaux perdus du run.
    """
    source = _profil_minimal(tmp_path)
    a = _copie_de_travail(str(source), str(tmp_path / "a"))
    b = _copie_de_travail(str(source), str(tmp_path / "b"))

    assert a != b
    assert os.path.realpath(a) != os.path.realpath(b)
    # Et chacune porte bien la session, sans quoi la séparation serait
    # obtenue au prix du login.
    for chemin in (a, b):
        assert (pathlib.Path(chemin) / "cookies.sqlite").read_bytes() == b"session"


def test_les_caches_ne_sont_pas_recopies(tmp_path):
    """41 Mo par contexte seraient inabordables ; les caches ne portent
    aucune session, donc ils ne traversent pas la copie."""
    source = _profil_minimal(tmp_path)
    cible = _copie_de_travail(str(source), str(tmp_path / "copie"))

    assert not (pathlib.Path(cible) / "cache2").exists()
    # Les fichiers de session, eux, sont tous là.
    for nom in ("cookies.sqlite", "prefs.js", "cert9.db"):
        assert (pathlib.Path(cible) / nom).exists(), nom


def test_ni_historique_ni_favicons_ne_sont_recopies(tmp_path):
    """Mesuré sur le profil réel : `places.sqlite` et `favicons.sqlite`
    pèsent 10,5 Mo des 15,3 Mo qui restaient copiés, et ne portent aucune
    session. Les écarter ramène la copie par contexte sous 5 Mo."""
    source = _profil_minimal(tmp_path)
    for nom in ("places.sqlite", "places.sqlite-wal", "favicons.sqlite"):
        (source / nom).write_bytes(b"0" * 1024)

    cible = pathlib.Path(_copie_de_travail(str(source), str(tmp_path / "c")))

    assert not (cible / "places.sqlite").exists()
    assert not (cible / "places.sqlite-wal").exists()   # le motif doit couvrir -wal
    assert not (cible / "favicons.sqlite").exists()
    assert (cible / "cookies.sqlite").exists()


def test_les_mots_de_passe_enregistres_ne_sont_pas_recopies(tmp_path):
    """Sûreté avant taille : une session par COOKIE n'a aucun besoin du
    magasin de mots de passe. Le copier mettrait des identifiants de plus
    dans /tmp à chaque contexte, sans aucun bénéfice.

    `key4.db` et `cert9.db`, eux, RESTENT : Firefox s'en sert pour
    déchiffrer des valeurs de cookies, donc les écarter casserait la
    session qu'on cherche justement à transporter.
    """
    source = _profil_minimal(tmp_path)
    (source / "logins.db").write_bytes(b"secret")
    (source / "logins.json").write_text("{}")
    (source / "key4.db").write_bytes(b"cle")

    cible = pathlib.Path(_copie_de_travail(str(source), str(tmp_path / "c")))

    assert not (cible / "logins.db").exists()
    assert not (cible / "logins.json").exists()
    assert (cible / "key4.db").exists()
    assert (cible / "cert9.db").exists()


# ===================== lisibilité des diagnostics =====================
# Le run du 2026-10-17 a produit 920 lignes de console dont environ 500
# étaient des journaux de navigateur Playwright : chaque `pin:exception`
# et `panel:exception` imprime `str(e)`, et pour une erreur de lancement
# ou un timeout Playwright, `str(e)` fait vingt-cinq lignes (« Browser
# logs », « Call log », les pid, le nettoyage des répertoires). Vingt-cinq
# offres, et le diagnostic noie le résultat.
#
# La première ligne porte TOUTE l'information actionnable ; le reste est
# le détail interne du pilote.

from scrapers.booking_panel import _cause_courte


def test_une_cause_multiligne_est_reduite_a_sa_premiere_ligne():
    """Le cas exact du run : une erreur de lancement Playwright."""
    brut = (
        "BrowserType.launch_persistent_context: Failed to launch the browser "
        "process.\nBrowser logs:\n\n<launching> /home/x/firefox -headless\n"
        "<launched> pid=260153\n[pid=260153][err] *** You are running in "
        "headless mode.\n[pid=260153] <gracefully close end>"
    )
    court = _cause_courte(brut)
    assert court == (
        "BrowserType.launch_persistent_context: Failed to launch the browser "
        "process."
    )
    assert "\n" not in court
    assert "pid=" not in court


def test_une_cause_dune_seule_ligne_passe_intacte():
    """Ne pas abîmer les messages déjà courts, qui sont la majorité."""
    assert _cause_courte("Timeout 12000ms exceeded.") == "Timeout 12000ms exceeded."


def test_une_cause_vide_ne_fait_pas_disparaitre_le_diagnostic():
    """Une exception sans message ne doit pas produire une étiquette muette :
    le TYPE reste porté par l'appelant, mais mieux vaut un marqueur visible
    qu'une chaîne vide qui se lit comme « tout va bien »."""
    assert _cause_courte("") == "(sans message)"
    assert _cause_courte("\n\nCall log:\n  - wa") == "(sans message)"


def test_l_empreinte_de_version_ne_traverse_pas_la_copie(tmp_path):
    """`compatibility.ini` tatoue le profil avec la version de Firefox.

    Mesuré le 2026-10-17 : un profil préparé depuis le Firefox système
    (plus récent que le firefox-1511 embarqué par Playwright) fait échouer
    le lancement sur « This profile was last used with a newer version of
    this application. Please create a new profile. » — un message qui ne
    mentionne ni cookie ni session, donc qui se diagnostique mal.

    C'est une mine dormante et non un accident : tout profil préparé depuis
    un Firefox à jour la déclenche, maintenant ou au prochain upgrade
    système. La copie de travail ne doit donc jamais emporter d'empreinte
    de version — Firefox régénère ce fichier au lancement.
    """
    source = _profil_minimal(tmp_path)
    (source / "compatibility.ini").write_text(
        "[Compatibility]\nLastVersion=999.0_20991231000000/20991231000000\n")

    cible = pathlib.Path(_copie_de_travail(str(source), str(tmp_path / "c")))

    assert not (cible / "compatibility.ini").exists()
    # La session traverse quand même : on écarte l'empreinte, pas le login.
    assert (cible / "cookies.sqlite").read_bytes() == b"session"


# ============ l'avertissement de panneau appauvri doit COMPTER ============

def test_le_panneau_appauvri_est_compte_par_lecture_mais_annonce_une_fois(
        monkeypatch, capsys):
    """Un avertissement qui ne se déclenche qu'une fois ne peut pas
    distinguer « rare » de « systématique ».

    Mesuré le 2026-10-17 sur cinq sondes consécutives avec une session
    VALIDE : 4, 13, 13, 13, 13 vendeurs, soit ~20 % de réponses appauvries.
    Sur vingt-cinq panneaux, la probabilité qu'au moins une le soit atteint
    99,6 % — l'avertissement se déclenchait donc sur quasiment tous les
    runs, session saine ou non, ce qui en faisait un voyant collé en
    position allumée.

    Il affirmait en outre une cause (« la session a probablement expiré »)
    et prescrivait un remède coûteux (« reprépare le profil »), alors que
    sa propre docstring disait déjà que le nombre de vendeurs « fluctue de
    3 à 13 d'une réponse à l'autre : il ne peut donc pas servir de signal ».
    La fonction se contredisait elle-même.
    """
    from scrapers import booking_panel as bp

    monkeypatch.setattr(bp, "_session_inoperante_warned", False)
    monkeypatch.setattr(bp, "_session_inoperante_count", 0)

    for _ in range(3):
        bp._annoncer_session_inoperante()

    texte = capsys.readouterr().out
    # Annoncé une seule fois…
    assert texte.count("panneau:appauvri") == 1, texte

    # …mais compté à chaque LECTURE. L'unité a changé avec l'arrivée de la
    # reprise : trois tentatives d'une même lecture sont un seul panneau
    # appauvri, sinon le compte dépasserait le nombre de lectures demandées
    # que `main` lui oppose. Le signal reste non binaire — c'était la
    # garantie que ce test défend — et c'est `fetch_panel_async` qui compte
    # désormais, une fois par issue.
    monkeypatch.setattr(bp, "_session_inoperante_count", 0)
    for _ in range(3):
        bp._compter_panneau_appauvri()
    assert bp.panneaux_appauvris() == 3
    # Et le message n'affirme plus une cause unique.
    assert "la session a probablement expiré" not in texte
    assert "Reprépare le profil" not in texte


def test_le_compte_des_panneaux_appauvris_est_lisible_de_l_exterieur():
    """`main` doit pouvoir rapporter un TAUX en fin de passe. Sans accesseur
    public, le compte reste prisonnier du module et l'utilisateur n'a
    toujours que le binaire qui l'a égaré."""
    from scrapers import booking_panel as bp

    assert callable(bp.panneaux_appauvris)
    assert isinstance(bp.panneaux_appauvris(), int)


def test_l_annonce_ne_compte_pas_elle_meme(monkeypatch, capsys):
    """Annoncer et compter sont deux gestes distincts.

    Le transport annonce — il voit une tentative. `fetch_panel_async`
    compte — lui seul connaît l'issue d'une LECTURE. Si l'annonce comptait
    aussi, le total serait la somme des deux, et c'est exactement ce qui
    s'est produit au run du 2026-10-17 : 161 panneaux appauvris annoncés
    pour 75 offres, soit un nombre qui dépassait son propre dénominateur
    et rallumait le voyant collé.

    Le test de reprise ne pouvait pas l'attraper : sa doublure de `fetch`
    contourne `fetch_html_async`, donc le comptage du transport ne s'y
    exerce jamais.
    """
    from scrapers import booking_panel as bp

    monkeypatch.setattr(bp, "_session_inoperante_warned", False)
    monkeypatch.setattr(bp, "_session_inoperante_count", 0)

    bp._annoncer_session_inoperante()
    capsys.readouterr()

    assert bp.panneaux_appauvris() == 0, (
        "l'annonce ne compte pas : seule la LECTURE compte")
