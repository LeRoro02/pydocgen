# ─── Ce que Terraform verrouille sur GitHub : la METHODOLOGIE devient code ───
# Protections de branches, labels et environnement de production :
# si un camarade reinitialise le depot, un `terraform apply` les restaure a l'identique.

# Le depot existe deja (pousse a deux) : on le REFERENCE, on ne le recree pas.
# (Pour un depot neuf : remplacer ce data par resource "github_repository".)
data "github_repository" "target" {
  name = var.github_repo
}

locals {
  labels = {
    "feature"  = { color = "1A4731", desc = "Nouvelle fonctionnalite" }
    "bugfix"   = { color = "C0392B", desc = "Correction" }
    "infra"    = { color = "2980B9", desc = "Docker / Terraform / reseau" }
    "ci-cd"    = { color = "8E44AD", desc = "Pipelines GitHub Actions" }
    "doc"      = { color = "7F8C8D", desc = "Confluence / README / commentaires" }
    "securite" = { color = "D35400", desc = "Zip-slip, jetons, dependances" }
    "mesure"   = { color = "F1C40F", desc = "Metriques de cycle (page 08)" }
  }
  # Les 4 checks du pipeline, par EXACTEMENT leurs noms d'affichage (ils font foi).
  checks_obligatoires = [
    "Lint & style",
    "Image pydocgen-core",
    "Tests d'integration (153 tests contre la pile complete)",
    "Audit dependances & Dockerfiles",
  ]
}

resource "github_branch" "dev" {
  repository    = data.github_repository.target.name
  branch        = "dev"
  source_branch = "main"
}

# --- main : intouchable, 1 approbation + pipeline vert, push direct interdit ---
resource "github_branch_protection" "main" {
  repository_id = data.github_repository.target.node_id
  pattern       = "main"

  required_status_checks {
    strict   = true
    contexts = local.checks_obligatoires
  }
  required_pull_request_reviews {
    required_approving_review_count = 1
    require_code_owner_reviews      = false
  }
  # push_allowances vide = PERSONNE ne pousse sur main (merge de PR uniquement)
  restrict_pushes {
    blocks_creations = false
    push_allowances  = []
  }
  allows_deletions    = false
  allows_force_pushes = false
}

# --- dev : idem mais sans restriction de push pour les deux binomistes ---
resource "github_branch_protection" "dev" {
  repository_id = data.github_repository.target.node_id
  pattern       = "dev"

  required_status_checks {
    strict   = true
    contexts = local.checks_obligatoires
  }
  required_pull_request_reviews {
    required_approving_review_count = 1
  }
  allows_force_pushes = false
}

# --- L'environnement « production » que release.yml traverse (approbation manuelle) ---
resource "github_repository_environment" "production" {
  repository  = data.github_repository.target.name
  environment = "production"
}

# --- Labels : la taxonomie du projet est versionnee, pas cliquee a la main ---
resource "github_issue_label" "labels" {
  for_each    = local.labels
  repository  = data.github_repository.target.name
  name        = each.key
  color       = each.value.color
  description = each.value.desc
}
