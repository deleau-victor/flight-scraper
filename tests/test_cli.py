"""L'adaptateur de ligne de commande : fusion, validation, codes de sortie."""

import json

import pytest

import cli
from search_request import SearchRequestError

EXEMPLE = "data/exemples/aller-retour.json"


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
