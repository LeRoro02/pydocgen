"""Tests V4 — doc-svc (routes /doc, /export) en mode local embarqué."""

import io
import time
import unittest
import zipfile

from fastapi.testclient import TestClient

from pydocgen import infra
from pydocgen.api import creer_app
from tests.v2_aides import zip_en_memoire

import tempfile
from pathlib import Path


SOURCE = '''"""Projet doc."""
import click


class Moteur:
    """Le moteur."""

    def demarre(self) -> bool:
        """Démarre."""
        return True


@click.command()
def lancer():
    """Lance l'outil."""
    return 0
'''


class TestDocSvc(unittest.TestCase):
    def setUp(self):
        infra._FILES_LOCAUX.clear()          # piège connu : file propre/test
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.base = Path(self._tmp.name)
        self.app = creer_app(self.base / "donnees", mode="local")
        self.client = TestClient(self.app)
        self.addCleanup(self._tmp.cleanup)
        z = zip_en_memoire({"app.py": SOURCE})
        r = self.client.post("/projets/zip",
                             files={"dossier": ("p.zip", z, "application/zip")})
        self.corps = r.json()

    def _attendre(self, path, timeout=40):
        for _ in range(int(timeout / 0.3)):
            objet = self.client.get(path).json()
            if objet.get("statut") in ("TERMINÉE", "ÉCHOUÉE"):
                return objet
            time.sleep(0.3)
        self.fail(f"statut non terminal pour {path}")

    def test_document_generé_puis_accessible(self):
        self._attendre(f"/analyses/{self.corps['analyse_id']}")
        r = self.client.post(f"/projets/{self.corps['projet_id']}/doc")
        self.assertEqual(r.status_code, 202)
        self.assertEqual(r.json()["type"], "documentation")
        rendu = self._attendre(f"/rendus/{r.json()['rendu_id']}")
        self.assertEqual(rendu["statut"], "TERMINÉE")
        self.assertIn("docgen", rendu["moteur"])
        rep = self.client.get(
            f"/projets/{self.corps['projet_id']}/doc/{rendu['id']}/contenu")
        self.assertEqual(rep.status_code, 200)
        self.assertIn("text/html", rep.headers["content-type"])
        self.assertIn("Documentation technique", rep.text)
        self.assertIn("Mesures et points chauds", rep.text)

    def test_pdf_repli_honnete(self):
        # Sur un poste sans Pango, le PDF est absent mais le motif est clair
        self._attendre(f"/analyses/{self.corps['analyse_id']}")
        r = self.client.post(f"/projets/{self.corps['projet_id']}/doc")
        rendu = self._attendre(f"/rendus/{r.json()['rendu_id']}")
        rep = self.client.get(
            f"/projets/{self.corps['projet_id']}/doc/{rendu['id']}/contenu?format=pdf")
        if rendu["moteur"] == "docgen+weasyprint":
            self.assertEqual(rep.status_code, 200)
            self.assertTrue(rep.content.startswith(b"%PDF"))
        else:
            self.assertEqual(rep.status_code, 409)
            self.assertEqual(rep.json()["detail"]["code"], "pdf_indisponible")

    def test_etancheite_croisee(self):
        """Un rendu documentation n'est pas visible par les routes uml/cas,
        et un rendu classes pas par la route doc."""
        self._attendre(f"/analyses/{self.corps['analyse_id']}")
        rdoc = self.client.post(f"/projets/{self.corps['projet_id']}/doc").json()
        self._attendre(f"/rendus/{rdoc['rendu_id']}")
        pid = self.corps["projet_id"]
        self.assertEqual(self.client.get(
            f"/projets/{pid}/uml/{rdoc['rendu_id']}/contenu").status_code, 404)
        self.assertEqual(self.client.get(
            f"/projets/{pid}/cas/{rdoc['rendu_id']}/contenu").status_code, 404)
        ruml = self.client.post(f"/projets/{pid}/uml").json()
        self._attendre(f"/rendus/{ruml['rendu_id']}")
        self.assertEqual(self.client.get(
            f"/projets/{pid}/doc/{ruml['rendu_id']}/contenu").status_code, 404)

    def test_export_livrable(self):
        pid = self.corps["projet_id"]
        # sans document → 409 explicite
        self.assertEqual(self.client.get(f"/projets/{pid}/export").status_code, 409)
        self._attendre(f"/analyses/{self.corps['analyse_id']}")
        ru = self.client.post(f"/projets/{pid}/uml")
        self._attendre(f"/rendus/{ru.json()['rendu_id']}")
        self._attendre(
            f"/rendus/{self.client.post(f'/projets/{pid}/doc').json()['rendu_id']}")
        rep = self.client.get(f"/projets/{pid}/export")
        self.assertEqual(rep.status_code, 200)
        self.assertEqual(rep.headers["content-type"], "application/zip")
        with zipfile.ZipFile(io.BytesIO(rep.content)) as zf:
            noms = set(zf.namelist())
            self.assertIn("manifeste.json", noms)
            self.assertIn("modele.json", noms)
            self.assertIn("document.html", noms)
            self.assertIn("diagramme-classes.svg", noms)
            import json
            manifeste = json.loads(zf.read("manifeste.json"))
            self.assertEqual(manifeste["projet"]["id"], pid)
            self.assertIn("documentation", manifeste["rendus"])


if __name__ == "__main__":
    unittest.main()
