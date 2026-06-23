"""
agent/models.py
================
Modèles de données partagés entre analyzer.py et generator.py.

C'est le "contrat" central d'InfraPilot : analyzer.py produit un StackProfile,
generator.py le consomme. Tout changement de schéma se fait ICI uniquement,
les deux modules importent depuis ce fichier pour rester synchronisés.
"""

from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field


class ServiceType(str, Enum):
    """
    Catégorie fonctionnelle d'un service. C'est CE champ (et non le `name`
    ou le `language`) que generator.py utilise pour choisir quel template
    appliquer (Dockerfile frontend vs backend vs database, etc.).
    """
    FRONTEND = "frontend"
    BACKEND = "backend"
    DATABASE = "database"
    CACHE = "cache"
    QUEUE = "queue"
    GATEWAY = "gateway"
    WORKER = "worker"
    OTHER = "other"


class ServiceProfile(BaseModel):
    """
    Description technique d'UN service du projet (un conteneur = une instance
    de ce modèle). Le frontend, le backend et la base de données sont chacun
    un ServiceProfile, avec le même schéma — les champs non pertinents pour
    un type donné (ex: build_command pour une base de données) sont à None.
    """

    name: str = Field(
        ...,
        description="Nom court du service, utilisé comme nom de conteneur "
                    "et de dossier (ex: 'frontend', 'backend', 'database')."
    )
    type: ServiceType = Field(
        ...,
        description="Catégorie fonctionnelle. Pivot principal pour le choix "
                    "de template dans generator.py."
    )
    language: Optional[str] = Field(
        None,
        description="Langage principal (ex: 'Java', 'JavaScript', 'Python'). "
                    "None pour les services type DATABASE/CACHE/QUEUE managés."
    )
    framework: Optional[str] = Field(
        None,
        description="Framework ou moteur (ex: 'Spring Boot', 'React', 'MySQL', "
                    "'Redis'). Pour une DB, c'est le nom du moteur."
    )
    language_version: Optional[str] = Field(
        None,
        description="Version du langage/runtime si connue (ex: '17' pour Java, "
                    "'20' pour Node). None si inconnue -> generator.py utilise "
                    "une valeur par défaut sûre du registre."
    )
    package_manager: Optional[str] = Field(
        None,
        description="Gestionnaire de paquets (ex: 'npm', 'maven', 'pip', "
                    "'gradle'). None si non applicable (ex: database)."
    )
    port: Optional[int] = Field(
        None,
        description="Port exposé par le service à l'intérieur du conteneur."
    )
    build_command: Optional[str] = Field(
        None,
        description="Commande de build si applicable (ex: 'mvn clean package "
                    "-DskipTests'). None si pas de step de build (ex: database)."
    )
    start_command: Optional[str] = Field(
        None,
        description="Commande de démarrage du service (ex: 'java -jar app.jar'). "
                    "None pour les services qui utilisent l'entrypoint de leur "
                    "image officielle (ex: database)."
    )
    depends_on: list[str] = Field(
        default_factory=list,
        description="Liste des `name` des autres services dont celui-ci dépend "
                    "au démarrage. Utilisé pour l'ordre dans docker-compose et "
                    "les readiness checks Kubernetes."
    )
    env_vars: dict[str, str] = Field(
        default_factory=dict,
        description="Variables d'environnement spécifiques à CE service "
                    "(nom -> description). Vient s'ajouter aux env_vars "
                    "globales du StackProfile."
    )
    volume_path: Optional[str] = Field(
        None,
        description="Chemin à monter en volume persistant si applicable "
                    "(ex: '/var/lib/mysql' pour une DB). None sinon."
    )


class StackProfile(BaseModel):
    """
    Sortie complète de analyzer.py. C'est l'entrée unique de generator.py.
    """

    project_name: str = Field(..., description="Nom du projet, slug-friendly.")
    description: str = Field("", description="Description courte du projet.")
    summary: str = Field("", description="Résumé fonctionnel plus détaillé.")

    services: list[ServiceProfile] = Field(
        ...,
        description="Liste de tous les services composant l'application "
                    "(frontend, backend, bases de données, etc.)."
    )

    deployment: str = Field(
        "docker",
        description="Mode de déploiement cible (ex: 'docker', 'kubernetes')."
    )

    env_vars: dict[str, str] = Field(
        default_factory=dict,
        description="Variables d'environnement GLOBALES au projet "
                    "(nom -> description), partagées entre plusieurs services "
                    "ou de niveau projet (ex: secrets globaux)."
    )

    class Config:
        use_enum_values = True

    # --- Helpers pratiques pour generator.py ---

    def get_service(self, name: str) -> Optional[ServiceProfile]:
        """Retrouve un service par son nom."""
        for s in self.services:
            if s.name == name:
                return s
        return None

    def services_by_type(self, type_: ServiceType) -> list[ServiceProfile]:
        """Retourne tous les services d'un type donné (ex: toutes les DB)."""
        return [s for s in self.services if s.type == type_.value or s.type == type_]
