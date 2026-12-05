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
      content: Buffer.from(JSON.stringify(data)).toString("base64")
    })
  };
}

test("video reference, video upload, production, and status routes", async () => {
  const originalEnv = { ...process.env };
  const dispatchedEvents = [];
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
    if (url.endsWith("/sendMessage")) {
      telegramMessages.push(JSON.parse(options.body));
      return { ok: true, status: 200 };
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
      video: { file_id: "upload-id" },
      caption: "Custom title"
    });
    await sendUpdate(3, { ...baseMessage, text: "/buat_video planet" });
    await sendUpdate(4, { ...baseMessage, text: "/status" });

    assert.deepEqual(
      dispatchedEvents.map((event) => event.event_type),
      ["analyze_ref", "upload_youtube", "buat_video"]
    );
    assert.equal(dispatchedEvents[0].client_payload.file_id, "reference-id");
    assert.equal(dispatchedEvents[1].client_payload.custom_title, "Custom title");
    assert.match(telegramMessages.at(-1).text, /Kuota hari ini: 0\/2/);
    assert.match(telegramMessages.at(-1).text, /Tayang berikutnya/);
  } finally {
    process.env = originalEnv;
    delete global.fetch;
  }
});
