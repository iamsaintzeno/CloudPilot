# Cap A A-04 closure and A-06 monitoring evidence

**Prepared against:** `main` at `0354a021b03107f78f8e5e408ec9a8655aadfb55`  
**A-04 disposition:** Official PASS / closed at `0354a021`  
**A-06 disposition:** Integrated monitoring evidence reviewed and documented; monitoring evidence requirements satisfied.
**A-06 owner sign-off:** Demo review and limitation sign-off remain open.

This is a Cap A evidence record. It supplements the existing README, CONTEXT, PRD, and PLANNING documents; it does not replace their ownership or update their status checklists. It distinguishes retained live execution evidence from later isolated validation.

`Note: Portable references for evidence stored outside this repository are pending availability of the corresponding shared artifacts. Existing local paths are retained unchanged until those artifacts can be verified.`

## 1. A-04 closure record

The acceptance decision is PASS at commit `0354a021`. The retained live evidence package is the 2026-12-30 12:27:03Z package listed below. Its primary live incident snapshot predates the final sanitized historical-log validation and contains no `kind: log` evidence. The sanitized-log criterion is supported by the isolated databases and focused tests run against the implementation at the closure commit; this record does not claim those logs were present in the earlier live recovery snapshot.

| # | Acceptance criterion | Closure | Retained evidence and interpretation |
|---|---|---|---|
| 1 | Three consecutive API failure classifications, timestamps, and streak | PASS | Live package `read-only-freshness-and-records.json` contains the API probe series. `primary-api-status-three-failures.json` records `consecutive_failures: 6`; the incident-triggering timeout is timestamped `2026-12-30T12:15:24.958872Z`. |
| 2 | Incident deduplication while failure continues | PASS | `primary-incidents-deduplication.json` records one `demo-api` incident while the service failure streak continued; the service status later shows six consecutive failures. |
| 3 | Healthy reset and episode continuity | PASS | `services-post-recovery.json` records healthy API and dependency statuses with the API failure count reset to zero. `read-only-freshness-and-records.json` retains the original failure episode start. The live package does not show a second incident opened during the same continuing failure. |
| 4 | Fresh dependency and runtime evidence at decision timestamps | PASS — official closure; evidence scope qualified | `read-only-freshness-and-records.json` explicitly calculates snapshot collection at `12:15:26.474640Z`: probe age 1.515768s, dependency age 1.577781s, runtime age 0.320001s. Approval/recovery records and later runtime timestamps are also retained, but the package does not explicitly calculate both dependency and runtime ages at every later decision point. |
| 5 | Sanitized log attachment to incident evidence | PASS at closure commit | The original live `primary-incident-snapshot.json` contains probe, dependency, and runtime evidence, but no log item. The final isolated validation at `0354a021` attached two sanitized historical lines from a same-service, same-state, fresh observation when a newer observation had an empty log list. Original timestamp was preserved. See §1 for exact files and hashes. |
| 6 | Six-second freshness at snapshot, approval, and restart decisions | PASS — official closure; later decision evidence qualified | Snapshot freshness ages are explicit in `read-only-freshness-and-records.json`. The approval audit time is `12:17:08.239379Z`; the latest preceding persisted runtime row is `12:17:06.455458Z` (1.783921s earlier). The restart-attempt audit time is `12:17:09.234272Z`; the latest preceding persisted runtime row is `12:17:08.433734Z` (0.800538s earlier). These are timestamp-based runtime inferences, not recorded executor preflight observations. The package has no matching dependency observation/age calculation at approval or restart, so it does not independently demonstrate that full per-decision pair. The final implementation’s post-write-lock freshness check is covered by the targeted test result listed in §1. |
| 7 | Successful primary recovery and three post-restart healthy rounds | PASS | `primary-recovery-report.json` reports `recovered`, `healthy: true`, and `checks: 3`. `verification-rounds.json` has one initial unsuccessful round followed by three consecutive successful API and dependency rounds, ending at `12:17:13.513409Z`. |
| 8 | Stale-runtime negative check: `needs_review`, null proposal, zero action rows | PASS — official closure; row-count provenance qualified | `stale-negative-result.json` and `stale-negative-report.json` prove `needs_review` and a null proposal. Zero action rows were reported by the previous validation, but that count is not present in the packaged JSON and cannot be independently verified from those JSON files. |
| 9 | Unknown-runtime negative check: `needs_review`, null proposal, zero action rows | PASS — official closure; row-count provenance qualified | `unknown-negative-result.json` and `unknown-negative-report.json` prove `needs_review` and a null proposal. Zero action rows were reported by the previous validation, but that count is not present in the packaged JSON and cannot be independently verified from those JSON files. |
| 10 | Manifest completeness, hashes, and archive integrity | PASS | The final live ZIP has 51 entries, including `SHA256SUMS.txt` with 50 evidence-file entries. The archive passed integrity verification during the retained A-04 audit. Archive and manifest details are in §1. |

### A-04 artifact references and hashes

**Live evidence ZIP:** `C:\Users\LENOVO\OneDrive\Desktop\CloudPilot-A04-Live-Evidence-20261230T122703Z.zip`  
SHA-256: `CC82F877B97B254D22F549F512BE1A0B15059D84866FCFA967B57E83E56EABF7`

Important files inside that ZIP:

- `primary-api-status-three-failures.json`
- `primary-incidents-deduplication.json`
- `primary-incident-snapshot.json`
- `read-only-freshness-and-records.json`
- `primary-recovery-report.json`
- `verification-rounds.json`
- `stale-negative-result.json`, `stale-negative-report.json`
- `unknown-negative-result.json`, `unknown-negative-report.json`
- `runtime-observations.csv`, `monitor.log`, `worker.log`
- `SHA256SUMS.txt`

**Outer session archive:** `C:\Users\LENOVO\OneDrive\Desktop\CloudPilot-A04-Live-20261230T115549Z-e70e0a64.zip`  
SHA-256: `42D52044BF928CFADBFB8F2967DE55AE7F5F27FDC25BBD7F0F653D7514151DCC`  
It includes the final live evidence ZIP and the session database/lock artifacts. Preserve the archive as retained evidence; do not use its database as a demo database.

**Earlier A-04 evidence package:** `C:\Users\LENOVO\OneDrive\Desktop\CloudPilot-A04-Evidence.zip`  
SHA-256: `D393AFE9C065097727D7033F8C7B5F2C6FDAA7193F46FB8D5C455FC5884698F6`  
The duplicate `CloudPilot-A04-Evidence (1).zip` has the same SHA-256. Its embedded `A04-AUDIT.md` is an earlier audit marked NOT PASSED and is superseded by the live package and closure-commit validation above; retain it as historical provenance rather than the current disposition.

**Final isolated sanitized-log validation:**

- `C:\Users\LENOVO\AppData\Local\Temp\CloudPilot-A04-final-c0035724cf2c47e38b963d9c3dc79df7\validation-results.json` — SHA-256 `93D71A5ADD58AF7A1F1AD52CB446BB98A8A545537D7CE083A36AC56E2FD2284F`
- `historical-logs-empty-latest.db` — SHA-256 `1B6445F015F195369AF355B1CA8680BD67B92F43DA8FD5108EDBA22867789B08`
- `latest-running-authority.db` — SHA-256 `B3FDC6A1C962BDD57B4FE6215135723962B13413802B6A41344929D3AA81B175`
- The historical-log case persisted two `kind: log` items with their original timestamp `2026-12-30T13:55:40.485533Z`; snapshot collection was `13:55:42.090848Z` (1.605315s age). The newer empty observation remained the authoritative runtime citation.
- The latest-running control attached no older exited logs and cited the latest `running` timestamp.
- The focused validation reported 13 selected monitor/sanitizer tests passed, including the SQLite write-lock freshness test. The test output was recorded in the session, not in a separate retained test-output file.

## 2. A-06 final integrated monitoring evidence

**Disposition:** A-06 monitoring evidence requirements for the supplied integrated demonstration are satisfied. This is a documentation and evidence review of the completed run, not a rerun. A-04 remains independently PASS/closed at `0354a021`; the A-04 live snapshot and isolated sanitized-log validation described in §1 are not evidence from this integrated run.

### Evidence package and identity

The canonical archive `docs/evidence/integrated-demo/verified-backend-evidence.zip` contains 13 entries: `README.md`, `manifest.json`, and 11 evidence records/logs. Its SHA-256 is `B8D30C553EBDB00210B740E0B5C19280D83DBF44EF90FCF9F2EBFACC6595E3C6`. `manifest.json` names commit `a0c971a28159ff01b41146b2925e06d7318b0f03`, incident `6a8b52ba-9b01-4c9a-9b36-35bc9c961b3a`, provider `stub`, and export time `2026-12-31T16:07:45.007904Z`. The package README says timestamps are UTC and describes live monitoring, approval, Docker recovery, and verification; diagnosis used the deterministic stub. The manifest has SHA-256 and byte size for each of its 12 payloads, excludes itself, and all recomputed sizes/digests match. ZIP integrity check passed. The summary also records matching preflight/export hashes for `integration-01.db` (`fd38def947f43b534a7e8ff2f06d6785d303e7d31b1fb131c9675cdc17707a0a`), with the original database unchanged.

### Healthy baseline, probes, and detection

The monitor transcript contains 134 structured probe records: 67 for `demo-api` and 67 for `demo-dependency`. Its first recorded healthy baseline probes were API `2026-12-31T16:00:21.652939Z` (HTTP 200, 7.74 ms) and dependency `16:00:21.630886Z` (HTTP 200, 7.82 ms). Dependency probes remained healthy (HTTP 200) throughout the recorded sequence.

The API then failed: timeout observations were `16:00:23.700497Z` (1542.60 ms), `16:00:27.300030Z` (1513.19 ms), and `16:00:30.899418Z` (1504.19 ms), followed by continued timeouts. The monitor recorded detection at `16:00:30.899418Z`, after three consecutive failed/slow probes. The summary gives `16:00:23.700497Z` as the failure episode start and `16:00:32.429753Z` as snapshot collection time. After restart, monitor records show one startup connection error at `16:04:03.861743Z`, then healthy API probes at `16:04:05.951453Z`, `16:04:08.028889Z`, `16:04:10.111242Z`, and `16:04:12.178086Z`. Exact per-probe records remain in `monitor.log.ndjson`.

### Dependency, runtime, snapshot, and diagnosis

The incident snapshot contains three evidence items: probe timeout `99c0e5a0-ff3e-4e0e-9371-ced54c958788` at `16:00:30.899418Z`; healthy dependency `cac5b0ab-add1-45e1-bc41-8815937b862c` at `16:00:30.883847Z`; and runtime `container exited` `949ba7c1-b5fe-48cf-a632-27fe664eeb5c` at `16:00:31.740658Z`. The diagnosis cites the probe and runtime IDs, reports `supported`, recommends `restart_demo_api`, and identifies source `stub`. Incident detail and report agree on incident ID, evidence IDs, snapshot, and final state.

`runtime-observations.json` spans `16:00:19.700497Z`–`16:04:12.852544Z`. It records runtime transitions running at `16:00:20.037738Z`, exited at `16:00:23.738695Z`, and running again at `16:04:04.509631Z`. Its sanitized log excerpts include shutdown lifecycle lines before exit and startup/health lines after restart. These are allowlisted excerpts, not raw logs. The incident snapshot itself has no `kind: log` item; runtime-log excerpts are separate runtime-observation evidence. This does not change the A-04 distinction in §1.

### Approval, restart, and verification

Action `d64e1a89-ddb1-431f-8802-770022374fe8` is the approved `restart_demo_api` action targeting `demo-api`. Audit sequence (UTC): detected `16:00:30.899418Z`; investigation requested `16:02:57.560120Z`; proposal/awaiting approval `16:02:57.592576Z`; human approval `16:04:01.255733Z`; worker claimed action `16:04:01.865082Z`; one restart attempt began `16:04:02.227307Z`; verifying `16:04:03.285486Z`; recovered `16:04:06.852544Z`. `restart-attempt.json` explicitly records `attempt_count: 1`.

Verification records four rounds total. Round 1 at `16:04:03.987920Z` had an API connection error while dependency was healthy. Rounds 2, 3, and 4 at `16:04:04.877171Z`, `16:04:05.792828Z`, and `16:04:06.807305Z` had both API and dependency healthy, forming three consecutive healthy rounds. The incident report persists `healthy: true`, `checks: 3`. Recovery durations record approval-to-recovered `5.596811` seconds (reported as 5.597 s), restart-attempt-to-recovered `4.625237` seconds, and executor verification elapsed `3567.8689` ms.

### Screenshot correlation

The older `s1.png`–`s10.png` screenshot references are not present in this repository and are not used as evidence here. Six selected screenshots are present under `docs/evidence/integrated-demo/screenshots/`: `04_Live_Dashboard1.png.png`, `04_Live_Dashboard2.png.png`, `04_Live_Dashboard3.png.png`, `Desktop.png`, `Tablet.png`, and `mobile.png`. They show local `127.0.0.1:5173` dashboard/fixture states; the fixture examples are visibly labeled synthetic. They do not establish the archived live incident, correlate its incident ID, or prove public-preview network behavior. Exact UTC values and backend evidence integrity are established from the archive records and manifest.

### A-06 requirement disposition and evidence references

| Requirement | Status | Evidence / qualification |
|---|---|---|
| Healthy monitoring baseline and individual probe timestamps/classifications | Proven | `monitor.log.ndjson` records baseline and all 134 probe results; summary carries initial failure series. |
| Failure sequence and incident detection | Proven | Three initial API timeouts and detection timestamp agree across monitor transcript, summary, audit, and incident records. |
| Dependency and runtime observations | Proven | Healthy dependency probes; runtime transitions and snapshot evidence IDs/timestamps agree. |
| Sanitized log evidence | Proven with scope | Allowlisted excerpts and timestamps in `runtime-observations.json`; snapshot has no log-kind evidence item. |
| Incident/evidence correlation | Proven | Detail/report IDs and diagnosis citations match the monitor/runtime records in the archive. The current local/fixture screenshots are not evidence for this incident. |
| Approval/restart audit sequence and attempt count | Proven | Audit history, approval record, restart record; exactly one attempt. |
| Recovery and three healthy verification rounds | Proven | Four rounds total: one startup failure then three consecutive healthy; audit/report terminal state recovered. |
| Actual recovery duration | Proven | `recovery-durations.json`: 5.596811 s approval-to-recovered (5.597 s rounded). |
| Baseline/commit reference | Proven as package assertion | Manifest and summary name `a0c971a...`; archive contents do not independently prove repository checkout identity. |
| Evidence integrity | Proven for supplied archive | ZIP test passed; all 12 manifest payload size/hash entries match. Manifest is intentionally not self-hashed. |

Evidence files are `manifest.json`, `monitor.log.ndjson`, `runtime-observations.json`, `incident-detail.json`, `incident-report.json`, `approval-record.json`, `restart-attempt.json`, `recovery-durations.json`, `verification-rounds.json`, `audit-history.json`, `executor.log.ndjson`, `summary.json`, plus archive `README.md`, all in `docs/evidence/integrated-demo/verified-backend-evidence.zip`. The six separate local/fixture screenshots are under `docs/evidence/integrated-demo/screenshots/`; they are not part of the ZIP or proof of the archived live recovery.
## 3. Monitoring limitations verified from documentation and implementation

- **Fixed scope:** monitor URLs are hard-coded for `demo-api` (`127.0.0.1:8001/health`) and `demo-dependency` (`127.0.0.1:8002/health`). There is no arbitrary target configuration.
- **Timing/classification:** the monitor loop is two seconds, HTTP timeout is 1.5 seconds, and responses above 750ms are classified as slow. Three consecutive failed or slow probes trigger incident creation. Terminal monitor output is needed to retain the whole per-probe sequence; the service API is current status, not a probe-history endpoint.
- **Runtime authority:** executor observations cover the named demo API. If container identity/state cannot be established, runtime is unknown. HTTP failure does not itself prove container exit. A newer running/unknown observation blocks borrowing an older exit for recovery evidence.
- **Logs/freshness/bounds:** only recognized lifecycle/process/health lines from a bounded Docker log tail are retained. Runtime/evidence freshness is six seconds. Evidence is capped at 20 items, 500 characters per item, and 12 KB. Raw/free-form lines and request addresses are not evidence.
- **Demo app coverage:** the included API and dependency have health endpoints; there is no implemented slow-response or fault-control endpoint. The documented primary fault is the operator stopping the disposable demo API.
- **Storage/runtime boundary:** this is single-host SQLite with a private executor that has Docker access on the host. The allowlisted action is a guardrail, not a production isolation boundary. No production authentication or multi-tenant security is claimed.
- **Diagnosis provider:** implementation settings accept stub or local Ollama; stub is the default. Stub validates orchestration, not model quality. Adaption training/validation is unavailable, and historical Ollama inference latency/model identity were not independently retained.

## 4. A-06 status and ownership

The supplied integrated demonstration evidence has been reviewed and documented in §2. A-06 monitoring evidence requirements are satisfied for this run; owner demo review and limitation sign-off remain open. README and PLANNING summarize the current release status and link to this evidence record.
