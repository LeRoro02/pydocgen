# Contribuer a PyDocGen


## Flux de travail
1. Une carte Trello = une branche = une PR.
2. Branche : feature/<prenom>-‹sujet> partant de dev.
3. Commits conventionnels : feat / fix / ci / infra / docs / test / chore.
4. La PR vers dev doit passer les 4 checks CI avant relecture.
5. Relecture croisee obligatore: l'autre binomiste approve.
6. Merge en squash vers dev; main ne recoit que des merges de release (merge commit, Jamais squash).
## Environnement
- Pre requis : Docker Desktop (moteur WSL2)
- Demarrer la plateforme : docker compose up -d --build
- Verifier : curl http://localhost:8800/sante
- Tests dans la pile :
docker compose cp tests gateway:/app/tests docker compose exec -T gateway sh - c
'pip install -q pytest httpx && python -m pytest tests -q'
- Regles de qualite : [tool.ruff] dans pyproject.toml (en local : pipx run ruff check pydocgen tests)