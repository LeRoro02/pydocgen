"""Tests du modèle de données : sérialisation JSON, stats, requêtes."""

import json
import unittest
from pathlib import Path

from pydocgen.analyzer import AnalyseurStatique
from pydocgen.models import ModeleCode, Classe, Module

RACINE = Path(__file__).parent / "samples" / "projet_exemple"


class TestModele(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.modele = AnalyseurStatique().analyser_projet(RACINE)

    def test_serialisation_json_complete(self):
        payload = json.dumps(self.modele.to_dict(), ensure_ascii=False)
        data = json.loads(payload)
        for cle in ("projet", "analyse", "stats", "modules", "relations", "erreurs"):
            self.assertIn(cle, data)
        self.assertEqual(data["analyse"]["statut"], "TERMINÉE")
        self.assertEqual(data["stats"]["modules"], 5)

    def test_to_dict_ne_cleve_rien(self):
        # chaque dataclass doit produire un dict JSON-sérialisable
        json.dumps([m.to_dict() for m in self.modele.modules], ensure_ascii=False)
        json.dumps([r.to_dict() for r in self.modele.relations])
        json.dumps([e.to_dict() for e in self.modele.erreurs])

    def test_requete_classe(self):
        self.assertIsInstance(self.modele.classe("app.noeuds.Noeud"), Classe)
        self.assertIsInstance(self.modele.classe("Noeud"), Classe)   # nom court
        self.assertIsNone(self.modele.classe("Inexistante"))

    def test_toutes_les_classes(self):
        self.assertEqual(len(self.modele.toutes_les_classes()), 5)

    def test_stats_documentees(self):
        s = self.modele.stats()
        self.assertGreaterEqual(s["classes_documentees"], 4)
        self.assertEqual(s["erreurs"], 1)

    def test_modele_vide(self):
        m = ModeleCode()
        self.assertEqual(m.stats()["classes"], 0)
        json.dumps(m.to_dict(), ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()
