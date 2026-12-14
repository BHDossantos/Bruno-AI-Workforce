"use client";

import { useState } from "react";

import { BUSINESS_PHONE } from "@/lib/business";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

const CONSENT_TEXT =
  "I agree to receive account and customer-care text messages from Thrust Insurance at the number I provided. " +
  "Message frequency varies. Message and data rates may apply. Reply STOP to opt out, HELP for help. " +
  "Consent is not a condition of any purchase.";
// The server records its own copy of this wording by version id (backend
// app/routers/opt_in.py CONSENT_WORDING). Changing the text above needs a new
// version there and here.
const CONSENT_VERSION = "thrust-customer-care-v1";

export default function OptInPage() {
  const [form, setForm] = useState({ name: "", phone: "", email: "", message: "", company_website: "" });
  const [consent, setConsent] = useState(false);
  const [status, setStatus] = useState<"idle" | "sending" | "done" | "error">("idle");
  const [error, setError] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!form.name.trim() || !form.phone.trim()) { setError("Please enter your name and phone number."); return; }
    if (!consent) { setError("Please check the consent box to receive text messages."); return; }
    setStatus("sending"); setError("");
    try {
      const res = await fetch(`${API_URL}/opt-in`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...form, consent, consent_text: CONSENT_TEXT, consent_version: CONSENT_VERSION }),
      });
      if (!res.ok) throw new Error(await res.text());
      setStatus("done");
    } catch {
      setStatus("error"); setError(`Something went wrong. Please try again or call us at ${BUSINESS_PHONE}.`);
    }
  }

  return (
    <main className="mx-auto max-w-xl px-6 py-12 text-gray-800">
      <header className="mb-6">
        <div className="text-2xl font-bold text-[#6d28d9]">Thrust Insurance</div>
        <p className="mt-1 text-sm text-gray-500">
          B&amp;B Global Services LLC, d/b/a Thrust Insurance — licensed insurance, producer Bruno Dos Santos
        </p>
      </header>

      {status === "done" ? (
        <div className="rounded-2xl border border-emerald-200 bg-emerald-50 p-6">
          <h1 className="text-xl font-semibold text-emerald-800">You&apos;re all set ✅</h1>
          <p className="mt-2 text-sm text-emerald-900">
            Thanks — you&apos;ve opted in to text messages from Thrust Insurance. We&apos;ll reach out shortly.
            You can reply <strong>STOP</strong> at any time to opt out, or <strong>HELP</strong> for help.
          </p>
        </div>
      ) : (
        <>
          <h1 className="text-2xl font-bold">Get a quote &amp; text updates</h1>
          <p className="mt-2 text-sm text-gray-600">
            Enter your name and mobile number below and check the box to opt in. By opting in you agree to
            receive <strong>account and customer-care text messages</strong> from Thrust Insurance — things
            like policy and account updates, appointment and callback scheduling, billing and claims
            assistance, information needed to service or complete a quote you requested, and replies to your
            questions. This form is the only way we collect your consent to text you.
          </p>

          <form onSubmit={submit} className="mt-6 space-y-4">
            <div>
              <label className="block text-sm font-medium">Full name *</label>
              <input className="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2" required
                     value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </div>
            <div>
              <label className="block text-sm font-medium">Mobile phone *</label>
              <input className="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2" required type="tel"
                     placeholder={BUSINESS_PHONE}
                     value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} />
            </div>
            <div>
              <label className="block text-sm font-medium">Email (optional)</label>
              <input className="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2" type="email"
                     value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
            </div>
            <div>
              <label className="block text-sm font-medium">How can we help? (optional)</label>
              <textarea className="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2" rows={3}
                        value={form.message} onChange={(e) => setForm({ ...form, message: e.target.value })} />
            </div>

            {/* Honeypot: hidden from real users */}
            <input type="text" tabIndex={-1} autoComplete="off" className="hidden" aria-hidden="true"
                   value={form.company_website} onChange={(e) => setForm({ ...form, company_website: e.target.value })} />

            <label className="flex items-start gap-3 rounded-lg bg-gray-50 p-3 text-sm">
              <input type="checkbox" className="mt-1" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
              <span>{CONSENT_TEXT}</span>
            </label>

            {error && <p className="text-sm text-red-600">{error}</p>}

            <button type="submit" disabled={status === "sending"}
                    className="w-full rounded-lg bg-[#6d28d9] px-4 py-2.5 font-semibold text-white disabled:opacity-60">
              {status === "sending" ? "Submitting…" : "Opt in & get started"}
            </button>

            <p className="text-xs text-gray-500">
              By submitting you agree to our{" "}
              <a className="text-[#6d28d9] underline" href="/privacy">Privacy Policy</a> and{" "}
              <a className="text-[#6d28d9] underline" href="/terms">Terms of Service</a>. We do not sell or share
              your SMS opt-in data or personal information with third parties for marketing purposes. Msg &amp; data
              rates may apply; message frequency varies; reply STOP to opt out, HELP for help.
            </p>
          </form>
        </>
      )}
    </main>
  );
}
