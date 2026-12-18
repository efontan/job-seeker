import { useQuery } from "@tanstack/react-query";

type Health = { status: string; schema_version?: string; pgvector?: string };

async function fetchHealth(): Promise<Health> {
  const response = await fetch("/api/health");
  return response.json();
}

export function App() {
  const health = useQuery({ queryKey: ["health"], queryFn: fetchHealth });

  return (
    <main style={{ fontFamily: "system-ui, sans-serif", padding: "1rem" }}>
      <h1>Job Seeker</h1>
      <p>
        API:{" "}
        {health.isPending
          ? "checking…"
          : health.isError
            ? "unreachable"
            : `${health.data.status} (schema ${health.data.schema_version ?? "?"})`}
      </p>
    </main>
  );
}
