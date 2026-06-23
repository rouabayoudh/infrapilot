import os
import json
import re
import time
from dataclasses import dataclass
from groq import Groq
from dotenv import load_dotenv

load_dotenv()

@dataclass
class CorrectionResult:
    success: bool
    fixed_file: str
    original_error: str
    explanation: str
    attempt: int

class Corrector:

    MAX_ATTEMPTS = 3

    def __init__(self):
        self.client = Groq(api_key=os.getenv("GROQ_API_KEY"))

    def _parse_llm_response(self, raw: str, fallback_content: str) -> dict:
        if "```json" in raw:
            raw = raw.split("```json")[1].split("```")[0].strip()
        elif "```" in raw:
            raw = raw.split("```")[1].split("```")[0].strip()
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass
        try:
            clean = raw.replace('\r\n', '\\n').replace('\n', '\\n').replace('\t', '\\t')
            return json.loads(clean)
        except json.JSONDecodeError:
            pass
        try:
            key = "fixed_dockerfile" if "fixed_dockerfile" in raw else "fixed_manifest"
            match = re.search(rf'"{key}"\s*:\s*"(.*?)",\s*"explanation"', raw, re.DOTALL)
            expl = re.search(r'"explanation"\s*:\s*"(.*?)"', raw, re.DOTALL)
            if match:
                return {
                    key: match.group(1),
                    "explanation": expl.group(1) if expl else "fix applied"
                }
        except Exception:
            pass
        print("[Corrector] JSON parse failed — keeping original content")
        key = "fixed_dockerfile" if "dockerfile" in fallback_content.lower() else "fixed_manifest"
        return {
            key: fallback_content,
            "explanation": "JSON parse error — original content kept"
        }

    def fix_dockerfile(self, dockerfile_content, error_logs, service_name, service_info, attempt=1):
        print(f"[Corrector] Fixing Dockerfile for '{service_name}' (attempt {attempt}/{self.MAX_ATTEMPTS})")
        print(f"[Corrector] Error: {str(error_logs)[:200]}")
        prompt = f"""Tu es un expert Docker. Un Dockerfile a echoue lors du build.
SERVICE: {service_name}
INFO: {json.dumps(service_info)}
DOCKERFILE ACTUEL:
{dockerfile_content}
ERREUR: {str(error_logs)[:500]}
REGLES:
- Pas de COPY si pas de fichiers sources
- React/Node -> node:18-alpine
- Java/Spring -> eclipse-temurin:17-jdk-alpine
- Python -> python:3.11-slim
- Inconnu -> nginx:alpine
- Tentative 2 ou 3 -> OBLIGATOIREMENT nginx:alpine simple
Retourne UNIQUEMENT ce JSON sur une ligne:
{{"fixed_dockerfile": "FROM nginx:alpine\\nEXPOSE 80\\nCMD [\\"nginx\\", \\"-g\\", \\"daemon off;\\"]", "explanation": "raison"}}"""
        response = self.client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1
        )
        raw = response.choices[0].message.content.strip()
        result = self._parse_llm_response(raw, dockerfile_content)
        fixed = result.get("fixed_dockerfile", dockerfile_content)
        explanation = result.get("explanation", "fix applied")
        print(f"[Corrector] Fix generated: {explanation[:100]}")
        return CorrectionResult(
            success=True,
            fixed_file=fixed,
            original_error=str(error_logs),
            explanation=explanation,
            attempt=attempt
        )

    def fix_k8s_manifest(self, manifest_content, error_logs, manifest_name, attempt=1):
        print(f"[Corrector] Fixing K8s manifest '{manifest_name}' (attempt {attempt}/{self.MAX_ATTEMPTS})")
        prompt = f"""Tu es un expert Kubernetes. Un manifeste a echoue.
MANIFESTE: {manifest_name}
CONTENU: {manifest_content}
ERREUR: {str(error_logs)[:500]}
REGLES:
- Noms en minuscules sans underscore (utilise tiret)
- Labels corrects
Retourne UNIQUEMENT ce JSON sur une ligne:
{{"fixed_manifest": "apiVersion: apps/v1\\nkind: Deployment\\n...", "explanation": "raison"}}"""
        response = self.client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1
        )
        raw = response.choices[0].message.content.strip()
        result = self._parse_llm_response(raw, manifest_content)
        fixed = result.get("fixed_manifest", manifest_content)
        explanation = result.get("explanation", "fix applied")
        print(f"[Corrector] Fix generated: {explanation[:100]}")
        return CorrectionResult(
            success=True,
            fixed_file=fixed,
            original_error=str(error_logs),
            explanation=explanation,
            attempt=attempt
        )

    def correct(self, failed_step, error_logs, output_dir, services_info, attempt=1):
        print(f"\n[Corrector] === Correction attempt {attempt}/{self.MAX_ATTEMPTS} ===")
        print(f"[Corrector] Failed step: {failed_step}")

        if attempt > self.MAX_ATTEMPTS:
            print(f"[Corrector] Max attempts reached")
            return False

        if failed_step.startswith("build_"):
            service_name = failed_step.replace("build_", "")
            dockerfile_path = os.path.join(output_dir, service_name, "Dockerfile")
            with open(dockerfile_path, "r") as f:
                dockerfile_content = f.read()
            service_info = services_info.get(service_name, {})
            correction = self.fix_dockerfile(
                dockerfile_content=dockerfile_content,
                error_logs=error_logs,
                service_name=service_name,
                service_info=service_info,
                attempt=attempt
            )
            with open(dockerfile_path, "w") as f:
                f.write(correction.fixed_file)
            print(f"[Corrector] Dockerfile saved: {dockerfile_path}")
            return True

        elif failed_step == "deploy_k8s":
            k8s_dir = os.path.join(output_dir, "k8s")
            for manifest_file in os.listdir(k8s_dir):
                if manifest_file.endswith(".yaml"):
                    manifest_path = os.path.join(k8s_dir, manifest_file)
                    with open(manifest_path, "r") as f:
                        manifest_content = f.read()
                    correction = self.fix_k8s_manifest(
                        manifest_content=manifest_content,
                        error_logs=error_logs,
                        manifest_name=manifest_file,
                        attempt=attempt
                    )
                    with open(manifest_path, "w") as f:
                        f.write(correction.fixed_file)
                    print(f"[Corrector] Manifest saved: {manifest_path}")
            return True

        elif failed_step == "check_pods":
            print(f"[Corrector] Pods not ready — waiting 60 more seconds...")
            time.sleep(60)
            return True

        else:
            print(f"[Corrector] Unknown step: {failed_step}")
            return False
