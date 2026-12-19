import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, type ReactNode } from "react";
import { APPLICATION_STATUSES, api, type ApplicationStatus, type Eligibility, type Job } from "./api";
import { capitalize, formatLabel } from "./format";

export function ErrorMessage({ error }: { error: Error | null }) {
  return error && <p role="alert" className="error">{error.message}</p>;
}

/** A modal dialog. Mounted only while open. */
export function Modal(props: { titleId: string; close: () => void; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (!dialog.current?.open) dialog.current?.showModal();
  }, []);
  return (
    <dialog
      ref={dialog}
      aria-labelledby={props.titleId}
      onClose={props.close}
      // The form fills the dialog, so a press on the dialog itself is on the backdrop.
      onMouseDown={(event) => event.target === event.currentTarget && props.close()}
    >
      {props.children}
    </dialog>
  );
}

export const ELIGIBILITY_LABELS: Record<Eligibility, string> = {
  eligible: "Eligible",
  pending: "Not evaluated yet",
  ineligible: "Ineligible",
  triage_rejected: "Rejected by Triage",
  skipped: "Not assessed",
};

/** Why a Job was not assessed. */
export function skipReason(job: Job): string {
  if (job.skip_reason === "too_old") return "Posted over 14 days ago";
  return `${formatLabel(job.seniority ?? "")}: below your minimum seniority`;
}

/** Counts of Jobs to assess, kept fresh while the worker goes through them. */
export function useAssessments() {
  return useQuery({
    queryKey: ["assessments"],
    queryFn: api.assessments,
    refetchInterval: (query) => (query.state.data?.pending ? 10_000 : 30_000),
  });
}

const NO_SCORE: Partial<Record<Eligibility, string>> = {
  triage_rejected: "Rejected",
  skipped: "None",
};

/** The Match Score, or why there is none. */
export function MatchScore({ job }: { job: Job }) {
  if (!job.evaluation) {
    return (
      <span className="muted">
        {NO_SCORE[job.eligibility] ?? "Pending"}
      </span>
    );
  }
  const score = job.evaluation.match_score;
  const level = score >= 70 ? "high" : score >= 50 ? "medium" : "low";
  return (
    <span className="score" data-level={level} title={job.evaluation.rationale}>
      {score}
    </span>
  );
}

/** What the owner should know about a Job's Evaluation at a glance. */
export function AssessmentBadges({ job }: { job: Job }) {
  return (
    <>
      {job.eligibility === "ineligible" && <span className="badge">Ineligible</span>}
      {job.eligibility === "triage_rejected" && <span className="badge">Rejected by Triage</span>}
      {job.eligibility === "skipped" && <span className="badge">{skipReason(job)}</span>}
      {job.eligibility === "eligible" && job.evaluation?.origin_unknown && (
        <span className="badge">Origin unknown</span>
      )}
      {job.evaluation?.facts.employment_type === "contractor" && (
        <span className="badge">Contractor</span>
      )}
      {job.evaluation?.outdated && (
        <span className="badge" title="Evaluated against an older Profile Version">
          Possibly outdated
        </span>
      )}
    </>
  );
}

export function useApplicationStatusChange() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (change: { jobIds: number[]; status: ApplicationStatus | null }) =>
      api.setApplicationStatus(change.jobIds, change.status),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ["jobs"] }),
        queryClient.invalidateQueries({ queryKey: ["job"] }),
      ]),
  });
}

/** Shows and changes one Job's Application Status. */
export function StatusSelect({ job }: { job: Job }) {
  const change = useApplicationStatusChange();
  // While saving, show what was picked rather than the stale value.
  const shown = change.isPending ? change.variables.status : job.application_status;
  return (
    <>
      <select
        className="status"
        data-status={shown ?? "none"}
        aria-label={`Application Status of ${job.title}`}
        value={shown ?? ""}
        disabled={change.isPending}
        onChange={(event) =>
          change.mutate({
            jobIds: [job.id],
            status: (event.target.value || null) as ApplicationStatus | null,
          })
        }
      >
        <option value="">No status</option>
        {APPLICATION_STATUSES.map((status) => (
          <option key={status} value={status}>
            {capitalize(status)}
          </option>
        ))}
      </select>
      <ErrorMessage error={change.error} />
    </>
  );
}
