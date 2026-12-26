"""Aides partagées par les tests V2 (fabriques de projets/archives/dépôts)."""

import io
import zipfile
from pathlib import Path

SOURCE_APP = '''"""Application d'exemple."""


class Moteur:
    """Le moteur."""

    def demarre(self) -> bool:
        """Démarre."""
        return True
'''

SOURCE_UTILS = '''def aide():
    """Aide."""
    return 42
'''


def ecrire_projet_simple(racine: Path) -> Path:
    """Petit projet plat : app.py + utils.py."""
    racine.mkdir(parents=True, exist_ok=True)
    (racine / "app.py").write_text(SOURCE_APP, encoding="utf-8")
    (racine / "utils.py").write_text(SOURCE_UTILS, encoding="utf-8")
    return racine


def ecrire_projet_src(racine: Path) -> Path:
    """Projet layout ``src/`` : src/monpaquet/{__init__,core}.py + tests/ racine."""
    paquet = racine / "src" / "monpaquet"
    paquet.mkdir(parents=True, exist_ok=True)
    (paquet / "__init__.py").write_text('"""Paquet.' + '"""\n', encoding="utf-8")
    (paquet / "core.py").write_text(SOURCE_APP, encoding="utf-8")
    tests = racine / "tests"
    tests.mkdir(exist_ok=True)
    (tests / "test_core.py").write_text("def test_x():\n    assert True\n",
                                        encoding="utf-8")
    return racine


def zip_en_memoire(entrees: dict, racine_arc: str = None) -> bytes:
    """Construit un .zip en mémoire. ``entrees`` = {nom_dans_larchive: contenu}.

    ``racine_arc`` : préfixe unique simulant « MonProjet-main/… ».
    """
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as z:
        for nom, contenu in entrees.items():
            nom_final = f"{racine_arc}/{nom}" if racine_arc else nom
            z.writestr(nom_final, contenu)
    return tampon.getvalue()


def depot_git_local(dossier: Path, branche: str = None) -> Path:
    """Initialise un vrai dépôt Git local avec un commit (aucun réseau)."""
    from git import Repo, Actor
    dossier = Path(dossier)
    ecrire_projet_simple(dossier)
    repo = Repo.init(dossier, initial_branch="main")
    repo.index.add(["app.py", "utils.py"])
    repo.index.commit("premier commit",
                      author=Actor("PyDocGen Test", "test@example.com"),
                      committer=Actor("PyDocGen Test", "test@example.com"))
    if branche:
        tete = repo.create_head(branche)
        tete.checkout()
        (dossier / "extra.py").write_text("EXTRA = 1\n", encoding="utf-8")
        repo.index.add(["extra.py"])
        repo.index.commit("branche " + branche,
                          author=Actor("PyDocGen Test", "test@example.com"),
                          committer=Actor("PyDocGen Test", "test@example.com"))
    repo.close()
    return dossier
