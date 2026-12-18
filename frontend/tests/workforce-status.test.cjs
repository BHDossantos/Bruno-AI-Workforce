const { readFileSync } = require("node:fs");
const assert = require("node:assert/strict");
const { test } = require("node:test");
const vm = require("node:vm");
const path = require("node:path");

const page = readFileSync(path.join(__dirname, "../app/workforce/page.tsx"), "utf8");
const logic = page.match(/function workforceSettingsCopy[\s\S]+?(?=type Map)/)?.[0];
assert.ok(logic);
const { workforceSettingsCopy, toggleState } = vm.runInNewContext(
  logic.replace("w?: WaitsForYou", "w").replace("value?: boolean", "value") +
  "({ workforceSettingsCopy, toggleState })"
);

test("emergency stop takes precedence and an absent settings snapshot stays unknown", () => {
  assert.equal(workforceSettingsCopy(), "Automation settings unavailable.");
  assert.equal(workforceSettingsCopy({ mode: "auto" }), "Emergency Stop status unavailable.");
  assert.equal(workforceSettingsCopy({ mode: "auto", autopilot: true, paused: true }), "Emergency Stop is on.");
});

test("global mode and the independent outreach switch are reported separately", () => {
  assert.equal(workforceSettingsCopy({ mode: "semi", autopilot: true, paused: false }), "Control mode: Semi-automatic.");
  assert.equal(workforceSettingsCopy({ mode: "auto", autopilot: false, paused: false }), "Control mode: Automatic.");
  assert.equal(workforceSettingsCopy({ mode: "manual", paused: false }), "Control mode: Manual.");
  assert.equal(workforceSettingsCopy({ mode: "legacy", paused: false }), "Control mode unavailable.");
  assert.equal(toggleState(true), "on");
  assert.equal(toggleState(false), "off");
  assert.equal(toggleState(), "unknown");
  assert.match(page, /outreach autopilot \{toggleState\(w\?\.autopilot\)\}/);
});

test("configuration is not shown as live execution", () => {
  assert.match(page, /departments enabled/);
  assert.match(page, /d\.active \? "enabled" : "not enabled"/);
  assert.doesNotMatch(page, /on-task now|Full autopilot|Nothing sends without/);
});
