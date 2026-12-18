import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api } from "./api";
import { ErrorMessage } from "./components";

/** Modal that edits and saves the settings. Mounted only while open. */
export function SettingsDialog({ close }: { close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const queryClient = useQueryClient();
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const save = useMutation({
    mutationFn: api.saveSettings,
    onSuccess: (saved) => {
      queryClient.setQueryData(["settings"], saved);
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
          save.mutate({ collection_time: String(form.get("collection_time")) });
        }}
      >
        <h2 id="settings-title">Settings</h2>
        {settings.isPending && <p className="muted">Loading settings…</p>}
        {settings.data && (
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
