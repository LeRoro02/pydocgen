# -*- coding: utf-8 -*-
"""Tests V2.5 du mode DISTRIBUTUÉ — exécutés contre la pile Docker réelle.

Par défaut : sautés (aucune infrastructure requise pour la suite normale).
Pour les jouer : démarrer la pile (``docker compose up -d --build``) puis

    set PYDOCGEN_TEST_DIST=1          (PowerShell : $env:PYDOCGEN_TEST_DIST="1")
    python -m unittest discover -s tests -t .

Cible l'URL PYDOCGEN_URL (défaut http://127.0.0.1:8000).
"""

import io
import os
import time
import unittest
import zipfile

DIST = os.environ.get("PYDOCGEN_TEST_DIST") == "1"
BASE = os.environ.get("PYDOCGEN_URL", "http://127.0.0.1:8000")


@unittest.skipUnless(DIST, "mode dist : PYDOCGEN_TEST_DIST=1 + pile Docker active")
class TestModeDist(unittest.TestCase):
    """Contrat API strictement identique en mode micro-services."""

    def _zip(self, nom, entrees):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for n, c in entrees.items():
                z.writestr(n, c)
        octets = buf.getvalue()
        import httpx
        return httpx.post(f"{BASE}/projets/zip",
                          files={"dossier": (nom, octets, "application/zip")},
                          timeout=60)

    def _suivre(self, analyse_id, deadline=120):
        import httpx
        t0 = time.time()
        while time.time() - t0 < deadline:
            r = httpx.get(f"{BASE}/analyses/{analyse_id}", timeout=10)
            if r.status_code == 200 and r.json()["statut"] in \
                    ("TERMINÉE", "ÉCHOUÉE"):
                return r.json()
            time.sleep(0.5)
        self.fail(f"analyse {analyse_id} jamais terminée")

    def test_sante_mode_dist(self):
        import httpx
        s = httpx.get(f"{BASE}/sante", timeout=10).json()
        self.assertEqual(s["mode"], "dist")
        self.assertIn("postgres:OK", s["index"])
        self.assertIn("redis:OK", s["file"])

    def test_cycle_complet_worker_distant(self):
        r = self._zip("unittest1", {"u/app.py": "class A:\n    pass\n"})
        self.assertEqual(r.status_code, 202)
        corps = r.json()
        suivi = self._suivre(corps["analyse_id"])
        self.assertEqual(suivi["statut"], "TERMINÉE", suivi["message_erreur"])
        self.assertGreaterEqual(suivi["nb_modules"], 1)
        # l'arborescence (module reconstruit depuis le modèle en artefact)
        import httpx
        arb = httpx.get(f"{BASE}/projets/{corps['projet_id']}/arborescence",
                        timeout=10)
        self.assertEqual(arb.status_code, 200)

    def test_zip_slip_refusé_par_la_pile(self):
        import httpx
        r = self._zip("malveillant", {"../pwned.py": "x = 1\n"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["detail"]["code"], "zip_dangereux")

    def test_suppression_nettoie(self):
        import httpx
        r = self._zip("unittest2", {"u2/b.py": "class B:\n    pass\n"})
        corps = r.json()
        self._suivre(corps["analyse_id"])
        self.assertEqual(
            httpx.delete(f"{BASE}/projets/{corps['projet_id']}",
                         timeout=20).status_code, 204)
        self.assertEqual(
            httpx.get(f"{BASE}/projets/{corps['projet_id']}",
                      timeout=10).status_code, 404)


if __name__ == "__main__":
    unittest.main()
