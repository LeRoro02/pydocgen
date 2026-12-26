"""Structures de noeuds pour arbres.

Fournit ``Noeud`` (générique) et ``NoeudBinaire`` (ordonné).
Projet échantillon utilisé par les tests unitaires de PyDocGen.
"""

from __future__ import annotations

from typing import Optional

VERSION_STRUCTURES = "1.2"


class Noeud:
    """Noeud générique d'une structure.

    Args:
        valeur: Valeur portée par le noeud.
        parent: Noeud parent, ``None`` à la racine.

    Attributes:
        valeur: Valeur stockée dans le noeud.
        parent: Référence vers le noeud parent.
    """

    compteur_instances: int = 0
    registre: list = []

    def __init__(self, valeur: int, parent: Optional[Noeud] = None) -> None:
        self.valeur = valeur
        self.parent = parent
        self.identifiant = 0

    def est_racine(self) -> bool:
        """Indique si le noeud n'a aucun parent.

        Returns:
            bool: ``True`` si le noeud n'a pas de parent.
        """
        return self.parent is None

    def __repr__(self) -> str:
        return f"Noeud({self.valeur!r})"

    @staticmethod
    def valider(valeur: int) -> bool:
        """Valide une valeur candidate.

        Args:
            valeur: entier à tester.

        Returns:
            bool: ``True`` si la valeur est un entier.

        Raises:
            TypeError: si la valeur n'est pas un entier.
        """
        return isinstance(valeur, int)


class NoeudBinaire(Noeud):
    """Noeud binaire ordonné avec enfants gauche et droite.

    Parameters
    ----------
    valeur : int
        Valeur du noeud.
    """

    def __init__(self, valeur: int) -> None:
        super().__init__(valeur)
        self.gauche: Optional[NoeudBinaire] = None
        self.droite: Optional[NoeudBinaire] = None
        self.garde = Noeud(0)

    def inserer(self, valeur: int) -> NoeudBinaire:
        """Insère une valeur dans le sous-arbre.

        Args:
            valeur: valeur à insérer.

        Returns:
            NoeudBinaire: le noeud inséré.
        """
        if valeur < self.valeur:
            self.gauche = NoeudBinaire(valeur)
            return self.gauche
        self.droite = NoeudBinaire(valeur)
        return self.droite
