"""PyDocGen — Outil de génération automatique de documentation technique et de diagrammes UML.

V3 : analyse statique de code Python (module ``ast``, lecture seule, aucune
exécution du code analysé), imports (dossier/ZIP/Git), API asynchrone, socle
micro-services (PostgreSQL/MinIO/Redis) et génération UML PlantUML.

Points d'entrée publics :
    - ``AnalyseurStatique`` : moteur d'analyse (dossier → ``ModeleCode``)
    - ``ModeleCode`` et les dataclasses du modèle de données
    - ``docstrings.parse`` : parseur de docstrings (Google / Sphinx / NumPy)
    - ``generer_puml`` / ``generer_et_rendre`` : modèle → PlantUML → SVG
"""

from .docstrings import parse as parse_docstring
# DocstringResume canonique : celui de models (importe plus bas, meme classe
# que celle de docstrings ; l'import double creait un F811).
from .models import (
    Association,
    Attribut,
    Classe,
    DocstringResume,
    ErreurAnalyse,
    Fonction,
    ImportInfo,
    Methode,
    Module,
    Param,
    Projet,
    Analyse,
    StatutAnalyse,
    ModeleCode,
)
from .analyzer import AnalyseurStatique, DEFAULT_EXCLUDES
from .importer import ErreurImport, GestionnaireImport
from .stockage import FicheProjet, StockageProjets
from .uml import generer_puml, generer_et_rendre, rendre_svg

__version__ = "4.0.0"

__all__ = [
    "AnalyseurStatique",
    "DEFAULT_EXCLUDES",
    "Association",
    "Analyse",
    "Attribut",
    "Classe",
    "DocstringResume",
    "ErreurAnalyse",
    "Fonction",
    "ImportInfo",
    "Methode",
    "ModeleCode",
    "Module",
    "Param",
    "Projet",
    "StatutAnalyse",
    "parse_docstring",
    "generer_puml",
    "generer_et_rendre",
    "rendre_svg",
    "__version__",
]
