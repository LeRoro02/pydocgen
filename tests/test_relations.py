"""Tests de la déduction des relations UML (héritage / association / instanciation)."""

import unittest
from pathlib import Path

from pydocgen.analyzer import AnalyseurStatique

RACINE = Path(__file__).parent / "samples" / "projet_exemple"


class TestRelations(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.modele = AnalyseurStatique().analyser_projet(RACINE)

    def _trouver(self, source, cible, type_, detail=None):
        for r in self.modele.relations:
            if (r.source.endswith(source) and r.cible.endswith(cible)
                    and r.type == type_ and (detail is None or r.detail == detail)):
                return r
        return None

    def test_heritage_interne(self):
        r = self._trouver("NoeudBinaire", "Noeud", "herite_de")
        self.assertIsNotNone(r)
        self.assertEqual(r.cible, "app.noeuds.Noeud")
        self.assertIsNotNone(self._trouver("Rectangle", "Forme", "herite_de"))

    def test_heritage_externe_signale(self):
        r = self._trouver("Forme", "abc.ABC", "herite_de", "externe")
        self.assertIsNotNone(r, "la base abc.ABC doit être marquée 'externe'")

    def test_association_par_annotation(self):
        r = self._trouver("Explorateur", "NoeudBinaire", "allie_a", "arbre")
        self.assertIsNotNone(r)
        self.assertEqual(r.cible, "app.noeuds.NoeudBinaire")

    def test_instanciation_detectee(self):
        r = self._trouver("NoeudBinaire", "Noeud", "instancie", "garde")
        self.assertIsNotNone(r, "self.garde = Noeud(0) doit produire une instanciation")

    def test_pas_de_relation_reflexive(self):
        # NoeudBinaire.gauche/droite : Optional[NoeudBinaire] → auto-référence,
        # aucune relation 'allie_a' auto doit être émise (visible dans l'attribut).
        for rel in self.modele.relations:
            self.assertFalse(rel.source.endswith("NoeudBinaire")
                             and rel.cible.endswith("NoeudBinaire")
                             and rel.type in ("allie_a", "instancie"))

    def test_relations_dedupliquees(self):
        cles = [(r.source, r.cible, r.type) for r in self.modele.relations]
        cles_seules = {(s, c, t) for (s, c, t) in cles}
        self.assertEqual(len(cles_seules), len(cles))


if __name__ == "__main__":
    unittest.main()
