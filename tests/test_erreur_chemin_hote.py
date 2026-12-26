# tests/test_erreur_chemin_hote.py
"""Le chemin d'un dossier invisible par le serveur doit être expliqué,
pas résolu silencieusement depuis le répertoire courant (/app en Docker)."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pydocgen.importer import ErreurImport, GestionnaireImport
from pydocgen.stockage import StockageProjets


class TestErreurCheminHote(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.g = GestionnaireImport(StockageProjets(Path(self._tmp.name)))

    def tearDown(self):
        self._tmp.cleanup()

    def test_chemin_windows_sous_posix_explique_docker(self):
        with mock.patch("pydocgen.importer.os.name", "posix"):
            with self.assertRaises(ErreurImport) as ctx:
                self.g.importer_dossier("C:\\Users\\moi\\projet")
        self.assertEqual(ctx.exception.code, "dossier_hote_invisible")
        self.assertIn("Docker", str(ctx.exception))
        self.assertIn("ZIP", str(ctx.exception))

    def test_chemin_reseau_windows_sous_posix(self):
        with mock.patch("pydocgen.importer.os.name", "posix"):
            with self.assertRaises(ErreurImport) as ctx:
                self.g.importer_dossier("\\\\serveur\\partage\\projet")
        self.assertEqual(ctx.exception.code, "dossier_hote_invisible")

    def test_dossier_absent_classique_restre_introuvable(self):
        with self.assertRaises(ErreurImport) as ctx:
            self.g.importer_dossier(str(Path(self._tmp.name) / "absent"))
        self.assertEqual(ctx.exception.code, "repertoire_introuvable")

    def test_dossier_existant_importe(self):
        src = Path(self._tmp.name) / "vrai"
        src.mkdir()
        (src / "a.py").write_text("X = 1\n", encoding="utf-8")
        fiche = self.g.importer_dossier(str(src))
        self.assertEqual(
            (self.g.stockage.dossier_source(fiche.id) / "a.py").read_text(
                encoding="utf-8"),
            "X = 1\n")


if __name__ == "__main__":
    unittest.main()
