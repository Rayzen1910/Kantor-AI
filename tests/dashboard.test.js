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

test("agent skill controls use JSZip and the GitHub Contents API without persisting PATs", () => {
  assert.match(dashboard, /jszip\/3\.10\.1\/jszip\.min\.js/);
  assert.match(dashboard, /skills_agen\.json/);
  assert.match(dashboard, /Upload Skill \(\.zip\)/);
  assert.match(dashboard, /Lihat \/ Edit Instruksi/);
  assert.match(dashboard, /Reset Default/);
  assert.match(dashboard, /Download Template Skill \(\.zip\)/);
  assert.match(dashboard, /api\.github\.com\/repos\/Rayzen1910\/Kantor-AI\/contents/);
  assert.match(dashboard, /github-token/);
  assert.doesNotMatch(dashboard, /localStorage/);
});

test("isometric office provides eight interactive workstations and avatars", () => {
  assert.equal((dashboard.match(/class="office-station" data-agent-target=/g) || []).length, 8);
  assert.equal((dashboard.match(/class="office-avatar" data-avatar=/g) || []).length, 8);
  assert.match(dashboard, /data-status="BEKERJA"/);
  assert.match(dashboard, /function renderOfficeMap\(\)/);
  assert.match(dashboard, /function selectAgent\(name\)/);
  assert.match(dashboard, /function bukaDetailAgen\(agentId\)/);
  assert.match(dashboard, /scrollIntoView\(\{\s*behavior:\s*"smooth",\s*block:\s*"start"\s*\}\)/);
  assert.match(dashboard, /\.office-avatar\.is-selected \.avatar-ring/);
  assert.match(dashboard, /clear-agent-selection/);
  assert.match(dashboard, /addEventListener\("keydown"/);
});

test("agent detail tabs show all five profile sections and skill actions", () => {
  assert.equal((dashboard.match(/data-agent-tab="/g) || []).length, 8);
  assert.match(dashboard, /SEDANG MENGERJAKAN:/);
  assert.match(dashboard, /Sedang istirahat di Lounge \(Tidak ada tugas aktif\)/);
  assert.match(dashboard, /Deskripsi Tugas Utama \(Jobdesc\)/);
  assert.match(dashboard, /Skill \.zip Terpasang/);
  assert.match(dashboard, /Download Template \(\.zip\)/);
  assert.match(dashboard, /Edit Instruksi Cepat/);
  assert.match(dashboard, /Reset ke Default/);
  assert.match(dashboard, /Log Aktivitas · /);
});

test("lounge status, legend contrast, and idle overview stay clear", () => {
  assert.match(dashboard, /LOUNGE · Area rehat agen/);
  assert.match(dashboard, /Klik avatar untuk detail/);
  assert.match(dashboard, /#22C55E/i);
  assert.match(dashboard, /#38BDF8/i);
  assert.match(dashboard, /status === "SELESAI" \? "SELESAI" : "IDLE"/);
  assert.match(dashboard, /"Tidak ada pipeline aktif"/);
});

test("idle lounge avatars retain safe padding inside the lounge polygon", () => {
  const polygonMatch = dashboard.match(/class="lounge-zone" points="([^"]+)"/);
  const positionsMatch = dashboard.match(/const LOUNGE_POSITIONS = \{([\s\S]*?)\n    \};/);
  assert.ok(polygonMatch);
  assert.ok(positionsMatch);
  const polygon = polygonMatch[1].split(/\s+/).map((point) => point.split(",").map(Number));
  const positions = [...positionsMatch[1].matchAll(/(\w+): \[(\d+), (\d+)\]/g)];
  assert.equal(positions.length, 8);
  const coordinates = Object.fromEntries(positions.map(([, name, x, y]) =>
    [name, [Number(x), Number(y)]]));
  const lowerBadgeGap = (lowerName, upperName) =>
    coordinates[lowerName][1] - 58 * 0.78 - coordinates[upperName][1] - 34 * 0.78;
  assert.ok(lowerBadgeGap("Arka", "Nara") >= 32);
  assert.ok(lowerBadgeGap("Dira", "Bima") >= 32);

  const contains = ([x, y]) => polygon.reduce((inside, [x1, y1], index) => {
    const [x2, y2] = polygon[(index + 1) % polygon.length];
    const crosses = (y1 > y) !== (y2 > y)
      && x < ((x2 - x1) * (y - y1)) / (y2 - y1) + x1;
    return crosses ? !inside : inside;
  }, false);
  const edgeDistance = ([x, y], [x1, y1], [x2, y2]) => {
    const dx = x2 - x1;
    const dy = y2 - y1;
    const fraction = Math.max(0, Math.min(1, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)));
    return Math.hypot(x - (x1 + fraction * dx), y - (y1 + fraction * dy));
  };

  for (const [, , xText, yText] of positions) {
    const x = Number(xText);
    const y = Number(yText);
    const box = [
      [x - 34 * 0.78, y - 58 * 0.78],
      [x + 34 * 0.78, y - 58 * 0.78],
      [x - 34 * 0.78, y + 34 * 0.78],
      [x + 34 * 0.78, y + 34 * 0.78]
    ];
    for (const corner of box) {
      assert.ok(contains(corner), `avatar at ${x},${y} extends outside the lounge`);
      const clearance = Math.min(...polygon.map((point, index) =>
        edgeDistance(corner, point, polygon[(index + 1) % polygon.length])));
      assert.ok(clearance >= 29, `avatar at ${x},${y} has only ${clearance.toFixed(1)} units of clearance`);
    }
  }
});

test("skill UI displays feedback in detail tab and modal and supports .zip/.md", () => {
  assert.match(dashboard, /id="detail-skill-message"/);
  assert.match(dashboard, /id="dialog-skill-message"/);
  assert.match(dashboard, /accept="\.zip,\.md,\.txt,\.json/);
  assert.match(dashboard, /function requireGithubToken\(\)/);
  assert.match(dashboard, /lastSkillWriteAt/);
  assert.match(dashboard, /endsWith\("\/skill\.md"\)/);
  assert.match(dashboard, /ref=main&t=/);
  assert.match(dashboard, /"Cache-Control": "no-cache"/);
});

test("stale polling response does not overwrite recently saved skill state", () => {
  const fnMatch = dashboard.match(/function mergeFetchedSkills\([\s\S]*?\n    \}/);
  assert.ok(fnMatch, "mergeFetchedSkills helper exists");
  const context = { lastSkillWriteAt: 100000 };
  vm.runInNewContext(fnMatch[0], context);

  const localSkills = {
    nara: { nama_skill: "Riset Pro", updated_at: "2026-12-05T12:00:00.000Z" }
  };
  const staleRemote = {
    nara: { nama_skill: "Default", updated_at: "2026-12-05T11:00:00.000Z" },
    bima: { nama_skill: "Script Pro", updated_at: "2026-12-05T11:30:00.000Z" }
  };

  // Within 6-minute CDN cache window: stale nara must NOT overwrite localSkills.nara
  const merged = context.mergeFetchedSkills(localSkills, staleRemote, 100000 + 30000);
  assert.equal(merged.nara.nama_skill, "Riset Pro");
  assert.equal(merged.bima.nama_skill, "Script Pro");

  // Newer remote timestamp DOES update nara
  const newerRemote = {
    nara: { nama_skill: "Riset V2", updated_at: "2026-12-05T12:05:00.000Z" }
  };
  const updated = context.mergeFetchedSkills(localSkills, newerRemote, 100000 + 30000);
  assert.equal(updated.nara.nama_skill, "Riset V2");
});

test("Raka card and detail tab render voice sample controls with cache guard", () => {
  assert.match(dashboard, /config\/voice_settings\.json/);
  assert.match(dashboard, /assets\/voice_sample/);
  assert.match(dashboard, /Sampel Suara VO/);
  assert.match(dashboard, /Upload Sampel Suara/);
  assert.match(dashboard, /Reset Suara Default/);
  assert.match(dashboard, /id="voice-file-input"/);
  assert.match(dashboard, /audio\.className = "voice-player"/);
  assert.match(dashboard, /audio\.controls = true/);

  const fnMatch = dashboard.match(/function mergeFetchedVoiceSettings\([\s\S]*?\n    \}/);
  assert.ok(fnMatch, "mergeFetchedVoiceSettings helper exists");
  const context = { lastVoiceWriteAt: 200000 };
  vm.runInNewContext(fnMatch[0], context);

  const localVoice = { active: true, nama_sampel: "voice_sample.mp3", updated_at: "2026-12-05T12:10:00.000Z" };
  const staleRemote = { active: false, nama_sampel: "Default", updated_at: "2026-12-05T12:00:00.000Z" };
  const kept = context.mergeFetchedVoiceSettings(localVoice, staleRemote, 200000 + 30000);
  assert.equal(kept.nama_sampel, "voice_sample.mp3");
});
