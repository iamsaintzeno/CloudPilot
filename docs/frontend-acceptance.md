# CloudPilot frontend acceptance

**Frontend owner:** Cap S\
**Scope:** Cap S frontend acceptance for public-preview implementation `679b35d`, merged into `main` in PR #13 (`55e4d35`)\
**Verification date:** 2027-01-01

This document records source/build checks for the public-preview implementation and separately attributed team-reported deployed smoke results. It does not claim a full browser-to-backend scenario.

## Architecture and technology

- The frontend is a Vite single-page application using React and TypeScript. `frontend/package.json` declares React 19, TypeScript, Vite, and Oxlint. The React Vite plugin is configured in `frontend/vite.config.ts`.
- `frontend/src/App.tsx` owns dashboard state, refresh scheduling, selected incident state, report loading, and action handlers.
- `frontend/src/api.ts` is the typed HTTP client. `frontend/src/types.ts` defines the service, incident, evidence, proposal, verification, and report shapes.
- Reusable display components are `StatusCard`, `IncidentList`, `EvidenceList`, and `ReportSection` under `frontend/src/components/`.
- `frontend/src/fixtures.ts` contains typed synthetic service, incident, and report data used by fixture mode.

## Dashboard and service health

The dashboard renders service cards with health (`Healthy`, `Unhealthy`, or `Unknown`), HTTP status, latency, last probe time, consecutive failures, and an error kind when present. Null readings are displayed as unknown or as “No probe recorded.” The dashboard also has a manual refresh control and displays the most recent successful dashboard refresh time in live mode.

## Incident list and details

The incident list displays incident state, service, ID, and creation time. Selecting an incident shows its diagnosis, evidence, proposal, verification result, and state where those values are present. The detail panel handles missing diagnosis and empty evidence. When a live incident is selected, the frontend requests its detail and replaces the corresponding item in the incident list state with the response.

The report view displays the report incident’s state and verification, plus audit events. In fixture mode, a report is supplied only for the recovered fixture; other fixture incidents show a “No report fixture is available” message.

## Investigation and decisions

In live mode, the UI exposes investigation for a `detected` incident and approval or rejection for an `awaiting_approval` incident with a proposal. Approval is disabled after the proposal expiry time. The handlers call the corresponding API operations, update the incident from the response, and refresh the dashboard. A `409` action error triggers an additional dashboard refresh.

Fixture mode disables investigation, approval, and rejection. Those actions do not simulate backend state transitions; the safe fixture interactions include selecting examples, switching the displayed service fixture, and opening the available recovered report.

## API integration and polling

`frontend/src/api.ts` calls these API routes through one `request` helper:

| Operation | Route |
| --- | --- |
| Services | `GET /api/v1/services` |
| Incident list | `GET /api/v1/incidents` |
| Incident detail | `GET /api/v1/incidents/{id}` |
| Investigate | `POST /api/v1/incidents/{id}/investigate` |
| Approve | `POST /api/v1/incidents/{id}/approve` |
| Reject | `POST /api/v1/incidents/{id}/reject` |
| Incident report | `GET /api/v1/incidents/{id}/report` |

The API base URL is `VITE_API_BASE_URL` when set, otherwise `http://127.0.0.1:8000`. In live mode, the dashboard requests services and incidents together and schedules another refresh about every three seconds. Selecting an incident fetches its detail; opening a report fetches that report. The report can be refreshed separately. Fixture mode bypasses these reads.

## Fixture mode and simulated data

In development with the public-preview flag off, the fixture toggle switches between live API mode and local fixtures. Fixture data is explicitly labeled `Fixture data — synthetic examples`; fixtures include healthy and unobserved service health, detected, awaiting-approval, needs-review, and recovered incidents, plus one recovered report. The “Show unobserved service fixture” control switches the service display while fixtures are active.

## Public preview safety

The following source-level guard details describe the Cap S implementation at `679b35d`, included in `main` through PR #13 (`55e4d35`). The merged `frontend/src/App.tsx` and `frontend/src/api.ts` both use `VITE_PUBLIC_PREVIEW`. The source and build checks are separate from the team-reported deployed smoke observations below, and the deployed bundle's source parity was not independently verified.

Setting the build-time variable `VITE_PUBLIC_PREVIEW=true` enables public preview behavior in that implementation's `frontend/src/App.tsx` and `frontend/src/api.ts`:

- The app initializes in fixture mode and displays the persistent banner label `Interactive Preview — Simulated Data`.
- The fixture-mode toggle is hidden, so the UI cannot switch to live mode.
- Dashboard refresh and mutation handlers have preview/fixture guards; mutation controls are disabled in fixture mode.
- The shared API request helper rejects requests before calling `fetch`, so service, incident, detail, report, investigation, approval, and rejection requests do not reach the configured backend through this client.

This is a frontend behavior guard confirmed from source and build checks. It is not a claim of backend authorization or a runtime network penetration test.

## Errors and UI states

The UI includes loading and empty states for service and incident data, selected-incident refresh status, report loading, and inline error messages for service refresh, incident refresh, detail fetch, report fetch, and actions. The API client handles network failures, unexpected HTTP status codes, readable API error details, and unreadable JSON responses. Failed refreshes retain and label the last successful service or incident data when available. The incident list can display the empty state when no incidents are returned.

## Verification results

Commands were run from `frontend/` on 2027-01-01:

- `npm.cmd run lint` — exited successfully. Oxlint reported five warnings in `src/App.tsx`: one render purity warning for `Date.now`, three set-state-in-effect warnings, and one exhaustive-deps warning. No lint errors were reported.
- `npm.cmd run build` — exited successfully. The script runs `tsc -b` followed by `vite build`.
- `$env:VITE_PUBLIC_PREVIEW = 'true'; npm.cmd run build` — exited successfully, confirming a production build with the public-preview flag enabled.
- `git diff --check` passed during the preceding frontend implementation work. No frontend test script or frontend test files were found in the repository inspection; no automated frontend test result is claimed here.

These checks establish lint/build results only. They do not establish a browser smoke test or a live frontend/backend integration result.

## Public-preview smoke check (team-reported)

**Deployment authorization:** Cap RS approved the frontend-only simulated-data preview for deployment on January 1, 2027, at production revision `55e4d35`: [https://cloudpilot-psi.vercel.app/](https://cloudpilot-psi.vercel.app/). The approved scope excludes public backend and Docker executor exposure. Authorization was communicated during team coordination and was not separately recorded in the repository before this confirmation; Cap RS's written confirmation is now available as supporting approval evidence. This records authorization separately from verification.

**Post-deployment verification:** Cap S passed verification of the deployed preview. The reported visible UI included the Public Preview label, simulated-data banner, disclaimer, service fixtures, and incident fixtures.

No Fetch/XHR requests were observed during initial page load or after clicking **Refresh now**. Recovery actions were not triggered. This is a team-reported public-preview smoke observation; no browser trace or public-preview screenshot is retained in this repository. It does not establish that every network request type is absent, test recovery mutations, or establish backend authorization.

## Known limitations and deployment status

- No frontend automated test script/files or retained browser trace were found in the repository. A team-reported public-preview smoke check is recorded above; it did not trigger recovery actions.
- Fixture interactions are intentionally limited; investigation, approval, and rejection are unavailable in fixture mode, and only the recovered fixture has a report.
- Live mode depends on a reachable API and the configured API base URL. No live integration run is recorded in this acceptance note.
- The public preview deployment and revision are team-reported above. The local lint/build checks do not independently verify that deployment or establish its source-to-checkout relationship.

## Evidence sources

- Architecture, commands, and dependencies: `frontend/package.json`, `frontend/vite.config.ts`.
- Dashboard state, rendering, effects, and handlers: `frontend/src/App.tsx`.
- Request methods, paths, error handling, base URL, and preview request guard: `frontend/src/api.ts`.
- UI models and fixture content: `frontend/src/types.ts`, `frontend/src/fixtures.ts`, and `frontend/src/components/`.
- Verification results: local outputs from the lint and production build commands listed above.
- Test/deployment limitation: inspected frontend file list and package scripts; no frontend test script/files, browser trace, or retained public-preview screenshot was present in the inspected repository evidence. Public-preview smoke results above are team-reported.
