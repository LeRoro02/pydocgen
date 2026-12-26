"""Tests unitaires du parseur de docstrings (Google / Sphinx / NumPy / brut)."""

import unittest

from pydocgen.docstrings import parse

GOOGLE = """Fait quelque chose d'utile.

    Description longue sur
    deux lignes.

    Args:
        alpha: Premier paramètre,
            avec une continuation indentée.
        beta (int): Deuxième paramètre.

    Returns:
        str: Le résultat.

    Raises:
        KeyError: si la clé manque.
        ValueError: si la valeur est nulle.
    """

SPHINX = """Calcule la profondeur d'un arbre.

    :param racine: Racine de l'arbre à parcourir.
    :type racine: NoeudBinaire
    :return: Nombre de niveaux de l'arbre.
    :rtype: int
    :raises ValueError: si la racine est ``None``.
    """

NUMPY = """Convertit une valeur.

    Parameters
    ----------
    x : float
        La valeur à convertir.
    mode : str, optional
        Mode de conversion.

    Returns
    -------
    int
        La valeur convertie.
    """

BRUT = """Un simple résumé.

    Deuxième paragraphe descriptif."""


class TestDocstrings(unittest.TestCase):

    def test_vide(self):
        r = parse(None)
        self.assertEqual(r.style, "aucun")
        r2 = parse("   ")
        self.assertEqual(r2.style, "aucun")

    def test_style_brut(self):
        r = parse(BRUT)
        self.assertEqual(r.style, "texte_brut")
        self.assertEqual(r.resume, "Un simple résumé.")
        self.assertIn("paragraphe", r.description)

    def test_google_resume_et_description(self):
        r = parse(GOOGLE)
        self.assertEqual(r.style, "google")
        self.assertEqual(r.resume, "Fait quelque chose d'utile.")
        self.assertEqual(r.description, "Description longue sur deux lignes.")

    def test_google_params(self):
        r = parse(GOOGLE)
        self.assertIn("alpha", r.params)
        self.assertIn("beta", r.params)
        self.assertEqual(r.params["beta"].type, "int")
        # continuation de ligne rattachée au paramètre précédent
        self.assertIn("continuation", r.params["alpha"].texte)

    def test_google_returns_et_raises(self):
        r = parse(GOOGLE)
        self.assertIsNotNone(r.returns)
        self.assertEqual(r.returns.type, "str")
        self.assertEqual(r.returns.texte, "Le résultat.")
        self.assertEqual(len(r.raises), 2)
        self.assertEqual(r.raises[0].type, "KeyError")
        self.assertEqual(r.raises[1].texte, "si la valeur est nulle.")

    def test_sphinx(self):
        r = parse(SPHINX)
        self.assertEqual(r.style, "sphinx")
        self.assertEqual(r.resume, "Calcule la profondeur d'un arbre.")
        self.assertEqual(r.params["racine"].type, "NoeudBinaire")
        self.assertEqual(r.params["racine"].texte, "Racine de l'arbre à parcourir.")
        self.assertEqual(r.returns.type, "int")
        self.assertEqual(r.returns.texte, "Nombre de niveaux de l'arbre.")
        self.assertEqual(r.raises[0].type, "ValueError")

    def test_numpy(self):
        r = parse(NUMPY)
        self.assertEqual(r.style, "numpy")
        self.assertEqual(r.params["x"].type, "float")
        self.assertEqual(r.params["x"].texte, "La valeur à convertir.")
        self.assertEqual(r.params["mode"].type, "str, optional")
        self.assertEqual(r.returns.type, "int")
        self.assertEqual(r.returns.texte, "La valeur convertie.")

    def test_ne_leve_jamais_exception(self):
        for crado in [":param:", "Args:", "----", "Returns\n----\n::", ":returns:"]:
            r = parse(crado)          # doit revenir sans exception
            self.assertIsNotNone(r.style)


if __name__ == "__main__":
    unittest.main()
