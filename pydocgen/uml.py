# -*- coding: utf-8 -*-
"""Génération UML (V3) — du modèle JSON vers PlantUML, puis SVG via Java.

Ce module est le cœur du service ``uml-svc`` :

* ``generer_puml(modele, paquet=…, detail=…)`` — traduction 100 % bibliothèque
  standard du modèle d'analyse (``modele-<id>.json``) en langage PlantUML.
  Aucune exécution du code analysé : on ne lit que le JSON ;
* ``rendre_svg(puml)`` — rendu par le jar PlantUML (seule dépendance Java du
  projet, isolée dans ce module) : java est cherché parmi plusieurs candidats
  (variables d'environnement, PATH, JDK Adoptium Windows…), validé une seule
  fois par une sonde de rendu, et le jar est téléchargé une seule fois vers
  le cache utilisateur ;
* si Java ou le jar sont indisponibles, le ``.puml`` reste produit (repli
  assumé du cahier des charges : « SVG/PNG/.puml »).

Sécurité : java est invoqué en *pipe* (stdin/stdout), sans fichier temporaire,
avec ``-Dplantuml.allowUrl=false`` et en mode headless — aucun appel réseau
depuis le moteur de rendu, aucun fichier écrit hors stdout.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

PLANTUML_VERSION_EPINGLEE = "1.2026.10"
URL_JAR_STABLE = ("https://github.com/plantuml/plantuml/releases"
                  "/latest/download/plantuml.jar")
URL_JAR_EPINGLE = ("https://github.com/plantuml/plantuml/releases"
                   f"/download/v{PLANTUML_VERSION_EPINGLEE}"
                   f"/plantuml-{PLANTUML_VERSION_EPINGLEE}.jar")

CLASSES_MAX_PAR_DEFAUT = 300
_SONDE_PUML = "@startuml\nclass Sonde {\n  +ok(): bool\n}\n@enduml\n"


# ==================================================== jar & java (résolution)
def _chemin_cache_jar() -> Path:
    """Emplacement de téléchargement du jar (cache utilisateur)."""
    base = Path(os.environ.get("LOCALAPPDATA")
                or Path.home() / ".cache") / "pydocgen"
    return base / "plantuml.jar"


def _telecharger_jar(cible: Path) -> bool:
    import urllib.request
    cible.parent.mkdir(parents=True, exist_ok=True)
    for url in (URL_JAR_STABLE, URL_JAR_EPINGLE):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                donnees = r.read()
            if len(donnees) > 1_000_000 and donnees[:2] == b"PK":
                cible.write_bytes(donnees)
                return True
        except OSError:
            continue
    return False


def _candidats_jar() -> List[Path]:
    """Jar PlantUML existants : variable d'environnement, vendor/ du dépôt,
    cache utilisateur (téléchargeable)."""
    c: List[Path] = []
    env = os.environ.get("PYDOCGEN_PLANTUML_JAR")
    if env:
        c.append(Path(env))
    c.append(Path(__file__).resolve().parent.parent / "vendor" / "plantuml.jar")
    c.append(_chemin_cache_jar())
    return [p for p in c if p.is_file() and p.stat().st_size > 1_000_000]


def _jar_pour_sonde(autoriser_telechargement: bool = True) -> Optional[Path]:
    existants = _candidats_jar()
    if existants:
        return existants[0]
    cible = _chemin_cache_jar()
    if autoriser_telechargement and _telecharger_jar(cible):
        return cible
    return None


def _candidats_java() -> List[str]:
    """Interprétables « java » candidats, order de préférence."""
    c: List[str] = []
    jh = os.environ.get("JAVA_HOME")
    if jh:
        c.append(str(Path(jh) / "bin" / ("java.exe" if os.name == "nt"
                                         else "java")))
    w = shutil.which("java")
    if w:
        c.append(w)
    if os.name == "nt":                              # JDK Adoptium installés
        c += sorted(glob.glob(str(
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "Programs" / "Eclipse Adoptium" / "jdk-*" / "bin"
            / "java.exe")), reverse=True)
        c += sorted(glob.glob(r"C:\Program Files\Eclipse Adoptium\jdk-*\bin"
                              r"\java.exe"), reverse=True)
    else:
        c += ["/usr/bin/java", "/usr/lib/jvm/default-java/bin/java"]
    vus, sortie = set(), []
    for x in c:
        if x and x not in vus and Path(x).exists():
            vus.add(x)
            sortie.append(x)
    return sortie


_JAVA_VALIDE: Dict[str, Any] = {"test": False, "couple": None}   # cache


def java_valide() -> Optional[Dict[str, Any]]:
    """Retourne {"java": …, "jar": …} d'un couple validé par une vraie sonde.

    Un seul test par processus : le jar PlantUML actuel exige Java ≥ 11 — un
    Java 8 oublié dans le PATH est donc écarté proprement au profit d'un JDK
    récent candidat, sans message d'erreur opaque pour l'utilisateur.
    """
    if _JAVA_VALIDE["test"]:
        return _JAVA_VALIDE["couple"]
    _JAVA_VALIDE["test"] = True
    jar = _jar_pour_sonde()
    if jar is None:
        return None
    for java in _candidats_java():
        try:
            r = subprocess.run(
                [java, "-Djava.awt.headless=true",
                 "-Dplantuml.allowUrl=false",
                 "-jar", str(jar), "-tsvg", "-p"],
                input=_SONDE_PUML.encode(), stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, timeout=90)
            if r.returncode == 0 and b"<svg" in r.stdout[:4096]:
                _JAVA_VALIDE["couple"] = {"java": java, "jar": jar}
                return _JAVA_VALIDE["couple"]
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


def rendre_svg(puml: str, timeout: int = 120) -> Optional[bytes]:
    """SVG via PlantUML en mode pipe ; None si Java/jar indisponibles."""
    couple = java_valide()
    if couple is None:
        return None
    try:
        r = subprocess.run(
            [couple["java"], "-Djava.awt.headless=true",
             "-Dplantuml.allowUrl=false",
             "-jar", str(couple["jar"]), "-tsvg", "-p"],
            input=puml.encode("utf-8"), stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=timeout)
        if r.returncode == 0 and r.stdout.strip().startswith(b"<"):
            return r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return None


# ====================================================== génération PlantUML
_INVALIDE_IDENT = re.compile(r"[^0-9A-Za-z_]")


def _ident(qualname: str) -> str:
    return _INVALIDE_IDENT.sub("_", qualname)


def _tronque(texte, n: int) -> str:
    t = str(texte or "").replace("\n", " ").strip()
    return (t[:n] + "…") if len(t) > n else t


def _visibilite(nom: str) -> str:
    if nom.startswith("__") and nom.endswith("__"):
        return "+"
    return "-" if nom.startswith("_") else "+"


def _signature(m: Dict[str, Any]) -> str:
    params = ", ".join(
        _tronque(p.get("nom", ""), 20)
        + (f": {_tronque(p['annotation'], 18)}" if p.get("annotation") else "")
        for p in (m.get("params") or [])[:8])
    retour = f": {_tronque(m['retour'], 18)}" if m.get("retour") else ""
    pre = "{abstract} " if m.get("statut") == "abstraite" else ""
    return (f"{_visibilite(m.get('nom', ''))}{pre}"
            f"{_tronque(m.get('nom', ''), 32)}({params}){retour}")


def generer_puml(modele: Dict[str, Any], paquet: Optional[str] = None,
                 detail: str = "complet",
                 classes_max: int = CLASSES_MAX_PAR_DEFAUT) -> str:
    """Modèle JSON d'analyse → code PlantUML (diagramme de classes).

    ``paquet`` : préfixe de module (ex. ``click``) — ne garde que ce
    sous-arbre ; ``detail`` : ``complet`` (attributs + méthodes) ou
    ``synthetique`` (attributs seuls, lisible sur les gros projets).
    Lève ``ValueError`` si le périmètre dépasse ``classes_max`` — l'œil
    humain comme le jury s'y perdraient.
    """
    modules = modele.get("modules", [])
    if paquet:
        modules = [m for m in modules
                   if m["nom"] == paquet or m["nom"].startswith(paquet + ".")]

    # 1) inventaire : identifiants PlantUML = noms simples (alias « as » non
    #    admis en diagramme de classes), suffixés en cas d'homonymes entre
    #    paquets ; arbre de paquets = nom du module sans le dernier segment.
    ids: Dict[str, str] = {}
    racine: Dict[str, Any] = {}
    pris: Dict[str, int] = {}
    total = 0
    for m in modules:
        for c in m.get("classes", []):
            qualname = c.get("qualname") or f"{m['nom']}.{c['nom']}"
            base = _ident(_tronque(c["nom"], 40).replace("…", "")) or "Classe"
            n = pris.get(base, 0) + 1
            pris[base] = n
            ids[qualname] = base if n == 1 else f"{base}_{n}" 
            segments = tuple(m["nom"].split(".")[:-1]) or (m["nom"],)
            noeud = racine
            for s in segments:
                noeud = noeud.setdefault(s, {})
            noeud.setdefault("__classes__", []).append((m, c, qualname))
            total += 1
    if total == 0:
        raise ValueError(f"Aucune classe dans le périmètre demandé "
                         f"(paquet={paquet!r}).")
    if total > classes_max:
        raise ValueError(
            f"{total} classes : diagramme illisible. Filtrer avec paquet=… "
            f"(ex. le paquet principal) ou detail=synthetique.")

    nom_projet = _tronque(modele.get("projet", {}).get("nom", "projet"), 60)
    lignes: List[str] = [
        "@startuml",
        "skinparam defaultFontName SansSerif",
        "skinparam classAttributeIconSize 0",
        f"title Diagramme de classes — {nom_projet}"
        + (f" [{paquet}]" if paquet else ""),
    ]

    # 2) résolution d'une base textuelle vers une classe du périmètre
    def resoudre(base: str, depuis: str) -> Optional[str]:
        if base in ids:
            return base
        courte = base.split(".")[-1]
        candidats = [q for q in ids if q != depuis
                     and q.rsplit(".", 1)[-1] == courte]
        if len(candidats) == 1:
            return candidats[0]
        parent = depuis.rsplit(".", 1)[0]
        voisins = [q for q in candidats if q.rsplit(".", 1)[0] == parent]
        return voisins[0] if voisins else None

    # 3) émission récursive : paquets PlantUML puis classes
    heritages: List[str] = []

    def emettre_classe(c, qualname, tab: str) -> None:
        attributs = c.get("attributs") or []
        methodes = c.get("methodes") or []
        lignes.append(f"{tab}class {ids[qualname]} {{")
        for a in attributs[:20]:
            if isinstance(a, str):                       # modèle simplifié
                lignes.append(f"{tab}  {_tronque(a, 40)}")
                continue
            ann = (f" : {_tronque(a['annotation'], 18)}"
                   if a.get("annotation") else "")
            lignes.append(f"{tab}  {_visibilite(a['nom'])}"
                          f"{_tronque(a['nom'], 24)}{ann}")
        if len(attributs) > 20:
            lignes.append(f"{tab}  … (+{len(attributs) - 20})")
        if detail == "complet":
            if attributs or methodes:
                lignes.append(f"{tab}  --")
            for mm in methodes[:40]:
                lignes.append(f"{tab}  {_signature(mm)}")
            if len(methodes) > 40:
                lignes.append(f"{tab}  … (+{len(methodes) - 40} méthodes)")
        lignes.append(f"{tab}}}")
        for base in c.get("bases") or []:
            cible = resoudre(base, qualname)
            if cible:
                heritages.append(f"{ids[qualname]} --|> {ids[cible]}")

    def emettre_paquet(noeud: Dict[str, Any], chemin: List[str],
                       tab: str) -> None:
        classes = noeud.get("__classes__", [])
        sous = {k: v for k, v in noeud.items() if k != "__classes__"}
        nom = ".".join(chemin) if chemin else None
        if classes:
            if nom:
                lignes.append(f"{tab}package {nom} {{")
                tab += "  "
            for _m, c, q in classes:
                emettre_classe(c, q, tab)
            if nom:
                lignes.append(tab[:-2] + "}")
        for k in sorted(sous):
            emettre_paquet(sous[k], chemin + [k], tab)

    emettre_paquet(racine, [], "")

    # 4) relations : héritages résolus ci-dessus, puis associations/créations
    lignes.append("")
    lignes += sorted(set(heritages))
    vues = set()
    for r in modele.get("relations", []):
        s, t = r.get("source"), r.get("cible")
        if s not in ids or t not in ids:
            continue
        if r["type"] == "allie_a":
            fleche = "-->"
        elif r["type"] == "instancie":
            fleche = "..>"
        else:
            continue                       # héritage déjà traité
        if (s, t) in vues:
            continue
        vues.add((s, t))
        etiquette = _tronque(r.get("detail") or "", 24)
        lignes.append(f"{ids[s]} {fleche} {ids[t]}"
                      + (f" : {etiquette}" if etiquette else ""))

    lignes.append("@enduml")
    return "\n".join(lignes)


def generer_et_rendre(modele: Dict[str, Any], paquet: Optional[str] = None,
                      detail: str = "complet") -> Dict[str, Any]:
    """{puml, svg(bytes|None), moteur} — le contrat du service uml-svc."""
    puml = generer_puml(modele, paquet=paquet, detail=detail)
    svg = rendre_svg(puml)
    return {"puml": puml, "svg": svg,
            "moteur": "plantuml" if svg else "puml_seul"}
