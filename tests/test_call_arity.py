"""Tout appel doit s'accorder à la signature qu'il vise.

Pourquoi ce test existe : la revue de branche du sous-projet 1 a trouvé DEUX
appels qui n'avaient pas suivi un changement de signature, et les deux
faisaient planter le point d'entrée par défaut avant le premier appel réseau.
Aucun test ne les traversait — les orchestrateurs réseau sont remplacés par
des `lambda *a, **k` dans les tests, qui avalent n'importe quelle arité.

C'est la classe de défaut que tout refactor de propagation produit, et les
sous-projets 2 à 4 changeront encore des signatures. Un test statique la
ferme définitivement, sans demander de couture d'injection ni d'appel réseau.

Portée : les appels par nom nu vers une fonction définie au niveau module,
qu'elle soit dans le même fichier ou importée par `from X import f`. L'un des
deux défauts était intra-module, l'autre inter-module — couvrir seulement le
premier n'aurait attrapé que la moitié. Pas d'appels de méthode, pas d'alias
d'import, pas de `getattr` : cette portée ne produit aucun faux positif, ce
qui compte plus qu'une couverture large qu'on finirait par désactiver.
"""

import ast
import pathlib

RACINE = pathlib.Path(__file__).resolve().parent.parent

#: `tests/` est exclu : un test est libre d'appeler ce qu'il veut avec des
#: doublures, et c'est même tout l'intérêt des doublures.
EXCLUS = {".venv", "tests", "__pycache__", ".superpowers", "data", "docs"}


def _modules(racine: pathlib.Path = RACINE) -> list[pathlib.Path]:
    return [
        c for c in sorted(racine.rglob("*.py"))
        if not any(p in EXCLUS for p in c.relative_to(racine).parts)
    ]


def _nom_pointe(chemin: pathlib.Path, racine: pathlib.Path) -> str:
    rel = chemin.relative_to(racine).with_suffix("")
    return ".".join(rel.parts)


def _signatures_du_module(arbre: ast.Module) -> dict[str, ast.arguments]:
    return {
        n.name: n.args
        for n in arbre.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def _imports_de_fonctions(arbre: ast.Module) -> dict[str, tuple[str, str]]:
    """nom local → (module source, nom d'origine), pour `from X import f`.

    Les alias (`import f as g`) sont IGNORÉS : les résoudre demanderait de
    suivre les renommages, et aucun n'existe dans ce dépôt. Mieux vaut un
    angle mort déclaré qu'une résolution approximative.
    """
    out = {}
    for n in ast.walk(arbre):
        if isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            for a in n.names:
                if a.asname is None and a.name != "*":
                    out[a.name] = (n.module, a.name)
    return out


def _fautes(args: ast.arguments, appel: ast.Call, ou: str, nom: str) -> list[str]:
    # Un dépliage (`*liste`, `**dict`) rend l'arité indécidable statiquement.
    if any(isinstance(a, ast.Starred) for a in appel.args):
        return []
    if any(k.arg is None for k in appel.keywords):
        return []

    positionnels = args.posonlyargs + args.args
    noms = [a.arg for a in positionnels]
    requis = noms[:len(positionnels) - len(args.defaults)]
    donnes_par_nom = {k.arg for k in appel.keywords}
    n_donnes = len(appel.args)
    out = []

    if args.vararg is None and n_donnes > len(positionnels):
        return [f"{ou}:{appel.lineno} {nom}() reçoit {n_donnes} arguments "
                f"positionnels pour {len(positionnels)} paramètres"]

    for i, p in enumerate(requis):
        if i >= n_donnes and p not in donnes_par_nom:
            out.append(f"{ou}:{appel.lineno} {nom}() ne reçoit pas son "
                       f"paramètre requis {p!r}")

    kw_sans_defaut = [
        k.arg for k, d in zip(args.kwonlyargs, args.kw_defaults or []) if d is None
    ]
    for p in kw_sans_defaut:
        if p not in donnes_par_nom:
            out.append(f"{ou}:{appel.lineno} {nom}() ne reçoit pas son "
                       f"mot-clé obligatoire {p!r}")
    return out


def fautes_d_arite(racine: pathlib.Path = RACINE) -> list[str]:
    """Toutes les discordances appel/signature de l'arbre, nommées."""
    chemins = _modules(racine)
    arbres = {
        _nom_pointe(c, racine): ast.parse(c.read_text(encoding="utf-8"))
        for c in chemins
    }
    signatures = {m: _signatures_du_module(a) for m, a in arbres.items()}

    out = []
    for chemin in chemins:
        module = _nom_pointe(chemin, racine)
        arbre = arbres[module]
        locales = signatures[module]
        importees = _imports_de_fonctions(arbre)
        ou = str(chemin.relative_to(racine))

        for noeud in ast.walk(arbre):
            if not isinstance(noeud, ast.Call) or not isinstance(noeud.func, ast.Name):
                continue
            nom = noeud.func.id
            args = locales.get(nom)
            if args is None and nom in importees:
                src, origine = importees[nom]
                args = signatures.get(src, {}).get(origine)
            if args is not None:
                out.extend(_fautes(args, noeud, ou, nom))
    return out


def test_aucun_appel_ne_contredit_sa_signature():
    """Le test qui aurait attrapé les deux plantages de la revue.

    Il échoue en NOMMANT fichier, ligne, fonction et paramètre manquant — de
    quoi corriger sans avoir à chercher.
    """
    assert fautes_d_arite() == [], "\n".join([""] + fautes_d_arite())


def test_le_detecteur_voit_un_appel_intra_module_fautif(tmp_path):
    """Un test sur le test : sans lui, un détecteur cassé rendrait toujours
    une liste vide et le premier test passerait pour toujours."""
    (tmp_path / "fautif.py").write_text(
        "def cible(a, b, c):\n    return a\n\n\n"
        "def appelant():\n    return cible(1, 2)\n", encoding="utf-8")
    fautes = fautes_d_arite(tmp_path)
    assert len(fautes) == 1
    assert "cible()" in fautes[0] and "'c'" in fautes[0]


def test_le_detecteur_voit_un_appel_inter_module_fautif(tmp_path):
    """Le cas exact du second plantage de la revue : l'appelant importe la
    fonction d'un autre module, et son arité a changé là-bas."""
    (tmp_path / "source.py").write_text(
        "def cible(request, *, force=False):\n    return request\n",
        encoding="utf-8")
    (tmp_path / "appelant.py").write_text(
        "from source import cible\n\n\n"
        "def go():\n    return cible()\n", encoding="utf-8")
    fautes = fautes_d_arite(tmp_path)
    assert len(fautes) == 1
    assert "appelant.py" in fautes[0] and "'request'" in fautes[0]


def test_le_detecteur_ne_se_plaint_pas_d_un_appel_correct(tmp_path):
    (tmp_path / "sain.py").write_text(
        "def cible(a, b, c=3, *, d=4):\n    return a\n\n\n"
        "def appelant():\n    return cible(1, b=2, d=9)\n", encoding="utf-8")
    assert fautes_d_arite(tmp_path) == []


def test_le_detecteur_se_tait_sur_un_depliage(tmp_path):
    """`cible(*args)` est indécidable statiquement : se taire plutôt que
    produire un faux positif, sans quoi le test finirait désactivé."""
    (tmp_path / "deplie.py").write_text(
        "def cible(a, b, c):\n    return a\n\n\n"
        "def appelant(args):\n    return cible(*args)\n", encoding="utf-8")
    assert fautes_d_arite(tmp_path) == []
