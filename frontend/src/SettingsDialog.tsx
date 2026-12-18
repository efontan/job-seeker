import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api } from "./api";
import { ErrorMessage } from "./components";
import { formatUsd } from "./format";

/** Modal that edits and saves the settings. Mounted only while open. */
export function SettingsDialog({ close }: { close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const queryClient = useQueryClient();
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const spending = useQuery({ queryKey: ["spending"], queryFn: api.spending });
  const save = useMutation({
    mutationFn: api.saveSettings,
    onSuccess: (saved) => {
      queryClient.setQueryData(["settings"], saved);
      void queryClient.invalidateQueries({ queryKey: ["spending"] });
      close();
    },
  });
  useEffect(() => {
    if (!dialog.current?.open) dialog.current?.showModal();
  }, []);

  return (
    <dialog
      ref={dialog}
      aria-labelledby="settings-title"
      onClose={close}
      // The form fills the dialog, so a press on the dialog itself is on the backdrop.
      onMouseDown={(event) => event.target === event.currentTarget && close()}
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          save.mutate({
            collection_time: String(form.get("collection_time")),
            daily_spend_cap_usd: Number(form.get("daily_spend_cap_usd")),
            agent_model: String(form.get("agent_model")).trim(),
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
                ? "An OpenRouter model id."
                : "An OpenRouter model id. Set OPENROUTER_API_KEY in .env and restart to use it."}
            </span>
          </label>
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
    </dialog>
  );
}
