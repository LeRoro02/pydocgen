# PyDocGen — image unique pour les trois rôles (gateway, worker, uml-svc).
# Le code est le même : c'est la COMMANDE qui choisit le service.
FROM python:3.13-slim

# git : indispensable au clonage (import dépôt Git) ; curl : healthcheck ;
# openjdk headless : exigé par le service uml-svc (rendu PlantUML).
# ARG AVEC_JAVA=false permet un build allégé (repli .puml) sans Java.
ARG AVEC_JAVA=true
# ARG AVEC_PDF=false — doc-svc passe AVEC_PDF=true : WeasyPrint + la pile
# d'impression (Pango/Cairo/GdkPixbuf). Le PDF est un bonus : sans cette
# option, le service sert le HTML et le dit (jamais d'exception technique).
ARG AVEC_PDF=false
ARG PLANTEUML_JAR_URL=https://github.com/plantuml/plantuml/releases/download/v1.2026.10/plantuml-1.2026.10.jar
# Sources : seul le dépôt main est interrogé. Le dépôt trixie-security signe
# ses index avec des certificats courts : si l'horloge de la machine hôte est
# désynchronisée (fréquent sous Windows/WSL2 après veille), la vérification
# PGP échoue et tout « apt-get update » devient un échec aléatoire. Régler
# l'horloge Windows (Paramètres > Date et heure > Sync now) restaure le
# comportement normal ; en attendant, main suffit à construire l'image de démo.
RUN rm -f /etc/apt/sources.list.d/debian.sources \
 && printf 'deb http://deb.debian.org/debian trixie main\n' > /etc/apt/sources.list

RUN apt-get update \
 && apt-get install -y --no-install-recommends git curl \
 && rm -rf /var/lib/apt/lists/*

# openjdk-21 : base Debian trixie (python:3.13-slim) — openjdk-17 n'existe
# plus dans cette distribution.
RUN if [ "$AVEC_JAVA" = true ]; then \
      apt-get update \
      && apt-get install -y --no-install-recommends \
           openjdk-21-jre-headless fontconfig libfreetype6 \
           libharfbuzz0b libfribidi0 fonts-dejavu-core \
      && rm -rf /var/lib/apt/lists/*; \
    fi
# fontconfig+libfreetype6+libharfbuzz0b+libfribidi0+fonts-dejavu : sans eux,
# AWT plante avec UnsatisfiedLinkError(libfontmanager → libharfbuzz) et
# PlantUML ne peut plus rendre le SVG — le jre-headless seul ne suffit pas.

# Jar PlantUML embarqué À LA CONSTRUCTION (aucun téléchargement à l'exécution
# des conteneurs — la pile reste fonctionnelle hors ligne le jour de la démo).
RUN if [ "$AVEC_JAVA" = true ]; then \
      mkdir -p /opt/plantuml \
      && curl -fsSL -o /opt/plantuml/plantuml.jar "$PLANTEUML_JAR_URL"; \
    fi
ENV PYDOCGEN_PLANTUML_JAR=/opt/plantuml/plantuml.jar
# Logs de worker immédiatement visibles dans « docker logs » (pas de
# buffering stdout en conteneur non-TTY).
ENV PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY pydocgen ./pydocgen
RUN pip install --no-cache-dir ".[microservices]" \
 && if [ "$AVEC_PDF" = true ]; then \
      apt-get update \
      && apt-get install -y --no-install-recommends \
           libpango-1.0-0 libpangocairo-1.0-0 libgdk-pixbuf-2.0-0 \
           shared-mime-info fonts-liberation \
      && rm -rf /var/lib/apt/lists/* \
      && pip install --no-cache-dir ".[doc]"; \
    fi

# Aucune donnée dans l'image : tout passe par les volumes (PostgreSQL, MinIO)
# ou la file Redis. Le worker ne publie AUCUN port.
EXPOSE 8000
CMD ["pydocgen", "serve", "--hote", "0.0.0.0", "--port", "8000"]
