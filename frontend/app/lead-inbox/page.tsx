"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { AuthGate, LoadState, PageHeader, useFetch } from "@/components/ui";

type Counts = { releasable: boolean; staged?: number; released?: number; suppressed?: number; duplicate?: number };
type Summary = Record<string, Counts>;
type ReleaseResult = { released: number; pipeline?: string; reason?: string };

const LABELS: Record<string, string> = {
  insurance: "Thrust Insurance", bnb: "B&B Global", savorymind: "SavoryMind",
  foundation: "Foundation", lovera: "Lovera", learnnoelia: "LearnNoelia", brunod: "Bruno D",
};

function LeadInbox() {
  const { data, error, loading, reload } = useFetch(() => api.get<Summary>("/intake/leads/summary"));
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  async function release(business: string, staged: number) {
    const n = Math.min(staged, 50);
    const ok = window.confirm(
      `Start outreach for ${n} ${LABELS[business] || business} lead(s)?\n\n` +
      "Each gets the first email in the next sending window, then follow-ups at day 7 and 14. " +
      "It stops on any reply, opt-out or bounce. Phones are not added to the call list.");
    if (!ok) return;
    setBusy(business);
    setNote(null);
    try {
      const r = await api.post<ReleaseResult>("/intake/leads/release", { business, limit: 50 });
      setNote(r.reason || `${r.released} ${LABELS[business] || business} lead(s) handed to outreach.`);
      reload();
    } catch (e) {
      setNote(`Release failed: ${String(e)}`);
    } finally {
      setBusy(null);
    }
  }

  return (
    <div>
      <PageHeader title="Lead Inbox"
        subtitle="Leads from the daily sheet feed wait here. Nothing is emailed until you release them." />
      {note && <div className="card mb-4 max-w-xl text-sm">{note}</div>}
      {!data ? <LoadState loading={loading} error={error} onRetry={reload} label="the lead inbox" /> : (
        <div className="card overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-gray-500">
                <th className="py-2">Business</th><th>Waiting</th><th>Released</th>
                <th>Opted out</th><th>Already in CRM</th><th />
              </tr>
            </thead>
            <tbody>
              {Object.entries(data).map(([key, c]) => (
                <tr key={key} className="border-t">
                  <td className="py-2 font-medium">{LABELS[key] || key}</td>
                  <td>{c.staged || 0}</td><td>{c.released || 0}</td>
                  <td>{c.suppressed || 0}</td><td>{c.duplicate || 0}</td>
                  <td className="text-right">
                    {c.releasable ? (
                      <button className="btn" disabled={!c.staged || busy !== null}
                        onClick={() => release(key, c.staged || 0)}>
                        {busy === key ? "Releasing…" : "Release next 50"}
                      </button>
                    ) : <span className="text-xs text-gray-400">Tracked only</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export default function Page() {
  return <AuthGate><LeadInbox /></AuthGate>;
}
