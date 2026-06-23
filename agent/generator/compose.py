"""
agent/generator/compose.py
============================
Génère le contenu du fichier docker-compose.yml à partir du StackProfile.

Le docker-compose.yml assemble tous les services en un seul fichier pour
les démarrer ensemble avec : docker compose up

Ce qu'il gère :
- Ordre de démarrage (depends_on + healthchecks)
- Ports exposés (host:container)
- Volumes persistants (pour les bases de données)
- Variables d'environnement par service
- Réseau Docker partagé entre les services
"""

import yaml
from agent.models import StackProfile, ServiceProfile
from agent.generator.stack_registry import resolve


def _build_service_block(service: ServiceProfile, project_name: str) -> dict:
    """
    Construit le bloc YAML d'un service pour docker-compose.

    Deux cas :
    - Service managé (MySQL, Redis...) : utilise l'image officielle directement
    - Service applicatif : référence le Dockerfile dans son sous-dossier
    """
    info, found = resolve(service.language, service.framework)
    block = {}

    # --- Image ou build ---
    if info.is_managed:
        # Service managé : on utilise directement l'image officielle
        # Pas de Dockerfile, pas de build nécessaire
        block["image"] = info.base_image
    else:
        # Service applicatif : on référence le Dockerfile dans son dossier
        block["build"] = {
            "context": f"./{service.name}",
            "dockerfile": "Dockerfile",
        }
        block["image"] = f"{project_name}-{service.name}:latest"

    # --- Nom du conteneur ---
    block["container_name"] = f"{project_name}-{service.name}"

    # --- Ports exposés ---
    # Format "host:container" — on expose le même port sur l'hôte et dans
    # le conteneur pour simplifier le développement local
    if service.port:
        block["ports"] = [f"{service.port}:{service.port}"]

    # --- Variables d'environnement ---
    # On fusionne : variables du registre (défauts) + variables du service
    env = {**info.default_env, **service.env_vars}
    if env:
        block["environment"] = env

    # --- Volumes persistants ---
    # Uniquement pour les services qui ont besoin de persistance (DB)
    volume_path = service.volume_path or info.default_volume
    if volume_path:
        volume_name = f"{service.name}_data"
        block["volumes"] = [f"{volume_name}:{volume_path}"]

    # --- Dépendances et ordre de démarrage ---
    # depends_on avec condition: service_healthy garantit que le service
    # attendu est vraiment prêt (pas juste démarré) avant de lancer celui-ci
    if service.depends_on:
        block["depends_on"] = {
            dep: {"condition": "service_healthy"}
            for dep in service.depends_on
        }

    # --- Healthcheck ---
    # Permet à Docker de savoir quand le service est vraiment prêt
    # (utilisé par depends_on condition: service_healthy ci-dessus)
    if info.is_managed:
        fw = (service.framework or "").lower()
        if fw == "mysql":
            block["healthcheck"] = {
                "test": ["CMD", "mysqladmin", "ping", "-h", "localhost"],
                "interval": "10s",
                "timeout": "5s",
                "retries": 5,
            }
        elif fw in ("postgresql", "postgres"):
            block["healthcheck"] = {
                "test": ["CMD-SHELL", "pg_isready -U appuser"],
                "interval": "10s",
                "timeout": "5s",
                "retries": 5,
            }
        elif fw == "redis":
            block["healthcheck"] = {
                "test": ["CMD", "redis-cli", "ping"],
                "interval": "10s",
                "timeout": "5s",
                "retries": 5,
            }
    else:
        # Healthcheck HTTP générique pour les services applicatifs
        port = service.port or info.default_port
        block["healthcheck"] = {
            "test": ["CMD-SHELL", f"curl -f http://localhost:{port}/ || exit 1"],
            "interval": "30s",
            "timeout": "10s",
            "retries": 3,
            "start_period": "40s",
        }

    # --- Réseau ---
    block["networks"] = ["app-network"]

    # --- Politique de redémarrage ---
    block["restart"] = "unless-stopped"

    return block


def generate_compose(profile: StackProfile) -> str:
    """
    Génère le contenu complet du docker-compose.yml pour un StackProfile.
    Retourne une string YAML prête à écrire dans un fichier.
    """
    project_name = profile.project_name.lower().replace(" ", "-")

    # --- Construction des blocs services ---
    services_dict = {}
    for service in profile.services:
        services_dict[service.name] = _build_service_block(service, project_name)

    # --- Volumes nommés (pour la persistance des données) ---
    # Docker gère ces volumes en dehors du cycle de vie des conteneurs :
    # un `docker compose down` ne les supprime pas (contrairement aux conteneurs)
    volumes_dict = {}
    for service in profile.services:
        info, _ = resolve(service.language, service.framework)
        volume_path = service.volume_path or info.default_volume
        if volume_path:
            volume_name = f"{service.name}_data"
            volumes_dict[volume_name] = {"driver": "local"}

    # --- Structure finale du docker-compose ---
    compose = {
        "version": "3.8",
        "services": services_dict,
        "networks": {
            "app-network": {
                "driver": "bridge",
                # Réseau bridge isolé : les services peuvent se parler
                # par leur nom (ex: "database") mais sont isolés du reste
            }
        },
    }

    if volumes_dict:
        compose["volumes"] = volumes_dict

    # --- Génération YAML ---
    # default_flow_style=False : format lisible multi-lignes
    # allow_unicode=True       : garde les caractères UTF-8 (accents, etc.)
    # sort_keys=False          : garde l'ordre logique (image avant ports, etc.)
    header = (
        f"# docker-compose.yml — généré par InfraPilot\n"
        f"# Projet : {profile.project_name}\n"
        f"# Description : {profile.description}\n"
        f"#\n"
        f"# Démarrage : docker compose up -d\n"
        f"# Arrêt     : docker compose down\n"
        f"# Logs      : docker compose logs -f\n\n"
    )

    return header + yaml.dump(
        compose,
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=False,
    )
