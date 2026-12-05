const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const dashboard = readFileSync(path.join(__dirname, "..", "index.html"), "utf8");

test("dashboard is lightweight and has no browser-stored GitHub token", () => {
  assert.doesNotMatch(dashboard, /three\.js|<canvas\b|localStorage|github_pat_/i);
  assert.match(dashboard, /setInterval\(\(\) => \{[\s\S]*?10000\)/);
  for (const file of [
    "status_kantor.json",
    "kuota_harian.json",
    "pending_upload.json",
    "jadwal_upload.json",
    "riwayat_topik.json",
    "style_referensi.json"
  ]) {
    assert.ok(dashboard.includes(file), `missing dashboard source ${file}`);
  }
});

test("dashboard inline script parses", () => {
  const script = dashboard.match(/<script>([\s\S]*?)<\/script>/i);
  assert.ok(script, "inline dashboard script exists");
  assert.doesNotThrow(() => new vm.Script(script[1]));
});

test("isometric office provides eight interactive workstations and avatars", () => {
  assert.equal((dashboard.match(/class="office-station" data-agent-target=/g) || []).length, 8);
  assert.equal((dashboard.match(/class="office-avatar" data-avatar=/g) || []).length, 8);
  assert.match(dashboard, /data-status="BEKERJA"/);
  assert.match(dashboard, /function renderOfficeMap\(\)/);
  assert.match(dashboard, /function selectAgent\(name\)/);
  assert.match(dashboard, /clear-agent-selection/);
  assert.match(dashboard, /addEventListener\("keydown"/);
});
