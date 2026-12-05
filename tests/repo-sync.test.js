const assert = require("node:assert/strict");
const test = require("node:test");
const handler = require("../vercel-telegram/api/repo-sync.js");

function makeResponse() {
  return {
    statusCode: 200,
    headers: {},
    body: null,
    setHeader(name, value) {
      this.headers[name.toLowerCase()] = value;
    },
    status(code) {
      this.statusCode = code;
      return this;
    },
    json(payload) {
      this.body = payload;
      return this;
    },
    send(payload) {
      this.body = payload;
      return this;
    }
  };
}

test("repo-sync GET/POST/DELETE proxies GitHub Contents API with no-store and optional PIN", async () => {
  const originalEnv = { ...process.env };
  const repoFiles = {
    "skills_agen.json": {
      sha: "sha-skills-1",
      content: Buffer.from(JSON.stringify({ nara: { nama_skill: "Default", daftar_file: [] } })).toString("base64")
    },
    "config/voice_settings.json": {
      sha: "sha-voice-1",
      content: Buffer.from(JSON.stringify({ active: false, nama_sampel: "Default", sample_path: "" })).toString("base64")
    }
  };

  process.env.GH_SYNC_TOKEN = "sync-pat";
  process.env.GH_OWNER = "Rayzen1910";
  process.env.GH_REPO = "Kantor-AI";
  process.env.GH_BRANCH = "main";
  delete process.env.DASHBOARD_PIN;

  global.fetch = async (url, options = {}) => {
    const target = String(url);
    const filePath = decodeURIComponent(target.split("/contents/")[1].split("?")[0]);
    const method = (options.method || "GET").toUpperCase();
    if (method === "GET") {
      if (!repoFiles[filePath]) {
        return { ok: false, status: 404, async json() { return { message: "Not Found" }; } };
      }
      return {
        ok: true,
        status: 200,
        async json() { return repoFiles[filePath]; }
      };
    }
    if (method === "PUT") {
      const body = JSON.parse(options.body);
      repoFiles[filePath] = { sha: `sha-${Date.now()}`, content: body.content };
      return { ok: true, status: 200, async json() { return { content: { sha: repoFiles[filePath].sha } }; } };
    }
    if (method === "DELETE") {
      delete repoFiles[filePath];
      return { ok: true, status: 200, async json() { return { deleted: true }; } };
    }
    throw new Error(`Unexpected fetch: ${method} ${target}`);
  };

  try {
    // 1. GET returns skills & voice with Cache-Control: no-store
    const getRes = makeResponse();
    await handler({ method: "GET", query: {} }, getRes);
    assert.equal(getRes.statusCode, 200);
    assert.match(getRes.headers["cache-control"], /no-store/);
    assert.equal(getRes.body.ok, true);
    assert.equal(getRes.body.skills.nara.nama_skill, "Default");

    // 2. POST save_skill writes skill files & skills_agen.json
    const saveRes = makeResponse();
    await handler({
      method: "POST",
      headers: {},
      body: {
        action: "save_skill",
        agent: "nara",
        skill: {
          nama_skill: "Riset Pro",
          deskripsi: "Skill riset",
          instruksi_lengkap: "--- SKILL.md ---\nFokus fakta valid.",
          daftar_file: ["SKILL.md"]
        },
        files: [{ path: "SKILL.md", text: "Fokus fakta valid." }]
      }
    }, saveRes);
    assert.equal(saveRes.statusCode, 200);
    assert.equal(saveRes.body.skills.nara.nama_skill, "Riset Pro");
    assert.ok(repoFiles["skills/nara/SKILL.md"]);

    // 3. POST upload_voice saves audio & voice_settings.json
    const voiceRes = makeResponse();
    await handler({
      method: "POST",
      headers: {},
      body: {
        action: "upload_voice",
        fileName: "suara_bos.mp3",
        audioBase64: Buffer.from("fake-mp3-data").toString("base64")
      }
    }, voiceRes);
    assert.equal(voiceRes.statusCode, 200);
    assert.equal(voiceRes.body.voice.active, true);
    assert.equal(voiceRes.body.voice.sample_path, "assets/voice_sample.mp3");

    // 4. GET voice_audio streams audio bytes
    const audioRes = makeResponse();
    await handler({ method: "GET", query: { action: "voice_audio", path: "assets/voice_sample.mp3" } }, audioRes);
    assert.equal(audioRes.statusCode, 200);
    assert.equal(audioRes.headers["content-type"], "audio/mpeg");
    assert.equal(audioRes.body.toString(), "fake-mp3-data");

    // 5. Optional DASHBOARD_PIN rejects unauthorized writes and allows matching PIN
    process.env.DASHBOARD_PIN = "1234";
    const deniedRes = makeResponse();
    await handler({ method: "DELETE", headers: {}, query: { action: "reset_voice" }, body: {} }, deniedRes);
    assert.equal(deniedRes.statusCode, 401);

    const resetVoiceRes = makeResponse();
    await handler({
      method: "DELETE",
      headers: { "x-dashboard-pin": "1234" },
      query: { action: "reset_voice" },
      body: {}
    }, resetVoiceRes);
    assert.equal(resetVoiceRes.statusCode, 200);
    assert.equal(resetVoiceRes.body.voice.active, false);
    assert.equal(repoFiles["assets/voice_sample.mp3"], undefined);
  } finally {
    process.env = originalEnv;
    delete global.fetch;
  }
});
