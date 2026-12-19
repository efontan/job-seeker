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

export const ELIGIBILITIES = [
  "eligible",
  "pending",
  "ineligible",
  "triage_rejected",
  "skipped",
] as const;
export type Eligibility = (typeof ELIGIBILITIES)[number];

export type JobFacts = {
  seniority: string | null;
  stack: string[];
  employment_type: string | null;
  remote_policy: string | null;
  allowed_locations: string[];
  timezone_requirements: string;
  salary_min: number | null;
  salary_max: number | null;
  salary_currency: string | null;
  salary_period: string | null;
  company_origin: string | null;
  work_life_balance: string[];
};

export const SENIORITIES = ["junior", "semi_senior", "senior", "lead"] as const;
export type Seniority = (typeof SENIORITIES)[number];

export type Evaluation = {
  match_score: number;
  origin_unknown: boolean;
  outdated: boolean;
  rationale: string;
  facts: JobFacts;
};

export type Triage = {
  outcome: "rejected" | "borderline" | "passed";
  profession: number;
  eligibility: number;
  company_origin: number;
  match: number;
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
  eligibility: Eligibility;
  skip_reason: "too_old" | "below_min_seniority" | null;
  seniority: Seniority | null; // only when certain
  evaluation: Evaluation | null;
  listings: Listing[];
};

export type JobDetail = Job & {
  description: string;
  triage: Triage | null;
  assessment_error: string | null;
};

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
  kind: string; // "manual" holds the Listings of Jobs added by hand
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

export type AppSettings = {
  collection_time: string;
  collection_timezone: string;
  daily_spend_cap_usd: number;
  daily_evaluation_limit: number;
  min_seniority: Seniority | "none";
  notification_threshold: number;
  telegram_configured: boolean;
  agent_model: string;
  agent_configured: boolean;
  triage_model: string;
} & TriageThresholds;

// Probabilities from 0 to 1.
export type TriageThresholds = {
  triage_min_profession: number;
  triage_min_eligibility: number;
  triage_min_company_origin: number;
  triage_min_match: number;
  triage_pass: number;
};

export type Assessments = {
  pending: number;
  outdated: number;
  outdated_older: number;
  evaluations_today: number;
  daily_evaluation_limit: number;
};

export type Profile = {
  summary: string;
  years_of_experience: number | null;
  seniority: string | null;
  work_history: { company: string; title: string; period: string; description: string }[];
  technologies: { name: string; proficiency: string }[];
  target_roles: string[];
  preferred_domains: string[];
  excluded_domains: string[];
  company_preferences: string;
  salary_expectations: string;
  languages: { name: string; level: string }[];
  min_work_life_balance: string | null;
  dealbreakers: string[];
  eligibility: { remote_regions: string[]; hybrid_city: string; company_origins: string[] };
};

// id and created_at are null until a Profile is saved.
export type ProfileVersion = { id: number | null; created_at: string | null; profile: Profile };

export type Spending = { today_usd: number; cap_usd: number; paused: boolean };

async function request<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const detail = (await response.json().catch(() => null))?.detail;
    throw new Error(
      typeof detail === "string" ? detail : `The server answered ${response.status} for ${path}`,
    );
  }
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
  addManualJob: (job: { url?: string; text?: string }) =>
    request<{ id: number; created: boolean }>("/api/jobs/manual", "POST", job),
  assessments: () => request<Assessments>("/api/assessments"),
  reEvaluate: (older: boolean) =>
    request<{ queued: number }>(`/api/assessments/re-evaluate?older=${older}`, "POST"),
  evaluateJob: (id: number) => request<{ queued: boolean }>(`/api/jobs/${id}/evaluate`, "POST"),
  sources: () => request<Source[]>("/api/sources"),
  setSourceEnabled: (id: number, enabled: boolean) =>
    request<Source>(`/api/sources/${id}`, "PATCH", { enabled }),
  runs: () => request<CollectionRun[]>("/api/collection-runs"),
  triggerRun: () => request<CollectionRun>("/api/collection-runs", "POST"),
  settings: () => request<AppSettings>("/api/settings"),
  saveSettings: (
    settings: Omit<AppSettings, "collection_timezone" | "agent_configured" | "telegram_configured">,
  ) => request<AppSettings>("/api/settings", "PATCH", settings),
  spending: () => request<Spending>("/api/spending"),
  profile: () => request<ProfileVersion>("/api/profile"),
  profileVersions: () => request<ProfileVersion[]>("/api/profile/versions"),
  saveProfile: (profile: Profile) => request<ProfileVersion>("/api/profile", "PUT", profile),
  draftProfile: (text: string, current: Profile) =>
    request<Profile>("/api/profile/draft", "POST", { text, current }),
};
