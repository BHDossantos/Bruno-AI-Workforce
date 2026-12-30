// Public pages (sign-in, legal, SMS opt-in) must render without the private
// dashboard chrome: no side menu, top bar or voice assistant.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const ts = require('typescript');
const vm = require('node:vm');
const fs = require('node:fs');

function load(file, requireMap) {
  const exports = {};
  const src = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  vm.runInNewContext(src, { exports, require: (name) => (name in requireMap ? requireMap[name] : require(name)) });
  return exports;
}

const paths = load('lib/publicPaths.ts', {});
const Sidebar = () => null, TopBar = () => null, ApiStatusBanner = () => null, VoiceCommand = () => null;

function chromeFor(pathname) {
  const mod = load('components/AppChrome.tsx', {
    'next/navigation': { usePathname: () => pathname },
    '@/components/Sidebar': { default: Sidebar },
    '@/components/TopBar': { default: TopBar },
    '@/components/ApiStatusBanner': { default: ApiStatusBanner },
    '@/components/VoiceCommand': { default: VoiceCommand },
    '@/lib/publicPaths': paths,
  });
  const tree = mod.default({ children: 'PAGE' });
  const nodes = (t) => (!t || typeof t !== 'object' ? [] : [t, ...[t.props?.children].flat(Infinity).flatMap(nodes)]);
  const types = nodes(tree).map((n) => n.type);
  return { has: (c) => types.includes(c), text: JSON.stringify(tree) };
}

test('opt-in, terms, privacy and data-deletion show no dashboard chrome', () => {
  for (const p of ['/opt-in', '/opt-in/', '/terms', '/privacy', '/data-deletion']) {
    const c = chromeFor(p);
    assert.ok(!c.has(Sidebar) && !c.has(TopBar) && !c.has(VoiceCommand), p);
    assert.ok(!c.has(ApiStatusBanner), `${p} should not show the backend banner`);
    assert.match(c.text, /PAGE/);
  }
});

test('sign-in page keeps only the backend status banner', () => {
  const c = chromeFor('/login');
  assert.ok(c.has(ApiStatusBanner));
  assert.ok(!c.has(Sidebar) && !c.has(TopBar) && !c.has(VoiceCommand));
});

test('dashboard pages keep the full chrome', () => {
  for (const p of ['/', '/crm', '/opt-in-report', '/terms-and-more']) {
    const c = chromeFor(p);
    assert.ok(c.has(Sidebar) && c.has(TopBar) && c.has(ApiStatusBanner) && c.has(VoiceCommand), p);
  }
});

test('isPublicPath handles empty input', () => {
  assert.equal(paths.isPublicPath(null), false);
  assert.equal(paths.isPublicPath(''), false);
  assert.equal(paths.isPublicPath('/'), false);
});
