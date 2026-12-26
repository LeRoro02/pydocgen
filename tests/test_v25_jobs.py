# -*- coding: utf-8 -*-
"""Tests V2.5 — socle micro-services (sans infrastructure Docker).

Le pipeline distribué (archive d'artefacts → file de jobs → worker) est testé
avec ses implémentations LOCALES (ArtefactsDisque + FileLocale), branches
derrière la même interface que MinIO/Redis. Le mode dist réel (PostgreSQL +
MinIO + Redis) est validé par la campagne e2e Docker séparée.
"""

import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

from tests.v2_aides import ecrire_projet_simple, zip_en_memoire

from pydocgen.importer import GestionnaireImport
from pydocgen.infra import (
    ArtefactsDisque, FileLocale, archiver_repertoire,
    extraire_archive_protegee, recuperer_orphelines, traiter_job,
)
from pydocgen.stockage import StockageProjets



class StockageSemiDist(StockageProjets):
    """Stockage JSON + artefacts disque : même surface que IndexDist."""

    def __init__(self, dossier):
        super().__init__(dossier)
        self.artefacts = ArtefactsDisque(Path(dossier) / "artefacts")
        self.staging = Path(dossier) / "staging"

    def dossier_source(self, projet_id):
        return self.staging / projet_id

    def finaliser_import(self, projet_id):
        from pydocgen.stockage import retirer_arbre
        dossier = self.dossier_source(projet_id)
        with tempfile.TemporaryDirectory() as tmp:
            paquet = Path(tmp) / "source.zip"
            archiver_repertoire(dossier, paquet)
            cle = f"projets/{projet_id}/source.zip"
            self.artefacts.mettre(cle, paquet.read_bytes())
        retirer_arbre(dossier)
        return cle

    def source_archive(self, projet_id):
        donnees = self.artefacts.prendre(f"projets/{projet_id}/source.zip")
        if donnees is None:
            raise FileNotFoundError(projet_id)
        tmp = Path(tempfile.mkdtemp()) / "source.zip"
        tmp.write_bytes(donnees)
        return tmp


class TestArchives(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_archive_then_extract_roundtrip(self):
        src = ecrire_projet_simple(self.tmp / "src")
        paquet = self.tmp / "s.zip"
        archiver_repertoire(src, paquet)
        dest = self.tmp / "out"
        extraire_archive_protegee(paquet, dest)
        self.assertTrue((dest / "app.py").exists() or
                        any(dest.rglob("*.py")))

    def test_extraction_refuse_zip_slip(self):
        # Archive construite à la main avec une entrée ../pwned.py :
        # même issue, l'extraction de NOS artefacts doit refuser.
        malfaisant = self.tmp / "mal.zip"
        with zipfile.ZipFile(malfaisant, "w") as z:
            z.writestr("../pwned.py", "x = 1\n")
        with self.assertRaises(ValueError):
            extraire_archive_protegee(malfaisant, self.tmp / "out2")
        self.assertFalse((self.tmp / "pwned.py").exists())

    def test_plafond_taille(self):
        src = ecrire_projet_simple(self.tmp / "src2")
        with self.assertRaises(ValueError):
            archiver_repertoire(src, self.tmp / "s2.zip", taille_max=1)


class TestPipelineJobs(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.stockage = StockageSemiDist(self.tmp / "donnees")
        self.fichier = GestionnaireImport(self.stockage)
        self.file = FileLocale()

    def _importer_zip(self):
        archive = zip_en_memoire({"demo/app.py": "class A:\n    def m(self): pass\n"})
        chemin = self.tmp / "demo.zip"
        chemin.write_bytes(archive)
        fiche = self.fichier.importer_zip(chemin, nom="demo")
        self.stockage.finaliser_import(fiche.id)
        return fiche

    def test_job_terminé_et_modele_en_artefact(self):
        fiche = self._importer_zip()
        analyse = self.stockage.creer_analyse(fiche.id)
        self.file.envoyer({"analyse_id": analyse["id"],
                           "projet_id": fiche.id})
        # worker en fil : la file est locale, un thread la consomme
        arret = {"fini": False}

        def tourner():
            while not arret["fini"]:
                job = self.file.prendre(attente=0.2)
                if job:
                    traiter_job(job, self.stockage)
                    return
        t = threading.Thread(target=tourner, daemon=True)
        t.start()
        t.join(timeout=30)
        suivi = self.stockage.obtenir_analyse(analyse["id"])
        self.assertEqual(suivi["statut"], "TERMINÉE", suivi["message_erreur"])
        self.assertTrue(suivi["nb_modules"] >= 1)
        # le modèle est reproductible depuis l'index (IndexDist l'écrirait en
        # artefact MinIO ; ici l'index disque l'écrit dans le dossier projet)
        modele = self.stockage.charger_modele(analyse["id"])
        self.assertIsNotNone(modele)
        self.assertGreaterEqual(len(modele["modules"]), 1)

    def test_idempotence_job_deja_traite(self):
        fiche = self._importer_zip()
        analyse = self.stockage.creer_analyse(fiche.id)
        job = {"analyse_id": analyse["id"], "projet_id": fiche.id}
        traiter_job(job, self.stockage)
        # un doublon (relevage après course) ne doit rien exécuter de plus
        self.assertFalse(traiter_job(job, self.stockage))

    def test_orpheline_remise_en_file(self):
        fiche = self._importer_zip()
        analyse = self.stockage.creer_analyse(fiche.id)
        # simule un worker tué juste après le claim :
        analyse.update(statut="EN_COURS",
                       debut="2020-01-01T00:00:00+00:00")
        self.stockage.mettre_a_jour_analyse(analyse)
        n = recuperer_orphelines(self.stockage, self.file, age_sec=5)
        self.assertEqual(n, 1)
        job = self.file.prendre(attente=1)
        self.assertEqual(job["analyse_id"], analyse["id"])
        traiter_job(job, self.stockage)
        self.assertEqual(
            self.stockage.obtenir_analyse(analyse["id"])["statut"], "TERMINÉE")

    def test_analyse_visible_dès_la_création(self):
        # Régression V2.5 : l'analyse EN_ATTENTE doit être lisible par un
        # processus worker DISTINCT immédiatement après le 202 (pas seulement
        # à la fin de l'analyse — bug corrigé du stockage JSON local).
        fiche = self._importer_zip()
        analyse = self.stockage.creer_analyse(fiche.id)
        suivi = self.stockage.obtenir_analyse(analyse["id"])
        self.assertIsNotNone(suivi)
        self.assertEqual(suivi["statut"], "EN_ATTENTE")

    def test_staging_purgé_après_finalisation(self):
        fiche = self._importer_zip()
        self.assertFalse(self.stockage.dossier_source(fiche.id).exists())
        self.assertIsNotNone(self.stockage.artefacts.prendre(
            f"projets/{fiche.id}/source.zip"))


if __name__ == "__main__":
    unittest.main()
