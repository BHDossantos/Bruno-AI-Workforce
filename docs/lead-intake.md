# Daily lead intake

Leads that Bruno's daily prospecting finds land in Google Sheets (one per
business). The **lead feed** pushes them into Workforce once a day so the CRM
holds and tracks every one of them.

```
Google Sheets ──(Apps Script, 07:00 Rome)──▶ POST /intake/leads ──▶ lead_intake (staged)
                                                                     │
                                         admin: POST /intake/leads/release
                                                                     ▼
                                       leads / restaurants ──▶ paced email sender + follow-ups
```

## What staging does (and doesn't)

- Writes only the new `lead_intake` table. The email sender, auto-dialer, SMS
  cadence and follow-ups never read it, so **staging sends nothing**.
- Dedupes per business on email › phone › company name; re-pushing a row
  refreshes it instead of adding a copy.
- Tags each lead with `business`, `source` (sheet name), `source_type`,
  `source_url` and `external_id` (the sheet's row id).
- Only accepts `source_type` = `public_business` (contact details a business
  publishes) or `opted_in` (the person asked to hear from us). Personal
  (household) leads need `opted_in`.
- An opt-out (status like "no thanks", "unsubscribe", "stop", or a
  `do_not_contact` / `do_not_mail` flag) is stored as `suppressed` and its
  email/phone go on the Do-Not-Contact list.
- Leads already in the CRM are marked `duplicate`.

## Releasing leads into outreach

In the app: **Lead Inbox** (sidebar, next to Import Options) shows the counts per business and a "Release next 50" button.

`POST /intake/leads/release` (admin only) with `{"business": "insurance" | "bnb" |
"savorymind", "limit": 50}` hands staged leads to the existing pipelines,
where the normal daily send cap, warmup, real-email guard and compliance gate
apply. Released leads get the first email, then follow-ups at day 7 and day 14
(`INTAKE_FOLLOW_UPS`, not the default 7-touch cadence); they stop on any reply,
opt-out, bounce or Do-Not-Contact match.

- Phones are **not** copied over unless `include_phone: true`, because every
  lead with a phone joins the auto-dial list when Automatic calls is on.
- Foundation, Lovera, LearnNoelia and Bruno D have no outreach path in
  Workforce yet; their leads stay tracked in `lead_intake`.

`GET /intake/leads?business=&status=staged` and `GET /intake/leads/summary`
show what's waiting.

## Feed setup (owner, once)

1. Open <https://script.google.com>, create a project "Workforce lead feed",
   paste `scripts/lead-feed/Code.gs` and fill in each source's sheet `id`.
2. Project Settings → Script properties: `WORKFORCE_URL` (backend URL, no
   trailing slash) and `CRON_TOKEN` (the backend's `CRON_SECRET`).
3. Run `syncLeadsToWorkforce` once, approve Google's permission prompt, check
   the log line (`read`, `added`, `rejected`).
4. Run `installDailyTrigger` once: it runs every day at 07:00 Rome.

Add a sheet by adding an entry to `SOURCES` (headers are matched by name).
Mapping tests: `node --test scripts/lead-feed/feed.test.js`.
