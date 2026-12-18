import { useMutation, useQueryClient } from "@tanstack/react-query";
import { APPLICATION_STATUSES, api, type ApplicationStatus, type Job } from "./api";
import { capitalize } from "./format";

export function ErrorMessage({ error }: { error: Error | null }) {
  return error && <p role="alert" className="error">{error.message}</p>;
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
