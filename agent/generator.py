# agent/generator.py
import os
import json
from pathlib import Path
from groq import Groq

client = Groq(api_key=os.environ.get("GROQ_API_KEY"))

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "write_infra_files",
            "description": "Écrit tous les fichiers d'infrastructure pour le projet analysé.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dockerfile": {"type": "string", "description": "Contenu du Dockerfile"},
                    "docker_compose": {"type": "string", "description": "Contenu du docker-compose.yml"},
                    "k8s_deployment": {"type": "string", "description": "Contenu du Deployment K8s (YAML)"},
                    "k8s_service": {"type": "string", "description": "Contenu du Service K8s (YAML)"},
                    "github_actions": {"type": "string", "description": "Contenu du workflow CI/CD"},
                    "env_template": {"type": "string", "description": "Contenu du .env.example"}
                },
                "required": ["dockerfile", "docker_compose", "k8s_deployment", "k8s_service", "github_actions"]
            }
        }
    }
]

def build_prompt(profile: dict) -> str:
    return f"""Tu es un expert DevOps. Génère l'infrastructure complète pour ce projet :

Stack détectée :
- Langages : {profile['languages']}
- Frameworks : {profile['frameworks']}
- Bases de données : {profile['databases']}
- Ports exposés : {profile['ports']}
- Résumé : {profile['summary']}

Règles strictes :
1. Dockerfile : multi-stage (build + prod), utilisateur non-root, HEALTHCHECK
2. docker-compose : services app + db si nécessaire, volumes nommés, réseau dédié
3. K8s Deployment : 2 replicas, readiness/liveness probes, resource limits
4. K8s Service : ClusterIP par défaut
5. GitHub Actions : lint → build → push → deploy
6. .env.example : toutes les variables d'env utilisées, commentées

Appelle write_infra_files avec les fichiers générés."""


class InfraGenerator:
    def __init__(self, output_dir: str = "/tmp/infrapilot/output"):
        self.output_dir = Path(output_dir)

    def generate(self, analysis_result: dict) -> dict:
        profile = analysis_result["profile"]
        repo_name = analysis_result.get("repo_name", "app")

        print(f"[Generator] Generating infra for {repo_name} ({profile['frameworks']})...")

        response = client.chat.completions.create(
            model="llama-3.3-70b-versatile",  # ou "mixtral-8x7b-32768"
            messages=[{"role": "user", "content": build_prompt(profile)}],
            tools=TOOLS,
            tool_choice={"type": "function", "function": {"name": "write_infra_files"}}
        )

        message = response.choices[0].message

        if not message.tool_calls:
            raise RuntimeError("[Generator] Le LLM n'a pas appelé write_infra_files")

        tool_call = message.tool_calls[0]
        files = json.loads(tool_call.function.arguments)

        return self._write_files(files, repo_name)

    def _write_files(self, files: dict, repo_name: str) -> dict:
        out = self.output_dir / repo_name
        out.mkdir(parents=True, exist_ok=True)

        mapping = {
            "dockerfile":      out / "Dockerfile",
            "docker_compose":  out / "docker-compose.yml",
            "k8s_deployment":  out / "k8s-deployment.yaml",
            "k8s_service":     out / "k8s-service.yaml",
            "github_actions":  out / ".github" / "workflows" / "ci.yml",
            "env_template":    out / ".env.example",
        }

        written = {}
        for key, path in mapping.items():
            content = files.get(key)
            if content:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
                print(f"[Generator] ✓ {path.relative_to(self.output_dir)}")
                written[key] = str(path)

        print(f"[Generator] Done. {len(written)} files written to {out}")
        return {"output_dir": str(out), "files": written}
