"""
agent/analyzer.py
==================
Étape 1 du pipeline InfraPilot : lit une spec technique (repo GitHub, PDF ou
Markdown) et produit un StackProfile structuré (voir agent/models.py).

Le LLM (Groq / Llama 3.3-70b) est contraint, via le prompt et un schéma JSON
explicite, à classer CHAQUE service avec un `type` (frontend/backend/database/
...), pour que generator.py puisse choisir le bon template sans heuristique.

NOTE : ce fichier reprend l'interface publique existante
(analyze, analyze_from_pdf, analyze_from_markdown). Si tu as déjà du code
spécifique (clonage de repo, lecture de fichiers projet, etc.), fusionne-le
avec les fonctions `_collect_repo_context` / `_collect_*_context` ci-dessous :
ce sont les seuls points qui changent peu ; le cœur du changement est dans
`_SYSTEM_PROMPT`, `_build_user_prompt` et `_parse_llm_response`.
"""

import os
import json
import logging
from pathlib import Path
from typing import Optional

from groq import Groq
from pydantic import ValidationError

from agent.models import StackProfile
from tools.pdf_to_md import pdf_to_markdown

logger = logging.getLogger("infrapilot.analyzer")

GROQ_MODEL = "llama-3.3-70b-versatile"


# ---------------------------------------------------------------------------
# Prompt système : c'est ici que le schéma de sortie est imposé au LLM.
# Le JSON Schema de StackProfile est injecté dynamiquement (voir plus bas)
# pour qu'un changement dans models.py se répercute automatiquement ici,
# sans avoir à maintenir le prompt à la main.
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = """Tu es un architecte DevOps expert. Ta tâche est d'analyser
une spécification technique de projet logiciel et de produire un profil
d'infrastructure structuré au format JSON STRICT.

RÈGLES IMPORTANTES :

1. Identifie CHAQUE service déployable séparément (frontend, backend, base de
   données, cache, message broker, etc.) et classe-le avec le champ `type`
   parmi exactement ces valeurs : "frontend", "backend", "database", "cache",
   "queue", "gateway", "worker", "other".

2. Pour CHAQUE service, déduis ses caractéristiques techniques à partir du
   texte (langage, framework, port, gestionnaire de paquets, commandes de
   build/start). Si une information n'est pas déductible avec confiance,
   utilise `null` plutôt que d'inventer une valeur.

3. Le champ `depends_on` doit lister les `name` des AUTRES services dont
   chaque service dépend pour démarrer (ex: le backend dépend généralement
   de la base de données).

4. Pour les bases de données et services managés (MySQL, PostgreSQL, MongoDB,
   Redis, RabbitMQ...), mets `language` à null, `framework` au nom du moteur
   (ex: "MySQL"), `build_command`/`start_command` à null (ils utilisent
   l'image officielle), et renseigne `volume_path` si une persistance de
   données est nécessaire (ex: "/var/lib/mysql").

5. Les ports doivent être les ports RÉELS d'écoute du service à l'intérieur
   de son conteneur (ex: MySQL = 3306, PostgreSQL = 5432, pas le port que le
   client externe utiliserait s'il diffère).

6. `env_vars` au niveau service = variables propres à CE service uniquement.
   `env_vars` au niveau racine = variables globales/partagées (secrets,
   tokens d'API tiers, etc.).

7. Réponds UNIQUEMENT avec un objet JSON valide conforme à l'exemple ci-dessous.
   Pas de texte avant ou après, pas de balises markdown ```json.

EXEMPLE DE SORTIE ATTENDUE (structure et champs à respecter strictement) :
{example}
"""

_EXAMPLE_OUTPUT = {
    "project_name": "CodeKataBattle",
    "description": "Plateforme de développement de compétences pour les étudiants",
    "summary": "Plateforme avec défis de code et tournois entre étudiants",
    "deployment": "docker",
    "env_vars": {
        "CKB_GITHUB_TOKEN": "Token d'accès à l'API GitHub"
    },
    "services": [
        {
            "name": "frontend",
            "type": "frontend",
            "language": "JavaScript",
            "framework": "React",
            "language_version": "20",
            "package_manager": "npm",
            "port": 3000,
            "build_command": "npm run build",
            "start_command": "npm start",
            "depends_on": ["backend"],
            "env_vars": {"REACT_APP_API_URL": "URL publique de l'API backend"},
            "volume_path": None,
        },
        {
            "name": "backend",
            "type": "backend",
            "language": "Java",
            "framework": "Spring Boot",
            "language_version": "17",
            "package_manager": "maven",
            "port": 8080,
            "build_command": "mvn clean package -DskipTests",
            "start_command": "java -jar app.jar",
            "depends_on": ["database"],
            "env_vars": {"CKB_DB_URL": "URL JDBC de connexion à la base de données"},
            "volume_path": None,
        },
        {
            "name": "database",
            "type": "database",
            "language": None,
            "framework": "MySQL",
            "language_version": "8",
            "package_manager": None,
            "port": 3306,
            "build_command": None,
            "start_command": None,
            "depends_on": [],
            "env_vars": {},
            "volume_path": "/var/lib/mysql",
        },
    ],
}


# ---------------------------------------------------------------------------
# Prompt "MAP" : utilisé sur chaque chunk individuellement pour de gros
# documents. Sortie en texte libre (pas de JSON ici) — on ne veut PAS faire
# classer/structurer chaque morceau séparément (ça donnerait des services
# dupliqués ou contradictoires entre chunks), juste extraire les infos
# techniques brutes pertinentes. La structuration finale se fait une seule
# fois, dans le prompt "REDUCE", sur le texte condensé de tous les chunks.
# ---------------------------------------------------------------------------

_MAP_SYSTEM_PROMPT = """Tu es un assistant qui extrait des informations
techniques d'un EXTRAIT (partiel) d'une spécification logicielle.

Ce texte est un morceau parmi plusieurs d'un document plus large : tu n'as
PAS la vue d'ensemble, donc ne tire aucune conclusion globale.

Liste en quelques phrases concises, en français, UNIQUEMENT les informations
techniques explicitement présentes dans cet extrait : noms de services/
composants, langages de programmation, frameworks, bases de données, ports
réseau, gestionnaires de paquets, variables d'environnement, commandes de
build/déploiement, dépendances entre composants.

Si cet extrait ne contient AUCUNE information technique pertinente (ex: page
de garde, sommaire, texte purement fonctionnel/métier), réponds exactement :
"RIEN" — ne réponds rien d'autre dans ce cas.

Sois factuel et bref. N'invente rien, ne reformule pas en JSON, juste du texte."""


def _build_user_prompt(context_text: str, project_name_hint: Optional[str] = None) -> str:
    """Construit le prompt utilisateur à partir du texte de contexte
    (markdown de spec, README de repo, etc.)."""
    hint = f"\nIndice de nom de projet : {project_name_hint}\n" if project_name_hint else ""
    return (
        f"Voici la spécification technique du projet à analyser.{hint}\n\n"
        f"--- DÉBUT DE LA SPÉCIFICATION ---\n"
        f"{context_text}\n"
        f"--- FIN DE LA SPÉCIFICATION ---\n\n"
        f"Produis le StackProfile JSON conforme au schéma demandé."
    )


def _get_groq_client() -> Groq:
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError(
            "GROQ_API_KEY manquante. Vérifie ton fichier .env à la racine du projet."
        )
    return Groq(api_key=api_key)


def _parse_llm_response(raw_content: str) -> StackProfile:
    """Parse et valide la réponse du LLM contre le schéma StackProfile.
    Lève une ValueError explicite en cas de JSON invalide ou non conforme,
    pour que l'appelant (ou plus tard corrector.py) puisse réagir proprement.
    """
    cleaned = raw_content.strip()
    # Filet de sécurité : au cas où le modèle ajoute quand même des fences markdown
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise ValueError(
            f"Le LLM n'a pas retourné un JSON valide : {e}\n--- Réponse brute ---\n{raw_content}"
        ) from e

    try:
        return StackProfile.model_validate(data)
    except ValidationError as e:
        raise ValueError(
            f"Le JSON retourné par le LLM ne respecte pas le schéma StackProfile :\n{e}\n"
            f"--- JSON reçu ---\n{json.dumps(data, indent=2, ensure_ascii=False)}"
        ) from e


def _call_llm(context_text: str, project_name_hint: Optional[str] = None) -> StackProfile:
    """Appelle Groq avec le contexte fourni et retourne un StackProfile validé."""
    client = _get_groq_client()
    example_json = json.dumps(_EXAMPLE_OUTPUT, indent=2, ensure_ascii=False)

    response = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT.format(example=example_json)},
            {"role": "user", "content": _build_user_prompt(context_text, project_name_hint)},
        ],
        temperature=0.1,  # faible température : on veut de la consistance structurelle, pas de créativité
        response_format={"type": "json_object"},  # mode JSON natif Groq, en plus du prompt
        max_tokens=4096,
    )

    raw_content = response.choices[0].message.content
    logger.debug("Réponse brute du LLM:\n%s", raw_content)

    profile = _parse_llm_response(raw_content)
    logger.info(
        "StackProfile généré pour '%s' avec %d service(s).",
        profile.project_name,
        len(profile.services),
    )
    return profile


# ---------------------------------------------------------------------------
# Map-Reduce pour gros documents (limite Groq tier gratuit : 12000 tokens/min)
# ---------------------------------------------------------------------------

# Estimation grossière : ~4 caractères par token pour du texte français/anglais.
# On vise des chunks d'environ 6000 tokens (~24000 caractères) pour le MAP,
# ce qui laisse une marge confortable sous la limite de 12000 tokens/min
# une fois le prompt système + l'overhead de complétion comptés.
_CHARS_PER_CHUNK = 6000
_SECONDS_BETWEEN_CALLS = 8  # marge de sécurité pour respecter le quota par minute


def _chunk_text(text: str, chunk_size: int = _CHARS_PER_CHUNK) -> list[str]:
    """Découpe le texte en morceaux d'environ chunk_size caractères, en
    coupant de préférence sur des frontières de page (marqueur '---') ou de
    paragraphe pour ne pas trancher une phrase en plein milieu.
    """
    if len(text) <= chunk_size:
        return [text]

    # On découpe d'abord sur les séparateurs de page produits par pdf_to_md.py
    # (le marqueur "\n---\n## Page N"), pour garder des coupures naturelles.
    pages = text.split("\n---\n")

    # Si le document n'a pas de marqueurs de page (ex: README, markdown libre,
    # contexte de repo GitHub), on retombe sur un découpage par paragraphes ;
    # et si même un seul paragraphe dépasse la taille cible (texte très dense
    # sans sauts de ligne), un dernier filet de sécurité tranche brutalement
    # par taille fixe pour éviter de renvoyer un unique chunk surdimensionné.
    if len(pages) == 1:
        pages = text.split("\n\n")
    if len(pages) == 1 and len(pages[0]) > chunk_size:
        pages = [text[i:i + chunk_size] for i in range(0, len(text), chunk_size)]

    chunks: list[str] = []
    current = ""

    for page in pages:
        candidate = (current + "\n---\n" + page) if current else page
        if len(candidate) > chunk_size and current:
            chunks.append(current)
            current = page
        else:
            current = candidate

    if current:
        chunks.append(current)

    return chunks


def _extract_chunk_summary(client: Groq, chunk: str, chunk_index: int, total_chunks: int) -> str:
    """Appelle Groq en mode MAP sur un seul chunk : extraction libre des
    infos techniques pertinentes, sans contrainte de schéma JSON."""
    response = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=[
            {"role": "system", "content": _MAP_SYSTEM_PROMPT},
            {"role": "user", "content": f"Extrait {chunk_index + 1}/{total_chunks} :\n\n{chunk}"},
        ],
        temperature=0.0,
        max_tokens=512,  # réponse volontairement courte : juste les faits, pas de JSON
    )
    summary = response.choices[0].message.content.strip()
    logger.info("Chunk %d/%d traité (%d chars -> résumé de %d chars).",
                chunk_index + 1, total_chunks, len(chunk), len(summary))
    return summary


def _call_llm_chunked(context_text: str, project_name_hint: Optional[str] = None) -> StackProfile:
    """Variante map-reduce de _call_llm, utilisée quand le contexte est trop
    gros pour tenir dans la limite de tokens/minute du tier Groq gratuit.

    MAP   : chaque chunk est résumé indépendamment en texte libre (infos
            techniques brutes), pour éviter des services dupliqués/
            contradictoires si on structurait chaque chunk en JSON séparément.
    REDUCE: tous les résumés sont concaténés en un seul texte condensé, qui
            tient cette fois dans la limite, et c'est SUR CE TEXTE qu'on fait
            l'unique appel structurant final (le même que _call_llm).
    """
    import time

    client = _get_groq_client()
    chunks = _chunk_text(context_text)
    logger.info("Document découpé en %d chunk(s) pour l'analyse map-reduce.", len(chunks))

    summaries: list[str] = []
    for i, chunk in enumerate(chunks):
        summary = _extract_chunk_summary(client, chunk, i, len(chunks))
        if summary and summary.strip().upper() != "RIEN":
            summaries.append(summary)

        # Respect du quota tokens/minute : on espace les appels, sauf après
        # le dernier chunk où ce n'est plus nécessaire.
        if i < len(chunks) - 1:
            time.sleep(_SECONDS_BETWEEN_CALLS)

    if not summaries:
        raise ValueError(
            "Aucune information technique exploitable n'a été extraite du "
            "document après découpage. Vérifie que le PDF contient bien du "
            "texte sélectionnable (pas uniquement des images/scans)."
        )

    condensed_context = "\n\n".join(
        f"[Extrait {i + 1}] {s}" for i, s in enumerate(summaries)
    )
    logger.info(
        "Réduction terminée : %d résumé(s) condensés en %d caractères "
        "(contexte original : %d caractères).",
        len(summaries), len(condensed_context), len(context_text),
    )

    # Pause avant l'appel final structurant, pour respecter le quota après
    # la rafale d'appels MAP qui précède.
    time.sleep(_SECONDS_BETWEEN_CALLS)

    return _call_llm(condensed_context, project_name_hint=project_name_hint)


def _analyze_context(context_text: str, project_name_hint: Optional[str] = None) -> StackProfile:
    """Point d'entrée unique : choisit automatiquement entre l'appel direct
    (document court) et le mode map-reduce (document trop gros pour le
    quota tokens/minute du tier Groq gratuit)."""
    # ~4 caractères par token ; on bascule en mode chunké avant de risquer
    # le 413 (le prompt système + l'exemple few-shot pèsent déjà ~900 tokens).
    estimated_tokens = len(context_text) / 4
    if estimated_tokens <= 8000:
        return _call_llm(context_text, project_name_hint=project_name_hint)

    logger.info(
        "Contexte estimé à ~%d tokens (> 8000) : passage en mode map-reduce.",
        int(estimated_tokens),
    )
    return _call_llm_chunked(context_text, project_name_hint=project_name_hint)


# ---------------------------------------------------------------------------
# Collecte de contexte selon la source (PDF, Markdown, repo GitHub)
# ---------------------------------------------------------------------------

def _collect_pdf_context(pdf_path: str) -> str:
    """Convertit le PDF en Markdown structuré via tools/pdf_to_md.py.

    NOTE : pdf_to_markdown() écrit le résultat sur disque et retourne le
    CHEMIN du fichier .md généré (pas le texte directement) — on relit
    donc ce fichier pour récupérer le contenu réel à envoyer au LLM.
    """
    md_path = pdf_to_markdown(pdf_path)
    return Path(md_path).read_text(encoding="utf-8")


def _collect_markdown_context(md_path: str) -> str:
    return Path(md_path).read_text(encoding="utf-8")


def _collect_repo_context(repo_url: str) -> str:
    """
    Mode repo GitHub : clone le repo (GitPython) et assemble un contexte
    textuel à partir des fichiers les plus parlants (README, package.json,
    pom.xml, requirements.txt, docker-compose existant, etc.).

    NOTE : reprends ici ta logique existante de clonage/lecture si tu en as
    déjà une — seule la SORTIE (une string de contexte) doit rester la même
    pour que _call_llm() fonctionne sans changement.
    """
    import tempfile
    from git import Repo

    interesting_files = [
        "README.md", "README.rst", "package.json", "pom.xml", "build.gradle",
        "requirements.txt", "pyproject.toml", "Dockerfile", "docker-compose.yml",
        "docker-compose.yaml",
    ]

    with tempfile.TemporaryDirectory() as tmp_dir:
        logger.info("Clonage de %s dans %s", repo_url, tmp_dir)
        Repo.clone_from(repo_url, tmp_dir, depth=1)

        chunks = []
        repo_path = Path(tmp_dir)
        for fname in interesting_files:
            for match in repo_path.rglob(fname):
                # on évite de descendre dans node_modules / .git / target / build
                if any(part in {"node_modules", ".git", "target", "build", "dist"} for part in match.parts):
                    continue
                try:
                    content = match.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    continue
                rel = match.relative_to(repo_path)
                chunks.append(f"### Fichier: {rel}\n```\n{content[:3000]}\n```")

        if not chunks:
            raise ValueError(
                f"Aucun fichier exploitable trouvé dans {repo_url} "
                f"(README, package.json, pom.xml, etc.)."
            )

        return "\n\n".join(chunks)


# ---------------------------------------------------------------------------
# Interface publique — inchangée pour le reste du pipeline
# ---------------------------------------------------------------------------

def analyze(repo_url: str) -> StackProfile:
    """Analyse depuis un repo GitHub et retourne un StackProfile validé."""
    context = _collect_repo_context(repo_url)
    project_hint = repo_url.rstrip("/").split("/")[-1].replace(".git", "")
    return _analyze_context(context, project_name_hint=project_hint)


def analyze_from_pdf(pdf_path: str) -> StackProfile:
    """Analyse depuis un PDF de spec technique et retourne un StackProfile validé."""
    context = _collect_pdf_context(pdf_path)
    project_hint = Path(pdf_path).stem
    return _analyze_context(context, project_name_hint=project_hint)


def analyze_from_markdown(md_path: str) -> StackProfile:
    """Analyse depuis un fichier Markdown et retourne un StackProfile validé."""
    context = _collect_markdown_context(md_path)
    project_hint = Path(md_path).stem
    return _analyze_context(context, project_name_hint=project_hint)


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO)

    if len(sys.argv) < 2:
        print("Usage: python -m agent.analyzer <pdf|md|repo_url>")
        sys.exit(1)

    source = sys.argv[1]
    if source.endswith(".pdf"):
        result = analyze_from_pdf(source)
    elif source.endswith(".md"):
        result = analyze_from_markdown(source)
    else:
        result = analyze(source)

    print("=== PROFILE ===")
    print(json.dumps(result.model_dump(), indent=2, ensure_ascii=False))
