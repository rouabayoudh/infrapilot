"""
agent/generator/dockerfiles.py
================================
Génère le contenu des Dockerfiles pour chaque service du StackProfile.

LOGIQUE :
- Si la techno est dans le registre (found=True) → template Python direct
- Si is_managed=True (MySQL, Redis...) → pas de Dockerfile, image officielle
- Si found=False (techno inconnue) → appel LLM (Groq) pour générer

MULTI-STAGE :
Les services avec build_image utilisent un Dockerfile multi-stage :
  Étape 1 (builder) : image lourde avec outils de build (Maven, Node...)
  Étape 2 (runner)  : image légère avec juste le runtime (JRE, nginx...)
Résultat : image finale 3-10x plus légère qu'une image avec les outils de build.
"""

import json
import logging
import os
from typing import Optional

from agent.models import ServiceProfile
from agent.generator.stack_registry import StackInfo, resolve

logger = logging.getLogger("infrapilot.generator.dockerfiles")


# ---------------------------------------------------------------------------
# Générateurs de templates par type de service
# ---------------------------------------------------------------------------

def _dockerfile_react(service: ServiceProfile, info: StackInfo) -> str:
    """Template Dockerfile multi-stage pour React/Vue/Angular.
    Étape 1 : Node.js pour npm run build
    Étape 2 : nginx pour servir les fichiers statiques
    """
    port = service.port or info.default_port
    env_lines = "\n".join(
        f"ENV {k}={v}"
        for k, v in {**info.default_env, **service.env_vars}.items()
    )
    dep_files = " ".join(info.dependency_files) if info.dependency_files else "package.json"

    return f"""# ── Étape 1 : Build ──────────────────────────────────────────────────────
FROM {info.build_image} AS builder
WORKDIR {info.workdir}

# Copie des fichiers de dépendances en premier (optimisation cache Docker)
# Si seul le code source change (pas package.json), cette couche est réutilisée
COPY {dep_files} ./
RUN {info.install_command}

# Copie du code source et build
COPY . .
RUN {info.build_command}

# ── Étape 2 : Runner (nginx léger) ───────────────────────────────────────
FROM {info.base_image}
{env_lines}

# Copie uniquement le build statique depuis l'étape builder
COPY --from=builder {info.workdir}/build /usr/share/nginx/html

# Configuration nginx pour le routing SPA (Single Page Application)
# Sans ça, un refresh sur /dashboard retourne 404
RUN echo 'server {{ \\
    listen {port}; \\
    location / {{ \\
        root /usr/share/nginx/html; \\
        try_files $uri $uri/ /index.html; \\
    }} \\
}}' > /etc/nginx/conf.d/default.conf

EXPOSE {port}
"""


def _dockerfile_java_spring(service: ServiceProfile, info: StackInfo) -> str:
    """Template Dockerfile multi-stage pour Java/Spring Boot.
    Étape 1 : Maven pour mvn clean package → produit le .jar
    Étape 2 : JRE alpine (sans JDK) pour exécuter le .jar
    """
    port = service.port or info.default_port
    env_lines = "\n".join(
        f"ENV {k}={v}"
        for k, v in {**info.default_env, **service.env_vars}.items()
    )

    return f"""# ── Étape 1 : Build ──────────────────────────────────────────────────────
FROM {info.build_image} AS builder
WORKDIR {info.workdir}

# Copie du pom.xml seul pour télécharger les dépendances Maven en cache
# Cette couche n'est invalidée que si pom.xml change, pas le code source
COPY pom.xml .
RUN mvn dependency:go-offline -B

# Copie du code source et compilation
COPY src ./src
RUN {info.build_command}

# ── Étape 2 : Runner (JRE sans JDK, image ~3x plus légère) ───────────────
FROM {info.base_image}
WORKDIR {info.workdir}
{env_lines}

# Copie uniquement le .jar depuis l'étape builder
COPY --from=builder {info.workdir}/target/*.jar app.jar

EXPOSE {port}
ENTRYPOINT ["java", "-jar", "app.jar"]
"""


def _dockerfile_python(service: ServiceProfile, info: StackInfo) -> str:
    """Template Dockerfile pour services Python (FastAPI, Flask, Django)."""
    port = service.port or info.default_port
    env_lines = "\n".join(
        f"ENV {k}={v}"
        for k, v in {**info.default_env, **service.env_vars}.items()
    )

    return f"""FROM {info.base_image}
WORKDIR {info.workdir}
{env_lines}

# Copie des dépendances en premier (optimisation cache)
COPY requirements.txt .
RUN {info.install_command}

# Copie du code source
COPY . .

EXPOSE {port}
CMD ["{info.start_command.split()[0]}", {", ".join(f'"{a}"' for a in info.start_command.split()[1:])}]
"""


def _dockerfile_node(service: ServiceProfile, info: StackInfo) -> str:
    """Template Dockerfile pour services Node.js/Express."""
    port = service.port or info.default_port
    env_lines = "\n".join(
        f"ENV {k}={v}"
        for k, v in {**info.default_env, **service.env_vars}.items()
    )
    dep_files = " ".join(info.dependency_files) if info.dependency_files else "package.json"

    return f"""FROM {info.base_image}
WORKDIR {info.workdir}
{env_lines}

# Copie des dépendances en premier (optimisation cache)
COPY {dep_files} ./
RUN {info.install_command}

# Copie du code source
COPY . .

EXPOSE {port}
CMD ["node", "server.js"]
"""


def _dockerfile_multistage_generic(service: ServiceProfile, info: StackInfo) -> str:
    """Template générique multi-stage pour les autres langages (Go, etc.)."""
    port = service.port or info.default_port

    return f"""# ── Étape 1 : Build ──────────────────────────────────────────────────────
FROM {info.build_image} AS builder
WORKDIR {info.workdir}

COPY . .
RUN {info.build_command}

# ── Étape 2 : Runner ─────────────────────────────────────────────────────
FROM {info.base_image}
WORKDIR {info.workdir}

COPY --from=builder {info.workdir}/main .

EXPOSE {port}
CMD ["./{info.start_command}"]
"""


def _dockerfile_simple(service: ServiceProfile, info: StackInfo) -> str:
    """Template Dockerfile simple (sans multi-stage) pour les cas génériques."""
    port = service.port or info.default_port
    env_lines = "\n".join(
        f"ENV {k}={v}"
        for k, v in {**info.default_env, **service.env_vars}.items()
    )
    cmd = info.start_command or "sh"

    return f"""FROM {info.base_image}
WORKDIR {info.workdir}
{env_lines}

COPY . .

EXPOSE {port}
CMD {json.dumps(cmd.split())}
"""


def _dockerfile_via_llm(service: ServiceProfile) -> str:
    """
    Appelé quand la techno n'est pas dans le registre (found=False).
    Utilise Groq pour générer un Dockerfile adapté.
    """
    from groq import Groq
    from dotenv import load_dotenv
    load_dotenv()

    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY manquante dans .env")

    client = Groq(api_key=api_key)

    prompt = f"""Génère un Dockerfile de production optimisé pour ce service :

- Nom       : {service.name}
- Type      : {service.type}
- Langage   : {service.language or 'inconnu'}
- Framework : {service.framework or 'inconnu'}
- Port      : {service.port or 8080}
- Build     : {service.build_command or 'non spécifié'}
- Start     : {service.start_command or 'non spécifié'}

RÈGLES :
- Utilise un multi-stage build si applicable (image finale légère)
- Optimise le cache Docker (dépendances copiées avant le code source)
- Utilise une image de base alpine ou slim quand possible
- Réponds UNIQUEMENT avec le contenu brut du Dockerfile, sans explication
  ni balises markdown. La première ligne doit commencer par "FROM"."""

    response = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.1,
        max_tokens=1024,
    )

    content = response.choices[0].message.content.strip()
    # Nettoyer les fences markdown si le LLM en ajoute malgré la consigne
    if content.startswith("```"):
        lines = content.split("\n")
        content = "\n".join(
            l for l in lines
            if not l.strip().startswith("```")
        )
    return content


# ---------------------------------------------------------------------------
# Sélecteur de template — interface publique
# ---------------------------------------------------------------------------

def generate_dockerfile(service: ServiceProfile) -> Optional[str]:
    """
    Génère le contenu du Dockerfile pour un service donné.

    Retourne None si le service est managé (MySQL, Redis, etc.) — dans ce
    cas docker-compose utilise directement l'image officielle, pas de
    Dockerfile à créer.

    Logique de sélection du template :
    1. Service managé (DB, cache) → None (pas de Dockerfile)
    2. Techno connue dans le registre → template Python correspondant
    3. Techno inconnue → appel LLM (Groq)
    """
    info, found = resolve(service.language, service.framework)

    # Cas 1 : service managé — pas de Dockerfile
    if info.is_managed:
        logger.info(
            "Service '%s' (%s) est managé → pas de Dockerfile, image officielle utilisée.",
            service.name, service.framework,
        )
        return None

    # Cas 2 : techno connue → on choisit le bon template
    if found:
        lang = (service.language or "").lower()
        fw = (service.framework or "").lower()

        # React / Vue / Angular → multi-stage Node + nginx
        if fw in ("react", "vue", "angular"):
            logger.info("Dockerfile template : React/Vue/Angular (multi-stage Node+nginx)")
            return _dockerfile_react(service, info)

        # Spring Boot → multi-stage Maven + JRE
        if lang == "java" and fw in ("spring boot", "quarkus"):
            logger.info("Dockerfile template : Java/Spring Boot (multi-stage Maven+JRE)")
            return _dockerfile_java_spring(service, info)

        # Python → simple (FastAPI, Flask, Django)
        if lang == "python":
            logger.info("Dockerfile template : Python")
            return _dockerfile_python(service, info)

        # Node.js / Express pur
        if lang in ("javascript", "typescript") and fw in ("node", "express"):
            logger.info("Dockerfile template : Node.js")
            return _dockerfile_node(service, info)

        # Go / Rust → multi-stage générique
        if info.build_image:
            logger.info("Dockerfile template : multi-stage générique")
            return _dockerfile_multistage_generic(service, info)

        # Fallback template simple
        logger.info("Dockerfile template : simple (fallback)")
        return _dockerfile_simple(service, info)

    # Cas 3 : techno inconnue → LLM
    logger.info(
        "Techno '%s/%s' inconnue du registre → génération via LLM.",
        service.language, service.framework,
    )
    return _dockerfile_via_llm(service)
