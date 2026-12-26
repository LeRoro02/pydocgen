"""Stockage des projets importés (workspace disque de PyDocGen).

Arborescence de données (dossier configurable) ::

    donnees_projets/
        index.json                       # inventaire des projets
        projets/
            p-xxxxxxxx/
                projet.json              # fiche du projet
                modele-a-xxxxxx.json     # modèle issu de chaque analyse
                source/                  # code importé (copie isolée)

Aucune exécution de code : le stockage n'écrit et ne lit que ses propres
fichiers JSON. Les tokens d'accès Git n'y sont JAMAIS écrits.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import stat
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

# Verrou de l'index JSON du mode local : les workers embarqués (analyse,
# uml, cas, doc) sont des fils du même processus et font des lecture-
# modification-écriture sur analyses.json / rendus.json. Sans ce verrou,
# deux fils qui se croisent écrivent chacun leur copie : la dernière
# écriture fait perdre les ajouts de l'autre (perdu-vu en V4 avec
# doc-svc + uml-svc embarqués simultanément). En mode dist ce code n'est
# pas utilisé — PostgreSQL sérialise déjà.
_VERROU = threading.RLock()


def _maintenant() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _nouvel_id(prefixe: str) -> str:
    return f"{prefixe}-{uuid.uuid4().hex[:8]}"


def retirer_arbre(chemin) -> None:
    """Supprime un arbre même si Git a laissé des fichiers en lecture seule."""
    chemin = Path(chemin)
    def _corriger(func, path, exc):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            pass
    try:
        shutil.rmtree(chemin, onexc=_corriger)
    except TypeError:                      # Python < 3.12
        shutil.rmtree(chemin, onerror=lambda f, p, e: _corriger(f, p, e))


@dataclass
class FicheProjet:
    """Fiche descriptive d'un projet importé (indépendante du modèle d'analyse)."""
    id: str
    nom: str
    source: str                       # "dossier" | "zip" | "git"
    date_import: str
    url: Optional[str] = None         # URL GIT ASSAINIE (jamais de credentials)
    branche: Optional[str] = None
    analyses: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class StockageProjets:
    """Persistance simple (JSON sur disque) des projets et de leurs analyses."""

    def __init__(self, dossier):
        self.dossier = Path(dossier).resolve()
        (self.dossier / "projets").mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ util
    def _chemin_index(self) -> Path:
        return self.dossier / "index.json"

    def _charger_index(self) -> Dict[str, dict]:
        f = self._chemin_index()
        if f.exists():
            try:
                return json.loads(f.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return {}
        return {}

    def _sauver_index(self, index: Dict[str, dict]) -> None:
        self._chemin_index().write_text(
            json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")

    def _dossier_projet(self, projet_id: str) -> Path:
        return self.dossier / "projets" / projet_id

    def _chemin_fiche(self, projet_id: str) -> Path:
        return self._dossier_projet(projet_id) / "projet.json"

    # --------------------------------------------------------------- projets
    def creer_projet(self, nom: str, source: str, url: Optional[str] = None,
                     branche: Optional[str] = None) -> FicheProjet:
        fiche = FicheProjet(id=_nouvel_id("p"), nom=nom, source=source,
                            date_import=_maintenant(), url=url, branche=branche)
        self._dossier_projet(fiche.id).mkdir(parents=True, exist_ok=True)
        self._ecrire_fiche(fiche)
        index = self._charger_index()
        index[fiche.id] = fiche.to_dict()
        self._sauver_index(index)
        return fiche

    def _ecrire_fiche(self, fiche: FicheProjet) -> None:
        self._chemin_fiche(fiche.id).write_text(
            json.dumps(fiche.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8")

    def dossier_source(self, projet_id: str) -> Path:
        return self._dossier_projet(projet_id) / "source"

    def obtenir(self, projet_id: str) -> Optional[FicheProjet]:
        f = self._chemin_fiche(projet_id)
        if not f.exists():
            return None
        return FicheProjet(**json.loads(f.read_text(encoding="utf-8")))

    def lister(self) -> List[FicheProjet]:
        index = self._charger_index()
        fiches = []
        for entree in index.values():
            try:
                fiches.append(FicheProjet(**entree))
            except TypeError:
                continue
        fiches.sort(key=lambda x: x.date_import, reverse=True)
        return fiches

    def supprimer(self, projet_id: str) -> bool:
        dossier = self._dossier_projet(projet_id)
        if not dossier.exists():
            return False
        retirer_arbre(dossier)
        index = self._charger_index()
        index.pop(projet_id, None)
        self._sauver_index(index)
        return True

    # -------------------------------------------------------------- analyses
    def creer_analyse(self, projet_id: str) -> Dict[str, Any]:
        """Enregistre une analyse ``EN_ATTENTE`` rattachée au projet."""
        fiche = self.obtenir(projet_id)
        if fiche is None:
            raise KeyError(projet_id)
        analyse = {
            "id": _nouvel_id("a"),
            "projet_id": projet_id,
            "statut": "EN_ATTENTE",
            "debut": None,
            "fin": None,
            "duree_secondes": None,
            "nb_modules": None,
            "nb_classes": None,
            "nb_erreurs": None,
            "message_erreur": None,
        }
        fiche.analyses.append(analyse["id"])
        self._ecrire_fiche(fiche)
        index = self._charger_index()
        index[fiche.id] = fiche.to_dict()
        self._sauver_index(index)
        # IMPORTANT : l'analyse EN_ATTENTE est persistée immédiatement (et non
        # seulement à la fin) — GET /analyses/{id} doit répondre dès le 202,
        # surtout côté worker distant qui relit l'index sans dictionnaire mémoire.
        with _VERROU:
            analyses = self._charger_analyses(projet_id)
            analyses.append(analyse)
            self._chemin_analyses(projet_id).write_text(
                json.dumps(analyses, ensure_ascii=False, indent=2),
                encoding="utf-8")
        return analyse

    def _chemin_analyses(self, projet_id: str) -> Path:
        return self._dossier_projet(projet_id) / "analyses.json"

    def _charger_analyses(self, projet_id: str) -> List[dict]:
        f = self._chemin_analyses(projet_id)
        if f.exists():
            try:
                return json.loads(f.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return []
        return []

    def obtenir_analyse(self, analyse_id: str) -> Optional[dict]:
        for fiche in self.lister():
            for a in self._charger_analyses(fiche.id):
                if a.get("id") == analyse_id:
                    return a
        return None

    def mettre_a_jour_analyse(self, analyse: Dict[str, Any]) -> None:
        projet_id = analyse["projet_id"]
        with _VERROU:
            analyses = self._charger_analyses(projet_id)
            for i, a in enumerate(analyses):
                if a.get("id") == analyse["id"]:
                    analyses[i] = analyse
                    break
            else:
                analyses.append(analyse)
            self._chemin_analyses(projet_id).write_text(
                json.dumps(analyses, ensure_ascii=False, indent=2), encoding="utf-8")

    def derniere_analyse(self, projet_id: str) -> Optional[dict]:
        analyses = self._charger_analyses(projet_id)
        return analyses[-1] if analyses else None

    def orphelines(self, age_sec: int) -> List[dict]:
        """Analyses EN_COURS plus vieilles que ``age_sec`` (worker mort).

        Même contrat que ``IndexDist.orphelines`` : utilisable par la boucle
        worker dans les deux modes.
        """
        from datetime import datetime, timedelta
        limite = datetime.now(timezone.utc) - timedelta(seconds=age_sec)
        sortie = []
        for fiche in self.lister():
            for a in self._charger_analyses(fiche.id):
                if a.get("statut") == "EN_COURS" and a.get("debut"):
                    try:
                        if datetime.fromisoformat(a["debut"]) < limite:
                            sortie.append(a)
                    except ValueError:
                        continue
        return sortie

    # -------------------------------------------------------------- rendus
    def _chemin_rendus(self, projet_id: str) -> Path:
        return self._dossier_projet(projet_id) / "rendus.json"

    def _charger_rendus(self, projet_id: str) -> List[dict]:
        f = self._chemin_rendus(projet_id)
        if f.exists():
            try:
                return json.loads(f.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return []
        return []

    def _sauver_rendus(self, projet_id: str, rendus: List[dict]) -> None:
        self._chemin_rendus(projet_id).write_text(
            json.dumps(rendus, ensure_ascii=False, indent=2), encoding="utf-8")

    def creer_rendu(self, projet_id: str, analyse_id: Optional[str] = None,
                    paquet: Optional[str] = None,
                    detail: str = "complet",
                    type_rendu: str = "classes") -> Dict[str, Any]:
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
        with _VERROU:
            rendus = self._charger_rendus(projet_id)
            rendus.append(rendu)
            self._sauver_rendus(projet_id, rendus)
        return rendu

    def obtenir_rendu(self, rendu_id: str) -> Optional[dict]:
        for fiche in self.lister():
            for r in self._charger_rendus(fiche.id):
                if r.get("id") == rendu_id:
                    return r
        return None

    def mettre_a_jour_rendu(self, rendu: Dict[str, Any]) -> None:
        projet_id = rendu["projet_id"]
        with _VERROU:
            rendus = self._charger_rendus(projet_id)
            for i, r in enumerate(rendus):
                if r.get("id") == rendu["id"]:
                    rendus[i] = rendu
                    break
            else:
                rendus.append(rendu)
            self._sauver_rendus(projet_id, rendus)

    def dernier_rendu(self, projet_id: str,
                      type_rendu: str = "classes") -> Optional[dict]:
        rendus = [r for r in self._charger_rendus(projet_id)
                  if (r.get("type") or "classes") == type_rendu]
        return rendus[-1] if rendus else None

    def orphelines_rendus(self, age_sec: int,
                          type_rendu: str = "classes") -> List[dict]:
        from datetime import datetime, timedelta
        limite = datetime.now(timezone.utc) - timedelta(seconds=age_sec)
        sortie = []
        for fiche in self.lister():
            for r in self._charger_rendus(fiche.id):
                # isolement des files : un cas-svc ne relève que ses orphelins
                if (r.get("type") or "classes") != type_rendu:
                    continue
                if r.get("statut") == "EN_COURS" and r.get("debut"):
                    try:
                        if datetime.fromisoformat(r["debut"]) < limite:
                            sortie.append(r)
                    except ValueError:
                        continue
        return sortie

    def sauvegarder_rendu(self, rendu_id: str, suffixe: str,
                          donnees: bytes) -> Path:
        rendu = self.obtenir_rendu(rendu_id)
        if rendu is None:
            raise KeyError(rendu_id)
        chemin = (self._dossier_projet(rendu["projet_id"])
                  / f"uml-{rendu_id}.{suffixe}")
        chemin.write_bytes(donnees)
        return chemin

    def charger_rendu(self, rendu_id: str, suffixe: str) -> Optional[bytes]:
        rendu = self.obtenir_rendu(rendu_id)
        if rendu is None:
            return None
        chemin = (self._dossier_projet(rendu["projet_id"])
                  / f"uml-{rendu_id}.{suffixe}")
        return chemin.read_bytes() if chemin.exists() else None

    # ------------------------------------------------------------------ JSON
    def sauvegarder_modele(self, analyse_id: str, modele_dict: dict) -> Path:
        fiche_id = None
        for fiche in self.lister():
            if analyse_id in fiche.analyses:
                fiche_id = fiche.id
                break
        if fiche_id is None:
            raise KeyError(analyse_id)
        chemin = self._dossier_projet(fiche_id) / f"modele-{analyse_id}.json"
        chemin.write_text(
            json.dumps(modele_dict, ensure_ascii=False, indent=2), encoding="utf-8")
        return chemin

    def charger_modele(self, analyse_id: str) -> Optional[dict]:
        for fiche in self.lister():
            if analyse_id in fiche.analyses:
                chemin = self._dossier_projet(fiche.id) / f"modele-{analyse_id}.json"
                if chemin.exists():
                    return json.loads(chemin.read_text(encoding="utf-8"))
        return None
