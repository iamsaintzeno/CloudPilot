# CloudPilot
**AI-powered incident investigation and recovery assistant**  
OpenVerse '26 · QuantumCoders · Hackathon prototype

> Detect problems. Investigate evidence. Approve a recovery. Verify the result.

## What are we building?
When a deployed application fails, developers often have to inspect logs, health checks and dependencies manually. CloudPilot helps small development teams investigate incidents and take a controlled recovery action. A real monitoring process detects the failure, an AI model interprets relevant evidence, a developer approves a permitted operation, and fresh health checks verify the result.

This repository is the hackathon prototype, not the earlier CloudPilot Mini practice repository. The files initially describe the planned system; implementation status will be updated as real features are merged.

## Demo workflow

```mermaid
flowchart TD
    T[Demo application and dependency] --> M[Monitor: health probes and runtime evidence]
    M --> I[FastAPI: incident record]
    I --> L[AI investigator: suspected cause and evidence]
    L --> P[Deterministic policy validation]
    P --> H[Developer approval]
    H --> E[Private recovery worker]
    E --> V[Fresh health checks]
    V --> R[Incident report]
    P -->|Unsupported or uncertain| U[Recommend investigation only]
```

### MVP scope
- One isolated Docker Compose demo: an API service and dependency.
- Detect three consecutive unsuccessful probes or sustained slow responses.
- A crash is the primary demonstration. Dependency failure and slow response are secondary, recommendation-only scenarios.
- Incident dashboard with evidence, AI diagnosis, approval and verification timeline.
- One allowlisted action: restart the bundled demo API service. Nothing touches real cloud accounts.
- Persistent SQLite incident and audit history.
- An Adaption-trained model if inference is supported and validated; otherwise an approved hosted LLM or local Ollama. Clearly label deterministic stub results.
- No production integrations, arbitrary shell commands, Kubernetes, user-supplied monitoring URLs, multi-tenancy or automatic fixes.

## Team
| Captain | Branch | Ownership |
|---|---|---|
| Cap RS | `feat/backend` | FastAPI, database, agent orchestration, policy gate, integration, private recovery worker (pair with Cap A) |
| Cap S | `feat/frontend` | React dashboard, API client, state, incident and approval screens |
| Cap A | `feat/monitoring` | Demo services, Compose, health probes, bounded evidence collection and fault fixtures |
| Cap RJ | `feat/testing-ui` | Reusable status/evidence components, report view, smoke tests, docs and demo checks |

See [CONTEXT.md](CONTEXT.md) for exact contracts, file ownership, task-by-task implementation and the schedule. See [GITHUB_GUIDE.md](GITHUB_GUIDE.md) for repository and branching instructions. **Every teammate and coding assistant must read both before editing.**

## Stack
| Layer | Technology |
|---|---|
| Frontend | React, TypeScript, Vite; optional Recharts |
| Backend | Python 3.11/3.12, FastAPI, Pydantic, HTTPX |
| Storage | SQLite (Python sqlite3), single control-plane host |
| AI | One model adapter; Adaption if validated, Ollama or approved API fallback |
| Demo infrastructure | Docker Desktop/Engine + Compose, dedicated synthetic services |
| Testing | Pytest, frontend build, manual scenario checks |
| Collaboration | GitHub, VS Code, Codex/Copilot |

## Local setup (after scaffolding and implementation are merged)
These commands are the agreed startup contract, **not a claim the code exists yet**. At the docs-only commit, complete bootstrap in the GitHub guide first. Install Git, Python, Node.js (22.12+ or compatible newer LTS), and Docker with Compose. Use PowerShell on Windows.

```powershell
git clone https://github.com/OWNER/CloudPilot.git
cd CloudPilot
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
Copy-Item .env.example .env
cd frontend
npm ci
cd ..
docker compose -p cloudpilot-demo up -d --build
```

Use four terminals from the repository root (except terminal 4):
```powershell
# 1: private host worker; same working directory and DB as API
.\.venv\Scripts\python.exe -m backend.executor

# 2: monitor (one instance)
.\.venv\Scripts\python.exe -m backend.monitor

# 3: control API (one worker; no reload during demo)
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000

# 4: dashboard
cd frontend
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

On Linux/macOS replace the venv executable with `.venv/bin/python` and use `cp .env.example .env`. Open http://127.0.0.1:5173 and API docs at http://127.0.0.1:8000/docs. Demo service endpoints are defined in CONTEXT.md. Use stub mode for integration first; then set the configured model provider in .env and restart the API/monitor as appropriate. The private worker must never be exposed over HTTP.

## Demo and tests
Start with healthy services. On the **disposable demo project only**, run:
```powershell
docker compose -p cloudpilot-demo stop demo-api
```
Watch detection, investigate, review evidence and approve the permitted restart. Show three fresh healthy probes. If diagnosis is unknown, do not recover automatically. Use terminal controls to reset the synthetic environment between trials. Run:
```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
cd frontend
npm run build
cd ..
```
Stop the frontend, API, monitor and executor with Ctrl+C, then run `docker compose -p cloudpilot-demo down`. Do not delete volumes or incident history unless intentionally resetting the demo.

## Deployment
Local Compose plus localhost UI is the primary demo. For online judging, record a complete live run. Confirm whether a public URL is mandatory: a read-only presentation of sanitized results can be hosted separately, or an authenticated isolated demo VM may be considered only after access-control and network checks. Never expose the private worker, Docker socket, unauthenticated control API, or local Ollama to the internet. No pricing, quotas or hackathon hosting rules are assumed verified.

## Project status
- [ ] Repo scaffolding and contracts
- [ ] Monitor and fault fixtures
- [ ] Incident state and model adapter
- [ ] Dashboard and report
- [ ] Approval, recovery and verification
- [ ] Integration tests, documented measured results and demo

## Provider decision (2026-12-30)

- Primary provider: **Ollama**.
- Configured model: `qwen2.5:3b`.
- Fallback: the existing **deterministic stub**, explicitly labeled and subject to the existing recovery safety gates.
- Adaption trained-model validation: unavailable.

Verified evidence: Dec 30 Ollama incident `9b789bf4-0346-456d-922b-e3e090bf36c3` recorded diagnosis source `ollama`, a supported diagnosis with two valid evidence citations, and a successful recovery with three reported healthy verification checks. Investigation elapsed approximately 12.143 seconds from investigation request to `awaiting_approval`; this is not model inference latency. Actual Ollama inference latency and the historical model identifier were not independently retained.

Existing stub fallback validation and the successful stub recovery trial remain available. The provider decision was made on the current documentation date and was not backdated to the Dec 28 G2 gate. The README previously reported synthetic incident dataset preparation, but that report is not evidence of independently verified training. No training artifacts, trained model, held-out comparison or measured improvement are available.

At implementation baseline `26c1117f873d7c998be31ad02fea83ae3bc85e02`, the backend passed 330/330 full regression tests, with zero failures and zero skips.

## License
To be decided by the team before public release. Do not publish secrets or private datasets.
