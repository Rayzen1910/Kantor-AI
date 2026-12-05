const assert = require("node:assert/strict");
const test = require("node:test");
const handler = require("../vercel-telegram/api/telegram.js");

function makeResponse() {
  return {
    statusCode: 200,
    body: "",
    status(code) {
      this.statusCode = code;
      return this;
    },
    send(body) {
      this.body = body;
      return this;
    }
  };
}

function githubFileResponse(data) {
  return {
    ok: true,
    status: 200,
    json: async () => ({
      content: Buffer.from(JSON.stringify(data)).toString("base64"),
      sha: "file-sha"
    })
  };
}

test("video reference, video upload, production, and status routes", async () => {
  const originalEnv = { ...process.env };
  const dispatchedEvents = [];
  const telegramMessages = [];
  let office = {
    status_sistem: "IDLE",
    batch_aktif: { tahap: "IDLE" },
    statistik: { waiting_approval: 0 },
    logs: []
  };
  Object.assign(process.env, {
    BOT_TOKEN: "bot-token",
    ALLOWED_USER_ID: "777",
    TELEGRAM_WEBHOOK_SECRET: "webhook-secret",
    GH_OWNER: "owner",
    GH_REPO: "repo",
    GH_PAT: "gh-token",
    GH_BRANCH: "main"
  });

  global.fetch = async (url, options = {}) => {
    if (url.endsWith("/dispatches")) {
      dispatchedEvents.push(JSON.parse(options.body));
      return { ok: true, status: 204 };
    }
    if (url.includes("/contents/kuota_harian.json")) {
      return githubFileResponse({ date: "2000-01-01", count: 1 });
    }
    if (url.includes("/contents/pending_upload.json")) {
      return githubFileResponse({ judul: "Video terbaru" });
    }
    if (url.includes("/contents/jadwal_upload.json")) {
      return githubFileResponse({
        uploads: [{ status: "scheduled", publish_at: "2026-12-06T09:00:00+07:00" }]
      });
    }
    if (url.includes("/contents/status_kantor.json") && options.method === "PUT") {
      office = JSON.parse(Buffer.from(JSON.parse(options.body).content, "base64").toString("utf8"));
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    if (url.includes("/contents/status_kantor.json")) {
      return githubFileResponse(office);
    }
    if (url.endsWith("/sendMessage")) {
      telegramMessages.push(JSON.parse(options.body));
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    throw new Error(`Unexpected webhook fetch: ${url}`);
  };

  async function sendUpdate(updateId, message) {
    const response = makeResponse();
    await handler(
      {
        method: "POST",
        headers: { "x-telegram-bot-api-secret-token": "webhook-secret" },
        body: { update_id: updateId, message }
      },
      response
    );
    assert.equal(response.statusCode, 200);
  }

  try {
    const baseMessage = { chat: { id: 12 }, from: { id: 777, is_bot: false } };
    await sendUpdate(1, {
      ...baseMessage,
      video: { file_id: "reference-id" },
      caption: "/set_referensi"
    });
    await sendUpdate(2, {
      ...baseMessage,
      document: {
        file_id: "skill-file-id",
        file_name: "custom-kirana.zip",
        mime_type: "application/zip"
      },
      caption: "/set_skill kirana"
    });
    await sendUpdate(3, {
      ...baseMessage,
      video: { file_id: "upload-id" },
      caption: "Custom title"
    });
    await sendUpdate(4, { ...baseMessage, text: "/buat_video planet" });
    await sendUpdate(5, { ...baseMessage, text: "/status" });

    assert.deepEqual(
      dispatchedEvents.map((event) => event.event_type),
      ["analyze_ref", "set_skill", "upload_youtube", "buat_video"]
    );
    assert.equal(dispatchedEvents[0].client_payload.file_id, "reference-id");
    assert.equal(dispatchedEvents[1].client_payload.agent_name, "kirana");
    assert.equal(dispatchedEvents[1].client_payload.file_id, "skill-file-id");
    assert.equal(dispatchedEvents[1].client_payload.file_name, "custom-kirana.zip");
    assert.equal(dispatchedEvents[2].client_payload.custom_title, "Custom title");
    assert.match(telegramMessages.at(-1).text, /Kuota produksi: 0\/2/);
    assert.match(telegramMessages.at(-1).text, /Tayang berikutnya/);
  } finally {
    process.env = originalEnv;
    delete global.fetch;
  }
});

test("approval command dispatches only the current pending request", async () => {
  const originalEnv = { ...process.env };
  const dispatchedEvents = [];
  const telegramMessages = [];
  let office = { status_sistem: "IDLE", logs: [] };
  Object.assign(process.env, {
    BOT_TOKEN: "bot-token",
    ALLOWED_USER_ID: "777",
    TELEGRAM_WEBHOOK_SECRET: "webhook-secret",
    GH_OWNER: "owner",
    GH_REPO: "repo",
    GH_PAT: "gh-token",
    GH_BRANCH: "main"
  });
  global.fetch = async (url, options = {}) => {
    if (url.endsWith("/dispatches")) {
      dispatchedEvents.push(JSON.parse(options.body));
      return { ok: true, status: 204 };
    }
    if (url.includes("/contents/pending_upload.json")) {
      return githubFileResponse({
        status: "WAITING_APPROVAL",
        request_id: "request-123",
        telegram_file_id: "telegram-file-123",
        judul: "Video uji"
      });
    }
    if (url.includes("/contents/status_kantor.json") && options.method === "PUT") {
      office = JSON.parse(Buffer.from(JSON.parse(options.body).content, "base64").toString("utf8"));
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    if (url.includes("/contents/status_kantor.json")) return githubFileResponse(office);
    if (url.endsWith("/sendMessage")) {
      telegramMessages.push(JSON.parse(options.body));
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    throw new Error(`Unexpected webhook fetch: ${url}`);
  };

  try {
    const response = makeResponse();
    await handler(
      {
        method: "POST",
        headers: { "x-telegram-bot-api-secret-token": "webhook-secret" },
        body: {
          update_id: 50,
          message: { chat: { id: 12 }, from: { id: 777 }, text: "/approve" }
        }
      },
      response
    );
    assert.equal(response.statusCode, 200);
    assert.equal(dispatchedEvents.length, 1);
    assert.equal(dispatchedEvents[0].event_type, "approve_yt");
    assert.equal(dispatchedEvents[0].client_payload.request_id, "request-123");
    assert.match(telegramMessages[0].text, /GitHub Actions akan menjadwalkannya/);
  } finally {
    process.env = originalEnv;
    delete global.fetch;
  }
});

test("reject callback marks the pending video rejected and updates office status", async () => {
  const originalEnv = { ...process.env };
  let pending = {
    status: "WAITING_APPROVAL",
    request_id: "request-123",
    telegram_file_id: "telegram-file-123",
    judul: "Video uji",
    seri: "KENAPA?"
  };
  let office = { status_sistem: "IDLE", statistik: { waiting_approval: 1 }, logs: [] };
  const telegramMessages = [];
  Object.assign(process.env, {
    BOT_TOKEN: "bot-token",
    ALLOWED_USER_ID: "777",
    TELEGRAM_WEBHOOK_SECRET: "webhook-secret",
    GH_OWNER: "owner",
    GH_REPO: "repo",
    GH_PAT: "gh-token",
    GH_BRANCH: "main"
  });
  global.fetch = async (url, options = {}) => {
    if (url.includes("/contents/pending_upload.json") && options.method === "PUT") {
      pending = JSON.parse(Buffer.from(JSON.parse(options.body).content, "base64").toString("utf8"));
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    if (url.includes("/contents/pending_upload.json")) return githubFileResponse(pending);
    if (url.includes("/contents/status_kantor.json") && options.method === "PUT") {
      office = JSON.parse(Buffer.from(JSON.parse(options.body).content, "base64").toString("utf8"));
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    if (url.includes("/contents/status_kantor.json")) return githubFileResponse(office);
    if (url.endsWith("/answerCallbackQuery")) {
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    if (url.endsWith("/sendMessage")) {
      telegramMessages.push(JSON.parse(options.body));
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    throw new Error(`Unexpected webhook fetch: ${url}`);
  };

  try {
    const response = makeResponse();
    await handler(
      {
        method: "POST",
        headers: { "x-telegram-bot-api-secret-token": "webhook-secret" },
        body: {
          update_id: 51,
          callback_query: {
            id: "callback-1",
            from: { id: 777, is_bot: false },
            data: "reject_video:request-123",
            message: { chat: { id: 12 } }
          }
        }
      },
      response
    );
    assert.equal(response.statusCode, 200);
    assert.equal(pending.status, "REJECTED");
    assert.equal(office.statistik.waiting_approval, 0);
    assert.equal(office.batch_aktif.tahap, "REJECTED");
    assert.match(telegramMessages[0].text, /Video ditolak/);
  } finally {
    process.env = originalEnv;
    delete global.fetch;
  }
});

test("voice sample (/set_suara) and scrapbook image (/set_referensi) routes", async () => {
  const originalEnv = { ...process.env };
  const dispatchedEvents = [];
  const telegramMessages = [];
  let office = { status_sistem: "IDLE", logs: [] };
  Object.assign(process.env, {
    BOT_TOKEN: "bot-token",
    ALLOWED_USER_ID: "777",
    TELEGRAM_WEBHOOK_SECRET: "webhook-secret",
    GH_OWNER: "owner",
    GH_REPO: "repo",
    GH_PAT: "gh-token",
    GH_BRANCH: "main"
  });
  global.fetch = async (url, options = {}) => {
    if (url.endsWith("/dispatches")) {
      dispatchedEvents.push(JSON.parse(options.body));
      return { ok: true, status: 204 };
    }
    if (url.includes("/contents/status_kantor.json") && options.method === "PUT") {
      office = JSON.parse(Buffer.from(JSON.parse(options.body).content, "base64").toString("utf8"));
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    if (url.includes("/contents/status_kantor.json")) return githubFileResponse(office);
    if (url.endsWith("/sendMessage")) {
      telegramMessages.push(JSON.parse(options.body));
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    throw new Error(`Unexpected webhook fetch: ${url}`);
  };

  async function sendUpdate(updateId, message) {
    const response = makeResponse();
    await handler(
      {
        method: "POST",
        headers: { "x-telegram-bot-api-secret-token": "webhook-secret" },
        body: { update_id: updateId, message }
      },
      response
    );
    assert.equal(response.statusCode, 200);
  }

  try {
    const baseMessage = { chat: { id: 12 }, from: { id: 777, is_bot: false } };
    await sendUpdate(60, {
      ...baseMessage,
      voice: { file_id: "voice-sample-id", mime_type: "audio/ogg" },
      caption: "/set_suara"
    });
    assert.equal(dispatchedEvents[0].event_type, "set_suara");
    assert.equal(dispatchedEvents[0].client_payload.file_id, "voice-sample-id");

    await sendUpdate(61, {
      ...baseMessage,
      photo: [
        { file_id: "photo-small" },
        { file_id: "photo-large" }
      ],
      caption: "/set_referensi"
    });
    assert.equal(dispatchedEvents[1].event_type, "analyze_ref");
    assert.equal(dispatchedEvents[1].client_payload.file_id, "photo-large");
    assert.equal(dispatchedEvents[1].client_payload.media_type, "image");

    await sendUpdate(62, {
      ...baseMessage,
      text: "/set_suara"
    });
    assert.match(telegramMessages[telegramMessages.length - 1].text, /Kirim audio\/voice note/);

    await sendUpdate(63, {
      ...baseMessage,
      text: "/set_suara",
      reply_to_message: {
        audio: { file_id: "reply-audio-id", file_name: "sample.mp3", mime_type: "audio/mpeg" }
      }
    });
    assert.equal(dispatchedEvents[2].event_type, "set_suara");
    assert.equal(dispatchedEvents[2].client_payload.file_id, "reply-audio-id");
  } finally {
    process.env = originalEnv;
    delete global.fetch;
  }
});

test("4-bot group relay (/gas), direct reply to Bima, gas_render callback, and update_id dedup", async () => {
  const originalEnv = { ...process.env };
  const dispatchedEvents = [];
  const telegramMessages = [];
  const chatActions = [];
  let office = { status_sistem: "IDLE", batch_aktif: {}, agen: {}, logs: [], processed_update_ids: [] };
  Object.assign(process.env, {
    NODE_ENV: "test",
    TELEGRAM_BOT_TOKEN_NARA: "tok-nara",
    TELEGRAM_BOT_TOKEN_BIMA: "tok-bima",
    TELEGRAM_BOT_TOKEN_KIRANA: "tok-kirana",
    TELEGRAM_BOT_TOKEN_RAKA: "tok-raka",
    ALLOWED_USER_ID: "777",
    TELEGRAM_WEBHOOK_SECRET: "webhook-secret",
    GH_OWNER: "owner",
    GH_REPO: "repo",
    GH_PAT: "gh-token",
    GH_BRANCH: "main"
  });
  global.fetch = async (url, options = {}) => {
    if (url.endsWith("/dispatches")) {
      dispatchedEvents.push(JSON.parse(options.body));
      return { ok: true, status: 204 };
    }
    if (url.includes("/contents/status_kantor.json") && options.method === "PUT") {
      office = JSON.parse(Buffer.from(JSON.parse(options.body).content, "base64").toString("utf8"));
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    if (url.includes("/contents/status_kantor.json")) return githubFileResponse(office);
    if (url.endsWith("/sendChatAction")) {
      const botToken = url.match(/\/bot([^/]+)\/sendChatAction/)[1];
      chatActions.push({ botToken, ...JSON.parse(options.body) });
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    if (url.endsWith("/sendMessage")) {
      const botToken = url.match(/\/bot([^/]+)\/sendMessage/)[1];
      telegramMessages.push({ botToken, ...JSON.parse(options.body) });
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    if (url.endsWith("/answerCallbackQuery")) {
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    throw new Error(`Unexpected webhook fetch: ${url}`);
  };

  async function sendPayload(body) {
    const response = makeResponse();
    await handler(
      {
        method: "POST",
        headers: { "x-telegram-bot-api-secret-token": "webhook-secret" },
        body
      },
      response
    );
    assert.equal(response.statusCode, 200);
  }

  try {
    const baseMessage = { chat: { id: 12 }, from: { id: 777, is_bot: false } };
    // 1. Trigger 4-bot relay with natural phrase
    await sendPayload({
      update_id: 80,
      message: { ...baseMessage, text: "Gas bikin episode Kenapa jari keriput pas berenang" }
    });
    assert.equal(telegramMessages.length, 4);
    assert.deepEqual(
      telegramMessages.map((m) => m.botToken),
      ["tok-nara", "tok-bima", "tok-kirana", "tok-raka"]
    );
    assert.deepEqual(
      chatActions.map((a) => a.action),
      ["typing", "typing", "typing", "record_voice"]
    );
    assert.ok(telegramMessages[3].reply_markup.inline_keyboard[0][0].callback_data.startsWith("gas_render:"));
    assert.equal(office.batch_aktif.judul, "Kenapa jari keriput pas berenang");

    // 2. Duplicate update_id 80 must not spam the group
    await sendPayload({
      update_id: 80,
      message: { ...baseMessage, text: "Gas bikin episode Kenapa jari keriput pas berenang" }
    });
    assert.equal(telegramMessages.length, 4);

    // 3. Direct reply to Bima -> only Bima responds
    await sendPayload({
      update_id: 81,
      message: {
        ...baseMessage,
        message_id: 999,
        text: "Bim, ganti bagian awal biar lebih lucu",
        reply_to_message: {
          from: { is_bot: true, username: "Bima_bot" },
          text: "Masuk Nar! Draf naskah beres..."
        }
      }
    });
    assert.equal(telegramMessages.length, 5);
    assert.equal(telegramMessages[4].botToken, "tok-bima");
    assert.equal(telegramMessages[4].reply_to_message_id, 999);
    assert.match(telegramMessages[4].text, /hook/);

    // 4. Click "✅ Gas Render" -> Raka confirms and dispatches buat_video
    await sendPayload({
      update_id: 82,
      callback_query: {
        id: "cb-gas",
        from: { id: 777, is_bot: false },
        data: "gas_render:80",
        message: { chat: { id: 12 } }
      }
    });
    assert.equal(dispatchedEvents.length, 1);
    assert.equal(dispatchedEvents[0].event_type, "buat_video");
    assert.equal(dispatchedEvents[0].client_payload.topik, "Kenapa jari keriput pas berenang");
    assert.equal(telegramMessages[5].botToken, "tok-raka");

    // 5. Fallback to BOT_NARA/BOT_BIMA/BOT_KIRANA/BOT_RAKA env var aliases
    delete process.env.TELEGRAM_BOT_TOKEN_NARA;
    delete process.env.TELEGRAM_BOT_TOKEN_BIMA;
    delete process.env.TELEGRAM_BOT_TOKEN_KIRANA;
    delete process.env.TELEGRAM_BOT_TOKEN_RAKA;
    process.env.BOT_NARA = "secret-nara";
    process.env.BOT_BIMA = "secret-bima";
    process.env.BOT_KIRANA = "secret-kirana";
    process.env.BOT_RAKA = "secret-raka";
    await sendPayload({
      update_id: 83,
      message: { ...baseMessage, text: "/gas Cek token alias" }
    });
    assert.deepEqual(
      telegramMessages.slice(-4).map((m) => m.botToken),
      ["secret-nara", "secret-bima", "secret-kirana", "secret-raka"]
    );
  } finally {
    process.env = originalEnv;
    delete global.fetch;
  }
});

test("webhook analyzes reference video <= 20MB with Gemini, rejects > 20MB, and supports /cek_bot", async () => {
  const originalEnv = { ...process.env };
  const telegramMessages = [];
  const savedFiles = {};
  let geminiCalls = 0;

  process.env.BOT_NARA = "nara-live";
  process.env.BOT_BIMA = "bima-live";
  process.env.BOT_KIRANA = "kirana-live";
  process.env.BOT_RAKA = "";
  process.env.ALLOWED_USER_ID = "777";
  process.env.TELEGRAM_WEBHOOK_SECRET = "secret-token";
  process.env.GH_OWNER = "Rayzen1910";
  process.env.GH_REPO = "Kantor-AI";
  process.env.GH_PAT = "gh-token";
  process.env.GEMINI_API_KEY = "gem-key";

  global.fetch = async (url, options = {}) => {
    const target = String(url);
    const botMatch = target.match(/\/bot([^/]+)\/([a-zA-Z]+)(?:\?|$)/);
    if (botMatch) {
      const [, botToken, method] = botMatch;
      if (method === "sendChatAction") {
        return { ok: true, status: 200, async json() { return { ok: true, result: true }; } };
      }
      if (method === "sendMessage") {
        const body = JSON.parse(options.body);
        telegramMessages.push({ botToken, text: body.text });
        return { ok: true, status: 200, async json() { return { ok: true, result: { message_id: telegramMessages.length } }; } };
      }
      if (method === "getMe") {
        const names = { "nara-live": "Nara_bot", "bima-live": "Bima_bot", "kirana-live": "Kirana_bot" };
        if (names[botToken]) {
          return { ok: true, status: 200, async json() { return { ok: true, result: { username: names[botToken] } }; } };
        }
        return { ok: false, status: 401, async json() { return { ok: false, description: "Unauthorized" }; } };
      }
      if (method === "getFile") {
        return { ok: true, status: 200, async json() { return { ok: true, result: { file_path: "videos/ref.mp4" } }; } };
      }
    }
    if (target.includes("/file/bot") && target.endsWith("videos/ref.mp4")) {
      return { ok: true, status: 200, async arrayBuffer() { return Uint8Array.from([1, 2, 3, 4]).buffer; } };
    }
    if (target.includes("generativelanguage.googleapis.com") && target.includes("generateContent")) {
      geminiCalls += 1;
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            candidates: [{
              content: {
                parts: [{
                  text: JSON.stringify({
                    nama: "Scrapbook Retro",
                    palet: { kertas: "#F5E6CC", gelap: "#1D1E22", kuning: "#FFD54F", merah: "#E53935", grid: "#D7C4A3", putih: "#FFFFFF" },
                    latar: "Kertas bertekstur dengan grid tipis.",
                    cutout: "Cutout stiker dengan outline putih tebal.",
                    tipografi: "Sans-serif bold kuning-putih di tengah bawah.",
                    animasi: "Pop-in elastis dan zoom halus.",
                    transisi: "Whip-pan cepat tiap 2.5 detik.",
                    pacing: "Cepat, 1 ide per frasa.",
                    nuansa_audio: "Whoosh + pop kertas."
                  })
                }]
              }
            }]
          };
        }
      };
    }
    if (url.endsWith("/dispatches")) {
      return { ok: true, status: 204 };
    }
    if (target.includes("/contents/")) {
      const filePath = target.split("/contents/")[1].split("?")[0];
      if (!options.method || options.method === "GET") {
        if (!savedFiles[filePath]) {
          return { ok: false, status: 404, async json() { return { message: "Not Found" }; } };
        }
        return {
          ok: true,
          status: 200,
          async json() {
            return {
              sha: "sha-1",
              content: Buffer.from(JSON.stringify(savedFiles[filePath])).toString("base64")
            };
          }
        };
      }
      if (options.method === "PUT") {
        const body = JSON.parse(options.body);
        savedFiles[filePath] = JSON.parse(Buffer.from(body.content, "base64").toString("utf8"));
        return { ok: true, status: 200, async json() { return { content: { sha: "sha-2" } }; } };
      }
    }
    throw new Error(`Unexpected fetch: ${target}`);
  };

  const sendPayload = async (body) => {
    const res = makeResponse();
    await handler(
      { method: "POST", headers: { "x-telegram-bot-api-secret-token": "secret-token" }, body },
      res
    );
    return res;
  };

  try {
    // 1. Video > 15 MB rejected by Kirana without calling Gemini
    const bigRes = await sendPayload({
      update_id: 90,
      message: {
        message_id: 1,
        from: { id: 777, is_bot: false },
        chat: { id: 12 },
        caption: "/set_referensi",
        video: { file_id: "vid-big", file_size: 16 * 1024 * 1024, mime_type: "video/mp4" }
      }
    });
    assert.equal(bigRes.statusCode, 200);
    assert.equal(geminiCalls, 0);
    assert.equal(telegramMessages[0].botToken, "kirana-live");
    assert.match(telegramMessages[0].text, /15 MB/i);

    // 2. Direct video with caption "/set_referensi" sends instant ack first, then Gemini analysis
    const directRes = await sendPayload({
      update_id: 91,
      message: {
        message_id: 2,
        from: { id: 777, is_bot: false },
        chat: { id: 12 },
        caption: "/set_referensi@Kirana_bot",
        video: { file_id: "vid-ok", file_size: 4 * 1024 * 1024, mime_type: "video/mp4" }
      }
    });
    assert.equal(directRes.statusCode, 200);
    assert.equal(geminiCalls, 1);
    assert.equal(telegramMessages[1].botToken, "kirana-live");
    assert.match(telegramMessages[1].text, /Video referensinya masuk/i);
    assert.equal(savedFiles["config/reference_style.json"].nama, "Scrapbook Retro");
    assert.equal(savedFiles["config/reference_style.json"].palet.kertas, "#F5E6CC");
    assert.equal(telegramMessages[2].botToken, "kirana-live");
    assert.match(telegramMessages[2].text, /#F5E6CC/);

    // 3. Reply /set_referensi to video <= 15 MB triggers same flow
    const replyRes = await sendPayload({
      update_id: 92,
      message: {
        message_id: 3,
        from: { id: 777, is_bot: false },
        chat: { id: 12 },
        text: "/set_referensi",
        reply_to_message: {
          video: { file_id: "vid-ok", file_size: 4 * 1024 * 1024, mime_type: "video/mp4" }
        }
      }
    });
    assert.equal(replyRes.statusCode, 200);
    assert.equal(geminiCalls, 2);

    // 4. Missing GEMINI_API_KEY warns clearly to Telegram group
    delete process.env.GEMINI_API_KEY;
    const noKeyRes = await sendPayload({
      update_id: 93,
      message: {
        message_id: 4,
        from: { id: 777, is_bot: false },
        chat: { id: 12 },
        caption: "/set_referensi",
        video: { file_id: "vid-ok", file_size: 3 * 1024 * 1024, mime_type: "video/mp4" }
      }
    });
    assert.equal(noKeyRes.statusCode, 200);
    assert.match(telegramMessages[telegramMessages.length - 1].text, /GEMINI_API_KEY belum terpasang/i);
    assert.equal(require("../vercel-telegram/api/webhook.js"), handler);

    // 5. /cek_bot reports active vs missing bots and greets from active bots
    const cekStartIndex = telegramMessages.length;
    const cekRes = await sendPayload({
      update_id: 94,
      message: {
        message_id: 5,
        from: { id: 777, is_bot: false },
        chat: { id: 12 },
        text: "/cek_bot"
      }
    });
    assert.equal(cekRes.statusCode, 200);
    const report = telegramMessages[cekStartIndex].text;
    assert.match(report, /@Nara_bot/);
    assert.match(report, /@Bima_bot/);
    assert.match(report, /@Kirana_bot/);
    assert.match(report, /Token belum diatur/);
    assert.deepEqual(
      telegramMessages.slice(cekStartIndex + 1).map((m) => m.botToken),
      ["nara-live", "bima-live", "kirana-live"]
    );
  } finally {
    process.env = originalEnv;
    delete global.fetch;
  }
});
