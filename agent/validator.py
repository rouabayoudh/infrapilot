import os
import subprocess
import time
import docker
from dataclasses import dataclass, field
from typing import Optional
from dotenv import load_dotenv

load_dotenv()

# ─────────────────────────────────────────
# Structures de résultats
# ─────────────────────────────────────────

@dataclass
class StepResult:
    success: bool
    step: str
    message: str
    logs: str = ""

@dataclass
class ValidationResult:
    success: bool
    steps: list = field(default_factory=list)
    failed_step: Optional[str] = None
    error_logs: str = ""

    def add_step(self, result: StepResult):
        self.steps.append(result)
        if not result.success:
            self.success = False
            self.failed_step = result.step
            self.error_logs = result.logs

# ─────────────────────────────────────────
# Validator principal
# ─────────────────────────────────────────

class Validator:

    def __init__(
        self,
        cluster_name: str = "infrapilot-sandbox",
        timeout: int = 300
    ):
        self.cluster_name = cluster_name
        self.timeout = timeout
        self.docker_client = docker.from_env()

    # ─────────────────────────────────────
    # Étape 1 — Build Docker
    # ─────────────────────────────────────

    def build_image(self, service_name: str, context_path: str, image_tag: str) -> StepResult:
        """Build une image Docker pour un service"""
        print(f"[Validator] Building {service_name} → {image_tag} ...")

        try:
            _, logs = self.docker_client.images.build(
                path=context_path,
                tag=image_tag,
                rm=True,
                forcerm=True
            )
            log_output = ""
            for log in logs:
                if "stream" in log:
                    log_output += log["stream"]

            print(f"[Validator] ✅ Build OK : {image_tag}")
            return StepResult(
                success=True,
                step=f"build_{service_name}",
                message=f"Image {image_tag} built successfully",
                logs=log_output
            )

        except docker.errors.BuildError as e:
            logs = "\n".join([str(l) for l in e.build_log])
            print(f"[Validator] ❌ Build FAILED : {image_tag}")
            print(f"[Validator] Error: {str(e)}")
            return StepResult(
                success=False,
                step=f"build_{service_name}",
                message=str(e),
                logs=logs
            )

    # ─────────────────────────────────────
    # Étape 2 — Load dans kind
    # ─────────────────────────────────────

    def load_image_to_kind(self, image_tag: str) -> StepResult:
        """Charge une image Docker dans le cluster kind"""
        print(f"[Validator] Loading {image_tag} into kind ...")

        result = subprocess.run(
            ["kind", "load", "docker-image", image_tag,
             "--name", self.cluster_name],
            capture_output=True,
            text=True
        )

        if result.returncode == 0:
            print(f"[Validator] ✅ Loaded : {image_tag}")
            return StepResult(
                success=True,
                step=f"load_{image_tag}",
                message=f"Image {image_tag} loaded into kind",
                logs=result.stdout
            )
        else:
            print(f"[Validator] ❌ Load FAILED : {image_tag}")
            return StepResult(
                success=False,
                step=f"load_{image_tag}",
                message=result.stderr,
                logs=result.stderr
            )

    # ─────────────────────────────────────
    # Étape 3 — Déploiement Kubernetes
    # ─────────────────────────────────────

    def deploy_to_k8s(self, k8s_dir: str) -> StepResult:
        """Applique les manifestes Kubernetes"""
        print(f"[Validator] Deploying manifests from {k8s_dir} ...")

        result = subprocess.run(
            ["kubectl", "apply", "-f", k8s_dir,
             "--context", f"kind-{self.cluster_name}"],
            capture_output=True,
            text=True
        )

        if result.returncode == 0:
            print(f"[Validator] ✅ Manifests applied")
            return StepResult(
                success=True,
                step="deploy_k8s",
                message="Manifests applied successfully",
                logs=result.stdout
            )
        else:
            print(f"[Validator] ❌ Deploy FAILED")
            return StepResult(
                success=False,
                step="deploy_k8s",
                message=result.stderr,
                logs=result.stderr
            )

    # ─────────────────────────────────────
    # Étape 4 — Vérification des pods
    # ─────────────────────────────────────

    def check_pods(self, project_name: str) -> StepResult:
        """Vérifie que les pods sont Running"""
        print(f"[Validator] Waiting for pods to be ready (timeout: {self.timeout}s) ...")

        result = subprocess.run(
            [
                "kubectl", "wait",
                "--for=condition=ready", "pod",
                "-l", f"project={project_name}",
                f"--timeout={self.timeout}s",
                "--context", f"kind-{self.cluster_name}"
            ],
            capture_output=True,
            text=True
        )

        if result.returncode == 0:
            print(f"[Validator] ✅ All pods are Ready")
            return StepResult(
                success=True,
                step="check_pods",
                message="All pods are Running and Ready",
                logs=result.stdout
            )
        else:
            # Récupère les logs des pods en erreur
            logs = self._get_pod_logs(project_name)
            print(f"[Validator] ❌ Pods not ready")
            return StepResult(
                success=False,
                step="check_pods",
                message="Pods failed to become ready",
                logs=logs
            )

    def _get_pod_logs(self, project_name: str) -> str:
        """Récupère les logs des pods pour le corrector"""
        result = subprocess.run(
            [
                "kubectl", "describe", "pods",
                "-l", f"project={project_name}",
                "--context", f"kind-{self.cluster_name}"
            ],
            capture_output=True,
            text=True
        )
        return result.stdout[:5000]

    # ─────────────────────────────────────
    # Point d'entrée principal
    # ─────────────────────────────────────

    def validate(self, output_dir: str, services: list, project_name: str) -> ValidationResult:
        """
        Valide toute l'infrastructure générée.
        
        Args:
            output_dir   : dossier contenant les fichiers générés
            services     : liste des services avec Dockerfile
            project_name : nom du projet (pour les labels K8s)
        """
        print(f"\n[Validator] Starting validation for '{project_name}'")
        print(f"[Validator] Output dir: {output_dir}")
        print(f"[Validator] Services  : {services}")

        result = ValidationResult(success=True)

        # Étape 1 + 2 — Build et Load chaque service
        for service in services:
            dockerfile_path = os.path.join(output_dir, service)

            # Skip si pas de Dockerfile (service managé comme MySQL)
            if not os.path.exists(os.path.join(dockerfile_path, "Dockerfile")):
                print(f"[Validator] Skipping {service} — no Dockerfile")
                continue

            image_tag = f"{project_name}-{service}:latest"

            # Build
            build_result = self.build_image(service, dockerfile_path, image_tag)
            result.add_step(build_result)
            if not build_result.success:
                return result

            # Load dans kind
            load_result = self.load_image_to_kind(image_tag)
            result.add_step(load_result)
            if not load_result.success:
                return result

        # Étape 3 — Déploiement K8s
        k8s_dir = os.path.join(output_dir, "k8s")
        deploy_result = self.deploy_to_k8s(k8s_dir)
        result.add_step(deploy_result)
        if not deploy_result.success:
            return result

        # Étape 4 — Vérification pods
        check_result = self.check_pods(project_name)
        result.add_step(check_result)

        # Résumé final
        print(f"\n[Validator] {'✅ VALIDATION PASSED' if result.success else '❌ VALIDATION FAILED'}")
        for step in result.steps:
            status = "✅" if step.success else "❌"
            print(f"  {status} {step.step}: {step.message}")

        return result
