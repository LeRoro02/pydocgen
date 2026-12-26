"""Tests V2 — Module 1 : import (dossier, zip sécurisé, Git) et stockage."""

import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from pydocgen.importer import (GestionnaireImport, ErreurImport,
                               _sans_secrets, _nom_depuis_url)
from pydocgen.stockage import StockageProjets
from tests.v2_aides import (ecrire_projet_simple, ecrire_projet_src,
                            zip_en_memoire, depot_git_local)


class BaseAvecStockage(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.base = Path(self._tmp.name)
        self.stockage = StockageProjets(self.base / "donnees")
        self.g = GestionnaireImport(self.stockage)
        self.addCleanup(self._tmp.cleanup)


class TestStockage(BaseAvecStockage):
    def test_cycle_complet_fiche(self):
        fiche = self.stockage.creer_projet("demo", source="dossier")
        self.assertEqual(len(self.stockage.lister()), 1)
        relue = self.stockage.obtenir(fiche.id)
        self.assertEqual(relue.nom, "demo")
        self.stockage.supprimer(fiche.id)
        self.assertIsNone(self.stockage.obtenir(fiche.id))
        self.assertEqual(self.stockage.lister(), [])

    def test_analyses_et_modele(self):
        fiche = self.stockage.creer_projet("p", source="zip")
        a = self.stockage.creer_analyse(fiche.id)
        self.assertEqual(a["statut"], "EN_ATTENTE")
        a["statut"] = "TERMINÉE"
        self.stockage.mettre_a_jour_analyse(a)
        self.assertEqual(self.stockage.obtenir_analyse(a["id"])["statut"],
                         "TERMINÉE")
        self.stockage.sauvegarder_modele(a["id"], {"modules": []})
        self.assertEqual(self.stockage.charger_modele(a["id"]),
                         {"modules": []})
        self.assertEqual(self.stockage.derniere_analyse(fiche.id)["id"],
                         a["id"])

    def test_index_resiste_a_un_json_corrompu(self):
        f = self.stockage.dossier / "index.json"
        f.write_text("{pas du json", encoding="utf-8")
        self.assertEqual(self.stockage.lister(), [])


class TestImportDossier(BaseAvecStockage):
    def test_importe_et_exclut(self):
        src = ecrire_projet_simple(self.base / "src")
        (src / "venv").mkdir()
        (src / "venv" / "lib.py").write_text("x = 1\n", encoding="utf-8")
        (src / ".cache").mkdir()
        (src / ".cache" / "h.py").write_text("x = 1\n", encoding="utf-8")
        fiche = self.g.importer_dossier(src)
        source = self.stockage.dossier_source(fiche.id)
        self.assertTrue((source / "app.py").is_file())
        self.assertFalse((source / "venv").exists())
        self.assertFalse((source / ".cache").exists())

    def test_dossier_inexistant(self):
        with self.assertRaises(ErreurImport) as ctx:
            self.g.importer_dossier(self.base / "inexistant")
        self.assertEqual(ctx.exception.code, "repertoire_introuvable")


class TestImportZip(BaseAvecStockage):
    def test_zip_simple(self):
        z = self.base / "p.zip"
        z.write_bytes(zip_en_memoire(
            {"app.py": "class A:\n    pass\n", "utils.py": "X = 1\n"}))
        fiche = self.g.importer_zip(z)
        source = self.stockage.dossier_source(fiche.id)
        self.assertTrue((source / "app.py").is_file())

    def test_zip_a_racine_unique_remise_a_niveau(self):
        z = self.base / "p.zip"
        z.write_bytes(zip_en_memoire(
            {"app.py": "X = 1\n"}, racine_arc="MonProjet-main"))
        fiche = self.g.importer_zip(z)
        source = self.stockage.dossier_source(fiche.id)
        self.assertTrue((source / "app.py").is_file())
        self.assertFalse((source / "MonProjet-main").exists())

    def test_zip_invalide(self):
        z = self.base / "p.zip"
        z.write_bytes(b"pas une archive")
        with self.assertRaises(ErreurImport) as ctx:
            self.g.importer_zip(z)
        self.assertEqual(ctx.exception.code, "zip_invalide")

    def test_zipslip_refuse(self):
        """L'attaque zip-slip est bloquée AVANT écriture, rien ne fuit."""
        z = self.base / "slip.zip"
        z.write_bytes(zip_en_memoire({
            "app.py": "X = 1\n",
            "../../../../pwned.py": "print('compromis')\n",
        }))
        with self.assertRaises(ErreurImport) as ctx:
            self.g.importer_zip(z)
        self.assertEqual(ctx.exception.code, "zip_dangereux")
        self.assertFalse(list(self.base.rglob("pwned.py")))
        self.assertEqual(self.stockage.lister(), [])   # projet retiré

    def test_zip_bomb_ratio_refuse(self):
        z = self.base / "bomb.zip"
        z.write_bytes(zip_en_memoire({"x.py": "\0" * 400_000}))
        with self.assertRaises(ErreurImport) as ctx:
            self.g.importer_zip(z)
        self.assertEqual(ctx.exception.code, "zip_trop_gros")

    def test_taille_totale_refusee(self):
        g = GestionnaireImport(self.stockage, taille_decompressee_max=100)
        z = self.base / "gros.zip"
        z.write_bytes(zip_en_memoire({"a.py": "X" * 500}))
        with self.assertRaises(ErreurImport) as ctx:
            g.importer_zip(z)
        self.assertEqual(ctx.exception.code, "zip_trop_gros")

    def test_trop_entrees_refuse(self):
        g = GestionnaireImport(self.stockage, entrees_max=2)
        z = self.base / "multi.zip"
        z.write_bytes(zip_en_memoire(
            {f"f{i}.py": "x = 1\n" for i in range(5)}))
        with self.assertRaises(ErreurImport) as ctx:
            g.importer_zip(z)
        self.assertEqual(ctx.exception.code, "zip_trop_gros")


class TestImportGit(BaseAvecStockage):
    def test_clone_local(self):
        depot = depot_git_local(self.base / "depot")
        fiche = self.g.importer_git(str(depot))
        source = self.stockage.dossier_source(fiche.id)
        self.assertTrue((source / "app.py").is_file())
        self.assertFalse((source / ".git").exists())   # allégé
        self.assertEqual(fiche.source, "git")

    def test_clone_branche(self):
        depot = depot_git_local(self.base / "depot2", branche="dev2")
        fiche = self.g.importer_git(str(depot), branche="dev2")
        source = self.stockage.dossier_source(fiche.id)
        self.assertTrue((source / "extra.py").is_file())
        self.assertEqual(fiche.branche, "dev2")

    def test_url_inexistante(self):
        with self.assertRaises(ErreurImport) as ctx:
            self.g.importer_git(str(self.base / "pas_un_depot"))
        self.assertIn(ctx.exception.code, ("git_url", "git_reseau"))
        self.assertEqual(self.stockage.lister(), [])   # fiche retirée

    def test_jeton_jamais_persiste_et_jamais_restitu(self):
        """Échec d'authentification simulé : message assaini, rien en base."""
        from git.exc import GitCommandError
        secret = "ghp_JETON_SECRET_DE_TEST"
        erreur = GitCommandError(
            "clone", 128,
            stderr=f"fatal: Authentication failed for "
                   f"'https://oauth2:{secret}@github.com/acme/prive.git/'")
        urls_vues = []
        envs_vus = []

        def le_clone(url, *a, **kw):
            urls_vues.append(url)
            envs_vus.append(kw.get("env", {}))
            raise erreur

        with mock.patch("git.Repo.clone_from", side_effect=le_clone):
            with self.assertRaises(ErreurImport) as ctx:
                self.g.importer_git("https://github.com/acme/prive.git",
                                    jeton=secret)
        self.assertEqual(ctx.exception.code, "git_auth")
        self.assertNotIn(secret, str(ctx.exception))
        self.assertNotIn("oauth2:", str(ctx.exception))
        self.assertIn("Authentication failed", str(ctx.exception))
        # en mémoire oui (via l'en-tête Basic, jamais l'URL), sur disque JAMAIS :
        import base64 as _b64
        entete = "Authorization: Basic " + _b64.b64encode(
            f"oauth2:{secret}".encode()).decode()
        self.assertTrue(any(secret not in u for u in urls_vues))   # URL propre
        self.assertTrue(any(env.get("GIT_CONFIG_VALUE_3") == entete
                            for env in envs_vus))                   # jeton en en-tête
        self.assertEqual(self.stockage.lister(), [])
        for f in self.base.rglob("*.json"):
            self.assertNotIn(secret, f.read_text(encoding="utf-8"))

    def test_jetons_dans_url_fournie_nettoyes(self):
        url = "https://oauth2:abc123@github.com/acme/prive.git"
        self.assertEqual(_sans_secrets(url, "abc123"),
                         "https://github.com/acme/prive.git")
        self.assertEqual(_nom_depuis_url(url), "prive")

    def test_classifications(self):
        from pydocgen.importer import _classer_erreur_git as c
        self.assertEqual(c("fatal: Authentication failed"), "git_auth")
        self.assertEqual(c("Repository not found."), "git_url")
        self.assertEqual(c("Could not resolve host github.com"), "git_reseau")
        # messages git récents (interactivité désactivée) :
        self.assertEqual(c("fatal: Cannot prompt because user interactivity "
                           "has been disabled."), "git_auth")
        self.assertEqual(c("fatal: unable to get password from user"), "git_auth")
        self.assertIsNone(c("bien autre chose"))

    def test_jeton_refuse_http(self):
        """Un jeton sur une URL http:// (non chiffrée) est refusé, jamais envoyé."""
        with self.assertRaises(ErreurImport) as ctx:
            self.g.importer_git("http://git.internal/projet.git",
                                jeton="SECRET")
        self.assertEqual(ctx.exception.code, "git_url")
        self.assertNotIn("SECRET", str(ctx.exception))

    def test_jeton_jamais_dans_url_et_via_en_tete(self):
        """Le jeton passe par l'en-tête éphémère, jamais par l'URL (qui serait
        recopiée par git dans .git/config sur disque)."""
        from git.exc import GitCommandError
        vus = []

        def le_clone(url, *a, **kw):
            vus.append((url, kw.get("env", {})))
            raise GitCommandError("clone", 128,
                                  stderr="fatal: Authentication failed")

        from unittest import mock as _m
        with _m.patch("git.Repo.clone_from", side_effect=le_clone):
            with self.assertRaises(ErreurImport):
                self.g.importer_git("https://oauth2:abc@github.com/acme/prive.git",
                                    jeton="abc")
        url, env = vus[0]
        self.assertNotIn("abc", url)                      # URL propre
        import base64
        self.assertEqual(
            env["GIT_CONFIG_VALUE_3"],
            "Authorization: Basic "
            + base64.b64encode(b"oauth2:abc").decode())  # en-tête mémoire
        self.assertNotIn("abc", str(env.get("GIT_CONFIG_KEY_3", "")))


class TestSrcLayout(BaseAvecStockage):
    """Correction de la lacune V1 : layout src/ sans préfixe « src. »."""

    def test_modules_sans_prefixe_src(self):
        from pydocgen.analyzer import AnalyseurStatique
        racine = ecrire_projet_src(self.base / "projet_src")
        modele = AnalyseurStatique().analyser_projet(racine)
        noms = sorted(m.nom for m in modele.modules)
        self.assertIn("monpaquet", noms)          # __init__.py du paquet
        self.assertIn("monpaquet.core", noms)
        self.assertIn("tests.test_core", noms)    # hors base : relatif racine
        self.assertTrue(all(not n.startswith("src.") for n in noms), noms)
        # chemin affiché = chemin réel du dépôt :
        core = next(m for m in modele.modules if m.nom == "monpaquet.core")
        self.assertEqual(core.chemin, "src/monpaquet/core.py")

    def test_base_explicite(self):
        from pydocgen.analyzer import AnalyseurStatique
        racine = ecrire_projet_src(self.base / "projet_src2")
        modele = AnalyseurStatique().analyser_projet(
            racine, base=racine / "src" / "monpaquet")
        noms = sorted(m.nom for m in modele.modules)
        self.assertIn("core", noms)

    def test_base_hors_racine_refusee(self):
        from pydocgen.analyzer import AnalyseurStatique
        racine = ecrire_projet_simple(self.base / "plat")
        with self.assertRaises(ValueError):
            AnalyseurStatique().analyser_projet(racine, base=self.base)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
