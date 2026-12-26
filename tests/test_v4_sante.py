"""Tests V4 — métriques de santé (complexité, documentation, couplage)."""

import ast
import json
import os
import tempfile
import unittest

from pydocgen.analyzer import AnalyseurStatique, complexite_cyclomatique
from pydocgen import sante

SOURCE_COEUR = '''
"""Module de test."""
import os
from . import aide

CONST = 1


def simple(a):
    """Doc."""
    return a + 1


def complexe(a, b, c):
    for i in range(a):            # +1
        if i > b:                 # +1
            c += i
        elif i < -b:              # +1 (elif = If imbriqué)
            c -= i
    while c and a:                # +1 while, +1 opérande sup. de "and"
        c -= 1
    x = [n for n in b if n]       # +1 for de compréhension
    y = a if b else c             # +1 ternaire
    try:
        pass
    except ValueError:            # +1 except
        pass
    return c, x, y


def embriquee():
    """La nesting ne pollue pas le parent."""
    def interne():
        if True:
            pass
    return interne
'''

SOURCE_AIDE = '''"""Aide."""
import os


def h():
    x = 1
    if x:
        pass
    return x
'''

FICHIERS = {
    "paquet/__init__.py": "",
    "paquet/coeur.py": SOURCE_COEUR,
    "paquet/aide.py": SOURCE_AIDE,
}


def _analyser(fichiers):
    with tempfile.TemporaryDirectory() as d:
        for nom, src in fichiers.items():
            p = os.path.join(d, nom)
            os.makedirs(os.path.dirname(p) or d, exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(src)
        return AnalyseurStatique().analyser_projet(d, "test")


def _arbre(src, nom):
    tree = ast.parse(src)
    return next(n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == nom)


class TestComplexite(unittest.TestCase):
    def test_simple(self):
        self.assertEqual(complexite_cyclomatique(_arbre(SOURCE_COEUR, "simple")), 1)

    def test_decision(self):
        # for, if, elif(If), while, BoolOp(and +1), compréhension(+1),
        # ternaire(+1), except(+1)  => 1 + 8
        self.assertEqual(complexite_cyclomatique(_arbre(SOURCE_COEUR, "complexe")), 9)

    def test_nidification_exclue(self):
        self.assertEqual(
            complexite_cyclomatique(_arbre(SOURCE_COEUR, "embriquee")), 1)


class TestSante(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.modele = _analyser(FICHIERS)
        cls.s = sante.calculer_sante(cls.modele)

    def test_forme_globale(self):
        for cle in ("documentation", "complexite", "taille",
                    "couplage_interne", "points_chauds"):
            self.assertIn(cle, self.s)

    def test_documentation(self):
        doc = self.s["documentation"]
        # fonctions libres : simple, complexe, embriquee (coeur) + h (aide)
        self.assertEqual(doc["fonctions"]["total"], 4)
        # documentées : simple + embriquee (+ docstring module/ Aide)
        self.assertEqual(doc["fonctions"]["documentes"], 2)

    def test_complexite(self):
        self.assertGreaterEqual(self.s["complexite"]["maximum"], 9)
        self.assertEqual(self.s["complexite"]["seuil_vigilance"], 10)

    def test_points_chauds_trient_la_plus_complexe(self):
        noms = [p["nom"] for p in self.s["points_chauds"]]
        self.assertEqual(noms[0], "paquet.coeur.complexe")

    def test_couplage_interne_exact(self):
        c = sante._couplage_modules(self.modele)
        self.assertGreaterEqual(c["paquet.coeur"]["fan_out"], 1)
        self.assertGreaterEqual(c["paquet.aide"]["fan_in"], 1)
        # à cette échelle, rien n'atteint les seuils d'affichage (fan_in>=3)
        self.assertEqual(self.s["couplage_interne"]["suspects"], [])

    def test_lignes_code_non_vides(self):
        mod = next(m for m in self.modele.modules if m.nom == "paquet.aide")
        # docstring, import, def, x, if, pass, return
        self.assertEqual(mod.lignes_code, 7)

    def test_modele_serialise_avec_sante(self):
        d = self.modele.to_dict()
        self.assertIn("sante", d)
        json.dumps(d)                                     # sérialisable

    def test_projet_sans_modules(self):
        s = sante.calculer_sante(_analyser({}))
        self.assertEqual(s["complexite"]["maximum"], 0)
        self.assertIsNone(s["documentation"]["modules"]["pourcentage"])


if __name__ == "__main__":
    unittest.main()
