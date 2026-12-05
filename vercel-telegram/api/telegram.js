const { timingSafeEqual } = require("node:crypto");

const GITHUB_API = "https://api.github.com";
const TELEGRAM_API = "https://api.telegram.org";

function isValidSecret(received, expected) {
  if (!received || !expected) return false;
  const receivedBytes = Buffer.from(received);
  const expectedBytes = Buffer.from(expected);
  return receivedBytes.length === expectedBytes.length
    && timingSafeEqual(receivedBytes, expectedBytes);
}

function getJakartaDate() {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Jakarta",
    year: "numeric",
    month: "2-digit",
    day: "2-digit"
  }).formatToParts(new Date());
  const values = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
  return `${values.year}-${values.month}-${values.day}`;
}

function githubHeaders(token) {
  return {
    Authorization: `Bearer ${token}`,
    Accept: "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28"
  };
}

async function sendTelegramMessage(token, chatId, text) {
  const response = await fetch(`${TELEGRAM_API}/bot${token}/sendMessage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ chat_id: chatId, text })
  });
  if (!response.ok) {
    throw new Error(`Telegram sendMessage failed with HTTP ${response.status}`);
  }
}

async function readQuota(owner, repo, branch, token) {
  const url = `${GITHUB_API}/repos/${owner}/${repo}/contents/kuota_harian.json?ref=${encodeURIComponent(branch)}`;
  const response = await fetch(url, { headers: githubHeaders(token) });
  if (response.status === 404) {
    return { date: getJakartaDate(), count: 0 };
  }
  if (!response.ok) {
    throw new Error(`GitHub quota lookup failed with HTTP ${response.status}`);
  }

  const file = await response.json();
  const data = JSON.parse(Buffer.from(file.content.replace(/\s/g, ""), "base64").toString("utf8"));
  const today = getJakartaDate();
  const count = data.date === today ? data.count : 0;
  if (!Number.isInteger(count) || count < 0) {
    throw new Error("Quota file has an invalid count.");
  }
  return { date: today, count };
}

async function readRepositoryJson(owner, repo, branch, token, fileName) {
  const url = `${GITHUB_API}/repos/${owner}/${repo}/contents/${fileName}?ref=${encodeURIComponent(branch)}`;
  const response = await fetch(url, { headers: githubHeaders(token) });
  if (response.status === 404) return null;
  if (!response.ok) {
    throw new Error(`GitHub ${fileName} lookup failed with HTTP ${response.status}`);
  }
  const file = await response.json();
  return JSON.parse(Buffer.from(file.content.replace(/\s/g, ""), "base64").toString("utf8"));
}

function parseCommand(text) {
  const videoCommand = text.match(/^\/(buat_video|buat)(?:@\w+)?(?:\s+([\s\S]*))?$/i);
  if (videoCommand) {
    return { action: "buat_video", topik: (videoCommand[2] || "").trim() };
  }
  if (/^\/set_referensi(?:@\w+)?(?:\s+[\s\S]*)?$/i.test(text)) {
    return { action: "set_referensi" };
  }
  if (/^\/kuota(?:@\w+)?$/i.test(text)) {
    return { action: "kuota" };
  }
  if (/^\/status(?:@\w+)?$/i.test(text)) {
    return { action: "status" };
  }
  return null;
}

async function dispatchRepositoryEvent(owner, repo, token, eventType, clientPayload) {
  const response = await fetch(
    `${GITHUB_API}/repos/${owner}/${repo}/dispatches`,
    {
      method: "POST",
      headers: {
        ...githubHeaders(token),
        "Content-Type": "application/json"
      },
      body: JSON.stringify({
        event_type: eventType,
        client_payload: clientPayload
      })
    }
  );
  if (!response.ok) {
    throw new Error(`GitHub ${eventType} dispatch failed with HTTP ${response.status}`);
  }
}

module.exports = async function handler(req, res) {
  if (req.method !== "POST") {
    return res.status(405).send("Method Not Allowed");
  }

  const env = process.env;
  const required = [
    "BOT_TOKEN",
    "ALLOWED_USER_ID",
    "TELEGRAM_WEBHOOK_SECRET",
    "GH_OWNER",
    "GH_REPO",
    "GH_PAT"
  ];
  const missing = required.filter((name) => !env[name]);
  if (missing.length) {
    console.error(`Missing Vercel environment variables: ${missing.join(", ")}`);
    return res.status(500).send("Webhook is not configured.");
  }

  if (!isValidSecret(req.headers["x-telegram-bot-api-secret-token"], env.TELEGRAM_WEBHOOK_SECRET)) {
    return res.status(403).send("Forbidden");
  }

  let update;
  try {
    update = typeof req.body === "string" ? JSON.parse(req.body) : req.body;
  } catch {
    return res.status(400).send("Invalid JSON");
  }

  const message = update && update.message;
  const text = message && typeof message.text === "string" ? message.text.trim() : "";
  const chatId = message && message.chat && message.chat.id;
  if (
    !chatId
    || (message.from && message.from.is_bot)
    || String(message.from && message.from.id) !== env.ALLOWED_USER_ID
  ) {
    return res.status(200).send("Ignored");
  }

  const videoDocument = message.document
    && typeof message.document.mime_type === "string"
    && message.document.mime_type.toLowerCase().startsWith("video/")
    ? message.document
    : null;
  const video = message.video || videoDocument;
  const branch = env.GH_BRANCH || "main";

  if (video) {
    if (!video.file_id) {
      return res.status(200).send("Ignored");
    }
    const referenceCommand = parseCommand(
      typeof message.caption === "string" ? message.caption.trim() : ""
    );
    const isReference = referenceCommand && referenceCommand.action === "set_referensi";
    const eventType = isReference ? "analyze_ref" : "upload_youtube";
    let dispatchAccepted = false;
    try {
      await dispatchRepositoryEvent(
        env.GH_OWNER,
        env.GH_REPO,
        env.GH_PAT,
        eventType,
        {
          file_id: video.file_id,
          custom_title: isReference ? "" : (typeof message.caption === "string" ? message.caption : ""),
          update_id: String(update.update_id)
        }
      );
      dispatchAccepted = true;
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        isReference
          ? "Video referensi diterima. Tim sedang menganalisis DNA visualnya."
          : "Video diterima. Sora sedang menjadwalkan upload ke YouTube."
      );
      return res.status(200).send("OK");
    } catch (error) {
      console.error("Telegram video upload dispatch failed:", error);
      try {
        await sendTelegramMessage(
          env.BOT_TOKEN,
          chatId,
          "Video diterima tetapi penjadwalan YouTube mengalami kendala."
        );
      } catch (messageError) {
        console.error("Unable to notify Telegram user:", messageError);
      }
      return res.status(dispatchAccepted ? 200 : 503)
        .send(dispatchAccepted ? "OK" : "Temporary failure");
    }
  }

  if (!text) {
    return res.status(200).send("Ignored");
  }

  const command = parseCommand(text);
  if (!command) {
    return res.status(200).send("Ignored");
  }

  let dispatchAccepted = false;
  try {
    if (command.action === "kuota") {
      const quota = await readQuota(env.GH_OWNER, env.GH_REPO, branch, env.GH_PAT);
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        `Kuota hari ini (${quota.date}, WIB): ${quota.count}/2 video terpakai.`
      );
      return res.status(200).send("OK");
    }

    if (command.action === "status") {
      const [quota, pending, schedule] = await Promise.all([
        readQuota(env.GH_OWNER, env.GH_REPO, branch, env.GH_PAT),
        readRepositoryJson(env.GH_OWNER, env.GH_REPO, branch, env.GH_PAT, "pending_upload.json"),
        readRepositoryJson(env.GH_OWNER, env.GH_REPO, branch, env.GH_PAT, "jadwal_upload.json")
      ]);
      const upcoming = schedule && Array.isArray(schedule.uploads)
        ? schedule.uploads
          .filter((upload) => upload && upload.status === "scheduled" && upload.publish_at)
          .sort((left, right) => new Date(left.publish_at) - new Date(right.publish_at))[0]
        : null;
      const pendingTitle = pending && typeof pending.judul === "string"
        ? pending.judul
        : "belum ada";
      const publishTime = upcoming && upcoming.publish_at
        ? `\nTayang berikutnya: ${upcoming.publish_at} WIB`
        : "\nBelum ada jadwal tayang.";
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        `Status pipeline: render MP4 dan upload Sora otomatis.\nKuota hari ini: ${quota.count}/2.\nProduksi terbaru: ${pendingTitle}${publishTime}`
      );
      return res.status(200).send("OK");
    }

    if (command.action === "set_referensi") {
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        "Kirim video referensi dengan caption /set_referensi agar DNA visualnya dianalisis."
      );
      return res.status(200).send("OK");
    }

    if (command.topik && command.topik.length > 200) {
      await sendTelegramMessage(env.BOT_TOKEN, chatId, "Topik maksimal 200 karakter.");
      return res.status(200).send("OK");
    }

    await dispatchRepositoryEvent(
      env.GH_OWNER,
      env.GH_REPO,
      env.GH_PAT,
      command.action,
      {
        ...command,
        update_id: String(update.update_id)
      }
    );
    dispatchAccepted = true;

    await sendTelegramMessage(
      env.BOT_TOKEN,
      chatId,
      "Perintah diterima. GitHub Actions akan memeriksa kuota lalu mulai produksi."
    );
    return res.status(200).send("OK");
  } catch (error) {
    console.error("Telegram webhook handling failed:", error);
    try {
      await sendTelegramMessage(env.BOT_TOKEN, chatId, "Terjadi kendala saat memproses perintah.");
    } catch (messageError) {
      console.error("Unable to notify Telegram user:", messageError);
    }
    return res.status(dispatchAccepted ? 200 : 503).send(dispatchAccepted ? "OK" : "Temporary failure");
  }
};
