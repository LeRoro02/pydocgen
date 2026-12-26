# Terraform — « tout est code » pour le module DevOps de PyDocGen.
# Ce plan déclare, en UN seul `terraform apply` :
#   1. le dépôt GitHub (repo, branche dev, protections de branches, labels, environnement production)
#   2. le board Trello du module (workspace + board + les listes de la méthodologie)
#   3. la stack d'application PyDocGen EN CONTENEURS gérés par Terraform
#      (remplace `docker compose up` : réseau, volumes, 3 images build, 9 conteneurs)
#
# Usage (voir README.md section Terraform) :
#   export GITHUB_TOKEN=***   # PAT classico avec scope repo
#   terraform init && terraform plan && terraform apply

terraform {
  required_version = ">= 1.5"
  required_providers {
    github = {
      source  = "integrations/github"
      version = ">= 6.0"
    }
    docker = {
      source  = "kreuzwerker/docker"
      version = ">= 3.0"
    }
    trello = {
      source  = "marco-bertelli/trello"
      version = "~> 3.4"
    }
  }
}

provider "github" {
  owner = var.github_owner
  # Token : variable d'environnement GITHUB_TOKEN (jamais en dur).
}

provider "docker" {
  # Docker Desktop sous Windows : si `terraform` ne détecte pas le moteur,
  # décommenter la ligne host :
  # host = "npipe:////./pipe/dockerDesktopLinuxEngine"
}

provider "trello" {}
