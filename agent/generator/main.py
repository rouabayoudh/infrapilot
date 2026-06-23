"""
agent/generator.py
===================
Étape 2 du pipeline InfraPilot : prend un StackProfile et génère
tous les fichiers d'infrastructure dans specs/<project_name>/

Fichiers générés :
  <project_name>/
  ├── <service>/Dockerfile     ← un par service applicatif
  ├── docker-compose.yml
  ├── k8s/
  │   ├── <service>-deployment.yaml
  │   └── ingress.yaml
  └── .github/workflows/
      └── ci-cd.yml

Usage :
    from agent.models import StackProfile
    from agent.generator import generate

    profile = StackProfile(...)
    output_dir = generate(profile)
    print(f"Fichiers générés dans {output_dir}")
"""

import logging
from pathlib import Path

from agent.models import StackProfile
from agent.generator.dockerfiles import generate_dockerfile
from agent.generator.compose import generate_compose
from agent.generator.k8s import generate_k8s_manifests
from agent.generator.ci import generate_ci

logger = logging.getLogger("infrapilot.generator")

# Dossier de sortie : specs/<project_name>/
SPECS_DIR = Path("specs")


def generate(profile: StackProfile) -> Path:
    """
    Génère tous les fichiers d'infrastructure pour un StackProfile.

    Retourne le chemin du dossier de sortie (specs/<project_name>/).
    """
    project_name = profile.project_name.lower().replace(" ", "-")
    out_dir = SPECS_DIR / project_name
    out_dir.mkdir(parents=True, exist_ok=True)

    logger.info("Génération de l'infrastructure pour '%s' dans %s/",
                profile.project_name, out_dir)

    # ── 1. Dockerfiles ────────────────────────────────────────────────────
    for service in profile.services:
        content = generate_dockerfile(service)
        if content is None:
            # Service managé (MySQL, Redis...) → pas de Dockerfile
            logger.info("  [SKIP] %s — service managé, pas de Dockerfile", service.name)
            continue

        service_dir = out_dir / service.name
        service_dir.mkdir(exist_ok=True)
        dockerfile_path = service_dir / "Dockerfile"
        dockerfile_path.write_text(content, encoding="utf-8")
        logger.info("  [OK] %s/Dockerfile", service.name)

    # ── 2. docker-compose.yml ─────────────────────────────────────────────
    compose_content = generate_compose(profile)
    compose_path = out_dir / "docker-compose.yml"
    compose_path.write_text(compose_content, encoding="utf-8")
    logger.info("  [OK] docker-compose.yml")

    # ── 3. Manifestes Kubernetes ──────────────────────────────────────────
    k8s_dir = out_dir / "k8s"
    k8s_dir.mkdir(exist_ok=True)
    k8s_files = generate_k8s_manifests(profile)
    for filename, content in k8s_files.items():
        (k8s_dir / filename).write_text(content, encoding="utf-8")
    logger.info("  [OK] k8s/ (%d fichiers)", len(k8s_files))

    # ── 4. GitHub Actions workflow ────────────────────────────────────────
    ci_dir = out_dir / ".github" / "workflows"
    ci_dir.mkdir(parents=True, exist_ok=True)
    ci_content = generate_ci(profile)
    (ci_dir / "ci-cd.yml").write_text(ci_content, encoding="utf-8")
    logger.info("  [OK] .github/workflows/ci-cd.yml")

    # ── Résumé ────────────────────────────────────────────────────────────
    all_files = list(out_dir.rglob("*"))
    generated_files = [f for f in all_files if f.is_file()]
    logger.info(
        "Génération terminée : %d fichiers dans %s/",
        len(generated_files), out_dir,
    )

    return out_dir
