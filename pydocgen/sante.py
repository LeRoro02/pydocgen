"""Santé du projet (V4) — mesures simples, défendables, sans score magique.

Le module calcule, à partir du ``ModeleCode`` produit par l'analyseur, des
métriques que l'on peut toutes expliquer en une phrase au jury :

* documentation : part des modules / classes / méthodes / fonctions dotées
  d'une docstring (``docstring.style != "aucun"``) ;
* complexité cyclomatique de McCabe (calculée par l'analyseur, voir
  ``analyzer.complexite_cyclomatique``) : moyenne, maximum, et fonctions dont
  la complexité dépasse le seuil usuel de vigilance (10) ;
* taille : lignes de code (hors blanc/commentaires) totales et par module ;
* couplage entre modules : fan-in (qui m'importe ?) / fan-out (qu'est-ce que
  j'importe ?) calculés sur les imports INTERNEs au projet uniquement — une
  dépendance vers la bibliothèque standard ou un PaQI externe n'est pas une
  dette d'architecture ;
* points chauds : classement transparent des entités (fonction, méthode,
  module) qui combinent complexité élevée, taille et visibilité (fan-in).

Aucun « score PyDocGen sur 100 » n'est produit volontairement : chaque
chiffre affiché est une mesure brute, pas une opinion transformée.
"""

from __future__ import annotations

from typing import Any, Dict, List

# Seuils usuels repris de la littérature (Cyclomatic Complexity : 10 = zone
# de vigilance ; McCabe 1976). Ils sont affichés tels quels, pas cachés.
SEUIL_COMPLEXITE_VIGILANCE = 10
TOP_POINTS_CHAUDS = 10


def _documente(obj) -> bool:
    return obj.docstring.style != "aucun"


def _nom_court(qualname: str) -> str:
    return qualname


def _points_chauds(modele) -> List[Dict[str, Any]]:
    """Entités à regarder en premier, triées par (complexité, taille)."""
    candidats: List[Dict[str, Any]] = []
    for mod in modele.modules:
        for f in mod.fonctions:
            candidats.append({
                "type": "fonction", "nom": f.qualname, "module": mod.nom,
                "chemin": mod.chemin, "ligne": f.ligne,
                "complexite": f.complexite, "nb_lignes": f.nb_lignes,
                "documentee": _documente(f),
            })
        for c in mod.classes:
            for m in c.methodes:
                candidats.append({
                    "type": "méthode", "nom": f"{c.qualname}.{m.nom}",
                    "module": mod.nom, "chemin": mod.chemin, "ligne": m.ligne,
                    "complexite": m.complexite, "nb_lignes": m.nb_lignes,
                    "documentee": _documente(m),
                })
    # Le « visibilité » d'une entité = fan-in de son module : on l'ajoute
    # après calcul du couplage, d'où un tri en deux temps.
    return candidats


def _couplage_modules(modele) -> Dict[str, Dict[str, Any]]:
    """fan_in / fan-out sur les imports INTERNEs au projet seulement."""
    noms = {m.nom for m in modele.modules}
    paquets = set()
    for n in noms:                       # « pkg.sous.mod » importe « pkg.sous »
        parts = n.split(".")
        for i in range(1, len(parts)):
            paquets.add(".".join(parts[:i]))
    cibles = noms | paquets

    sortie: Dict[str, set] = {m.nom: set() for m in modele.modules}
    entree: Dict[str, set] = {m.nom: set() for m in modele.modules}
    for mod in modele.modules:
        for imp in mod.imports:
            if imp.niveau > 0:
                # import relatif : on résout depuis le paquet du module
                base = mod.nom.rsplit(".", 1)[0] if "." in mod.nom else mod.nom
                base = base if imp.module == "" else f"{base}.{imp.module}"
            else:
                base = imp.module
            cibles_import = set()
            cible = base
            while cible and cible not in cibles:
                cible = cible.rsplit(".", 1)[0] if "." in cible else ""
            if cible:
                cibles_import.add(cible)
            # « from paquet import sous_module » : les noms importés peuvent
            # viser des modules internes précis — on les relie aussi.
            for nom in imp.noms:
                fils = f"{base}.{nom}" if base else nom
                while fils and fils not in cibles:
                    fils = fils.rsplit(".", 1)[0] if "." in fils else ""
                if fils:
                    cibles_import.add(fils)
            for cible in cibles_import:
                if cible != mod.nom:
                    sortie[mod.nom].add(cible)
                    entree.setdefault(cible, set()).add(mod.nom)
    out = {}
    for nom in sortie:
        out[nom] = {"fan_out": len(sortie[nom]), "fan_in": len(entree.get(nom, set()))}
    return out


def calculer_sante(modele) -> Dict[str, Any]:
    """Produit le dictionnaire « santé » insérable tel quel dans le modèle."""
    modules = modele.modules
    classes = modele.toutes_les_classes()
    methodes = [m for c in classes for m in c.methodes]
    fonctions = [f for m in modules for f in m.fonctions]

    def taux(docables) -> Dict[str, Any]:
        total = len(docables)
        docs = sum(1 for o in docables if _documente(o))
        return {"total": total, "documentes": docs,
                "pourcentage": round(100.0 * docs / total, 1) if total else None}

    entites = _points_chauds(modele)
    complexites = [e["complexite"] for e in entites]
    couplage = _couplage_modules(modele)

    for e in entites:                     # la visibilité d'une entité,
        e["fan_in_module"] = couplage.get(e["module"], {}).get("fan_in", 0)

    chauds = sorted(
        entites,
        key=lambda e: (e["complexite"] >= SEUIL_COMPLEXITE_VIGILANCE,
                       e["complexite"], e["nb_lignes"] * (1 + e["fan_in_module"])),
        reverse=True)[:TOP_POINTS_CHAUDS]
    chauds = [e for e in chauds if e["complexite"] > 2]   # ne pas lister du trivial

    modules_coupled = [
        {"module": nom, **v}
        for nom, v in couplage.items()
        if v["fan_in"] >= 3 or v["fan_out"] >= 6
    ]
    modules_coupled.sort(key=lambda d: d["fan_in"] + d["fan_out"], reverse=True)

    lignes = sum(m.lignes_code for m in modules)
    return {
        "documentation": {
            "modules": taux(modules),
            "classes": taux(classes),
            "methodes": taux(methodes),
            "fonctions": taux(fonctions),
        },
        "complexite": {
            "seuil_vigilance": SEUIL_COMPLEXITE_VIGILANCE,
            "entites_evaluees": len(entites),
            "moyenne": round(sum(complexites) / len(complexites), 2) if complexites else 0,
            "maximum": max(complexites) if complexites else 0,
            "au_dessus_du_seuil": sum(
                1 for c in complexites if c > SEUIL_COMPLEXITE_VIGILANCE),
        },
        "taille": {
            "lignes_code": lignes,
            "modules": len(modules),
            "mediane_lignes_par_module": (
                sorted(m.lignes_code for m in modules)[len(modules) // 2]
                if modules else 0),
        },
        "couplage_interne": {
            "note": "uniquement les imports entre modules du projet "
                    "(la bibliothèque standard et les PaQI externes sont exclus)",
            "suspects": modules_coupled[:TOP_POINTS_CHAUDS],
        },
        "points_chauds": chauds,
    }
