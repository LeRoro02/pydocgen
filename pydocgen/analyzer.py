"""Moteur d'analyse statique : code source Python → ``ModeleCode``.

Sécurité (exigence du cahier des charges) : le code analysé n'est JAMAIS
importé ni exécuté. Seule la bibliothèque standard ``ast`` est utilisée —
parsing en lecture seule, tolérante aux fichiers illisibles ou invalides
(chaque erreur est consignée sans interrompre l'analyse).

Contenu du module :
    - ``AnalyseurStatique``   : parcours de projet + extraction AST → ``Module``
    - ``_resoudre_relations`` : déduction héritage / association / instanciation
"""

from __future__ import annotations

import ast
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import docstrings
from .models import (
    Analyse,
    Association,
    Attribut,
    Classe,
    ErreurAnalyse,
    Fonction,
    ImportInfo,
    Methode,
    ModeleCode,
    Module,
    Param,
    Projet,
    StatutAnalyse,
)

#: Répertoires jamais parcourus (environnement, VCS, artefacts de build).
DEFAULT_EXCLUDES = frozenset({
    "__pycache__", ".git", ".hg", ".svn", ".venv", "venv", "env", ".tox",
    "node_modules", "build", "dist", ".eggs", ".idea", ".vscode",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", "site-packages",
})

#: Tokens d'annotation ignorés lors de la déduction d'associations
#: (conteneurs, typing, types primitifs).
_IGNORE_ANNOTATION_TOKENS = frozenset({
    "Optional", "List", "Dict", "Set", "FrozenSet", "Tuple", "Union",
    "Iterable", "Iterator", "Sequence", "Generator", "Mapping",
    "MutableMapping", "Callable", "Awaitable", "Coroutine", "Any", "Type",
    "Deque", "DefaultDict", "OrderedDict", "Literal", "Annotated",
    "ClassVar", "Final", "InitVar", "None", "str", "int", "float", "bool",
    "bytes", "bytearray", "complex", "object", "type", "list", "dict",
    "set", "tuple", "frozenset",
})

_TRUNC = 80  # longueur max des expressions source conservées


# ---------------------------------------------------------------------------
# Petits utilitaires AST
# ---------------------------------------------------------------------------

def _unparse(node: Optional[ast.AST]) -> Optional[str]:
    """Représentation source d'un noeud AST, tronquée — jamais évaluée."""
    if node is None:
        return None
    try:
        return ast.unparse(node)[:_TRUNC]
    except Exception:
        return None


def _visibilite(nom: str) -> str:
    if nom.startswith("__") and nom.endswith("__") and len(nom) > 4:
        return "speciale"
    if nom.startswith("_"):
        return "privee"
    return "publique"


def _statut_methode(decorateurs: List[str]) -> str:
    racines = {d.split("(")[0].split(".")[-1] for d in decorateurs if d}
    if "staticmethod" in racines:
        return "staticmethod"
    if "classmethod" in racines:
        return "classmethod"
    if racines & {"property", "cached_property"}:
        return "propriete"
    if racines & {"abstractmethod", "abstractproperty", "overload"}:
        return "abstraite"
    return "concrete"


def _params_depuis_arguments(a: ast.arguments) -> List[Param]:
    """Extraction complète des paramètres (y compris ``*args``/``**kwargs``)."""
    params: List[Param] = []
    positions = ([(p, "positionnel_seul") for p in getattr(a, "posonlyargs", [])]
                 + [(p, "positionnel") for p in a.args])
    n_defauts = len(a.defaults)
    premier_defaut = len(positions) - n_defauts
    for i, (p, genre) in enumerate(positions):
        defaut = None
        if i >= premier_defaut:
            defaut = _unparse(a.defaults[i - premier_defaut])
        params.append(Param(nom=p.arg, annotation=_unparse(p.annotation),
                            defaut=defaut, kind=genre))
    if a.vararg:
        params.append(Param(nom=a.vararg.arg, annotation=_unparse(a.vararg.annotation),
                            kind="variable"))
    for i, p in enumerate(a.kwonlyargs):
        defaut = None
        if i < len(a.kw_defaults) and a.kw_defaults[i] is not None:
            defaut = _unparse(a.kw_defaults[i])
        params.append(Param(nom=p.arg, annotation=_unparse(p.annotation),
                            defaut=defaut, kind="mot_cle"))
    if a.kwarg:
        params.append(Param(nom=a.kwarg.arg, annotation=_unparse(a.kwarg.annotation),
                            kind="mot_cle_seul"))
    return params


def _est_self(attr: ast.Attribute) -> bool:
    return isinstance(attr.value, ast.Name) and attr.value.id == "self"


def _attributs_instance(node: ast.AST) -> List[Tuple[int, str, Optional[str], Optional[str]]]:
    """Affectations ``self.x = ...`` / ``self.x: T = ...`` du corps d'une fonction.

    Retourne (ligne, nom, annotation, valeur) trié par ligne d'apparition.
    """
    trouves: List[Tuple[int, str, Optional[str], Optional[str]]] = []
    for n in ast.walk(node):
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Attribute) and _est_self(n.target):
            trouves.append((n.lineno, n.target.attr, _unparse(n.annotation), _unparse(n.value)))
        elif isinstance(n, ast.Assign):
            for cible in n.targets:
                noms: List[str] = []
                if isinstance(cible, ast.Attribute) and _est_self(cible):
                    noms = [cible.attr]
                elif isinstance(cible, (ast.Tuple, ast.List)):
                    noms = [t.attr for t in cible.elts
                            if isinstance(t, ast.Attribute) and _est_self(t)]
                for nom in noms:
                    trouves.append((n.lineno, nom, None, _unparse(n.value)))
    trouves.sort(key=lambda t: (t[0], t[1]))
    return trouves


def complexite_cyclomatique(node: ast.AST) -> int:
    """Complexité cyclomatique de McCabe : 1 + nombre de décisions.

    Comptent : ``if``/ternaires, ``while``, ``for``, ``except``, ``match``
    (1 + ses branches), ``and``/``or`` (un par opérande suppl.), les
    compréhensions (une par clause ``for``). Les corps de fonctions/méthodes
    et classes imbriquées sont EXCLUS : ils seront notés séparément, sinon la
    complexité d'un module exploserait sans information.
    """
    c = 1
    pile = list(ast.iter_child_nodes(node))
    while pile:
        n = pile.pop()
        if isinstance(n, (ast.If, ast.IfExp, ast.While, ast.For,
                          ast.AsyncFor, ast.ExceptHandler)):
            c += 1
        elif isinstance(n, ast.Match):
            c += 1 + max(0, len(n.cases) - 1)
        elif isinstance(n, ast.BoolOp):
            c += len(n.values) - 1
        elif isinstance(n, (ast.ListComp, ast.SetComp, ast.DictComp,
                            ast.GeneratorExp)):
            c += len(n.generators)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef,
                          ast.ClassDef, ast.Lambda)):
            continue                      # corps imbriqué noté à part
        pile.extend(ast.iter_child_nodes(n))
    return c


def _infos_signature(node, methode: bool = False) -> Dict:
    """Éléments communs à toute définition de fonction/méthode.

    Pour une méthode, le premier paramètre implicite (``self``/``cls``) est
    retiré : il n'a pas de sens dans un diagramme UML ni dans une doc.
    """
    params = _params_depuis_arguments(node.args)
    if methode and params and params[0].nom in ("self", "cls") \
            and params[0].kind in ("positionnel", "positionnel_seul"):
        params = params[1:]
    doc = docstrings.parse(ast.get_docstring(node))
    for p in params:
        if p.nom in doc.params:
            p.doc = doc.params[p.nom]
    return {
        "params": params,
        "retour": _unparse(node.returns),
        "docstring": doc,
        "decorators": [d for d in (_unparse(x) for x in node.decorator_list) if d],
        "async_": isinstance(node, ast.AsyncFunctionDef),
        "complexite": complexite_cyclomatique(node),
    }


# ---------------------------------------------------------------------------
# Extraction : classes, fonctions, modules
# ---------------------------------------------------------------------------

def _classe_depuis_noeud(node: ast.ClassDef, module_nom: str,
                         prefix: str = "") -> Tuple[Classe, List[Classe]]:
    """Extrait une classe (+ ses classes imbriquées remontées vers le module)."""
    qualname = f"{module_nom}.{prefix}{node.name}"
    fin = node.end_lineno or node.lineno
    c = Classe(
        nom=node.name,
        qualname=qualname,
        bases=[b for b in (_unparse(x) for x in node.bases) if b],
        docstring=docstrings.parse(ast.get_docstring(node)),
        ligne=node.lineno,
        nb_lignes=fin - node.lineno + 1,
        classe_interne=bool(prefix),
    )
    c.docstring.lignes = [node.lineno, fin]

    paires: List[Tuple[Methode, object]] = []   # (objet Modèle, noeud AST)
    imbriquees: List[Classe] = []
    for stmt in node.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            sig = _infos_signature(stmt, methode=True)
            m = Methode(
                nom=stmt.name,
                statut=_statut_methode(sig["decorators"]),
                visibilite=_visibilite(stmt.name),
                ligne=stmt.lineno,
                nb_lignes=(stmt.end_lineno or stmt.lineno) - stmt.lineno + 1,
                **sig,
            )
            paires.append((m, stmt))
        elif isinstance(stmt, ast.ClassDef):
            s, ssous = _classe_depuis_noeud(stmt, module_nom, f"{prefix}{node.name}.")
            imbriquees.append(s)
            imbriquees.extend(ssous)
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            c.attributs.append(Attribut(
                nom=stmt.target.id,
                annotation=_unparse(stmt.annotation),
                valeur_defaut=_unparse(stmt.value),
                portee="classe",
                ligne=stmt.lineno,
            ))
        elif isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                if isinstance(t, ast.Name):
                    c.attributs.append(Attribut(
                        nom=t.id, valeur_defaut=_unparse(stmt.value),
                        portee="classe", ligne=stmt.lineno))

    # Attributs d'instance : self.x détectés dans toutes les méthodes.
    # Si l'affectation est non annotée mais affecte un paramètre annoté
    # (``def __init__(self, parent: T): self.parent = parent``), l'annotation
    # du paramètre est propagée à l'attribut — très fréquent et utile à l'UML.
    vus = {a.nom for a in c.attributs}
    for m, stmt in sorted(paires, key=lambda pm: pm[0].ligne):
        par_nom = {p.nom: p for p in m.params}
        for ligne, nom, annotation, valeur in _attributs_instance(stmt):
            if nom in vus:
                continue
            if annotation is None and valeur:
                im = re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", valeur)
                if im and im.group(0) in par_nom:
                    annotation = par_nom[im.group(0)].annotation
            vus.add(nom)
            c.attributs.append(Attribut(
                nom=nom, annotation=annotation, valeur_defaut=valeur,
                portee="instance", ligne=ligne))
    c.methodes = [m for m, _ in paires]

    # Fusion des attributs uniquement documentés (section "Attributes:")
    for nom, pd in c.docstring.attributs.items():
        existant = next((a for a in c.attributs if a.nom == nom), None)
        if existant is not None:
            existant.doc = pd
        else:
            c.attributs.append(Attribut(nom=nom, doc=pd, portee="instance"))

    return c, imbriquees


def _fonction_depuis_noeud(node, module_nom: str) -> Fonction:
    sig = _infos_signature(node)
    return Fonction(
        nom=node.name,
        qualname=f"{module_nom}.{node.name}",
        visibilite=_visibilite(node.name),
        ligne=node.lineno,
        nb_lignes=(node.end_lineno or node.lineno) - node.lineno + 1,
        **sig,
    )


def _import_infos(stmt) -> List[ImportInfo]:
    if isinstance(stmt, ast.Import):
        return [ImportInfo(module=a.name,
                           noms=[a.asname] if a.asname else [],
                           niveau=0, ligne=stmt.lineno)
                for a in stmt.names]
    if isinstance(stmt, ast.ImportFrom):
        return [ImportInfo(
            module=stmt.module or "",
            noms=[a.asname or a.name for a in stmt.names],
            niveau=stmt.level or 0,
            ligne=stmt.lineno)]
    return []


def _module_depuis_arbre(tree: ast.Module, source: str,
                         chemin: str, nom_module: str) -> Module:
    mod = Module(nom=nom_module, chemin=chemin,
                 nb_lignes=source.count("\n") + 1,
                 lignes_code=sum(1 for ln in source.splitlines()
                                 if ln.strip() and not ln.strip().startswith("#")))
    mod.docstring = docstrings.parse(ast.get_docstring(tree))
    for stmt in tree.body:
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            mod.imports.extend(_import_infos(stmt))
        elif isinstance(stmt, ast.ClassDef):
            c, imbriquees = _classe_depuis_noeud(stmt, nom_module)
            mod.classes.append(c)
            mod.classes.extend(imbriquees)
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            mod.fonctions.append(_fonction_depuis_noeud(stmt, nom_module))
        elif isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                if isinstance(t, ast.Name):
                    mod.constantes.append(t.id)
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            mod.constantes.append(stmt.target.id)
    return mod


# ---------------------------------------------------------------------------
# Déduction des relations UML (héritage, association, instanciation)
# ---------------------------------------------------------------------------

def _detecter_base(racine: Path) -> Path:
    """Racine de paquet à utiliser pour nommer les modules (correction layout ``src/``).

    Si ``racine/src`` existe et contient du Python, c'est ``src/`` qui est la
    vraie racine du (des) paquet(s) : sans cela, les modules seraient nommés
    ``src.monpaquet.x`` au lieu de ``monpaquet.x``.
    """
    src = racine / "src"
    if src.is_dir() and any(src.rglob("*.py")):
        return src
    return racine


def _resoudre_relations(modele: ModeleCode) -> None:
    """Complète ``modele.relations`` à partir du modèle des classes."""
    index_qual: Dict[str, Classe] = {}
    index_court: Dict[str, List[Classe]] = {}
    for m in modele.modules:
        for c in m.classes:
            index_qual[c.qualname] = c
            index_court.setdefault(c.nom, []).append(c)

    def resoudre(nom_brut: str, module_nom: str) -> Optional[Classe]:
        nom = (nom_brut or "").strip().strip("\"'")
        if not nom:
            return None
        if nom in index_qual:
            return index_qual[nom]
        cand = f"{module_nom}.{nom}"
        if cand in index_qual:
            return index_qual[cand]
        candidats = index_court.get(nom.split(".")[-1]) or []
        if len(candidats) == 1:
            return candidats[0]
        if candidats:
            within = [c for c in candidats if c.qualname.rsplit(".", 1)[0] == module_nom]
            return within[0] if within else None
        return None

    vus = set()
    relations: List[Association] = []

    def ajouter(source: str, cible: str, type_: str, detail: str = "") -> None:
        cle = (source, cible, type_, detail)
        if cle not in vus:
            vus.add(cle)
            relations.append(Association(source=source, cible=cible,
                                         type=type_, detail=detail))

    for m in modele.modules:
        for c in m.classes:
            # Héritage (classes mères ; les bases externes sont marquées)
            for base in c.bases:
                cible = resoudre(base.split("[")[0], m.nom)
                if cible is not None and cible.qualname != c.qualname:
                    ajouter(c.qualname, cible.qualname, "herite_de", base)
                elif cible is None:
                    ajouter(c.qualname, base, "herite_de", "externe")
            # Associations / instanciations via les attributs
            for a in c.attributs:
                lie = False
                if a.annotation:
                    for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", a.annotation):
                        if tok in _IGNORE_ANNOTATION_TOKENS:
                            continue
                        cible = resoudre(tok, m.nom)
                        if cible is not None and cible.qualname != c.qualname:
                            ajouter(c.qualname, cible.qualname, "allie_a", a.nom)
                            lie = True
                            break
                if not lie and a.valeur_defaut:
                    im = re.match(r"^([A-Za-z_][A-Za-z0-9_.]*)\s*\(", a.valeur_defaut)
                    if im:
                        cible = resoudre(im.group(1), m.nom)
                        if cible is not None and cible.qualname != c.qualname:
                            ajouter(c.qualname, cible.qualname, "instancie", a.nom)

    modele.relations = relations


# ---------------------------------------------------------------------------
# Analyseur public
# ---------------------------------------------------------------------------

class AnalyseurStatique:
    """Moteur d'analyse statique de projets Python (lecture seule).

    Parameters
    ----------
    exclure :
        Noms de répertoires supplémentaires à ignorer.
    taille_max :
        Taille maximale (octets) d'un fichier analysé — au-delà, erreur consignée.
    """

    def __init__(self, exclure=None, taille_max: int = 2_000_000) -> None:
        self.exclusions = set(DEFAULT_EXCLUDES) | set(exclure or [])
        self.taille_max = taille_max

    # -- Parcours du projet ---------------------------------------------------

    def _exclu_repertoire(self, chemin: Path) -> bool:
        nom = chemin.name
        if nom in self.exclusions:
            return True
        if nom.startswith(".") and nom not in {".", ".."}:
            return True
        return os.path.islink(chemin)

    def _collecter(self, racine: Path) -> List[Path]:
        fichiers: List[Path] = []
        for root, dirs, names in os.walk(racine, followlinks=False):
            dirs[:] = sorted(d for d in dirs
                             if not self._exclu_repertoire(Path(root) / d))
            for name in sorted(names):
                if name.endswith(".py"):
                    fichiers.append(Path(root) / name)
        return fichiers

    def _nom_module(self, fichier: Path, base: Path,
                    ref: Optional[Path] = None) -> str:
        # Fichier hors de la base (ex. tests/ au niveau racine) : nom relatif à la racine.
        if base not in fichier.parents:
            base = ref if (ref and ref in fichier.parents) else fichier.parent
        rel = fichier.relative_to(base)
        parts = list(rel.parts)
        if parts and parts[-1] == "__init__.py":
            parts.pop()
        parts = [p[:-3] if p.endswith(".py") else p for p in parts]
        return ".".join(parts) if parts else base.name

    # -- Points d'entrée publics ---------------------------------------------

    def analyser_source(self, source: str, chemin: str = "<source>",
                        nom_module: str = "source") -> Module:
        """Analyse un contenu source unique (utile pour tests et extraits)."""
        tree = ast.parse(source)
        return _module_depuis_arbre(tree, source, chemin, nom_module)

    def analyser_projet(self, racine, nom_projet: Optional[str] = None,
                        base=None) -> ModeleCode:
        """Analyse récursivement un dossier (ou un fichier) Python.

        Les fichiers invalides/illisibles sont consignés dans
        ``modele.erreurs`` et n'interrompent jamais l'analyse.

        ``base`` : répertoire servant de racine aux noms de modules.
        Par défaut, détection automatique du layout ``src/`` (sinon, la
        racine elle-même). Peut être fourni explicitement (dossier sous
        ``racine``), ce qu'expose l'option CLI ``--base``.
        """
        racine = Path(racine).resolve()
        if racine.is_file():
            base, ref, fichiers = racine.parent, racine.parent, [racine]
        elif racine.is_dir():
            base = Path(base).resolve() if base is not None else _detecter_base(racine)
            if base != racine and racine not in base.parents:
                raise ValueError(
                    f"La base ({base}) doit être située sous la racine ({racine}).")
            ref, fichiers = racine, self._collecter(racine)
        else:
            raise FileNotFoundError(f"Chemin introuvable : {racine}")

        modele = ModeleCode(
            projet=Projet(nom=nom_projet or racine.name, racine=str(racine)),
        )
        modele.analyse = Analyse(statut=StatutAnalyse.EN_COURS,
                                 debut=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        t0 = time.perf_counter()

        for fichier in fichiers:
            rel = fichier.relative_to(ref).as_posix() if ref in fichier.parents \
                else fichier.name
            try:
                taille = fichier.stat().st_size
                if taille > self.taille_max:
                    raise ValueError(f"Fichier trop volumineux ({taille} octets)")
                source = fichier.read_text(encoding="utf-8", errors="replace")
                module = self.analyser_source(source, chemin=rel,
                                              nom_module=self._nom_module(fichier, base, ref))
                modele.modules.append(module)
            except SyntaxError as exc:
                modele.erreurs.append(ErreurAnalyse(
                    chemin=rel, message=f"SyntaxError : {exc.msg}", ligne=exc.lineno))
            except (OSError, ValueError, UnicodeDecodeError) as exc:
                modele.erreurs.append(ErreurAnalyse(chemin=rel, message=str(exc)))

        modele.modules.sort(key=lambda m: m.nom)
        _resoudre_relations(modele)

        modele.analyse.statut = StatutAnalyse.TERMINEE
        modele.analyse.fin = datetime.now(timezone.utc).isoformat(timespec="seconds")
        modele.analyse.duree_secondes = time.perf_counter() - t0
        modele.analyse.nb_fichiers_analyses = len(modele.modules)
        modele.analyse.nb_fichiers_erreurs = len(modele.erreurs)
        modele.projet.nb_fichiers_py = len(fichiers)
        return modele
