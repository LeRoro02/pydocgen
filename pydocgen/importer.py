"""Module 1 — Import de projets : dossier local, archive .zip, dépôt Git.

Règles de sécurité appliquées ici (exigences du cahier des charges) :

* **anti zip-slip** — aucune entrée d'archive dont le chemin résolu sort du
  dossier cible (``..``, chemins absolus, lectures d'entries douteuses) ;
* **anti zip-bomb** — plafond sur la taille totale décompressée, le nombre
  d'entrées et le ratio de compression ;
* **token Git** — jamais journalisé, jamais persisté : il sert uniquement à
  construire l'URL d'clone en mémoire, et toute message d'erreur est
  assaini (``_sans_secrets``) avant remontée ;
* **lecture seule** — l'import copie des fichiers, n'exécute RIEN du code
  importé.
"""

from __future__ import annotations

import os
import re
import shutil
import zipfile
from pathlib import Path
from typing import Optional

from .analyzer import DEFAULT_EXCLUDES
from .stockage import FicheProjet, StockageProjets, retirer_arbre

# Plafonds par défaut (configurables)
TAILLE_DECOMPRESSEE_MAX = 200 * 1024 * 1024      # 200 Mo décompressés
ENTREES_MAX = 20_000
RATIO_COMPRESSION_MAX = 100                       # × de compression suspect

_CRED_ICI = re.compile(r"(https?://)([^/@\s]+)@", re.IGNORECASE)


class ErreurImport(Exception):
    """Échec d'import, avec code machine exploitable par l'API.

    ``code`` : ``repertoire_introuvable``, ``dossier_hote_invisible``,
    ``zip_invalide``, ``zip_dangereux``,
    ``zip_trop_gros``, ``git_url``, ``git_auth``, ``git_reseau``, ``git_branche``.
    """

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _sans_secrets(texte: str, token: Optional[str] = None) -> str:
    """Retire tout secret d'un message (token explicite + motif user@host)."""
    texte = str(texte)
    if token:
        texte = texte.replace(token, "")
    return _CRED_ICI.sub(r"\1", texte)     # retire tout user(:pass)@ restant


def _sans_exclus(nom: str) -> bool:
    return nom in DEFAULT_EXCLUDES or nom.startswith(".")


class GestionnaireImport:
    """Point d'entrée unique des trois voies d'import (répertoire / zip / Git)."""

    def __init__(self, stockage: StockageProjets,
                 taille_decompressee_max: int = TAILLE_DECOMPRESSEE_MAX,
                 entrees_max: int = ENTREES_MAX,
                 ratio_max: int = RATIO_COMPRESSION_MAX):
        self.stockage = stockage
        self.taille_decompressee_max = taille_decompressee_max
        self.entrees_max = entrees_max
        self.ratio_max = ratio_max

    # ---------------------------------------------------------- dossier local
    def importer_dossier(self, chemin, nom: Optional[str] = None) -> FicheProjet:
        brut = str(chemin)
        # Chemin Windows saisi dans l'UI d'un serveur Docker : « C:\… » n'est
        # pas absolu côté POSIX et se résout depuis le répertoire courant du
        # conteneur (/app) — et le disque client n'y est de toute façon pas
        # monté. Plutôt qu'un « introuvable : /app/C:… » obscur, on explique
        # la voie usable. À tester AVANT resolve() (qui planterait en test).
        if (os.name == "posix"
                and (re.match(r"^[A-Za-z]:[\\/]", brut)
                     or brut.startswith("\\\\"))):
            raise ErreurImport(
                "dossier_hote_invisible",
                "Serveur dans Docker : un chemin Windows est résolu depuis "
                f"{os.getcwd()} dans le conteneur et votre disque n'y est pas "
                "monté. Utilisez « Archive ZIP » (fichier téléversé) ou un "
                "dépôt Git — ou lancez « pydocgen serve --mode local » "
                "directement sur cette machine.")
        source = Path(chemin).resolve()
        if not source.is_dir():
            raise ErreurImport("repertoire_introuvable",
                               f"Dossier introuvable : {source}")
        fiche = self.stockage.creer_projet(
            nom or source.name, source="dossier")
        destination = self.stockage.dossier_source(fiche.id)
        shutil.copytree(
            source, destination,
            ignore=shutil.ignore_patterns(
                *["@__pycache__", ".git", ".venv", "venv", "node_modules"]),
            copy_function=shutil.copy,
        )
        # ignore_patterns ne prend pas les motifs partiels : filtre manuel complémentaire
        for exclu in [p for p in destination.rglob("*")
                      if p.is_dir() and _sans_exclus(p.name)]:
            shutil.rmtree(exclu, ignore_errors=True)
        return fiche

    # ---------------------------------------------------------------- zip
    def importer_zip(self, fichier_zip, nom: Optional[str] = None) -> FicheProjet:
        """Valide puis extrait une archive .zip (protection zip-slip/zip-bomb)."""
        fichier_zip = Path(fichier_zip)
        if not fichier_zip.is_file():
            raise ErreurImport("zip_invalide", f"Fichier introuvable : {fichier_zip}")
        try:
            archive = zipfile.ZipFile(fichier_zip)
        except zipfile.BadZipFile as exc:
            raise ErreurImport(
                "zip_invalide",
                "Le fichier n'est pas une archive .zip valide.") from exc

        with archive:
            infos = archive.infolist()
            if len(infos) > self.entrees_max:
                raise ErreurImport(
                    "zip_trop_gros",
                    f"Archive refusée : {len(infos)} entrées (max {self.entrees_max}).")
            total = sum(i.file_size for i in infos)
            if total > self.taille_decompressee_max:
                raise ErreurImport(
                    "zip_trop_gros",
                    f"Archive refusée : {total} octets décompressés "
                    f"(max {self.taille_decompressee_max}).")

            fiche = self.stockage.creer_projet(
                nom or fichier_zip.stem, source="zip")
            destination = self.stockage.dossier_source(fiche.id)
            destination.mkdir(parents=True, exist_ok=True)

            for info in infos:
                # --- anti zip-slip : vérification AVANT écriture ------------
                cible = (destination / info.filename).resolve()
                if (destination.resolve() not in cible.parents
                        and cible != destination.resolve()):
                    self.stockage.supprimer(fiche.id)
                    raise ErreurImport(
                        "zip_dangereux",
                        f"Entrée d'archive suspecte (zip-slip) : {info.filename!r}")
                if info.is_dir():
                    continue
                comp = info.compress_size or 1
                if info.file_size // comp > self.ratio_max:
                    self.stockage.supprimer(fiche.id)
                    raise ErreurImport(
                        "zip_trop_gros",
                        f"Ratio de compression suspect ({info.filename!r}) : "
                        "possible zip-bomb.")
                # Écriture contrôlée (pas d'extractall aveugle).
                cible.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, open(cible, "wb") as sortie:
                    shutil.copyfileobj(source, sortie)

        self._aplatir_unique_racine(destination)
        return fiche

    @staticmethod
    def _aplatir_unique_racine(destination: Path) -> None:
        """Les .zip « MonProjet-master/… » : on remonte le contenu d'un cran."""
        enfants = [p for p in destination.iterdir()
                   if p.name not in {"__MACOSX", ".DS_Store"}]
        if len(enfants) == 1 and enfants[0].is_dir():
            unique = enfants[0]
            for item in unique.iterdir():
                item.rename(destination / item.name)
            shutil.rmtree(unique, ignore_errors=True)
        mac = destination / "__MACOSX"
        if mac.exists():
            shutil.rmtree(mac, ignore_errors=True)

    # ---------------------------------------------------------------- git
    def importer_git(self, url: str, branche: Optional[str] = None,
                     jeton: Optional[str] = None) -> FicheProjet:
        """Clone un dépôt Git (public ou privé via jeton) — copie isolée, profondeur 1.

        Le ``jeton`` n'est utilisé qu'en mémoire pour l'URL d'clone ; il n'est
        ni écrit sur disque, ni journalisé, ni renvoyé (messages assainis).
        """
        try:
            from git import Repo
            from git.exc import GitCommandError
        except ImportError as exc:                      # pragma: no cover
            raise ErreurImport("git_reseau",
                               f"GitPython indisponible : {exc}") from exc

        url_propre = str(url).strip()
        if not url_propre:
            raise ErreurImport("git_url", "URL Git vide.")

        # URL toujours propre : un jeton ne passe JAMAIS par l'URL (git recopie
        # l'URL du clone dans .git/config → fuite persistante sur disque).
        url_clone = _CRED_ICI.sub(r"\1", url_propre)   # retire credentials fournis
        if jeton:
            if not url_clone.lower().startswith("https://"):
                # Ne JAMAIS envoyer un jeton en clair (HTTP, ssh, chemin local…).
                raise ErreurImport(
                    "git_url",
                    "Un jeton d'accès n'est utilisable qu'avec une URL en https://.")

        fiche = self.stockage.creer_projet(
            nom=_nom_depuis_url(url_propre), source="git",
            url=_sans_secrets(url_propre, jeton), branche=branche)
        destination = self.stockage.dossier_source(fiche.id)
        destination.mkdir(parents=True, exist_ok=True)

        try:
            kwargs = {"branch": branche} if branche else {}
            # Contexte serveur : AUCUNE interaction possible. Sans ces variables,
            # le gestionnaire d'identifiants Windows (GCM) peut suspendre le
            # clone de dizaines de secondes sur un dépôt 404/privé sans jeton.
            env = {
                "GIT_TERMINAL_PROMPT": "0",     # pas de prompt sur terminal
                "GIT_CONFIG_COUNT": "3",
                "GIT_CONFIG_KEY_0": "credential.interactive",
                "GIT_CONFIG_VALUE_0": "false",  # GCM/git : échec immédiat si auth requise
                # Garde-fous anti-suspension : le clone abandonne si le débit
                # s'effondre (réseau qui traîne, hôte qui ne répond plus).
                "GIT_CONFIG_KEY_1": "http.lowSpeedLimit",
                "GIT_CONFIG_VALUE_1": "1024",   # < 1 Ko/s…
                "GIT_CONFIG_KEY_2": "http.lowSpeedTime",
                "GIT_CONFIG_VALUE_2": "60",     # …pendant 60 s → abandon
            }
            if jeton:
                # Authentification par en-tête HTTP éphémère (variable
                # d'environnement du processus git) : contrairement à l'URL,
                # rien de secret n'est recopié dans .git/config sur disque.
                import base64
                b64 = base64.b64encode(f"oauth2:{jeton}".encode()).decode()
                env.update({
                    "GIT_CONFIG_COUNT": "4",
                    "GIT_CONFIG_KEY_3": "http.extraHeader",
                    "GIT_CONFIG_VALUE_3": f"Authorization: Basic {b64}",
                })
            repo = Repo.clone_from(
                url_clone, destination, depth=1,
                env=env,
                **kwargs,
            )
            try:
                repo.close()
            except Exception:                   # pragma: no cover
                pass
        except GitCommandError as exc:
            retirer_arbre(destination)
            self.stockage.supprimer(fiche.id)
            message = _sans_secrets(exc.stderr or exc, jeton)
            code = _classer_erreur_git(message)
            if branche and code is None:
                code = "git_branche"
            raise ErreurImport(code or "git_reseau",
                               message.strip()[:400]) from exc
        except Exception as exc:                        # pragma: no cover
            retirer_arbre(destination)
            self.stockage.supprimer(fiche.id)
            raise ErreurImport("git_reseau",
                               _sans_secrets(exc, jeton)[:400]) from exc

        # Le sous-dossier .git est inutile pour l'analyse : on l'allège.
        dotgit = destination / ".git"
        if dotgit.exists():
            retirer_arbre(dotgit)
        return fiche


def _nom_depuis_url(url: str) -> str:
    url = _CRED_ICI.sub(r"\1", url)
    nom = url.rstrip("/").rsplit("/", 1)[-1]
    if nom.endswith(".git"):
        nom = nom[:-4]
    return nom or "projet"


def _classer_erreur_git(message: str) -> Optional[str]:
    m = message.lower()
    if any(s in m for s in ("authentication failed", "could not read username",
                            "invalid credentials", "permission denied",
                            "terminal prompts disabled",
                            "cannot prompt", "unable to get password",
                            "could not read password",
                            "http 401", "http 403", "access denied")):
        return "git_auth"
    if any(s in m for s in ("repository not found", "does not exist",
                            "http 404", "not found", "url rejected")):
        return "git_url"
    if any(s in m for s in ("could not resolve", "connection", "timed out",
                            "network", "unable to access")):
        return "git_reseau"
    return None
