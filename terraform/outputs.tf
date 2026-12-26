output "depot_url" {
  value = data.github_repository.target.html_url
}

output "board_trello" {
  description = "Identifiants du board cree (URL via l'workspace Trello)"
  value       = trello_board.pydocgen.board_ids
}

output "interface_web" {
  value = "http://localhost:8081"
}

output "api_et_sante" {
  value = "http://localhost:8000/sante"
}

output "conteneurs_geres" {
  value = sort(concat(
    ["pydocgen-gateway", "pydocgen-ui", "pydocgen-redis", "pydocgen-postgres", "pydocgen-minio"],
    [for c in docker_container.workers : c.name]
  ))
}
