import type {
  ApiErrorResponse,
  Incident,
  IncidentListResponse,
  IncidentReportResponse,
  ProposalDecisionRequest,
  ServiceListResponse,
} from "./types";

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL?.trim() || "http://127.0.0.1:8000"
).replace(/\/+$/, "");
const PUBLIC_PREVIEW = import.meta.env.VITE_PUBLIC_PREVIEW === "true";

export class ApiClientError extends Error {
  readonly status: number | null;
  readonly detail?: ApiErrorResponse["detail"];

  constructor(
    message: string,
    status: number | null,
    detail?: ApiErrorResponse["detail"],
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.detail = detail;
  }
}

function errorMessageForStatus(status: number, expectedStatus: number): string {
  switch (status) {
    case 404:
      return "The requested incident was not found.";
    case 409:
      return "The incident state or proposal may be stale. Refresh the incident before trying again.";
    case 422:
      return "The API could not validate this request.";
    case 503:
      return "A CloudPilot API dependency is unavailable.";
    default:
      return status === expectedStatus
        ? `The CloudPilot API returned HTTP ${status}.`
        : `The CloudPilot API returned HTTP ${status}; expected HTTP ${expectedStatus}.`;
  }
}

function readErrorDetail(value: unknown): ApiErrorResponse["detail"] | undefined {
  if (typeof value !== "object" || value === null || !("detail" in value)) {
    return undefined;
  }

  const detail = value.detail;
  return typeof detail === "string" || Array.isArray(detail) ? detail : undefined;
}

function formatErrorDetail(detail: ApiErrorResponse["detail"]): string {
  return typeof detail === "string" ? detail : JSON.stringify(detail);
}

async function request<T>(
  path: string,
  expectedStatus: number,
  body?: object,
): Promise<T> {
  if (PUBLIC_PREVIEW) {
    throw new ApiClientError("Backend requests are disabled in public preview mode.", null);
  }

  let response: Response;

  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method: body === undefined ? "GET" : "POST",
      headers: {
        Accept: "application/json",
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
  } catch (error) {
    const reason = error instanceof Error ? ` (${error.message})` : "";
    throw new ApiClientError(
      `Could not reach the CloudPilot API at ${API_BASE_URL}. Check that the API is running.${reason}`,
      null,
    );
  }

  if (!response.ok || response.status !== expectedStatus) {
    let detail: ApiErrorResponse["detail"] | undefined;

    try {
      detail = readErrorDetail(await response.json());
    } catch {
      // Keep the status-based message when the error response has no readable JSON body.
    }

    const statusMessage = errorMessageForStatus(response.status, expectedStatus);
    const message = detail === undefined
      ? statusMessage
      : `${statusMessage} ${formatErrorDetail(detail)}`;

    throw new ApiClientError(message, response.status, detail);
  }

  try {
    return (await response.json()) as T;
  } catch {
    throw new ApiClientError(
      "The CloudPilot API returned an unreadable JSON response.",
      response.status,
    );
  }
}

export function getServices(): Promise<ServiceListResponse> {
  return request<ServiceListResponse>("/api/v1/services", 200);
}

export function getIncidents(): Promise<IncidentListResponse> {
  return request<IncidentListResponse>("/api/v1/incidents", 200);
}

export function getIncident(id: string): Promise<Incident> {
  return request<Incident>(`/api/v1/incidents/${encodeURIComponent(id)}`, 200);
}

export function investigateIncident(id: string): Promise<Incident> {
  return request<Incident>(
    `/api/v1/incidents/${encodeURIComponent(id)}/investigate`,
    202,
    {},
  );
}

export function approveIncident(
  id: string,
  requestBody: ProposalDecisionRequest,
): Promise<Incident> {
  return request<Incident>(
    `/api/v1/incidents/${encodeURIComponent(id)}/approve`,
    202,
    requestBody,
  );
}

export function rejectIncident(
  id: string,
  requestBody: ProposalDecisionRequest,
): Promise<Incident> {
  return request<Incident>(
    `/api/v1/incidents/${encodeURIComponent(id)}/reject`,
    200,
    requestBody,
  );
}

export function getIncidentReport(id: string): Promise<IncidentReportResponse> {
  return request<IncidentReportResponse>(
    `/api/v1/incidents/${encodeURIComponent(id)}/report`,
    200,
  );
}
