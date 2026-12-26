"""Fonctions utilitaires de parcours d'arbres (docstrings au format Sphinx)."""

import abc
import math
from typing import List

from .noeuds import Noeud, NoeudBinaire


def profondeur(racine: NoeudBinaire) -> int:
    """Calcule la profondeur (nombre de niveaux) d'un arbre binaire.

    :param racine: Racine de l'arbre binaire à parcourir.
    :type racine: NoeudBinaire
    :return: Nombre de niveaux de l'arbre.
    :rtype: int
    :raises ValueError: si la racine est ``None``.
    """
    if racine is None:
        raise ValueError("racine obligatoire")
    gauche = profondeur(racine.gauche) if getattr(racine, "gauche", None) else 0
    droite = profondeur(racine.droite) if getattr(racine, "droite", None) else 0
    return 1 + max(gauche, droite)


def _normaliser(valeur: float) -> float:
    """Fonction privée de service (non documentée publiquement)."""
    return math.fabs(valeur)


def aplatir(racine: NoeudBinaire) -> List[int]:
    """Aplatit l'arbre en liste triée (parcours symétrique).

    :param racine: Racine de l'arbre.
    :return: Liste des valeurs dans l'ordre croissant.
    """
    return []


class Forme(abc.ABC):
    """Forme géométrique abstraite."""

    @abc.abstractmethod
    def aire(self) -> float:
        """Aire de la forme.

        Returns:
            float: l'aire calculée.
        """
        raise NotImplementedError


class Rectangle(Forme):
    """Rectangle défini par sa largeur et sa hauteur.

    Args:
        largeur: côté horizontal.
        hauteur: côté vertical.
    """

    unite: str = "cm2"

    def __init__(self, largeur: float, hauteur: float = 1.0) -> None:
        self.largeur = largeur
        self.hauteur = hauteur

    def aire(self) -> float:
        """Calcule l'aire du rectangle.

        Returns:
            float: largeur × hauteur.
        """
        return self.largeur * self.hauteur
