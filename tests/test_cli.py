"""L'adaptateur de ligne de commande : fusion, validation, codes de sortie."""

import json

import pytest

import cli
from search_request import SearchRequestError

EXEMPLE = "data/exemples/aller-retour.json"


@pytest.fixture(autouse=True)
def drapeaux_neufs(monkeypatch):
    """Remet les deux drapeaux uniques-par-process avant chaque test.

    Sans elle, `test_un_volume_normal_ne_dit_rien` était satisfait par le
    drapeau que le test précédent venait de poser, PAS par le seuil : il
    passait même avec `MAX_CANDIDATES_WARN = 1`. Trouvé par la revue, qui l'a
    démontré en rappelant le même contrat excessif deux fois de suite.

    Même fragilité pour `_fenetre_passee_annoncee` : son test ne passait que
    parce qu'aucun test antérieur ne l'avait déclenché.
    """
    monkeypatch.setattr(cli, "_volume_annonce", False)
    monkeypatch.setattr(cli, "_fenetre_passee_annoncee", False)


def test_un_fichier_seul_construit_la_requete():
    r = cli.build_request(["--search", EXEMPLE])
    assert r.baggage == "checked"
    assert r.max_price == 5000


def test_un_drapeau_global_surcharge_le_fichier():
    r = cli.build_request(["--search", EXEMPLE, "--max-price", "3000"])
    assert r.max_price == 3000
    assert r.min_price == 200          # le reste du fichier est conservé


def test_search_absent_est_une_erreur_d_usage():
    with pytest.raises(SystemExit) as exc:
        cli.build_request([])
    assert exc.value.code == cli.EXIT_INVALID


def test_un_fichier_incomplet_nomme_toutes_ses_cles_manquantes(tmp_path):
    f = tmp_path / "partiel.json"
    f.write_text(json.dumps({"contract": "search/v1"}), encoding="utf-8")
    with pytest.raises(SearchRequestError) as exc:
        cli.build_request(["--search", str(f)])
    for cle in ("departure_from", "legs", "baggage"):
        assert cle in str(exc.value), cle


def test_un_aller_simple_est_refuse_avec_le_code_trois(tmp_path):
    """Requête bien FORMÉE que le moteur ne sait pas servir : code 3, pas 2.

    Le worker du sous-projet 4 a besoin de la distinction — une requête
    invalide repart vers l'utilisateur, une requête non servie redeviendra
    servable après une livraison sans qu'il touche à rien.
    """
    contrat = json.loads(open(EXEMPLE, encoding="utf-8").read())
    contrat["legs"] = [{k: v for k, v in contrat["legs"][0].items()
                        if k != "nights"}]
    f = tmp_path / "aller-simple.json"
    f.write_text(json.dumps(contrat), encoding="utf-8")
    with pytest.raises(cli.UnsupportedSearch) as exc:
        cli.build_request(["--search", str(f)])
    assert exc.value.reason == "search:unsupported:one-way"


def test_main_rend_deux_sur_une_requete_invalide(tmp_path, capsys):
    f = tmp_path / "partiel.json"
    f.write_text(json.dumps({"contract": "search/v1"}), encoding="utf-8")
    assert cli.main(["--search", str(f)]) == cli.EXIT_INVALID
    assert "departure_from" in capsys.readouterr().err


def test_main_rend_trois_sur_une_requete_non_servie(tmp_path, capsys):
    contrat = json.loads(open(EXEMPLE, encoding="utf-8").read())
    contrat["legs"] = [{k: v for k, v in contrat["legs"][0].items()
                        if k != "nights"}]
    f = tmp_path / "aller-simple.json"
    f.write_text(json.dumps(contrat), encoding="utf-8")
    assert cli.main(["--search", str(f)]) == cli.EXIT_UNSUPPORTED
    assert "one-way" in capsys.readouterr().err


def test_les_deux_codes_sont_distincts():
    """Les confondre ferait mentir l'interface."""
    assert cli.EXIT_INVALID != cli.EXIT_UNSUPPORTED


def test_une_fenetre_passee_est_annoncee(tmp_path, capsys):
    """Google ne rend rien pour des dates passées : le run serait perdu en
    silence."""
    contrat = json.loads(open(EXEMPLE, encoding="utf-8").read())
    contrat["departure_from"] = "2020-01-01"
    contrat["departure_to"] = "2020-02-01"
    f = tmp_path / "passe.json"
    f.write_text(json.dumps(contrat), encoding="utf-8")
    cli.build_request(["--search", str(f)])
    assert "search:window:past" in capsys.readouterr().out


def test_un_volume_de_candidats_excessif_est_annonce(monkeypatch, capsys):
    """Des dizaines de milliers de candidats, c'est des semaines de
    scraping. Le programme doit le dire AVANT de commencer."""
    import config
    monkeypatch.setattr(config, "MAX_CANDIDATES_WARN", 1)
    cli.build_request(["--search", EXEMPLE])
    assert "search:candidates:large" in capsys.readouterr().out


def test_un_volume_normal_ne_dit_rien(monkeypatch, capsys):
    import config
    monkeypatch.setattr(config, "MAX_CANDIDATES_WARN", 10 ** 9)
    cli.build_request(["--search", EXEMPLE])
    assert "search:candidates:large" not in capsys.readouterr().out


def test_un_multi_destinations_rend_trois_et_non_un_plantage(tmp_path, capsys):
    """Ruling de pré-vol : l'ordre des appels dans `build_request` est porteur.

    `candidates()` lève `NotImplementedError` au-delà de deux tronçons, et
    `_warn_volume` l'appelle. Si `unsupported_reason` ne passait pas d'abord,
    un refus propre en code 3 deviendrait un plantage — et le worker
    réessaierait indéfiniment une requête qui ne marchera jamais.
    """
    contrat = json.loads(open(EXEMPLE, encoding="utf-8").read())
    premier = dict(contrat["legs"][0])
    premier["destinations"] = ["YUL"]
    milieu = {"origins": ["YUL"], "destinations": ["LIM"],
              "weekdays": ["sat"], "nights": [20]}
    retour = {"origins": ["LIM"], "destinations": premier["origins"],
              "weekdays": ["fri"]}
    contrat["legs"] = [premier, milieu, retour]
    f = tmp_path / "multi.json"
    f.write_text(json.dumps(contrat), encoding="utf-8")
    assert cli.main(["--search", str(f)]) == cli.EXIT_UNSUPPORTED
    assert "multi-city:3" in capsys.readouterr().err


def test_un_drapeau_a_valeur_zero_surcharge_bien():
    """`--min-price 0` est légitime (la règle est `0 <= min_price`), et un
    test de vérité au lieu d'un test de présence l'ignorerait EN SILENCE :
    la valeur du fichier resterait, et l'utilisateur obtiendrait un résultat
    filtré sur un critère qu'il croyait avoir changé.

    Aucun test du brief ne passe de valeur falsy, donc la mutation
    `is not None` → vérité n'était défendue par rien. Ajouté après l'avoir
    constaté sur le harnais de mutation.
    """
    r = cli.build_request(["--search", EXEMPLE, "--min-price", "0"])
    assert r.min_price == 0


def test_l_aide_annonce_search_et_les_modes(capsys):
    """`--help` est le premier texte que lit quelqu'un, et rien ne le testait.

    L'ancienne version interceptait `--help` avant argparse : l'utilisateur ne
    voyait jamais `--search`, désormais obligatoire, et la première ligne
    annonçait un `python main.py` nu qui sort maintenant en code 2. En la
    corrigeant j'ai appelé `cli.parser()` au lieu de `cli._parser()` — une
    AttributeError qu'aucun test n'aurait vue, parce que le détecteur d'arité
    ne couvre que les appels par nom nu, pas les attributs de module.
    """
    import main

    main.print_usage()
    sortie = capsys.readouterr().out
    # Ancré sur ce que SEUL argparse imprime : mon assertion initiale sur
    # « --max-price » était satisfaite par la ligne d'exemple plus bas, donc
    # retirer l'aide d'argparse passait inaperçu. Trouvé par mutation.
    assert "usage:" in sortie
    assert "{cabin,checked}" in sortie      # les choix du drapeau --baggage
    assert "--search" in sortie
    assert "--legacy" in sortie and "--from-csv" in sortie
    assert "data/exemples/aller-retour.json" in sortie   # un exemple copiable


# ─── Un seul chargeur : les deux copies avaient divergé ───

def test_un_contrat_enveloppe_dans_un_tableau_est_une_faute_nommee(tmp_path):
    """`build_request` avait sa propre copie du chargeur et avait perdu le
    garde `isinstance(brut, dict)` de `from_json_file`.

    Un contrat enveloppé dans un tableau — le réflexe de quelqu'un qui pense
    « liste de recherches » — sortait en `AttributeError` et code 1. Trouvé
    par la revue, qui a aussi relevé que la copie GARDÉE était la seule
    testée, et la copie qui TOURNE la seule à ne pas l'être.
    """
    f = tmp_path / "enveloppe.json"
    contrat = json.loads(open(EXEMPLE, encoding="utf-8").read())
    f.write_text(json.dumps([contrat]), encoding="utf-8")
    with pytest.raises(SearchRequestError) as exc:
        cli.build_request(["--search", str(f)])
    assert "objet JSON" in str(exc.value)
    assert cli.main(["--search", str(f)]) == cli.EXIT_INVALID


def test_un_fichier_absent_passe_par_le_chemin_cli(tmp_path):
    """La spec §10 demandait ce test sur l'adaptateur ; il avait été écrit
    contre `from_json_file`, que plus aucun chemin de production n'emprunte."""
    with pytest.raises(SearchRequestError) as exc:
        cli.build_request(["--search", str(tmp_path / "absent.json")])
    assert "absent.json" in str(exc.value)
    assert cli.main(["--search", str(tmp_path / "absent.json")]) == cli.EXIT_INVALID


def test_un_json_mal_forme_passe_par_le_chemin_cli(tmp_path):
    f = tmp_path / "casse.json"
    f.write_text("{ ceci n'est pas du json", encoding="utf-8")
    with pytest.raises(SearchRequestError) as exc:
        cli.build_request(["--search", str(f)])
    assert "JSON mal formé" in str(exc.value)
    assert cli.main(["--search", str(f)]) == cli.EXIT_INVALID


def test_le_volume_ne_s_annonce_qu_une_fois_par_process(monkeypatch, capsys):
    """Unique par process, et c'est le second appel qui le prouve."""
    import config

    monkeypatch.setattr(config, "MAX_CANDIDATES_WARN", 1)
    cli.build_request(["--search", EXEMPLE])
    premier = capsys.readouterr().out
    cli.build_request(["--search", EXEMPLE])
    second = capsys.readouterr().out
    assert "search:candidates:large" in premier
    assert "search:candidates:large" not in second


def test_les_deux_causes_sont_independantes(monkeypatch, capsys, tmp_path):
    """« Un drapeau par cause, qui n'en consomme aucun autre » est une
    contrainte du projet, et rien ne la testait ici.

    Un volume excessif ne doit pas faire taire l'avertissement de fenêtre
    passée, et réciproquement.
    """
    import config

    monkeypatch.setattr(config, "MAX_CANDIDATES_WARN", 1)
    cli.build_request(["--search", EXEMPLE])
    assert "search:candidates:large" in capsys.readouterr().out

    contrat = json.loads(open(EXEMPLE, encoding="utf-8").read())
    contrat["departure_from"] = "2020-01-01"
    contrat["departure_to"] = "2020-02-01"
    f = tmp_path / "passe.json"
    f.write_text(json.dumps(contrat), encoding="utf-8")
    cli.build_request(["--search", str(f)])
    sortie = capsys.readouterr().out
    assert "search:window:past" in sortie, "le volume a consommé la fenêtre"
