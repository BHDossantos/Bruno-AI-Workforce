"use client";

import { useRef, useState } from "react";
import { api } from "@/lib/api";
import { AuthGate, PageHeader, useFetch, LoadState } from "@/components/ui";

type Health = {
  key: string; name: string; runs: number; successes: number; errors: number;
  success_rate: number | null; avg_duration_sec: number | null;
  unfinished?: number; sample_limit?: number; last_recorded_status?: string | null;
  last_run_at: string | null; last_status: string | null; last_error: string | null;
  suggestion: string;
};

function bar(rate: number | null) {
  if (rate === null) return "bg-gray-200";
  return rate >= 90 ? "bg-green-500" : rate >= 60 ? "bg-amber-500" : "bg-red-500";
}

function Agents() {
  const [refresh, setRefresh] = useState(0);
  const { data, loading, error, reload } = useFetch<Health[]>(() => api.get<Health[]>("/agents/health"), [refresh]);
  const [busy, setBusy] = useState<string | null>(null);
  const inFlight = useRef(false);
  const [runNotice, setRunNotice] = useState<{ key: string; text: string; error: boolean } | null>(null);

  async function run(key: string) {
    // Prevent concurrent clicks from this page. This is not a server lock.
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(key);
    setRunNotice(null);
    try {
      await api.post(`/agents/${key}/run`, {});
      setRunNotice({ key, text: "Run request completed. Review recorded results below.", error: false });
    } catch {
      // A timeout or failed response does not prove the server did no work.
      setRunNotice({ key, text: "Run result could not be confirmed. Review recorded status before trying again.", error: true });
    } finally {
      setRefresh((n) => n + 1);
      inFlight.current = false;
      setBusy(null);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader title="Agent Performance"
        subtitle="Recent recorded task outcomes, not live execution or verified customer results." />

      {runNotice && <p role={runNotice.error ? "alert" : "status"} className={`card text-sm ${runNotice.error ? "text-red-700" : "text-gray-700"}`}>{runNotice.key}: {runNotice.text}</p>}

      <div className="space-y-3">
        {(loading || error) && <LoadState loading={loading} error={error} onRetry={reload} />}
        {(data || []).map((a) => (
          <div key={a.key} className="card">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="font-semibold">{a.name}</div>
                <div className="text-xs text-gray-400">
                  {a.runs} recent records · {a.successes} completed successfully · {a.errors} errors
                  {a.unfinished !== undefined && ` · ${a.unfinished} unfinished/unknown`}
                  {a.sample_limit !== undefined && ` · sample limit ${a.sample_limit}`}
                  {a.avg_duration_sec !== null && ` · ~${a.avg_duration_sec}s avg`}
                  {a.last_run_at && ` · last request ${a.last_run_at.slice(0, 10)}`}
                </div>
              </div>
              <div className="flex items-center gap-3">
                <div className="text-right">
                  <div className="text-2xl font-bold">{a.success_rate ?? "—"}<span className="text-sm text-gray-400">%</span></div>
                  <div className="text-[10px] text-gray-400">completed-record success</div>
                </div>
                <button onClick={() => run(a.key)} disabled={busy !== null}
                  className="rounded-lg border border-gray-300 px-3 py-1.5 text-sm disabled:opacity-40">
                  {busy === a.key ? "Running…" : "Run now"}
                </button>
              </div>
            </div>
            <div className="mt-2 h-2 overflow-hidden rounded bg-gray-100">
              <div className={`h-full ${bar(a.success_rate)}`} style={{ width: `${a.success_rate ?? 0}%` }} />
            </div>
            <p className="mt-2 text-sm text-gray-600">Latest recorded status: {a.last_recorded_status ?? a.last_status ?? "unknown"} (not a live indicator).</p>
            <p className="mt-2 text-sm text-gray-600">💡 {a.suggestion}</p>
            {a.last_error && <p className="mt-1 text-xs text-red-500">⚠ Latest recorded error: {a.last_error}</p>}
          </div>
        ))}
        {data && data.length === 0 && <div className="card text-sm text-gray-400">No agent records returned.</div>}
      </div>
    </div>
  );
}

export default function Page() {
  return <AuthGate><Agents /></AuthGate>;
}
