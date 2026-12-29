import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiClientError,
  approveIncident,
  getIncident,
  getIncidentReport,
  getIncidents,
  getServices,
  investigateIncident,
  rejectIncident,
} from "./api";
import {
  FIXTURE_MODE_LABEL,
  healthyServicesFixture,
  incidentListFixture,
  recoveredIncidentReportFixture,
  unobservedServiceFixture,
} from "./fixtures";
import { IncidentList } from "./components/IncidentList";
import type {
  Incident,
  IncidentReportResponse,
  ServiceStatus,
} from "./types";
import "./App.css";

const REFRESH_INTERVAL_MS = 3_000;

type PendingMutation = "investigate" | "approve" | "reject" | null;

function getErrorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  return "An unexpected error occurred.";
}

function formatTimestamp(timestamp: string | null): string {
  if (timestamp === null) return "No probe recorded";
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime()) ? timestamp : date.toLocaleString();
}

function getHealthLabel(healthy: boolean | null): string {
  if (healthy === true) return "Healthy";
  if (healthy === false) return "Unhealthy";
  return "Unknown";
}

function formatDuration(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  const remainingSeconds = seconds % 60;
  return minutes > 0
    ? `${minutes}m ${remainingSeconds}s`
    : `${remainingSeconds}s`;
}

function StatusCard({ service }: { service: ServiceStatus }) {
  const healthLabel = getHealthLabel(service.healthy);
  const healthClass = service.healthy === null
    ? "unknown"
    : service.healthy
      ? "healthy"
      : "unhealthy";

  return (
    <article className="service-card" aria-labelledby={`service-${service.id}`}>
      <div className="service-card__topline">
        <h3 id={`service-${service.id}`}>{service.id}</h3>
        <span className={`health-pill health-pill--${healthClass}`}>
          <span className="health-pill__dot" aria-hidden="true" />
          {healthLabel}
        </span>
      </div>
      <dl className="service-card__facts">
        <div>
          <dt>Latency</dt>
          <dd>{service.latency_ms === null ? "Unknown" : `${service.latency_ms} ms`}</dd>
        </div>
        <div>
          <dt>Last probe</dt>
          <dd>{formatTimestamp(service.observed_at)}</dd>
        </div>
        <div>
          <dt>Consecutive failures</dt>
          <dd>{service.consecutive_failures}</dd>
        </div>
        <div>
          <dt>HTTP status</dt>
          <dd>{service.status_code === null ? "Unknown" : service.status_code}</dd>
        </div>
      </dl>
      {service.error_kind !== null && (
        <p className="service-card__error">Latest probe: {service.error_kind.replaceAll("_", " ")}</p>
      )}
    </article>
  );
}

function EvidenceSection({ incident }: { incident: Incident }) {
  if (incident.evidence.length === 0) {
    return <p className="muted-copy">No evidence is attached to this incident.</p>;
  }

  return (
    <ol className="evidence-list">
      {incident.evidence.map((item) => (
        <li className="evidence-item" key={item.id}>
          <div className="evidence-item__heading">
            <span className="evidence-kind">{item.kind}</span>
            <time dateTime={item.observed_at}>{formatTimestamp(item.observed_at)}</time>
          </div>
          <p>{item.message}</p>
          <code>{item.id}</code>
        </li>
      ))}
    </ol>
  );
}

function ReportSection({ report }: { report: IncidentReportResponse }) {
  return (
    <section className="report-panel" aria-labelledby="report-heading">
      <div className="section-heading section-heading--compact">
        <div>
          <p className="eyebrow">Incident history</p>
          <h3 id="report-heading">Report and audit</h3>
        </div>
        <span className={`state-badge state-badge--${report.incident.state}`}>
          {report.incident.state.replaceAll("_", " ")}
        </span>
      </div>
      {report.incident.verification !== null && (
        <div className="verification-card">
          <p className="eyebrow">Verification returned by API</p>
          <p className="verification-card__result">
            {report.incident.verification.healthy ? "Healthy" : "Unhealthy"}
            <span>{report.incident.verification.checks} checks</span>
          </p>
          <p>{report.incident.verification.detail}</p>
          <time dateTime={report.incident.verification.checked_at}>
            {formatTimestamp(report.incident.verification.checked_at)}
          </time>
        </div>
      )}
      <h4 className="audit-heading">Audit events</h4>
      {report.audit.length === 0 ? (
        <p className="muted-copy">No audit events were returned.</p>
      ) : (
        <ol className="audit-list">
          {report.audit.map((event) => (
            <li key={event.id}>
              <div className="audit-list__meta">
                <span>{event.event_type.replaceAll("_", " ")}</span>
                <time dateTime={event.occurred_at}>{formatTimestamp(event.occurred_at)}</time>
              </div>
              <p>{event.detail}</p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function App() {
  const [services, setServices] = useState<ServiceStatus[] | null>(null);
  const [incidents, setIncidents] = useState<Incident[] | null>(null);
  const [selectedIncidentId, setSelectedIncidentId] = useState<string | null>(null);
  const [servicesLoading, setServicesLoading] = useState(true);
  const [incidentsLoading, setIncidentsLoading] = useState(true);
  const [selectedLoading, setSelectedLoading] = useState(false);
  const [servicesError, setServicesError] = useState<string | null>(null);
  const [incidentsError, setIncidentsError] = useState<string | null>(null);
  const [selectedError, setSelectedError] = useState<string | null>(null);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [lastRefreshAt, setLastRefreshAt] = useState<number | null>(null);
  const [pendingMutation, setPendingMutation] = useState<PendingMutation>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [fixtureMode, setFixtureMode] = useState(false);
  const [showUnobservedFixture, setShowUnobservedFixture] = useState(false);
  const [now, setNow] = useState(Date.now());
  const [reportOpen, setReportOpen] = useState(false);
  const [report, setReport] = useState<IncidentReportResponse | null>(null);
  const [reportLoading, setReportLoading] = useState(false);
  const [reportError, setReportError] = useState<string | null>(null);
  const [reportRefreshToken, setReportRefreshToken] = useState(0);

  const refreshInFlight = useRef(false);
  const refreshRequested = useRef(false);
  const refreshTask = useRef<Promise<void> | null>(null);
  const mounted = useRef(false);

  const refreshDashboard = useCallback(async () => {
    if (fixtureMode) return;
    if (refreshInFlight.current) {
      refreshRequested.current = true;
      await refreshTask.current;
      return;
    }

    refreshInFlight.current = true;
    refreshRequested.current = false;
    setIsRefreshing(true);

    const refreshOnce = async () => {
      const [servicesResult, incidentsResult] = await Promise.allSettled([
        getServices(),
        getIncidents(),
      ]);

      if (mounted.current) {
        if (servicesResult.status === "fulfilled") {
          setServices(servicesResult.value.items);
          setServicesError(null);
        } else {
          setServicesError(getErrorMessage(servicesResult.reason));
        }

        if (incidentsResult.status === "fulfilled") {
          setIncidents(incidentsResult.value.items);
          setIncidentsError(null);
        } else {
          setIncidentsError(getErrorMessage(incidentsResult.reason));
        }

        setServicesLoading(false);
        setIncidentsLoading(false);
        setLastRefreshAt(Date.now());
      }
    };

    refreshTask.current = (async () => {
      try {
        do {
          refreshRequested.current = false;
          await refreshOnce();
        } while (refreshRequested.current && mounted.current && !fixtureMode);
      } finally {
        refreshInFlight.current = false;
        refreshTask.current = null;
        if (mounted.current) setIsRefreshing(false);
        if (!mounted.current || fixtureMode) refreshRequested.current = false;
      }
    })();

    await refreshTask.current;
  }, [fixtureMode]);

  useEffect(() => {
    mounted.current = true;
    let active = true;
    let timeoutId: number | undefined;

    const refreshAndSchedule = async () => {
      await refreshDashboard();
      if (active && mounted.current && !fixtureMode) {
        timeoutId = window.setTimeout(() => void refreshAndSchedule(), REFRESH_INTERVAL_MS);
      }
    };

    void refreshAndSchedule();

    return () => {
      active = false;
      mounted.current = false;
      refreshRequested.current = false;
      if (timeoutId !== undefined) window.clearTimeout(timeoutId);
    };
  }, [fixtureMode, refreshDashboard]);

  const fixtureIncidents = useMemo(
    () => [
      ...incidentListFixture.items,
      recoveredIncidentReportFixture.incident,
    ],
    [],
  );

  const displayedServices = fixtureMode
    ? (showUnobservedFixture ? unobservedServiceFixture.items : healthyServicesFixture.items)
    : services;
  const displayedIncidents = fixtureMode ? fixtureIncidents : incidents;
  const selectedIncident = displayedIncidents?.find(
    (incident) => incident.id === selectedIncidentId,
  ) ?? null;

  useEffect(() => {
    if (displayedIncidents === null) return;
    if (!displayedIncidents.some((incident) => incident.id === selectedIncidentId)) {
      setSelectedIncidentId(displayedIncidents[0]?.id ?? null);
    }
  }, [displayedIncidents, selectedIncidentId]);

  useEffect(() => {
    if (fixtureMode || selectedIncidentId === null) {
      setSelectedLoading(false);
      setSelectedError(null);
      return;
    }

    let current = true;
    setSelectedLoading(true);
    setSelectedError(null);

    void getIncident(selectedIncidentId)
      .then((incident) => {
        if (!current) return;
        setIncidents((currentIncidents) => currentIncidents?.map((item) =>
          item.id === incident.id ? incident : item,
        ) ?? [incident]);
      })
      .catch((error: unknown) => {
        if (current) setSelectedError(getErrorMessage(error));
      })
      .finally(() => {
        if (current) setSelectedLoading(false);
      });

    return () => {
      current = false;
    };
  }, [fixtureMode, selectedIncidentId]);

  useEffect(() => {
    if (selectedIncident?.proposal === null || selectedIncident?.proposal === undefined) {
      return;
    }
    const clockId = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(clockId);
  }, [selectedIncident?.proposal?.expires_at]);

  useEffect(() => {
    if (!reportOpen || selectedIncidentId === null) return;

    if (fixtureMode) {
      if (selectedIncidentId === recoveredIncidentReportFixture.incident.id) {
        setReport(recoveredIncidentReportFixture);
        setReportError(null);
      } else {
        setReport(null);
        setReportError("No report fixture is available for this incident.");
      }
      setReportLoading(false);
      return;
    }

    let current = true;
    setReportLoading(true);
    setReport(null);
    setReportError(null);

    void getIncidentReport(selectedIncidentId)
      .then((result) => {
        if (current) setReport(result);
      })
      .catch((error: unknown) => {
        if (current) setReportError(getErrorMessage(error));
      })
      .finally(() => {
        if (current) setReportLoading(false);
      });

    return () => {
      current = false;
    };
  }, [fixtureMode, reportOpen, reportRefreshToken, selectedIncidentId]);

  const handleSelectIncident = (incidentId: string) => {
    setSelectedIncidentId(incidentId);
    setActionError(null);
    setReport(null);
    setReportError(null);
  };

  const updateIncident = (updatedIncident: Incident) => {
    setIncidents((currentIncidents) => {
      if (currentIncidents === null) return [updatedIncident];
      const found = currentIncidents.some((incident) => incident.id === updatedIncident.id);
      return found
        ? currentIncidents.map((incident) =>
            incident.id === updatedIncident.id ? updatedIncident : incident,
          )
        : [updatedIncident, ...currentIncidents];
    });
  };

  const runMutation = async (
    mutation: Exclude<PendingMutation, null>,
    operation: () => Promise<Incident>,
  ) => {
    if (pendingMutation !== null || fixtureMode) return;
    setPendingMutation(mutation);
    setActionError(null);

    try {
      updateIncident(await operation());
      await refreshDashboard();
    } catch (error) {
      setActionError(getErrorMessage(error));
      if (error instanceof ApiClientError && error.status === 409) {
        await refreshDashboard();
      }
    } finally {
      setPendingMutation(null);
    }
  };

  const handleInvestigate = () => {
    if (selectedIncident?.state !== "detected") return;
    void runMutation("investigate", () => investigateIncident(selectedIncident.id));
  };

  const handleApprove = () => {
    if (selectedIncident?.state !== "awaiting_approval" || selectedIncident.proposal === null) return;
    void runMutation("approve", () => approveIncident(selectedIncident.id, {
      proposal_id: selectedIncident.proposal!.id,
    }));
  };

  const handleReject = () => {
    if (selectedIncident?.state !== "awaiting_approval" || selectedIncident.proposal === null) return;
    void runMutation("reject", () => rejectIncident(selectedIncident.id, {
      proposal_id: selectedIncident.proposal!.id,
    }));
  };

  const handleOpenReport = () => {
    setReportOpen((isOpen) => !isOpen);
    if (!reportOpen) setReportRefreshToken((token) => token + 1);
  };

  const retryLabel = isRefreshing ? "Refreshing…" : "Refresh now";
  const proposalExpiry = selectedIncident?.proposal === null || selectedIncident?.proposal === undefined
    ? null
    : Date.parse(selectedIncident.proposal.expires_at);
  const proposalExpired = proposalExpiry !== null
    && Number.isFinite(proposalExpiry)
    && proposalExpiry <= now;
  const proposalSecondsRemaining = proposalExpiry !== null && Number.isFinite(proposalExpiry)
    ? Math.max(0, Math.ceil((proposalExpiry - now) / 1_000))
    : null;

  return (
    <div className="dashboard-shell">
      <header className="topbar">
        <a className="brand" href="#top" aria-label="CloudPilot dashboard home">
          <span className="brand-mark" aria-hidden="true">C</span>
          <span>CloudPilot</span>
        </a>
        <nav className="topnav" aria-label="Dashboard sections">
          <a href="#overview">Overview</a>
          <a href="#incidents">Incidents</a>
        </nav>
        <div className="topbar__right">
          <span className="environment-tag"><span aria-hidden="true" />Local demo</span>
          {import.meta.env.DEV && (
            <label className="fixture-toggle">
              <input
                type="checkbox"
                checked={fixtureMode}
                onChange={(event) => {
                  setFixtureMode(event.currentTarget.checked);
                  setReport(null);
                  setReportError(null);
                }}
              />
              <span>Fixture preview</span>
            </label>
          )}
        </div>
      </header>

      <main id="top" className="dashboard-main">
        {fixtureMode && (
          <div className="fixture-banner" role="status">
            <span className="fixture-banner__icon" aria-hidden="true">i</span>
            <div>
              <strong>{FIXTURE_MODE_LABEL}</strong>
              <p>These examples are not live service observations or recovery results.</p>
            </div>
            <button
              type="button"
              className="quiet-button"
              onClick={() => setShowUnobservedFixture((show) => !show)}
            >
              {showUnobservedFixture ? "Show healthy service fixture" : "Show unobserved service fixture"}
            </button>
          </div>
        )}

        <section className="page-heading" aria-labelledby="page-title">
          <div>
            <p className="eyebrow">Incident response workspace</p>
            <h1 id="page-title">System overview</h1>
            <p className="page-heading__copy">
              Review service health, investigate evidence, and approve only the recovery shown by the API.
            </p>
          </div>
          <div className="refresh-control">
            <p className="refresh-control__time">
              {fixtureMode
                ? "Fixture preview"
                : lastRefreshAt === null
                  ? "Waiting for first refresh"
                  : `Dashboard refreshed ${new Date(lastRefreshAt).toLocaleTimeString()}`}
            </p>
            <button
              type="button"
              className="secondary-button"
              onClick={() => void refreshDashboard()}
              disabled={fixtureMode || isRefreshing}
            >
              {retryLabel}
            </button>
          </div>
        </section>

        <section id="overview" className="dashboard-section" aria-labelledby="services-heading">
          <div className="section-heading">
            <div>
              <p className="eyebrow">Live probes</p>
              <h2 id="services-heading">Service health</h2>
            </div>
            <span className="section-meta">
              {fixtureMode ? "Fixture data" : "Refreshes about every 3 seconds"}
            </span>
          </div>
          {!fixtureMode && servicesError && (
            <p className="inline-alert" role="alert">
              {services === null ? "Could not load service health. " : "Service refresh failed; showing the last successful readings. "}
              {servicesError}
            </p>
          )}
          {displayedServices === null ? (
            <div className="empty-panel" role={servicesLoading ? "status" : undefined}>
              {servicesLoading ? "Loading service health…" : "Service health is unavailable."}
            </div>
          ) : displayedServices.length === 0 ? (
            <div className="empty-panel">No services were returned by the API.</div>
          ) : (
            <div className="service-grid">
              {displayedServices.map((service) => <StatusCard key={service.id} service={service} />)}
            </div>
          )}
        </section>

        <div className="workspace-grid">
          <section id="incidents" className="incident-column" aria-labelledby="incidents-heading">
            <div className="section-heading">
              <div>
                <p className="eyebrow">Recent activity</p>
                <h2 id="incidents-heading">Incidents</h2>
              </div>
              <span className="count-badge">{displayedIncidents?.length ?? "—"}</span>
            </div>
            {!fixtureMode && incidentsError && (
              <p className="inline-alert" role="alert">
                {incidents === null ? "Could not load incidents. " : "Incident refresh failed; showing the last successful list. "}
                {incidentsError}
              </p>
            )}
            <IncidentList
              incidents={displayedIncidents ?? []}
              selectedIncidentId={selectedIncidentId}
              loading={!fixtureMode && incidentsLoading && incidents === null}
              error={!fixtureMode && incidents === null ? incidentsError : null}
              onSelect={handleSelectIncident}
            />
          </section>

          <section className="detail-column" aria-labelledby="detail-heading">
            <div className="section-heading detail-heading">
              <div>
                <p className="eyebrow">Selected incident</p>
                <h2 id="detail-heading">Incident details</h2>
              </div>
              {selectedIncident && (
                <span className={`state-badge state-badge--${selectedIncident.state}`}>
                  {selectedIncident.state.replaceAll("_", " ")}
                </span>
              )}
            </div>

            {selectedLoading && <p className="subtle-status" role="status">Refreshing selected incident…</p>}
            {selectedError && <p className="inline-alert" role="alert">Incident detail refresh failed: {selectedError}</p>}
            {!selectedIncident ? (
              <div className="empty-panel empty-panel--detail">
                {incidentsLoading && !fixtureMode
                  ? "Loading incidents…"
                  : "Select an incident to review its details."}
              </div>
            ) : (
              <div className="incident-detail" aria-live="polite">
                <div className="incident-identity">
                  <div>
                    <h3>{selectedIncident.service_id}</h3>
                    <p className="mono-text">{selectedIncident.id}</p>
                  </div>
                  <time dateTime={selectedIncident.created_at}>
                    Created {formatTimestamp(selectedIncident.created_at)}
                  </time>
                </div>

                {actionError && <p className="inline-alert" role="alert">{actionError}</p>}

                <section className="detail-block" aria-labelledby="diagnosis-heading">
                  <div className="section-heading section-heading--compact">
                    <div>
                      <p className="eyebrow">Investigation</p>
                      <h3 id="diagnosis-heading">Diagnosis</h3>
                    </div>
                    {selectedIncident.diagnosis && (
                      <span className="source-badge">Source: {selectedIncident.diagnosis.source}</span>
                    )}
                  </div>
                  {selectedIncident.diagnosis === null ? (
                    <p className="muted-copy">No diagnosis has been returned for this incident.</p>
                  ) : (
                    <div className="diagnosis-card">
                      <div className="diagnosis-card__meta">
                        <span className="certainty-badge">{selectedIncident.diagnosis.certainty}</span>
                        <span>Recommendation: {selectedIncident.diagnosis.recommended_action}</span>
                      </div>
                      <h4>{selectedIncident.diagnosis.suspected_cause}</h4>
                      <p>{selectedIncident.diagnosis.summary}</p>
                      <p className="evidence-reference">
                        Supporting evidence IDs: {selectedIncident.diagnosis.evidence_ids.length === 0
                          ? "None returned"
                          : selectedIncident.diagnosis.evidence_ids.join(", ")}
                      </p>
                    </div>
                  )}
                </section>

                <section className="detail-block" aria-labelledby="evidence-heading">
                  <div className="section-heading section-heading--compact">
                    <div>
                      <p className="eyebrow">Investigation snapshot</p>
                      <h3 id="evidence-heading">Evidence</h3>
                    </div>
                    <span className="section-meta">{selectedIncident.evidence.length} items</span>
                  </div>
                  <EvidenceSection incident={selectedIncident} />
                </section>

                {selectedIncident.proposal && (
                  <section className="proposal-card" aria-labelledby="proposal-heading">
                    <div className="section-heading section-heading--compact">
                      <div>
                        <p className="eyebrow">Human decision required</p>
                        <h3 id="proposal-heading">Recovery proposal</h3>
                      </div>
                      {proposalSecondsRemaining !== null && (
                        <span className={`expiry-badge${proposalExpired ? " expiry-badge--expired" : ""}`}>
                          {proposalExpired ? "Expired" : `Expires in ${formatDuration(proposalSecondsRemaining)}`}
                        </span>
                      )}
                    </div>
                    <dl className="proposal-facts">
                      <div><dt>Action</dt><dd>{selectedIncident.proposal.action}</dd></div>
                      <div><dt>Target</dt><dd>{selectedIncident.proposal.target}</dd></div>
                      <div><dt>Proposal ID</dt><dd className="mono-text">{selectedIncident.proposal.id}</dd></div>
                    </dl>
                    {selectedIncident.state === "awaiting_approval" && (
                      <div className="proposal-actions">
                        <button
                          type="button"
                          className="primary-button"
                          onClick={handleApprove}
                          disabled={pendingMutation !== null || proposalExpired || fixtureMode}
                        >
                          {pendingMutation === "approve" ? "Submitting approval…" : "Approve recovery"}
                        </button>
                        <button
                          type="button"
                          className="secondary-button secondary-button--danger"
                          onClick={handleReject}
                          disabled={pendingMutation !== null || fixtureMode}
                        >
                          {pendingMutation === "reject" ? "Submitting rejection…" : "Reject proposal"}
                        </button>
                      </div>
                    )}
                  </section>
                )}

                {selectedIncident.state === "detected" && (
                  <div className="investigate-row">
                    <div>
                      <strong>Ready to investigate</strong>
                      <p>The API will analyze this incident’s saved evidence.</p>
                    </div>
                    <button
                      type="button"
                      className="primary-button"
                      onClick={handleInvestigate}
                      disabled={pendingMutation !== null || fixtureMode}
                    >
                      {pendingMutation === "investigate" ? "Starting investigation…" : "Investigate incident"}
                    </button>
                  </div>
                )}

                {selectedIncident.verification !== null && (
                  <section className="verification-card" aria-labelledby="verification-heading">
                    <p className="eyebrow">Verification returned by API</p>
                    <h3 id="verification-heading">
                      {selectedIncident.verification.healthy ? "Healthy" : "Unhealthy"}
                      <span>{selectedIncident.verification.checks} checks</span>
                    </h3>
                    <p>{selectedIncident.verification.detail}</p>
                    <time dateTime={selectedIncident.verification.checked_at}>
                      {formatTimestamp(selectedIncident.verification.checked_at)}
                    </time>
                  </section>
                )}

                {selectedIncident.state === "investigating"
                  || selectedIncident.state === "approved"
                  || selectedIncident.state === "recovering"
                  || selectedIncident.state === "verifying" ? (
                  <p className="progress-note" role="status">
                    This incident is {selectedIncident.state.replaceAll("_", " ")}. The dashboard refreshes automatically.
                  </p>
                ) : null}

                <div className="report-controls">
                  <button type="button" className="text-button" onClick={handleOpenReport}>
                    {reportOpen ? "Hide incident report" : "View incident report"}
                  </button>
                  {reportOpen && !fixtureMode && (
                    <button
                      type="button"
                      className="text-button"
                      onClick={() => setReportRefreshToken((token) => token + 1)}
                      disabled={reportLoading}
                    >
                      {reportLoading ? "Refreshing report…" : "Refresh report"}
                    </button>
                  )}
                </div>
                {reportOpen && (
                  <div className="report-region" aria-live="polite">
                    {reportLoading && <p className="subtle-status" role="status">Loading incident report…</p>}
                    {reportError && <p className="inline-alert" role="alert">{reportError}</p>}
                    {report && <ReportSection report={report} />}
                  </div>
                )}
              </div>
            )}
          </section>
        </div>
      </main>

      <footer className="dashboard-footer">
        <span>CloudPilot local demo</span>
        <span>Recovery requires explicit approval and API verification.</span>
      </footer>
    </div>
  );
}

export default App;
