"""Tests de l'interface en ligne de commande."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from pydocgen.cli import main

RACINE = Path(__file__).parent / "samples" / "projet_exemple"


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class TestCli(unittest.TestCase):

    def test_resume_lisible(self):
        code, out, _ = _run(["analyser", str(RACINE)])
        self.assertEqual(code, 0)
        self.assertIn("Modules", out)
        self.assertIn("TERMINÉE", out)
        self.assertIn("module_casse.py", out)     # l'erreur est affichée

    def test_json_stdout(self):
        code, out, _ = _run(["analyser", str(RACINE), "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["stats"]["modules"], 5)
        self.assertEqual(len(data["erreurs"]), 1)

    def test_sortie_fichier(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "modele.json"
            code, out, err = _run(["analyser", str(RACINE), "-o", str(dest)])
            self.assertEqual(code, 0)
            self.assertTrue(dest.exists())
            data = json.loads(dest.read_text(encoding="utf-8"))
            self.assertEqual(data["stats"]["classes"], 5)
            self.assertIn("écrit", err)

    def test_chemin_inexistant_code_2(self):
        code, _, err = _run(["analyser", "Z:/ repertoire inexistant xyz"])
        self.assertEqual(code, 2)
        self.assertIn("Erreur", err)

    def test_version(self):
        with self.assertRaises(SystemExit) as ctx:
            _run(["--version"])
        self.assertEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
