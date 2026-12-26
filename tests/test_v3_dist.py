# -*- coding: utf-8 -*-
"""Tests V3 du mode distribué — rendus UML à travers la pile Docker réelle.

Mode d'emploi identique à test_v25_dist.py :
    set PYDOCGEN_TEST_DIST=1
    python -m unittest discover -s tests -t .
"""

import io
import os
import time
import unittest
import zipfile

DIST = os.environ.get("PYDOCGEN_TEST_DIST") == "1"
BASE = os.environ.get("PYDOCGEN_URL", "http://127.0.0.1:8000")


@unittest.skipUnless(DIST, "mode dist : PYDOCGEN_TEST_DIST=1 + pile Docker active")
class TestUmlDist(unittest.TestCase):
    """Le rendu UML traverse gateway → Redis → uml-svc → MinIO → gateway."""

    def _importer_zip(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            # setup.py à la racine : sinon l'analyseur détecte « mini/ » comme
            # base unique (layout src) et les modules perdent leur préfixe.
            z.writestr("setup.py", "# emplacement\n")
            z.writestr("mini/__init__.py", '"""Mini."""\n')
            z.writestr("mini/core.py",
                       "class Base:\n    pass\n\n"
                       "class Derivee(Base):\n"
                       "    def __init__(self):\n        self.v = 1\n")
            z.writestr("mini/util.py",
                       "from mini.core import Derivee\n\n"
                       "class Outil:\n"
                       "    def __init__(self):\n        self.d = Derivee()\n")
        import httpx
        r = httpx.post(f"{BASE}/projets/zip",
                       files={"dossier": ("mini.zip", buf.getvalue(),
                                           "application/zip")},
                       timeout=60)
        self.assertEqual(r.status_code, 202, r.text)
        return r.json()["projet_id"], r.json()["analyse_id"]

    def _attendre(self, meth, url, statuts, deadline=120):
        import httpx
        t0 = time.time()
        while time.time() - t0 < deadline:
            r = httpx.get(url, timeout=10)
            if r.status_code == 200 and r.json()["statut"] in statuts:
                return r.json()
            time.sleep(0.5)
        self.fail(f"{url} jamais dans {statuts}")

    def test_sante_expose_file_uml(self):
        import httpx
        e = httpx.get(f"{BASE}/sante", timeout=10).json()
        self.assertEqual(e["mode"], "dist")
        self.assertIn("file_uml", e)

    def test_cycle_rendu_dist(self):
        import httpx
        pid, aid = self._importer_zip()
        self._attendre("GET", f"{BASE}/analyses/{aid}",
                       ("TERMINÉE", "ÉCHOUÉE"))
        r = httpx.post(f"{BASE}/projets/{pid}/uml",
                       json={"detail": "complet"}, timeout=30)
        self.assertEqual(r.status_code, 202, r.text)
        rendu = self._attendre("GET", f"{BASE}/rendus/{r.json()['rendu_id']}",
                               ("TERMINÉE", "ÉCHOUÉE"))
        self.assertEqual(rendu["statut"], "TERMINÉE", rendu)
        # Les conteneurs PyDocGen embarquent Java+jar : le SVG est attendu.
        self.assertEqual(rendu["moteur"], "plantuml")
        c = httpx.get(f"{BASE}/projets/{pid}/uml/{rendu['id']}"
                      "/contenu?format=svg", timeout=30)
        self.assertEqual(c.status_code, 200)
        self.assertIn(b"<svg", c.content[:200])
        self.assertIn(b"Derivee", c.content)
        p = httpx.get(f"{BASE}/projets/{pid}/uml/{rendu['id']}"
                      "/contenu?format=puml", timeout=30)
        self.assertIn("@startuml", p.text)

    def test_rendu_filtre_paquet_dist(self):
        import httpx
        pid, aid = self._importer_zip()
        self._attendre("GET", f"{BASE}/analyses/{aid}",
                       ("TERMINÉE", "ÉCHOUÉE"))
        r = httpx.post(f"{BASE}/projets/{pid}/uml",
                       json={"paquet": "mini"}, timeout=30)
        rendu = self._attendre("GET", f"{BASE}/rendus/{r.json()['rendu_id']}",
                               ("TERMINÉE", "ÉCHOUÉE"))
        self.assertEqual(rendu["statut"], "TERMINÉE", rendu)

    def test_suppression_cascade_rendus(self):
        import httpx
        pid, aid = self._importer_zip()
        self._attendre("GET", f"{BASE}/analyses/{aid}",
                       ("TERMINÉE", "ÉCHOUÉE"))
        r = httpx.post(f"{BASE}/projets/{pid}/uml", timeout=30)
        self._attendre("GET", f"{BASE}/rendus/{r.json()['rendu_id']}",
                       ("TERMINÉE", "ÉCHOUÉE"))
        d = httpx.delete(f"{BASE}/projets/{pid}", timeout=30)
        self.assertEqual(d.status_code, 204)
        self.assertEqual(httpx.get(f"{BASE}/projets/{pid}",
                                   timeout=10).status_code, 404)
        # le rendu associé a suivi la cascade PostgreSQL (ON DELETE CASCADE)
        self.assertEqual(httpx.get(f"{BASE}/rendus/{r.json()['rendu_id']}",
                                   timeout=10).status_code, 404)


if __name__ == "__main__":
    unittest.main()
