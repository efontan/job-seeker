import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { AddJobDialog } from "../AddJobDialog";
import { APPLICATION_STATUSES, ELIGIBILITIES, api, type ApplicationStatus, type Job } from "../api";
import {
  AssessmentBadges,
  ELIGIBILITY_LABELS,
  ErrorMessage,
  MatchScore,
  StatusSelect,
  useApplicationStatusChange,
  useAssessments,
} from "../components";
import { capitalize, formatDate } from "../format";

const PAGE_SIZE = 50;

/** The page URL holds the filters; this turns them into the API's query string. */
function toApiQuery(params: URLSearchParams): string {
  const query = new URLSearchParams();
  for (const name of [
    "q", "source_id", "min_match_score", "outdated", "closed", "posted_within_days",
    "found_within_days", "sort",
  ]) {
    const value = params.get(name);
    if (value) query.set(name, value);
  }
  const status = params.get("status");
  if (status) query.set("application_status", status);
  const eligibility = params.get("eligibility");
  if (eligibility) query.set("eligibility", eligibility);
  query.set("view", showsAll(params) ? "all" : "relevant");
  if (!query.has("closed")) query.set("closed", "all");
  query.set("limit", String(PAGE_SIZE));
  query.set("offset", String((pageOf(params) - 1) * PAGE_SIZE));
  return query.toString();
}

/** The tab: every Job, or only those that may interest the owner. */
const showsAll = (params: URLSearchParams) => params.get("view") === "all";

const pageOf = (params: URLSearchParams) => Math.max(1, Math.floor(Number(params.get("page"))) || 1);

export function JobsPage() {
  const [params, setParams] = useSearchParams();
  const page = pageOf(params);
  const query = toApiQuery(params);
  const jobs = useQuery({
    queryKey: ["jobs", query],
    queryFn: () => api.jobs(query),
    placeholderData: keepPreviousData,
  });
  const assessments = useAssessments();
  const pending = assessments.data?.pending ?? 0;
  const limitReached =
    assessments.data !== undefined &&
    assessments.data.evaluations_today >= assessments.data.daily_evaluation_limit;
  const queryClient = useQueryClient();
  // As the worker assesses Jobs, show the results.
  useEffect(() => {
    void queryClient.invalidateQueries({ queryKey: ["jobs"] });
  }, [pending, queryClient]);
  const [adding, setAdding] = useState(false);
  const [selected, setSelected] = useState<ReadonlySet<number>>(new Set());
  // A selection only ever covers Jobs on screen.
  useEffect(() => setSelected(new Set()), [query]);

  const setParam = (name: string, value: string, replace = false) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (value) next.set(name, value);
        else next.delete(name);
        if (name !== "page") next.delete("page");
        return next;
      },
      { replace },
    );

  const total = jobs.data?.total ?? 0;
  const items = jobs.data?.items ?? [];
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  // Changing statuses can empty the last page; step back to one that exists.
  const pastTheEnd = jobs.isSuccess && !jobs.isPlaceholderData && page > pages;
  useEffect(() => {
    if (pastTheEnd) setParam("page", pages > 1 ? String(pages) : "", true);
  });

  const toggle = (id: number) =>
    setSelected((current) => {
      const next = new Set(current);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  const allSelected = items.length > 0 && items.every((job) => selected.has(job.id));

  return (
    <>
      <div className="heading">
        <h1>Jobs</h1>
        {jobs.data && (
          <p className="muted">
            {total.toLocaleString("en")} found
            {pending > 0 && `, ${pending.toLocaleString("en")} waiting for Evaluation`}
            {pending > 0 && limitReached && " (today's limit is reached)"}
          </p>
        )}
        <button className="add" onClick={() => setAdding(true)}>
          Add Job
        </button>
      </div>
      {adding && <AddJobDialog close={() => setAdding(false)} />}
      <nav className="tabs" aria-label="Which Jobs">
        {(["", "all"] as const).map((view) => (
          <Link
            key={view}
            to={{ search: view && `?view=${view}` }}
            aria-current={showsAll(params) === (view === "all") ? "page" : undefined}
          >
            {view === "all" ? "All Jobs" : "Jobs"}
          </Link>
        ))}
      </nav>
      <Filters
        params={params}
        setParam={setParam}
        clear={() => setParams(showsAll(params) ? { view: "all" } : {})}
      />
      <ErrorMessage error={jobs.error} />
      {jobs.isPending && <p className="muted">Loading Jobs…</p>}
      {jobs.isSuccess && total === 0 && (
        <p className="empty">No Jobs match these filters. Clear them, or run a collection from Sources.</p>
      )}
      {items.length > 0 && (
        <table className="jobs" aria-busy={jobs.isPlaceholderData}>
          <thead>
            <tr>
              <th className="pick">
                <input
                  type="checkbox"
                  aria-label="Select every Job on this page"
                  checked={allSelected}
                  onChange={() =>
                    setSelected(new Set(allSelected ? [] : items.map((job) => job.id)))
                  }
                />
              </th>
              <th>Match</th>
              <th>Job</th>
              <th>Company</th>
              <th>Location</th>
              <th>Posted</th>
              <th>Found</th>
              <th>Application Status</th>
            </tr>
          </thead>
          <tbody>
            {items.map((job) => (
              <JobRow
                key={job.id}
                job={job}
                selected={selected.has(job.id)}
                toggle={() => toggle(job.id)}
                search={params.toString()}
              />
            ))}
          </tbody>
        </table>
      )}
      {pages > 1 && (
        <nav className="pager" aria-label="Pages">
          <button disabled={page <= 1} onClick={() => setParam("page", String(page - 1))}>
            Previous
          </button>
          <span>
            Page {page} of {pages}
          </span>
          <button disabled={page >= pages} onClick={() => setParam("page", String(page + 1))}>
            Next
          </button>
        </nav>
      )}
      {selected.size > 0 && <BulkBar selected={selected} clear={() => setSelected(new Set())} />}
    </>
  );
}

function JobRow(props: { job: Job; selected: boolean; toggle: () => void; search: string }) {
  const { job } = props;
  return (
    <tr className={props.selected ? "selected" : undefined}>
      <td className="pick">
        <input
          type="checkbox"
          aria-label={`Select ${job.title} at ${job.company.name}`}
          checked={props.selected}
          onChange={props.toggle}
        />
      </td>
      <td className="match" data-label="Match Score">
        <MatchScore job={job} />
      </td>
      <td className="title">
        <Link to={`/jobs/${job.id}`} state={{ search: props.search }}>
          {job.title}
        </Link>
        {job.closed_at && <span className="badge">Closed</span>}
        <AssessmentBadges job={job} />
      </td>
      <td className="company">{job.company.name}</td>
      <td>{job.location}</td>
      <td className="date" data-label="Posted">{formatDate(job.posted_at)}</td>
      <td className="date" data-label="Found">{formatDate(job.first_seen_at)}</td>
      <td className="status-cell">
        <StatusSelect job={job} />
      </td>
    </tr>
  );
}

function Filters(props: {
  params: URLSearchParams;
  setParam: (name: string, value: string, replace?: boolean) => void;
  clear: () => void;
}) {
  const { params, setParam } = props;
  const all = showsAll(params);
  const sources = useQuery({ queryKey: ["sources"], queryFn: api.sources });
  const days = [
    ["", "Any time"],
    ["1", "Last 24 hours"],
    ["7", "Last 7 days"],
    ["14", "Last 14 days"],
    ["30", "Last 30 days"],
  ];
  const select = (name: string, label: string, options: string[][]) => (
    <label>
      {label}
      <select value={params.get(name) ?? ""} onChange={(e) => setParam(name, e.target.value)}>
        {options.map(([value, text]) => (
          <option key={value} value={value}>
            {text}
          </option>
        ))}
      </select>
    </label>
  );
  const active = [...params.keys()].filter((name) => !["page", "sort", "view"].includes(name)).length;
  return (
    <section className="filters" aria-label="Filters">
      <SearchBox value={params.get("q") ?? ""} commit={(q) => setParam("q", q, true)} />
      <details open={window.matchMedia("(min-width: 800px)").matches}>
        <summary>Filters{active > 0 && ` (${active})`}</summary>
        <div className="filter-grid">
          {select("status", "Application Status", [
            ["", "Any"],
            ["none", "No status"],
            ...APPLICATION_STATUSES.filter((status) => all || status !== "dismissed").map(
              (status) => [status, capitalize(status)],
            ),
          ])}
          {all &&
            select("eligibility", "Eligibility", [
              ["", "Any"],
              ...ELIGIBILITIES.map((value) => [value, ELIGIBILITY_LABELS[value]]),
            ])}
          {select("min_match_score", "Match Score", [
            ["", "Any"],
            ...[90, 80, 70, 60, 50].map((score) => [String(score), `${score} or more`]),
          ])}
          {select("outdated", "Evaluation", [
            ["", "Any"],
            ["true", "Possibly outdated"],
          ])}
          {select("source_id", "Source", [
            ["", "All Sources"],
            ...(sources.data ?? []).map((source) => [String(source.id), source.name]),
          ])}
          {all &&
            select("closed", "Availability", [
              ["", "Open and Closed"],
              ["open", "Open"],
              ["closed", "Closed"],
            ])}
          {select("posted_within_days", "Posted", days)}
          {select("found_within_days", "Found", days)}
          {select("sort", "Sort by", [
            ["", "Newest found"],
            ["match", "Best match"],
            ["posted", "Newest posted"],
            ["company", "Company"],
            ["title", "Title"],
          ])}
          {active > 0 && (
            <button className="quiet" onClick={props.clear}>
              Clear filters
            </button>
          )}
        </div>
      </details>
    </section>
  );
}

/** Commits what is typed after a short pause, so each keystroke is not a request. */
function SearchBox({ value, commit }: { value: string; commit: (value: string) => void }) {
  const [text, setText] = useState(value);
  const committed = useRef(value);
  useEffect(() => {
    // Changed from outside (Clear, Back): follow it.
    if (value !== committed.current) {
      committed.current = value;
      setText(value);
    }
  }, [value]);
  useEffect(() => {
    if (text === committed.current) return;
    const timer = setTimeout(() => {
      committed.current = text;
      commit(text);
    }, 300);
    return () => clearTimeout(timer);
  });
  return (
    <input
      type="search"
      maxLength={200}
      aria-label="Search Jobs"
      placeholder="Search title, Company, location or description"
      value={text}
      onChange={(event) => setText(event.target.value)}
    />
  );
}

function BulkBar({ selected, clear }: { selected: ReadonlySet<number>; clear: () => void }) {
  const change = useApplicationStatusChange();
  const apply = (status: ApplicationStatus | null) =>
    change.mutate({ jobIds: [...selected], status }, { onSuccess: clear });
  return (
    <div className="bulkbar" role="region" aria-label="Selected Jobs">
      <strong>{selected.size} selected</strong>
      <select
        aria-label="Set Application Status of the selected Jobs"
        value=""
        disabled={change.isPending}
        onChange={(event) =>
          apply(event.target.value === "none" ? null : (event.target.value as ApplicationStatus))
        }
      >
        <option value="" disabled>
          Set status…
        </option>
        {APPLICATION_STATUSES.map((status) => (
          <option key={status} value={status}>
            {capitalize(status)}
          </option>
        ))}
        <option value="none">No status</option>
      </select>
      <button className="quiet" onClick={clear}>
        Cancel
      </button>
      <ErrorMessage error={change.error} />
    </div>
  );
}
