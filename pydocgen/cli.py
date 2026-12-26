"""Interface en ligne de commande PyDocGen V1.

Usage :
    python -m pydocgen analyser <dossier_ou_fichier> [options]

Sorties :
    - par défaut : résumé lisible de l'analyse ;
    - ``--json`` : modèle complet JSON sur stdout ;
    - ``-o FICHIER`` : modèle JSON écrit dans un fichier + résumé.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .analyzer import AnalyseurStatique
from .models import ModeleCode


def _resume(modele: ModeleCode) -> str:
    s = modele.stats()
    a = modele.analyse
    lignes = [
        f"Projet         : {modele.projet.nom}  ({modele.projet.racine})",
        f"Analyse        : {a.statut.value} en {s['duree_secondes']:.3f} s",
        f"Fichiers vus   : {modele.projet.nb_fichiers_py}",
        f"Modules        : {s['modules']}  ({s['lignes_total']} lignes analysées)",
        f"Classes        : {s['classes']}  ({s['classes_documentees']} avec docstring)",
        f"Méthodes       : {s['methodes']}",
        f"Fonctions      : {s['fonctions']}",
        f"Attributs      : {s['attributs']}",
        f"Relations UML  : {s['relations']}  (héritage / association / instanciation)",
        f"Erreurs        : {s['erreurs']}",
    ]
    for e in modele.erreurs:
        pos = f" (ligne {e.ligne})" if e.ligne else ""
        lignes.append(f"  ! {e.chemin}{pos} : {e.message}")
    return "\n".join(lignes)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="pydocgen",
        description="PyDocGen — analyse statique AST de projets Python "
                    "(lecture seule, aucune exécution du code analysé).",
    )
    ap.add_argument("--version", action="version",
                    version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="commande", required=True)

    an = sub.add_parser("analyser",
                        help="Analyse statiquement un dossier ou un fichier Python.")
    an.add_argument("cible", help="Dossier racine du projet (ou fichier .py).")
    an.add_argument("-o", "--sortie", metavar="FICHIER",
                    help="Écrire le modèle JSON dans ce fichier.")
    an.add_argument("--json", action="store_true",
                    help="Afficher le modèle JSON complet sur stdout.")
    an.add_argument("--indent", type=int, default=2,
                    help="Indentation JSON (défaut : 2).")
    an.add_argument("--exclure", action="append", default=[], metavar="DOSSIER",
                    help="Nom de répertoire à exclure (répétable).")
    an.add_argument("--base", metavar="DOSSIER",
                    help="Racine des noms de modules (ex. sous-dossier src). "
                         "Par défaut : détection automatique du layout src/.")

    srv = sub.add_parser("serve",
                         help="Démarre l'API HTTP (FastAPI/uvicorn) — nécessite les dépendances serveur.")
    srv.add_argument("--port", type=int, default=8000, help="Port TCP (défaut : 8000).")
    srv.add_argument("--hote", default="127.0.0.1", help="Interface d'écoute (défaut : 127.0.0.1).")
    srv.add_argument("--donnees", metavar="DOSSIER",
                     help="Dossier de stockage des projets importés (défaut : ./donnees_projets).")
    srv.add_argument("--mode", choices=["local", "dist"],
                     help="local : index JSON + tâches de fond (défaut) ; "
                          "dist : PostgreSQL + MinIO + Redis (micro-services). "
                          "Aussi via PYDOCGEN_MODE.")

    wk = sub.add_parser("worker",
                        help="Consomme les files (mode dist — un worker par réplique).")
    wk.add_argument("--file", choices=["analyse", "uml", "cas", "doc", "toutes"],
                    default="analyse",
                    help="analyse : moteur AST ; uml : service uml-svc "
                         "(PlantUML/Java) ; cas : service cas-svc "
                         "(cas d'utilisation, file séparée) ; doc : service "
                         "doc-svc (documentation HTML/PDF, V4) ; toutes : les "
                         "quatre files dans ce processus.")

    um = sub.add_parser("uml",
                        help="Génère le diagramme UML d'un projet (dossier) "
                             "ou d'un modèle JSON — hors API.")
    um.add_argument("cible", help="Dossier du projet (analysé à la volée) ou modèle JSON.")
    um.add_argument("-o", "--sortie", metavar="BASE",
                    help="Préfixe de sortie : BASE.puml (+ BASE.svg si PlantUML).")
    um.add_argument("--paquet", metavar="PREFIXE",
                    help="Limite le diagramme à un paquet (ex. click).")
    um.add_argument("--detail", choices=["complet", "synthetique"],
                    default="complet",
                    help="synthetique : attributs seuls (gros projets).")
    um.add_argument("--type", dest="type_diag",
                    choices=["classes", "cas_utilisation"],
                    default="classes",
                    help="classes : diagramme de classes (défaut) ; "
                         "cas_utilisation : diagramme de cas d'utilisation "
                         "reconstitué depuis les points d'entrée (V3.5).")

    args = ap.parse_args(argv)

    if args.commande == "serve":
        try:
            import uvicorn
            from .api import creer_app
        except ImportError as exc:
            print("Erreur : dépendances serveur manquantes "
                  "(pip install fastapi uvicorn gitpython python-multipart).",
                  file=sys.stderr)
            print(f"Détail : {exc}", file=sys.stderr)
            return 2
        uvicorn.run(creer_app(args.donnees, mode=args.mode),
                    host=args.hote, port=args.port)
        return 0

    if args.commande == "worker":
        try:
            from .infra import lancer_worker
        except ImportError as exc:                      # pragma: no cover
            print(f"Erreur : dépendances manquantes : {exc}", file=sys.stderr)
            return 2
        return lancer_worker(args.file)

    if args.commande == "uml":
        import json as _json
        from . import uml as module_uml
        cible = Path(args.cible)
        if cible.suffix == ".json":
            modele = _json.loads(cible.read_text(encoding="utf-8"))
        else:
            modele = AnalyseurStatique().analyser_projet(
                cible, nom_projet=cible.name).to_dict()
        try:
            if args.type_diag == "cas_utilisation":
                from . import cas_utilisation as module_uml
                res = module_uml.generer_et_rendre(
                    modele, paquet=args.paquet)
            else:
                res = module_uml.generer_et_rendre(
                    modele, paquet=args.paquet, detail=args.detail)
        except ValueError as exc:
            print(f"Erreur : {exc}", file=sys.stderr)
            return 2
        base = Path(args.sortie) if args.sortie else Path("diagramme")
        base.parent.mkdir(parents=True, exist_ok=True) if str(base.parent) != "." else None
        base.with_suffix(".puml").write_text(res["puml"], encoding="utf-8")
        print(f"PUML écrit : {base.with_suffix('.puml')}", file=sys.stderr)
        if res["svg"]:
            base.with_suffix(".svg").write_bytes(res["svg"])
            print(f"SVG écrit : {base.with_suffix('.svg')}", file=sys.stderr)
        else:
            print("SVG non produit (PlantUML/Java indisponible) — repli .puml.",
                  file=sys.stderr)
        print(f"Moteur : {res['moteur']}")
        return 0

    try:
        analyseur = AnalyseurStatique(exclure=args.exclure)
        modele = analyseur.analyser_projet(args.cible, base=args.base)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 2

    payload = json.dumps(modele.to_dict(), ensure_ascii=False, indent=args.indent)

    if args.sortie:
        destination = Path(args.sortie)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(payload, encoding="utf-8")
        print(f"Modèle JSON écrit : {destination}", file=sys.stderr)
        print(_resume(modele))
    elif args.json:
        print(payload)
    else:
        print(_resume(modele))

    return 0 if modele.modules else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
