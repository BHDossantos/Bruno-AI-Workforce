/**
 * Daily lead feed: Google Sheets -> Bruno AI Workforce (POST /intake/leads).
 *
 * Runs inside the owner's Google account (Apps Script), reads each business's
 * lead sheet, and pushes the rows to Workforce, where they are STAGED only:
 * deduped, tagged, opt-outs suppressed. Nothing is emailed, texted or called
 * until an admin releases the leads in Workforce.
 *
 * Setup (once): Project Settings -> Script properties:
 *   WORKFORCE_URL  = https://<backend>.onrender.com   (no trailing slash)
 *   CRON_TOKEN     = the backend's CRON_SECRET
 * Then run installDailyTrigger() once and approve the Google prompt.
 */

// Each source: which sheet, which business, and which header holds what.
// Fill each `id` with the Google Sheet's id (from its URL) in your own copy of
// this script; ids are left blank here because this repository is public.
// Headers are matched by name (case-insensitive), so column moves don't break it.
var SOURCES = [
  { label: 'B&B Global Leads Sheet', id: '', tab: 'Untitled',
    business: 'bnb', company: 'Company', contact: 'Contact & URL', category: 'Vertical',
    notes: 'Signal Spotted', sourceUrl: 'Proof URL', status: 'Status' },
  { label: 'Command Center: B&B_Sales_Pipeline', id: '',
    tab: 'B&B_Sales_Pipeline', business: { col: 'Vertical', match: /insurance/i, yes: 'insurance', no: 'bnb' },
    company: 'Company', companyHasAddress: true, contact: 'Decision Maker & URL', category: 'Vertical',
    notes: 'Signal / Gap', sourceUrl: 'Proof URL', status: 'Status' },
  { label: 'Thrust Contractor Email Campaign Queue', id: '',
    tab: 'Untitled', business: 'insurance', segment: 'commercial', company: 'business_name', name: 'first_name',
    email: 'email', phone: 'phone', city: 'city', state: 'state', category: 'trade', status: 'call_status',
    dnc: 'do_not_mail' },
  { label: 'Thrust Commercial Auto Renewal Tracker', id: '',
    tab: 'Untitled', business: 'insurance', segment: 'commercial', company: 'business', name: 'contact_name',
    email: 'email', phone: 'phone', city: 'city', state: 'state', category: 'trade', notes: 'hook',
    sourceUrl: 'source_url', status: 'status', dnc: 'opt_out' },
  { label: 'SavoryMind Prospect Tracker', id: '', tab: 'Sheet1',
    business: 'savorymind', externalId: 'prospect_id', company: 'empresa', name: 'decisor', title: 'ruolo',
    contact: 'canal_oficial', address: 'zona', category: 'segmento', notes: 'evidencia_problema',
    sourceUrl: 'fonte_canal', status: 'status', phonePrefix: '+39' },
  { label: 'Lovera Outreach Tracker', id: '', tab: 'Untitled',
    business: 'lovera', externalId: 'id', company: 'prospect', name: 'person', contact: 'contact_route',
    category: 'type', notes: 'personalization_hook', sourceUrl: 'route_source', status: 'status' },
  { label: 'LearnNoelia Prospect Tracker', id: '', tab: 'Untitled',
    business: 'learnnoelia', externalId: 'prospect_id', company: 'org', name: 'contact_name', title: 'role',
    contact: 'contact_route', address: 'city_state', category: 'segment', notes: 'hook',
    sourceUrl: 'route_source_url', status: 'status' },
  { label: 'Foundation Partners Sheet', id: '', tab: 'Untitled',
    business: 'foundation', externalId: 'ID', company: 'Organization', contact: 'Decision route / contact',
    category: 'Ask type', notes: 'Personalization hook (verified)', sourceUrl: 'Contact verified at (source)',
    status: 'First touch status' },
  { label: 'Bruno D Music Tracker Sheet', id: '', tab: 'Untitled',
    business: 'brunod', company: 'Target Name', contact: 'Contact/Submission URL', category: 'Category',
    sourceUrl: 'Contact/Submission URL', status: 'Status' }
];

// Rows an audit marked "do not send" (wrong segment) are not pushed; opt-outs
// still are, as do-not-contact. Other holds are fine: staging never sends.
var HOLD_RE = /(do not send|wrong[ _]segment)/i;
var OPT_OUT_RE = /\b(opt(ed)?[ -]?out|unsubscribe[d]?|do[ _]not[ _]contact|no thanks|remove me|stop)\b/i;
var EMAIL_RE = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/;
var PHONE_RE = /(\+?\(?\d[\d ().-]{7,}\d)/;
var BATCH = 200;

function pick_(row, headers, name) {
  if (!name) return '';
  var i = headers.indexOf(String(name).toLowerCase());
  return i < 0 ? '' : String(row[i] == null ? '' : row[i]).trim();
}

function firstEmail_(text) {
  var m = String(text || '').match(EMAIL_RE);
  return m ? m[0] : '';
}

function firstPhone_(text, prefix) {
  var m = String(text || '').replace(EMAIL_RE, ' ').match(PHONE_RE);
  if (!m) return '';
  var p = m[1].trim();
  var digits = p.replace(/\D/g, '');
  if (digits.length < 9 || digits.length > 15) return '';
  if (prefix && p.charAt(0) !== '+') p = prefix + ' ' + p;
  return p;
}

function nameFrom_(text) {
  // "Garrett Schlesinger, CTO (ex-Affirm) | https://…" -> "Garrett Schlesinger"
  var s = String(text || '').split(/ — | \| |,|\(|·| - /)[0].trim();
  if (!s || EMAIL_RE.test(s) || /^(https?:|tel|contact|email|info)/i.test(s) || /\d{3}/.test(s)) return '';
  return s.length > 80 ? '' : s;
}

// A do-not-contact column may hold a plain yes, or a note like
// "DO NOT MAIL - hard bounce"; either one blocks the lead.
function isYes_(v) {
  var s = String(v || '').trim();
  return /^(yes|y|true|1|x)$/i.test(s) || /do not (mail|contact|send|call)|bounce|opt(ed)?[ -]?out/i.test(s);
}

/** Map one sheet row to an intake lead, or null to skip it. Pure: no Google calls. */
function toLead_(src, headers, row) {
  var status = pick_(row, headers, src.status);
  var optOut = OPT_OUT_RE.test(status) || isYes_(pick_(row, headers, src.dnc));
  if (!optOut && HOLD_RE.test(status)) return null;
  var contact = pick_(row, headers, src.contact);
  var company = pick_(row, headers, src.company);
  var address = pick_(row, headers, src.address);
  if (src.companyHasAddress && company.indexOf(' — ') > 0) {
    address = address || company.split(' — ').slice(1).join(' — ');
    company = company.split(' — ')[0];
  }
  var city = pick_(row, headers, src.city), state = pick_(row, headers, src.state);
  if (!address && (city || state)) address = [city, state].filter(String).join(', ');
  var business = src.business;
  if (typeof business === 'object') {
    business = business.match.test(pick_(row, headers, business.col)) ? business.yes : business.no;
  }
  var email = pick_(row, headers, src.email) || firstEmail_(contact);
  var phone = pick_(row, headers, src.phone) || firstPhone_(contact, src.phonePrefix);
  if (phone && src.phonePrefix && phone.charAt(0) !== '+') phone = src.phonePrefix + ' ' + phone;
  var lead = {
    business: business, source_type: 'public_business', source: 'sheet:' + src.label,
    external_id: pick_(row, headers, src.externalId) || null,
    company: company.replace(/\s*\(d\/b\/a.*$/i, '').trim() || null,
    name: pick_(row, headers, src.name) || nameFrom_(contact) || null,
    title: pick_(row, headers, src.title) || null,
    email: email || null, phone: phone || null, address: address || null,
    category: pick_(row, headers, src.category) || null,
    notes: pick_(row, headers, src.notes).slice(0, 2000) || null,
    source_url: pick_(row, headers, src.sourceUrl) || null,
    segment: src.segment || null, status: status || null, do_not_contact: optOut
  };
  if (!lead.email && !lead.phone && !lead.company && !lead.name) return null;
  return lead;
}

function readSource_(src) {
  if (!src.id) return [];
  var values = SpreadsheetApp.openById(src.id).getSheetByName(src.tab).getDataRange().getValues();
  if (values.length < 2) return [];
  var headers = values[0].map(function (h) { return String(h).trim().toLowerCase(); });
  var out = [];
  for (var r = 1; r < values.length; r++) {
    var lead = toLead_(src, headers, values[r]);
    if (lead) out.push(lead);
  }
  return out;
}

function push_(leads) {
  var props = PropertiesService.getScriptProperties();
  var url = props.getProperty('WORKFORCE_URL'), token = props.getProperty('CRON_TOKEN');
  if (!url || !token) throw new Error('Set WORKFORCE_URL and CRON_TOKEN in Script properties');
  var totals = { added: 0, updated: 0, suppressed: 0, already_in_crm: 0, rejected: 0 };
  for (var i = 0; i < leads.length; i += BATCH) {
    var res = UrlFetchApp.fetch(url + '/intake/leads', {
      method: 'post', contentType: 'application/json', muteHttpExceptions: true,
      headers: { 'X-Cron-Token': token },
      payload: JSON.stringify({ source: 'daily-sheet-feed', leads: leads.slice(i, i + BATCH) })
    });
    if (res.getResponseCode() !== 200) {
      throw new Error('Workforce returned ' + res.getResponseCode() + ': ' + res.getContentText().slice(0, 300));
    }
    var body = JSON.parse(res.getContentText());
    totals.added += body.added; totals.updated += body.updated; totals.suppressed += body.suppressed;
    totals.already_in_crm += body.already_in_crm; totals.rejected += (body.rejected || []).length;
  }
  return totals;
}

/** The daily job. Safe to run by hand; re-runs only update what's already staged. */
function syncLeadsToWorkforce() {
  var all = [], errors = [];
  SOURCES.forEach(function (src) {
    try { all = all.concat(readSource_(src)); } catch (e) { errors.push(src.label + ': ' + e.message); }
  });
  var totals = push_(all);
  console.log(JSON.stringify({ read: all.length, totals: totals, sheet_errors: errors }));
  return totals;
}

function installDailyTrigger() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'syncLeadsToWorkforce') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('syncLeadsToWorkforce').timeBased().everyDays(1).atHour(7)
    .inTimezone('Europe/Rome').create();
}

if (typeof module !== 'undefined') {
  module.exports = { toLead_: toLead_, firstEmail_: firstEmail_, firstPhone_: firstPhone_,
                     nameFrom_: nameFrom_, SOURCES: SOURCES };
}
