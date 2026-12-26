# ─── La stack PyDocGen déclarée EN CODE (remplace docker compose up) ───
# Miroir fidele de docker-compose.yml : meme reseau, memes variables, memes
# roles. L'argument de démo : « l'infrastructure d'exécution n'est plus un
# fichier YAML de raccourcis, c'est un état déclaré, rejouable et vérifiable ».

locals {
  # Equivalence de l'ancre x-pydocgen-env du compose :
  env_commune = [
    "PYDOCGEN_MODE=dist",
    "PYDOCGEN_REDIS_URL=redis://redis:6379/0",
    "PYDOCGEN_PG_HOST=postgres",
    "PYDOCGEN_PG_PORT=5432",
    "PYDOCGEN_PG_DB=pydocgen",
    "PYDOCGEN_PG_USER=pydocgen",
    "PYDOCGEN_PG_PASSWORD=${var.pg_password}",
    "PYDOCGEN_MINIO_ENDPOINT=minio:9000",
    "PYDOCGEN_MINIO_ACCESS=${var.minio_access}",
    "PYDOCGEN_MINIO_SECRET=${var.minio_secret}",
    "PYDOCGEN_MINIO_BUCKET=pydocgen",
    "PYDOCGEN_MINIO_SECURE=false",
    "PYDOCGEN_RECLAIM_SEC=90",
  ]

  # Les quatre workers : MEME image core (sauf doc), commandes differentes.
  workers = {
    worker  = { image = docker_image.core.image_id, cmd = ["pydocgen", "worker"] }
    uml-svc = { image = docker_image.core.image_id, cmd = ["pydocgen", "worker", "--file", "uml"] }
    cas-svc = { image = docker_image.core.image_id, cmd = ["pydocgen", "worker", "--file", "cas"] }
    doc-svc = { image = docker_image.doc.image_id, cmd = ["pydocgen", "worker", "--file", "doc"] }
  }
}

resource "docker_network" "pydocgen" {
  name   = "pydocgen_tf"
  driver = "bridge"
}

resource "docker_volume" "pgdata" {
  name = "pydocgen_pgdata_tf"
}

resource "docker_volume" "miniodata" {
  name = "pydocgen_miniodata_tf"
}

# ── Images : pulls (briques du marche) + builds (notre code) ──────────────
resource "docker_image" "redis" {
  name = "redis:7-alpine"
}

resource "docker_image" "postgres" {
  name = "postgres:16-alpine"
}

resource "docker_image" "minio" {
  # Fork communautaire (MinIO communauté a retiré ses images officielles 2025-2026)
  name = "pgsty/minio:latest"
}

resource "docker_image" "core" {
  name = "pydocgen-core:tf"
  build {
    context    = var.app_dir
    build_args = { AVEC_JAVA = "true", AVEC_PDF = "false" }
  }
}

resource "docker_image" "doc" {
  name = "pydocgen-doc:tf"
  build {
    context    = var.app_dir
    build_args = { AVEC_JAVA = "false", AVEC_PDF = "true" }
  }
}

resource "docker_image" "ui" {
  name = "pydocgen-ui:tf"
  build {
    context = "${var.app_dir}/ui"
  }
}

# ── Conteneurs d'infrastructure ────────────────────────────────────────────
resource "docker_container" "redis" {
  name  = "pydocgen-redis"
  image = docker_image.redis.image_id
  networks_advanced {
    name = docker_network.pydocgen.name
  }
  must_run = true
}

resource "docker_container" "postgres" {
  name  = "pydocgen-postgres"
  image = docker_image.postgres.image_id
  networks_advanced {
    name = docker_network.pydocgen.name
  }
  env = [
    "POSTGRES_DB=pydocgen",
    "POSTGRES_USER=pydocgen",
    "POSTGRES_PASSWORD=${var.pg_password}",
  ]
  volumes {
    volume_name    = docker_volume.pgdata.name
    container_path = "/var/lib/postgresql/data"
  }
  must_run = true
}

resource "docker_container" "minio" {
  name  = "pydocgen-minio"
  image = docker_image.minio.image_id
  networks_advanced {
    name = docker_network.pydocgen.name
  }
  command = ["server", "/data", "--console-address", ":9001"]
  env = [
    "MINIO_ROOT_USER=${var.minio_access}",
    "MINIO_ROOT_PASSWORD=${var.minio_secret}",
  ]
  volumes {
    volume_name    = docker_volume.miniodata.name
    container_path = "/data"
  }
  ports {
    internal = 9001
    external = 9001
  }
  must_run = true
}

# ── Conteneurs d'application ───────────────────────────────────────────────
resource "docker_container" "gateway" {
  name  = "pydocgen-gateway"
  image = docker_image.core.image_id
  env   = local.env_commune
  networks_advanced {
    name = docker_network.pydocgen.name
  }
  ports {
    internal = 8000
    external = 8000
  }
  depends_on = [docker_container.redis, docker_container.postgres, docker_container.minio]
  must_run   = true
}

resource "docker_container" "ui" {
  name  = "pydocgen-ui"
  image = docker_image.ui.image_id
  networks_advanced {
    name = docker_network.pydocgen.name
  }
  ports {
    internal = 80
    external = 8081
  }
  depends_on = [docker_container.gateway]
  must_run   = true
}

resource "docker_container" "workers" {
  for_each = local.workers
  name     = "pydocgen-${each.key}"
  image    = each.value.image
  command  = each.value.cmd
  env      = local.env_commune
  networks_advanced {
    name = docker_network.pydocgen.name
  }
  restart    = "unless-stopped"
  depends_on = [docker_container.redis, docker_container.postgres, docker_container.minio]
  must_run   = true
}
