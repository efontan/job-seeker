import { useQuery } from "@tanstack/react-query";
import { api } from "../api";
import { ErrorMessage } from "../components";

export function SettingsPage() {
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  return (
    <>
      <div className="heading">
        <h1>Settings</h1>
      </div>
      <ErrorMessage error={settings.error} />
      {settings.data && (
        <dl className="settings">
          <dt>Daily Collection Run</dt>
          <dd>
            {settings.data.collection_time}, {settings.data.collection_timezone.replaceAll("_", " ")}{" "}
            time
          </dd>
        </dl>
      )}
      <p className="muted">
        Set with the COLLECTION_TIME and COLLECTION_TIMEZONE environment variables.
      </p>
    </>
  );
}
