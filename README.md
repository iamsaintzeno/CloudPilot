# CloudPilot
**AI-powered incident investigation and recovery assistant**  
OpenVerse '26 · QuantumCoders · Hackathon prototype

> Detect problems. Investigate evidence. Approve a recovery. Verify the result.

## What are we building?
When a deployed application fails, developers often have to inspect logs, health checks and dependencies manually. CloudPilot helps small development teams investigate incidents and take a controlled recovery action. A real monitoring process detects the failure, an AI model interprets relevant evidence, a developer approves a permitted operation, and fresh health checks verify the result.

This repository contains the CloudPilot hackathon prototype. The integrated implementation is on `main`.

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
| Backend | Python, FastAPI, Pydantic, HTTPX |
| Storage | SQLite (Python sqlite3), single control-plane host |
| AI | One model adapter; Adaption if validated, Ollama or approved API fallback |
| Demo infrastructure | Docker Desktop/Engine + Compose, dedicated synthetic services |
| Testing | Pytest, frontend build, manual scenario checks |
| Collaboration | GitHub, VS Code, Codex/Copilot |

## Local setup

Use Git, Python, Node.js, npm, and Docker Desktop with Compose. The Windows verification host used Python 3.14.3, Node.js 24.13.1, npm 11.8.0, Docker Engine 29.10.2, and Compose 5.8.1. The integrated run used an existing Python virtual environment and a fresh isolated database. An independent clean-machine setup (QA01) is pending.

```powershell
git clone https://github.com/iamsaintzeno/CloudPilot.git
cd CloudPilot
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
Copy-Item .env.example .env
cd frontend
npm.cmd ci
cd ..
```

In the root `.env`, set `CLOUDPILOT_DB` to a fresh, unused path such as `data/cloudpilot-demo.db` and set `DIAG_PROVIDER=stub`. The private executor, monitor, and control API must resolve the same SQLite file. Process environment variables override `.env`, so check all three terminals for overrides.

Make sure Docker is on the session PATH, including in the executor terminal. The executor uses Docker context `default` and checks the Compose project and service identity from this checkout. Run the following from the repository root, with ports 8000, 8001, 8002, and 5173 free.

```powershell
docker --context default version
docker --context default compose version
docker --context default compose -p cloudpilot-demo up -d --build
Invoke-RestMethod http://127.0.0.1:8001/health
Invoke-RestMethod http://127.0.0.1:8002/health
```

After both endpoints report healthy, start the following in four terminals from the repository root. Run one private executor, one monitor, and one control API process.

```powershell
# 1: private recovery executor on the Docker host
.\.venv\Scripts\python.exe -u -m backend.executor

# 2: monitor
.\.venv\Scripts\python.exe -u -m backend.monitor

# 3: control API without reload
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000

# 4: dashboard
cd frontend
$env:VITE_API_BASE_URL = "http://127.0.0.1:8000"
npm.cmd run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

Open the dashboard at http://127.0.0.1:5173 with **Fixture Preview off**. Wait for fresh healthy probes for both services and an empty incident list before introducing a fault. The control API documentation is at http://127.0.0.1:8000/docs.

## Demo and tests

With both services healthy, stop only the bundled demo API.

```powershell
docker --context default compose -p cloudpilot-demo stop demo-api
```

Watch for one incident after three failed probes. Investigate, review the diagnosis and evidence, then approve the permitted restart. The executor waits for human approval and the policy checks. Recovery requires three consecutive fresh verification rounds with healthy API and dependency checks. An unknown diagnosis goes to review.

To verify a checkout, run the backend suite from the repository root and the frontend checks from `frontend`.

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q -ra -p no:cacheprovider --basetemp (Join-Path $env:TEMP ("cloudpilot-qa-" + [guid]::NewGuid())) backend/tests
cd frontend
npm.cmd run lint
npm.cmd run build
cd ..
```

Stop the frontend, control API, monitor, and executor with Ctrl+C. Then run `docker --context default compose -p cloudpilot-demo stop` from the repository root to retain the containers and their logs. Preserve the isolated database and evidence separately.

## Localhost architecture and public fixture preview

The dashboard calls the loopback control API on port 8000. The monitor probes the two loopback Compose services on ports 8001 and 8002 and records observations in the shared SQLite database. The private host executor reads approved actions from that database, checks the demo container's identity, runs the allowlisted restart, and records verification. Keep the control API, executor, Docker socket, SQLite data, and Ollama private.

**Public preview status: deployed, based on team report.** The static simulated-data preview is at [cloudpilot-psi.vercel.app](https://cloudpilot-psi.vercel.app/) (production revision `55e4d35`). The team reported that its Public Preview label, simulated-data banner, disclaimer, and service/incident fixtures were visible, with no Fetch/XHR observed on initial load or after **Refresh now**. Recovery actions were not triggered. This preview is separate from the live local integrated recovery demonstration; it does not demonstrate backend recovery or mutation behavior. The checked-in dashboard defaults to live localhost mode. The static public build enables `VITE_PUBLIC_PREVIEW=true` to lock the UI to fixtures. See [frontend acceptance and preview smoke notes](docs/frontend-acceptance.md).

The live local recovery demonstration and its backend evidence are documented in [Cap A's A-04/A-06 record](docs/cap-a-a04-closure-a06-monitoring-evidence.md). Its canonical backend archive is [verified-backend-evidence.zip](docs/evidence/integrated-demo/verified-backend-evidence.zip); the separate local/fixture screenshots are in [the screenshots folder](docs/evidence/integrated-demo/screenshots/). Submission sign-off, including the organizer's accepted demo link, remains pending.

## Release verification

The approved implementation baseline is `a0c971a28159ff01b41146b2925e06d7318b0f03`. It is an ancestor of the integration merge on `main` (`1c51bc2`), and the merge tree matches the tested candidate.

| Check | Recorded result |
|---|---|
| Backend regression suite | 343 passed using isolated SQLite fixtures. One Starlette TestClient deprecation warning. |
| Frontend dependencies | Clean lockfile installation. All nine direct dependencies matched the committed lockfile. |
| Frontend lint and production build | Lint exited successfully with five warnings and zero errors. The production build passed. |
| A-04 integrated recovery | Closed for the scoped demo. One incident followed three failed probes, human approval, and one Docker restart attempt. The first verification round reported an API connection error, followed by three consecutive healthy rounds for both services. |

Incident `6a8b52ba-9b01-4c9a-9b36-35bc9c961b3a` reached `recovered` **5.597 seconds after approval**. Both services were healthy, and the recovered report remained available after dashboard refresh. All 12 exported backend evidence files matched the SHA-256 manifest. The original `integration-01.db` retained its SHA-256.

Unknown runtime denial and the R02/R03 failure and interruption paths passed automated tests. This demo did not exercise those paths live, nor did it verify persistence across a live control API restart (DB01). The incident snapshot contains probe, dependency, and runtime evidence. Timestamped session log excerpts are retained separately. QA01, overall RS-08, and submission sign-off remain pending. See [PLANNING.md](PLANNING.md#10-final-verification-and-delivery).

## Provider decision (2026-12-30)

- Primary provider: **Ollama**.
- Configured model: `qwen2.5:3b`.
- Fallback: the existing **deterministic stub**, explicitly labeled and subject to the existing recovery safety gates.
- Adaption trained-model validation: unavailable.

Verified evidence: Dec 30 Ollama incident `9b789bf4-0346-456d-922b-e3e090bf36c3` recorded diagnosis source `ollama`, a supported diagnosis with two valid evidence citations, and a successful recovery with three reported healthy verification checks. Investigation elapsed approximately 12.143 seconds from investigation request to `awaiting_approval`; this is not model inference latency. Actual Ollama inference latency and the historical model identifier were not independently retained.

The final integrated demonstration used the deterministic **stub** for diagnosis. Monitoring, human approval, Docker recovery, and verification ran live. The provider decision was recorded on Dec 30 after the Dec 28 G2 gate. Measured Adaption validation remains unavailable. No training artifacts, trained model, held-out comparison, or measured improvement were retained.

## Team & Contributions

| Captain | Contributions | GitHub |
|---|---|---|
| **Cap RS — Rushikesh** | Project architecture, backend, AI integration, recovery engine, Docker execution, team integration, and release management. | [iamsaintzeno](https://github.com/iamsaintzeno) |
| **Cap A — Anushka** | Service monitoring, demo services, monitoring validation, and evidence documentation. | [anushka-29007](https://github.com/anushka-29007) |
| **Cap S — Samruddhi** | Frontend architecture, dashboard, API integration, and public preview implementation. | [Samruddhi2507](https://github.com/Samruddhi2507) |
| **Cap RJ — Rutuja** | UI components, smoke testing, quality assurance, evaluation, and documentation consolidation. | [rutujauddesh](https://github.com/rutujauddesh) |

## License
To be decided by the team before public release. Do not publish secrets or private datasets.
