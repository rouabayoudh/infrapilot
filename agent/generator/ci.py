"""
agent/generator/ci.py
======================
Génère le workflow GitHub Actions CI/CD pour le projet.

Ce workflow se déclenche automatiquement à chaque git push sur main et :
1. Build les images Docker de chaque service
2. Les pousse sur Docker Hub
3. Déploie sur Kubernetes via kubectl

POURQUOI GITHUB ACTIONS ?
C'est l'outil CI/CD le plus utilisé avec GitHub. Il s'intègre directement
dans le repo, pas besoin de serveur Jenkins ou autre outil externe.
Le fichier YAML est versionné avec le code — le pipeline évolue avec le projet.
"""

import yaml
from agent.models import StackProfile, ServiceProfile, ServiceType
from agent.generator.stack_registry import resolve


def _build_step(service: ServiceProfile, project_name: str) -> list[dict]:
    """
    Génère les steps GitHub Actions pour builder et pusher
    l'image Docker d'un service.
    """
    info, _ = resolve(service.language, service.framework)

    # Les services managés (MySQL, Redis...) utilisent une image officielle
    # directement dans docker-compose — pas besoin de les builder/pusher
    if info.is_managed:
        return []

    image_name = f"${{{{ secrets.DOCKERHUB_USERNAME }}}}/{project_name}-{service.name}"

    return [
        {
            "name": f"Build image {service.name}",
            "uses": "docker/build-push-action@v5",
            "with": {
                "context": f"./{service.name}",
                "push": True,
                "tags": f"{image_name}:${{{{ github.sha }}}},{image_name}:latest",
            },
        }
    ]


def generate_ci(profile: StackProfile) -> str:
    """
    Génère le contenu du fichier .github/workflows/ci-cd.yml

    Structure du workflow :
    - Trigger : push sur main ou pull_request
    - Job 1 (test)   : lance les tests unitaires
    - Job 2 (build)  : build et push les images Docker
    - Job 3 (deploy) : déploie sur Kubernetes
    """
    project_name = profile.project_name.lower().replace(" ", "-")

    # --- Étapes de build pour chaque service applicatif ---
    build_steps = []
    for service in profile.services:
        build_steps.extend(_build_step(service, project_name))

    # --- Étapes de déploiement K8s ---
    # On applique tous les manifestes du dossier k8s/
    deploy_steps = [
        {
            "name": "Configure kubectl",
            "uses": "azure/k8s-set-context@v3",
            "with": {
                "method": "kubeconfig",
                "kubeconfig": "${{ secrets.KUBECONFIG }}",
            },
        },
        {
            "name": "Deploy to Kubernetes",
            "run": "kubectl apply -f k8s/",
        },
        {
            "name": "Wait for rollout",
            "run": "\n".join([
                f"kubectl rollout status deployment/{s.name} --timeout=120s"
                for s in profile.services
                if s.type in (ServiceType.BACKEND, ServiceType.FRONTEND,
                              "backend", "frontend")
            ]),
        },
    ]

    workflow = {
        "name": f"CI/CD — {profile.project_name}",

        # Déclencheurs : push sur main ET pull requests
        "on": {
            "push": {"branches": ["main"]},
            "pull_request": {"branches": ["main"]},
        },

        "jobs": {

            # ── Job 1 : Tests ──────────────────────────────────────────────
            "test": {
                "name": "Run tests",
                "runs-on": "ubuntu-latest",
                "steps": [
                    {
                        "name": "Checkout code",
                        "uses": "actions/checkout@v4",
                    },
                    {
                        "name": "Set up Docker Buildx",
                        "uses": "docker/setup-buildx-action@v3",
                    },
                    {
                        "name": "Build services for testing",
                        "run": "docker compose build",
                    },
                    {
                        "name": "Run tests",
                        "run": "docker compose run --rm backend mvn test",
                    },
                ],
            },

            # ── Job 2 : Build & Push ───────────────────────────────────────
            "build": {
                "name": "Build & Push Docker images",
                "runs-on": "ubuntu-latest",
                "needs": "test",  # attend que les tests passent
                # Ne tourne que sur push (pas sur pull_request)
                "if": "github.event_name == 'push'",
                "steps": [
                    {
                        "name": "Checkout code",
                        "uses": "actions/checkout@v4",
                    },
                    {
                        "name": "Set up Docker Buildx",
                        "uses": "docker/setup-buildx-action@v3",
                    },
                    {
                        "name": "Login to Docker Hub",
                        "uses": "docker/login-action@v3",
                        "with": {
                            "username": "${{ secrets.DOCKERHUB_USERNAME }}",
                            "password": "${{ secrets.DOCKERHUB_TOKEN }}",
                        },
                    },
                    *build_steps,  # steps de build par service
                ],
            },

            # ── Job 3 : Deploy ─────────────────────────────────────────────
            "deploy": {
                "name": "Deploy to Kubernetes",
                "runs-on": "ubuntu-latest",
                "needs": "build",  # attend que le build soit terminé
                "if": "github.event_name == 'push'",
                "steps": [
                    {
                        "name": "Checkout code",
                        "uses": "actions/checkout@v4",
                    },
                    *deploy_steps,
                ],
            },
        },
    }

    header = (
        f"# .github/workflows/ci-cd.yml — généré par InfraPilot\n"
        f"# Projet : {profile.project_name}\n"
        f"#\n"
        f"# Secrets GitHub à configurer dans Settings → Secrets :\n"
        f"#   DOCKERHUB_USERNAME : ton nom d'utilisateur Docker Hub\n"
        f"#   DOCKERHUB_TOKEN    : ton token d'accès Docker Hub\n"
        f"#   KUBECONFIG         : contenu de ~/.kube/config (base64)\n\n"
    )

    return header + yaml.dump(
        workflow,
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=False,
    )
