"""Moteur documentaire V4 — ``docgen``.

Transforme le modèle JSON produit par l'analyseur en un **document de
conception** autonome (HTML à soi tout seul, imprimable en A4) :

* page de garde (projet, dates, périmètre analysé) ;
* plan automatique, puis module par module : docstring, fonctions, classes,
  méthodes avec signatures et résumés de docstrings ;
* diagrammes déjà générés (classes, cas d'utilisation) intégrés en SVG inline ;
* mesures de santé (V4) : documentation, complexité, points chauds, couplage ;
* points d'entrée détectés et cas d'utilisation reconstitués (V3.5) ;
* annexe méthode et limites assumées.

Règles de prudence :
* tout texte venant du projet analysé est **échappé** (le document ne peut
  pas être un vecteur d'injection HTML) ;
* les SVG intégrés sont ceux produits par PlantUML par nos soins, pas des
  fichiers téléchargés par des tiers ;
* le PDF est un **bonus** : si la bibliothèque de rendu (WeasyPrint + Pango)
  est absente — cas d'une installation Windows sans PaQI système — on sert le
  HTML et le motif est dit, jamais une exception technique au client.
"""

from __future__ import annotations

import datetime as _dt
import html
import re
from typing import Any, Dict, List, Optional

from . import __version__

# ---------------------------------------------------------------------------
# Utilitaires
# ---------------------------------------------------------------------------


def _esc(x: Any) -> str:
    return html.escape(str(x if x is not None else ""), quote=True)


def _resume(doc: Dict[str, Any]) -> str:
    d = doc or {}
    return d.get("resume") or d.get("brute") or ""


def _signature(func: Dict[str, Any]) -> str:
    parts: List[str] = []
    for p in func.get("params", []):
        s = p.get("nom", "")
        if p.get("annotation"):
            s += f": {p['annotation']}"
        if p.get("defaut"):
            s += f" = {p['defaut']}"
        parts.append(s)
    sig = f"{func.get('nom', '')}({', '.join(parts)})"
    if func.get("retour"):
        sig += f" → {func['retour']}"
    return sig


def _pdf_disponible() -> bool:
    try:
        import weasyprint  # noqa: F401
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Gabarit HTML
# ---------------------------------------------------------------------------

_CSS = """
@page { size: A4; margin: 18mm 16mm; }
body { font-family: Georgia, 'Times New Roman', serif; color: #1a202c;
       line-height: 1.45; margin: 0; }
.cover { text-align: center; padding-top: 30vh; page-break-after: always; }
.cover h1 { font-size: 2.4rem; margin-bottom: .2rem; }
.cover .sub { color: #4a5568; font-size: 1.05rem; }
.cover .meta { margin-top: 3rem; color: #718096; font-size: .9rem; }
h1 { font-size: 1.5rem; border-bottom: 2px solid #2b6cb0; padding-bottom: .2rem;
     page-break-before: always; }
h1.premier { page-break-before: avoid; }
h2 { font-size: 1.15rem; margin-top: 1.4rem; color: #2c5282; }
h3 { font-size: 1rem; margin-bottom: .2rem; }
table { border-collapse: collapse; width: 100%; font-size: .85rem;
        margin: .4rem 0 1rem; }
th, td { border: 1px solid #cbd5e0; padding: .28rem .5rem; text-align: left;
         vertical-align: top; }
th { background: #edf2f7; }
code, .sig { font-family: Consolas, monospace; font-size: .85em; }
.doc { color: #4a5568; font-style: italic; }
.alerte { color: #c0392b; font-weight: 700; }
figure { page-break-inside: avoid; text-align: center; margin: 1rem 0; }
figure svg { max-width: 100%; height: auto; }
figcaption { color: #718096; font-size: .85rem; }
.note { background: #f7fafc; border-left: 3px solid #2b6cb0; padding: .5rem .8rem;
        font-size: .9rem; color: #2d3748; }
ul.toc { list-style: none; padding-left: 0; }
"""

_TOIT = ("<!DOCTYPE html><html lang='fr'><head><meta charset='utf-8'>"
         f"<meta name='generator' content='PyDocGen {_esc(__version__)}'>"
         "<title>Documentation — {titre}</title><style>{css}</style></head><body>")


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------

def _sec_page_garde(projet: Dict[str, Any], stats: Dict[str, Any],
                    analyse: Dict[str, Any]) -> str:
    date = _dt.datetime.now().strftime("%d/%m/%Y %H:%M")
    return (
        "<div class='cover'>"
        f"<h1>{_esc(projet.get('nom'))}</h1>"
        "<div class='sub'>Documentation technique générée par analyse statique</div>"
        "<div class='meta'>"
        f"Générée le {date} par <b>PyDocGen {__version__}</b><br>"
        f"{stats.get('modules', 0)} modules · {stats.get('classes', 0)} classes · "
        f"{stats.get('methodes', 0)} méthodes · {stats.get('fonctions', 0)} fonctions<br>"
        f"Source : {_esc(projet.get('racine') or 'dépôt importé')} — "
        "code <b>jamais exécuté</b> (analyse <code>ast</code>, lecture seule)"
        "</div></div>"
        "<h1 class='premier'>Sommaire</h1><ul class='toc'>"
        "<li><a href='#structure'>1. Structure du projet</a></li>"
        "<li><a href='#relations'>2. Relations entre classes</a></li>"
        "<li><a href='#diagrammes'>3. Diagrammes</a></li>"
        "<li><a href='#entrees'>4. Points d'entrée et cas d'utilisation</a></li>"
        "<li><a href='#mesures'>5. Mesures et points chauds</a></li>"
        "<li><a href='#comparaison'>6. Changements depuis l'analyse précédente</a></li>"
        "<li><a href='#annexe'>Annexe — méthode et limites</a></li></ul>")


def _sec_structure(modele: Dict[str, Any]) -> str:
    out = ["<h1 id='structure'>1. Structure du projet</h1>"]
    for mod in modele.get("modules", []):
        out.append("<h2>"
                   f"<code>{_esc(mod.get('nom'))}</code> "
                   f"<span class='doc'>({_esc(mod.get('chemin'))} · "
                   f"{mod.get('lignes_code', mod.get('nb_lignes', 0))} lignes de code)</span></h2>")
        docsum = _resume(mod.get("docstring") or {})
        if docsum:
            out.append(f"<p class='doc'>{_esc(docsum)}</p>")
        lignes = []
        for f in mod.get("fonctions", []):
            lignes.append(
                f"<tr><td><span class='sig'>{_esc(_signature(f))}</span></td>"
                f"<td>fonction</td><td>{_esc(_resume(f.get('docstring') or {}))}</td></tr>")
        for c in mod.get("classes", []):
            lignes.append(
                f"<tr><td><b>{_esc(c.get('nom'))}</b></td><td>classe</td>"
                f"<td>{_esc(_resume(c.get('docstring') or {}))}"
                + (f" <span class='doc'>(hérite de {', '.join(_esc(b) for b in c.get('bases', []))})</span>"
                   if c.get("bases") else "") + "</td></tr>")
            for m in c.get("methodes", []):
                lignes.append(
                    f"<tr><td style='padding-left:1.6rem'>"
                    f"<span class='sig'>{_esc(_signature(m))}</span></td>"
                    f"<td>méthode</td><td>{_esc(_resume(m.get('docstring') or {}))}</td></tr>")
        if lignes:
            out.append("<table><thead><tr><th>Signature</th><th>Nature</th>"
                       "<th>Résumé</th></tr></thead><tbody>" + "".join(lignes)
                       + "</tbody></table>")
        else:
            out.append("<p class='doc'>(module sans fonctions ni classes déclarées)</p>")
    return "".join(out)


def _sec_relations(modele: Dict[str, Any]) -> str:
    rels = modele.get("relations", [])
    out = ["<h1 id='relations'>2. Relations entre classes</h1>"]
    if not rels:
        out.append("<p class='doc'>Aucune relation déductible statiquement "
                   "(héritage, attribut typé, instanciation dans une méthode).</p>")
        return "".join(out)
    out.append("<table><thead><tr><th>Source</th><th>Relation</th>"
               "<th>Cible</th><th>Détail</th></tr></thead><tbody>")
    for r in rels:
        out.append(f"<tr><td><code>{_esc(r.get('source'))}</code></td>"
                   f"<td>{_esc(r.get('type'))}</td>"
                   f"<td><code>{_esc(r.get('cible'))}</code></td>"
                   f"<td>{_esc(r.get('detail', ''))}</td></tr>")
    out.append("</tbody></table>")
    return "".join(out)


def _sec_diagrammes(svg_classes: Optional[str], svg_cas: Optional[str]) -> str:
    out = ["<h1 id='diagrammes'>3. Diagrammes</h1>"]
    if svg_classes:
        out.append("<figure>" + svg_classes +
                   "<figcaption>Diagramme de classes (PlantUML)</figcaption></figure>")
    if svg_cas:
        out.append("<figure>" + svg_cas +
                   "<figcaption>Cas d'utilisation reconstitués (PlantUML)</figcaption></figure>")
    if not svg_classes and not svg_cas:
        out.append("<p class='note'>Aucun diagramme généré pour ce projet : "
                   "lancez « Diagramme de classes » ou « Cas d'utilisation » "
                   "puis régénérez ce document pour les intégrer.</p>")
    return "".join(out)


def _sec_entrees(cas: Optional[List[Dict[str, Any]]]) -> str:
    out = ["<h1 id='entrees'>4. Points d'entrée et cas d'utilisation</h1>"]
    if not cas:
        out.append("<p class='note'>Cas d'utilisation non générés pour ce projet.</p>")
        return "".join(out)
    cas_liste = list(cas or [])
    if not cas_liste:
        out.append("<p>Aucun point d'entrée détecté (pas de routes HTTP, "
                   "commande CLI ni exécution principale repérables).</p>")
        return "".join(out)
    out.append("<p class='note'>Reconstitués <b>statiquement</b> depuis les "
               "points d'entrée (routes, CLI, <code>__main__</code>) : "
               "à valider par l'analyste.</p>")
    out.append("<table><thead><tr><th>Cas</th><th>Acteur</th>"
               "<th>Origine</th></tr></thead><tbody>")
    for c in cas_liste:
        out.append(f"<tr><td>{_esc(c.get('libelle'))}</td><td>{_esc(c.get('acteur'))}</td>"
                   f"<td><code>{_esc(c.get('source', ''))}</code></td></tr>")
    out.append("</tbody></table>")
    return "".join(out)


def _sec_mesures(sante: Optional[Dict[str, Any]]) -> str:
    out = ["<h1 id='mesures'>5. Mesures et points chauds</h1>"]
    if not sante:
        out.append("<p class='note'>Mesures indisponibles (modèle antérieur à la V4) "
                   "— relancez l'analyse.</p>")
        return "".join(out)
    doc, cx, taille = sante["documentation"], sante["complexite"], sante["taille"]

    def pct(d):
        return "—" if d.get("pourcentage") is None else f"{d['pourcentage']} %"
    out.append(f"<p><b>{taille['lignes_code']}</b> lignes de code "
               f"(hors blanc/commentaires) sur <b>{taille['modules']}</b> modules ; "
               f"complexité cyclomatique moyenne <b>{cx['moyenne']}</b>, "
               f"maximum <b>{cx['maximum']}</b> "
               f"(seuil de vigilance usuel : {cx['seuil_vigilance']}, "
               f"{cx['au_dessus_du_seuil']} entité(s) au-dessus).</p>")
    out.append("<h2>Part documentée (docstring présente)</h2><table><thead><tr>"
               "<th>Modules</th><th>Classes</th><th>Méthodes</th><th>Fonctions</th>"
               "</tr></thead><tbody><tr>"
               + "".join(f"<td>{pct(doc[k])} ({doc[k]['documentes']}/{doc[k]['total']})</td>"
                         for k in ("modules", "classes", "methodes", "fonctions"))
               + "</tr></tbody></table>")
    if sante["points_chauds"]:
        out.append("<h2>Points chauds</h2><table><thead><tr><th>Entité</th>"
                   "<th>Type</th><th>Complexité</th><th>Lignes</th><th>Doc</th>"
                   "</tr></thead><tbody>")
        for p in sante["points_chauds"]:
            alerte = " class='alerte'" if p["complexite"] > cx["seuil_vigilance"] else ""
            out.append(f"<tr><td><code>{_esc(p['nom'])}</code></td><td>{_esc(p['type'])}</td>"
                       f"<td{alerte}>{p['complexite']}</td><td>{p['nb_lignes']}</td>"
                       f"<td>{'oui' if p['documentee'] else 'non'}</td></tr>")
        out.append("</tbody></table>")
    if sante["couplage_interne"]["suspects"]:
        out.append("<h2>Couplage interne élevé</h2>"
                   f"<p class='doc'>{_esc(sante['couplage_interne']['note'])}</p>"
                   "<table><thead><tr><th>Module</th><th>Importé par (fan-in)</th>"
                   "<th>Importe (fan-out)</th></tr></thead><tbody>")
        for d in sante["couplage_interne"]["suspects"]:
            out.append(f"<tr><td><code>{_esc(d['module'])}</code></td>"
                       f"<td>{d['fan_in']}</td><td>{d['fan_out']}</td></tr>")
        out.append("</tbody></table>")
    return "".join(out)


def _sec_comparaison(comp: Optional[Dict[str, Any]]) -> str:
    out = ["<h1 id='comparaison'>6. Changements depuis l'analyse précédente</h1>"]
    if not comp:
        out.append("<p class='note'>Première analyse de ce projet, ou comparaison "
                   "non demandée.</p>")
        return "".join(out)
    out.append(f"<p>Entre {_esc(comp['de']['analyse_id'])} ({_esc(comp['de']['date'])}) et "
               f"{_esc(comp['a']['analyse_id'])} ({_esc(comp['a']['date'])}) :</p>")
    titres = {"ajoutes": "Ajouts", "retires": "Suppressions", "modifies": "Modifications"}
    for cle, titre in titres.items():
        items = comp.get(cle, [])
        out.append(f"<h2>{titre} ({len(items)})</h2>")
        if items:
            out.append("<ul>" + "".join(f"<li><code>{_esc(i)}</code></li>"
                                        for i in items[:200]) + "</ul>")
        else:
            out.append("<p class='doc'>(aucun)</p>")
    return "".join(out)


def _sec_annexe(modele: Dict[str, Any]) -> str:
    erreurs = modele.get("erreurs", [])
    out = ["<h1 id='annexe'>Annexe — méthode et limites</h1>",
           "<p>Ce document est produit par <b>PyDocGen</b> : analyse "
           "<i>statique</i> du code (<code>ast</code> Python), sans import ni "
           "exécution du projet analysé. Les signatures, héritages et relations "
           "sont <i>déduits</i> ; les cas d'utilisation sont <i>reconstitués</i> "
           "depuis les points d'entrée et restent à valider.</p>",
           "<p><b>Limites assumées</b> : le code très dynamique (métaclasses, "
           "injections, import conditionnels) peut échapper aux relations "
           "déduites ; les mesures de complexité suivent McCabe (1976) ; les "
           "diagrammes au-delà d'environ 300 classes doivent être filtrés par "
           "paquet pour rester lisibles.</p>"]
    if erreurs:
        out.append(f"<p><b>{len(erreurs)}</b> fichier(s) non analysable(s) : </p><ul>")
        for e in erreurs[:50]:
            out.append(f"<li><code>{_esc(e.get('chemin'))}</code> — {_esc(e.get('message'))}</li>")
        out.append("</ul>")
    return "".join(out)


# ---------------------------------------------------------------------------
# Assemblage + PDF
# ---------------------------------------------------------------------------

def construire_html(modele: Dict[str, Any], *,
                svg_classes: Optional[str] = None,
                svg_cas: Optional[str] = None,
                cas: Optional[List[Dict[str, Any]]] = None,
                    comparaison: Optional[Dict[str, Any]] = None) -> str:
    """Document HTML complet et autonome (un seul fichier, imprimable A4).

    Les entrées sont des dictionnaires déjà désérialisés (modèle) ou des
    chaînes (SVG). ``cas`` : payload de ``cas_utilisation`` ; ``comparaison`` :
    résultat de ``comparateur.comparer`` (peut être None).
    """
    stats = modele.get("stats", {})
    corps = "".join([
        _sec_page_garde(modele.get("projet", {"nom": "?"}), stats,
                        modele.get("analyse", {})),
        _sec_structure(modele),
        _sec_relations(modele),
        _sec_diagrammes(svg_classes, svg_cas),
        _sec_entrees(cas),
        _sec_mesures(modele.get("sante")),
        _sec_comparaison(comparaison),
        _sec_annexe(modele),
    ])
    return _TOIT.format(titre=_esc(modele.get("projet", {}).get("nom", "?")),
                        css=_CSS) + corps + "</body></html>"


def construire_pdf(html_texte: str):
    """HTML → PDF (WeasyPrint). Retourne ``bytes`` ou ``None`` si l'engine
    d'impression est indisponible (Windows sans Pango, install minimale) :
    l'appelant sert alors le HTML avec un motif clair — jamais d'exception."""
    try:
        from weasyprint import HTML
    except Exception:
        return None
    try:
        return HTML(string=html_texte).write_pdf()
    except Exception:
        return None
