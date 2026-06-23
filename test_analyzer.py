"""
test_analyzer.py
=================
Script de test pour valider agent/models.py et agent/analyzer.py.

Usage (depuis la racine du projet infrapilot/, avec le venv activé) :

    # Niveau 1 : tests rapides sans appel API (gratuit, instantané)
    python test_analyzer.py --offline

    # Niveau 2 : test bout-en-bout avec un vrai PDF (consomme du quota Groq)
    python test_analyzer.py --pdf specs/spec_DD.pdf

    # Niveau 2 bis : avec un Markdown déjà converti
    python test_analyzer.py --md specs/spec_DD.md
"""

import argparse
import json
import sys


def test_models_offline():
    """Vérifie que StackProfile/ServiceProfile se construisent et se
    sérialisent correctement, sans toucher au LLM."""
    from agent.models import StackProfile, ServiceProfile, ServiceType

    print("→ Test 1: construction d'un StackProfile manuel...")
    profile = StackProfile(
        project_name="CodeKataBattle",
        description="Plateforme de compétences",
        summary="Avec défis et tournois",
        deployment="docker",
        env_vars={"CKB_GITHUB_TOKEN": "Token GitHub"},
        services=[
            ServiceProfile(
                name="frontend", type=ServiceType.FRONTEND,
                language="JavaScript", framework="React",
                package_manager="npm", port=3000,
                build_command="npm run build", start_command="npm start",
                depends_on=["backend"],
            ),
            ServiceProfile(
                name="backend", type=ServiceType.BACKEND,
                language="Java", framework="Spring Boot",
                package_manager="maven", port=8080,
                build_command="mvn clean package -DskipTests",
                start_command="java -jar app.jar",
                depends_on=["database"],
            ),
            ServiceProfile(
                name="database", type=ServiceType.DATABASE,
                framework="MySQL", port=3306,
                volume_path="/var/lib/mysql",
            ),
        ],
    )
    assert profile.get_service("backend").framework == "Spring Boot"
    assert len(profile.services_by_type(ServiceType.DATABASE)) == 1
    print("  ✅ OK — get_service() et services_by_type() fonctionnent")

    print("→ Test 2: sérialisation JSON...")
    data = profile.model_dump()
    assert data["services"][2]["framework"] == "MySQL"
    print("  ✅ OK — model_dump() produit un dict correct")

    print("→ Test 3: round-trip JSON (dump puis re-validate)...")
    raw = json.dumps(data)
    reloaded = StackProfile.model_validate(json.loads(raw))
    assert reloaded.project_name == profile.project_name
    print("  ✅ OK — round-trip JSON fonctionne")

    print("\n✅ Tous les tests offline sont passés.\n")


def test_prompt_construction():
    """Vérifie que le prompt système se construit sans erreur et reste
    raisonnable en taille (pas d'appel API)."""
    from agent.analyzer import _SYSTEM_PROMPT, _EXAMPLE_OUTPUT, _build_user_prompt

    print("→ Test 4: construction du prompt système...")
    example = json.dumps(_EXAMPLE_OUTPUT, indent=2, ensure_ascii=False)
    prompt = _SYSTEM_PROMPT.format(example=example)
    assert len(prompt) < 5000, f"Prompt trop long: {len(prompt)} caractères"
    print(f"  ✅ OK — prompt système: {len(prompt)} caractères")

    print("→ Test 5: construction du prompt utilisateur...")
    user_prompt = _build_user_prompt("Spec de test avec React et MySQL", "TestProject")
    assert "TestProject" in user_prompt
    print("  ✅ OK — prompt utilisateur correctement formé\n")


def test_parsing_edge_cases():
    """Vérifie le parsing de réponse LLM sur des cas limites, sans appel API."""
    from agent.analyzer import _parse_llm_response

    print("→ Test 6: parsing JSON propre...")
    clean = json.dumps({
        "project_name": "X", "description": "d", "summary": "s",
        "deployment": "docker", "env_vars": {},
        "services": [{"name": "api", "type": "backend", "language": "Python", "framework": "FastAPI", "port": 8000}],
    })
    p = _parse_llm_response(clean)
    assert p.project_name == "X"
    print("  ✅ OK")

    print("→ Test 7: parsing avec fences markdown parasites...")
    fenced = f"```json\n{clean}\n```"
    p2 = _parse_llm_response(fenced)
    assert p2.project_name == "X"
    print("  ✅ OK")

    print("→ Test 8: rejet d'un JSON invalide...")
    try:
        _parse_llm_response("ceci n'est pas du json {{{")
        print("  ❌ ÉCHEC — aurait dû lever une ValueError")
        sys.exit(1)
    except ValueError:
        print("  ✅ OK — ValueError levée correctement\n")


def test_chunking_offline():
    """Vérifie la logique de découpage en chunks (map-reduce), sans appel API."""
    from agent.analyzer import _chunk_text, _CHARS_PER_CHUNK

    print("→ Test 9: pas de découpage si le texte est déjà court...")
    short = "Un petit texte."
    assert _chunk_text(short) == [short]
    print("  ✅ OK")

    print("→ Test 10: découpage avec marqueurs de page (cas PDF réel)...")
    pages = [f"## Page {i+1}\n\n" + ("contenu technique " * 20) for i in range(48)]
    fake_pdf_doc = "\n---\n".join(pages)
    chunks = _chunk_text(fake_pdf_doc)
    assert len(chunks) > 1, "un document de 48 pages doit être découpé"
    assert all(len(c) <= _CHARS_PER_CHUNK * 1.1 for c in chunks), "chaque chunk doit rester proche de la taille cible"
    all_text = "".join(chunks)
    missing_pages = [i + 1 for i in range(48) if f"Page {i+1}\n" not in all_text]
    assert not missing_pages, f"pages perdues lors du découpage: {missing_pages}"
    print(f"  ✅ OK — {len(chunks)} chunks, les 48 pages sont toutes présentes")

    print("→ Test 11: fallback de découpage si AUCUN marqueur de page (ex: README brut)...")
    no_markers = "mot " * 3000  # texte long sans '---' ni '\n\n'
    chunks2 = _chunk_text(no_markers)
    assert len(chunks2) > 1, "doit quand même être découpé grâce au fallback"
    assert all(len(c) <= _CHARS_PER_CHUNK for c in chunks2)
    assert "".join(chunks2) == no_markers, "le fallback par taille fixe ne doit perdre aucun caractère"
    print(f"  ✅ OK — {len(chunks2)} chunks via fallback, aucune perte\n")


def test_live_pdf(pdf_path: str):
    """Test bout-en-bout RÉEL : appelle Groq avec un vrai PDF. Consomme du quota API."""
    from dotenv import load_dotenv
    load_dotenv()

    from agent.analyzer import analyze_from_pdf

    print(f"→ Test LIVE: analyse de {pdf_path} via Groq...")
    print("  (ceci peut prendre 5-20 secondes)\n")

    profile = analyze_from_pdf(pdf_path)

    print("=== STACKPROFILE GÉNÉRÉ ===")
    print(json.dumps(profile.model_dump(), indent=2, ensure_ascii=False))

    print(f"\n✅ Succès — {len(profile.services)} service(s) détecté(s):")
    for s in profile.services:
        print(f"   - {s.name} [{s.type}] {s.language or ''} {s.framework or ''} (port {s.port})")


def test_live_markdown(md_path: str):
    """Test bout-en-bout RÉEL avec un fichier Markdown déjà converti."""
    from dotenv import load_dotenv
    load_dotenv()

    from agent.analyzer import analyze_from_markdown

    print(f"→ Test LIVE: analyse de {md_path} via Groq...")
    profile = analyze_from_markdown(md_path)

    print("=== STACKPROFILE GÉNÉRÉ ===")
    print(json.dumps(profile.model_dump(), indent=2, ensure_ascii=False))

    print(f"\n✅ Succès — {len(profile.services)} service(s) détecté(s):")
    for s in profile.services:
        print(f"   - {s.name} [{s.type}] {s.language or ''} {s.framework or ''} (port {s.port})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Tests pour analyzer.py / models.py")
    parser.add_argument("--offline", action="store_true", help="Lance uniquement les tests sans appel API")
    parser.add_argument("--pdf", type=str, help="Chemin vers un PDF à analyser (appel Groq réel)")
    parser.add_argument("--md", type=str, help="Chemin vers un Markdown à analyser (appel Groq réel)")
    args = parser.parse_args()

    # Les tests offline tournent toujours en premier (filet de sécurité)
    test_models_offline()
    test_prompt_construction()
    test_parsing_edge_cases()
    test_chunking_offline()

    if args.pdf:
        test_live_pdf(args.pdf)
    elif args.md:
        test_live_markdown(args.md)
    elif not args.offline:
        print("ℹ️  Pas de --pdf ni --md fourni : seuls les tests offline ont été lancés.")
        print("   Pour tester avec un vrai document : python test_analyzer.py --pdf specs/spec_DD.pdf")
