// node --test scripts/lead-feed/feed.test.js  (synthetic rows only)
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ctx = { module: { exports: {} }, console };
vm.runInNewContext(fs.readFileSync(path.join(__dirname, 'Code.gs'), 'utf8'), ctx);
const { toLead_, SOURCES } = ctx.module.exports;
const src = (label) => SOURCES.find((s) => s.label.startsWith(label));
const H = (...h) => h.map((x) => x.toLowerCase());

test('command center row splits address and routes insurance vs bnb', () => {
  const headers = H('Date', 'Company', 'Vertical', 'Decision Maker & URL', 'Signal / Gap', 'Proof URL', 'Status');
  const row = ['2026-11-26', 'Test Bakery, Inc. (d/b/a Test) — 1 Main St, Boston, MA 02122',
    'MA Commercial Insurance — Restaurant', 'Jane Roe (owner) — EMAIL: hello@test.example — Tel (617) 555-0100',
    'New license', 'https://example.test/notice', 'Ready for Bruno'];
  const lead = toLead_(src('Command Center'), headers, row);
  assert.equal(lead.business, 'insurance');
  assert.equal(lead.company, 'Test Bakery, Inc.');
  assert.equal(lead.address, '1 Main St, Boston, MA 02122');
  assert.equal(lead.email, 'hello@test.example');
  assert.equal(lead.phone, '(617) 555-0100');
  assert.equal(lead.name, 'Jane Roe');
  assert.equal(lead.do_not_contact, false);
  row[2] = 'SaaS / AI';
  assert.equal(toLead_(src('Command Center'), headers, row).business, 'bnb');
});

test('held rows are skipped, opt-outs are kept as do-not-contact', () => {
  const s = src('Lovera');
  const headers = H('id', 'status', 'prospect', 'person', 'contact_route');
  assert.equal(toLead_(s, headers, ['L1', 'hold_wrong_segment - do not send', 'X', 'Y', 'a@b.example']), null);
  const out = toLead_(s, headers, ['L2', 'replied: no thanks', 'X', 'Y', 'a@b.example']);
  assert.equal(out.do_not_contact, true);
});

test('italian numbers get +39 and do_not_mail column flags dnc', () => {
  const sm = toLead_(src('SavoryMind'), H('empresa', 'canal_oficial', 'status'),
    ['Trattoria Test', 'Tel. 06 580 0000 · www.test.example', 'Bozza']);
  assert.equal(sm.phone, '+39 06 580 0000');
  const th = toLead_(src('Thrust Contractor'), H('email', 'business_name', 'do_not_mail', 'city', 'state'),
    ['x@y.example', 'Test Framing', 'yes', 'Boston', 'MA']);
  assert.equal(th.do_not_contact, true);
  assert.equal(th.address, 'Boston, MA');
});

test('a do-not-mail note (not just "yes") blocks the lead', () => {
  const s = src('Thrust Contractor');
  const h = H('email', 'business_name', 'do_not_mail');
  assert.equal(toLead_(s, h, ['a@b.example', 'X', 'DO NOT MAIL - hard bounce 2026-09-17']).do_not_contact, true);
  assert.equal(toLead_(s, h, ['a@b.example', 'X', 'VERIFY - dots stripped on send']).do_not_contact, false);
  assert.equal(toLead_(s, h, ['a@b.example', 'X', '']).do_not_contact, false);
});
