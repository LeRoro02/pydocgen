"""Parseur de docstrings : formats Google, Sphinx (reStructuredText) et NumPy.

L'objectif est d'enrichir chaque fonction/classe/méthode avec :
    - un résumé (première ligne),
    - une description (bloc de texte libre),
    - une table des paramètres (nom, type déclaré, description),
    - le retour, les exceptions levées, les attributs et les exemples.

Le parseur est purement textuel (aucune dépendance) et tolérant : il ne lgève
jamais d'exception — au pire il retombe sur ``style="texte_brut"``.
"""

from __future__ import annotations

import re
import textwrap
from typing import Dict, List, Optional, Tuple

from .models import DocstringResume, ParamDoc

# En-têtes de sections par style -------------------------------------------------
_GOOGLE_SECTIONS = {
    "args": "params", "arguments": "params", "parameters": "params", "params": "params",
    "returns": "returns", "return": "returns",
    "raises": "raises", "raise": "raises", "errors": "raises",
    "yields": "returns", "yield": "returns",
    "attributes": "attributs", "attribute": "attributs",
    "example": "exemples", "examples": "exemples", "usage": "exemples",
    "note": "note", "notes": "note",
}
_NUMPY_SECTIONS = {
    "parameters": "params", "other parameters": "params", "params": "params",
    "returns": "returns", "yields": "returns", "return": "returns",
    "raises": "raises", "raises exceptions": "raises",
    "attributes": "attributs", "examples": "exemples", "notes": "note",
}

# ":param nom:", ":type nom:", ":returns:", ":rtype:", ":raises Type:" ...
_SPHINX_FIELD = re.compile(
    r"^:(?P<champ>param|type|returns?|rtype|raises?|raise|var|vartype|attribute)"
    r"(?:\s+(?P<arg>[\w.\[\], ]+?))?\s*:\s*(?P<texte>.*)$"
)
# En-tête Google sur une ligne seule : "Args:" / "Returns:" ...
_GOOGLE_HEADER = re.compile(r"^(?P<t>[A-Za-z][A-Za-z .]*[A-Za-z])\s*:\s*$")
# Entrée Google : "nom (Type): description"  ou "nom : description"
_GOOGLE_ENTRY = re.compile(r"^[-*]?\s*\*{0,2}(?P<nom>[\w.*]+)\s*(?:\((?P<type>[^)]*)\))?\s*:\s*(?P<texte>.*)$")
# Séparateur souligné NumPy : "----------"
_NUMPY_DASH = re.compile(r"^-{3,}\s*$")
# Entrée NumPy : "nom : Type"
_NUMPY_ENTRY = re.compile(r"^(?P<nom>\*{0,2}[\w.*]+)\s*:\s*(?P<type>.*)$")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _is_google_header(text: str) -> Optional[str]:
    m = _GOOGLE_HEADER.match(text.strip())
    if m:
        key = m.group("t").strip().lower()
        return _GOOGLE_SECTIONS.get(key)
    return None


def _is_numpy_header(lines: List[str], i: int) -> Optional[str]:
    if i + 1 >= len(lines):
        return None
    cur, nxt = lines[i].strip(), lines[i + 1].strip()
    if cur and _NUMPY_DASH.match(nxt) and len(nxt.split()[0]) >= len(cur):
        return _NUMPY_SECTIONS.get(cur.lower())
    return None


def _is_sphinx_field(line: str) -> bool:
    return bool(_SPHINX_FIELD.match(line.strip()))


def _style(text: str) -> str:
    """Déduit le style de docstring dominant."""
    lignes = text.splitlines()
    if any(_is_sphinx_field(lg) for lg in lignes):
        return "sphinx"
    if any(_is_numpy_header(lignes, i) for i in range(len(lignes))):
        return "numpy"
    if any(_is_google_header(lg) for lg in lignes):
        return "google"
    return "texte_brut"


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# --- Blocs de sections communes -------------------------------------------------
def _collecte_sections(
    lines: List[str], detect
) -> Tuple[List[str], Dict[str, List[str]]]:
    """Découpe la docstring en préambule + sections {type: [lignes...]}."""
    preamble: List[str] = []
    sections: Dict[str, List[str]] = {}
    courant: Optional[str] = None
    i = 0
    while i < len(lines):
        s = detect(lines, i)
        if s:
            courant = s
            sections.setdefault(courant, [])
            saut = 1
            if i + 1 < len(lines) and _NUMPY_DASH.match(lines[i + 1].strip()):
                saut = 2
            i += saut
            continue
        if courant:
            sections[courant].append(lines[i])
        else:
            preamble.append(lines[i])
        i += 1
    return preamble, sections


def _parse_bloc_params(lignes: List[str], style: str) -> Dict[str, ParamDoc]:
    """Extrait une table de paramètres d'un bloc de section."""
    params: Dict[str, ParamDoc] = {}
    courant: Optional[ParamDoc] = None
    indent_entree: Optional[int] = None
    for ligne in lignes:
        if not ligne.strip():
            continue
        ind = _indent(ligne)
        strip = ligne.strip()
        if style == "numpy":
            m = _NUMPY_ENTRY.match(strip) if ind <= 4 else None
        else:
            m = _GOOGLE_ENTRY.match(strip)
        if m and (indent_entree is None or ind <= indent_entree + 1 or style == "numpy"):
            nom = m.group("nom").lstrip("*") or m.group("nom")
            courant = ParamDoc(nom=nom, type=_clean(m.group("type") or ""))
            params[nom] = courant
            if m.groupdict().get("texte"):
                courant.texte = _clean(m.group("texte"))
            indent_entree = ind
        elif courant is not None:
            courant.texte = _clean(courant.texte + " " + strip)
    return params


def _parse_sphinx(text: str, r: DocstringResume) -> DocstringResume:
    bloc = []
    for ligne in text.splitlines():
        strip = ligne.strip()
        if _is_sphinx_field(ligne):
            _draine_sphinx(bloc, r)
            bloc = [ligne]
        elif bloc and not strip:
            bloc.append(ligne)
        elif bloc and _indent(ligne) >= 2 and not strip.startswith(":"):
            bloc.append(ligne)
        elif bloc and strip:
            # continuation directe d'un champ
            bloc[-1] = bloc[-1] + " " + strip
        else:
            if not strip and not r.description and not r.resume:
                continue
            if not r.resume and strip:
                r.resume = strip
            else:
                bloc_desc = strip
                if bloc_desc:
                    r.description = _clean(r.description + "\n" + bloc_desc)
    _draine_sphinx(bloc, r)
    return r


def _draine_sphinx(bloc: List[str], r: DocstringResume) -> None:
    if not bloc:
        return
    champ_ligne = bloc[0].strip()
    m = _SPHINX_FIELD.match(champ_ligne)
    if not m:
        return
    champ = m.group("champ")
    arg = (m.group("arg") or "").strip()
    texte = _clean(" ".join([m.group("texte") or ""] + [b.strip() for b in bloc[1:]]))
    if champ in ("param", "var"):
        r.params[arg] = ParamDoc(nom=arg, texte=texte)
    elif champ in ("type", "vartype"):
        p = r.params.setdefault(arg, ParamDoc(nom=arg))
        p.type = _clean((p.type + " " + texte))
    elif champ in ("returns", "return"):
        r.returns = ParamDoc(nom="retour", texte=texte) if not r.returns else ParamDoc(
            nom="retour", type=r.returns.type, texte=_clean(r.returns.texte + " " + texte))
    elif champ == "rtype":
        r.returns = r.returns or ParamDoc(nom="retour")
        r.returns.type = _clean(texte)
    elif champ in ("raises", "raise"):
        r.raises.append(ParamDoc(nom=arg, type=arg, texte=texte))
    elif champ == "attribute":
        r.attributs[arg] = ParamDoc(nom=arg, texte=texte)


def _parse_sections(text: str, r: DocstringResume, detect, style: str) -> DocstringResume:
    lignes = text.splitlines()
    preamble, sections = _collecte_sections(lignes, detect)
    # Préambule : résumé + description libre
    pre_texte = [lg.strip() for lg in preamble if lg.strip()]
    if pre_texte:
        r.resume = pre_texte[0]
        r.description = _clean(" ".join(pre_texte[1:]))
    if "params" in sections:
        r.params.update(_parse_bloc_params(sections["params"], style))
    if "returns" in sections:
        bloc = [lg for lg in sections["returns"] if lg.strip()]
        if bloc:
            first = _clean(bloc[0])
            gm = re.match(r"^(?P<type>[A-Za-z_][\w.\[\],]*)\s*:\s+(?P<texte>\S.*)$", first)
            if style == "google" and gm:
                r.returns = ParamDoc(nom="retour", type=gm.group("type"), texte=_clean(gm.group("texte")))
            elif style == "numpy":
                nm = _NUMPY_ENTRY.match(first)
                reste = _clean(" ".join(lg.strip() for lg in bloc[1:]))
                if nm:
                    r.returns = ParamDoc(nom="retour", type=_clean(nm.group("type")),
                                         texte=reste)
                else:
                    r.returns = ParamDoc(nom="retour", type=first, texte=reste)
            else:
                r.returns = ParamDoc(nom="retour", texte=_clean(" ".join(lg.strip() for lg in bloc)))
    if "raises" in sections:
        for nom, p in _parse_bloc_params(sections["raises"], style).items():
            p.type = p.type or nom
            r.raises.append(p)
    if "attributs" in sections:
        r.attributs.update(_parse_bloc_params(sections["attributs"], style))
    if "exemples" in sections:
        bloc = "\n".join(sections["exemples"]).strip("\n")
        if bloc.strip():
            r.exemples.append(bloc)
    return r


def parse(doc: Optional[str]) -> DocstringResume:
    """Analyse une docstring brute. Ne lgève jamais d'exception."""
    if doc is None or not doc.strip():
        return DocstringResume.vide()
    texte = doc.expandtabs().strip("\n")
    # dé-indentation : on préserve l'indentation RELATIVE (indispensable pour
    # distinguer une entrée de paramètre de sa ligne de continuation)
    premier, _, reste = texte.partition("\n")
    if reste:
        texte = premier + "\n" + textwrap.dedent(reste)
    style = _style(texte)
    r = DocstringResume(brute=doc, style=style)
    try:
        if style == "sphinx":
            _parse_sphinx(texte, r)
        elif style == "numpy":
            _parse_sections(texte, r, _is_numpy_header, "numpy")
        elif style == "google":
            _parse_sections(texte, r, lambda ls, i: _is_google_header(ls[i]), "google")
        else:  # texte_brut
            lignes = [lg.strip() for lg in texte.splitlines() if lg.strip()]
            if lignes:
                r.resume = lignes[0]
                r.description = _clean(" ".join(lignes[1:]))
    except Exception:  # tolérance maximale — ne casse jamais l'analyse
        if not r.resume:
            r.resume = texte.splitlines()[0].strip() if texte.strip() else ""
        r.style = style if r.style == "aucun" else r.style
    return r
