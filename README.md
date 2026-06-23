# InfraPilot v1
An AI agent that reads a technical specification document (PDF) and automatically generates, validates, and documents a complete DevOps infrastructure.

---

## Overview

InfraPilot automates the DevOps infrastructure setup from a technical specification document. Given a PDF spec produced by a development team, InfraPilot extracts the technical stack, generates all infrastructure files, deploys them in a real Kubernetes sandbox, self-corrects any errors autonomously, and produces updated documentation.

---

## Pipeline

```text
┌───────────────────────────────┐
│    Technical Spec (PDF)       │
└───────────────┬───────────────┘
                │
                ▼
┌───────────────────────────────┐
│     ANALYZE                   │
│  Extract stack profile        │
│  from PDF via LLM             │
└───────────────┬───────────────┘
                │
                ▼
┌───────────────────────────────┐
│     GENERATE                  │
│  • Dockerfile                 │
│  • docker-compose.yml         │
│  • Kubernetes manifests       │
│  • CI/CD pipelines            │
└───────────────┬───────────────┘
                │
                ▼
┌───────────────────────────────┐
│     VALIDATE                  │
│  • Docker build               │
│  • Kind deployment            │
│  • Pod health checks          │
└───────────────┬───────────────┘
                │
                ▼
┌───────────────────────────────┐
│     CORRECT                   │
│  Read error logs              │
│  Fix generated files          │
│  Retry validation             │
│  (Maximum 3 attempts)         │
└───────────────┬───────────────┘
                │
                ▼
┌───────────────────────────────┐
│     DOCUMENT                  │
│  • README                     │
│  • Mermaid architecture       │
│    diagram                    │
│  • JSON report                │
└───────────────────────────────┘
```

---

## Tech Stack

| Component        | Technology                  |
|------------------|-----------------------------|
| Orchestration    | Python 3.10                 |
| LLM              | Groq API (Llama 3.3-70b)    |
| PDF Parsing      | PyMuPDF                     |
| Container Build  | Docker SDK for Python       |
| K8s Sandbox      | kind (Kubernetes in Docker) |
| Web Interface    | FastAPI                     |

---

## Project Structure
infrapilot/

├── agent/

│   ├── analyzer.py      # Reads PDF spec, extracts StackProfile JSON

│   ├── generator.py     # Generates Dockerfile, docker-compose, K8s manifests

│   ├── validator.py     # Builds images, deploys to kind, checks pods

│   ├── corrector.py     # Reads error logs, fixes files autonomously

│   └── documenter.py    # Generates README, Mermaid diagram, JSON report

├── tools/

│   └── pdf_to_md.py     # Converts PDF to Markdown for LLM processing

├── specs/               # Input specification documents

├── api/                 # FastAPI web interface

├── main.py              # Pipeline entry point

└── .env                 # API keys (not committed)

---

## Prerequisites

- Windows 11 + WSL2 Ubuntu 22.04
- Docker Desktop 27+
- kind 0.23+
- kubectl v1.36+
- Python 3.10+
- Groq API key — free at console.groq.com

---

## Installation

```bash
git clone https://github.com/rouabayoudh/infrapilot.git
cd infrapilot

pip3 install docker fastapi uvicorn gitpython pyyaml \
             groq python-dotenv pymupdf

echo "GROQ_API_KEY=your_key_here" > .env

kind create cluster --name infrapilot-sandbox --config - <<KINDEOF
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
networking:
  ipFamily: ipv4
KINDEOF
```

---

## Usage

```bash
python3 main.py --spec specs/your_spec.pdf
```

---

## Output
output/

├── web/Dockerfile

├── backend/Dockerfile

├── docker-compose.yml

├── k8s/

│   ├── web-deployment.yaml

│   ├── backend-deployment.yaml

│   ├── database-deployment.yaml

│   └── ingress.yaml

├── .github/workflows/ci-cd.yml

├── README.md

├── architecture.mmd

└── infrapilot-report.json

---

## Comparison

| Tool                   | Limitation                                          |
|------------------------|-----------------------------------------------------|
| GitHub Copilot         | Generates files only, no real validation            |
| Cloud Native Buildpacks| Docker image only, no K8s, no adaptive reasoning    |
| k8sgpt                 | Requires existing cluster, does not start from spec |
| InfraPilot             | Real sandbox validation + autonomous correction + live documentation |

---

## Limitations

- MVP supports 2 to 3 stacks, extensible by design
- Validation confirms the app starts cleanly, not production readiness
- Output quality depends on the LLM used

---


