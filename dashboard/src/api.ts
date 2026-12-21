// Browser-only client. All requests are GET and relative to this local dashboard origin.
export const JOB_STATES = ["QUEUED", "RUNNING", "RETRY_WAIT", "SUCCEEDED", "DEAD_LETTER"] as const;
export const WORKER_STATES = ["ONLINE", "OFFLINE", "STOPPED"] as const;
export type JobStatus = typeof JOB_STATES[number];
export type WorkerHealth = typeof WORKER_STATES[number];
export type Page<T> = { items: T[]; limit: number; offset: number; has_more: boolean };
export type Job = {
  id: string; project_id: string; task_type: string; status: JobStatus;
  priority: number; attempt_count: number; max_attempts: number;
  created_at: string; updated_at: string; available_at: string; completed_at: string | null;
};
export type Worker = {
  id: string; name: string; health: WorkerHealth; shutdown_state: string;
  registered_at: string; last_heartbeat_at: string; heartbeat_age_seconds: number;
  current_job_id: string | null; current_job_lease_valid: boolean | null;
};
export type WorkerPage = Page<Worker> & { evaluated_at: string; offline_after_seconds: number };
export type Attempt = {
  id: string; attempt_number: number; worker_id: string; started_at: string;
  deadline_at: string; finished_at: string | null; outcome: string | null; duration_ms: number | null;
};
export type Overview = {
  evaluated_at: string; window_started_at: string;
  jobs: {
    queued: number; running: number; retry_wait: number; succeeded: number; dead_letter: number;
    due: number; scheduled: number; expired_running: number; succeeded_24h: number; dead_letter_24h: number;
  };
  workers: { online: number; offline: number; stopped: number };
  attempts: {
    finished_24h: number; succeeded_24h: number; retryable_24h: number;
    mean_success_duration_ms_24h: number | null;
  };
  mean_submission_to_first_claim_ms_24h: number | null;
};

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}
export const validToken = (token: string) => /^tfo_[0-9a-f]{64}$/.test(token);
export const validUuid = (uuid: string) => /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(uuid);
const prefix = "/api/v1/monitoring";
export const PAGE_SIZE = 15;
export const MAX_OFFSET = 10_000;
function pagination(offset: number) {
  if (!Number.isInteger(offset) || offset < 0 || offset > MAX_OFFSET) throw new Error("Invalid page");
  return new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
}
export function jobPath(offset: number, status: JobStatus | "", project: string) {
  const params = pagination(offset);
  if (status) {
    if (!JOB_STATES.includes(status)) throw new Error("Invalid job status");
    params.set("status", status);
  }
  if (project) {
    if (!validUuid(project)) throw new Error("Enter a valid project UUID.");
    params.set("project_id", project);
  }
  return `/jobs?${params}`;
}
export function workerPath(offset: number, health: WorkerHealth | "") {
  const params = pagination(offset);
  if (health) {
    if (!WORKER_STATES.includes(health)) throw new Error("Invalid worker health");
    params.set("health", health);
  }
  return `/workers?${params}`;
}
export function attemptPath(id: string) {
  if (!validUuid(id)) throw new Error("Invalid job ID");
  return `/jobs/${id}/attempts?limit=20&offset=0`;
}

const messages: Record<number, string> = {
  401: "Operator token rejected. Sign in again.",
  403: "Access is restricted to local callers.",
  404: "Monitoring is not enabled or the record no longer exists.",
  422: "The filter or page is invalid.",
  429: "Request limit reached. Try again shortly.",
  503: "The service or database is temporarily unavailable.",
};

// Validate the fields rendered by the console. An incompatible server should
// surface an error rather than crash the dashboard or display fictional counts.
type RecordValue = Record<string, unknown>;
const record = (value: unknown): value is RecordValue =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const nonnegative = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value) && value >= 0;
const nullableNumber = (value: unknown) => value === null || nonnegative(value);
const strings = (value: RecordValue, keys: string[]) => keys.every(key => typeof value[key] === "string");
const numbers = (value: RecordValue, keys: string[]) => keys.every(key => nonnegative(value[key]));
const nullableString = (value: unknown) => value === null || typeof value === "string";
function validSnapshot(data: unknown, path: string): boolean {
  if (!record(data)) return false;
  if (path === "/overview") {
    const { jobs, workers, attempts } = data;
    return strings(data, ["evaluated_at", "window_started_at"]) &&
      record(jobs) && numbers(jobs, ["queued", "running", "retry_wait", "succeeded", "dead_letter",
        "due", "scheduled", "expired_running", "succeeded_24h", "dead_letter_24h"]) &&
      record(workers) && numbers(workers, ["online", "offline", "stopped"]) &&
      record(attempts) && numbers(attempts, ["finished_24h", "succeeded_24h", "retryable_24h"]) &&
      nullableNumber(attempts.mean_success_duration_ms_24h) &&
      nullableNumber(data.mean_submission_to_first_claim_ms_24h);
  }
  if (!Array.isArray(data.items) || typeof data.has_more !== "boolean" ||
      !numbers(data, ["limit", "offset"])) return false;
  if (path.startsWith("/workers")) {
    return strings(data, ["evaluated_at"]) && nonnegative(data.offline_after_seconds) &&
      data.items.every(w => record(w) &&
        strings(w, ["id", "name", "health", "shutdown_state", "registered_at", "last_heartbeat_at"]) &&
        nonnegative(w.heartbeat_age_seconds) && nullableString(w.current_job_id) &&
        (w.current_job_lease_valid === null || typeof w.current_job_lease_valid === "boolean"));
  }
  if (path.includes("/attempts")) {
    return data.items.every(a => record(a) &&
      strings(a, ["id", "worker_id", "started_at", "deadline_at"]) &&
      nonnegative(a.attempt_number) && nullableString(a.outcome) &&
      nullableString(a.finished_at) && nullableNumber(a.duration_ms));
  }
  return data.items.every(j => record(j) &&
    strings(j, ["id", "task_type", "status", "project_id", "created_at", "updated_at", "available_at"]) &&
    typeof j.id === "string" && validUuid(j.id) &&
    numbers(j, ["priority", "attempt_count", "max_attempts"]) && nullableString(j.completed_at));
}

export async function getMonitoring<T>(
  token: string, path: string, signal?: AbortSignal, fetcher: typeof fetch = fetch,
): Promise<T> {
  if (!validToken(token)) throw new ApiError(401, messages[401]);
  // Reject arbitrary destinations, even if a future caller supplies a malformed path.
  if (!/^\/(?:overview|workers|jobs(?:\/[0-9a-f-]+\/attempts)?)(?:\?[^#]*)?$/.test(path)) {
    throw new Error("Invalid monitoring path");
  }
  const timeout = AbortSignal.timeout(12_000);
  const requestSignal = signal ? AbortSignal.any([signal, timeout]) : timeout;
  let response: Response;
  try {
    response = await fetcher(prefix + path, {
      method: "GET", headers: { Authorization: `Bearer ${token}`, Accept: "application/json" },
      cache: "no-store", credentials: "omit", redirect: "error",
      referrerPolicy: "no-referrer", signal: requestSignal,
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ApiError(0, timeout.aborted ? "Request timed out." : "Cannot reach the local API.");
  }
  if (!response.ok) throw new ApiError(response.status, messages[response.status] ?? "Monitoring request failed.");
  try {
    if (!response.headers.get("content-type")?.includes("application/json")) throw new Error();
    const data: unknown = await response.json();
    if (!validSnapshot(data, path)) throw new Error();
    return data as T;
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ApiError(0, "The API returned an unexpected response.");
  }
}
