import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { api } from "./api";
import { ErrorMessage, Modal } from "./components";

/** Adds a Manual Job from its URL, its pasted description, or both. */
export function AddJobDialog({ close }: { close: () => void }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const add = useMutation({
    mutationFn: api.addManualJob,
    onSuccess: (job) => {
      for (const key of ["jobs", "job", "assessments", "sources"]) {
        void queryClient.invalidateQueries({ queryKey: [key] });
      }
      close();
      void navigate(`/jobs/${job.id}`);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["spending"] }),
  });
  return (
    <Modal titleId="add-job-title" close={close}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          const url = String(form.get("url")).trim();
          const text = String(form.get("text")).trim();
          add.mutate({ url: url || undefined, text: text || undefined });
        }}
      >
        <h2 id="add-job-title">Add a Job</h2>
        <label>
          URL
          <input type="url" name="url" maxLength={2000} placeholder="https://" />
        </label>
        <label>
          Description
          <textarea name="text" rows={8} maxLength={100_000} />
          <span className="muted">
            Only needed when the page can't be read, as on LinkedIn. Include the title and the
            Company.
          </span>
        </label>
        <ErrorMessage error={add.error} />
        <div className="dialog-actions">
          <button type="button" onClick={close}>
            Cancel
          </button>
          <button className="primary" disabled={add.isPending}>
            {add.isPending ? "Reading the Job…" : "Add Job"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
