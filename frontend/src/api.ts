export const APPLICATION_STATUSES = [
  "saved",
  "applied",
  "interviewing",
  "offer",
  "rejected",
  "dismissed",
] as const;
export type ApplicationStatus = (typeof APPLICATION_STATUSES)[number];

export type Listing = {
  id: number;
  source: { id: number; name: string };
  url: string;
  first_seen_at: string;
  last_seen_at: string;
  gone_at: string | null;
};

export type Job = {
  id: number;
  title: string;
  company: { id: number; name: string };
  location: string;
  posted_at: string | null;
  first_seen_at: string;
  closed_at: string | null;
  is_manual: boolean;
  application_status: ApplicationStatus | null;
  listings: Listing[];
};

export type JobDetail = Job & { description: string };

export type SourceStats = {
  fetched: number;
  new_jobs: number;
  seen_again: number;
  malformed?: number; // absent in runs older than the check
  gone: number;
  error: string | null;
};

export type Source = {
  id: number;
  name: string;
  enabled: boolean;
  open_jobs: number;
  last_run: (SourceStats & { run_id: number; finished_at: string }) | null;
};

export type CollectionRun = {
  id: number;
  trigger: "schedule" | "manual";
  status: "requested" | "running" | "succeeded" | "partial" | "failed";
  requested_at: string;
  started_at: string | null;
  finished_at: string | null;
  // Per Source name; an interrupted run has only { error: string }.
  stats: Record<string, SourceStats | string>;
};

export type AppSettings = { collection_time: string; collection_timezone: string };

async function request<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`The server answered ${response.status} for ${path}`);
  return response.json();
}

export const api = {
  jobs: (query: string) => request<{ total: number; items: Job[] }>(`/api/jobs?${query}`),
  job: (id: string) => request<JobDetail>(`/api/jobs/${encodeURIComponent(id)}`),
  setApplicationStatus: (jobIds: number[], status: ApplicationStatus | null) =>
    request<{ updated: number }>("/api/jobs/application-status", "POST", {
      job_ids: jobIds,
      application_status: status,
    }),
  sources: () => request<Source[]>("/api/sources"),
  setSourceEnabled: (id: number, enabled: boolean) =>
    request<Source>(`/api/sources/${id}`, "PATCH", { enabled }),
  runs: () => request<CollectionRun[]>("/api/collection-runs"),
  triggerRun: () => request<CollectionRun>("/api/collection-runs", "POST"),
  settings: () => request<AppSettings>("/api/settings"),
  saveSettings: (settings: Pick<AppSettings, "collection_time">) =>
    request<AppSettings>("/api/settings", "PUT", settings),
};
