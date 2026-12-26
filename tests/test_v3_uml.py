"""Tests V3 — génération UML (moteur PlantUML avec repli .puml assumé)."""
import os
import tempfile
import time
import unittest

from pydocgen import generer_puml, generer_et_rendre

MODELE = {
    "projet": {"nom": "demo"},
    "modules": [
        {"nom": "demo.base", "chemin": "demo/base.py", "docstring": "Base.",
         "imports": [], "classes": [
             {"nom": "Machin", "qualname": "demo.base.Machin",
              "bases": ["object"], "docstring": "Une classe.",
              "attributs": [{"nom": "age", "annotation": "int"}],
              "methodes": [{"nom": "parle", "params": [{"nom": "self"}],
                            "retour": "str", "statut": "normale"}]}],
         "fonctions": [], "constantes": [], "erreur_lecture": None},
        {"nom": "demo.sous", "chemin": "demo/sous/__init__.py",
         "docstring": None, "imports": ["from demo.base import Machin"],
         "classes": [
             {"nom": "Machin", "qualname": "demo.sous.Machin",
              "bases": ["Machin"], "docstring": None,
              "attributs": [], "methodes": []}],
         "fonctions": [], "constantes": [], "erreur_lecture": None},
    ],
    "relations": [
        {"source": "demo.sous.Machin", "cible": "demo.base.Machin",
         "type": "allie_a", "detail": "dépend de"},
    ],
    "erreurs": [],
}


class TestGenerePuml(unittest.TestCase):
    def test_structure_complete(self):
        puml = generer_puml(MODELE)
        self.assertIn("@startuml", puml)
        self.assertIn("skinparam classAttributeIconSize 0", puml)
        self.assertIn("class Machin {", puml)
        self.assertIn("+age : int", puml)
        self.assertIn("+parle(self): str", puml)
        self.assertIn("Machin_2 --> Machin : dépend de", puml)
        self.assertNotIn("--|> --|>", puml)

    def test_alias_as_interdit_en_classes(self):
        # PlantUML rejette « as » sur une classe de niveau 1 : jamais.
        for ligne in generer_puml(MODELE).splitlines():
            if ligne.strip().startswith("class "):
                self.assertNotIn(" as ", ligne, ligne)

    def test_pas_autoheritage(self):
        # base « Machin » depuis demo.sous.Machin ne doit JAMAIS pointer
        # vers la classe elle-même.
        puml = generer_puml(MODELE)
        self.assertIn("Machin_2 --|> Machin", puml)
        self.assertNotIn("Machin --|> Machin", puml)
        self.assertNotIn("Machin_2 --|> Machin_2", puml)

    def test_homonymes_suffixes(self):
        puml = generer_puml(MODELE)
        self.assertIn("class Machin {", puml)
        self.assertIn("class Machin_2 {", puml)

    def test_paquet_filtre(self):
        puml = generer_puml(MODELE, paquet="demo.sous")
        self.assertIn("[demo.sous]", puml)          # titre filtré
        self.assertIn("class Machin {", puml)        # seul le périmètre
        self.assertNotIn("Machin_2", puml)           # demo.base exclu
        self.assertNotIn("+parle(self)", puml)

    def test_paquet_inexistant_refuse(self):
        with self.assertRaises(ValueError):
            generer_puml(MODELE, paquet="nexiste_pas")

    def test_detail_synthetique(self):
        puml = generer_puml(MODELE, detail="synthetique")
        self.assertIn("+age : int", puml)
        self.assertNotIn("+parle(self)", puml)

    def test_rendu_svg_ou_repli(self):
        res = generer_et_rendre(MODELE)
        self.assertIn(res["moteur"], {"plantuml", "puml_seul"})
        self.assertIn("@startuml", res["puml"])
        if os.environ.get("PYDOCGEN_PLANTUML_JAR"):
            # sonde explicite exigée par la fiche de recette V3
            self.assertEqual(res["moteur"], "plantuml")
            self.assertTrue(res["svg"].lstrip().startswith(b"<svg"))


class TestFilesDeJobs(unittest.TestCase):
    """Le worker AST (« --file analyse ») doit écouter LA file des analyses :
    en V3, l'orthographe « analyse » du CLI et « analyser » de l'API avaient
    fait écouter au worker la file UML — invisible en local, bloquant en dist.
    """

    def test_memes_orthographes_meme_file(self):
        from pydocgen.infra import Configuration
        cfg = Configuration(mode="local")
        self.assertIs(cfg.file_jobs("analyse"), cfg.file_jobs("analyser"))
        self.assertIsNot(cfg.file_jobs("analyse"), cfg.file_jobs("uml"))


class TestRenduApi(unittest.TestCase):
    """Cycle complet en mode local (worker UML embarqué sur file FileLocale)."""

    def setUp(self):
        from fastapi.testclient import TestClient
        from pydocgen.api import creer_app
        from pydocgen import infra
        # chaque app de test repart d'une file locale vierge : sinon les
        # fils embarqués des tests précédents volent les jobs de celui-ci.
        infra._FILES_LOCAUX.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.client = TestClient(creer_app(self.tmp.name, mode="local"))

    def tearDown(self):
        self.tmp.cleanup()

    def _projet_annalyse(self):
        src = tempfile.TemporaryDirectory()
        self.addCleanup(src.cleanup)
        base = src.name
        import os as _os
        _os.makedirs(_os.path.join(base, "mono"), exist_ok=True)
        with open(_os.path.join(base, "mono", "__init__.py"), "w",
                  encoding="utf-8") as f:
            f.write('"""P."""\n')
        with open(_os.path.join(base, "mono", "core.py"), "w",
                  encoding="utf-8") as f:
            f.write("class Noeud:\n    'class.'\n    def run(self): pass\n")
        r = self.client.post("/projets", json={"source": "dossier",
                                               "chemin": base, "nom": "mono"})
        self.assertEqual(r.status_code, 202, r.text)
        pid = r.json()["projet_id"]
        cid = r.json()["analyse_id"]
        for _ in range(300):
            time.sleep(0.1)
            a = self.client.get(f"/analyses/{cid}").json()
            if a["statut"] in {"TERMINÉE", "ÉCHOUÉE"}:
                break
        self.assertEqual(a["statut"], "TERMINÉE", a)
        return pid, cid

    def test_cycle_complet_rendu(self):
        pid, aid = self._projet_annalyse()
        r = self.client.post(f"/projets/{pid}/uml",
                             json={"analyse_id": aid, "detail": "complet"})
        self.assertEqual(r.status_code, 202, r.text)
        rid = r.json()["rendu_id"]
        for _ in range(300):
            time.sleep(0.1)
            rendu = self.client.get(f"/rendus/{rid}").json()
            if rendu["statut"] in {"TERMINÉE", "ÉCHOUÉE"}:
                break
        self.assertEqual(rendu["statut"], "TERMINÉE", rendu)
        self.assertIn(rendu["moteur"], {"plantuml", "puml_seul"})
        c = self.client.get(f"/projets/{pid}/uml/{rid}/contenu?format=puml")
        self.assertEqual(c.status_code, 200)
        self.assertIn("@startuml", c.text)
        s = self.client.get(f"/projets/{pid}/uml/{rid}/contenu?format=svg")
        if rendu["moteur"] == "plantuml":
            self.assertEqual(s.status_code, 200)
            self.assertTrue(s.content.lstrip().startswith(b"<svg"))
        else:
            self.assertEqual(s.status_code, 409)
            self.assertEqual(s.json()["detail"]["code"], "svg_indisponible")

    def test_uml_sur_analyse_non_terminee(self):
        from pydocgen.stockage import StockageProjets
        st = StockageProjets(self.tmp.name)
        f = st.creer_projet("x", source="dossier")
        st.creer_analyse(f.id)                                # EN_ATTENTE
        r = self.client.post(f"/projets/{f.id}/uml")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"]["code"], "analyse_non_terminee")

    def test_erreur_prefixe_inexistant(self):
        pid, _ = self._projet_annalyse()
        r = self.client.post(f"/projets/{pid}/uml",
                             json={"paquet": "nexiste_pas"})
        self.assertEqual(r.status_code, 202)
        rid = r.json()["rendu_id"]
        for _ in range(300):
            time.sleep(0.1)
            rendu = self.client.get(f"/rendus/{rid}").json()
            if rendu["statut"] in {"TERMINÉE", "ÉCHOUÉE"}:
                break
        self.assertEqual(rendu["statut"], "ÉCHOUÉE", rendu)
        self.assertIn("Aucune classe", rendu["message_erreur"])

    def test_formats_et_404(self):
        pid, _ = self._projet_annalyse()
        rid = self.client.post(f"/projets/{pid}/uml").json()["rendu_id"]
        for _ in range(300):
            time.sleep(0.1)
            if self.client.get(f"/rendus/{rid}").json()["statut"] == "TERMINÉE":
                break
        self.assertEqual(
            self.client.get(f"/projets/{pid}/uml/{rid}/contenu?format=pdf")
            .status_code, 400)
        self.assertEqual(self.client.get("/rendus/u_nul").status_code, 404)
        self.assertEqual(self.client.get("/projets/p_inex/uml").status_code,
                         404)
        r = self.client.get(f"/projets/{pid}/uml")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["id"], rid)


if __name__ == "__main__":
    unittest.main()
