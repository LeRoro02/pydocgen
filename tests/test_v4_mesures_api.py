"""Tests V4 — route GET /projets/{id}/mesures (mode local, TestClient)."""

import unittest

from tests.test_v2_api import BaseAPI
from tests.v2_aides import zip_en_memoire

SOURCE = '''"""Module mesuré."""


def simple():
    """Doc."""
    return 1


def piegeuse(a, b):
    for i in a:
        if i:
            for j in b:
                while j:
                    if j and i:
                        j -= 1
                    else:
                        j = 0
    return [x for x in a if x] if b else 0
'''


class TestMesures(BaseAPI):
    def _importe(self):
        z = zip_en_memoire({"mesure.py": SOURCE})
        r = self.client.post("/projets/zip",
                             files={"dossier": ("p.zip", z, "application/zip")})
        return r.json()["projet_id"]

    def _modele_sans_sante(self, pid):
        analyse = self.stockage.derniere_analyse(pid)
        modele = self.stockage.charger_modele(analyse["id"])
        modele.pop("sante", None)
        self.stockage.sauvegarder_modele(analyse["id"], modele)

    def test_mesures_apres_import(self):
        pid = self._importe()
        r = self.client.get(f"/projets/{pid}/mesures")
        self.assertEqual(r.status_code, 200)
        m = r.json()["mesures"]
        self.assertEqual(m["taille"]["modules"], 1)
        self.assertGreaterEqual(m["complexite"]["maximum"], 8)
        self.assertIn("piegeuse", m["points_chauds"][0]["nom"])
        self.assertEqual(m["documentation"]["fonctions"]["total"], 2)
        # sérialisation du modèle : la santé est bien persistée avec lui
        analyse = self.stockage.derniere_analyse(pid)
        self.assertIn("sante", self.stockage.charger_modele(analyse["id"]))

    def test_projet_inconnu_404(self):
        r = self.client.get("/projets/p-inexistant/mesures")
        self.assertEqual(r.status_code, 404)

    def test_modele_ancien_409(self):
        pid = self._importe()
        self._modele_sans_sante(pid)
        r = self.client.get(f"/projets/{pid}/mesures")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"]["code"], "mesures_indisponibles")


if __name__ == "__main__":
    unittest.main()
