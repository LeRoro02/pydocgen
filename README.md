# PyDocGen — V4 · Documentation livrable (HTML + PDF), mesures de santé et dossier de livraison — 9 micro-services

**Outil de génération automatique de documentation technique et de diagrammes
UML.** À partir d'un projet Python (dossier local, archive `.zip` ou dépôt Git
public/privé), PyDocGen produit un modèle d'architecture par analyse
**statique** (module `ast` — le code analysé n'est **jamais importé ni
exécuté**) et un **diagramme de classes UML** (PlantUML → SVG, repli `.puml`
assumé), consultables via une interface web ou l'API REST.

Rappel du périmètre (V1 → V2.5, inchangé) : API asynchrone `202 Accepted` +
statuts `EN_ATTENTE → EN_COURS → TERMINÉE / ÉCHOUÉE`, anti *zip-slip* /
*zip-bomb*, jeton Git en mémoire seulement (en-tête HTTP éphémère, jamais
dans une URL, jamais journalisé), arborescence des modules, **153 tests**.

## Ce que la V4 ajoute (mesurer, documenter, livrer)

- **Santé du projet** : complexité cyclomatique (McCabe), part documentée
  (modules/classes/méthodes/fonctions), lignes de code, couplage interne
  fan-in/fan-out et **points chauds** — des mesures brutes, jamais un score
  inventé. Route `GET /projets/{id}/mesures` + panneau « Mesures » dans l'UI.
- **doc-svc, 9ᵉ conteneur, 4ᵉ file Redis** (`pydocgen:jobs:doc`) : produit un
  **document de conception complet** (page de garde, structure module par
  module, relations, diagrammes intégrés, points d'entrée, mesures, annexe
  limites) en **HTML autonome imprimable** et en **PDF** (WeasyPrint — repli
  HTML assumé et annoncé si l'engine d'impression est absent). Rendu **typé**
  `documentation`, étanche aux trois autres pipelines (404 croisés testés).
- **Export « dossier de livraison »** : `GET /projets/{id}/export` → ZIP
  (document + diagrammes + modèle JSON + manifeste daté).
- **Correctif trouvé par les tests** : l'index JSON du mode local (workers
  embarqués en fils) pouvait perdre des écritures concurrentes sur
  `rendus.json`/`analyses.json` — sérialisé par verrou (mode dist : PostgreSQL,
  jamais concerné).

## Ce que la V3.5 ajoute (indépendance totale des cas d'utilisation)

| Élément | Réalisation |
|---|---|
| **Cas d'utilisation** | `pydocgen/cas_utilisation.py` : reconstitution depuis les points d'entrée (routes FastAPI/Flask, commandes Click/Typer, `__main__`, `main()` documentées ; repli « fonctions publiques documentées »), acteurs déduits (Client HTTP, Utilisateur, Ligne de commande, Programme appelant, Testeur) |
| **3ᵉ file de jobs** | `pydocgen:jobs:cas` — service `cas-svc` dédié, scalable (`--scale cas-svc=2`) ; un cas-svc arrêté ne bloque QUE les cas : les diagrammes de classes passent. Le relevage d'orphelins est filtré par type (étanchéité même après un `kill`) |
| **API séparée** | `POST /projets/{id}/cas → 202`, `GET /projets/{id}/cas`, contenu `…/cas/{rendu_id}/contenu` ; rendus typés (`type: cas_utilisation`) — les routes `/uml` refusent 404 un rendu cas et réciproquement |
| **UI séparée** | second panneau « Cas d'utilisation » dans la fiche projet, avec sa propre note de méthode (« reconstitués automatiquement… à valider par l'analyste ») |
| **CLI** | `pydocgen uml MON_PROJET -o sortie --type cas_utilisation` ; `pydocgen worker --file …|cas|toutes` |

## Ce que la V3 ajoute

| Élément | Réalisation |
|---|---|
| **Service UML** | `pydocgen/uml.py` : modèle JSON → PlantUML (bibliothèque standard seule), rendu SVG par la JVM ; `uml-svc` = conteneur consommateur de la file Redis dédiée `pydocgen:jobs:uml` |
| **2ᵉ file de jobs** | les rendus (`rendre_uml`) sont découplés des analyses : un `worker` AST saturé ne bloque plus les diagrammes, et chaque service est **scalable indépendamment** (`--scale uml-svc=3`) |
| **Cycle des rendus** | mêmes garanties que les analyses : `POST /projets/{id}/uml → 202`, `GET /rendus/{id}`, relevage des rendus orphelins si `uml-svc` est tué, idempotence, artefacts `.puml`/`.svg` dans MinIO |
| **Interface web React** | `ui/` (Vite + React 18, build nginx) : import Git/ZIP/dossier, suivi d'analyse, génération et affichage du diagramme dans le navigateur, téléchargements SVG/.puml |
| **CLI** | `pydocgen uml MON_PROJET -o diagramme` (génère hors API) et `pydocgen worker --file analyse|uml|toutes` |

* Java **n'existe que dans l'image Docker** (`openjdk-21-jre-headless`) et
  chez l'utilisateur qui l'a installé : hors Java, le service publie le
  `.puml` (repli du cahier des charges) avec `moteur: puml_seul` et le SVG
  répond `409 svg_indisponible` — jamais une erreur confuse.
* Le jar PlantUML (v1.2026.10 épinglée) est **embarqué à la construction de
  l'image** (`/opt/plantuml`) ou dans `vendor/` pour l'usage local : rien
  n'est téléchargé à l'exécution des conteneurs.
* Java est invoqué en pipe stdin/stdout, `headless`,
  `-Dplantuml.allowUrl=false` : aucun fichier temporaire, aucun appel réseau
  depuis le moteur de rendu.
* Le diagramme filtre par **paquet** (`{"paquet": "click"}`) et par niveau de
  détail (`complet` / `synthetique`) ; au-delà de 300 classes sans filtre,
  le rendu échoue proprement (« diagramme illisible ») plutôt que produire
  une bouillie.

## Démarrer la pile (9 services

```powershell
cd V3\PyDocGen            # gateway, worker, uml-svc, cas-svc, ui + Redis/PostgreSQL/MinIO
docker compose up -d --build
```

* API gateway : http://localhost:8000 (`/docs` pour Swagger)
* **Interface web : http://localhost:8081**
* Console MinIO : http://localhost:9001
* Seuls 8000/8081 (et la console MinIO) sont publiés ; Redis, PostgreSQL et
  MinIO restent sur le réseau Docker interne.
* **Montée en charge** : `docker compose up -d --scale worker=3 --scale
  uml-svc=2 --scale cas-svc=2`
* **Découplage** : `docker compose stop uml-svc` (ou `cas-svc`) → les rendus
  `POST`és restent `EN_ATTENTE` dans Redis et repartent seuls au
  redémarrage — l'autre pipeline n'est JAMAIS affecté.

Hors Docker, tout reste utilisable en mode local :

```powershell
pydocgen serve --mode local          # serveur unique, workers UML + CAS embarqués
pydocgen uml C:\chemin\projet -o diagramme              # classes
pydocgen uml C:\chemin\projet -o cas --type cas_utilisation
```

## Limites connues (V3, assumées)

1. Sans Java sur la machine (mode local), seule la sortie `.puml` est
   produite — c'est le repli prévu, pas un plantage. La pile Docker, elle,
   embarque tout.
2. Les relations « dépend de » sont **déduites statiquement** (annotations,
   instanciations, imports) : un code très dynamique (métaclasses,
   injections) peut échapper aux flèches, jamais être déformé.
3. Un diagramme « lisible » suppose un filtre par paquet au-delà de ~300
   classes ; PyDocGen le refuse alors explicitement.
4. L'import « dossier local » par l'UI ne voit que les dossiers accessibles
   **au serveur** (limite structurelle d'une architecture client-serveur —
   message d'erreur expliqué depuis la V3.4).
5. **Cas d'utilisation = reconstitution heuristique** : ils proviennent des
   points d'entrée détectés, pas d'un cahier des charges. Un projet sans
   point d'entrée lisible produit un diagramme « aucun cas détecté » honnête,
   jamais des cas inventés. Le libellé des cas vient des docstrings/chemins.
6. PDF/HTML de documentation : **V4** (service `doc-svc`).

## Feuille de route

| Jalon | Contenu |
|---|---|
| V1 ✔ | Moteur d'analyse `ast` + CLI (0 dépendance runtime) |
| V2 ✔ | Imports dossier/ZIP/Git + API asynchrone + sécurité |
| V2.5 ✔ | Socle micro-services Docker (PostgreSQL, MinIO, Redis, workers) |
| V3 ✔ | Service UML (PlantUML) + 2ᵉ file + UI React |
| **V3.5 ✔** | **Cas d'utilisation : module, 3ᵉ file, `cas-svc`, API et UI séparés (125 tests)** |
| **V4 ✔** | **Mesures de santé (complexité, doc, couplage, points chauds), `doc-svc` 9ᵉ conteneur (document HTML+PDF), export « dossier de livraison » ZIP (153 tests)** |
| V4 | `doc-svc` : documentation HTML/PDF depuis le modèle + docstrings |
| V5 | Durcissement, observabilité, rapport PFA |
