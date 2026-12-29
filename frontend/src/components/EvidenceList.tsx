
import type { EvidenceItem } from "../types";

interface EvidenceListProps {
  evidence: EvidenceItem[];
}

function formatTimestamp(timestamp: string): string {
  const date = new Date(timestamp);

  return Number.isNaN(date.getTime())
    ? timestamp
    : date.toLocaleString();
}

export function EvidenceList({ evidence }: EvidenceListProps) {
  if (evidence.length === 0) {
    return (
      <p className="muted-copy">
        No evidence is attached to this incident.
      </p>
    );
  }

  return (
    <ol className="evidence-list">
      {evidence.map((item) => (
        <li className="evidence-item" key={item.id}>
          <div className="evidence-item__heading">
            <span className="evidence-kind">{item.kind}</span>

            <time dateTime={item.observed_at}>
              {formatTimestamp(item.observed_at)}
            </time>
          </div>

          <p>{item.message}</p>

          <code>{item.id}</code>
        </li>
      ))}
    </ol>
  );
}
