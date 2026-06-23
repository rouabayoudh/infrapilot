"""
agent/generator/stack_registry.py
===================================
Registre générique des stacks techniques : mappe chaque combinaison
langage/framework vers les informations nécessaires pour générer un
Dockerfile correct.

POURQUOI CE FICHIER EXISTE :
generator.py doit produire des Dockerfiles pour React, Spring Boot, MySQL,
Node.js, Flask, etc. Sans registre centralisé, on aurait un énorme if/elif
dans le code. Avec le registre, generator.py consulte juste la "recette"
de la techno et l'applique — ajouter une nouvelle techno = ajouter une
entrée dans ce fichier, sans toucher au reste du code.

STRUCTURE D'UNE ENTRÉE :
Chaque entrée est un StackInfo qui décrit comment builder et runner
un service de ce type dans un conteneur Docker.
"""

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class StackInfo:
    """
    Recette Docker pour une technologie donnée.
    Tous les champs sont utilisés par dockerfiles.py pour générer
    le Dockerfile approprié.
    """

    # --- Image Docker ---
    base_image: str
    """Image de base Docker (ex: 'node:20-alpine', 'eclipse-temurin:17-jdk').
    Choisie pour être légère (alpine quand possible) et récente mais stable."""

    build_image: Optional[str] = None
    """Image utilisée pour le BUILD uniquement, dans un Dockerfile multi-stage.
    None = pas de multi-stage (l'image de base sert aussi au build).
    Ex: 'maven:3.9-eclipse-temurin-17' pour builder le .jar Java,
    puis 'eclipse-temurin:17-jre-alpine' pour le runner final (plus léger)."""

    # --- Répertoire de travail dans le conteneur ---
    workdir: str = "/app"
    """Répertoire de travail dans le conteneur. Convention : /app pour la
    plupart des services applicatifs."""

    # --- Fichiers de dépendances à copier EN PREMIER ---
    dependency_files: list[str] = field(default_factory=list)
    """Fichiers décrivant les dépendances à copier avant le reste du code
    source. OPTIMISATION CACHE DOCKER CRITIQUE : en copiant ces fichiers
    séparément et en lançant l'installation des dépendances avant de copier
    le code source, Docker peut réutiliser le layer du cache si seul le code
    a changé (pas les dépendances). Sans cette optimisation, chaque rebuild
    réinstalle toutes les dépendances depuis zéro.
    Ex: ['package.json', 'package-lock.json'] pour Node.js"""

    # --- Commandes ---
    install_command: Optional[str] = None
    """Commande d'installation des dépendances (ex: 'npm ci', 'pip install -r requirements.txt').
    None pour les services sans étape d'installation (ex: bases de données
    qui utilisent directement leur image officielle)."""

    build_command: Optional[str] = None
    """Commande de build de l'artefact déployable (ex: 'npm run build',
    'mvn clean package -DskipTests'). None si pas de step de build."""

    start_command: str = ""
    """Commande de démarrage du service (CMD dans le Dockerfile).
    Vide pour les services qui utilisent l'entrypoint de leur image officielle."""

    # --- Port ---
    default_port: int = 8080
    """Port d'écoute par défaut. Utilisé si le StackProfile ne fournit pas
    de port explicite pour ce service."""

    # --- Variables d'environnement par défaut ---
    default_env: dict[str, str] = field(default_factory=dict)
    """Variables d'environnement systématiquement injectées pour cette techno
    (ex: NODE_ENV=production pour Node.js, JAVA_OPTS pour Spring Boot)."""

    # --- Volume ---
    default_volume: Optional[str] = None
    """Chemin à monter en volume persistant si applicable (ex: /var/lib/mysql).
    None si pas de persistance nécessaire."""

    # --- Type de service ---
    is_managed: bool = False
    """True si le service utilise directement une image officielle sans
    Dockerfile personnalisé (ex: MySQL, PostgreSQL, Redis). Dans ce cas,
    generator.py ne génère PAS de Dockerfile pour ce service — il utilise
    directement l'image dans docker-compose."""


# ---------------------------------------------------------------------------
# Le registre principal
# Clé : (language.lower(), framework.lower()) ou (None, framework.lower())
# pour les services sans langage (bases de données, etc.)
# La recherche se fait dans _resolve() ci-dessous.
# ---------------------------------------------------------------------------

_REGISTRY: dict[tuple[Optional[str], Optional[str]], StackInfo] = {

    # -------------------------------------------------------------------------
    # FRONTEND
    # -------------------------------------------------------------------------

    ("javascript", "react"): StackInfo(
        # Multi-stage : builder avec Node pour npm run build,
        # puis servir le build statique avec nginx (image 10x plus légère)
        base_image="nginx:alpine",
        build_image="node:20-alpine",
        workdir="/app",
        dependency_files=["package.json", "package-lock.json"],
        install_command="npm ci",
        build_command="npm run build",
        # nginx sert les fichiers statiques depuis /usr/share/nginx/html
        # (la commande de start est gérée par l'image nginx elle-même)
        start_command="",
        default_port=80,
        default_env={"NODE_ENV": "production"},
    ),

    ("javascript", "vue"): StackInfo(
        base_image="nginx:alpine",
        build_image="node:20-alpine",
        workdir="/app",
        dependency_files=["package.json", "package-lock.json"],
        install_command="npm ci",
        build_command="npm run build",
        start_command="",
        default_port=80,
        default_env={"NODE_ENV": "production"},
    ),

    ("javascript", "angular"): StackInfo(
        base_image="nginx:alpine",
        build_image="node:20-alpine",
        workdir="/app",
        dependency_files=["package.json", "package-lock.json"],
        install_command="npm ci",
        build_command="npm run build -- --configuration production",
        start_command="",
        default_port=80,
        default_env={"NODE_ENV": "production"},
    ),

    # Node.js pur (API ou SSR sans framework frontend spécifique)
    ("javascript", "node"): StackInfo(
        base_image="node:20-alpine",
        workdir="/app",
        dependency_files=["package.json", "package-lock.json"],
        install_command="npm ci --only=production",
        start_command="node server.js",
        default_port=3000,
        default_env={"NODE_ENV": "production"},
    ),

    ("javascript", "express"): StackInfo(
        base_image="node:20-alpine",
        workdir="/app",
        dependency_files=["package.json", "package-lock.json"],
        install_command="npm ci --only=production",
        start_command="node index.js",
        default_port=3000,
        default_env={"NODE_ENV": "production"},
    ),

    ("typescript", "react"): StackInfo(
        base_image="nginx:alpine",
        build_image="node:20-alpine",
        workdir="/app",
        dependency_files=["package.json", "package-lock.json"],
        install_command="npm ci",
        build_command="npm run build",
        start_command="",
        default_port=80,
        default_env={"NODE_ENV": "production"},
    ),

    # -------------------------------------------------------------------------
    # BACKEND — JVM
    # -------------------------------------------------------------------------

    ("java", "spring boot"): StackInfo(
        # Multi-stage : maven pour builder le .jar, puis JRE alpine (léger)
        # pour l'exécution. Le JDK (~200MB) n'est pas dans l'image finale,
        # seulement le JRE (~80MB).
        base_image="eclipse-temurin:17-jre-alpine",
        build_image="maven:3.9-eclipse-temurin-17",
        workdir="/app",
        dependency_files=["pom.xml"],
        install_command=None,  # maven télécharge les dépendances pendant le build
        build_command="mvn clean package -DskipTests",
        start_command="java -jar app.jar",
        default_port=8080,
        default_env={
            "JAVA_OPTS": "-Xmx512m -Xms256m",
            "SPRING_PROFILES_ACTIVE": "prod",
        },
    ),

    ("java", "quarkus"): StackInfo(
        base_image="eclipse-temurin:17-jre-alpine",
        build_image="maven:3.9-eclipse-temurin-17",
        workdir="/app",
        dependency_files=["pom.xml"],
        build_command="mvn clean package -DskipTests",
        start_command="java -jar quarkus-run.jar",
        default_port=8080,
        default_env={"JAVA_OPTS": "-Xmx512m"},
    ),

    ("java", "gradle"): StackInfo(
        base_image="eclipse-temurin:17-jre-alpine",
        build_image="gradle:8-jdk17",
        workdir="/app",
        dependency_files=["build.gradle", "settings.gradle"],
        build_command="gradle build -x test",
        start_command="java -jar build/libs/app.jar",
        default_port=8080,
        default_env={"JAVA_OPTS": "-Xmx512m"},
    ),

    # -------------------------------------------------------------------------
    # BACKEND — Python
    # -------------------------------------------------------------------------

    ("python", "fastapi"): StackInfo(
        base_image="python:3.11-slim",
        workdir="/app",
        dependency_files=["requirements.txt"],
        install_command="pip install --no-cache-dir -r requirements.txt",
        start_command="uvicorn main:app --host 0.0.0.0 --port 8000",
        default_port=8000,
        default_env={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"},
    ),

    ("python", "flask"): StackInfo(
        base_image="python:3.11-slim",
        workdir="/app",
        dependency_files=["requirements.txt"],
        install_command="pip install --no-cache-dir -r requirements.txt",
        start_command="gunicorn -w 4 -b 0.0.0.0:5000 app:app",
        default_port=5000,
        default_env={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"},
    ),

    ("python", "django"): StackInfo(
        base_image="python:3.11-slim",
        workdir="/app",
        dependency_files=["requirements.txt"],
        install_command="pip install --no-cache-dir -r requirements.txt",
        start_command="gunicorn -w 4 -b 0.0.0.0:8000 config.wsgi:application",
        default_port=8000,
        default_env={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"},
    ),

    # -------------------------------------------------------------------------
    # BACKEND — PHP / Ruby / Go
    # -------------------------------------------------------------------------

    ("php", "laravel"): StackInfo(
        base_image="php:8.2-fpm-alpine",
        workdir="/var/www/html",
        dependency_files=["composer.json", "composer.lock"],
        install_command="composer install --no-dev --optimize-autoloader",
        start_command="php-fpm",
        default_port=9000,
    ),

    ("ruby", "rails"): StackInfo(
        base_image="ruby:3.2-alpine",
        workdir="/app",
        dependency_files=["Gemfile", "Gemfile.lock"],
        install_command="bundle install --without development test",
        start_command="bundle exec rails server -b 0.0.0.0",
        default_port=3000,
        default_env={"RAILS_ENV": "production"},
    ),

    ("go", "gin"): StackInfo(
        base_image="alpine:3.18",
        build_image="golang:1.21-alpine",
        workdir="/app",
        dependency_files=["go.mod", "go.sum"],
        install_command="go mod download",
        build_command="go build -o main .",
        start_command="./main",
        default_port=8080,
    ),

    # -------------------------------------------------------------------------
    # BASES DE DONNÉES — services managés (is_managed=True)
    # Pas de Dockerfile généré, l'image officielle est utilisée directement.
    # -------------------------------------------------------------------------

    (None, "mysql"): StackInfo(
        base_image="mysql:8",
        is_managed=True,
        default_port=3306,
        default_volume="/var/lib/mysql",
        default_env={
            "MYSQL_ROOT_PASSWORD": "rootpassword",
            "MYSQL_DATABASE": "appdb",
            "MYSQL_USER": "appuser",
            "MYSQL_PASSWORD": "apppassword",
        },
        start_command="",
    ),

    (None, "postgresql"): StackInfo(
        base_image="postgres:15-alpine",
        is_managed=True,
        default_port=5432,
        default_volume="/var/lib/postgresql/data",
        default_env={
            "POSTGRES_DB": "appdb",
            "POSTGRES_USER": "appuser",
            "POSTGRES_PASSWORD": "apppassword",
        },
        start_command="",
    ),

    (None, "postgres"): StackInfo(  # alias fréquent
        base_image="postgres:15-alpine",
        is_managed=True,
        default_port=5432,
        default_volume="/var/lib/postgresql/data",
        default_env={
            "POSTGRES_DB": "appdb",
            "POSTGRES_USER": "appuser",
            "POSTGRES_PASSWORD": "apppassword",
        },
        start_command="",
    ),

    (None, "mongodb"): StackInfo(
        base_image="mongo:7",
        is_managed=True,
        default_port=27017,
        default_volume="/data/db",
        default_env={
            "MONGO_INITDB_ROOT_USERNAME": "appuser",
            "MONGO_INITDB_ROOT_PASSWORD": "apppassword",
        },
        start_command="",
    ),

    (None, "redis"): StackInfo(
        base_image="redis:7-alpine",
        is_managed=True,
        default_port=6379,
        default_volume="/data",
        start_command="",
    ),

    (None, "rabbitmq"): StackInfo(
        base_image="rabbitmq:3-management-alpine",
        is_managed=True,
        default_port=5672,
        default_env={
            "RABBITMQ_DEFAULT_USER": "appuser",
            "RABBITMQ_DEFAULT_PASS": "apppassword",
        },
        start_command="",
    ),
}

# ---------------------------------------------------------------------------
# Fallback générique
# Utilisé quand la techno n'est pas dans le registre.
# generator.py appellera alors le LLM pour compléter les infos manquantes.
# ---------------------------------------------------------------------------

_FALLBACK = StackInfo(
    base_image="ubuntu:22.04",
    workdir="/app",
    start_command="",
    default_port=8080,
)


# ---------------------------------------------------------------------------
# Fonction de résolution — interface publique du registre
# ---------------------------------------------------------------------------

def resolve(language: Optional[str], framework: Optional[str]) -> tuple[StackInfo, bool]:
    """
    Retourne le StackInfo correspondant à la combinaison langage/framework.

    Stratégie de recherche (du plus précis au plus général) :
    1. (language, framework) exact          → ex: ("java", "spring boot")
    2. (None, framework) exact              → ex: (None, "mysql") pour les DB
    3. (language, None)                     → ex: ("python", None)
    4. Fallback générique                   → ubuntu:22.04, generator appellera le LLM

    Retourne : (StackInfo, found: bool)
    found=True  → techno connue, templates complets disponibles
    found=False → techno inconnue, generator.py activera le LLM pour compléter
    """
    lang = language.lower() if language else None
    fw = framework.lower() if framework else None

    # 1. Match exact (language + framework)
    if lang and fw and (lang, fw) in _REGISTRY:
        return _REGISTRY[(lang, fw)], True

    # 2. Match framework seul (pour les DB et services sans langage)
    if fw and (None, fw) in _REGISTRY:
        return _REGISTRY[(None, fw)], True

    # 3. Match langage seul (framework inconnu)
    if lang and (lang, None) in _REGISTRY:
        return _REGISTRY[(lang, None)], True

    # 4. Fallback : techno inconnue → le LLM complètera
    return _FALLBACK, False


def list_supported() -> list[str]:
    """Retourne la liste des technologies supportées nativement (sans LLM)."""
    result = []
    for (lang, fw) in _REGISTRY:
        parts = [p for p in [lang, fw] if p]
        result.append(" + ".join(parts) if parts else "unknown")
    return sorted(result)
