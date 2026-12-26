variable "github_owner" {
  description = "Organisation ou utilisateur proprietaire du depot (ex: MohamedAmineOUIRRA)"
  type        = string
}

variable "github_repo" {
  description = "Nom du depot Git du projet"
  type        = string
  default     = "pydocgen"
}

variable "app_dir" {
  description = "Chemin du projet PyDocGen (contexte de build des images : Dockerfile racine et ui/)"
  type        = string
  default     = "../../V4/PyDocGen"
}

variable "pg_password" {
  description = "Mot de PostgreSQL local (identique aux defaults du compose)"
  type        = string
  default     = "pydocgen-local"
}

variable "minio_access" {
  type    = string
  default = "pydocgen"
}

variable "minio_secret" {
  type      = string
  default   = "pydocgen1234"
  sensitive = true
}

variable "trello_key" {
  description = "Cle API Trello (https://trello.com/INTENTIONCOURTTE/power-ups-api)"
  type        = string
  sensitive   = true
}

variable "trello_token" {
  description = "Token personnel Trello lie a la cle (meme page, 'generate')"
  type        = string
  sensitive   = true
}

variable "trello_member_emails" {
  description = "Courriels des membres du board (le binome)"
  type        = list(string)
  default     = []
}

variable "trello_workspace_members" {
  description = "Membres du workspace Trello (objets selon la doc du provider; vide = ok)"
  type        = list(any)
  default     = []
}

variable "trello_workspace" {
  type    = string
  default = "PyDocGen DevOps"
}
