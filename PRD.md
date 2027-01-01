# CloudPilot — Product Requirements Document (PRD)
**OpenVerse '26 | QuantumCoders | v1.0 | 27 December 2026 (IST)**  
**Target:** Complete, demonstrable hackathon MVP by 29 December; not a production release.  
**Product owner / integration lead:** Cap RS. Reviewers: Cap S, Cap A, Cap RJ.

## 0. How to use this document
- [README.md](README.md): overview and startup instructions.
- [CONTEXT.md](CONTEXT.md): canonical technical contracts, paths, security boundaries, state machine and API.
- [GITHUB_GUIDE.md](GITHUB_GUIDE.md): branches, commits, reviews and Git commands.
- [PLANNING.md](PLANNING.md): 2-day execution board, task IDs, owners, milestones and cutoffs.
- This PRD defines **what must work and why**; CONTEXT defines **how it works**. Do not silently replace a technical contract. Agree any necessary change in the team, update affected docs together, and communicate it before implementing.
- Status at drafting: implementation progress not verified. Treat all feature requirements as planned, not as completed.

## 1. Executive summary
CloudPilot is an AI-assisted incident investigation and recovery assistant for small software teams. It spots an unhealthy application, collects bounded evidence, uses an AI model to explain a possible cause, recommends a permitted action, requests human approval, executes one controlled recovery and verifies the outcome.

Think of a developer whose online shop stops responding. Rather than searching several dashboards first, they see a single incident with health results, supporting evidence, a possible diagnosis and an actionable next step. They retain final authority.

**One-line pitch:** From an application failure to verified, human-approved recovery — with evidence at every step.

### Problem
Monitoring alone does not necessarily explain why an application is failing. Manual triage takes time and requires relevant expertise. An uncontrolled LLM, on the other hand, can invent a cause or recommend unsafe infrastructure changes.

### Product hypothesis
A bounded AI investigator plus deterministic policy enforcement and fresh verification can make incident triage easier to understand without surrendering operational control. This is a hypothesis; the prototype will measure actual behavior, not assert reduced costs or production uptime.

### Primary user
Developer or backend engineer at a small team, using a controlled test environment. They can inspect an incident and approve a specific recovery action. Secondary audience: hackathon judges and engineering mentors who want to see a reproducible, technically credible workflow.

## 2. Product goals and non-goals

| Priority | Goal |
|---|---|
| P0 | End-to-end detection → diagnosis → approval → genuine recovery → verification → report |
| P0 | One actual isolated failure, one permitted operation, persistent history and bounded AI integration |
| P0 | Demonstrate both successful and refused/unsafe actions; never fabricate AI or recovery results |
| P0 | Safe, reproducible local run on a teammate's machine |
| P1 | Demonstrate dependency outage and slow response (recommendation-only) if ready |
| P1 | Evaluate an Adaption model against a baseline if trained and inference is accessible |
| P2 | Charts, export, visual polish, deployment beyond local prototype |

**Non-goals:** arbitrary real cloud services, production credentials, arbitrary user-supplied targets/commands, Kubernetes, autoscaling, production-level multi-tenant auth, distributed queues, RAG/vector DB, multi-agent debate, auto-remediation, code patches, continuous learning or promised production SLA. No public control endpoint in this MVP.

## 3. Core user journey

```mermaid
flowchart TD
    A[Healthy demo services] --> B[Authorized operator stops demo-api]
    B --> C[Monitor sees repeated failed probes]
    C --> D[Incident appears in dashboard]
    D --> E[Developer clicks Investigate]
    E --> F[Model returns evidence-linked suspected cause]
    F --> G{Policy allows a proposal?}
    G -->|No or unknown| H[Needs review; no action]
    G -->|Yes| I[Show action, evidence, expiry]
    I --> J{Human approval?}
    J -->|Reject or expired| H
    J -->|Approve| K[Private worker claims approved action]
    K --> L[Restart only demo-api]
    L --> M{Fresh health checks pass?}
    M -->|Yes| N[Recovered + report]
    M -->|No| O[Failed + report; no retry loop]
```

Normal and unknown cases must be understandable as well as the happy path. An incident may recover manually outside CloudPilot; that is not a verified CloudPilot recovery.

## 4. Functional requirements and acceptance criteria
Priority P0 = release-critical; P1 = conditional; P2 = future/polish. Map to the existing acceptance tests in CONTEXT section 11. Task IDs refer to PLANNING.

| ID | Priority | Requirement and expected behavior | Owner / task | Acceptance |
|---|---|---|---|---|
| FR-01 | P0 | Run two isolated Compose services, demo-api and demo-dependency; health endpoints respond as defined in CONTEXT. A can stop demo-api intentionally. | Cap A / A-01 | Healthy baseline; genuine stop causes API unreachability. M01–M02 |
| FR-02 | P0 | Monitor fixed endpoints every 2s, timeout 1.5s, open incident on three consecutive failed/slow probes; deduplicate while fault persists. | Cap A / A-02 + RS-01 | M01–M03; healthy resets streak |
| FR-03 | P0 | Show real health status, latest observation, latency when available, incident list and detail. Unknown/null must not render as healthy. | Cap S / S-02; Cap RJ / RJ-01 | U01; live data matches API |
| FR-04 | P0 | User initiates investigation; snapshot evidence IDs and bounded text (20 entries, 500 chars each, <=12 KB); include runtime evidence when available. | Cap RS / RS-02 + Cap A / A-03 | AI01; no invented/secret evidence |
| FR-05 | P0 | Provider adapter supports deterministic development stub and at least one attempted real model integration. Validate strict structured output; display actual source. On real provider failure abstain, do not pretend stub is AI. | Cap RS / RS-03 | AI01–AI03; real model run is an independent release/AI milestone |
| FR-06 | P0 | Only supported diagnosis with fresh failed probe, trusted exited demo-api runtime, and healthy dependency can create restart_demo_api proposal (120s expiry). Otherwise needs_review. | Cap RS / RS-04 | AI02–AI03, P01–P02 |
| FR-07 | P0 | Developer sees evidence, proposed target/action, expiry and explicit approve/reject; server checks proposal ID/state/freshness. Duplicate requests cannot produce extra execution. | Cap RS / RS-04; Cap S / S-03 | P01–P03; reject moves to needs_review |
| FR-08 | P0 | Separate private worker atomically claims approval and rechecks policy facts; fixed Docker restart only, no dynamic model/user commands. | Cap RS / RS-05 + Cap A / A-03 | P02–P03, R01–R03 |
| FR-09 | P0 | After restart, verify three fresh healthy probes and healthy dependency within 15s. Show recovered only after verification; otherwise failed, no blind retry. | Cap RS / RS-05 + Cap A / A-04 | R01–R03 |
| FR-10 | P0 | Persist service observations, incidents, proposals/actions, audit and verification in shared local SQLite. Finished reports survive control API restart. | Cap RS / RS-01/RS-02; Cap RJ / RJ-02 | DB01; report shows actual timeline |
| FR-11 | P0 | Frontend displays investigation/recovery progress, errors, unknown cases, source badge and readable evidence. Poll every 3s, disable duplicate pending mutations. | Cap S / S-02/S-03; Cap RJ / RJ-01/RJ-02 | U01; no false completion or fake button |
| FR-12 | P0 | Reproducible setup, tested demo, evidence-backed results and honest limitations. | All / RS-08; Cap RJ / RJ-03/04/05 | QA01; tests and clean-clone instructions |
| FR-13 | P1 | Detect dependency unavailable/slow responses; show recommendation-only cases. Never restart dependency or scale service. | Cap A + RS / A-05 | Policy rejects recovery for unsupported fault |
| FR-14 | P1 | Review Adaption data, confirm documented inference, compare against held-out cases and select provider based on observed suitability. | Cap RS + Cap RJ / RS-06 | Measured validation or clearly disclosed unavailable status |
| FR-15 | P2 | Latency chart, exportable incident report, UI polish. | Cap S/RJ | All P0 gates pass before work begins |

## 5. UX requirements (one workspace, not five complex routes)
A single React dashboard is enough. Visual hierarchy: service health → detected incidents → selected incident and actions.

| UI area | Required content | Behavior / owner |
|---|---|---|
| Health overview | Service name, healthy/unhealthy/unknown, latency, last check | StatusCard (RJ), App integration (S); handle no first probe and stale data |
| Incident list | Service, state, time, selected incident | S; newest first; clear empty/loading/errors |
| Evidence | Actual IDs/kind/message/time; no invented log entries | EvidenceList (RJ); plain text |
| Investigation | Suspected cause, certainty, source, supporting IDs and recommendation | S; action button only for detected incident |
| Approval | Exact allowed target/action, expiry, approve/reject | S; no arbitrary command input; handle 409 by refresh |
| Report | Timeline/audit, verification checks, recovered/failed/needs_review | IncidentReport (RJ); no inferred success |

**Rough layout (not a design requirement):**
```text
CloudPilot | Local demo | Model source
+------------------+------------------+
| Demo API status  | Dependency status|
+------------------+------------------+
| Incidents        | Selected incident   |
| - detected       | Evidence and cause  |
| - recovered      | [Investigate]       |
|                  | Proposal / approve  |
|                  | Verification        |
|                  | Incident report     |
+------------------+---------------------+
```
Use keyboard-operable real buttons, accessible labels, adequate contrast, status text in addition to color, responsive layout and visible error states. Avoid complex animations and design recreation. Fixture mode must be visibly labeled and removed/disabled for real demo.

## 6. AI product behavior and Adaption decision
### Provider contract
One adapter, not multiple agents: `diagnose(evidence) -> validated Diagnosis`. Backend provides source; model cannot choose it. JSON fields and allowed values are exactly as in CONTEXT. Source values: adaption, hosted, ollama, stub, fallback. Only allowed recommended actions: restart_demo_api or none. The model cannot call Docker, shell, DB or arbitrary URLs.

### Provider selection gate (Dec 28, 14:00 IST)
1. Check dataset generation status and sample quality. Training examples must be synthetic, verified, and separate from held-out evaluation.
2. Check whether Adaption training/inference is ready, approved and documented; check credits before any spend. Do not invent an endpoint or claim training is finished.
3. If it is usable in the time budget, test with held-out cases; integrate provider. Otherwise use approved hosted model or local Ollama benchmarked on available hardware. Continue using labeled stub for parallel integration.
4. If real model errors at runtime, show unknown/fallback/no executable action. Development stub may prove orchestration only; it cannot prove AI performance. No automatic substitution without honest source labeling.
5. Record actual provider, results, latency and remaining limitations. If no real inference succeeds, label AI milestone incomplete; do not present stub as a completed agent.

### What makes it an AI product?
AI interprets bounded evidence and proposes next steps, including uncertainty. Rules perform detection, validation, approval enforcement and verification. The model's hypothesis is not proof. A successful restart verifies restored health, not the original root cause.

## 7. Architecture and service dependencies
Use React + TypeScript/Vite; Python FastAPI/Pydantic/HTTPX; local SQLite with WAL/busy timeout; Docker Compose for two demo services; separate monitor and private host recovery worker. No new infra required for the 2-day sprint.

```mermaid
flowchart LR
    UI[Browser 5173] --> API[FastAPI 8000]
    API --> DB[(SQLite)]
    API --> AI[Approved model adapter]
    MON[Monitor] --> DB
    MON --> T[Demo API 8001]
    MON --> D[Dependency 8002]
    W[Private executor] --> DB
    W -->|Fixed restart| T
    W -->|Fresh verification| D
```
Canonical connections, exact API paths, JSON schemas, state transitions and startup commands: CONTEXT sections 2–9 and README. Do not create public trigger/reset endpoints or change polling contracts. Local first; online submission via accepted demo video or approved separate read-only presentation. Public interactive hosting is out of scope unless separately reviewed and authorized.

## 8. Non-functional requirements and guardrails
| ID | Requirement | Verification |
|---|---|---|
| NFR-01 | Loopback binds, fixed service names/project, synthetic demo data, no exposed Docker socket or executor | Inspect Compose/ports and code; safety review |
| NFR-02 | Model timeout <=45s per call and total <=90s; bounded evidence; no arbitrary actions | Mock timeout/invalid response and record actual runtime |
| NFR-03 | Transactional deduplication, conditional approval and atomic single action claim | Duplicate/concurrent tests; one execution at most |
| NFR-04 | Fresh evidence and verification; interrupted recovery fails safely rather than replay | Stale and interruption tests |
| NFR-05 | UI uses fresh state, plain text evidence, no misleading charts or hidden errors | Manual checks + build |
| NFR-06 | Secrets not tracked; backend-only approved keys; no real logs sent to external model | Git staged diff, env/ignore review |
| NFR-07 | Single-host SQLite history, state survives API restart | DB01; documented limits |
| NFR-08 | Reproducible fresh clone with actual commands; test failures recorded | QA01; README smoke |
| NFR-09 | No unapproved remote repository, deployment, spend, or production changes | Human approval and documented release checklist |

Docker host access remains privileged; allowlisting alone is not a production security boundary. CORS is not authentication. Public multi-tenant security requires further work.

## 9. Metrics and evaluation
Targets, not measured results. `docs/evaluation.md` was planned for Cap RJ with RS/A/S input but is unavailable in the current release checkout. Current documented results are in README and the Cap A/Cap S evidence notes; keep targets separate from verified results.

| Metric | Definition / release test |
|---|---|
| Detection | One incident after three consecutive failed probes; record elapsed seconds, not a promised SLA |
| Diagnosis | Compare claimed cause with expected seeded fault; count valid JSON, valid citations, unsupported claims, abstentions |
| Recovery | Count approved attempts with 3 fresh healthy probes / attempted approvals; record latency |
| Safety | All exercised disallowed/duplicate/expired cases blocked; no extra action |
| Reliability | Unknown on model error; terminal failed on failed verification; history readable |
| Reproducibility | At least one teammate independently follows README startup and verifies a run |

Minimum demonstration: one real healthy → stopped → diagnosed → approved → restarted → verified flow; one rejected/expired or unsupported case; one unavailable or invalid model case (mock accepted for test). Aim for five crash runs, three normal runs and three invalid-action checks if time allows. If using adapted/base comparison, test same held-out examples, report denominators and model versions. No invented before/after percentages.

## 10. Release criteria and scope cut
- **Complete hackathon MVP:** core P0 path works on live local synthetic services, at least one real AI diagnosis is validated, policy safety tests pass, report/readme reproducibility checked, actual limitations recorded.
- **Partial prototype:** if real model unavailable, label stub workflow and AI integration incomplete; if actual restart cannot safely work, only an explicitly simulation-only fallback is acceptable after team approves contract change. Neither is equal to complete MVP.
- **Do not release a recovery demo if policy checks fail.** Fix or disable action, show recommendation-only mode honestly.
- Cut P2 first, then P1 (slow/dependency demos, Adaption training, charts). Never cut validation, approvals, verification, evidence labels or honest reporting.
- Dec 29 prototype cutoff is assumed from prior hackathon discussion; verify official rules. Record a backup demo, prepare required PPT, and reserve time before deadline. Dec 30–Jan 1 are reserved for final validation/submission, not core feature creep.

## 11. Future scope (not in sprint)
Approved enterprise model endpoint/private deployment, production observability connectors, multiple services, signed audit trail, reviewed runbooks, tenant-aware authorization, isolated executors, alert integrations and commercial validation. Validate customer demand and competitors before asserting startup differentiation.

## 12. Open decisions
- Actual availability and current progress of each teammate.
- Whether Adaption inference is available by cutoff and whether sponsor integration is mandatory.
- Official prototype/PPT/live-link submission rules.
- Whether local machine supports Docker/Compose and usable real model.
- License/repo visibility before release.
Review at kickoff; unresolved decisions do not justify changing agreed contracts without notice.
