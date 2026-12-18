import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api, type CollectionRun, type Source, type SourceStats } from "../api";
import { ErrorMessage } from "../components";
import { capitalize, formatDateTime } from "../format";

const isActive = (run?: CollectionRun) => run?.status === "requested" || run?.status === "running";

export function SourcesPage() {
  const queryClient = useQueryClient();
  const sources = useQuery({ queryKey: ["sources"], queryFn: api.sources });
  const runs = useQuery({
    queryKey: ["runs"],
    queryFn: api.runs,
    refetchInterval: (query) => (query.state.data?.some(isActive) ? 3000 : false),
  });
  const trigger = useMutation({
    mutationFn: api.triggerRun,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["runs"] }),
  });

  const active = runs.data?.find(isActive);
  const wasActive = useRef(false);
  useEffect(() => {
    // A run just finished: what it changed is now stale everywhere.
    if (wasActive.current && !active) void queryClient.invalidateQueries();
    wasActive.current = Boolean(active);
  }, [active, queryClient]);

  return (
    <>
      <div className="heading">
        <h1>Sources</h1>
        <button
          className="primary"
          disabled={trigger.isPending || Boolean(active)}
          onClick={() => trigger.mutate()}
        >
          {active ? (active.status === "running" ? "Running…" : "Waiting to start…") : "Run now"}
        </button>
      </div>
      <ErrorMessage error={trigger.error ?? sources.error ?? runs.error} />
      {sources.isPending && <p className="muted">Loading Sources…</p>}
      <ul className="sources">
        {sources.data
          // Jobs added by hand are not collected from anywhere.
          ?.filter((source) => source.kind !== "manual")
          .map((source) => <SourceItem key={source.id} source={source} />)}
      </ul>
      <h2>Collection Runs</h2>
      {runs.data?.length === 0 && <p className="empty">No Collection Run yet. Start one with Run now.</p>}
      <ul className="runs">{runs.data?.map((run) => <RunItem key={run.id} run={run} />)}</ul>
    </>
  );
}

function SourceItem({ source }: { source: Source }) {
  const queryClient = useQueryClient();
  const toggle = useMutation({
    mutationFn: (enabled: boolean) => api.setSourceEnabled(source.id, enabled),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["sources"] }),
  });
  const last = source.last_run;
  const health = !last ? "Never run" : last.error ? "Failing" : "Healthy";
  return (
    <li>
      <div>
        <h3>{source.name}</h3>
        <p>
          <span className="health" data-health={health}>
            {health}
          </span>{" "}
          <span className="muted">
            {source.open_jobs.toLocaleString("en")} open Jobs
            {last && `, last run ${formatDateTime(last.finished_at)}`}
            {last && !last.error && ` (${last.fetched} fetched, ${last.new_jobs} new)`}
          </span>
        </p>
        {last?.error && <p className="error">{last.error}</p>}
        <ErrorMessage error={toggle.error} />
      </div>
      <label className="toggle">
        <input
          type="checkbox"
          checked={toggle.isPending ? toggle.variables : source.enabled}
          disabled={toggle.isPending}
          onChange={(event) => toggle.mutate(event.target.checked)}
        />
        Enabled
      </label>
    </li>
  );
}

function RunItem({ run }: { run: CollectionRun }) {
  const perSource = Object.entries(run.stats).filter(
    (entry): entry is [string, SourceStats] => typeof entry[1] === "object",
  );
  const interrupted = typeof run.stats.error === "string" ? run.stats.error : null;
  const newJobs = perSource.reduce((sum, [, stats]) => sum + stats.new_jobs, 0);
  return (
    <li>
      <details>
        <summary>
          <span className="run-when">{formatDateTime(run.started_at ?? run.requested_at)}</span>
          <span className="run-status" data-status={run.status}>
            {capitalize(run.status)}
          </span>
          <span className="muted">
            {run.trigger === "manual" ? "Manual" : "Scheduled"}
            {run.finished_at && !interrupted && `, ${newJobs} new Jobs`}
          </span>
        </summary>
        {interrupted && <p className="error">{capitalize(interrupted)}</p>}
        {perSource.length > 0 && (
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Source</th>
                  <th>Fetched</th>
                  <th>New</th>
                  <th>Seen again</th>
                  <th>Gone</th>
                </tr>
              </thead>
              <tbody>
                {perSource.map(([name, stats]) => (
                  <tr key={name}>
                    <td>
                      {name}
                      {stats.error && <p className="error">{stats.error}</p>}
                      {Boolean(stats.malformed) && (
                        <p className="muted">{stats.malformed} malformed Jobs skipped</p>
                      )}
                    </td>
                    <td>{stats.fetched}</td>
                    <td>{stats.new_jobs}</td>
                    <td>{stats.seen_again}</td>
                    <td>{stats.gone}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {!run.finished_at && <p className="muted">Results appear when the run finishes.</p>}
      </details>
    </li>
  );
}
