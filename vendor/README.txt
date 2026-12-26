Déposez ici le jar PlantUML pour un usage 100 % hors-ligne du mode local :

  plantuml.jar

Téléchargement officiel (version épinglée par PyDocGen V3) :
  https://github.com/plantuml/plantuml/releases/download/v1.2026.10/plantuml-1.2026.10.jar

Sans ce fichier, `pydocgen` le télécharge automatiquement une seule fois
vers le cache utilisateur (%LOCALAPPDATA%\pydocgen\plantuml.jar).
Dans la pile Docker, le jar est embarqué à la construction de l'image :
ce dossier n'est alors pas nécessaire.
