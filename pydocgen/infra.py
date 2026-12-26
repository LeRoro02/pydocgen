# -*- coding: utf-8 -*-
"""Socle micro-services de PyDocGen (V2.5) — la « double prise ».

Le projet reste un seul binaire mais est désormais *câblé comme une
architecture en services* : chaque res partagée est une **interface** avec
DEUX implémentations interchangeables, choisies par configuration :

  res-partagée   interface         locale (zéro infra)      distribuée (Docker)
  ─────────────  ───────────────  ───────────────────────  ─────────────────────────
  artefacts      Artefacts         ArtefactsDisque           ArtefactsMinio (S3)
  index projet   (duck-typing)     StockageProjets (JSON)    IndexDist (PostgreSQL)
  file de jobs   File              FileLocale (threads)      FileRedis (List BRPOP)

Mode distribué (``PYDOCGEN_MODE=dist``) :

* la GATEWAY (``pydocgen serve``) : importe (dossier/zip/Git — zip-slip et
  jeton-fantôme inchangés), emballe la source en archive d'artefacts, écrit
  l'index en base et **pousse un job JSON dans la file Redis** ;
* le WORKER (``pydocgen worker``) : n'importe quelle réplique (``--scale``)
  prend un job (BRPOP), décompresse l'archive dans SA zone temporaire,
  exécute l'analyse AST (inchangée, jamais d'exécution de code), dépose le
  modèle JSON en artefacts et met l'index à jour ;
* le client suit toujours ``GET /analyses/{id}`` — le contrat 202 + polling
  de la V2 est inchangé : un service de plus est invisible pour lui.

Sécurité : le jeton Git ne quitte JAMAIS la mémoire de la gateway (le job en
file ne contient que des identifiants ; l'archive de source est produite
après suppression de ``.git``). Les archives sont (re)extraites avec la même
protection anti zip-slip que les imports.

Robustesse : un job porté disparu (worker tué en plein travail) est remis en
file après ``PYDOCGEN_RECLAIM_SEC`` secondes (défaut 90) ; l'exécution est
idempotente (un job dont l'analyse n'est plus EN_ATTENTE est ignoré).
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import traceback
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

CLE_FILE_JOBS = "pydocgen:jobs"
CLE_FILE_JOBS_UML = "pydocgen:jobs:uml"
# File PROPRE aux cas d'utilisation (V3.5) : third pipeline, indépendant.
CLE_FILE_JOBS_CAS = "pydocgen:jobs:cas"
# V4 : documentation — 4e file, 4e type de rendu, pipeline étanche comme les autres.
CLE_FILE_JOBS_DOC = "pydocgen:jobs:doc"
_FILES_LOCAUX: Dict[str, "FileLocale"] = {}   # file locale partagée par nom
CLE_SOURCE = "projets/{projet_id}/source.zip"
CLE_MODELE = "projets/{projet_id}/modele-{analyse_id}.json"
TAILLE_SOURCE_MAX = 200 * 1024 * 1024          # plafond d'emballage de source


def _maintenant() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _heure(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


# =============================================================== archives
def archiver_repertoire(dossier, fichier_sortie,
                        taille_max: int = TAILLE_SOURCE_MAX) -> int:
    """Emballe ``dossier`` en .zip et renvoie la taille ; refuse au-delà."""
    dossier = Path(dossier)
    ecrit = 0
    with zipfile.ZipFile(fichier_sortie, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(dossier.rglob("*")):
            if f.is_file():
                ecrit += f.stat().st_size
                if ecrit > taille_max:
                    raise ValueError(
                        f"Source trop volumineuse ({ecrit} octets, "
                        f"max {taille_max}).")
                z.write(f, f.relative_to(dossier).as_posix())
    return ecrit


def extraire_archive_protegee(archive, destination) -> None:
    """Extraction .zip avec protection zip-slip (défense en profondeur).

    L'archive est déjà lgégitime (emballée par nous) mais on rejoue la
    vérification de chemin : une artéfact corrompu ou remplacé sur le dépôt
    ne doit jamais pouvoir écrire hors de la zone temporaire.
    """
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            cible = (destination / info.filename).resolve()
            if destination not in cible.parents and cible != destination:
                raise ValueError(
                    f"Entrée d'archive suspecte (zip-slip) : {info.filename!r}")
            if info.is_dir():
                continue
            cible.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as source, open(cible, "wb") as sortie:
                shutil.copyfileobj(source, sortie)


# ============================================================ artefacts
class ArtefactsDisque:
    """Implémentation locale du dépôt d'objets : un simple dossier."""

    def __init__(self, racine):
        self.racine = Path(racine).resolve()
        self.racine.mkdir(parents=True, exist_ok=True)

    def mettre(self, cle: str, donnees: bytes) -> None:
        f = self.racine / cle
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(donnees)

    def prendre(self, cle: str) -> Optional[bytes]:
        f = self.racine / cle
        return f.read_bytes() if f.exists() else None

    def supprimer_prefixe(self, prefixe: str) -> None:
        cible = self.racine / prefixe
        if cible.is_file():
            cible.unlink(missing_ok=True)
        elif cible.is_dir():
            from .stockage import retirer_arbre
            retirer_arbre(cible)

    decrire = "disque"


class ArtefactsMinio:
    """Implémentation S3 (MinIO) — import de la lib uniquement si utilisé."""

    def __init__(self, endpoint: str, access: str, secret: str,
                 bucket: str, secure: bool = False):
        from io import BytesIO
        from minio import Minio
        self._BytesIO = BytesIO
        self.bucket = bucket
        self.client = Minio(endpoint, access_key=access, secret_key=secret,
                            secure=secure)
        if not self.client.bucket_exists(bucket):
            self.client.make_bucket(bucket)

    def mettre(self, cle: str, donnees: bytes) -> None:
        self.client.put_object(self.bucket, cle, self._BytesIO(donnees),
                               length=len(donnees),
                               content_type="application/octet-stream")

    def prendre(self, cle: str) -> Optional[bytes]:
        from minio.error import S3Error
        try:
            reponse = self.client.get_object(self.bucket, cle)
            try:
                return reponse.read()
            finally:
                reponse.close()
                reponse.release_conn()
        except S3Error:
            return None

    def supprimer_prefixe(self, prefixe: str) -> None:
        for obj in self.client.list_objects(self.bucket, prefix=prefixe):
            self.client.remove_object(self.bucket, obj.object_name)

    decrire = "minio"


# ==================================================== file de messages
class FileLocale:
    """File dans le processus (thread simple) — pour tests et mono-poste."""

    def __init__(self) -> None:
        import queue
        self._q: "queue.Queue" = queue.Queue()

    def envoyer(self, job: Dict[str, Any]) -> None:
        self._q.put(dict(job))

    def prendre(self, attente: float = 1.0) -> Optional[Dict[str, Any]]:
        import queue
        try:
            return self._q.get(timeout=attente)
        except queue.Empty:
            return None

    def taille(self) -> int:
        return self._q.qsize()


class FileRedis:
    """File Redis (LIST + BRPOP). Import de la lib uniquement si utilisé."""

    def __init__(self, url: str = "redis://localhost:6379/0",
                 cle: str = CLE_FILE_JOBS):
        import redis
        self.cle = cle
        self.redis = redis.Redis.from_url(url, decode_responses=True)
        self.redis.ping()                             # échec franc si absent

    def envoyer(self, job: Dict[str, Any]) -> None:
        self.redis.lpush(self.cle, json.dumps(job))

    def prendre(self, attente: float = 2.0) -> Optional[Dict[str, Any]]:
        element = self.redis.brpop(self.cle, timeout=int(attente))
        if not element:
            return None
        return json.loads(element[1])

    def taille(self) -> int:
        return int(self.redis.llen(self.cle))


# ===================================================== index PostgreSQL
class IndexDist:
    """Index des projets/analyses en PostgreSQL (duck-typing de StockageProjets).

    Mêmes méthodes, mêmes formes de dictionnaires que le stockage JSON local :
    l'API et le worker ignorent lequel des deux est branché.
    """

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS projets (
        id          text PRIMARY KEY,
        nom         text NOT NULL,
        source      text NOT NULL,
        url         text,
        branche     text,
        date_import text NOT NULL,
        analyses    text NOT NULL DEFAULT '[]'
    );
    CREATE TABLE IF NOT EXISTS analyses (
        seq             serial UNIQUE,
        id              text PRIMARY KEY,
        projet_id       text NOT NULL REFERENCES projets(id) ON DELETE CASCADE,
        statut          text NOT NULL,
        debut           text,
        fin             text,
        duree_secondes  double precision,
        nb_modules      integer,
        nb_classes      integer,
        nb_erreurs  integer,
        message_erreur  text
    );
    CREATE TABLE IF NOT EXISTS rendus (
        seq             serial UNIQUE,
        id              text PRIMARY KEY,
        projet_id       text NOT NULL REFERENCES projets(id) ON DELETE CASCADE,
        analyse_id      text NOT NULL,
        statut          text NOT NULL,
        debut           text,
        fin             text,
        paquet          text,
        detail          text,
        moteur          text,
        message_erreur  text,
        type            text NOT NULL DEFAULT 'classes'
    );
    -- rattrapage V3.5 : bases créées avant l'arrivée du champ ``type``
    ALTER TABLE rendus ADD COLUMN IF NOT EXISTS
        type text NOT NULL DEFAULT 'classes';
    """

    CHAMPS_ANALYSE = ("id", "projet_id", "statut", "debut", "fin",
                      "duree_secondes", "nb_modules", "nb_classes",
                      "nb_erreurs", "message_erreur")

    def __init__(self, artefacts, staging=None, dsn: Optional[str] = None,
                 **conn_kwargs):
        import psycopg2
        from psycopg2.extras import RealDictCursor
        self.artefacts = artefacts
        self.staging = Path(staging or
                            Path(tempfile.gettempdir()) / "pydocgen-staging")
        self.staging.mkdir(parents=True, exist_ok=True)
        if dsn:
            self.conn = psycopg2.connect(dsn)
        else:
            self.conn = psycopg2.connect(**conn_kwargs)
        self.conn.autocommit = True
        # Schéma idempotent MAIS concurrentiel : quand gateway, worker et
        # uml-svc démarrent ensemble, « CREATE TABLE IF NOT EXISTS » peut
        # quand même se télescoper dans pg_type (UniqueViolation). On
        # rechigne une fraction de seconde et on laisse le gagnant passer.
        for tentative in range(15):
            try:
                with self.conn.cursor() as c:
                    c.execute(self.SCHEMA)
                break
            except Exception as exc:                    # noqa: BLE001
                msg = str(exc)
                if ("pg_type_typname" not in msg
                        and "already exists" not in msg) or tentative == 14:
                    raise
                time.sleep(1.0)
        self._cur = lambda: self.conn.cursor(cursor_factory=RealDictCursor)

    # ------------------------------------------------------------ surface
    def dossier_source(self, projet_id: str) -> Path:
        return self.staging / projet_id          # pas de mkdir : comme le local

    def finaliser_import(self, projet_id: str) -> str:
        """Emballe la source importée en artefact puis purifie le staging."""
        from .stockage import retirer_arbre
        dossier = self.dossier_source(projet_id)
        if not dossier.exists():
            raise FileNotFoundError(f"Source importée absente : {dossier}")
        with tempfile.TemporaryDirectory(prefix="pydocgen-pack-") as tmp:
            paquet = Path(tmp) / "source.zip"
            archiver_repertoire(dossier, paquet)
            cle = CLE_SOURCE.format(projet_id=projet_id)
            self.artefacts.mettre(cle, paquet.read_bytes())
        retirer_arbre(dossier)
        return cle

    def source_archive(self, projet_id: str) -> Path:
        """Copie l'archive de source dans un fichier temporaire local."""
        donnees = self.artefacts.prendre(CLE_SOURCE.format(projet_id=projet_id))
        if donnees is None:
            raise FileNotFoundError(f"Archive de source absente : {projet_id}")
        tmp = Path(tempfile.mkdtemp(prefix="pydocgen-src-")) / "source.zip"
        tmp.write_bytes(donnees)
        return tmp

    # ----------------------------------------------------------- projets
    def creer_projet(self, nom, source, url=None, branche=None):
        from .stockage import FicheProjet, _nouvel_id, _maintenant
        fiche = FicheProjet(id=_nouvel_id("p"), nom=nom, source=source,
                            date_import=_maintenant(), url=url, branche=branche)
        with self._cur() as c:
            c.execute(
                "INSERT INTO projets (id, nom, source, url, branche, date_import)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                (fiche.id, fiche.nom, fiche.source, fiche.url, fiche.branche,
                 fiche.date_import))
        return fiche

    def obtenir(self, projet_id: str):
        from .stockage import FicheProjet
        with self._cur() as c:
            c.execute("SELECT * FROM projets WHERE id = %s", (projet_id,))
            lg = c.fetchone()
        if not lg:
            return None
        return FicheProjet(**{**dict(lg), "analyses": json.loads(lg["analyses"])})

    def lister(self):
        from .stockage import FicheProjet
        with self._cur() as c:
            c.execute("SELECT * FROM projets ORDER BY date_import DESC")
            lignes = c.fetchall()
        return [FicheProjet(**{**dict(lg), "analyses": json.loads(lg["analyses"])})
                for lg in lignes]

    def supprimer(self, projet_id: str) -> bool:
        from .stockage import retirer_arbre
        staging = self.dossier_source(projet_id)
        if staging.exists():
            retirer_arbre(staging)
        self.artefacts.supprimer_prefixe(f"projets/{projet_id}/")
        with self._cur() as c:
            c.execute("DELETE FROM projets WHERE id = %s", (projet_id,))
            return c.rowcount > 0

    # ---------------------------------------------------------- analyses
    def creer_analyse(self, projet_id: str) -> Dict[str, Any]:
        from .stockage import _nouvel_id
        fiche = self.obtenir(projet_id)
        if fiche is None:
            raise KeyError(projet_id)
        analyse = {"id": _nouvel_id("a"), "projet_id": projet_id,
                   "statut": "EN_ATTENTE", "debut": None, "fin": None,
                   "duree_secondes": None, "nb_modules": None,
                   "nb_classes": None, "nb_erreurs": None,
                   "message_erreur": None}
        with self._cur() as c:
            c.execute(
                "INSERT INTO analyses (id, projet_id, statut)"
                " VALUES (%s, %s, 'EN_ATTENTE')", (analyse["id"], projet_id))
            fiche.analyses.append(analyse["id"])
            c.execute("UPDATE projets SET analyses = %s WHERE id = %s",
                      (json.dumps(fiche.analyses), projet_id))
        return analyse

    def obtenir_analyse(self, analyse_id: str) -> Optional[dict]:
        with self._cur() as c:
            c.execute("SELECT * FROM analyses WHERE id = %s", (analyse_id,))
            lg = c.fetchone()
        if not lg:
            return None
        return {k: dict(lg)[k] for k in self.CHAMPS_ANALYSE}

    def mettre_a_jour_analyse(self, analyse: Dict[str, Any]) -> None:
        with self._cur() as c:
            c.execute(
                "UPDATE analyses SET statut=%s, debut=%s, fin=%s,"
                " duree_secondes=%s, nb_modules=%s, nb_classes=%s,"
                " nb_erreurs=%s, message_erreur=%s WHERE id=%s",
                (analyse["statut"], analyse["debut"], analyse["fin"],
                 analyse["duree_secondes"], analyse["nb_modules"],
                 analyse["nb_classes"], analyse["nb_erreurs"],
                 analyse["message_erreur"], analyse["id"]))

    def derniere_analyse(self, projet_id: str) -> Optional[dict]:
        with self._cur() as c:
            c.execute("SELECT * FROM analyses WHERE projet_id = %s"
                      " ORDER BY seq DESC LIMIT 1", (projet_id,))
            lg = c.fetchone()
        return {k: dict(lg)[k] for k in self.CHAMPS_ANALYSE} if lg else None

    def orphelines(self, age_sec: int) -> List[dict]:
        """Analyses EN_COURS abandonnées par un worker mort (base du relevage)."""
        limite = (datetime.now(timezone.utc) -
                  timedelta(seconds=age_sec)).isoformat(timespec="seconds")
        with self._cur() as c:
            c.execute("SELECT * FROM analyses WHERE statut='EN_COURS'"
                      " AND debut IS NOT NULL AND debut < %s", (limite,))
            return [{k: dict(lg)[k] for k in self.CHAMPS_ANALYSE}
                    for lg in c.fetchall()]

    # ----------------------------------------------------------- modèles
    # ------------------------------------------------------------- rendus
    CHAMPS_RENDU = ("id", "projet_id", "analyse_id", "statut", "debut", "fin",
                    "paquet", "detail", "moteur", "message_erreur", "type")

    def creer_rendu(self, projet_id: str, analyse_id: Optional[str] = None,
                    paquet: Optional[str] = None,
                    detail: str = "complet",
                    type_rendu: str = "classes") -> Dict[str, Any]:
        from .stockage import _nouvel_id
        fiche = self.obtenir(projet_id)
        if fiche is None:
            raise KeyError(projet_id)
        if analyse_id is None:
            derniere = self.derniere_analyse(projet_id)
            if derniere is None:
                raise KeyError(f"aucune analyse pour {projet_id}")
            analyse_id = derniere["id"]
        rendu = {"id": _nouvel_id("u"), "projet_id": projet_id,
                 "analyse_id": analyse_id, "statut": "EN_ATTENTE",
                 "debut": None, "fin": None, "paquet": paquet,
                 "detail": detail, "moteur": None, "message_erreur": None,
                 "type": type_rendu}
        with self._cur() as c:
            c.execute("INSERT INTO rendus (id, projet_id, analyse_id, statut,"
                      " paquet, detail, type) VALUES (%s, %s, %s,"
                      " 'EN_ATTENTE', %s, %s, %s)",
                      (rendu["id"], projet_id, analyse_id, paquet, detail,
                       type_rendu))
        return rendu

    def obtenir_rendu(self, rendu_id: str) -> Optional[dict]:
        with self._cur() as c:
            c.execute("SELECT * FROM rendus WHERE id = %s", (rendu_id,))
            lg = c.fetchone()
        return {k: dict(lg)[k] for k in self.CHAMPS_RENDU} if lg else None

    def mettre_a_jour_rendu(self, rendu: Dict[str, Any]) -> None:
        with self._cur() as c:
            c.execute("UPDATE rendus SET statut=%s, debut=%s, fin=%s,"
                      " moteur=%s, message_erreur=%s WHERE id=%s",
                      (rendu["statut"], rendu["debut"], rendu["fin"],
                       rendu.get("moteur"), rendu.get("message_erreur"),
                       rendu["id"]))

    def dernier_rendu(self, projet_id: str,
                      type_rendu: str = "classes") -> Optional[dict]:
        with self._cur() as c:
            if type_rendu == "classes":
                c.execute("SELECT * FROM rendus WHERE projet_id = %s"
                          " AND (type IS NULL OR type='classes')"
                          " ORDER BY seq DESC LIMIT 1", (projet_id,))
            else:
                c.execute("SELECT * FROM rendus WHERE projet_id = %s"
                          " AND type = %s ORDER BY seq DESC LIMIT 1",
                          (projet_id, type_rendu))
            lg = c.fetchone()
        return {k: dict(lg)[k] for k in self.CHAMPS_RENDU} if lg else None

    def orphelines_rendus(self, age_sec: int,
                          type_rendu: str = "classes") -> List[dict]:
        """Rendus EN_COURS abandonnés, filtrés par type (isolement des files)."""
        limite = (datetime.now(timezone.utc) -
                  timedelta(seconds=age_sec)).isoformat(timespec="seconds")
        with self._cur() as c:
            if type_rendu == "classes":
                # compatibilité : les rendus pré-V3.5 ont type NULL
                c.execute("SELECT * FROM rendus WHERE statut='EN_COURS'"
                          " AND debut IS NOT NULL AND debut < %s"
                          " AND (type IS NULL OR type='classes')", (limite,))
            else:
                c.execute("SELECT * FROM rendus WHERE statut='EN_COURS'"
                          " AND debut IS NOT NULL AND debut < %s"
                          " AND type = %s", (limite, type_rendu))
            return [{k: dict(lg)[k] for k in self.CHAMPS_RENDU}
                    for lg in c.fetchall()]

    def sauvegarder_rendu(self, rendu_id: str, suffixe: str,
                          donnees: bytes) -> str:
        with self._cur() as c:
            c.execute("SELECT projet_id FROM rendus WHERE id = %s",
                      (rendu_id,))
            lg = c.fetchone()
        if not lg:
            raise KeyError(rendu_id)
        cle = f"projets/{lg['projet_id']}/uml-{rendu_id}.{suffixe}"
        self.artefacts.mettre(cle, donnees)
        return cle

    def charger_rendu(self, rendu_id: str, suffixe: str) -> Optional[bytes]:
        with self._cur() as c:
            c.execute("SELECT projet_id FROM rendus WHERE id = %s",
                      (rendu_id,))
            lg = c.fetchone()
        if not lg:
            return None
        return self.artefacts.prendre(
            f"projets/{lg['projet_id']}/uml-{rendu_id}.{suffixe}")

    # ----------------------------------------------------------- modèles
    def sauvegarder_modele(self, analyse_id: str, modele_dict: dict) -> str:
        with self._cur() as c:
            c.execute("SELECT projet_id FROM analyses WHERE id = %s",
                      (analyse_id,))
            lg = c.fetchone()
        if not lg:
            raise KeyError(analyse_id)
        cle = CLE_MODELE.format(projet_id=lg["projet_id"], analyse_id=analyse_id)
        self.artefacts.mettre(cle,
                              json.dumps(modele_dict, ensure_ascii=False)
                              .encode("utf-8"))
        return cle

    def charger_modele(self, analyse_id: str) -> Optional[dict]:
        with self._cur() as c:
            c.execute("SELECT projet_id FROM analyses WHERE id = %s",
                      (analyse_id,))
            lg = c.fetchone()
        if not lg:
            return None
        donnees = self.artefacts.prendre(
            CLE_MODELE.format(projet_id=lg["projet_id"], analyse_id=analyse_id))
        return json.loads(donnees) if donnees else None


# ==================================================== rendu diagramme UML
def _rendre_documentation(rendu: Dict[str, Any], modele: Dict[str, Any],
                          stockage) -> Dict[str, Any]:
    """Fabrique le document HTML (+ PDF si l'engine est lgà) d'un rendu V4.

    Les diagrammes déjà générés et encore TERMINÉE (classes, cas) sont
    intégrés en SVG inline ; les points d'entrée sont collectés à la volée
    par le module des cas (même code, pas de duplication).
    """
    from . import cas_utilisation, docgen

    def _svg_existant(type_rendu: str):
        try:
            dernier = stockage.dernier_rendu(rendu["projet_id"], type_rendu)
            if dernier and dernier.get("statut") == "TERMINÉE":
                brut = stockage.charger_rendu(dernier["id"], "svg")
                return brut.decode("utf-8") if brut else None
        except Exception:                               # noqa: BLE001
            return None
        return None

    html_doc = docgen.construire_html(
        modele,
        svg_classes=_svg_existant("classes"),
        svg_cas=_svg_existant("cas_utilisation"),
        cas=cas_utilisation.collecter_cas(modele))
    pdf = docgen.construire_pdf(html_doc)
    return {"html": html_doc, "pdf": pdf,
            "moteur": "docgen+weasyprint" if pdf else "docgen_html_seul"}


def traiter_rendu_uml(job: Dict[str, Any], stockage) -> bool:
    """Traite un job ``rendre_uml`` (cœur du service uml-svc).

    Idempotent comme le job d'analyse : un rendu déjà pris ou terminé est
    ignoré. Le modèle JSON est relu depuis les artefacts ; la sortie
    (.puml, et .svg si Java+jar disponibles) est réécrite en artefacts.
    """
    rendu = stockage.obtenir_rendu(job.get("rendu_id", ""))
    if rendu is None or rendu["statut"] != "EN_ATTENTE":
        return False
    rendu = dict(rendu)
    rendu.update(statut="EN_COURS", debut=_maintenant())
    stockage.mettre_a_jour_rendu(rendu)
    try:
        modele = stockage.charger_modele(rendu["analyse_id"])
        if modele is None:
            raise FileNotFoundError(
                f"Modèle {rendu['analyse_id']} absent des artefacts.")
        if rendu.get("type") == "documentation":
            res = _rendre_documentation(rendu, modele, stockage)
            stockage.sauvegarder_rendu(rendu["id"], "html",
                                       res["html"].encode("utf-8"))
            if res["pdf"]:
                stockage.sauvegarder_rendu(rendu["id"], "pdf", res["pdf"])
            rendu.update(statut="TERMINÉE", fin=_maintenant(),
                         moteur=res["moteur"], message_erreur=None)
            stockage.mettre_a_jour_rendu(rendu)
            return True
        if rendu.get("type") == "cas_utilisation":
            from . import cas_utilisation
            res = cas_utilisation.generer_et_rendre(
                modele, paquet=rendu.get("paquet"))
        else:
            from . import uml
            res = uml.generer_et_rendre(modele, paquet=rendu.get("paquet"),
                                        detail=rendu.get("detail") or "complet")
        stockage.sauvegarder_rendu(rendu["id"], "puml",
                                   res["puml"].encode("utf-8"))
        if res["svg"]:
            stockage.sauvegarder_rendu(rendu["id"], "svg", res["svg"])
        rendu.update(statut="TERMINÉE", fin=_maintenant(),
                     moteur=res["moteur"], message_erreur=None)
    except Exception as exc:                            # noqa: BLE001
        rendu.update(statut="ÉCHOUÉE", fin=_maintenant(),
                     message_erreur=str(exc)[:400])
        traceback.print_exc()
    stockage.mettre_a_jour_rendu(rendu)
    return True


def recuperer_rendus_orphelins(stockage, file_jobs, age_sec: int,
                               type_rendu: str = "classes") -> int:
    """Rendus EN_COURS abandonnés (uml-svc ou cas-svc tué) → remise en file."""
    n = 0
    for rendu in stockage.orphelines_rendus(age_sec, type_rendu=type_rendu):
        rendu.update(statut="EN_ATTENTE", debut=None)
        stockage.mettre_a_jour_rendu(rendu)
        file_jobs.envoyer({"type": "rendre_uml", "rendu_id": rendu["id"]})
        n += 1
    return n


def boucle_worker_uml(stockage, file_jobs, age_reclaim: int = 90,
                      arret: Optional[Callable[[], bool]] = None,
                      type_rendu: str = "classes") -> None:
    """Boucle d'un service de rendu (uml-svc ou cas-svc).

    ``type_rendu`` filtre le relevage des orphelins : un cas-svc ne remet
    JAMAIS en file un rendu de classes (et réciproquement) — les deux
    pipelines restent étanches même en cas de worker tué en plein rendu.
    """
    dernier_relevage = 0.0
    while not (arret and arret()):
        if time.monotonic() - dernier_relevage >= 10:
            dernier_relevage = time.monotonic()
            n = recuperer_rendus_orphelins(stockage, file_jobs, age_reclaim,
                                           type_rendu=type_rendu)
            if n:
                print(f"[{type_rendu}] {n} rendu(s) orphelin(s) remis en file")
        job = file_jobs.prendre(attente=2.0)
        if job is None:
            continue
        try:
            traiter_rendu_uml(job, stockage)
        except Exception:                               # noqa: BLE001
            traceback.print_exc()


# ================================================ exécution des analyses
def executer_analyse(stockage, chemin_archive: Path,
                     analyse: Dict[str, Any]) -> None:
    """Exécute l'analyse d'une archive de source (côté worker, quel que soit
    le mode distribué). Jamais d'exécution du code analysé."""
    from .analyzer import AnalyseurStatique
    analyse = dict(analyse)
    analyse.update(statut="EN_COURS", debut=_maintenant())
    stockage.mettre_a_jour_analyse(analyse)
    zone = Path(tempfile.mkdtemp(prefix="pydocgen-work-"))
    try:
        extraire_archive_protegee(chemin_archive, zone)
        fiche = stockage.obtenir(analyse["projet_id"])
        analyseur = AnalyseurStatique()
        modele = analyseur.analyser_projet(
            zone, nom_projet=fiche.nom if fiche else None)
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
    finally:
        from .stockage import retirer_arbre
        retirer_arbre(zone)
    stockage.mettre_a_jour_analyse(analyse)


def traiter_job(job: Dict[str, Any], stockage) -> bool:
    """Traite un job de la file. Idempotent : ignore un job déjà pris/fini."""
    analyse = stockage.obtenir_analyse(job.get("analyse_id", ""))
    if analyse is None or analyse["statut"] != "EN_ATTENTE":
        return False
    archive = stockage.source_archive(analyse["projet_id"])
    executer_analyse(stockage, archive, analyse)
    return True


def recuperer_orphelines(stockage, file_jobs, age_sec: int) -> int:
    """Remet en file les analyses abandonnées par un worker tué."""
    n = 0
    for analyse in stockage.orphelines(age_sec):
        analyse.update(statut="EN_ATTENTE", debut=None)
        stockage.mettre_a_jour_analyse(analyse)
        file_jobs.envoyer({"analyse_id": analyse["id"],
                           "projet_id": analyse["projet_id"]})
        n += 1
    return n


def boucle_worker(stockage, file_jobs, age_reclaim: int = 90,
                  arret: Optional[Callable[[], bool]] = None) -> None:
    """Boucle d'un worker : relevage des orphelines + consommation de la file."""
    dernier_relevage = 0.0
    while not (arret and arret()):
        if time.monotonic() - dernier_relevage >= 10:
            dernier_relevage = time.monotonic()
            n = recuperer_orphelines(stockage, file_jobs, age_reclaim)
            if n:
                print(f"[worker] {n} analyse(s) orpheline(s) remise(s) en file")
        job = file_jobs.prendre(attente=2.0)
        if job is None:
            continue
        try:
            traiter_job(job, stockage)
        except Exception:                               # noqa: BLE001
            traceback.print_exc()


# ============================================================ config env
class Configuration:
    """Pile de services choisie par variables d'environnement."""

    def __init__(self, mode: Optional[str] = None,
                 dossier_donnees=None) -> None:
        self.mode = (mode or os.environ.get("PYDOCGEN_MODE", "local")).lower()
        self.dossier_donnees = (dossier_donnees
                                or os.environ.get("PYDOCGEN_DONNEES")
                                or Path.cwd() / "donnees_projets")
        self.redis_url = os.environ.get("PYDOCGEN_REDIS_URL",
                                        "redis://localhost:6379/0")
        self.minio_endpoint = os.environ.get("PYDOCGEN_MINIO_ENDPOINT",
                                             "localhost:9000")
        self.minio_access = os.environ.get("PYDOCGEN_MINIO_ACCESS", "pydocgen")
        self.minio_secret = os.environ.get("PYDOCGEN_MINIO_SECRET", "")
        self.minio_bucket = os.environ.get("PYDOCGEN_MINIO_BUCKET", "pydocgen")
        self.minio_secure = os.environ.get(
            "PYDOCGEN_MINIO_SECURE", "false").lower() == "true"
        self.pg_dsn = os.environ.get("PYDOCGEN_PG_DSN") or None
        self.pg_kwargs = dict(
            host=os.environ.get("PYDOCGEN_PG_HOST", "localhost"),
            port=int(os.environ.get("PYDOCGEN_PG_PORT", "5432")),
            dbname=os.environ.get("PYDOCGEN_PG_DB", "pydocgen"),
            user=os.environ.get("PYDOCGEN_PG_USER", "pydocgen"),
            password=os.environ.get("PYDOCGEN_PG_PASSWORD", ""),
        )
        self.staging = os.environ.get("PYDOCGEN_STAGING")
        self.age_reclaim = int(os.environ.get("PYDOCGEN_RECLAIM_SEC", "90"))

    # ------------------------------------------------------------- pile
    def artefacts(self):
        if self.mode == "dist":
            return ArtefactsMinio(self.minio_endpoint, self.minio_access,
                                  self.minio_secret, self.minio_bucket,
                                  secure=self.minio_secure)
        return ArtefactsDisque(Path(self.dossier_donnees) / "artefacts")

    def file_jobs(self, type_job: str = "analyser"):
        if type_job in ("analyser", "analyse"):
            cle = CLE_FILE_JOBS
        elif type_job in ("cas", "cas_utilisation"):
            cle = CLE_FILE_JOBS_CAS
        elif type_job in ("doc", "documentation"):
            cle = CLE_FILE_JOBS_DOC
        else:
            cle = CLE_FILE_JOBS_UML
        if self.mode == "dist":
            return FileRedis(self.redis_url, cle=cle)
        if cle not in _FILES_LOCAUX:              # partagée app<->worker local
            _FILES_LOCAUX[cle] = FileLocale()
        return _FILES_LOCAUX[cle]

    def index_dist(self):
        kwargs = ({"dsn": self.pg_dsn} if self.pg_dsn
                  else self.pg_kwargs)
        return IndexDist(self.artefacts(), staging=self.staging, **kwargs)


def lancer_worker(file_choisie: str = "analyse") -> int:
    """Point d'entrée ``pydocgen worker`` (conteneur worker/uml-svc)."""
    import sys
    import threading
    cfg = Configuration()
    if cfg.mode != "dist":
        print("Le worker sert au mode distribué — PYDOCGEN_MODE=dist.",
              file=sys.stderr)
        return 2
    stockage = cfg.index_dist()
    if file_choisie == "uml":
        print(f"[uml-svc] file={cfg.redis_url} ({CLE_FILE_JOBS_UML})…")
        boucle_worker_uml(stockage, cfg.file_jobs("uml"), cfg.age_reclaim)
        return 0
    if file_choisie == "cas":
        print(f"[cas-svc] file={cfg.redis_url} ({CLE_FILE_JOBS_CAS})…")
        boucle_worker_uml(stockage, cfg.file_jobs("cas"), cfg.age_reclaim,
                          type_rendu="cas_utilisation")
        return 0
    if file_choisie == "doc":
        print(f"[doc-svc] file={cfg.redis_url} ({CLE_FILE_JOBS_DOC})…")
        boucle_worker_uml(stockage, cfg.file_jobs("doc"), cfg.age_reclaim,
                          type_rendu="documentation")
        return 0
    if file_choisie == "analyse":
        print(f"[worker] file={cfg.redis_url} ({CLE_FILE_JOBS})…")
        boucle_worker(stockage, cfg.file_jobs("analyse"), cfg.age_reclaim)
        return 0
    # « toutes » : chaque file dans son fil, comme dans la pile Docker
    threading.Thread(
        target=boucle_worker_uml,
        args=(stockage, cfg.file_jobs("uml"), cfg.age_reclaim),
        name="uml-svc-embarque", daemon=True).start()
    threading.Thread(
        target=boucle_worker_uml,
        args=(stockage, cfg.file_jobs("cas"), cfg.age_reclaim),
        kwargs={"type_rendu": "cas_utilisation"},
        name="cas-svc-embarque", daemon=True).start()
    threading.Thread(
        target=boucle_worker_uml,
        args=(stockage, cfg.file_jobs("doc"), cfg.age_reclaim),
        kwargs={"type_rendu": "documentation"},
        name="doc-svc-embarque", daemon=True).start()
    print(f"[worker+] file={cfg.redis_url} — quatre files consommées…")
    boucle_worker(stockage, cfg.file_jobs("analyse"), cfg.age_reclaim)
    return 0
