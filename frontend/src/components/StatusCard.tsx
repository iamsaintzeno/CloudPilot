
import type { ServiceStatus } from "../types";

interface StatusCardProps {
  service: ServiceStatus;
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

function getHealthLabel(healthy: boolean | null): string {
  if (healthy === true) return "Healthy";
  if (healthy === false) return "Unhealthy";
  return "Unknown";
}

export function StatusCard({ service }: StatusCardProps) {
  const healthLabel = getHealthLabel(service.healthy);

  const healthClass =
    service.healthy === null
      ? "unknown"
      : service.healthy
        ? "healthy"
        : "unhealthy";

  return (
    <article
      className="service-card"
      aria-labelledby={`service-${service.id}`}
    >
      <div className="service-card__topline">
        <h3 id={`service-${service.id}`}>
          {service.id}
        </h3>

        <span className={`health-pill health-pill--${healthClass}`}>
          <span className="health-pill__dot" aria-hidden="true" />
          {healthLabel}
        </span>
      </div>

      <dl className="service-card__facts">
        <div>
          <dt>Latency</dt>
          <dd>
            {service.latency_ms === null
              ? "Unknown"
              : `${service.latency_ms} ms`}
          </dd>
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
          <dd>
            {service.status_code === null
              ? "Unknown"
              : service.status_code}
          </dd>
        </div>
      </dl>

      {service.error_kind !== null && (
        <p className="service-card__error">
          Latest probe: {service.error_kind.replaceAll("_", " ")}
        </p>
      )}
    </article>
  );
}
