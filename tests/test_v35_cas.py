"""Tests V3.5 — cas d'utilisation : générateur + API à pipeline séparé.

Indépendance vérifiée ici : file distincte, rendus typés, étanchéité des
routes de contenu entre /uml (classes) et /cas (cas d'utilisation).
"""
import tempfile
import unittest
from pathlib import Path

from pydocgen.cas_utilisation import (collecter_cas, generer_et_rendre,
                                      generer_puml)

MODELE_WEB = {
    "projet": {"nom": "webdemo"},
    "modules": [
        {"nom": "webdemo.api", "chemin": "webdemo/api.py",
         "imports": [{"module": "fastapi"}, {"module": "fastapi",
                                                  "noms": ["FastAPI"]}],
         "classes": [],
         "fonctions": [
             {"nom": "liste_users", "decorators": ['app.get("/users")'],
              "docstring": {"resume": "Lister les utilisateurs"},
              "visibilite": "publique"},
             {"nom": "cree_user", "decorators": ['app.post("/users")'],
              "docstring": {"resume": ""}, "visibilite": "publique"},
         ],
         "constantes": []},
        {"nom": "webdemo.__main__", "chemin": "webdemo/__main__.py",
         "imports": [], "classes": [],
         "fonctions": [{"nom": "main", "decorators": [],
                        "docstring": {"resume": "Lancer le serveur"},
                        "visibilite": "publique"}],
         "constantes": []},
    ],
    "erreurs": [],
}

MODELE_CLI = {
    "projet": {"nom": "clidemo"},
    "modules": [
        {"nom": "clidemo.cli", "chemin": "clidemo/cli.py",
         "imports": [{"module": "click"}],
         "classes": [],
         "fonctions": [
             {"nom": "exporter", "decorators": ['@click.command("exporter")'],
              "docstring": {"resume": "Exporter les données"},
              "visibilite": "publique"},
             {"nom": "importer", "decorators": ["command"],
              "docstring": {"resume": "Importer un fichier"},
              "visibilite": "publique"},
         ],
         "constantes": []},
    ],
    "erreurs": [],
}

MODELE_BIBLIOTHEQUE = {
    "projet": {"nom": "libdemo"},
    "modules": [
        {"nom": "libdemo.outils", "chemin": "libdemo/outils.py",
         "imports": [], "classes": [],
         "fonctions": [
             {"nom": "formater", "decorators": [],
              "docstring": {"resume": "Formater un texte"},
              "visibilite": "publique"},
             {"nom": "_prive", "decorators": [],
              "docstring": {"resume": "Interne"}, "visibilite": "privee"},
         ],
         "constantes": []},
    ],
    "erreurs": [],
}


class TestCollecte(unittest.TestCase):
    def test_routes_http(self):
        cas = collecter_cas(MODELE_WEB)
        libelles = {c["libelle"] for c in cas}
        self.assertIn("GET /users", libelles)
        self.assertIn("POST /users", libelles)
        client = [c for c in cas if c["acteur"] == "Client HTTP"]
        self.assertEqual(len(client), 2)

    def test_point_execution(self):
        cas = collecter_cas(MODELE_WEB)
        self.assertIn("Lancer webdemo",
                      {c["libelle"] for c in cas})

    def test_commandes_cli(self):
        cas = collecter_cas(MODELE_CLI)
        libelles = {c["libelle"] for c in cas}
        self.assertIn("Exporter les données", libelles)
        acteurs = {c["acteur"] for c in cas}
        self.assertIn("Utilisateur (ligne de commande)", acteurs)

    def test_repli_bibliotheque(self):
        cas = collecter_cas(MODELE_BIBLIOTHEQUE)
        self.assertEqual([c["libelle"] for c in cas], ["Formater un texte"])
        self.assertEqual(cas[0]["acteur"], "Programme appelant")

    def test_plafond(self):
        gros = {"projet": {"nom": "gros"}, "modules": [], "erreurs": []}
        gros["modules"].append({
            "nom": "gros.m", "chemin": "m.py", "imports": [], "classes": [],
            "constantes": [],
            "fonctions": [{"nom": f"f{i}", "decorators": [],
                           "docstring": {"resume": f"Fonction {i}"},
                           "visibilite": "publique"} for i in range(120)]})
        self.assertLessEqual(len(collecter_cas(gros)), 40)


class TestPuml(unittest.TestCase):
    def test_structure_valide(self):
        puml = generer_puml(MODELE_WEB)
        self.assertIn("@startuml", puml)
        self.assertIn("@enduml", puml)
        self.assertIn("left to right direction", puml)
        self.assertIn('rectangle "webdemo"', puml)
        self.assertIn("actor ", puml)
        self.assertIn("--> UC", puml)
        self.assertIn("reconstitués automatiquement", puml.lower())

    def test_identifiants_sans_alias_dangereux(self):
        # mêmes précautions qu'en V3 : uniquement UCi/ACTj comme identifiants
        for ligne in generer_puml(MODELE_WEB).splitlines():
            s = ligne.strip()
            if s.startswith("usecase") or s.startswith("actor"):
                self.assertRegex(s, r'as (UC|ACT)\d+$')

    def test_citons_etochees(self):
        modele = {"projet": {"nom": 'x"y'}, "modules": [
            {"nom": "m", "chemin": "m.py", "imports": [], "classes": [],
             "constantes": [],
             "fonctions": [{"nom": "f", "decorators": [],
                            "docstring": {"resume": 'Dis "bonjour"'},
                            "visibilite": "publique"}]}], "erreurs": []}
        puml = generer_puml(modele)
        # les guillemets internes sont remplacés : jamais de « casse » de la
        # chaîne PlantUML (sinon le rendu planterait)
        self.assertNotIn('"bonjour"', puml)
        self.assertIn("Dis 'bonjour'", puml)

    def test_rendu_contrat(self):
        res = generer_et_rendre(MODELE_WEB)
        self.assertIn("puml", res)
        self.assertIn("svg", res)
        self.assertIn(res["moteur"], ("plantuml", "puml_seul"))


class TestApiCas(unittest.TestCase):
    """Pipeline séparé via l'API (mode local, workers embarqués)."""

    def setUp(self):
        from fastapi.testclient import TestClient
        from pydocgen import infra
        from pydocgen.api import creer_app
        from tests.v2_aides import zip_en_memoire
        # files locales registry partagé par nom : le purger pour que cette
        # app et SES seuls workers embarqués consomment ses jobs
        infra._FILES_LOCAUX.clear()
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.app = creer_app(Path(self._tmp.name) / "donnees", mode="local")
        self.client = TestClient(self.app)
        zip_bytes = zip_en_memoire({
            "webdemo/__init__.py": "",
            "webdemo/api.py": (
                "from fastapi import FastAPI\n"
                "app = FastAPI()\n"
                '@app.get("/users")\n'
                "def liste_users():\n"
                '    """Lister les utilisateurs."""\n'
                "    return []\n"
                '@app.post("/users")\n'
                "def cree_user():\n"
                "    return {}\n"),
            "setup.py": "from setuptools import setup\nsetup(name='webdemo')\n",
        })
        r = self.client.post("/projets/zip",
                             files={"dossier": ("wd.zip", zip_bytes,
                                                "application/zip")})
        self.corps = r.json()
        self.pid = self.corps["projet_id"]

    def tearDown(self):
        self._tmp.cleanup()

    def _attendre(self, path, timeout=30):
        import time
        t0 = time.time()
        while time.time() - t0 < timeout:
            r = self.client.get(path).json()
            if r["statut"] in ("TERMINÉE", "ÉCHOUÉE"):
                return r
            time.sleep(0.3)
        self.fail(f"timeout sur {path}")

    def test_cas_202_puis_terminee(self):
        a = self._attendre(f"/analyses/{self.corps['analyse_id']}")
        self.assertEqual(a["statut"], "TERMINÉE")
        r = self.client.post(f"/projets/{self.pid}/cas", json={})
        self.assertEqual(r.status_code, 202)
        rendu = self._attendre(f"/rendus/{r.json()['rendu_id']}")
        self.assertEqual(rendu["statut"], "TERMINÉE")
        self.assertEqual(rendu["type"], "cas_utilisation")
        contenu = self.client.get(
            f"/projets/{self.pid}/cas/{rendu['id']}/contenu?format=puml")
        self.assertEqual(contenu.status_code, 200)
        self.assertIn("usecase", contenu.text)

    def test_etancheite_routes_contenu(self):
        """Un rendu cas n'est PAS servi par /uml/... et réciproquement."""
        self._attendre(f"/analyses/{self.corps['analyse_id']}")
        rc = self.client.post(f"/projets/{self.pid}/cas", json={}).json()
        rendu_cas = self._attendre(f"/rendus/{rc['rendu_id']}")
        det = self.client.get(
            f"/projets/{self.pid}/uml/{rendu_cas['id']}/contenu")
        self.assertEqual(det.status_code, 404)
        # l'inverse : dernier_rendu de classes ne doit pas sortir le cas
        classes = self.client.get(f"/projets/{self.pid}/uml")
        self.assertEqual(classes.status_code, 404)

    def test_dernier_cas_separe_du_dernier_uml(self):
        self._attendre(f"/analyses/{self.corps['analyse_id']}")
        ru = self.client.post(f"/projets/{self.pid}/uml", json={}).json()
        self._attendre(f"/rendus/{ru['rendu_id']}")
        rc = self.client.post(f"/projets/{self.pid}/cas", json={}).json()
        rendu_cas = self._attendre(f"/rendus/{rc['rendu_id']}")
        d_cas = self.client.get(f"/projets/{self.pid}/cas").json()
        d_uml = self.client.get(f"/projets/{self.pid}/uml").json()
        self.assertEqual(d_cas["id"], rendu_cas["id"])
        self.assertEqual(d_uml["id"], ru["rendu_id"])
        self.assertNotEqual(d_cas["id"], d_uml["id"])

    def test_sante_expose_trois_files(self):
        s = self.client.get("/sante").json()
        self.assertIn("file_uml", s)
        self.assertIn("file_cas", s)   # troisième file visible dès /sante
        self.assertNotEqual(s["file_uml"], s.get("file"))


if __name__ == "__main__":
    unittest.main()
