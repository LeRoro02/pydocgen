"""API HTTP PyDocGen (FastAPI) — Module 1 et socle des versions suivantes.

Conforme au diagramme « Séquence 1 — Importer un projet et lancer l'analyse » :

* ``POST /projets`` (Git / dossier local) et ``POST /projets/zip`` (archive)
  répondent **202 Accepted** : l'analyse tourne en tâche de fond
  (``BackgroundTasks``), le client suit son avancement par
  ``GET /analyses/{id}`` (polling) ;
* erreurs d'import : **400** (URL/zip invalides, zip dangereux…),
  **401** (authentification Git refusée), **404** (inconnu),
  **409** (analyse non terminée — réservé à l'UML en V3) ;
* le jeton Git fourni en requête n'est **jamais** renvoyé ni journalisé.

Démarrage : ``pydocgen serve --port 8000``  (documentSwagger : ``/docs``).
"""

from __future__ import annotations

import tempfile
import re
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import BackgroundTasks, FastAPI, HTTPException, UploadFile, File
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import __version__
from .analyzer import AnalyseurStatique
from .importer import ErreurImport, GestionnaireImport
from .infra import Configuration, boucle_worker_uml
from .stockage import StockageProjets

_MAP_HTTP = {
    "git_auth": 401,
    "zip_invalide": 400,
    "zip_dangereux": 400,
    "zip_trop_gros": 413,
    "git_url": 400,
    "git_reseau": 400,
    "git_branche": 400,
    "repertoire_introuvable": 404,
    "dossier_hote_invisible": 400,
}


class ProjetGit(BaseModel):
    source: str = "git"
    url: str = Field(min_length=4)
    branche: Optional[str] = None
    jeton: Optional[str] = None
    nom: Optional[str] = None


class ProjetDossier(BaseModel):
    source: str = "dossier"
    chemin: str = Field(min_length=1)
    nom: Optional[str] = None


def _maintenant() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _tache_analyse(stockage: StockageProjets, analyse: Dict[str, Any]) -> None:
    """Exécute l'analyse statique en arrière-plan et met à jour son statut."""
    analyse["statut"] = "EN_COURS"
    analyse["debut"] = _maintenant()
    stockage.mettre_a_jour_analyse(analyse)
    try:
        fiche = stockage.obtenir(analyse["projet_id"])
        dossier = stockage.dossier_source(analyse["projet_id"])
        analyseur = AnalyseurStatique()
        modele = analyseur.analyser_projet(
            dossier, nom_projet=fiche.nom if fiche else None)
        stockage.sauvegarder_modele(analyse["id"], modele.to_dict())
        stats = modele.stats()
        analyse.update(
            statut="TERMINÉE", fin=_maintenant(),
            duree_secondes=round(stats["duree_secondes"], 3),
            nb_modules=stats["modules"], nb_classes=stats["classes"],
            nb_erreurs=stats["erreurs"],
            message_erreur=None if not modele.erreurs else
            f"{stats['erreurs']} fichier(s) en erreur (voir modèle)",
        )
    except Exception as exc:                            # noqa: BLE001
        analyse.update(statut="ÉCHOUÉE", fin=_maintenant(),
                       message_erreur=str(exc)[:400])
        traceback.print_exc()
    stockage.mettre_a_jour_analyse(analyse)


def _arbre_depuis_modele(modele: dict) -> dict:
    """ reconstruit l'arborescence des modules Python à partir du modèle JSON."""
    racine: Dict[str, Any] = {"nom": "", "type": "dossier", "enfants": {}}
    for module in modele.get("modules", []):
        noeud = racine
        parties = module["chemin"].split("/")
        for i, part in enumerate(parties):
            enfants = noeud["enfants"]
            if part not in enfants:
                enfants[part] = {
                    "nom": part,
                    "type": "module" if i == len(parties) - 1 else "dossier",
                    "enfants": {},
                }
            noeud = enfants[part]
        noeud["module"] = module["nom"]
        noeud["nb_classes"] = len(module.get("classes", []))
        noeud["nb_lignes"] = module.get("nb_lignes", 0)

    def _liste(n: Dict[str, Any]) -> List[dict]:
        fils = sorted(n["enfants"].values(),
                      key=lambda x: (x["type"] != "dossier", x["nom"]))
        sortie = {k: v for k, v in n.items() if k != "enfants"}
        sortie["enfants"] = [_liste(f) for f in fils]
        return sortie

    return _liste(racine)


def creer_app(dossier_donnees=None, mode=None) -> FastAPI:
    """Fabrique l'application.

    Mode **local** (défaut) : index JSON sur disque + tâches de fond dans le
    processus — identique à la V2, zéro infrastructure.
    Mode **dist** (micro-services) : index PostgreSQL, artefacts MinIO/S3 et
    jobs poussés dans la file Redis — consommés par ``pydocgen worker``
    (répliquable). Les routes et les réponses sont strictement identiques.
    """
    cfg = Configuration(mode=mode, dossier_donnees=dossier_donnees)
    if cfg.mode == "dist":
        stockage = cfg.index_dist()
        file_jobs = cfg.file_jobs()
    else:
        stockage = StockageProjets(cfg.dossier_donnees)
        file_jobs = None
    gestionnaire = GestionnaireImport(stockage)

    # File des rendus UML : dans les deux modes (le mode local consomme sa
    # file FileLocale dans un fil interne — même code que le service dist).
    file_uml = cfg.file_jobs("uml")
    # V3.5 : les cas d'utilisation ont leur PROPRE file (et leur PROPRE
    # service en dist) — aucune interférence possible avec les diagrammes
    # de classes, ni dans l'API, ni dans les workers.
    file_cas = cfg.file_jobs("cas")
    # V4 : la documentation a sa PROPRE file (doc-svc en dist, fil embarqué ici).
    file_doc = cfg.file_jobs("doc")
    if file_jobs is None:                      # mode local : workers embarqués
        import threading
        threading.Thread(
            target=boucle_worker_uml,
            args=(stockage, file_uml, cfg.age_reclaim),
            name="uml-worker-local", daemon=True).start()
        threading.Thread(
            target=boucle_worker_uml,
            args=(stockage, file_cas, cfg.age_reclaim),
            kwargs={"type_rendu": "cas_utilisation"},
            name="cas-worker-local", daemon=True).start()
        threading.Thread(
            target=boucle_worker_uml,
            args=(stockage, file_doc, cfg.age_reclaim),
            kwargs={"type_rendu": "documentation"},
            name="doc-worker-local", daemon=True).start()

    app = FastAPI(
        title="PyDocGen API",  # (stockage exposé via app.state pour les tests)
        version=__version__,
        description="Import, analyse statique (AST, sans exécution), puis — V3+ — "
                    "diagramme UML et documentation technique.",
    )

    def _planifier(analyse, taches: BackgroundTasks) -> None:
        if file_jobs is not None:
            file_jobs.envoyer({"analyse_id": analyse["id"],
                               "projet_id": analyse["projet_id"]})
        else:
            taches.add_task(_tache_analyse, stockage, analyse)

    def _importer_et_planifier(taches: BackgroundTasks, importer, *a, **kw):
        try:
            fiche = importer(*a, **kw)
            if file_jobs is not None:
                # mode dist : la source est emballée en artefact partagé, puis
                # la zone d'import locale est purgée (le worker la reprendra).
                stockage.finaliser_import(fiche.id)
        except ErreurImport as exc:
            raise HTTPException(status_code=_MAP_HTTP.get(exc.code, 400),
                                detail={"code": exc.code,
                                        "message": str(exc)}) from exc
        analyse = stockage.creer_analyse(fiche.id)
        _planifier(analyse, taches)
        return {"projet_id": fiche.id, "analyse_id": analyse["id"],
                "statut": "EN_ATTENTE",
                "message": "Analyse planifiée — suivre GET /analyses/"
                           + analyse["id"]}

    # ------------------------------------------------------------- projets
    app.state.stockage = stockage
    app.state.gestionnaire = gestionnaire
    app.state.configuration = cfg
    app.state.file_jobs = file_jobs
    app.state.file_uml = file_uml
    app.state.file_cas = file_cas
    app.state.file_doc = file_doc

    @app.post("/projets", status_code=202)
    def creer_projet(corps: dict, taches: BackgroundTasks):
        source = str(corps.get("source", "git")).lower()
        if source == "git":
            corps_git = ProjetGit(**{**corps, "source": "git"})
            return _importer_et_planifier(
                taches, gestionnaire.importer_git, corps_git.url,
                branche=corps_git.branche, jeton=corps_git.jeton)
        if source == "dossier":
            corps_d = ProjetDossier(**{**corps, "source": "dossier"})
            return _importer_et_planifier(
                taches, gestionnaire.importer_dossier,
                corps_d.chemin, nom=corps_d.nom)
        raise HTTPException(400, detail={
            "code": "source_inconnue",
            "message": "source doit valoir 'git' ou 'dossier' (zip : POST /projets/zip)"})

    @app.post("/projets/zip", status_code=202)
    def creer_projet_zip(taches: BackgroundTasks, dossier: UploadFile = File(...),
                         nom: Optional[str] = None):
        nom_fichier = Path(dossier.filename or "projet.zip").stem or "projet"
        suffixe = Path(dossier.filename or "projet.zip").suffix or ".zip"
        with tempfile.NamedTemporaryFile(suffix=suffixe, delete=False) as tmp:
            tmp.write(dossier.file.read())
            tmp_chemin = Path(tmp.name)
        try:
            return _importer_et_planifier(
                taches, gestionnaire.importer_zip, tmp_chemin,
                nom=nom or nom_fichier)
        finally:
            tmp_chemin.unlink(missing_ok=True)

    @app.get("/projets")
    def lister_projets():
        return [f.to_dict() for f in stockage.lister()]

    @app.get("/projets/{projet_id}")
    def obtenir_projet(projet_id: str):
        fiche = stockage.obtenir(projet_id)
        if fiche is None:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": f"Projet {projet_id} inconnu."})
        return {**fiche.to_dict(),
                "analyse": stockage.derniere_analyse(projet_id)}

    @app.delete("/projets/{projet_id}", status_code=204)
    def supprimer_projet(projet_id: str):
        if not stockage.supprimer(projet_id):
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": f"Projet {projet_id} inconnu."})

    @app.post("/projets/{projet_id}/analyses", status_code=202)
    def relancer_analyse(projet_id: str, taches: BackgroundTasks):
        if stockage.obtenir(projet_id) is None:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": f"Projet {projet_id} inconnu."})
        analyse = stockage.creer_analyse(projet_id)
        _planifier(analyse, taches)
        return {"analyse_id": analyse["id"], "statut": "EN_ATTENTE"}

    # ---------------------------------------------------------------- UML
    @app.post("/projets/{projet_id}/uml", status_code=202)
    def generer_uml(projet_id: str, corps: Optional[dict] = None):
        corps = corps or {}
        fiche = stockage.obtenir(projet_id)
        if fiche is None:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": f"Projet {projet_id} inconnu."})
        analyse_id = corps.get("analyse_id")
        analyse = (stockage.obtenir_analyse(analyse_id) if analyse_id
                   else stockage.derniere_analyse(projet_id))
        if analyse is None or analyse["projet_id"] != projet_id:
            raise HTTPException(404, detail={"code": "analyse_inconnue",
                                             "message": "Aucune analyse pour ce projet."})
        if analyse["statut"] != "TERMINÉE":
            raise HTTPException(409, detail={
                "code": "analyse_non_terminee", "statut": analyse["statut"],
                "message": "L'analyse doit être TERMINÉE avant génération UML."})
        detail = str(corps.get("detail") or "complet")
        if detail not in {"complet", "synthetique"}:
            raise HTTPException(400, detail={"code": "detail_inconnu",
                                             "message": "detail: complet|synthetique"})
        try:
            rendu = stockage.creer_rendu(
                projet_id, analyse_id, paquet=corps.get("paquet"),
                detail=detail)
        except KeyError as exc:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": str(exc)}) from exc
        file_uml.envoyer({"type": "rendre_uml", "rendu_id": rendu["id"]})
        return {"projet_id": projet_id, "rendu_id": rendu["id"],
                "analyse_id": rendu["analyse_id"], "statut": "EN_ATTENTE",
                "message": "Rendu planifié — suivre GET /rendus/"
                           + rendu["id"]}

    @app.get("/rendus/{rendu_id}")
    def obtenir_rendu(rendu_id: str):
        rendu = stockage.obtenir_rendu(rendu_id)
        if rendu is None:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": f"Rendu {rendu_id} inconnu."})
        return rendu

    @app.get("/projets/{projet_id}/uml")
    def dernier_rendu(projet_id: str):
        if stockage.obtenir(projet_id) is None:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": f"Projet {projet_id} inconnu."})
        rendu = stockage.dernier_rendu(projet_id, type_rendu="classes")
        if rendu is None:
            raise HTTPException(404, detail={"code": "aucun_rendu",
                                             "message": "Aucun rendu UML pour ce projet — "
                                                        "POST /projets/"
                                                        + projet_id + "/uml."})
        return rendu

    @app.get("/projets/{projet_id}/uml/{rendu_id}/contenu")
    def contenu_rendu(projet_id: str, rendu_id: str, format: str = "puml"):
        rendu = stockage.obtenir_rendu(rendu_id)
        if rendu is None or rendu["projet_id"] != projet_id \
                or rendu.get("type") not in (None, "", "classes"):
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": "Rendu inconnu pour ce projet."})
        if rendu["statut"] != "TERMINÉE":
            raise HTTPException(409, detail={"code": "rendu_non_termine",
                                             "statut": rendu["statut"],
                                             "message": "Le rendu n'est pas TERMINÉ."})
        if format not in {"puml", "svg"}:
            raise HTTPException(400, detail={"code": "format_inconnu",
                                             "message": "format: puml|svg"})
        donnees = stockage.charger_rendu(rendu_id, format)
        if donnees is None:
            raise HTTPException(409, detail={
                "code": "svg_indisponible",
                "moteur": rendu.get("moteur"),
                "message": "SVG absent : le moteur PlantUML (Java) était "
                           "indisponible — le .puml reste disponible."})
        return Response(content=donnees,
                        media_type="image/svg+xml" if format == "svg"
                        else "text/plain; charset=utf-8")

    # ------------------------------------------- cas d'utilisation (V3.5)
    # Pipeline PROPRE : file jobs:cas, service cas-svc, rendus type
    # « cas_utilisation ». Rien de partagé avec /uml sauf le moteur rendu.
    @app.post("/projets/{projet_id}/cas", status_code=202)
    def generer_cas(projet_id: str, corps: Optional[dict] = None):
        corps = corps or {}
        fiche = stockage.obtenir(projet_id)
        if fiche is None:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": f"Projet {projet_id} inconnu."})
        analyse_id = corps.get("analyse_id")
        analyse = (stockage.obtenir_analyse(analyse_id) if analyse_id
                   else stockage.derniere_analyse(projet_id))
        if analyse is None or analyse["projet_id"] != projet_id:
            raise HTTPException(404, detail={"code": "analyse_inconnue",
                                             "message": "Aucune analyse pour ce projet."})
        if analyse["statut"] != "TERMINÉE":
            raise HTTPException(409, detail={
                "code": "analyse_non_terminee", "statut": analyse["statut"],
                "message": "L'analyse doit être TERMINÉE avant génération des"
                           " cas d'utilisation."})
        try:
            rendu = stockage.creer_rendu(
                projet_id, analyse_id, paquet=corps.get("paquet"),
                type_rendu="cas_utilisation")
        except KeyError as exc:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": str(exc)}) from exc
        file_cas.envoyer({"type": "rendre_cas", "rendu_id": rendu["id"]})
        return {"projet_id": projet_id, "rendu_id": rendu["id"],
                "analyse_id": rendu["analyse_id"], "statut": "EN_ATTENTE",
                "type": "cas_utilisation",
                "message": "Rendu planifié — suivre GET /rendus/" + rendu["id"]}

    @app.get("/projets/{projet_id}/cas")
    def dernier_cas(projet_id: str):
        if stockage.obtenir(projet_id) is None:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": f"Projet {projet_id} inconnu."})
        rendu = stockage.dernier_rendu(projet_id,
                                       type_rendu="cas_utilisation")
        if rendu is None:
            raise HTTPException(404, detail={"code": "aucun_rendu",
                                             "message": "Aucun diagramme de cas"
                                                        " d'utilisation — POST"
                                                        " /projets/" + projet_id
                                                        + "/cas."})
        return rendu

    @app.get("/projets/{projet_id}/cas/{rendu_id}/contenu")
    def contenu_cas(projet_id: str, rendu_id: str, format: str = "puml"):
        rendu = stockage.obtenir_rendu(rendu_id)
        if rendu is None or rendu["projet_id"] != projet_id \
                or rendu.get("type") != "cas_utilisation":
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": "Rendu « cas"
                                                        " d\'utilisation »"
                                                        " inconnu pour ce projet."})
        if rendu["statut"] != "TERMINÉE":
            raise HTTPException(409, detail={"code": "rendu_non_termine",
                                             "statut": rendu["statut"],
                                             "message": "Le rendu n'est pas TERMINÉ."})
        if format not in {"puml", "svg"}:
            raise HTTPException(400, detail={"code": "format_inconnu",
                                             "message": "format: puml|svg"})
        donnees = stockage.charger_rendu(rendu_id, format)
        if donnees is None:
            raise HTTPException(409, detail={
                "code": "svg_indisponible",
                "moteur": rendu.get("moteur"),
                "message": "SVG absent : le moteur PlantUML (Java) était "
                           "indisponible — le .puml reste disponible."})
        return Response(content=donnees,
                        media_type="image/svg+xml" if format == "svg"
                        else "text/plain; charset=utf-8")

    # ------------------------------------------------- documentation (V4)
    @app.post("/projets/{projet_id}/doc", status_code=202)
    def generer_doc(projet_id: str, corps: Optional[dict] = None):
        corps = corps or {}
        fiche = stockage.obtenir(projet_id)
        if fiche is None:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": f"Projet {projet_id} inconnu."})
        analyse_id = corps.get("analyse_id")
        analyse = (stockage.obtenir_analyse(analyse_id) if analyse_id
                   else stockage.derniere_analyse(projet_id))
        if analyse is None or analyse["projet_id"] != projet_id:
            raise HTTPException(404, detail={"code": "analyse_inconnue",
                                             "message": "Aucune analyse pour ce projet."})
        if analyse["statut"] != "TERMINÉE":
            raise HTTPException(409, detail={
                "code": "analyse_non_terminee", "statut": analyse["statut"],
                "message": "L'analyse doit être TERMINÉE avant génération du document."})
        try:
            rendu = stockage.creer_rendu(projet_id, analyse_id,
                                         type_rendu="documentation")
        except KeyError as exc:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": str(exc)}) from exc
        file_doc.envoyer({"type": "rendre_doc", "rendu_id": rendu["id"]})
        return {"projet_id": projet_id, "rendu_id": rendu["id"],
                "analyse_id": rendu["analyse_id"], "statut": "EN_ATTENTE",
                "type": "documentation",
                "message": "Document planifié — suivre GET /rendus/" + rendu["id"]}

    @app.get("/projets/{projet_id}/doc")
    def dernier_doc(projet_id: str):
        if stockage.obtenir(projet_id) is None:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": f"Projet {projet_id} inconnu."})
        rendu = stockage.dernier_rendu(projet_id, type_rendu="documentation")
        if rendu is None:
            raise HTTPException(404, detail={"code": "aucun_rendu",
                                             "message": "Aucun document généré — POST"
                                                        " /projets/" + projet_id + "/doc."})
        return rendu

    @app.get("/projets/{projet_id}/doc/{rendu_id}/contenu")
    def contenu_doc(projet_id: str, rendu_id: str, format: str = "html"):
        rendu = stockage.obtenir_rendu(rendu_id)
        if rendu is None or rendu["projet_id"] != projet_id \
                or rendu.get("type") != "documentation":
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": "Rendu « documentation »"
                                                        " inconnu pour ce projet."})
        if rendu["statut"] != "TERMINÉE":
            raise HTTPException(409, detail={"code": "rendu_non_termine",
                                             "statut": rendu["statut"],
                                             "message": "Le rendu n'est pas TERMINÉ."})
        if format not in {"html", "pdf"}:
            raise HTTPException(400, detail={"code": "format_inconnu",
                                             "message": "format: html|pdf"})
        donnees = stockage.charger_rendu(rendu_id, format)
        if donnees is None:
            raise HTTPException(409, detail={
                "code": "pdf_indisponible",
                "moteur": rendu.get("moteur"),
                "message": "PDF absent : l'engine d'impression (WeasyPrint/Pango)"
                           " n'est pas installé sur ce serveur — le HTML reste"
                           " disponible et s'imprime depuis le navigateur."})
        return Response(content=donnees,
                        media_type="application/pdf" if format == "pdf"
                        else "text/html; charset=utf-8")

    # ------------------------------------------------- export livrable (V4)
    @app.get("/projets/{projet_id}/export")
    def export_livrable(projet_id: str):
        """ZIP « dossier de livraison » : document + diagrammes + modèle + manifeste."""
        import io
        import json as _json
        import zipfile
        fiche = stockage.obtenir(projet_id)
        if fiche is None:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": f"Projet {projet_id} inconnu."})
        doc = stockage.dernier_rendu(projet_id, type_rendu="documentation")
        if doc is None or doc["statut"] != "TERMINÉE":
            raise HTTPException(409, detail={
                "code": "document_indisponible",
                "message": "Générez d'abord le document (POST /projets/"
                           + projet_id + "/doc), puis relancez l'export."})
        analyse = stockage.derniere_analyse(projet_id)
        modele = stockage.charger_modele(analyse["id"]) if analyse else None

        tampon = io.BytesIO()
        with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as zf:
            manifeste = {
                "outil": f"PyDocGen {__version__}",
                "genere_le": _maintenant(),
                "projet": {"id": projet_id, "nom": fiche.nom,
                           "source": fiche.source},
                "analyse": {"id": analyse["id"], "statut": analyse["statut"],
                            "duree_secondes": analyse.get("duree_secondes"),
                            "modules": analyse.get("nb_modules"),
                            "classes": analyse.get("nb_classes"),
                            "erreurs": analyse.get("nb_erreurs")}
                if analyse else None,
                "rendus": {},
            }
            for type_r, nom_fichier in (("documentation", "document"),
                                        ("classes", "diagramme-classes"),
                                        ("cas_utilisation", "cas-utilisation")):
                r = stockage.dernier_rendu(projet_id, type_rendu=type_r)
                if r is None or r["statut"] != "TERMINÉE":
                    continue
                manifeste["rendus"][type_r] = {
                    "id": r["id"], "moteur": r.get("moteur")}
                brut = stockage.charger_rendu(r["id"], "html")
                if brut:
                    zf.writestr(f"{nom_fichier}.html", brut)
                brut = stockage.charger_rendu(r["id"], "pdf")
                if brut:
                    zf.writestr(f"{nom_fichier}.pdf", brut)
                brut = stockage.charger_rendu(r["id"], "svg")
                if brut:
                    zf.writestr(f"{nom_fichier}.svg", brut)
                brut = stockage.charger_rendu(r["id"], "puml")
                if brut:
                    zf.writestr(f"{nom_fichier}.puml", brut)
            if modele is not None:
                zf.writestr("modele.json",
                            _json.dumps(modele, ensure_ascii=False, indent=1))
            zf.writestr("manifeste.json",
                        _json.dumps(manifeste, ensure_ascii=False, indent=2))
        nom_zip = re.sub(r"[^A-Za-z0-9._-]+", "_", fiche.nom) + "-livrable.zip"
        return Response(content=tampon.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition":
                                 f'attachment; filename="{nom_zip}"'})

    # ------------------------------------------------------------ analyses
    @app.get("/analyses/{analyse_id}")
    def obtenir_analyse(analyse_id: str):
        analyse = stockage.obtenir_analyse(analyse_id)
        if analyse is None:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": f"Analyse {analyse_id} inconnue."})
        return analyse

    # -------------------------------------------------------- arborescence
    @app.get("/projets/{projet_id}/arborescence")
    def arborescence(projet_id: str):
        fiche = stockage.obtenir(projet_id)
        if fiche is None:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": f"Projet {projet_id} inconnu."})
        analyse = stockage.derniere_analyse(projet_id)
        if analyse is None or analyse["statut"] != "TERMINÉE":
            statut = analyse["statut"] if analyse else "AUCUNE"
            raise HTTPException(409, detail={
                "code": "analyse_non_terminee", "statut": statut,
                "message": "L'analyse doit être TERMINÉE avant de consulter "
                           "l'arborescence."})
        modele = stockage.charger_modele(analyse["id"]) or {}
        return {"projet_id": projet_id, "projet": fiche.nom,
                "analyse_id": analyse["id"],
                "stats": {k: analyse.get(k) for k in
                          ("nb_modules", "nb_classes", "nb_erreurs",
                           "duree_secondes")},
                "arbre": _arbre_depuis_modele(modele),
                "erreurs": modele.get("erreurs", [])}

    # ------------------------------------------------------------ mesures (V4)
    @app.get("/projets/{projet_id}/mesures")
    def mesures(projet_id: str):
        """Santé du projet : documentation, complexité, taille, couplage."""
        fiche = stockage.obtenir(projet_id)
        if fiche is None:
            raise HTTPException(404, detail={"code": "inconnu",
                                             "message": f"Projet {projet_id} inconnu."})
        analyse = stockage.derniere_analyse(projet_id)
        if analyse is None or analyse["statut"] != "TERMINÉE":
            statut = analyse["statut"] if analyse else "AUCUNE"
            raise HTTPException(409, detail={
                "code": "analyse_non_terminee", "statut": statut,
                "message": "L'analyse doit être TERMINÉE avant de consulter "
                           "les mesures."})
        modele = stockage.charger_modele(analyse["id"]) or {}
        if "sante" not in modele:
            raise HTTPException(409, detail={
                "code": "mesures_indisponibles",
                "message": "Cette analyse date d'avant la V4 : relancez-la "
                           "pour obtenir les mesures."})
        return {"projet_id": projet_id, "projet": fiche.nom,
                "analyse_id": analyse["id"], "mesures": modele["sante"]}

    # ------------------------------------------------------------- divers
    @app.get("/sante")
    def sante():
        etat = {"statut": "OK", "version": __version__, "mode": cfg.mode,
                "nb_projets": len(stockage.lister())}
        if cfg.mode == "dist":
            with stockage.conn.cursor() as c:
                c.execute("SELECT 1")
            etat["index"] = "postgres:OK"
            etat["file"] = f"redis:OK ({file_jobs.taille()} en attente)"
            etat["file_uml"] = f"redis:OK ({file_uml.taille()} en attente)"
            etat["file_cas"] = f"redis:OK ({file_cas.taille()} en attente)"
            etat["file_doc"] = f"redis:OK ({file_doc.taille()} en attente)"
            etat["artefacts"] = f"{stockage.artefacts.decrire}:OK"
        else:
            etat["file_uml"] = f"locale ({file_uml.taille()} en attente)"
            etat["file_cas"] = f"locale ({file_cas.taille()} en attente)"
            etat["file_doc"] = f"locale ({file_doc.taille()} en attente)"
        return etat

    return app
