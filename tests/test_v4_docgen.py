"""Tests V4 — moteur documentaire (docgen)."""

import unittest

from pydocgen import docgen

MODELE = {
    "projet": {"nom": "Projet <script>x</script>", "racine": "dépôt"},
    "analyse": {"statut": "TERMINÉE", "duree_secondes": 0.5},
    "stats": {"modules": 1, "classes": 1, "methodes": 1, "fonctions": 1},
    "sante": {
        "documentation": {k: {"total": 1, "documentes": 1, "pourcentage": 100.0}
                          for k in ("modules", "classes", "methodes", "fonctions")},
        "complexite": {"seuil_vigilance": 10, "entites_evaluees": 2,
                       "moyenne": 4.5, "maximum": 8, "au_dessus_du_seuil": 0},
        "taille": {"lignes_code": 30, "modules": 1, "mediane_lignes_par_module": 30},
        "couplage_interne": {"note": "interne", "suspects": []},
        "points_chauds": [{"nom": "mod.piege", "type": "fonction", "complexite": 8,
                           "nb_lignes": 20, "documentee": False,
                           "module": "mod", "chemin": "mod.py", "ligne": 3,
                           "fan_in_module": 0}],
    },
    "modules": [{
        "nom": "mod", "chemin": "mod.py", "lignes_code": 30, "nb_lignes": 40,
        "docstring": {"resume": "Module d'exemple", "style": "texte_brut"},
        "fonctions": [{"nom": "piege", "params": [{"nom": "a", "annotation": "int"}],
                       "retour": "bool", "docstring": {"style": "aucun"}}],
        "classes": [{"nom": "Bête", "bases": ["Base"],
                     "docstring": {"resume": "La bête", "style": "google"},
                     "methodes": [{"nom": "court", "params": [], "retour": None,
                                   "docstring": {"resume": "Court.", "style": "x"}}]}],
    }],
    "relations": [{"source": "mod.Bête", "type": "herite_de", "cible": "Base",
                   "detail": ""}],
    "erreurs": [{"chemin": "casse.py", "message": "SyntaxError"}],
}

SVG = "<svg xmlns='http://www.w3.org/2000/svg'><text>ok</text></svg>"


class TestConstruireHtml(unittest.TestCase):
    def setUp(self):
        self.html = docgen.construire_html(
            MODELE, svg_classes=SVG,
            cas=[{"libelle": "Lancer", "acteur": "Utilisateur",
                  "source": "__main__"}],
            comparaison={"de": {"analyse_id": "a1", "date": "01/01"},
                         "a": {"analyse_id": "a2", "date": "02/01"},
                         "ajoutes": ["mod.nouvelle"], "retires": [],
                         "modifies": ["mod.piege"]})

    def test_titres_sections(self):
        for extrait in ("Structure du projet", "Relations entre classes",
                        "Diagrammes", "Mesures et points chauds",
                        "Changements depuis l'analyse précédente",
                        "Annexe — méthode et limites"):
            self.assertIn(extrait, self.html)

    def test_escaping_ant_xss(self):
        self.assertNotIn("<script>x</script>", self.html)
        self.assertIn("&lt;script&gt;", self.html)   # le nom est affiché, pas exécuté

    def test_contenu_structure(self):
        self.assertIn("piege(a: int) → bool", self.html)
        self.assertIn("Bête", self.html)
        self.assertIn("hérite de", self.html)
        self.assertIn("herite_de", self.html)

    def test_diagramme_inline(self):
        self.assertIn("<svg xmlns='http://www.w3.org/2000/svg'>", self.html)

    def test_mesures(self):
        self.assertIn("Points chauds", self.html)
        self.assertIn("mod.piege", self.html)

    def test_comparaison(self):
        self.assertIn("mod.nouvelle", self.html)
        self.assertIn("Suppressions", self.html)

    def test_errures_annexe(self):
        self.assertIn("casse.py", self.html)

    def test_minimal_sans_optionnels(self):
        h = docgen.construire_html(MODELE)     # ni svg, ni cas, ni comparaison
        self.assertIn("Aucun diagramme généré", h)
        self.assertIn("Cas d'utilisation non générés", h)
        self.assertIn("Première analyse", h)

    def test_sante_absente(self):
        m = {k: v for k, v in MODELE.items() if k != "sante"}
        self.assertIn("Mesures indisponibles", docgen.construire_html(m))


class TestPdf(unittest.TestCase):
    def test_repli_gracieux(self):
        # Windows sans Pango : None, jamais d'exception remontée
        res = docgen.construire_pdf("<html><body><h1>bonjour</h1></body></html>")
        if res is None:
            self.skipTest("engine PDF indisponible sur ce poste (repli HTML)")
        self.assertTrue(res.startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
