"""Point d'entrée de démonstration : exploration d'un arbre binaire."""

from app.noeuds import NoeudBinaire
from app import utils


class Explorateur:
    """Explore un arbre binaire et mémorise l'historique des visites.

    Args:
        racine: Racine de l'arbre à explorer.
    """

    MAX_HISTORIQUE: int = 100

    def __init__(self, racine: NoeudBinaire) -> None:
        self.arbre = racine
        self.historique: list = []

    @property
    def hauteur(self) -> int:
        """Hauteur de l'arbre exploré.

        Returns:
            int: hauteur calculée via ``utils.profondeur``.
        """
        return utils.profondeur(self.arbre)

    @classmethod
    def depuis_liste(cls, valeurs: list) -> Explorateur:
        """Construit un explorateur à partir d'une liste de valeurs.

        Args:
            valeurs: valeurs à insérer (la première devient la racine).

        Returns:
            Explorateur: instance peuplée.
        """
        racine = NoeudBinaire(valeurs[0])
        for v in valeurs[1:]:
            racine.inserer(v)
        return cls(racine)

    async def explorer_en_parallele(self) -> None:
        """Placeholder de exploration asynchrone (démo analyse async)."""
        return None


def version() -> str:
    """Retourne la version de la démo."""
    return "0.1"
