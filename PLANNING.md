# CloudPilot — Two-day execution plan
**OpenVerse '26 | QuantumCoders | 28–29 December 2026 (IST)**  
Prepared 27 December. Main goal: **finish the full scoped MVP by the evening of Dec 29**, leaving time for prototype/PPT submission. The previous broader plan extends to Jan 1; Dec 30–Jan 1 remain for final verification, fixes and submission. No assumption that existing code is complete.

**Status note:** The dates, estimates, gates, and original task TODOs below are historical sprint planning. The release evidence and current disposition are recorded in the release sections and linked owner documents; historical targets are not evidence that a check passed.

## 1. Team agreement before coding (Dec 27 evening, if available)
- [ ] Cap RS adds PRD.md and PLANNING.md to the repository alongside README.md, CONTEXT.md, GITHUB_GUIDE.md.
- [ ] Confirm official event deadlines and whether local/recorded demo and Adaption participation satisfy requirements.
- [ ] Cap RS confirms everyone's availability (hours, laptop, internet, Docker, Python, Node, Git, access).
- [ ] Everyone clones and reads all five files; agrees on P0 scope and ownership.
- [ ] Create GitHub issues from task IDs below; use an issue board or shared chat if Projects unavailable. All tasks initially TODO until verified.
- [ ] Agree on one integration host owned by RS or A; don't share the local database across machines. Each developer has own local copy.

**Document rules:** [PRD.md](PRD.md) = product scope; [CONTEXT.md](CONTEXT.md) = technical source of truth; [README.md](README.md) = setup; [GITHUB_GUIDE.md](GITHUB_GUIDE.md) = collaboration; this file = execution. If dates differ, this 2-day sprint is the more specific target, not a technical contract override.

## 2. Workload and captain assignments
Not equal coding complexity: Cap RS owns the backend and most complex policy/model work; Cap S independently owns UI integration; Cap A builds the controlled target and monitoring; Cap RJ gets functional components and QA with support. Estimated focused hours across two days, excluding breaks and possible optional evening prep. Confirm availability; if anyone cannot meet estimates, shrink optional scope rather than overwork or silently shift unsafe work to an inexperienced teammate.

| Captain | Branch | Primary responsibility | Planned effort |
|---|---|---|---:|
| Cap RS | feat/backend | SQLite, API, state machine, AI adapter, policy, private recovery worker, final integration | 17–18 h |
| Cap S | feat/frontend | Types, UI scaffold, dashboard, state/actions, API integration, build | 13–14 h |
| Cap A | feat/monitoring | Two demo services, Compose, monitoring, fault/recovery evidence, tests; pair on worker | 12–13 h |
| Cap RJ | feat/testing-ui | StatusCard, EvidenceList, IncidentReport, smoke, runbook and demo evidence | 9–10 h |

Pairing hours count for each participant. RS/A share review and integration of recovery, S/RJ share component handoff; each still edits only owned files. Cap RJ should not be assigned only documentation and should not be responsible for privileged executor changes.

## 3. Critical path and checkpoints

```mermaid
flowchart TD
    B[Bootstrap contracts and scaffold] --> DB[RS: DB helpers and API]
    B --> T[A: demo services]
    B --> F[S: shared types and fixtures]
    F --> C[RJ: components]
    T --> M[A: monitor]
    DB --> M
    DB --> A[RS: diagnosis and approval]
    M --> W[RS + A: controlled worker]
    A --> W
    F --> U[S: live UI integration]
    C --> U
    A --> U
    W --> E[All: end-to-end test]
    U --> E
    E --> Q[RJ: smoke and report]
    Q --> R[Prototype freeze and demo]
```

| Gate | Deadline IST | Required evidence (not just verbal status) |
|---|---|---|
| G0 contracts | Dec 28 10:00 | Branches/access, shared schema/helpers and frontend fixture interface agreed |
| G1 detection | Dec 28 13:00 | Docker demo healthy then stopped; monitor creates exactly one incident, API read works |
| G2 provider choice | Dec 28 14:00 | Document actual Adaption/alternative readiness; proceed without waiting |
| G3 integrated workflow | Dec 28 20:00 | Live UI with incident + diagnosis (stub clearly labeled if needed); approved restart path attempted and blocker logged |
| G4 real flow | Dec 29 13:00 | One validated real diagnosis if available, one genuine allowed approved restart with verified healthy probes, report |
| G5 freeze | Dec 29 17:00 | All P0 fixes reviewed, safety suite and smoke results known; feature freeze |
| G6 delivery | Dec 29 20:30 | Backup video, PPT, README and actual results ready; confirm portal receipt before official deadline |

If G1 or G3 slips >60 minutes, drop optional work and pair on integration. If G4 slips, stop provider experiments and focus on functional safety. G5 is a release decision, not permission to hide failures. Do not execute a dangerous or unverified recovery to meet a deadline.

## 4. Two-day timetable (IST)
Work in parallel; times are coordination windows, not mandatory nonstop work. Take meal and rest breaks; only owners with work remaining continue in the later block.

### Day 1 — Dec 28: Build complete vertical slice
| Time | Cap RS | Cap S | Cap A | Cap RJ |
|---|---|---|---|---|
| 09:00–10:00 | Kickoff, bootstrap and publish DB interfaces | Scaffold and shared fixture/TS types | Verify Docker and fixed demo contracts | Read PRD, setup, agree component props with S |
| 10:00–13:00 | RS-01/02: DB, reads, state, early stub interface | S-01/02: fixture UI, incident layout | A-01/02: Compose, health + monitor | RJ-01: status/evidence UI with fixtures; checklist |
| 13:00–14:00 | Lunch / G1 check | Lunch | Show detection evidence by G1 | Record G1 result |
| 14:00–16:00 | RS-03/04: provider decision, validated diagnosis, proposal/approval | S-03: live API/polling and approve/reject UI | A-03: runtime/log evidence, pair with RS | RJ-02: report UI; review with S |
| 16:00–16:30 | Break; PR review and sync | Review RJ PR | Review monitor/worker interface | Smoke UI against real reads |
| 16:30–19:00 | RS-05: executor + verification with A | Live integration and error states | Pair worker/recovery tests | Smoke checklist, report gaps, help test |
| 19:00–20:00 | G3 integration; fix blocker if necessary | One end-to-end browser run | Controlled stop/restart; check observations | Log actual results and remaining cap tasks |

RS may use one short later block only if agreed and necessary; other captains finish when scheduled work is done. Do not stay blocked waiting for another branch; use agreed fixtures and mock interfaces until handoff.

### Day 2 — Dec 29: Integrate, test, submit
| Time | Cap RS | Cap S | Cap A | Cap RJ |
|---|---|---|---|---|
| 09:00–10:30 | Merge/review, actual model call or documented limitation | Sync, fix API issues | Reproduce fault reliably | Fresh clone/runbook and gap list |
| 10:30–13:00 | RS-07: denial, mismatch, duplication and recovery tests | Full live flow; verify controls | A-04: monitor/recovery validation | RJ-03: smoke and actual results |
| 13:00–14:00 | Lunch / G4 check | Lunch | Lunch | Record G4 decision |
| 14:00–16:00 | Fix P0 defects; if stable, provider comparison only | Error states, frontend build | Repeat crash/healthy tests; secondary scenarios only if stable | Fresh-clone check; evidence + demo script |
| 16:00–17:00 | G5 safety/release review | Check main build | Confirm reproducible recovery | Evaluation doc; check checklist |
| 17:00–18:00 | Break / prepare PPT outline | UI screenshots | Architecture and technical demo notes | Results, slides inputs, demo rehearsal |
| 18:00–20:30 | Final integration and submission owner | Record/rehearse real UI | Trigger controlled fault and verify | Backup video, final checklist and portal receipt support |

Official prototype deadline previously discussed: Dec 29 11:59 PM IST; verify portal. Aim to submit by 21:00 to preserve buffer. Dec 30–Jan 1: only release fixes, final evaluation and required deliverables; no assumption of new scope.

## 5. Issue/task board (copy task titles into GitHub Issues)
Status starts TODO. Use the status section below to track progress; no task is done until acceptance evidence is supplied. Estimated effort includes local testing except where a review or shared checkpoint is explicitly separate.

### Cap RS — feat/backend (17–18 h)
| ID | Task / deliverable | Status | Estimate | Depends on | Done when |
|---|---|---|---:|---|---|
| RS-01 | Bootstrap, config, schemas, db.py shared helpers | Implementation closure recorded; live integration remains per dependent tasks | 2 h | Repo/docs | Signatures published to A/S; DB initializes safely; ignore/env example |
| RS-02 | Incident/API reads, investigate state + audit | Live dashboard and report verified in the integrated demo | 2 h | RS-01 | Frozen /api/v1 response schema; persisted state, mocked read tests |
| RS-03 | Stub + validated model adapter, actual fallback behavior | Implementation closure recorded; a recorded successful Ollama trial exists, but final AI release acceptance remains open | 2 h | RS-01 | One adapter, explicit source, invalid/timeout output abstains |
| RS-04 | Deterministic proposal, approve/reject, expiry and atomic gate | Implementation closure recorded; live duplicate/stale demonstrations remain per safety integration | 2.5 h | RS-02/03 | No stale/wrong/unsupported approval; duplicate rejected |
| RS-05 | Private executor and verify (pair A) | Live approved Docker restart and verification passed under A-04 | 3 h | RS-04, A-03 | Fixed restart on named service only, atomic claim, fresh verification |
| RS-06 | Adaption readiness + real provider trial | Provider selection and limitation disclosure complete (2026-12-30); measured Adaption validation unavailable and G2 timing was missed | 1 h | RS-03 | Actual decision by G2; measured trial or disclosed unavailable, no waiting |
| RS-07 | Safety tests, interrupted state, recovery failure | Deterministic acceptance passed; live R02/R03 negative-path demonstrations not performed | 2 h | RS-04/05 | P01–P03/R01–R03 evidence; errors not hidden |
| RS-08 | Integration, code review, release decision and submission | Open: implementation integrated and candidate verified. QA01, release decision, and submission sign-off pending. | 2–3 h | All P0 | Reviewed main, final decision, no fabricated claims |

#### Implementation, release-candidate and demo evidence

- **Implementation integration:** PR #12 merged the approved candidate `a0c971a28159ff01b41146b2925e06d7318b0f03` into `main` at `1c51bc2`. The merge has the same tree as the tested candidate.
- **Automated release-candidate checks:** 343 backend tests passed using isolated SQLite fixtures, with one Starlette TestClient deprecation warning. The committed frontend lockfile installed successfully, all nine direct dependencies matched, lint finished with five warnings and zero errors, and the production build passed. The earlier `26c1117` backend baseline recorded 330 full-suite passes and 23 targeted safety passes.
- **A-04 closed for the scoped demo:** The isolated `demo-api` stop caused three consecutive timeouts and opened incident `6a8b52ba-9b01-4c9a-9b36-35bc9c961b3a`. The worker observed `exited`, and the monitor separately confirmed the dependency was healthy. Human approval led to exactly one Docker restart attempt. The first verification round saw an API connection error, followed by three consecutive rounds with both services healthy. The incident reached `recovered` 5.597 seconds after approval and remained available after dashboard refresh. The demo used the deterministic **stub** for diagnosis.
- **Evidence integrity:** All 12 exported backend evidence payloads matched the SHA-256 manifest. The original `integration-01.db` retained its SHA-256. The incident snapshot contains probe, dependency, and runtime evidence. Timestamped monitor and worker excerpts are retained separately.
- **RS-03 provider evidence:** a successful Ollama recovery trial is recorded in the database-derived evidence package, with source `ollama`, valid diagnosis citations and three reported healthy verification checks. This is implementation/provider evidence, not Adaption measured validation or final AI release acceptance.
- **RS-06 provider decision (2026-12-30):** complete for provider selection and limitation disclosure. Primary provider: Ollama; configured model: `qwen2.5:3b`; fallback: the existing explicitly labeled deterministic stub, subject to the existing safety gates. Dec 30 evidence includes Ollama incident `9b789bf4-0346-456d-922b-e3e090bf36c3`, source `ollama`, one supported diagnosis with two valid evidence citations, and successful recovery with three reported healthy verification checks. Investigation reached `awaiting_approval` approximately 12.143 seconds after investigation request; this is not model inference latency. Actual model inference latency and the historical model identifier were not independently retained.
- **RS-06 limitations:** The provider decision was recorded on Dec 30, after the Dec 28 G2 gate. Earlier project notes mentioned synthetic dataset preparation. Adaption trained-model validation remains unavailable. No independent training artifacts, trained model, held-out baseline/adapted comparison, or measured improvement were retained.
- **RS-07 safety and live coverage limits:** Automated tests cover unknown runtime denial, wrong or stale approvals, duplicates, R02 terminal failure without retry, and R03 interrupted recovery without replay. Live unknown-runtime denial, R02 command or health failure, and R03 worker interruption were not performed. The recovered dashboard refresh did not exercise DB01's live control API restart. A live rejected, expired, or unsupported demo case has not been verified in the retained integrated run.
- **A-06:** The integrated monitoring evidence review is documented in [Cap A's evidence record](docs/cap-a-a04-closure-a06-monitoring-evidence.md), and its canonical backend archive is `docs/evidence/integrated-demo/verified-backend-evidence.zip`. Evidence review is recorded; owner demo review and limitation sign-off remain open.
- **QA01 and RS-08:** The candidate passed its automated checks and the demo host run. Independent clean-machine setup, the overall release decision, and submission sign-off remain pending.

### Cap S — feat/frontend (13–14 h)
| ID | Task | Estimate | Depends on | Done when |
|---|---|---:|---|---|
| S-01 | Vite scaffold, types.ts and fixture contract | 1.5 h | CONTEXT | Early reviewed scaffold; props handed to RJ |
| S-02 | Dashboard, list/detail, typed API client, status polling | 4 h | S-01; RS-02 for live | Fixture clearly labeled, then live JSON; empty/error/null states |
| S-03 | Investigation/approval/reject controls and progress | 3 h | RS-04 | State-gated buttons, proposal ID, expiry, 409 refresh, no duplicates |
| S-04 | Integrate RJ components, report data and responsive layout | 2 h | RJ-01/02 | Real evidence/report visible; keyboard usable |
| S-05 | Build, review RJ PR, integration and demo fixes | 2.5–3.5 h | S-02/03/04 | npm run build passes; real flow recorded |

### Cap A — feat/monitoring (12–13 h)
| ID | Task | Estimate | Depends on | Done when |
|---|---|---:|---|---|
| A-01 | Two FastAPI demo services + Compose; fixed health endpoints | 3 h | CONTEXT | Named isolated stack runs; actual stop visible; loopback ports |
| A-02 | Health/latency probe loop and DB incident dedup | 3 h | RS-01, A-01 | 3 consecutive failing probes → one incident, no repeats |
| A-03 | Runtime/evidence handoff with RS, worker pairing | 2 h | A-02 | Fresh exited observation, bounded evidence, dependency state available |
| A-04 | Monitor tests and reproducible recovery smoke | 3 h | RS-05, A-03 | Actual probes verify restored service; unknown fails safely |
| A-05 | Secondary dependency/slow fixtures only if P0 stable | 0–1 h | G4 | Recommendation-only; otherwise explicitly deferred |
| A-06 | Review and demo support | 1 h | A-04 | Repeatable fault procedure and clear limitations |

### Cap RJ — feat/testing-ui (9–10 h)
| ID | Task | Estimate | Depends on | Done when |
|---|---|---:|---|---|
| RJ-01 | StatusCard.tsx and EvidenceList.tsx | 2 h | S-01 | Actual typed component PR; unknown and empty states |
| RJ-02 | IncidentReport.tsx and smoke checklist | 2 h | S-01/02, API report | Shows real audit and verification; mock data only while developing |
| RJ-03 | Smoke tests and actual evaluation doc; pair with A | 2 h | G3 | Records actual commands/results, expected vs actual |
| RJ-04 | README fresh-clone run and troubleshooting | 1.5 h | G4 | Another machine launches; issues recorded, no secret sharing |
| RJ-05 | Demo recording/PPT evidence and submission check | 1.5–2.5 h | G5 | Actual footage, metrics, limitation notes |

Estimates are planning values, not guaranteed delivery. Do not add scope because a task finishes early: assist tests, review or integration first.

## 6. Handoffs, pairing and merge ordering
| Provider → consumer | Handoff | Deadline |
|---|---|---|
| RS → A | Shared DB init/connect/probe/incident/runtime helper names, expected params and return shapes; agreed imports | G0 |
| RS → S/RJ | API response fixtures and null/state enum contract | G0 |
| S → RJ | Frontend scaffold PR, exact component props, shared types | G0 or immediately after |
| A → RS | Compose project/service names, probe evidence, runtime observation input and healthy dependency check | G1 / A-03 |
| RS → S | Live API (localhost), status/investigate/approve/reject/report behavior | G3 |
| RJ → S | Reviewed components and any outstanding UI assumptions | Day 1 evening |
| All → RJ | Actual logs/test output (sanitized), screenshots, model version/source and limitations | G4/G5 |

Merge small compatible PRs: bootstrap + S scaffold early, A demo/monitor and RS API sliced by dependency, RJ components, S integration, RS worker/model and tests. No broken imports in main; use agreed mocked modules/fixture shapes for independent work. Once an early PR is merged, sync main before subsequent work; follow GITHUB_GUIDE for additional branches/PRs. Avoid squashing unrelated changes into one PR. Review RS worker with A; S reviews RJ; RS reviews A/S; RJ supports smoke review.

## 7. Coordination system
Use GitHub Issues/Projects if available; otherwise one shared chat thread and this checklist. Create columns TODO → IN_PROGRESS → BLOCKED → REVIEW → DONE. Each issue assigns one captain, dependency IDs, PR and acceptance criteria. Update when changing status, at gates, or when blocked. Do not mark DONE simply because an AI agent said completed. Done = code reviewed, tests actually run, contract met, merged or explicitly gate-approved. Never overwrite another captain's files.

### Standup (10 minutes, 09:00 IST)
- What did I merge or finish?
- What am I working on next (task IDs)?
- What do I need from another captain?
- Is anything blocking a checkpoint?

### Blocker rule
After 20 minutes, post precise problem; after 45 minutes, pair with owner or RS. If not solved by next gate, cut optional feature or decide on a safe fallback. Avoid one teammate silently waiting.

### Shared update template
```text
Captain:
Task ID:
Status: TODO / IN_PROGRESS / BLOCKED / REVIEW / DONE
Branch + PR:
Completed (with test command/result):
Next:
Dependency/blocker (who, by when):
Contract or safety changes: none / needs review
```

### Current snapshot
| Captain | Active task | Status | Next handoff | PR |
|---|---|---|---|---|
| Cap RS | RS-08 | Implementation merged, candidate verified, A-04 closed for the scoped demo | QA01 and release/submission sign-off | #12 (implementation) |
| Cap S | Frontend acceptance | Local lint/build results recorded. Public-preview source is on `main` via PR #13. Deployment and smoke at `55e4d35` are team-reported, and deployed bundle parity was not independently verified | Review frontend acceptance note; QA01 remains separate | — |
| Cap A | A-04 / A-06 | A-04 closure recorded; A-06 evidence review documented; owner sign-off pending | Review evidence qualifications and sign-off | — |
| Cap RJ | QA01 / documentation review | Independent fresh-clone QA01 and release/submission sign-off remain pending | Review docs and coordinate independent QA01 | — |

## 8. AI assistants: working instructions
Every coding session starts by reading all five files and checking branch/status. Use the captain-specific prompts in CONTEXT, adding: "My active task is [ID] from PLANNING.md; my acceptance criteria are [IDs] from PRD.md. Plan first; implement within file ownership. Do not change API schemas without team agreement. Report commands, actual outputs and blockers. Do not commit, push, or deploy until authorized."

Use ChatGPT to explain unfamiliar concepts or plan/debug; Codex/Copilot for repository-aware changes and tests. One editing assistant per branch. No autonomous production changes, secrets in prompts, paid API calls without approval, or invented test results.

## 9. Go/no-go and fallback decisions
| Risk | Trigger | Decision / owner |
|---|---|---|
| Adaption not trained or accessible | G2 Dec 28 14:00 | RS selects approved hosted/local model after checking; continue stub integration, disclose status |
| Model invalid or unavailable | During test | RS returns unknown/no action; real AI milestone incomplete if no successful inference |
| Docker setup blocked | G1 | A and RS pair; try designated integration host; if still impossible, agree explicitly simulation-only contract update; label incomplete real recovery |
| Backend/DB handoff late | G0/G1 | S/RJ keep labeled fixtures; RS publishes interface first; A mocks DB only for local tests |
| Worker cannot prove safety | G4/G5 | Disable executable recovery; recommendation-only demo, report failed criteria |
| UI slips | G4 | S keeps one minimal page; remove charts/animation; RJ assists component integration |
| Team time insufficient | Any gate | Drop all P1/P2 tasks; keep safety, state, evidence, actual verification and honest results |
| Public demo not possible | G5 | Verify organizer accepts recording; don't expose localhost API/Docker to internet |

**Decision rule:** never weaken policy checks to get an impressive demo. Stub ≠ real model; simulated reset ≠ actual Docker restart. Mark missing milestones honestly.

## 10. Final verification and delivery

- [x] Demo host reached a healthy localhost baseline with an isolated database. A real Docker stop caused one incident after three failed probes.
- [x] The integrated run used a labeled stub diagnosis. An earlier live Ollama trial is recorded separately. Measured Adaption validation is unavailable.
- [x] The approved restart executed once and verified three consecutive healthy rounds for both services. The recovered report, audit, and evidence hashes were verified.
- [x] The exact release candidate passed the full backend suite, frontend lockfile checks, lint, and production build.
- [ ] Review remaining acceptance evidence and record unperformed cases, including live DB01 and the rejected, expired, or unsupported demo case.
- [ ] **QA01:** A teammate follows the README from a fresh clone on another machine and records the result.
- [x] **Public fixture preview:** Deployment and initial/Refresh now smoke observations are team-reported at [cloudpilot-psi.vercel.app](https://cloudpilot-psi.vercel.app/) (revision `55e4d35`); no recovery action was triggered. See [frontend acceptance](docs/frontend-acceptance.md). This does not verify recovery mutations or backend authorization.
- [ ] **RS-08:** Complete the release review, record the decision, and complete the evaluation documentation; the planned `docs/evaluation.md` is unavailable in this release checkout.
- [ ] **Submission sign-off:** Confirm the exact portal cutoff, required fields, repo visibility and license, accepted demo link, and any Adaption link requirement. Confirm the short video, backup recording, and presentation are ready, then retain the submission receipt.

### Three-minute demo order
0:00–0:25 problem + healthy state. 0:25–0:50 trigger isolated stop and show incident. 0:50–1:25 investigate with actual model/source and evidence. 1:25–1:55 approve fixed restart and verify health. 1:55–2:20 show report + rejected action/unknown case. 2:20–3:00 architecture, Adaption status, actual metrics, limitations. If live failure, use clearly labeled recorded real run.

### After the two-day sprint
Dec 30–Jan 1: targeted fixes and regression, optional measured model comparison only if core stable, final deliverables and organizer-approved submission. Team retrospect: actual hours, PRs, blockers, handoffs, test results, what to improve. Do not continuously expand the MVP.
