import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import DOMPurify from "dompurify";
import { Fragment, useMemo } from "react";
import { Link, useLocation, useParams } from "react-router";
import { api, type JobDetail, type JobFacts, type Triage } from "../api";
import { AssessmentBadges, ELIGIBILITY_LABELS, ErrorMessage, MatchScore, StatusSelect } from "../components";
import { formatDate, formatDateTime, formatLabel, formatPercent } from "../format";

const DESCRIPTION_TAGS = [
  "a", "b", "blockquote", "br", "code", "div", "em", "h1", "h2", "h3", "h4", "h5", "h6", "hr",
  "i", "li", "ol", "p", "pre", "span", "strong", "table", "tbody", "td", "th", "thead", "tr",
  "u", "ul",
];

/** Descriptions are HTML written by third parties: keep text formatting and links only. */
function sanitize(html: string): string {
  const template = document.createElement("template");
  template.innerHTML = DOMPurify.sanitize(html, {
    ALLOWED_TAGS: DESCRIPTION_TAGS,
    ALLOWED_ATTR: ["href"],
  });
  for (const link of template.content.querySelectorAll("a")) {
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  }
  return template.innerHTML;
}

export function JobPage() {
  const { id = "" } = useParams();
  const search = (useLocation().state as { search?: string } | null)?.search ?? "";
  const job = useQuery({
    queryKey: ["job", id],
    queryFn: () => api.job(id),
    // Until the worker gets to it.
    refetchInterval: (query) => (query.state.data && isWaiting(query.state.data) ? 5_000 : false),
  });
  const description = useMemo(() => sanitize(job.data?.description ?? ""), [job.data?.description]);

  return (
    <article className="job">
      <Link to={{ pathname: "/jobs", search }}>Back to Jobs</Link>
      <ErrorMessage error={job.error} />
      {job.isPending && <p className="muted">Loading Job…</p>}
      {job.data && (
        <>
          <h1>{job.data.title}</h1>
          <p className="lead">
            {job.data.company.name}, {job.data.location}
          </p>
          <div className="job-columns">
            <aside>
              <h2>Application Status</h2>
              <StatusSelect job={job.data} />
              {job.data.evaluation && <Facts facts={job.data.evaluation.facts} />}
              {job.data.triage && <TriageResult triage={job.data.triage} evaluated={job.data.evaluation !== null} />}
              <h2>Listings</h2>
              {job.data.listings.length === 0 && <p className="muted">Added without a URL.</p>}
              <ul className="listings">
                {job.data.listings.map((listing) => (
                  <li key={listing.id}>
                    <a href={listing.url} target="_blank" rel="noopener noreferrer">
                      Open on {listing.source.name}
                    </a>
                    <span className="muted">
                      {listing.gone_at
                        ? `Gone since ${formatDate(listing.gone_at)}`
                        : `Last seen ${formatDateTime(listing.last_seen_at)}`}
                    </span>
                  </li>
                ))}
              </ul>
              <h2>Dates</h2>
              <dl>
                <dt>Posted</dt>
                <dd>{formatDate(job.data.posted_at)}</dd>
                <dt>Found</dt>
                <dd>{formatDate(job.data.first_seen_at)}</dd>
                {job.data.closed_at && (
                  <>
                    <dt>Closed</dt>
                    <dd>{formatDate(job.data.closed_at)}</dd>
                  </>
                )}
              </dl>
            </aside>
            <div>
              <Assessment job={job.data} />
              {description ? (
                <div className="description" dangerouslySetInnerHTML={{ __html: description }} />
              ) : (
                <p className="muted">This Job has no description. Open a Listing to read it.</p>
              )}
            </div>
          </div>
        </>
      )}
    </article>
  );
}

/** Whether a Job can be evaluated at all. */
const isAssessable = (job: JobDetail) =>
  !job.closed_at &&
  job.application_status !== "dismissed" &&
  job.application_status !== "rejected";

/** Whether the worker will get to this Job. */
const isWaiting = (job: JobDetail) => job.eligibility === "pending" && isAssessable(job);

function Assessment({ job }: { job: JobDetail }) {
  return (
    <section className="assessment" aria-label="Evaluation">
      <p className="verdict">
        <MatchScore job={job} />
        <strong>{ELIGIBILITY_LABELS[job.eligibility]}</strong>
        <span>
          <AssessmentBadges job={job} />
        </span>
      </p>
      {job.evaluation ? (
        <p>{job.evaluation.rationale}</p>
      ) : (
        <p className="muted">
          {job.eligibility === "triage_rejected"
            ? "One of its Triage probabilities is below the limits in Settings."
            : !isAssessable(job)
              ? "Closed, Dismissed and Rejected Jobs are not evaluated."
              : job.eligibility === "skipped"
                ? "Left out by the age or seniority limits, so no AI has looked at it."
                : "Waiting for Evaluation. It needs a saved Profile, an OpenRouter key, and room under today's spend cap and limit of Evaluations."}
        </p>
      )}
      {isAssessable(job) && ["skipped", "triage_rejected"].includes(job.eligibility) && (
        <EvaluateAnyway job={job} />
      )}
      {job.assessment_error && (
        <p className="error">The last attempt failed and will be repeated: {job.assessment_error}</p>
      )}
    </section>
  );
}

function EvaluateAnyway({ job }: { job: JobDetail }) {
  const queryClient = useQueryClient();
  const evaluate = useMutation({
    mutationFn: () => api.evaluateJob(job.id),
    onSuccess: () =>
      Promise.all(
        ["job", "jobs", "assessments"].map((key) =>
          queryClient.invalidateQueries({ queryKey: [key] }),
        ),
      ),
  });
  return (
    <>
      <button disabled={evaluate.isPending} onClick={() => evaluate.mutate()}>
        Evaluate anyway
      </button>
      <ErrorMessage error={evaluate.error} />
    </>
  );
}

function salary(facts: JobFacts): string {
  const amounts = [...new Set([facts.salary_min, facts.salary_max])]
    .filter((amount) => amount !== null)
    .map((amount) => amount.toLocaleString("en"));
  if (amounts.length === 0) return "";
  const period = facts.salary_period ? ` per ${facts.salary_period}` : "";
  return `${facts.salary_currency ?? ""} ${amounts.join(" to ")}${period}`.trim();
}

function Facts({ facts }: { facts: JobFacts }) {
  const rows = [
    ["Seniority", formatLabel(facts.seniority ?? "")],
    ["Stack", facts.stack.join(", ")],
    ["Employment", formatLabel(facts.employment_type ?? "")],
    ["Work mode", formatLabel(facts.remote_policy ?? "")],
    ["Open to", facts.allowed_locations.join(", ")],
    ["Hours", facts.timezone_requirements],
    ["Salary", salary(facts)],
    ["Origin", facts.company_origin ?? "Unknown"],
    ["Work-life balance", facts.work_life_balance.join("; ")],
  ].filter(([, value]) => value);
  return (
    <>
      <h2>Facts</h2>
      <dl>
        {rows.map(([name, value]) => (
          <Fragment key={name}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </Fragment>
        ))}
      </dl>
    </>
  );
}

function TriageResult({ triage, evaluated }: { triage: Triage; evaluated: boolean }) {
  return (
    <>
      {/* Once evaluated, the Evaluation is what counts. */}
      <h2>Triage{!evaluated && `: ${triage.outcome}`}</h2>
      <dl>
        <dt>Same profession</dt>
        <dd>{formatPercent(triage.profession)}</dd>
        <dt>Eligibility</dt>
        <dd>{formatPercent(triage.eligibility)}</dd>
        <dt>Company origin</dt>
        <dd>{formatPercent(triage.company_origin)}</dd>
        <dt>Likely match</dt>
        <dd>{formatPercent(triage.match)}</dd>
      </dl>
    </>
  );
}
