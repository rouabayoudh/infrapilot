"""
agent/generator/k8s.py
========================
Génère les manifestes Kubernetes pour chaque service du StackProfile.

Pour chaque service on génère un fichier YAML contenant deux objets K8s :

1. Deployment : décrit COMMENT déployer le service
   - Quelle image Docker utiliser
   - Combien de replicas (copies du conteneur)
   - Les variables d'environnement
   - Les ressources CPU/mémoire allouées
   - Les health checks (liveness + readiness probes)

2. Service : décrit COMMENT exposer le Deployment sur le réseau interne
   - ClusterIP : accessible uniquement à l'intérieur du cluster (DB, backend)
   - NodePort  : accessible depuis l'extérieur via un port du nœud (frontend)

On génère aussi un Ingress : point d'entrée HTTP unique vers l'extérieur
qui route les requêtes vers les bons services selon l'URL.

POURQUOI KUBERNETES EN PLUS DE DOCKER COMPOSE ?
Docker Compose = outil de développement local, un seul serveur.
Kubernetes = outil de production, multi-serveurs, auto-scaling,
             auto-healing (redémarre les pods crashés), rolling updates.
"""

import yaml
from agent.models import StackProfile, ServiceProfile, ServiceType
from agent.generator.stack_registry import resolve


def _deployment_manifest(service: ServiceProfile, project_name: str) -> dict:
    """
    Génère le manifeste Kubernetes Deployment pour un service.

    Un Deployment dit à Kubernetes :
    - Quelle image lancer
    - Combien de copies (replicas)
    - Comment vérifier que le service est vivant (probes)
    - Combien de CPU/RAM allouer
    """
    info, _ = resolve(service.language, service.framework)
    port = service.port or info.default_port
    image = (
        info.base_image
        if info.is_managed
        else f"{project_name}-{service.name}:latest"
    )

    # Variables d'environnement : registre + service
    env_vars = []
    for k, v in {**info.default_env, **service.env_vars}.items():
        env_vars.append({"name": k, "value": str(v)})

    # Health probes :
    # - readinessProbe : le pod est-il prêt à recevoir du trafic ?
    #   (K8s ne lui envoie pas de requêtes tant que ce n'est pas True)
    # - livenessProbe  : le pod est-il encore vivant ?
    #   (K8s le redémarre si ce n'est pas True)
    fw = (service.framework or "").lower()
    if fw in ("mysql", "postgresql", "postgres"):
        # Pour les DB : on vérifie avec une commande TCP plutôt que HTTP
        probe = {
            "tcpSocket": {"port": port},
            "initialDelaySeconds": 30,
            "periodSeconds": 10,
            "timeoutSeconds": 5,
            "failureThreshold": 5,
        }
    else:
        # Pour les services HTTP : on vérifie avec une requête GET
        probe = {
            "httpGet": {"path": "/", "port": port},
            "initialDelaySeconds": 30,
            "periodSeconds": 10,
            "timeoutSeconds": 5,
            "failureThreshold": 3,
        }

    # Ressources allouées au conteneur
    # requests = minimum garanti, limits = maximum autorisé
    # Ces valeurs sont conservatrices pour un cluster kind local
    if service.type in (ServiceType.DATABASE, "database"):
        resources = {
            "requests": {"memory": "256Mi", "cpu": "250m"},
            "limits":   {"memory": "512Mi", "cpu": "500m"},
        }
    elif service.type in (ServiceType.BACKEND, "backend"):
        resources = {
            "requests": {"memory": "256Mi", "cpu": "250m"},
            "limits":   {"memory": "512Mi", "cpu": "500m"},
        }
    else:
        resources = {
            "requests": {"memory": "64Mi",  "cpu": "100m"},
            "limits":   {"memory": "128Mi", "cpu": "200m"},
        }

    # Volume pour persistance (bases de données)
    volume_path = service.volume_path or info.default_volume
    volume_mounts = []
    volumes = []
    if volume_path:
        volume_mounts = [{"name": f"{service.name}-storage", "mountPath": volume_path}]
        volumes = [{
            "name": f"{service.name}-storage",
            "persistentVolumeClaim": {"claimName": f"{service.name}-pvc"},
        }]

    container = {
        "name": service.name,
        "image": image,
        "imagePullPolicy": "IfNotPresent",  # utilise l'image locale si dispo (important pour kind)
        "ports": [{"containerPort": port}],
        "readinessProbe": probe,
        "livenessProbe": probe,
        "resources": resources,
    }
    if env_vars:
        container["env"] = env_vars
    if volume_mounts:
        container["volumeMounts"] = volume_mounts

    spec = {
        "replicas": 1,
        "selector": {"matchLabels": {"app": service.name}},
        "template": {
            "metadata": {"labels": {"app": service.name}},
            "spec": {"containers": [container]},
        },
    }
    if volumes:
        spec["template"]["spec"]["volumes"] = volumes

    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {
            "name": service.name,
            "namespace": "default",
            "labels": {
                "app": service.name,
                "project": project_name,
            },
        },
        "spec": spec,
    }


def _service_manifest(service: ServiceProfile, project_name: str) -> dict:
    """
    Génère le manifeste Kubernetes Service pour un service.

    Un Service K8s expose un Deployment sur le réseau interne du cluster.
    C'est grâce aux Services que les pods peuvent se parler par nom
    (ex: le backend parle à "database:3306" et K8s résout l'IP du pod DB).

    Type ClusterIP : accessible uniquement à l'intérieur du cluster.
    C'est suffisant pour les DB et backends — seul le frontend a besoin
    d'être exposé vers l'extérieur, via l'Ingress.
    """
    info, _ = resolve(service.language, service.framework)
    port = service.port or info.default_port

    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {
            "name": service.name,
            "namespace": "default",
            "labels": {"app": service.name, "project": project_name},
        },
        "spec": {
            "selector": {"app": service.name},
            "ports": [{"protocol": "TCP", "port": port, "targetPort": port}],
            "type": "ClusterIP",
        },
    }


def _pvc_manifest(service: ServiceProfile) -> dict:
    """
    Génère un PersistentVolumeClaim pour les services qui ont besoin
    de stockage persistant (bases de données).

    Un PVC est une demande de stockage auprès du cluster K8s.
    Sans PVC, les données d'une DB sont perdues si le pod redémarre.
    """
    info, _ = resolve(service.language, service.framework)
    volume_path = service.volume_path or info.default_volume

    if not volume_path:
        return None

    return {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {
            "name": f"{service.name}-pvc",
            "namespace": "default",
        },
        "spec": {
            "accessModes": ["ReadWriteOnce"],
            "resources": {"requests": {"storage": "1Gi"}},
        },
    }


def _ingress_manifest(profile: StackProfile) -> dict:
    """
    Génère l'Ingress Kubernetes — le point d'entrée HTTP unique.

    L'Ingress route les requêtes HTTP vers les bons services selon l'URL :
    - /api/*  → backend service
    - /*      → frontend service

    Sans Ingress, il faudrait exposer chaque service avec un NodePort
    sur un port différent — peu pratique et pas scalable.
    """
    project_name = profile.project_name.lower().replace(" ", "-")

    # On cherche le frontend et le backend dans le StackProfile
    frontend = next(
        (s for s in profile.services
         if s.type in (ServiceType.FRONTEND, "frontend")), None
    )
    backend = next(
        (s for s in profile.services
         if s.type in (ServiceType.BACKEND, "backend")), None
    )

    rules = []
    host = f"{project_name}.local"

    paths = []
    if backend:
        info, _ = resolve(backend.language, backend.framework)
        backend_port = backend.port or info.default_port
        # Route /api/* vers le backend
        paths.append({
            "path": "/api",
            "pathType": "Prefix",
            "backend": {
                "service": {
                    "name": backend.name,
                    "port": {"number": backend_port},
                }
            },
        })

    if frontend:
        info, _ = resolve(frontend.language, frontend.framework)
        frontend_port = frontend.port or info.default_port
        # Route /* vers le frontend (règle par défaut)
        paths.append({
            "path": "/",
            "pathType": "Prefix",
            "backend": {
                "service": {
                    "name": frontend.name,
                    "port": {"number": frontend_port},
                }
            },
        })

    if paths:
        rules.append({"host": host, "http": {"paths": paths}})

    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "Ingress",
        "metadata": {
            "name": f"{project_name}-ingress",
            "namespace": "default",
            "annotations": {
                # nginx ingress controller
                "nginx.ingress.kubernetes.io/rewrite-target": "/",
                # CORS pour les appels frontend → backend
                "nginx.ingress.kubernetes.io/enable-cors": "true",
            },
        },
        "spec": {"rules": rules},
    }


def generate_k8s_manifests(profile: StackProfile) -> dict[str, str]:
    """
    Génère tous les manifestes Kubernetes pour un StackProfile.

    Retourne un dictionnaire : { nom_fichier → contenu_yaml }
    ex: {
        "backend-deployment.yaml"  : "apiVersion: apps/v1 ...",
        "database-deployment.yaml" : "apiVersion: apps/v1 ...",
        "ingress.yaml"             : "apiVersion: networking.k8s.io/v1 ...",
    }

    L'appelant (generator.py) se charge d'écrire ces fichiers sur le disque
    dans le dossier k8s/ du projet.
    """
    project_name = profile.project_name.lower().replace(" ", "-")
    files = {}

    header = (
        "# Manifeste généré par InfraPilot\n"
        f"# Projet : {profile.project_name}\n\n"
    )

    for service in profile.services:
        filename = f"{service.name}-deployment.yaml"
        manifests = []

        # PVC en premier (le Deployment en a besoin)
        pvc = _pvc_manifest(service)
        if pvc:
            manifests.append(pvc)

        # Deployment
        manifests.append(_deployment_manifest(service, project_name))

        # Service K8s
        manifests.append(_service_manifest(service, project_name))

        # Plusieurs objets dans un même fichier YAML séparés par ---
        content = header + "\n---\n".join(
            yaml.dump(m, default_flow_style=False,
                      allow_unicode=True, sort_keys=False)
            for m in manifests
        )
        files[filename] = content

    # Ingress (fichier séparé)
    files["ingress.yaml"] = header + yaml.dump(
        _ingress_manifest(profile),
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=False,
    )

    return files
