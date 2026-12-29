
import type { IncidentReportResponse } from "../types";

interface ReportSectionProps {
  report: IncidentReportResponse;
}

function formatTimestamp(timestamp: string | null): string {
  if (timestamp === null) {
    return "No probe recorded";
  }

  const date = new Date(timestamp);

  return Number.isNaN(date.getTime())
    ? timestamp
    : date.toLocaleString();
}

export function ReportSection({ report }: ReportSectionProps) {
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

                <time dateTime={event.occurred_at}>
                  {formatTimestamp(event.occurred_at)}
                </time>
              </div>

              <p>{event.detail}</p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
