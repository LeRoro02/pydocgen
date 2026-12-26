"""Modèles de données du modèle de code (miroir du diagramme de classes UML V1).

Ce module définit les dataclasses sérialisables produites par l'analyseur
statique. Elles forment le ``ModeleCode`` : la représentation structurée,
agnostique du langage d'un projet Python, consommée ensuite par les
générateurs UML (V3) et documentation (V4).

Convention : toutes les annotations de type sont stockées sous forme de
chaînes (``ast.unparse``), jamais évaluées — l'outil n'importe ni n'exécute
jamais le code analysé.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Dict, List, Optional


class StatutAnalyse(str, Enum):
    """Cycle de vie d'une analyse (utilisé en V2 pour l'API asynchrone)."""

    EN_ATTENTE = "EN_ATTENTE"
    EN_COURS = "EN_COURS"
    TERMINEE = "TERMINÉE"
    ECHOUEE = "ÉCHOUÉE"


@dataclass
class DocstringResume:
    """Docstring découpée de façon structurée (Google / Sphinx / NumPy)."""

    brute: str = ""
    style: str = "inconnu"          # google | sphinx | numpy | texte_brut | aucun
    resume: str = ""                # première ligne / résumé
    description: str = ""           # corps de texte libre
    params: Dict[str, "ParamDoc"] = field(default_factory=dict)
    returns: Optional["ParamDoc"] = None
    raises: List["ParamDoc"] = field(default_factory=list)
    attributs: Dict[str, "ParamDoc"] = field(default_factory=dict)
    exemples: List[str] = field(default_factory=list)
    lignes: Optional[List[int]] = None  # [début, fin] dans le fichier source

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def vide(cls) -> "DocstringResume":
        return cls(style="aucun")


@dataclass
class ParamDoc:
    """Entrée documentée (paramètre, retour, exception levée, attribut)."""

    nom: str = ""
    type: str = ""                  # type déclaré dans la docstring (si présent)
    texte: str = ""                 # description

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Param:
    """Paramètre réel d'une fonction/méthode (signatures ``ast``)."""

    nom: str
    annotation: Optional[str] = None    # type hint non résolu (chaîne brute)
    defaut: Optional[str] = None        # représentation source de la valeur par défaut
    kind: str = "positionnel"           # positionnel | positionnel_seul | variable | mot_cle | mot_cle_seul
    doc: Optional[ParamDoc] = None      # docstring associée (Google/Sphinx) si trouvée

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Attribut:
    """Attribut de classe ou d'instance (``self.x`` détecté statiquement)."""

    nom: str
    annotation: Optional[str] = None
    valeur_defaut: Optional[str] = None  # expression source affectée (tronquée)
    doc: Optional[ParamDoc] = None
    portee: str = "instance"            # instance | classe
    ligne: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Methode:
    """Méthode ou fonction autonome."""

    nom: str
    params: List[Param] = field(default_factory=list)
    retour: Optional[str] = None          # annotation de retour (type hint)
    docstring: DocstringResume = field(default_factory=DocstringResume)
    decorators: List[str] = field(default_factory=list)
    statut: str = "concrete"              # concrete | abstraite | propriete | classmethod | staticmethod
    async_: bool = False
    visibilite: str = "publique"          # publique | privee (préfixe _) | speciale (dunder)
    ligne: int = 0
    nb_lignes: int = 0
    complexite: int = 1                   # cyclomatique McCabe (V4 — santé)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["async"] = d.pop("async_")
        return d


@dataclass
class Classe:
    """Classe Python extraite de l'AST."""

    nom: str
    qualname: str = ""                    # nom qualifié (package.module.Classe)
    bases: List[str] = field(default_factory=list)      # classes mères (nom source)
    docstring: DocstringResume = field(default_factory=DocstringResume)
    methodes: List[Methode] = field(default_factory=list)
    attributs: List[Attribut] = field(default_factory=list)
    classe_interne: bool = False
    ligne: int = 0
    nb_lignes: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "nom": self.nom,
            "qualname": self.qualname,
            "bases": self.bases,
            "docstring": self.docstring.to_dict(),
            "methodes": [m.to_dict() for m in self.methodes],
            "attributs": [a.to_dict() for a in self.attributs],
            "classe_interne": self.classe_interne,
            "ligne": self.ligne,
            "nb_lignes": self.nb_lignes,
        }


@dataclass
class Fonction:
    """Fonction autonome (hors classe) extraite de l'AST."""

    nom: str
    qualname: str = ""
    params: List[Param] = field(default_factory=list)
    retour: Optional[str] = None
    docstring: DocstringResume = field(default_factory=DocstringResume)
    decorators: List[str] = field(default_factory=list)
    async_: bool = False
    visibilite: str = "publique"
    ligne: int = 0
    nb_lignes: int = 0
    complexite: int = 1                   # cyclomatique McCabe (V4 — santé)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["async"] = d.pop("async_")
        return d


@dataclass
class ImportInfo:
    """Instruction d'import (module, nom, aliases) — base des relations."""

    module: str
    noms: List[str] = field(default_factory=list)   # noms importés (ou alias)
    niveau: int = 0                                 # imports relatifs (from . import x)
    ligne: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Association:
    """Relation déduite statiquement entre deux classes.

    Types :
        herite_de  : B(… , A, …)                — héritage
        allie_a    : attribut annoté avec le nom d'une autre classe du modèle
        instancie  : ``self.x = A(...)`` repéré dans le corps d'une méthode
    """

    source: str        # qualname de la classe source
    cible: str         # qualname (ou nom brut si non résolu) de la classe cible
    type: str          # herite_de | allie_a | instancie
    detail: str = ""   # précision (nom de l'attribut, argument…)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Module:
    """Module (fichier ``.py``) analysé."""

    nom: str                                  # nom qualifié (package.sous_package.fichier)
    chemin: str                               # chemin relatif dans le projet
    docstring: DocstringResume = field(default_factory=DocstringResume)
    classes: List[Classe] = field(default_factory=list)
    fonctions: List[Fonction] = field(default_factory=list)
    imports: List[ImportInfo] = field(default_factory=list)
    constantes: List[str] = field(default_factory=list)  # affectations de niveau module
    nb_lignes: int = 0
    lignes_code: int = 0                  # lignes non vides, non commentaires (V4)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "nom": self.nom,
            "chemin": self.chemin,
            "docstring": self.docstring.to_dict(),
            "classes": [c.to_dict() for c in self.classes],
            "fonctions": [f.to_dict() for f in self.fonctions],
            "imports": [i.to_dict() for i in self.imports],
            "constantes": self.constantes,
            "nb_lignes": self.nb_lignes,
        }


@dataclass
class ErreurAnalyse:
    """Fichier non analysable : consigné sans interrompre l'analyse."""

    chemin: str
    message: str
    ligne: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Projet:
    """Projet importé (V1 : champ descriptif ; gestion complète en V2)."""

    nom: str
    racine: str = ""
    nb_fichiers_py: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Analyse:
    """Métadonnées d'exécution d'une analyse."""

    statut: StatutAnalyse = StatutAnalyse.EN_ATTENTE
    debut: Optional[str] = None
    fin: Optional[str] = None
    duree_secondes: float = 0.0
    nb_fichiers_analyses: int = 0
    nb_fichiers_erreurs: int = 0

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["statut"] = self.statut.value
        return d


@dataclass
class ModeleCode:
    """Racine du modèle : projet + analyse + modules + relations déduites."""

    projet: Projet = field(default_factory=lambda: Projet(nom=""))
    analyse: Analyse = field(default_factory=Analyse)
    modules: List[Module] = field(default_factory=list)
    relations: List[Association] = field(default_factory=list)
    erreurs: List[ErreurAnalyse] = field(default_factory=list)

    # --- Requêtes utilitaires (serviront à l'API V2 et au générateur UML V3) ---

    def toutes_les_classes(self) -> List[Classe]:
        out: List[Classe] = []
        for m in self.modules:
            out.extend(m.classes)
        return out

    def classe(self, qualname: str) -> Optional[Classe]:
        for c in self.toutes_les_classes():
            if c.qualname == qualname or c.nom == qualname:
                return c
        return None

    def stats(self) -> Dict[str, Any]:
        classes = self.toutes_les_classes()
        methodes = [m for c in classes for m in c.methodes]
        documentees = sum(1 for c in classes if c.docstring.style != "aucun")
        return {
            "modules": len(self.modules),
            "classes": len(classes),
            "methodes": len(methodes),
            "fonctions": sum(len(m.fonctions) for m in self.modules),
            "attributs": sum(len(c.attributs) for c in classes),
            "relations": len(self.relations),
            "erreurs": len(self.erreurs),
            "lignes_total": sum(m.nb_lignes for m in self.modules),
            "classes_documentees": documentees,
            "duree_secondes": round(self.analyse.duree_secondes, 3),
        }

    def to_dict(self) -> Dict[str, Any]:
        from . import sante                     # import différé : pas de cycle
        return {
            "projet": self.projet.to_dict(),
            "analyse": self.analyse.to_dict(),
            "stats": self.stats(),
            "sante": sante.calculer_sante(self),
            "modules": [m.to_dict() for m in self.modules],
            "relations": [r.to_dict() for r in self.relations],
            "erreurs": [e.to_dict() for e in self.erreurs],
        }
