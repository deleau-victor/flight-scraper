"""Le profil vivant : chemin, semis, fraîcheur, élagage.

Aucun test ne nomme ni ne lit un fichier de cookie : la graine est bâtie avec
`copier_profil.FICHIERS` (fichiers vides), et la fraîcheur se lit sur des
métadonnées seulement : le plus récent `mtime` entre le répertoire de la graine
et ses entrées copiables de premier niveau (jamais un contenu).
"""

import os
import stat
from pathlib import Path

import pytest

import copier_profil
from scrapers import transport_connecte as tc


@pytest.fixture
def graine(tmp_path, monkeypatch):
    """Une graine : les sept fichiers de `copier_profil.FICHIERS`, des entrées
    de session hors liste (`storage/`, un jeton de session), et des caches
    (`cache2/`, `startupCache/`, `places.sqlite`) que l'élagage doit retirer."""
    g = tmp_path / "graine"
    g.mkdir(exist_ok=True)   # cree par `conftest`
    for nom in copier_profil.FICHIERS:
        (g / nom).write_bytes(b"")
    (g / "storage").mkdir()
    (g / "storage" / "etat").write_bytes(b"s")
    (g / "sessionstore.jsonlz4").write_bytes(b"s")
    (g / "cache2").mkdir()
    (g / "cache2" / "entree").write_bytes(b"c" * 10)
    (g / "startupCache").mkdir()
    (g / "places.sqlite").write_bytes(b"p")
    (g / "places.sqlite-wal").write_bytes(b"p")
    monkeypatch.setenv(tc.PROFIL_ENV, str(g))
    return g


def _empreinte(racine: Path):
    """Chemin, taille et mtime de chaque entrée, répertoires compris : un
    fichier ajouté à la graine change le mtime du répertoire."""
    out = []
    for dossier, noms_d, noms_f in os.walk(racine):
        for nom in sorted(noms_d + noms_f):
            st = os.lstat(os.path.join(dossier, nom))
            out.append((os.path.join(dossier, nom), st.st_size, st.st_mtime_ns))
    st = os.stat(racine)
    out.append((str(racine), st.st_size, st.st_mtime_ns))
    return sorted(out)


def test_le_defaut_est_a_cote_de_la_graine(monkeypatch):
    monkeypatch.delenv(tc.PROFIL_VIVANT_ENV, raising=False)
    assert tc.chemin_profil_vivant().endswith(
        "/.config/flight-scraper/profil-vivant")


def test_un_slash_final_ne_met_pas_la_marque_dans_le_profil(tmp_path, monkeypatch):
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, str(tmp_path / "v") + "/")
    assert tc.chemin_profil_vivant() == str(tmp_path / "v")


def test_un_chemin_pris_par_un_fichier_dit_le_remede(tmp_path, monkeypatch):
    fichier = tmp_path / "pas-un-dossier"
    fichier.write_text("x")
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, str(fichier))
    motif = tc.raison_vivant_inutilisable()
    assert motif and tc.PROFIL_VIVANT_ENV in motif and "→" in motif


def test_un_parent_non_inscriptible_dit_le_remede(tmp_path, monkeypatch):
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, str(tmp_path / "a" / "b" / "v"))
    monkeypatch.setattr(os, "access", lambda *_a, **_k: False)
    motif = tc.raison_vivant_inutilisable()
    assert motif and "inscriptible" in motif and "→" in motif


def test_un_chemin_utilisable_n_a_pas_de_motif(tmp_path, monkeypatch):
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, str(tmp_path / "a" / "b" / "v"))
    assert tc.raison_vivant_inutilisable() is None


def test_un_semis_auquel_manque_une_entree_de_la_graine_est_incomplet(
        graine, tmp_path):
    vivant = tmp_path / "v"
    tc.semer(str(graine), str(vivant))
    (vivant / "storage" / "etat").unlink()
    (vivant / "storage").rmdir()
    assert tc.semis_incomplet(str(graine), str(vivant)) is True


def test_un_vivant_absent_est_un_semis_incomplet(graine, tmp_path):
    assert tc.semis_incomplet(str(graine), str(tmp_path / "rien")) is True


def test_un_semis_complet_ne_l_est_pas(graine, tmp_path):
    vivant = tmp_path / "v"
    tc.semer(str(graine), str(vivant))
    assert tc.semis_incomplet(str(graine), str(vivant)) is False


def test_un_cache_absent_du_vivant_ne_rend_pas_le_semis_incomplet(
        graine, tmp_path):
    """`_HORS_SESSION` n'est jamais copié : le compter comme manquant
    ferait ressemer à chaque run."""
    vivant = tmp_path / "v"
    tc.semer(str(graine), str(vivant))
    assert not (vivant / "cache2").exists()
    assert not (vivant / "places.sqlite").exists()
    assert tc.semis_incomplet(str(graine), str(vivant)) is False


def test_un_verrou_de_firefox_dans_la_graine_ne_rend_pas_le_semis_incomplet(
        graine, tmp_path):
    """`_copie_de_travail` retire `_VERROUS` de la copie : le graine qui en
    porte un ne doit pas déclencher un ressemis perpétuel."""
    (graine / "lock").write_bytes(b"")
    vivant = tmp_path / "v"
    tc.semer(str(graine), str(vivant))
    assert tc.semis_incomplet(str(graine), str(vivant)) is False


def test_le_semis_est_refait_quand_il_est_incomplet(graine, monkeypatch):
    """Review Focus 2 : un semis interrompu ne se répare pas tout seul par la
    règle de fraîcheur, puisque la graine n'a pas bougé."""
    vivant = Path(tc.profil_de_travail())
    manquant = vivant / copier_profil.FICHIERS[0]
    manquant.unlink()
    assert tc.graine_plus_fraiche(str(graine), str(vivant)) is False
    assert Path(tc.profil_de_travail()) == vivant
    assert manquant.exists()


def test_un_profil_a_jour_n_est_pas_ressemé(graine, monkeypatch):
    appels = []
    reel = tc._copie_de_travail
    monkeypatch.setattr(tc, "_copie_de_travail",
                        lambda a, b: appels.append(b) or reel(a, b))
    tc.profil_de_travail()
    tc.profil_de_travail()
    assert len(appels) == 1


def test_une_graine_plus_fraiche_est_ressemee(graine, monkeypatch):
    """Le geste du propriétaire — se reconnecter, recopier — doit prendre
    effet au run suivant, pas à la mort de la session."""
    vivant = Path(tc.profil_de_travail())
    neuf = copier_profil.FICHIERS[-1]
    # Aucune entrée ajoutée : le vivant reste COMPLET, seule la fraîcheur
    # peut déclencher le ressemis (sinon le test ne départage pas les deux
    # causes de `profil_de_travail`).
    (graine / neuf).write_bytes(b"recopie par le proprietaire")
    st = os.stat(graine)
    os.utime(graine, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert tc.semis_incomplet(str(graine), str(vivant)) is False
    assert tc.graine_plus_fraiche(str(graine), str(vivant)) is True
    tc.profil_de_travail()
    assert (vivant / neuf).read_bytes() == b"recopie par le proprietaire"
    assert tc.graine_plus_fraiche(str(graine), str(vivant)) is False


def test_une_graine_plus_ancienne_que_la_marque_n_est_pas_plus_fraiche(
        graine, tmp_path):
    vivant = tmp_path / "v"
    tc.semer(str(graine), str(vivant))
    # TOUT recule de 5 s : entrées copiables et répertoire, sans quoi une
    # entrée restée au présent rendrait la graine « plus fraîche » à juste titre.
    for chemin in [graine, *(graine / n for n in tc._entrees_copiables(str(graine)))]:
        st = os.stat(chemin)
        os.utime(chemin, ns=(st.st_atime_ns, st.st_mtime_ns - 5_000_000_000))
    assert tc.graine_plus_fraiche(str(graine), str(vivant)) is False


def test_la_marque_absente_vaut_graine_plus_fraiche(tmp_path):
    g = tmp_path / "g"
    g.mkdir()
    v = tmp_path / "v"
    v.mkdir()
    assert tc.graine_plus_fraiche(str(g), str(v)) is True


def test_une_marque_illisible_vaut_graine_plus_fraiche(graine, tmp_path):
    vivant = tmp_path / "v"
    tc.semer(str(graine), str(vivant))
    Path(str(vivant) + ".semence").write_text("pas un nombre")
    assert tc.graine_plus_fraiche(str(graine), str(vivant)) is True


def test_la_marque_est_a_cote_du_vivant_et_porte_le_mtime_de_la_graine(
        graine, tmp_path):
    vivant = tmp_path / "v"
    tc.semer(str(graine), str(vivant))
    marque = Path(str(vivant) + ".semence")
    # Pin le PLACEMENT et le contenu de la marque ; il ne garantit pas le `max`
    # (ici le répertoire est déjà le plus récent) : voir le test du geste réel.
    attendu = max(os.stat(e).st_mtime_ns
                  for e in [graine, *(graine / n for n in ("storage",
                  *copier_profil.FICHIERS, "sessionstore.jsonlz4"))])
    assert marque.read_text() == str(attendu)
    assert not (vivant / "v.semence").exists()
    assert not list(graine.glob("*.semence"))


def test_le_vivant_est_cree_en_0700(graine, tmp_path):
    """Il porte des cookies de session vivants. La graine est en 0755 et
    l'umask permissif : `copytree` recopierait ces droits sans le `chmod`."""
    os.chmod(graine, 0o755)
    ancien = os.umask(0o000)
    try:
        vivant = tmp_path / "neuf" / "v"
        tc.semer(str(graine), str(vivant))
    finally:
        os.umask(ancien)
    assert stat.S_IMODE(os.stat(vivant).st_mode) == 0o700


def test_semer_refuse_de_semer_sans_le_verrou(graine, tmp_path, monkeypatch):
    from contextlib import contextmanager

    @contextmanager
    def non_pris(*_a, **_k):
        yield False

    monkeypatch.setattr(tc, "verrou_profil", non_pris)
    vivant = tmp_path / "v"
    # `VerrouIndisponible` et non un `RuntimeError` nu : c'est le SEUL des cinq
    # refus du chemin du gardien qui signifie « rabats-toi sur la graine ». Les
    # quatre autres (profil étranger, les deux gardes de propriété d'`elaguer`,
    # vivant non inscriptible) doivent rester bruyants, donc distinguables par
    # le TYPE et non par le message.
    with pytest.raises(tc.VerrouIndisponible, match="→"):
        tc.semer(str(graine), str(vivant))
    assert not vivant.exists()


def test_semer_prend_le_verrou_exclusif(graine, tmp_path, monkeypatch):
    vus = []
    reel = tc.verrou_profil

    def espion(chemin, *, exclusif, bloquant=True):
        vus.append(exclusif)
        return reel(chemin, exclusif=exclusif, bloquant=bloquant)

    monkeypatch.setattr(tc, "verrou_profil", espion)
    tc.semer(str(graine), str(tmp_path / "v"))
    assert vus == [True]


def test_l_elagage_epargne_les_fichiers_de_session(graine, monkeypatch):
    """Review Focus 1. `_HORS_SESSION` était une liste de refus de COPIE :
    y oublier un fichier de session coûtait des octets. Devenue liste de
    SUPPRESSION dans un profil qui reste, la même erreur coûte le login."""
    vivant = tc.profil_de_travail()
    # Ce que la graine porte de session, énuméré SANS passer par
    # `_HORS_SESSION` : un test qui filtrerait par la liste testée serait
    # tautologique.
    session = set(copier_profil.FICHIERS) | {"storage", "sessionstore.jsonlz4"}
    assert session <= {e.name for e in graine.iterdir()}
    # Un fichier né dans le vivant (Firefox y écrit) doit survivre aussi.
    (Path(vivant) / "extension-preferences.json").write_bytes(b"e")
    tc.elaguer(vivant)
    for nom in session | {"extension-preferences.json"}:
        assert (Path(vivant) / nom).exists(), nom
    assert (Path(vivant) / "storage" / "etat").exists()


def test_l_elagage_supprime_les_caches(graine, monkeypatch):
    vivant = Path(tc.profil_de_travail())
    # Firefox en refabrique en tournant dans le vivant.
    for nom in ("cache2", "startupCache"):
        (vivant / nom).mkdir(exist_ok=True)
        (vivant / nom / "x").write_bytes(b"x" * 100)
    (vivant / "places.sqlite").write_bytes(b"p")
    (vivant / "places.sqlite-wal").write_bytes(b"p")
    assert tc.elaguer(str(vivant)) == 4
    for nom in ("cache2", "startupCache", "places.sqlite", "places.sqlite-wal"):
        assert not (vivant / nom).exists(), nom
    assert tc.elaguer(str(vivant)) == 0


def test_l_elagage_delie_un_lien_sans_le_suivre(graine, tmp_path):
    vivant = Path(tc.profil_de_travail())
    cible = tmp_path / "ailleurs"
    cible.mkdir()
    (cible / "precieux").write_bytes(b"p")
    (vivant / "cache2").symlink_to(cible)
    assert tc.elaguer(str(vivant)) == 1
    assert (cible / "precieux").exists()
    assert not os.path.lexists(vivant / "cache2")


def test_le_verrou_est_a_cote_du_profil_et_non_dedans(graine, tmp_path):
    """Pin le PLACEMENT du verrou (`_prendre_verrou`), pas `elaguer` : un
    `listdir(vivant)` ne peut pas voir `<vivant>.verrou`. Dedans, l'élagage ou
    un ressemis pourraient le supprimer pendant qu'on le tient."""
    vivant = tc.profil_de_travail()
    with tc.verrou_profil(vivant, exclusif=True):
        tc.elaguer(vivant)
    assert "vivant.verrou" in os.listdir(os.path.dirname(vivant))
    assert not [n for n in os.listdir(vivant) if n.endswith(".verrou")]


def test_la_graine_n_est_pas_touchee_par_un_semis(graine, monkeypatch):
    """Objectif 3. Empreinte du répertoire avant/après : identique."""
    avant = _empreinte(graine)
    vivant = tc.profil_de_travail()
    tc.elaguer(vivant)
    assert _empreinte(graine) == avant


def test_profil_de_travail_rend_none_quand_la_graine_est_inutilisable(
        tmp_path, monkeypatch):
    monkeypatch.delenv(tc.PROFIL_ENV, raising=False)
    assert tc.raison_profil_inutilisable() is not None
    assert tc.profil_de_travail() is None
    assert not os.path.exists(tc.chemin_profil_vivant())


def test_profil_de_travail_rend_le_chemin_du_vivant(graine):
    assert tc.profil_de_travail() == tc.chemin_profil_vivant()


def test_une_entree_reecrite_sans_que_le_repertoire_bouge_est_plus_fraiche(
        graine, tmp_path):
    """Le geste réel de `copier_profil.main()` : `copy2` PAR-DESSUS un fichier
    existant. Aucune entrée créée ni supprimée, donc le `mtime` du répertoire
    ne bouge pas ; `copy2` préserve en revanche le `mtime` de la source, plus
    récent que la dernière semence."""
    vivant = Path(tc.profil_de_travail())
    entree = graine / copier_profil.FICHIERS[-1]
    st_dossier = os.stat(graine)
    entree.write_bytes(b"session renouvelee")
    st = os.stat(entree)
    os.utime(entree, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    # Le répertoire est remis exactement où il était : seule l'entrée a bougé.
    os.utime(graine, ns=(st_dossier.st_atime_ns, st_dossier.st_mtime_ns))
    assert os.stat(graine).st_mtime_ns == st_dossier.st_mtime_ns
    assert tc.graine_plus_fraiche(str(graine), str(vivant)) is True
    tc.profil_de_travail()
    assert (vivant / entree.name).read_bytes() == b"session renouvelee"
    assert tc.graine_plus_fraiche(str(graine), str(vivant)) is False


def test_un_cache_recent_dans_la_graine_ne_la_rend_pas_plus_fraiche(
        graine, tmp_path):
    """Seules les entrées que la copie reprendrait comptent : un cache
    réécrit ne porte aucune session et ressèmerait pour rien."""
    vivant = Path(tc.profil_de_travail())
    st = os.stat(graine / "places.sqlite")
    os.utime(graine / "places.sqlite",
             ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert tc.graine_plus_fraiche(str(graine), str(vivant)) is False


def test_un_vivant_inutilisable_est_refuse_avec_son_remede(
        graine, tmp_path, monkeypatch):
    """Une graine absente est prévue (`None`) ; un chemin vivant cassé est une
    erreur de configuration, qu'on dit au lieu de laisser sortir une OSError."""
    fichier = tmp_path / "pas-un-dossier"
    fichier.write_text("x")
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, str(fichier))
    with pytest.raises(RuntimeError) as exc:
        tc.profil_de_travail()
    assert tc.PROFIL_VIVANT_ENV in str(exc.value) and "→" in str(exc.value)


def test_une_graine_inutilisable_prime_sur_un_vivant_inutilisable(
        tmp_path, monkeypatch):
    fichier = tmp_path / "pas-un-dossier"
    fichier.write_text("x")
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, str(fichier))
    monkeypatch.delenv(tc.PROFIL_ENV, raising=False)
    assert tc.profil_de_travail() is None


def test_elaguer_refuse_un_repertoire_sans_marque_de_semence(tmp_path):
    """La marque, écrite en dernier par `semer`, prouve que le répertoire est
    le nôtre. Sans elle (`FLIGHT_SCRAPER_LIVE_PROFILE` posé sur le vrai profil
    Firefox du propriétaire), l'élagage détruirait historique et sauvegardes."""
    etranger = tmp_path / "vrai-profil"
    (etranger / "bookmarkbackups").mkdir(parents=True)
    (etranger / "places.sqlite").write_bytes(b"historique")
    with pytest.raises(RuntimeError, match="→"):
        tc.elaguer(str(etranger))
    assert (etranger / "bookmarkbackups").exists()
    assert (etranger / "places.sqlite").exists()


def test_elaguer_refuse_un_lien(graine, tmp_path):
    vivant = tc.profil_de_travail()
    lien = tmp_path / "lien"
    lien.symlink_to(vivant)
    # La marque du lien existe : seule la garde de lien peut refuser.
    Path(str(lien) + ".semence").write_text(
        Path(vivant + ".semence").read_text())
    (Path(vivant) / "cache2").mkdir()
    with pytest.raises(RuntimeError, match="→"):
        tc.elaguer(str(lien))
    assert (Path(vivant) / "cache2").exists()


@pytest.mark.timeout(10)
def test_semer_sous_le_verrou_deja_tenu_leve_au_lieu_de_geler(graine, tmp_path):
    """Deux `open()` du même fichier dans un même processus s'excluent : un
    appelant qui tient déjà l'exclusif (contrat d'`elaguer`) puis appelle
    `semer` gèlerait en silence. Il doit lire une erreur."""
    vivant = str(tmp_path / "v")
    with tc.verrou_profil(vivant, exclusif=True) as pris:
        assert pris is True
        with pytest.raises(tc.VerrouIndisponible, match="→"):
            tc.semer(str(graine), vivant)


@pytest.mark.timeout(10)
def test_profil_de_travail_sous_le_verrou_deja_tenu_leve(graine):
    vivant = tc.chemin_profil_vivant()
    with tc.verrou_profil(vivant, exclusif=True) as pris:
        assert pris is True
        with pytest.raises(tc.VerrouIndisponible, match="→"):
            tc.profil_de_travail()


def test_un_chemin_relatif_est_rendu_absolu(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, "vivant-relatif")
    assert tc.chemin_profil_vivant() == str(tmp_path / "vivant-relatif")


def test_un_lien_sur_le_vivant_est_resolu_et_la_marque_suit(
        graine, tmp_path, monkeypatch):
    """UNE seule notion du vivant, et elle résout les liens.

    Deux chemins pour un même répertoire donneraient deux fichiers de verrou
    qui ne s'excluent pas, et deux marques de semence dont l'une manquerait
    toujours : le verrou et la marque se construisent par SUFFIXE de ce chemin.
    Un worker qui copierait par le lien pendant que le gardien écrit par la
    cible est exactement l'instantané déchiré que le verrou existe pour
    empêcher — en silence, puisque les deux `flock` réussiraient.
    """
    vrai = tmp_path / "vrai-vivant"
    vrai.mkdir()
    lien = tmp_path / "lien"
    lien.symlink_to(vrai)
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, str(lien))
    # `realpath` de l'attendu aussi : sinon ce test rougit partout où `TMPDIR`
    # est lui-même un lien, pour une raison d'environnement et non de logique.
    attendu = os.path.realpath(vrai)
    assert tc.chemin_profil_vivant() == attendu
    assert tc.profil_de_travail() == attendu
    assert (tmp_path / "vrai-vivant.semence").is_file(), "marque à côté du lien"
    assert not (tmp_path / "lien.semence").exists()
    assert (tmp_path / "vrai-vivant.verrou").is_file(), "verrou à côté du lien"
    assert not (tmp_path / "lien.verrou").exists()


def test_un_vivant_absent_sous_un_parent_lie_se_seme_au_vrai_chemin(
        graine, tmp_path, monkeypatch):
    """`realpath` d'un chemin inexistant résout ce qui existe et normalise le
    reste : le semis d'un vivant qui n'existe pas encore doit continuer de
    marcher, et atterrir au VRAI chemin — un `realpath` qui déplacerait le
    verrou refabriquerait la panne du premier tour de la tâche 1."""
    vrai_parent = tmp_path / "vrai-parent"
    vrai_parent.mkdir()
    (tmp_path / "parent-lie").symlink_to(vrai_parent)
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV,
                       str(tmp_path / "parent-lie" / "vivant"))
    assert tc.profil_de_travail() == os.path.realpath(vrai_parent / "vivant")
    assert (vrai_parent / "vivant").is_dir()
    assert (vrai_parent / "vivant.semence").is_file()


def test_semer_accepte_un_chemin_relatif(graine, tmp_path, monkeypatch):
    """`dirname("vivant")` est `""` : `makedirs("")` lèverait une OSError nue."""
    monkeypatch.chdir(tmp_path)
    tc.semer(str(graine), "vivant-direct")
    assert (tmp_path / "vivant-direct").is_dir()
    assert (tmp_path / "vivant-direct.semence").is_file()


def test_profil_de_travail_avec_un_vivant_relatif_se_seme(graine, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, "vivant-relatif")
    assert tc.profil_de_travail() == str(tmp_path / "vivant-relatif")


def test_semer_refuse_un_repertoire_qui_porte_un_cache_sans_marque(
        graine, tmp_path):
    """Un répertoire sans marque qui contient une entrée de `_HORS_SESSION`
    n'a pas pu être produit par notre semis (jamais copiée) : c'est le profil de
    quelqu'un d'autre. Le marquer fournirait à `elaguer` la preuve qu'il exige."""
    etranger = tmp_path / "vrai-profil"
    (etranger / "bookmarkbackups").mkdir(parents=True)
    (etranger / "places.sqlite").write_bytes(b"historique")
    with pytest.raises(RuntimeError, match="→") as exc:
        tc.semer(str(graine), str(etranger))
    assert "effac" in str(exc.value) and tc.PROFIL_VIVANT_ENV in str(exc.value)
    assert not Path(str(etranger) + ".semence").exists()
    assert not (etranger / copier_profil.FICHIERS[0]).exists()
    assert (etranger / "places.sqlite").read_bytes() == b"historique"


def test_un_vrai_profil_firefox_n_est_ni_seme_ni_elague(graine, monkeypatch,
                                                         tmp_path):
    """Le scénario entier : la variable pointée sur le vrai profil."""
    vrai = tmp_path / "vrai"
    (vrai / "bookmarkbackups").mkdir(parents=True)
    (vrai / "places.sqlite").write_bytes(b"historique")
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, str(vrai))
    with pytest.raises(RuntimeError):
        tc.profil_de_travail()
    with pytest.raises(RuntimeError):
        tc.elaguer(str(vrai))
    assert (vrai / "bookmarkbackups").exists()
    assert (vrai / "places.sqlite").exists()


def test_semer_accepte_un_repertoire_absent_ou_vide(graine, tmp_path):
    tc.semer(str(graine), str(tmp_path / "absent"))
    vide = tmp_path / "vide"
    vide.mkdir()
    tc.semer(str(graine), str(vide))
    assert (vide / copier_profil.FICHIERS[0]).exists()
    assert Path(str(vide) + ".semence").is_file()


def test_semer_reprend_un_semis_interrompu(graine, tmp_path):
    """Nos fichiers de session, pas de marque, aucune entrée de `_HORS_SESSION` :
    c'est ce que laisse un semis coupé avant la marque."""
    vivant = tmp_path / "v"
    tc.semer(str(graine), str(vivant))
    Path(str(vivant) + ".semence").unlink()
    (vivant / copier_profil.FICHIERS[0]).unlink()
    tc.semer(str(graine), str(vivant))
    assert (vivant / copier_profil.FICHIERS[0]).exists()
    assert Path(str(vivant) + ".semence").is_file()


def test_semer_ressème_un_vivant_a_nous_plein_de_caches(graine, tmp_path):
    """La marque tranche avant le test des entrées exclues : Firefox, tournant
    dans le vivant, y refabrique `cache2` et `places.sqlite`.

    L'assertion de ce test portait sur la SURVIVANCE de `places.sqlite` ; c'était
    un constat de la fusion du ressemis, pas la propriété visée, et la revue de
    branche a montré que la fusion était le défaut. Depuis que le ressemis
    REMPLACE, cette entrée disparaît — ce que ce test épingle, et seul, est que
    le ressemis n'est pas REFUSÉ : la marque prime sur l'empreinte d'étranger.
    On le dit donc avec ce que la graine porte et avec le refus qui ne vient pas.
    """
    vivant = tmp_path / "v"
    tc.semer(str(graine), str(vivant))
    (vivant / "cache2").mkdir()
    (vivant / "places.sqlite").write_bytes(b"p")
    tc.semer(str(graine), str(vivant))      # ne lève pas : la marque prime
    assert (vivant / copier_profil.FICHIERS[0]).exists()
    assert Path(str(vivant) + ".semence").is_file()
    assert tc.profil_de_travail() is not None


def test_elaguer_refuse_un_lien_meme_avec_un_slash_final(graine, tmp_path):
    vivant = tc.profil_de_travail()
    lien = tmp_path / "lien"
    lien.symlink_to(vivant)
    Path(str(lien) + ".semence").write_text(
        Path(vivant + ".semence").read_text())
    (Path(vivant) / "cache2").mkdir()
    with pytest.raises(RuntimeError, match="→"):
        tc.elaguer(str(lien) + "/")
    assert (Path(vivant) / "cache2").exists()


def test_un_ressemis_remplace_le_vivant_au_lieu_de_fusionner(graine, tmp_path):
    """Mesuré à la revue de branche : le ressemis FUSIONNAIT.

    `copytree(dirs_exist_ok=True)` écrase ce que la graine porte et CONSERVE
    tout le reste. Après une passe de gardien, le vivant porte les journaux et
    les segments partagés que Firefox y a écrits ; un ressemis y remettait des
    bases neuves SANS retirer les anciens — la base remplacée par celle de la
    graine, et un journal de 557 496 octets de la génération précédente
    survivant à côté. C'est, sur le vivant, l'état mixte que `copier_profil`
    REFUSE de produire sur la graine (« des écritures n'ont pas été reportées
    dans la base. Les copier séparément peut les désynchroniser »), fabriqué par
    le remède que la spec prescrit CONTRE le déchirement.

    « Une fermeture propre vide le journal » ne bornerait rien : les `-wal` et
    les `-shm` de `permissions` et de `webappsstore` ne sont JAMAIS dans
    `copier_profil.FICHIERS`, donc leur version périmée survivait à chaque
    ressemis, quelle que soit la réponse.
    """
    vivant = tmp_path / "v"
    tc.semer(str(graine), str(vivant))
    # Ce qu'une passe de gardien laisse derrière elle, patron de
    # `_ecrire_comme_firefox` (montage) : un journal de magasin, un segment
    # partagé, un fichier neuf sous un sous-répertoire que la graine porte
    # aussi, et un cache que l'élagage n'a pas pu retirer.
    (vivant / "permissions.sqlite-wal").write_bytes(b"j" * 557_496)
    (vivant / "webappsstore.sqlite-shm").write_bytes(b"s" * 32_768)
    (vivant / "storage" / "generation-1.bin").write_bytes(b"g")
    (vivant / "cache2").mkdir()

    tc.semer(str(graine), str(vivant))

    survivants = ({p.name for p in vivant.iterdir()}
                  - {p.name for p in graine.iterdir()})
    assert survivants == set(), (
        f"le ressemis a FUSIONNÉ : {sorted(survivants)} vient de la génération "
        f"précédente et la graine ne le porte pas")
    assert not (vivant / "storage" / "generation-1.bin").exists(), (
        "une entrée de la génération précédente a survécu sous un "
        "sous-répertoire que la graine porte aussi : le vidage n'est pas allé "
        "plus loin que le premier niveau")
    assert not (vivant / "cache2").exists(), (
        "un cache a survécu au ressemis ; il n'est jamais copié, donc il ne "
        "peut venir que de la génération précédente")
    assert (vivant / copier_profil.FICHIERS[0]).exists(), (
        "le vidage a eu lieu mais la copie n'a pas suivi")


def test_un_ressemis_interrompu_apres_le_vidage_est_rattrape(graine):
    """Le vidage ouvre une fenêtre, et son rattrapage s'exécute au lieu d'être
    relu : un processus qui meurt entre le vidage et la copie laisse un vivant
    VIDE sous une marque intacte (elle vit À CÔTÉ du répertoire, hors du
    vidage). La fraîcheur ne rattrape rien — la graine n'a pas bougé — donc
    c'est `semis_incomplet` qui doit le faire, et le run suivant ressème."""
    vivant = Path(tc.chemin_profil_vivant())
    tc.semer(str(graine), str(vivant))
    marque = Path(str(vivant) + ".semence")

    tc._vider_le_vivant(str(vivant))        # l'interruption, à l'instant exact

    assert list(vivant.iterdir()) == [], "le vidage n'a pas vidé"
    assert marque.is_file(), "le vidage a emporté la marque, qui est À CÔTÉ"
    assert not tc.graine_plus_fraiche(str(graine), str(vivant)), (
        "la marque survit à l'interruption, donc la règle de fraîcheur ne "
        "rattrape pas ce cas : c'est bien `semis_incomplet` qui le doit")
    assert tc.semis_incomplet(str(graine), str(vivant)) is True

    assert tc.profil_de_travail() == str(vivant)
    assert (vivant / copier_profil.FICHIERS[0]).exists(), (
        "le run suivant n'a pas ressemé le vivant vidé")


def test_un_repertoire_sans_marque_est_copie_par_dessus_et_non_vide(
        graine, tmp_path, monkeypatch):
    """Le vidage exige la MARQUE, parce que la preuve n'a pas suivi la casse.

    `_refuser_un_profil_etranger` est une empreinte de *profil Firefox* — pas
    une preuve d'authorship. Un répertoire qui n'est ni un profil Firefox ni le
    nôtre (aucune marque, aucune entrée de `_HORS_SESSION`) la passe : un
    `PROFIL_VIVANT_ENV` pointé par erreur sur un répertoire de travail, par
    exemple. Avant le correctif C1 cela coûtait sept fichiers en trop ; depuis,
    le vidage le DÉTRUIRAIT. La destructivité a changé d'ordre de grandeur, la
    preuve non — relevé à la re-revue de la passe finale.

    Donc : on ne vide que ce qu'on a semé, et la marque est cette preuve. Sans
    marque, on copie par-dessus comme avant C1 — sept fichiers en trop, jamais
    une perte. Le ressemis d'un vivant À NOUS, lui, porte sa marque et se vide
    bien : c'est le cas de C1, épinglé juste au-dessus.
    """
    etranger = tmp_path / "pas-un-profil"
    etranger.mkdir()
    (etranger / "mon-travail.txt").write_bytes(b"precieux")
    monkeypatch.setenv(tc.PROFIL_VIVANT_ENV, str(etranger))

    tc.semer(str(graine), str(etranger))

    assert (etranger / "mon-travail.txt").read_bytes() == b"precieux", (
        "un répertoire sans marque n'est pas à nous : on ne le vide pas")
    assert (etranger / "prefs.js").exists(), "la graine est copiée par-dessus"
