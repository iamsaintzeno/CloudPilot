import type { Incident } from "../types";

interface IncidentListProps {
  incidents: Incident[];
  selectedIncidentId: string | null;
  loading: boolean;
  error: string | null;
  onSelect: (incidentId: string) => void;
}

function formatTimestamp(timestamp: string): string {
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime()) ? timestamp : date.toLocaleString();
}

export function IncidentList({
  incidents,
  selectedIncidentId,
  loading,
  error,
  onSelect,
}: IncidentListProps) {
  if (loading && incidents.length === 0) {
    return <div className="empty-panel" role="status">Loading incidents…</div>;
  }

  if (incidents.length === 0) {
    return (
      <div className="empty-panel">
        {error ? "Incidents could not be loaded." : "No incidents have been recorded."}
      </div>
    );
  }

  return (
    <ul className="incident-list" aria-label="Incidents, newest first">
      {incidents.map((incident) => {
        const selected = incident.id === selectedIncidentId;
        return (
          <li key={incident.id}>
            <button
              type="button"
              className={`incident-list__item${selected ? " incident-list__item--selected" : ""}`}
              aria-pressed={selected}
              onClick={() => onSelect(incident.id)}
            >
              <span className="incident-list__topline">
                <span className={`state-indicator state-indicator--${incident.state}`}>
                  {incident.state.replaceAll("_", " ")}
                </span>
                <span className="incident-list__service">{incident.service_id}</span>
              </span>
              <span className="incident-list__id">{incident.id}</span>
              <time className="incident-list__time" dateTime={incident.created_at}>
                {formatTimestamp(incident.created_at)}
              </time>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
