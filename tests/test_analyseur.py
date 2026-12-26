"""Tests d'intégration de l'analyseur AST sur le projet échantillon."""

import sys
import unittest
from pathlib import Path

from pydocgen.analyzer import AnalyseurStatique

RACINE = Path(__file__).parent / "samples" / "projet_exemple"


class TestAnalyseurProjet(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.analyseur = AnalyseurStatique()
        cls.modele = cls.analyseur.analyser_projet(RACINE, nom_projet="Projet Exemple")
        cls.modules = {m.nom: m for m in cls.modele.modules}

    # -- découverte des fichiers ---------------------------------------------

    def test_modules_decouverts(self):
        self.assertEqual(set(self.modules),
                         {"app", "app.noeuds", "app.utils", "explorateur", "vide"})

    def test_repertoires_caches_exclus(self):
        chemins = [m.chemin for m in self.modele.modules]
        self.assertFalse(any("cachee" in c or ".secret" in c for c in chemins))

    def test_fichier_invalide_consigne_sans_interrompre(self):
        self.assertEqual(len(self.modele.erreurs), 1)
        err = self.modele.erreurs[0]
        self.assertEqual(err.chemin, "module_casse.py")
        self.assertIn("SyntaxError", err.message)
        # l'analyse s'est terminée malgré le fichier cassé
        self.assertEqual(self.modele.analyse.statut.value, "TERMINÉE")
        self.assertEqual(self.modele.analyse.nb_fichiers_analyses, 5)
        self.assertEqual(self.modele.analyse.nb_fichiers_erreurs, 1)

    def test_statistiques_projet(self):
        self.assertEqual(self.modele.projet.nom, "Projet Exemple")
        self.assertEqual(self.modele.projet.nb_fichiers_py, 6)
        s = self.modele.stats()
        self.assertEqual(s["classes"], 5)          # Noeud, NoeudBinaire, Forme, Rectangle, Explorateur
        self.assertGreaterEqual(s["methodes"], 12)
        self.assertGreaterEqual(s["fonctions"], 4)  # profondeur, _normaliser, aplatir, version
        self.assertGreater(s["duree_secondes"], 0)

    # -- contenu extrait -------------------------------------------------------

    def test_classes_et_heritage(self):
        noeuds = self.modules["app.noeuds"]
        par_nom = {c.nom: c for c in noeuds.classes}
        self.assertEqual(par_nom["Noeud"].bases, [])
        self.assertEqual(par_nom["NoeudBinaire"].bases, ["Noeud"])
        self.assertEqual(par_nom["NoeudBinaire"].qualname, "app.noeuds.NoeudBinaire")
        utils = self.modules["app.utils"]
        rect = next(c for c in utils.classes if c.nom == "Rectangle")
        self.assertEqual(rect.bases, ["Forme"])

    def test_attributs_classe_et_instance(self):
        noeud = self.modele.classe("app.noeuds.Noeud")
        noms = {a.nom for a in noeud.attributs}
        self.assertLessEqual({"valeur", "parent", "identifiant",
                              "compteur_instances", "registre"}, noms)
        compte = next(a for a in noeud.attributs if a.nom == "compteur_instances")
        self.assertEqual(compte.portee, "classe")
        self.assertEqual(compte.annotation, "int")
        self.assertEqual(compte.valeur_defaut, "0")
        parent = next(a for a in noeud.attributs if a.nom == "parent")
        self.assertEqual(parent.portee, "instance")
        self.assertEqual(parent.annotation, "Optional[Noeud]")
        # attribut documenté via la section "Attributes:" fusionné
        self.assertIsNotNone(parent.doc)
        self.assertIn("parent", parent.doc.texte.lower())

    def test_signatures_annotations_defauts(self):
        init = next(m for m in self.modele.classe("app.noeuds.Noeud").methodes
                    if m.nom == "__init__")
        self.assertEqual([p.nom for p in init.params], ["valeur", "parent"])
        self.assertEqual(init.params[0].annotation, "int")
        self.assertEqual(init.params[1].annotation, "Optional[Noeud]")
        self.assertEqual(init.params[1].defaut, "None")
        self.assertEqual(init.retour, "None")
        prof = next(f for f in self.modules["app.utils"].fonctions
                    if f.nom == "profondeur")
        self.assertEqual(prof.retour, "int")
        self.assertEqual(prof.params[0].doc.type, "NoeudBinaire")  # docstring Sphinx

    def test_decorateurs_et_statuts(self):
        noeud = self.modele.classe("app.noeuds.Noeud")
        valider = next(m for m in noeud.methodes if m.nom == "valider")
        self.assertEqual(valider.statut, "staticmethod")
        explor = self.modele.classe("explorateur.Explorateur")
        meth = {m.nom: m for m in explor.methodes}
        self.assertEqual(meth["hauteur"].statut, "propriete")
        self.assertEqual(meth["depuis_liste"].statut, "classmethod")
        self.assertTrue(meth["explorer_en_parallele"].async_)
        forme = self.modele.classe("app.utils.Forme")
        self.assertEqual(forme.methodes[0].statut, "abstraite")

    def test_visibilite(self):
        noeud = self.modele.classe("app.noeuds.Noeud")
        meth = {m.nom: m for m in noeud.methodes}
        self.assertEqual(meth["__repr__"].visibilite, "speciale")
        self.assertEqual(meth["est_racine"].visibilite, "publique")
        priv = next(f for f in self.modules["app.utils"].fonctions
                    if f.nom == "_normaliser")
        self.assertEqual(priv.visibilite, "privee")

    def test_docstrings_style_integre(self):
        self.assertEqual(self.modele.classe("app.noeuds.NoeudBinaire").docstring.style, "numpy")
        self.assertEqual(self.modele.classe("app.noeuds.Noeud").docstring.style, "google")
        self.assertEqual(self.modules["app.utils"].docstring.style, "texte_brut")
        prof = next(f for f in self.modules["app.utils"].fonctions if f.nom == "profondeur")
        self.assertEqual(prof.docstring.style, "sphinx")
        est_racine = next(m for m in self.modele.classe("app.noeuds.Noeud").methodes
                          if m.nom == "est_racine")
        self.assertEqual(est_racine.docstring.returns.type, "bool")

    def test_imports(self):
        noeuds = self.modules["app.noeuds"]
        self.assertTrue(any(i.module == "__future__" and "annotations" in i.noms
                            for i in noeuds.imports))
        utils = self.modules["app.utils"]
        rel = next(i for i in utils.imports if i.niveau == 1)
        self.assertEqual(rel.module, "noeuds")
        self.assertIn("NoeudBinaire", rel.noms)
        self.assertTrue(any(i.module == "abc" for i in utils.imports))
        explor = self.modules["explorateur"]
        self.assertTrue(any(i.module == "app.noeuds" and i.niveau == 0
                            for i in explor.imports))

    def test_constantes_de_module(self):
        self.assertIn("VERSION_STRUCTURES", self.modules["app.noeuds"].constantes)
        self.assertIn("__version__", self.modules["app"].constantes)

    def test_module_vide(self):
        vide = self.modules["vide"]
        self.assertEqual(vide.classes, [])
        self.assertEqual(vide.fonctions, [])
        self.assertEqual(vide.docstring.style, "aucun")
        self.assertGreaterEqual(vide.nb_lignes, 1)

    def test_module_docstring(self):
        self.assertEqual(self.modules["app"].docstring.resume,
                         "Application de démonstration PyDocGen "
                         "(projet échantillon de test).")

    # -- exigences de sécurité ---------------------------------------------------

    def test_aucune_execution_du_code_analyse(self):
        # le code analysé ne doit JAMAIS être importé/exécuté
        for nom in ("app", "app.noeuds", "app.utils", "explorateur", "module_casse"):
            self.assertNotIn(nom, sys.modules)

    # -- performances (exigence CDC : < 10 s pour un projet moyen) --------------

    def test_performance_smoke(self):
        self.assertLess(self.modele.analyse.duree_secondes, 10.0)


class TestAnalyseurSource(unittest.TestCase):

    def test_analyse_d_extrait_source(self):
        source = (
            '"""Module de test."""\n'
            'import os\n\n\n'
            'class A:\n'
            '    """Classe A."""\n'
            '    x: int = 1\n\n'
            '    def __init__(self, v):\n'
            '        self.v = v\n\n\n'
            'def f(a: A, *args, key=None, **kw) -> A:\n'
            '    """Fonction f."""\n'
            '    return a\n'
        )
        mod = AnalyseurStatique().analyser_source(source, nom_module="extrait")
        self.assertEqual(mod.docstring.resume, "Module de test.")
        a = mod.classes[0]
        self.assertEqual({at.nom for at in a.attributs}, {"x", "v"})
        f = mod.fonctions[0]
        self.assertEqual([p.nom for p in f.params], ["a", "args", "key", "kw"])
        self.assertEqual([p.kind for p in f.params],
                         ["positionnel", "variable", "mot_cle", "mot_cle_seul"])
        self.assertEqual(f.params[2].defaut, "None")
        self.assertEqual(f.retour, "A")

    def test_classe_imbriquee_remontee_au_module(self):
        source = (
            'class Externe:\n'
            '    """Externe."""\n'
            '    class Interne:\n'
            '        """Interne."""\n'
        )
        mod = AnalyseurStatique().analyser_source(source, nom_module="imb")
        noms = {c.qualname for c in mod.classes}
        self.assertEqual(noms, {"imb.Externe", "imb.Externe.Interne"})
        interne = next(c for c in mod.classes if c.nom == "Interne")
        self.assertTrue(interne.classe_interne)

    def test_chemin_introuvable(self):
        with self.assertRaises(FileNotFoundError):
            AnalyseurStatique().analyser_projet("Z:/nexiste_pas_pydocgen")


if __name__ == "__main__":
    unittest.main()
