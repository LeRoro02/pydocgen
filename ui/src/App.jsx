import React, { useCallback, useEffect, useRef, useState } from 'react'
import { zipSync } from 'fflate'

const API = '/api'

/* ---------- utilitaires API ---------- */
async function api(path, options = {}) {
  const rep = await fetch(API + path, options)
  if (rep.status === 204) return null
  let corps = null
  try { corps = await rep.json() } catch { /* réponses sans corps */ }
  if (!rep.ok) {
    const d = corps?.detail ?? {}
    const err = new Error(d.message || `Erreur HTTP ${rep.status}`)
    err.code = d.code || `http_${rep.status}`
    err.statut = d.statut
    throw err
  }
  return corps
}

const STATUTS = {
  EN_ATTENTE: 'attente', EN_COURS: 'cours',
  'TERMINÉE': 'ok', 'ÉCHOUÉE': 'ko',
}
const Badge = ({ statut }) =>
  statut ? <span className={`badge ${STATUTS[statut] || 'attente'}`}>{statut}</span>
         : <span className="badge attente">AUCUNE</span>

/* ---------- compression côté navigateur (onglet « Dossier local ») ----------
   Le serveur Docker ne voit pas le disque du poste : plutôt qu'un chemin
   invisible, on lit les fichiers choisis dans le navigateur, on écarte les
   dossiers de bruit (.git, node_modules, caches…) et les fichiers cachés
   (.env et secrets ne partent JAMAIS), puis on poste l'archive par le même
   canal que l'onglet « Archive ZIP » — protections serveur (zip-slip,
   zip-bombe) identiques. Les plafonds client restent sous ceux du serveur
   (200 Mo / 20 000 entrées). */
const EXCLUS = new Set(['.git', '.svn', '.hg', 'node_modules', '__pycache__',
  '.venv', 'venv', '.idea', '.vscode', '.tox', 'dist', 'build',
  '.pytest_cache', '.mypy_cache', '.ruff_cache'])
const FICHIER_TROP_GROS = 5 * 1024 * 1024        // 5 Mo par fichier
const TOTAL_MAX = 150 * 1024 * 1024              // 150 Mo après filtrage
const FICHIERS_MAX = 8000

async function zipDossier(fichiers) {
  const entrees = {}
  let total = 0, vus = 0, py = 0
  for (const f of fichiers) {
    const rel = f.webkitRelativePath || f.name
    const parts = rel.split('/')
    if (parts.some(p => EXCLUS.has(p) || p.endsWith('.egg-info'))) continue
    if (parts.some(p => p.startsWith('.'))) continue       // cachés = secrets potentiels
    if (f.size > FICHIER_TROP_GROS) continue
    total += f.size
    if (++vus > FICHIERS_MAX)
      throw new Error('Trop de fichiers dans ce dossier (> 8 000 après filtrage).')
    if (total > TOTAL_MAX)
      throw new Error('Dossier trop volumineux : plus de 150 Mo après filtrage.')
    if (/\.py[w]?$/i.test(f.name)) py++
    entrees[rel] = new Uint8Array(await f.arrayBuffer())
  }
  if (!py)
    throw new Error('Aucun fichier .py trouvé dans la sélection '
      + '(dossiers ignorés : .git, node_modules, __pycache__, fichiers cachés…).')
  return zipSync(entrees, { level: 6 })
}

/* ---------- import d'un projet ---------- */
function FormulaireImport({ onImporte }) {
  const [onglet, setOnglet] = useState('git')
  const [url, setUrl] = useState('')
  const [branche, setBranche] = useState('')
  const [jeton, setJeton] = useState('')       // jamais persisté : un seul POST
  const [chemin, setChemin] = useState('')
  const [dossierPoste, setDossierPoste] = useState(null)
  const [phase, setPhase] = useState('')
  const [fichier, setFichier] = useState(null)
  const [nom, setNom] = useState('')
  const [enCours, setEnCours] = useState(false)
  const [erreur, setErreur] = useState(null)

  const envoyer = async () => {
    setEnCours(true); setErreur(null)
    try {
      let r
      if (onglet === 'git') {
        r = await api('/projets', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            source: 'git', url,
            ...(branche ? { branche } : {}),
            ...(jeton ? { jeton } : {}),
            ...(nom ? { nom } : {}),
          }),
        })
      } else if (onglet === 'zip') {
        if (!fichier) throw new Error('Choisissez un fichier .zip.')
        const fd = new FormData()
        fd.append('dossier', fichier)
        if (nom) fd.append('nom', nom)
        r = await api('/projets/zip', { method: 'POST', body: fd })
      } else if (dossierPoste && dossierPoste.length) {
        // Mode recommandé : le dossier vient du POSTE, zippé ICI dans le navigateur.
        const fichiers = [...dossierPoste]
        const racine = (fichiers[0].webkitRelativePath || fichiers[0].name).split('/')[0] || 'projet'
        setPhase('Compression du dossier…')
        const archive = await zipDossier(fichiers)
        setPhase('Envoi de l\'archive…')
        const fd = new FormData()
        fd.append('dossier', new File([archive], `${racine}.zip`, { type: 'application/zip' }))
        if (nom) fd.append('nom', nom)
        r = await api('/projets/zip', { method: 'POST', body: fd })
      } else {
        if (!chemin)
          throw new Error('Choisissez un dossier de votre poste, ou saisissez un chemin visible par le serveur.')
        r = await api('/projets', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ source: 'dossier', chemin, ...(nom ? { nom } : {}) }),
        })
      }
      setUrl(''); setJeton(''); setChemin(''); setFichier(null); setNom('')
      setDossierPoste(null); setPhase('')
      onImporte(r)
    } catch (e) { setErreur(e.message) } finally { setEnCours(false) }
  }

  return (
    <section className="carte">
      <h2>Importer un projet</h2>
      <div className="onglets">
        {[['git', 'Dépôt Git'], ['zip', 'Archive ZIP'], ['dossier', 'Dossier local']].map(
          ([cle, lib]) => (
            <button key={cle}
                    className={onglet === cle ? 'onglet actif' : 'onglet'}
                    onClick={() => setOnglet(cle)}>{lib}</button>
          ))}
      </div>

      {onglet === 'git' && <>
        <label>URL du dépôt (https…)
          <input value={url} onChange={(e) => setUrl(e.target.value)}
                 placeholder="https://github.com/pallets/click.git" />
        </label>
        <div className="ligne2">
          <label>Branche (optionnelle)
            <input value={branche} onChange={(e) => setBranche(e.target.value)}
                   placeholder="défaut" />
          </label>
          <label>Jeton privé (optionnel, jamais stocké)
            <input type="password" value={jeton} autoComplete="off"
                   onChange={(e) => setJeton(e.target.value)} />
          </label>
        </div>
      </>}
      {onglet === 'zip' && (
        <label>Archive .zip du projet
          <input type="file" accept=".zip"
                 onChange={(e) => setFichier(e.target.files?.[0] ?? null)} />
        </label>
      )}
      {onglet === 'dossier' && <>
        <label>Dossier du projet sur VOTRE poste (recommandé)
          <input type="file" webkitdirectory="" directory=""
                 onChange={(e) => setDossierPoste(e.target.files?.length ? e.target.files : null)} />
        </label>
        {dossierPoste && dossierPoste.length > 0 && (
          <p className="note">📁 « {(dossierPoste[0].webkitRelativePath || dossierPoste[0].name).split('/')[0]} » —
            {dossierPoste.length} fichier(s), {Math.round([...dossierPoste].reduce((s, f) => s + f.size, 0) / 1024)} Ko lu(s).
            Il sera <b>compressé dans votre navigateur</b> puis analysé comme une archive
            ZIP : le serveur ne voit jamais vos chemins, et les fichiers cachés
            (<code>.env</code>, <code>.git</code>…) ne partent pas.</p>
        )}
        <details>
          <summary>Avancé : chemin visible par le serveur uniquement</summary>
          <label>Chemin du dossier (visible par le serveur uniquement)
            <input value={chemin} onChange={(e) => setChemin(e.target.value)}
                   placeholder="/chemin/ou/C:\\chemin\\vers\\le\\projet" />
          </label>
          <p className="note">⚠ Ce chemin doit exister <b>sur la machine du
          serveur</b>. Avec la pile Docker, le serveur est un conteneur qui ne
          voit pas votre disque. Ce mode fonctionne avec <code>pydocgen serve
          --mode local</code> lancé sur ce PC.</p>
        </details>
      </>}
      <label>Nom affiché (optionnel)
        <input value={nom} onChange={(e) => setNom(e.target.value)} />
      </label>
      <button className="principal" disabled={enCours} onClick={envoyer}>
        {enCours ? (phase || 'Import en cours…') : 'Importer et analyser'}
      </button>
      {erreur && <p className="erreur">⚠ {erreur}</p>}
    </section>
  )
}

/* ---------- rendu du diagramme UML ---------- */
function PanneauUml({ projet }) {
  const [paquet, setPaquet] = useState('')
  const [detail, setDetail] = useState('complet')
  const [rendu, setRendu] = useState(null)
  const [svg, setSvg] = useState(null)
  const [puml, setPuml] = useState(null)
  const [message, setMessage] = useState(null)
  const [enCours, setEnCours] = useState(false)
  const minuteur = useRef(null)

  const suivre = useCallback(async (id) => {
    const r = await api(`/rendus/${id}`)
    setRendu(r)
    if (r.statut === 'TERMINÉE' || r.statut === 'ÉCHOUÉE') {
      setEnCours(false)
      if (r.statut === 'TERMINÉE') {
        const base = `/projets/${projet.id}/uml/${r.id}/contenu`
        try {                                   // contenu brut : fetch direct
          const rp = await fetch(API + `${base}?format=puml`)
          if (rp.ok) setPuml(await rp.text())
        } catch { /* hors-ligne */ }
        try {
          const t = await fetch(API + `${base}?format=svg`)
          if (t.ok) setSvg(await t.text())
        } catch { /* pas de svg : repli .puml déjà chargé */ }
      } else setMessage(r.message_erreur || 'Le rendu a échoué.')
      return
    }
    minuteur.current = setTimeout(() => suivre(id), 700)
  }, [projet.id])

  useEffect(() => () => clearTimeout(minuteur.current), [])

  useEffect(() => {                       // au changement de projet : dernier rendu
    setRendu(null); setSvg(null); setPuml(null); setMessage(null)
    api(`/projets/${projet.id}/uml`).then((r) => {
      setRendu(r)
      if (r.statut === 'TERMINÉE') suivre(r.id)
    }).catch(() => { /* aucun rendu : normal */ })
  }, [projet.id, suivre])

  const lancer = async () => {
    setEnCours(true); setMessage(null); setSvg(null); setPuml(null)
    try {
      const r = await api(`/projets/${projet.id}/uml`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ...(paquet ? { paquet } : {}),
          detail,
        }),
      })
      suivre(r.rendu_id)
    } catch (e) { setMessage(e.message); setEnCours(false) }
  }

  const analyserOk = projet.analyse?.statut === 'TERMINÉE'
  return (
    <section className="carte">
      <h2>Diagramme de classes UML</h2>
      <div className="ligne2">
        <label>Préfixe de paquet (optionnel)
          <input value={paquet} onChange={(e) => setPaquet(e.target.value)}
                 placeholder="ex. click" />
        </label>
        <label>Niveau de détail
          <select value={detail} onChange={(e) => setDetail(e.target.value)}>
            <option value="complet">complet (attributs + méthodes)</option>
            <option value="synthetique">synthétique (attributs seuls)</option>
          </select>
        </label>
      </div>
      <button className="principal" disabled={!analyserOk || enCours}
              onClick={lancer}>
        {enCours ? 'Rendu en cours…' : 'Générer le diagramme'}
      </button>
      {!analyserOk && <p className="note">Analyse TERMINÉE requise.</p>}
      {rendu && <p className="note">Rendu <code>{rendu.id}</code> <Badge statut={rendu.statut} />
        {rendu.moteur && <> — moteur <code>{rendu.moteur}</code></>}</p>}
      {message && <p className="erreur">⚠ {message}</p>}

      {svg && <div className="diagramme" dangerouslySetInnerHTML={{ __html: svg }} />}
      {puml !== null && !svg && (
        <details className="source" open>
          <summary>PlantUML (SVG indisponible — Java absent du moteur de rendu)</summary>
          <pre>{puml}</pre>
        </details>
      )}
      {rendu?.statut === 'TERMINÉE' && (
        <div className="actions">
          <a href={`${API}/projets/${projet.id}/uml/${rendu.id}/contenu?format=svg`}
             download={`${projet.nom}.svg`}>Télécharger le SVG</a>
          <a href={`${API}/projets/${projet.id}/uml/${rendu.id}/contenu?format=puml`}
             download={`${projet.nom}.puml`}>Télécharger le .puml</a>
        </div>
      )}
    </section>
  )
}

/* ---------- rendu des CAS D'UTILISATION (V3.5 — pipeline séparé) ------- */
function PanneauCas({ projet }) {
  const [paquet, setPaquet] = useState('')
  const [rendu, setRendu] = useState(null)
  const [svg, setSvg] = useState(null)
  const [puml, setPuml] = useState(null)
  const [message, setMessage] = useState(null)
  const [enCours, setEnCours] = useState(false)

  async function suivre(id) {
    const r = await api(`/rendus/${id}`)
    setRendu(r)
    if (r.statut === 'TERMINÉE') {
      const base = `/projets/${projet.id}/cas/${r.id}/contenu`
      try {
        const rp = await fetch(API + `${base}?format=puml`)
        if (rp.ok) setPuml(await rp.text())
        const rs = await fetch(API + `${base}?format=svg`)
        if (rs.ok) { setSvg(await rs.text()); setPuml(null) }
      } catch { /* repli .puml déjà chargé */ }
      setEnCours(false)
    } else if (r.statut === 'ÉCHOUÉE') {
      setMessage(r.message_erreur || 'Le rendu a échoué.')
      setEnCours(false)
    } else {
      setTimeout(() => suivre(id), 1200)
    }
  }

  useEffect(() => {                       // au changement de projet : dernier cas
    setRendu(null); setSvg(null); setPuml(null); setMessage(null)
    api(`/projets/${projet.id}/cas`).then((r) => {
      if (r?.id) { setRendu(r); if (r.statut === 'TERMINÉE') suivre(r.id) }
    }).catch(() => { /* aucun rendu : normal */ })
  }, [projet.id])

  async function lancer() {
    setEnCours(true); setMessage(null); setSvg(null); setPuml(null)
    try {
      const r = await api(`/projets/${projet.id}/cas`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(paquet ? { paquet } : {}),
      })
      suivre(r.rendu_id)
    } catch (e) { setMessage(String(e.message || e)); setEnCours(false) }
  }

  const analyserOk = projet.analyse?.statut === 'TERMINÉE'
  return (
    <section className="carte">
      <h2>Cas d'utilisation</h2>
      <p className="note">
        Reconstitués automatiquement depuis les points d'entrée détectés par
        l'analyse statique (routes HTTP, commandes CLI, points d'exécution).
        À valider par l'analyste : un vrai diagramme de cas d'utilisation se
        converse avec le cahier des charges. Génération indépendante du
        diagramme de classes (service et file distincts).
      </p>
      <div className="ligne2">
        <label>Préfixe de paquet (optionnel)
          <input value={paquet} onChange={(e) => setPaquet(e.target.value)}
                 placeholder="ex. boutique" />
        </label>
      </div>
      <button className="principal" disabled={!analyserOk || enCours}
              onClick={lancer}>
        {enCours ? 'Rendu en cours…' : 'Générer les cas d’utilisation'}
      </button>
      {!analyserOk && <p className="note">Analyse TERMINÉE requise.</p>}
      {rendu && <p className="note">Rendu <code>{rendu.id}</code> <Badge statut={rendu.statut} />
        {rendu.moteur && <> — moteur <code>{rendu.moteur}</code></>}</p>}
      {message && <p className="erreur">⚠ {message}</p>}

      {svg && <div className="diagramme" dangerouslySetInnerHTML={{ __html: svg }} />}
      {puml !== null && !svg && (
        <details className="source" open>
          <summary>PlantUML (SVG indisponible — Java absent du moteur de rendu)</summary>
          <pre>{puml}</pre>
        </details>
      )}
      {rendu?.statut === 'TERMINÉE' && (
        <div className="actions">
          <a href={`${API}/projets/${projet.id}/cas/${rendu.id}/contenu?format=svg`}
             download={`${projet.nom}-cas.svg`}>Télécharger le SVG</a>
          <a href={`${API}/projets/${projet.id}/cas/${rendu.id}/contenu?format=puml`}
             download={`${projet.nom}-cas.puml`}>Télécharger le .puml</a>
        </div>
      )}
    </section>
  )
}

/* ---------- mesures de santé (V4) ---------- */
function PanneauMesures({ projet }) {
  const [mesures, setMesures] = useState(null)
  const [icode, setIcode] = useState(null)
  const ok = projet.analyse?.statut === 'TERMINÉE'
  useEffect(() => {
    if (!ok) return
    let vivant = true
    api(`/projets/${projet.id}/mesures`)
      .then((r) => vivant && setMesures(r.mesures))
      .catch((e) => vivant && setIcode(e.code))
    return () => { vivant = false }
  }, [ok, projet.id, projet.analyse?.id])
  if (!ok) return null
  if (icode === 'mesures_indisponibles')
    return <section className="carte"><h2>Mesures du projet</h2>
      <p className="note">Cette analyse date d'avant la V4 — cliquez
      « Relancer l'analyse » pour obtenir les mesures.</p></section>
  if (!mesures) return <section className="carte"><h2>Mesures du projet</h2><p className="note">Calcul…</p></section>
  const doc = mesures.documentation
  const cx = mesures.complexite
  const pct = (d) => d.pourcentage == null ? '—' : `${d.pourcentage} %`
  return (
    <section className="carte">
      <h2>Mesures du projet</h2>
      <p className="note">Mesures brutes, sans score inventé : chaque chiffre
      se calcule d'une phrase — {cx.entites_evaluees} entités évaluées.</p>
      <div className="stats">
        <div><b>{mesures.taille.lignes_code}</b><span>lignes de code</span></div>
        <div><b>{cx.moyenne}</b><span>complexité moyenne</span></div>
        <div><b>{cx.maximum}</b><span>complexité max</span></div>
        <div><b>{cx.au_dessus_du_seuil}</b><span>au-dessus du seuil ({cx.seuil_vigilance})</span></div>
      </div>
      <h3>Documentation (docstring présente)</h3>
      <div className="stats">
        <div><b>{pct(doc.modules)}</b><span>modules ({doc.modules.documentes}/{doc.modules.total})</span></div>
        <div><b>{pct(doc.classes)}</b><span>classes ({doc.classes.documentes}/{doc.classes.total})</span></div>
        <div><b>{pct(doc.methodes)}</b><span>méthodes ({doc.methodes.documentes}/{doc.methodes.total})</span></div>
        <div><b>{pct(doc.fonctions)}</b><span>fonctions ({doc.fonctions.documentes}/{doc.fonctions.total})</span></div>
      </div>
      {mesures.points_chauds.length > 0 && <>
        <h3>Points chauds — complexité à regarder</h3>
        <table className="mesures">
          <thead><tr><th>Entité</th><th>Type</th><th>Complexité</th><th>Lignes</th><th>Doc</th></tr></thead>
          <tbody>
            {mesures.points_chauds.map((p) => (
              <tr key={p.nom}>
                <td><code>{p.nom}</code></td><td>{p.type}</td>
                <td className={p.complexite > cx.seuil_vigilance ? 'alerte' : ''}>{p.complexite}</td>
                <td>{p.nb_lignes}</td><td>{p.documentee ? 'oui' : 'non'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </>}
      {mesures.couplage_interne.suspects.length > 0 && <>
        <h3>Couplage interne élevé</h3>
        <p className="note">{mesures.couplage_interne.note}.</p>
        <table className="mesures">
          <thead><tr><th>Module</th><th>Importé par (fan-in)</th><th>Importe (fan-out)</th></tr></thead>
          <tbody>
            {mesures.couplage_interne.suspects.map((d) => (
              <tr key={d.module}><td><code>{d.module}</code></td><td>{d.fan_in}</td><td>{d.fan_out}</td></tr>
            ))}
          </tbody>
        </table>
      </>}
    </section>
  )
}

/* ---------- documentation V4 ---------- */
function PanneauDoc({ projet }) {
  const [rendu, setRendu] = useState(null)
  const [enCours, setEnCours] = useState(false)
  const [erreur, setErreur] = useState(null)
  const minuteur = useRef(null)
  const ok = projet.analyse?.statut === 'TERMINÉE'

  const suivre = useCallback(async (id) => {
    const r = await api(`/rendus/${id}`)
    setRendu(r)
    if (['EN_ATTENTE', 'EN_COURS'].includes(r.statut)) {
      minuteur.current = setTimeout(() => suivre(id), 900)
    } else { setEnCours(false) }
  }, [])
  useEffect(() => {                                   // charger le dernier rendu
    if (!ok) return
    api(`/projets/${projet.id}/doc`)
      .then((r) => { setRendu(r); if (['EN_ATTENTE', 'EN_COURS'].includes(r.statut)) suivre(r.id) })
      .catch(() => setRendu(null))
    return () => clearTimeout(minuteur.current)
  }, [ok, projet.id, suivre])

  const generer = async () => {
    setEnCours(true); setErreur(null)
    try {
      const r = await api(`/projets/${projet.id}/doc`, { method: 'POST' })
      suivre(r.rendu_id)
    } catch (e) { setErreur(e.message); setEnCours(false) }
  }

  if (!ok) return null
  const base = `${API}/projets/${projet.id}/doc/${rendu?.id}/contenu`
  const pdfSeul = rendu?.moteur === 'docgen_html_seul'
  return (
    <section className="carte">
      <h2>Documentation technique <Badge statut={rendu?.statut} /></h2>
      <p className="note">Document complet auto-généré : structure, signatures,
      diagrammes, points d'entrée et mesures — imprimable en PDF.</p>
      <button className="principal" disabled={!ok || enCours} onClick={generer}>
        {enCours ? 'Génération…' : rendu ? 'Régénérer le document' : 'Générer la documentation'}
      </button>
      {erreur && <p className="erreur">⚠ {erreur}</p>}
      {rendu?.statut === 'ÉCHOUÉE' && <p className="erreur">⚠ {rendu.message_erreur}</p>}
      {rendu?.statut === 'TERMINÉE' && (
        <div className="actions">
          <a href={`${base}?format=html`} target="_blank" rel="noreferrer">Lire le document</a>
          <a href={`${base}?format=html`} download={`${projet.nom}-documentation.html`}>Télécharger le HTML</a>
          {pdfSeul
            ? <span className="note" title="engine d'impression absent du serveur">PDF indisponible sur ce serveur (HTML imprimable)</span>
            : <a href={`${base}?format=pdf`} download={`${projet.nom}-documentation.pdf`}>Télécharger le PDF</a>}
          <a href={`${API}/projets/${projet.id}/export`} download>📦 Dossier de livraison (ZIP)</a>
        </div>
      )}
    </section>
  )
}

/* ---------- fiche projet ---------- */
function DetailProjet({ projetId, projets, setProjets }) {
  const [detail, setDetail] = useState(null)
  const minuteur = useRef(null)

  const rafraichir = useCallback(async () => {
    const d = await api(`/projets/${projetId}`)
    setDetail(d)
    if (d.analyse && ['EN_ATTENTE', 'EN_COURS'].includes(d.analyse.statut)) {
      minuteur.current = setTimeout(rafraichir, 800)
    }
  }, [projetId])

  useEffect(() => {
    setDetail(null); clearTimeout(minuteur.current)
    rafraichir()
    return () => clearTimeout(minuteur.current)
  }, [projetId, rafraichir])

  if (!detail) return <p className="note">Chargement…</p>
  const a = detail.analyse
  return (
    <>
      <section className="carte">
        <h2>{detail.nom} <Badge statut={a?.statut} /></h2>
        <p className="note">
          source <code>{detail.source}</code>
          {detail.url && <> — <a href={detail.url}>{detail.url}</a></>}
          {' '}importé le {detail.date_import}
        </p>
        {a && (
          <div className="stats">
            <div><b>{a.nb_modules ?? '—'}</b><span>modules</span></div>
            <div><b>{a.nb_classes ?? '—'}</b><span>classes</span></div>
            <div><b>{a.nb_erreurs ?? '—'}</b><span>erreurs</span></div>
            <div><b>{a.duree_secondes != null ? `${a.duree_secondes} s` : '—'}</b>
              <span>durée</span></div>
          </div>
        )}
        {a?.statut === 'ÉCHOUÉE' && <p className="erreur">⚠ {a.message_erreur}</p>}
        {a?.nb_erreurs > 0 && (
          <details className="source"><summary>{a.nb_erreurs} erreur(s) d’analyse</summary>
            <pre>{JSON.stringify(a.erreurs ?? a.message_erreur ?? [], null, 2)}</pre>
          </details>
        )}
        <div className="actions">
          <button onClick={async () => {
            await api(`/projets/${projetId}/analyses`, { method: 'POST' })
            rafraichir()
          }}>Relancer l’analyse</button>
          <button className="danger" onClick={async () => {
            if (!confirm(`Supprimer « ${detail.nom} » et toutes ses données ?`)) return
            await api(`/projets/${projetId}`, { method: 'DELETE' })
            setProjets((p) => p.filter((x) => x.id !== projetId))
          }}>Supprimer le projet</button>
        </div>
      </section>
      <PanneauUml projet={detail} />
      <PanneauCas projet={detail} />
      <PanneauMesures projet={detail} />
      <PanneauDoc projet={detail} />
    </>
  )
}

/* ---------- application ---------- */
export default function App() {
  const [projets, setProjets] = useState([])
  const [selection, setSelection] = useState(null)
  const [sante, setSante] = useState(null)
  const [erreurGlobale, setErreurGlobale] = useState(null)

  const chargerListe = useCallback(async () => {
    try {
      setProjets(await api('/projets'))
      setErreurGlobale(null)
    } catch (e) { setErreurGlobale(`API injoignable : ${e.message}`) }
  }, [])

  useEffect(() => {
    chargerListe()
    api('/sante').then(setSante).catch(() => {})
    const t = setInterval(chargerListe, 5000)
    return () => clearInterval(t)
  }, [chargerListe])

  return (
    <div className="app">
      <header>
        <h1>PyDocGen</h1>
        <span className="sous">documentation technique, diagrammes UML &amp; mesures — V4</span>
        {sante ? (
          <span className="sante ok" title={JSON.stringify(sante)}>
            mode {sante.mode} · {sante.nb_projets} projet(s)
          </span>
        ) : <span className="sante ko">API hors ligne</span>}
      </header>
      {erreurGlobale && <p className="erreur">{erreurGlobale}</p>}
      <div className="colonnes">
        <aside>
          <FormulaireImport onImporte={(r) => {
            chargerListe().then(() => setSelection(r.projet_id))
          }} />
          <section className="carte">
            <h2>Projets</h2>
            {projets.length === 0 && <p className="note">Aucun projet importé.</p>}
            <ul className="liste">
              {projets.map((p) => (
                <li key={p.id}
                    className={selection === p.id ? 'sel' : ''}
                    onClick={() => setSelection(p.id)}>
                  <span className="nom">{p.nom}</span>
                  <span className="src">{p.source}</span>
                </li>
              ))}
            </ul>
          </section>
        </aside>
        <main>
          {selection
            ? <DetailProjet projetId={selection} projets={projets}
                            setProjets={setProjets} rafraichirListe={chargerListe} />
            : <p className="note">Importez un projet, puis sélectionnez-le.</p>}
        </main>
      </div>
    </div>
  )
}
