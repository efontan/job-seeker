import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { SENIORITIES, api, type AppSettings, type TriageThresholds } from "./api";
import { ErrorMessage, Modal } from "./components";
import { formatLabel, formatUsd } from "./format";

const THRESHOLDS: [keyof TriageThresholds, string][] = [
  ["triage_min_profession", "Same profession"],
  ["triage_min_eligibility", "Eligibility"],
  ["triage_min_company_origin", "Company origin"],
  ["triage_min_match", "Likely match"],
];

/** Modal that edits and saves the settings. Mounted only while open. */
export function SettingsDialog({ close }: { close: () => void }) {
  const queryClient = useQueryClient();
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const spending = useQuery({ queryKey: ["spending"], queryFn: api.spending });
  const assessments = useQuery({ queryKey: ["assessments"], queryFn: api.assessments });
  const save = useMutation({
    mutationFn: api.saveSettings,
    onSuccess: (saved) => {
      queryClient.setQueryData(["settings"], saved);
      // The spend cap and the Triage thresholds change what these show.
      for (const key of ["spending", "jobs", "job", "assessments"]) {
        void queryClient.invalidateQueries({ queryKey: [key] });
      }
      close();
    },
  });

  return (
    <Modal titleId="settings-title" close={close}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          save.mutate({
            collection_time: String(form.get("collection_time")),
            daily_spend_cap_usd: Number(form.get("daily_spend_cap_usd")),
            daily_evaluation_limit: Number(form.get("daily_evaluation_limit")),
            min_seniority: form.get("min_seniority") as AppSettings["min_seniority"],
            notification_threshold: Number(form.get("notification_threshold")),
            agent_model: String(form.get("agent_model")).trim(),
            triage_model: String(form.get("triage_model")).trim(),
            triage_min_profession: percent(form, "triage_min_profession"),
            triage_min_eligibility: percent(form, "triage_min_eligibility"),
            triage_min_company_origin: percent(form, "triage_min_company_origin"),
            triage_min_match: percent(form, "triage_min_match"),
            triage_pass: percent(form, "triage_pass"),
          });
        }}
      >
        <h2 id="settings-title">Settings</h2>
        {settings.isPending && <p className="muted">Loading settings…</p>}
        {settings.data && (
          <>
          <label>
            Daily Collection Run
            <input
              type="time"
              name="collection_time"
              required
              defaultValue={settings.data.collection_time}
            />
            <span className="muted">
              {settings.data.collection_timezone.replaceAll("_", " ")} time. If today's scheduled
              run already happened, a new time applies from tomorrow.
            </span>
          </label>
          <label>
            Daily spend cap (USD)
            <input
              type="number"
              name="daily_spend_cap_usd"
              required
              min="0"
              max="1000"
              step="0.01"
              defaultValue={settings.data.daily_spend_cap_usd}
            />
            <span className="muted">
              {spending.data &&
                `${formatUsd(spending.data.today_usd)} spent today${spending.data.paused ? ", so AI work is paused" : ""}. `}
              AI work pauses at the cap and resumes the next day.
            </span>
          </label>
          <label>
            Daily limit of Evaluations
            <input
              type="number"
              name="daily_evaluation_limit"
              required
              min="0"
              max="1000000"
              step="1"
              defaultValue={settings.data.daily_evaluation_limit}
            />
            <span className="muted">
              {assessments.data &&
                `${assessments.data.evaluations_today.toLocaleString("en")} made today. `}
              The rest wait for the next day. Jobs you add or ask for count, but never wait.
            </span>
          </label>
          <label>
            Minimum seniority
            <select name="min_seniority" defaultValue={settings.data.min_seniority}>
              <option value="none">No minimum</option>
              {SENIORITIES.map((level) => (
                <option key={level} value={level}>
                  {formatLabel(level)}
                </option>
              ))}
            </select>
            <span className="muted">
              Jobs certain to be below it are kept, but not assessed. When in doubt, they are.
            </span>
          </label>
          <label>
            Notification threshold
            <input
              type="number"
              name="notification_threshold"
              required
              min="0"
              max="100"
              step="1"
              defaultValue={settings.data.notification_threshold}
            />
            <span className="muted">
              The lowest Match Score announced on Telegram.{" "}
              {settings.data.telegram_configured
                ? "A new one applies to later Evaluations."
                : "Set the TELEGRAM_ values in .env and restart to use it."}
            </span>
          </label>
          <label>
            Agent model
            <input
              name="agent_model"
              required
              pattern="[\w.~\-]+/[\w.:\-]+"
              title="An OpenRouter model id, such as deepseek/deepseek-v4.1-flash"
              defaultValue={settings.data.agent_model}
            />
            <span className="muted">
              {settings.data.agent_configured
                ? "Evaluates Jobs and reads what you paste. An OpenRouter model id."
                : "An OpenRouter model id. Set OPENROUTER_API_KEY in .env and restart to use it."}
            </span>
          </label>
          <label>
            Triage model
            <input
              name="triage_model"
              required
              pattern="[\w.~\-]+/[\w.:\-]+"
              title="An OpenRouter decision model id, such as typesafe/jev-1.16"
              defaultValue={settings.data.triage_model}
            />
            <span className="muted">
              Takes a first, cheap look at every Job. An OpenRouter decision model id.
            </span>
          </label>
          <fieldset className="plain thresholds">
            <legend>Triage rejects a Job below any of these</legend>
            {THRESHOLDS.map(([name, label]) => (
              <Percent key={name} name={name} label={label} value={settings.data[name]} />
            ))}
          </fieldset>
          <div className="thresholds">
            <Percent
              name="triage_pass"
              label="Passes with all above"
              value={settings.data.triage_pass}
            />
            <p className="muted">
              Jobs in between are borderline, and get an Evaluation too. Lowering a limit
              evaluates the Jobs it no longer rejects.
            </p>
          </div>
          </>
        )}
        <ErrorMessage error={settings.error ?? save.error} />
        <div className="dialog-actions">
          <button type="button" onClick={close}>
            Cancel
          </button>
          <button className="primary" disabled={!settings.data || save.isPending}>
            {save.isPending ? "Saving…" : "Save"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

const percent = (form: FormData, name: string) => Number(form.get(name)) / 100;

function Percent(props: { name: string; label: string; value: number }) {
  return (
    <label>
      {props.label} (%)
      <input
        type="number"
        name={props.name}
        required
        min="0"
        max="100"
        step="1"
        defaultValue={Math.round(props.value * 100)}
      />
    </label>
  );
}
