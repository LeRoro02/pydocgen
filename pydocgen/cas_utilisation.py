# pydocgen/cas_utilisation.py
"""Génération de diagrammes de CAS D'UTILISATION à partir du modèle statique.

Fonctionne ENTIÈREMENT À PART du diagramme de classes (V3) : module, file de
jobs, service et extrémités d'API distincts. Un seul point commun assumé :
le moteur de rendu PlantUML (uml.rendre_svg).

Honnêteté méthodologique — un diagramme de cas d'utilisation décrit des
INTENTIONS (acteurs, besoins) ; il n'existe pas dans l'AST. Ce module le
RECONSTITUE par heuristiques depuis les points d'entrée du projet :

  * routes FastAPI / Flask / Starlette  → cas « <VERBE> <chemin> »,
    acteur « Client HTTP » ;
  * commandes Click / Typer / Fire      → cas « Lancer <commande> »,
    acteur « Utilisateur (ligne de commande) » ;
  * modules __main__ / fonctions main() → cas « Lancer <projet> »,
    acteur « Utilisateur » ;
  * bibliothèque sans point d'entrée    → fonctions publiques documentées,
    acteur « Programme appelant » (repli, plafonné) ;
  * fichiers tests/                     → acteur « Testeur » (optionnel).

La sortie porte une légende qui rappelle son origine heuristique. Jamais
d'exécution du code analysé — uniquement le modèle JSON déjà produit.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

# Nombre maximum de cas affichés (lisibilité du diagramme).
MAX_CAS = 40

# racine de décorateur → verbe HTTP (FastAPI/Flask/Starlette/REST)
_VERBES_HTTP = {"get": "GET", "post": "POST", "put": "PUT", "delete": "DELETE",
                "patch": "PATCH", "head": "HEAD", "options": "OPTIONS",
                "route": "ROUTE", "api_route": "ROUTE", "websocket": "WS"}

# racines de décorateurs de commandes CLI
_RACINES_CLI = {"command", "cmd", "group"}
_MODULES_CLI = {"click", "typer", "fire"}
_MODULES_HTTP = {"fastapi", "flask", "starlette", "sanic", "responder"}


def _racine(decorateur: str) -> str:
    """`app.get("/x")` → `app.get` ; `command` → `command`."""
    return decorateur.split("(")[0].strip()


def _racine_simple(decorateur: str) -> str:
    """`app.get` → `get` ; `click.command` → `command`."""
    return _racine(decorateur).split(".")[-1]


def _chemin_http(decorateur: str) -> Optional[str]:
    """Premier argument littéral string d'un décorateur de route."""
    m = re.search(r"\(\s*[\"']([^\"']+)[\"']", decorateur)
    return m.group(1) if m else None


def _libelle(doc: Dict[str, Any], defaut: str) -> str:
    resume = (doc or {}).get("resume") or ""
    resume = resume.strip().rstrip(".:").strip()
    resume = re.split(r"[—–-]\s", resume)[0].strip() or resume
    txt = resume or defaut
    txt = re.sub(r"\s+", " ", txt)[:64]
    return txt or defaut


def _module_importes(module: Dict[str, Any]) -> List[str]:
    return [(i.get("module") or "") for i in module.get("imports", [])]


def _paquet(nom_module: str) -> str:
    return nom_module.split(".")[0] if "." in nom_module else "(racine)"


def collecter_cas(modele: Dict[str, Any],
                  include_tests: bool = False) -> List[Dict[str, Any]]:
    """Extrait les cas d'utilisation du modèle, avec leur acteur.

    Retourne une liste de dict : libelle, acteur, paquet, source, priorite
    (petit = plus fiable).
    """
    cas: List[Dict[str, Any]] = []
    vus = set()

    def ajouter(libelle: str, acteur: str, paquet: str, source: str,
                prio: int) -> None:
        cle = (libelle.lower(), acteur)
        if cle in vus:
            return
        vus.add(cle)
        cas.append({"libelle": libelle, "acteur": acteur, "paquet": paquet,
                    "source": source, "priorite": prio})

    for module in modele.get("modules", []):
        nom_mod = module.get("nom", "")
        est_test = include_tests and (
            "test" in nom_mod.split(".")[0].lower()
            or nom_mod.split(".")[0] == "tests")
        imports = _module_importes(module)
        racines_mod = {i.split(".")[0] for i in imports if i}
        web = bool(racines_mod & _MODULES_HTTP)
        cli = bool(racines_mod & _MODULES_CLI)
        paquet = _paquet(nom_mod)
        if est_test:
            continue  # les cas « tests » sont ajoutés à la fin, globalement

        # 1) points d'entrée HTTP : méthodes ET fonctions décorées
        objets = list(module.get("fonctions", []))
        for c in module.get("classes", []):
            objets.extend(c.get("methodes", []))
        for f in objets:
            for d in f.get("decorators", []):
                r = _racine_simple(d)
                if r in _VERBES_HTTP and (web or r in
                                          {"route", "api_route", "websocket"}):
                    chemin = _chemin_http(d)
                    lib = (f"{_VERBES_HTTP[r]} {chemin}" if chemin
                           else _libelle(f.get("docstring") or {},
                                         f"{f['nom']} (HTTP)"))
                    ajouter(lib, "Client HTTP", paquet,
                            f"{nom_mod}::{f['nom']}", 1)
                # Typer : @app.command("nom") porte le nom en 1er argument
                if r in _RACINES_CLI and (cli or r == "command"):
                    nom_cmd = _chemin_http(d) or f["nom"]
                    lib = _libelle(f.get("docstring") or {},
                                   f"Lancer « {nom_cmd} »")
                    ajouter(lib, "Utilisateur (ligne de commande)", paquet,
                            f"{nom_mod}::{f['nom']}", 1)

        # 2) exécution directe : module __main__ ou fonction main documentée
        if nom_mod.endswith("__main__"):
            ajouter(f"Lancer {modele.get('projet', {}).get('nom', 'le projet')}",
                    "Utilisateur", paquet, nom_mod, 2)
        else:
            for f in module.get("fonctions", []):
                if f.get("nom") == "main" and (f.get("docstring") or {}).get(
                        "resume"):
                    ajouter(_libelle(f["docstring"], "Lancer le programme"),
                            "Utilisateur", paquet,
                            f"{nom_mod}::main", 2)

    # 3) repli bibliothèque : fonctions publiques documentées (plafonné)
    if not cas:
        for module in modele.get("modules", []):
            if "test" in module.get("nom", "").split(".")[0].lower():
                continue
            for f in module.get("fonctions", []):
                if f.get("visibilite") != "publique" or f.get("nom") == "main":
                    continue
                doc = (f.get("docstring") or {}).get("resume")
                if doc:
                    ajouter(_libelle(f["docstring"], f["nom"]),
                            "Programme appelant", _paquet(module.get("nom", "")),
                            f"{module.get('nom')}::{f['nom']}", 3)
                if len(cas) >= 12:
                    break
            if len(cas) >= 12:
                break

    # 4) acteur Testeur : les fichiers de tests forment un cas global
    if include_tests:
        nb_tests = sum(1 for m in modele.get("modules", [])
                       if "test" in m.get("nom", "").lower().split(".")[0]
                       or m.get("nom", "").split(".")[0] == "tests")
        if nb_tests:
            ajouter(f"Exécuter la suite de tests ({nb_tests} module(s))",
                    "Testeur", "(tests)", "tests", 4)

    # ordre : fiabilité décroissante, puis alphabétique ; plafond global
    cas.sort(key=lambda c: (c["priorite"], c["libelle"].lower()))
    return cas[:MAX_CAS]


def generer_puml(modele: Dict[str, Any], paquet: Optional[str] = None,
                 include_tests: bool = False) -> str:
    """Diagramme de cas d'utilisation PlantUML depuis le modèle JSON."""
    nom_projet = (modele.get("projet") or {}).get("nom") or "Projet"
    cas = collecter_cas(modele, include_tests=include_tests)
    if paquet:
        cas = [c for c in cas if c["paquet"] == paquet]

    lignes = ["@startuml", "left to right direction",
              "skinparam actorStyle awesome", "",
              f'rectangle "{nom_projet}" {{']
    # identifiants courts et sûrs (mêmes précautions qu'en V3 classes)
    for i, c in enumerate(cas):
        lignes.append(f'  usecase "{_echapper(c["libelle"])}" as UC{i}')
    lignes.append("}")
    lignes.append("")
    acteurs = sorted({c["acteur"] for c in cas})
    indices: Dict[str, List[int]] = {}
    for i, c in enumerate(cas):
        indices.setdefault(c["acteur"], []).append(i)
    for j, a in enumerate(acteurs):
        lignes.append(f'actor "{_echapper(a)}" as ACT{j}')
    for j, a in enumerate(acteurs):
        for i in indices[a]:
            lignes.append(f"ACT{j} --> UC{i}")
    # (PlantUML refuse une note flottante dans un diagramme de cas : rc=200.
    #  La légende, elle, est légale partout.)
    lignes += ["", "legend right",
               "  Cas reconstitués automatiquement (points d'entrée",
               "  détectés par analyse statique) — à valider par l'analyste.",
               "endlegend", "@enduml"]
    if not cas:
        # diagramme valide mais vide de sens : on l'annonce explicitement
        lignes = ["@startuml",
                  f'title Aucun point d\'entrée détecté dans « {nom_projet} »',
                  "legend right",
                  "  Analyse statique : ni route HTTP, ni commande CLI,",
                  "  ni fonction main documentée, ni fonction publique",
                  "  documentée. Un vrai diagramme de cas d'utilisation",
                  "  se construit à partir du cahier des charges.",
                  "endlegend", "@enduml"]
    return "\n".join(lignes) + "\n"


def _echapper(txt: str) -> str:
    return txt.replace('"', "'").replace("\n", " ")


def generer_et_rendre(modele: Dict[str, Any],
                      paquet: Optional[str] = None,
                      include_tests: bool = False) -> Dict[str, Any]:
    """PUML + SVG (si le moteur PlantUML est là) — même contrat qu'uml.py."""
    puml = generer_puml(modele, paquet=paquet, include_tests=include_tests)
    from . import uml
    svg = uml.rendre_svg(puml)
    return {"puml": puml, "svg": svg,
            "moteur": "plantuml" if svg else "puml_seul"}
