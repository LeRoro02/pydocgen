"""Tests V2 — API HTTP (FastAPI) via TestClient, sans réseau."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from pydocgen.api import creer_app
from tests.v2_aides import zip_en_memoire, depot_git_local


class BaseAPI(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.base = Path(self._tmp.name)
        # mode="local" : les tests API délibérément une instance locale
        # isolée (tmp dir + workers embarqués synchrones), même quand ils
        # tournent dans un conteneur dont l'environnement pointe vers la
        # pile dist (Redis/Postgres) : sinon ils partageraient l'état
        # réel et la validation dépendrait du moment du worker.
        self.app = creer_app(self.base / "donnees", mode="local")
        self.client = TestClient(self.app)
        self.stockage = self.app.state.stockage
        self.addCleanup(self._tmp.cleanup)

    def importe_zip(self, entrees=None, **params):
        z = zip_en_memoire(entrees or {"app.py": "class A:\n    pass\n"})
        r = self.client.post("/projets/zip",
                             files={"dossier": ("projet.zip", z,
                                                "application/zip")},
                             params=params)
        return r


class TestCycleProjet(BaseAPI):
    def test_zip_202_puis_terminee(self):
        r = self.importe_zip()
        self.assertEqual(r.status_code, 202)
        corps = r.json()
        self.assertEqual(corps["statut"], "EN_ATTENTE")
        a = self.client.get(f"/analyses/{corps['analyse_id']}").json()
        self.assertEqual(a["statut"], "TERMINÉE")
        self.assertGreaterEqual(a["nb_classes"], 1)
        self.assertIsNotNone(a["duree_secondes"])

    def test_liste_detail_et_suppression(self):
        pid = self.importe_zip().json()["projet_id"]
        liste = self.client.get("/projets").json()
        self.assertEqual(liste[0]["id"], pid)
        self.assertEqual(liste[0]["nom"], "projet")   # nom du fichier uploadé
        detail = self.client.get(f"/projets/{pid}").json()
        self.assertEqual(detail["analyse"]["statut"], "TERMINÉE")
        self.assertEqual(self.client.delete(f"/projets/{pid}").status_code, 204)
        self.assertEqual(self.client.get(f"/projets/{pid}").status_code, 404)

    def test_relance_analyse(self):
        pid = self.importe_zip().json()["projet_id"]
        r = self.client.post(f"/projets/{pid}/analyses")
        self.assertEqual(r.status_code, 202)
        a = self.client.get(f"/analyses/{r.json()['analyse_id']}").json()
        self.assertEqual(a["statut"], "TERMINÉE")

    def test_sante(self):
        r = self.client.get("/sante")
        self.assertEqual(r.json()["statut"], "OK")


class TestGitViaAPI(BaseAPI):
    def test_git_local_202_puis_terminee(self):
        depot = depot_git_local(self.base / "depot")
        r = self.client.post("/projets",
                             json={"source": "git", "url": str(depot)})
        self.assertEqual(r.status_code, 202)
        a = self.client.get(f"/analyses/{r.json()['analyse_id']}").json()
        self.assertEqual(a["statut"], "TERMINÉE")

    def test_source_inconnue_400(self):
        r = self.client.post("/projets", json={"source": "ftp", "url": "x"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["detail"]["code"], "source_inconnue")

    def test_git_prive_401_sans_fuite_de_jeton(self):
        from git.exc import GitCommandError
        secret = "ghp_JETON_JAMAIS_RESTITUE"
        erreur = GitCommandError(
            "clone", 128,
            stderr=f"fatal: Authentication failed for "
                   f"'https://oauth2:{secret}@github.com/acme/x.git/'")
        with mock.patch("git.Repo.clone_from", side_effect=erreur):
            r = self.client.post("/projets", json={
                "source": "git", "url": "https://github.com/acme/x.git",
                "jeton": secret})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["detail"]["code"], "git_auth")
        self.assertNotIn(secret, r.text)


class TestErreursAPI(BaseAPI):
    def test_zipslip_400(self):
        r = self.importe_zip({"app.py": "x=1\n",
                              "../../../pwned.py": "x=1\n"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["detail"]["code"], "zip_dangereux")
        self.assertEqual(self.client.get("/projets").json(), [])

    def test_zip_invalide_400(self):
        r = self.client.post("/projets/zip",
                             files={"dossier": ("p.zip", b"non-zip",
                                                "application/zip")})
        self.assertEqual(r.status_code, 400)

    def test_404_analyse_et_projet(self):
        self.assertEqual(self.client.get("/analyses/a-inconnu").status_code, 404)
        self.assertEqual(self.client.get("/projets/p-inconnu").status_code, 404)
        self.assertEqual(self.client.delete("/projets/p-inconnu").status_code, 404)
        self.assertEqual(
            self.client.get("/projets/p-inconnu/arborescence").status_code, 404)

    def test_arborescence_409_si_non_terminee(self):
        """Analyse créée mais jamais exécutée (EN_ATTENTE) → 409 Conflict."""
        fiche = self.stockage.creer_projet("en-attente", source="dossier")
        self.stockage.creer_analyse(fiche.id)
        r = self.client.get(f"/projets/{fiche.id}/arborescence")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"]["code"], "analyse_non_terminee")


class TestArborescence(BaseAPI):
    def test_arbre_reconstruit(self):
        z = zip_en_memoire({"app.py": "class A:\n    pass\n",
                            "pkg/mod.py": "def f():\n    pass\n"})
        pid = self.client.post(
            "/projets/zip",
            files={"dossier": ("p.zip", z, "application/zip")}).json()["projet_id"]
        r = self.client.get(f"/projets/{pid}/arborescence")
        self.assertEqual(r.status_code, 200)
        corps = r.json()
        noms = {n["nom"] for n in corps["arbre"]["enfants"]}
        self.assertIn("app.py", noms)
        self.assertIn("pkg", noms)
        self.assertEqual(corps["stats"]["nb_modules"], 2)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
