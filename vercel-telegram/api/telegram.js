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

function getJakartaTimestamp() {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Jakarta",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23"
  }).formatToParts(new Date());
  const values = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
  return `${values.year}-${values.month}-${values.day}T${values.hour}:${values.minute}:${values.second}+07:00`;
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
  const result = await response.json();
  if (!result.ok) {
    throw new Error(`Telegram sendMessage failed: ${result.description || "invalid response"}`);
  }
}

async function answerCallbackQuery(token, callbackId, text) {
  const response = await fetch(`${TELEGRAM_API}/bot${token}/answerCallbackQuery`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ callback_query_id: callbackId, text })
  });
  if (!response.ok) {
    throw new Error(`Telegram answerCallbackQuery failed with HTTP ${response.status}`);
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

async function updateRepositoryJson(owner, repo, branch, token, fileName, mutate, message) {
  const url = `${GITHUB_API}/repos/${owner}/${repo}/contents/${fileName}`;
  for (let attempt = 0; attempt < 6; attempt += 1) {
    const response = await fetch(`${url}?ref=${encodeURIComponent(branch)}`, {
      headers: githubHeaders(token)
    });
    let data;
    let sha;
    if (response.status === 404) {
      data = null;
    } else {
      if (!response.ok) {
        throw new Error(`GitHub ${fileName} lookup failed with HTTP ${response.status}`);
      }
      const file = await response.json();
      sha = file.sha;
      data = JSON.parse(Buffer.from(file.content.replace(/\s/g, ""), "base64").toString("utf8"));
    }

    const next = await mutate(data);
    if (next === null) return null;
    const payload = {
      message,
      content: Buffer.from(JSON.stringify(next, null, 2)).toString("base64"),
      branch
    };
    if (sha) payload.sha = sha;
    const saved = await fetch(url, {
      method: "PUT",
      headers: { ...githubHeaders(token), "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if ((saved.status === 409 || saved.status === 422) && attempt < 5) continue;
    if (!saved.ok) {
      throw new Error(`GitHub ${fileName} update failed with HTTP ${saved.status}`);
    }
    return next;
  }
  throw new Error(`GitHub ${fileName} update conflicted repeatedly.`);
}

async function recordOfficeEvent(owner, repo, branch, token, message) {
  const timestamp = getJakartaTimestamp();
  await updateRepositoryJson(
    owner,
    repo,
    branch,
    token,
    "status_kantor.json",
    (status) => {
      const office = status && typeof status === "object" ? status : {};
      office.updated_at = timestamp;
      office.logs = Array.isArray(office.logs) ? office.logs : [];
      office.logs.push({ waktu: timestamp, agen: "Telegram", pesan: message.slice(0, 300) });
      office.logs = office.logs.slice(-30);
      return office;
    },
    "chore: record Telegram dashboard activity"
  );
}

function isPendingApproval(pending, requestId) {
  return Boolean(
    pending
    && pending.status === "WAITING_APPROVAL"
    && typeof pending.telegram_file_id === "string"
    && pending.telegram_file_id
    && (!requestId || pending.request_id === requestId)
  );
}

async function approvePending(owner, repo, branch, token, requestId, updateId) {
  const pending = await readRepositoryJson(owner, repo, branch, token, "pending_upload.json");
  if (!isPendingApproval(pending, requestId)) {
    return { accepted: false, message: "Tidak ada video yang menunggu approval atau preview sudah kedaluwarsa." };
  }
  await recordOfficeEvent(
    owner,
    repo,
    branch,
    token,
    `Approval YouTube diminta untuk ${String(pending.judul || "").slice(0, 200)}.`
  );
  await dispatchRepositoryEvent(owner, repo, token, "approve_yt", {
    request_id: pending.request_id,
    update_id: String(updateId || "")
  });
  return { accepted: true, message: `Approval diterima untuk: ${pending.judul}` };
}

async function rejectPending(owner, repo, branch, token, requestId) {
  let rejected;
  await updateRepositoryJson(
    owner,
    repo,
    branch,
    token,
    "pending_upload.json",
    (pending) => {
      if (!isPendingApproval(pending, requestId)) return null;
      rejected = {
        ...pending,
        status: "REJECTED",
        rejected_at: getJakartaTimestamp()
      };
      return rejected;
    },
    "chore: reject pending YouTube approval"
  );
  if (!rejected) {
    return { accepted: false, message: "Tidak ada video yang menunggu approval atau preview sudah kedaluwarsa." };
  }

  await updateRepositoryJson(
    owner,
    repo,
    branch,
    token,
    "status_kantor.json",
    (status) => {
      const office = status && typeof status === "object" ? status : {};
      office.status_sistem = "IDLE";
      office.updated_at = getJakartaTimestamp();
      office.batch_aktif = {
        ...(office.batch_aktif || {}),
        judul: rejected.judul || "",
        seri: rejected.seri || "",
        tahap: "REJECTED"
      };
      office.statistik = office.statistik || {};
      office.statistik.waiting_approval = 0;
      office.logs = Array.isArray(office.logs) ? office.logs : [];
      office.logs.push({
        waktu: getJakartaTimestamp(),
        agen: "Sora",
        pesan: `Video ditolak: ${String(rejected.judul || "").slice(0, 200)}`
      });
      office.logs = office.logs.slice(-30);
      return office;
    },
    "chore: update video rejection status"
  );
  return { accepted: true, message: `Video ditolak: ${rejected.judul}` };
}

function extractAudioFile(msg) {
  if (!msg || typeof msg !== "object") return null;
  if (msg.voice) return msg.voice;
  if (msg.audio) return msg.audio;
  const doc = msg.document;
  if (!doc) return null;
  const mime = typeof doc.mime_type === "string" ? doc.mime_type.toLowerCase() : "";
  const fileName = typeof doc.file_name === "string" ? doc.file_name : "";
  if (mime.startsWith("audio/") || /\.(mp3|wav|ogg|oga|m4a|aac|flac)$/i.test(fileName)) {
    return doc;
  }
  return null;
}

async function handleVoiceSampleDispatch(env, branch, chatId, updateId, audioFile, res) {
  if (!audioFile || !audioFile.file_id) {
    return res.status(200).send("Ignored");
  }
  let dispatchAccepted = false;
  try {
    await dispatchRepositoryEvent(
      env.GH_OWNER,
      env.GH_REPO,
      env.GH_PAT,
      "set_suara",
      {
        file_id: audioFile.file_id,
        file_name: typeof audioFile.file_name === "string" ? audioFile.file_name : "",
        mime_type: typeof audioFile.mime_type === "string" ? audioFile.mime_type : "",
        chat_id: String(chatId),
        update_id: String(updateId)
      }
    );
    dispatchAccepted = true;
    await recordOfficeEvent(
      env.GH_OWNER,
      env.GH_REPO,
      branch,
      env.GH_PAT,
      "Sampel suara VO Raka diterima; analisis gaya bicara dimulai."
    );
    await sendTelegramMessage(
      env.BOT_TOKEN,
      chatId,
      "Sampel suara diterima. Tim sedang menyimpan dan menganalisis gaya bicara untuk VO Raka."
    );
    return res.status(200).send("OK");
  } catch (error) {
    console.error("Telegram voice reference dispatch failed:", error);
    try {
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        "Sampel suara gagal diproses. Periksa status GitHub Actions."
      );
    } catch (messageError) {
      console.error("Unable to notify Telegram user:", messageError);
    }
    return res.status(dispatchAccepted ? 200 : 503)
      .send(dispatchAccepted ? "OK" : "Temporary failure");
  }
}

function parseCommand(text) {
  const videoCommand = text.match(/^\/(buat_video|buat)(?:@\w+)?(?:\s+([\s\S]*))?$/i);
  if (videoCommand) {
    return { action: "buat_video", topik: (videoCommand[2] || "").trim() };
  }
  if (/^\/set_referensi(?:@\w+)?(?:\s+[\s\S]*)?$/i.test(text)) {
    return { action: "set_referensi" };
  }
  if (/^\/set_suara(?:@\w+)?(?:\s+[\s\S]*)?$/i.test(text)) {
    return { action: "set_suara" };
  }
  const skillCommand = text.match(/^\/set_skill(?:@\w+)?\s+([a-z]+)$/i);
  if (skillCommand) {
    return { action: "set_skill", agent_name: skillCommand[1].toLowerCase() };
  }
  if (/^\/set_skill(?:@\w+)?$/i.test(text)) {
    return { action: "set_skill", agent_name: "" };
  }
  if (/^\/kuota(?:@\w+)?$/i.test(text)) {
    return { action: "kuota" };
  }
  if (/^\/status(?:@\w+)?$/i.test(text)) {
    return { action: "status" };
  }
  if (/^\/approve(?:@\w+)?$/i.test(text)) {
    return { action: "approve" };
  }
  if (/^\/reject(?:@\w+)?$/i.test(text)) {
    return { action: "reject" };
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

  const callback = update && update.callback_query;
  const message = update && update.message;
  const sender = callback ? callback.from : message && message.from;
  const chatId = callback
    ? callback.message && callback.message.chat && callback.message.chat.id
    : message && message.chat && message.chat.id;
  const text = message && typeof message.text === "string" ? message.text.trim() : "";
  if (
    !chatId
    || (sender && sender.is_bot)
    || String(sender && sender.id) !== env.ALLOWED_USER_ID
  ) {
    return res.status(200).send("Ignored");
  }

  const branch = env.GH_BRANCH || "main";

  if (callback) {
    const callbackMatch = String(callback.data || "").match(/^(approve_video|reject_video)(?::([^:]+))?$/);
    if (!callbackMatch) {
      await answerCallbackQuery(env.BOT_TOKEN, callback.id, "Aksi tidak dikenali.");
      return res.status(200).send("Ignored");
    }
    const action = callbackMatch[1] === "approve_video" ? "approve" : "reject";
    const requestId = callbackMatch[2] || "";
    try {
      await answerCallbackQuery(
        env.BOT_TOKEN,
        callback.id,
        action === "approve" ? "Memproses approval..." : "Memproses penolakan..."
      );
      const result = action === "approve"
        ? await approvePending(
          env.GH_OWNER,
          env.GH_REPO,
          branch,
          env.GH_PAT,
          requestId,
          update.update_id
        )
        : await rejectPending(
          env.GH_OWNER,
          env.GH_REPO,
          branch,
          env.GH_PAT,
          requestId
        );
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        result.accepted
          ? (action === "approve"
            ? `${result.message}. GitHub Actions akan menjadwalkannya.`
            : result.message)
          : result.message
      );
      return res.status(200).send("OK");
    } catch (error) {
      console.error("Telegram approval callback failed:", error);
      try {
        await sendTelegramMessage(env.BOT_TOKEN, chatId, "Approval gagal diproses. Periksa status GitHub Actions.");
      } catch (messageError) {
        console.error("Unable to notify Telegram user:", messageError);
      }
      return res.status(503).send("Temporary failure");
    }
  }

  if (!message) {
    return res.status(200).send("Ignored");
  }

  const document = message.document;
  const documentCaption = typeof message.caption === "string" ? message.caption.trim() : "";
  const documentCommand = document && parseCommand(documentCaption);
  if (documentCommand && documentCommand.action === "set_skill") {
    const agentNames = ["nara", "bima", "kirana", "raka", "arka", "dira", "tari", "sora"];
    const fileName = typeof document.file_name === "string" ? document.file_name : "";
    const mimeType = typeof document.mime_type === "string"
      ? document.mime_type.toLowerCase()
      : "";
    const isZip = /\.zip$/i.test(fileName)
      && (!mimeType || ["application/zip", "application/x-zip-compressed", "application/octet-stream"].includes(mimeType));
    if (!documentCommand.agent_name || !agentNames.includes(documentCommand.agent_name)) {
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        "Nama agen tidak valid. Gunakan /set_skill nara|bima|kirana|raka|arka|dira|tari|sora."
      );
      return res.status(200).send("OK");
    }
    if (!document.file_id || !isZip) {
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        "Lampirkan file .zip dengan caption /set_skill <nama_agen>."
      );
      return res.status(200).send("OK");
    }
    let dispatchAccepted = false;
    try {
      await dispatchRepositoryEvent(
        env.GH_OWNER,
        env.GH_REPO,
        env.GH_PAT,
        "set_skill",
        {
          agent_name: documentCommand.agent_name,
          file_id: document.file_id,
          file_name: fileName,
          chat_id: String(chatId),
          update_id: String(update.update_id)
        }
      );
      dispatchAccepted = true;
      await recordOfficeEvent(
        env.GH_OWNER,
        env.GH_REPO,
        branch,
        env.GH_PAT,
        `ZIP skill diterima untuk agen ${documentCommand.agent_name}.`
      );
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        `ZIP skill diterima untuk ${documentCommand.agent_name}. Workflow akan memvalidasi dan memasangnya.`
      );
      return res.status(200).send("OK");
    } catch (error) {
      console.error("Telegram agent skill dispatch failed:", error);
      try {
        await sendTelegramMessage(
          env.BOT_TOKEN,
          chatId,
          "Skill ZIP gagal diproses. Periksa status GitHub Actions."
        );
      } catch (messageError) {
        console.error("Unable to notify Telegram user:", messageError);
      }
      return res.status(dispatchAccepted ? 200 : 503)
        .send(dispatchAccepted ? "OK" : "Temporary failure");
    }
  }

  const audioFile = extractAudioFile(message);
  const audioCommand = audioFile && parseCommand(
    typeof message.caption === "string" ? message.caption.trim() : ""
  );
  if (audioFile && audioCommand && audioCommand.action === "set_suara") {
    return handleVoiceSampleDispatch(env, branch, chatId, update.update_id, audioFile, res);
  }

  const photoSizes = Array.isArray(message.photo) ? message.photo : [];
  const largestPhoto = photoSizes.length ? photoSizes[photoSizes.length - 1] : null;
  const imageDocument = message.document
    && typeof message.document.mime_type === "string"
    && message.document.mime_type.toLowerCase().startsWith("image/")
    ? message.document
    : null;
  const imageFile = largestPhoto || imageDocument;
  const imageCommand = imageFile && parseCommand(
    typeof message.caption === "string" ? message.caption.trim() : ""
  );
  if (imageFile && imageCommand && imageCommand.action === "set_referensi") {
    if (!imageFile.file_id) {
      return res.status(200).send("Ignored");
    }
    let dispatchAccepted = false;
    try {
      await dispatchRepositoryEvent(
        env.GH_OWNER,
        env.GH_REPO,
        env.GH_PAT,
        "analyze_ref",
        {
          file_id: imageFile.file_id,
          media_type: "image",
          file_name: typeof imageFile.file_name === "string" ? imageFile.file_name : "",
          custom_title: "",
          update_id: String(update.update_id)
        }
      );
      dispatchAccepted = true;
      await recordOfficeEvent(
        env.GH_OWNER,
        env.GH_REPO,
        branch,
        env.GH_PAT,
        "Gambar referensi scrapbook diterima; analisis gaya visual dimulai."
      );
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        "Gambar referensi scrapbook diterima. Tim sedang menyimpan dan menganalisis gaya visualnya."
      );
      return res.status(200).send("OK");
    } catch (error) {
      console.error("Telegram image reference dispatch failed:", error);
      try {
        await sendTelegramMessage(
          env.BOT_TOKEN,
          chatId,
          "Gambar referensi gagal diproses. Periksa status GitHub Actions."
        );
      } catch (messageError) {
        console.error("Unable to notify Telegram user:", messageError);
      }
      return res.status(dispatchAccepted ? 200 : 503)
        .send(dispatchAccepted ? "OK" : "Temporary failure");
    }
  }

  const videoDocument = message.document
    && typeof message.document.mime_type === "string"
    && message.document.mime_type.toLowerCase().startsWith("video/")
    ? message.document
    : null;
  const video = message.video || videoDocument;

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
          media_type: isReference ? "video" : "",
          custom_title: isReference ? "" : (typeof message.caption === "string" ? message.caption : ""),
          update_id: String(update.update_id)
        }
      );
      dispatchAccepted = true;
      await recordOfficeEvent(
        env.GH_OWNER,
        env.GH_REPO,
        branch,
        env.GH_PAT,
        isReference
          ? "Video referensi diterima; analisis DNA visual dimulai."
          : "Video manual diterima untuk antrean upload YouTube."
      );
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
      const [quota, schedule] = await Promise.all([
        readQuota(env.GH_OWNER, env.GH_REPO, branch, env.GH_PAT),
        readRepositoryJson(env.GH_OWNER, env.GH_REPO, branch, env.GH_PAT, "jadwal_upload.json")
      ]);
      const today = getJakartaDate();
      const uploadsToday = schedule && Array.isArray(schedule.uploads)
        ? schedule.uploads.filter((upload) => (
          upload
          && ["reserved", "uploading", "needs_review", "scheduled", "uploaded"].includes(upload.status)
          && upload.publish_at
          && new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Jakarta" }).format(new Date(upload.publish_at)) === today
        )).length
        : 0;
      await recordOfficeEvent(
        env.GH_OWNER,
        env.GH_REPO,
        branch,
        env.GH_PAT,
        "Pengguna memeriksa kuota produksi dan upload."
      );
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        `Kuota hari ini (${quota.date}, WIB): produksi ${quota.count}/2; upload YouTube ${uploadsToday}/1.`
      );
      return res.status(200).send("OK");
    }

    if (command.action === "status") {
      const [quota, pending, schedule, office] = await Promise.all([
        readQuota(env.GH_OWNER, env.GH_REPO, branch, env.GH_PAT),
        readRepositoryJson(env.GH_OWNER, env.GH_REPO, branch, env.GH_PAT, "pending_upload.json"),
        readRepositoryJson(env.GH_OWNER, env.GH_REPO, branch, env.GH_PAT, "jadwal_upload.json"),
        readRepositoryJson(env.GH_OWNER, env.GH_REPO, branch, env.GH_PAT, "status_kantor.json")
      ]);
      const upcoming = schedule && Array.isArray(schedule.uploads)
        ? schedule.uploads
          .filter((upload) => upload && upload.status === "scheduled" && upload.publish_at)
          .sort((left, right) => new Date(left.publish_at) - new Date(right.publish_at))[0]
        : null;
      const pendingTitle = pending && typeof pending.judul === "string"
        ? pending.judul
        : "belum ada";
      const pendingStatus = pending && pending.status === "WAITING_APPROVAL"
        ? "\nApproval: MENUNGGU"
        : "";
      const officeStatus = office && office.status_sistem
        ? `\nSistem: ${office.status_sistem} — ${(office.batch_aktif && office.batch_aktif.tahap) || "IDLE"}`
        : "";
      const publishTime = upcoming && upcoming.publish_at
        ? `\nTayang berikutnya: ${upcoming.publish_at} WIB`
        : "\nBelum ada jadwal tayang.";
      await recordOfficeEvent(
        env.GH_OWNER,
        env.GH_REPO,
        branch,
        env.GH_PAT,
        "Pengguna memeriksa status pipeline."
      );
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        `Status pipeline:${officeStatus}\nKuota produksi: ${quota.count}/2.\nProduksi terbaru: ${pendingTitle}${pendingStatus}${publishTime}`
      );
      return res.status(200).send("OK");
    }

    if (command.action === "approve") {
      const result = await approvePending(
        env.GH_OWNER,
        env.GH_REPO,
        branch,
        env.GH_PAT,
        "",
        update.update_id
      );
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        result.accepted
          ? `${result.message}. GitHub Actions akan menjadwalkannya.`
          : result.message
      );
      return res.status(200).send("OK");
    }

    if (command.action === "reject") {
      const result = await rejectPending(
        env.GH_OWNER,
        env.GH_REPO,
        branch,
        env.GH_PAT,
        ""
      );
      await sendTelegramMessage(env.BOT_TOKEN, chatId, result.message);
      return res.status(200).send("OK");
    }

    if (command.action === "set_referensi") {
      await recordOfficeEvent(
        env.GH_OWNER,
        env.GH_REPO,
        branch,
        env.GH_PAT,
        "Panduan mengirim gambar/video referensi ditampilkan."
      );
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        "Kirim gambar atau video referensi dengan caption /set_referensi agar gaya visual scrapbook-nya disimpan dan dianalisis."
      );
      return res.status(200).send("OK");
    }

    if (command.action === "set_suara") {
      const repliedAudio = extractAudioFile(message.reply_to_message);
      if (repliedAudio) {
        return handleVoiceSampleDispatch(env, branch, chatId, update.update_id, repliedAudio, res);
      }
      await recordOfficeEvent(
        env.GH_OWNER,
        env.GH_REPO,
        branch,
        env.GH_PAT,
        "Panduan mengirim sampel suara VO ditampilkan."
      );
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        "Kirim audio/voice note dengan caption /set_suara, atau balas pesan audio dengan /set_suara untuk dijadikan sampel gaya bicara VO Raka."
      );
      return res.status(200).send("OK");
    }

    if (command.action === "set_skill") {
      await sendTelegramMessage(
        env.BOT_TOKEN,
        chatId,
        "Kirim dokumen .zip dengan caption /set_skill <nama_agen>. Agen: nara, bima, kirana, raka, arka, dira, tari, sora."
      );
      return res.status(200).send("OK");
    }

    if (command.topik && command.topik.length > 200) {
      await sendTelegramMessage(env.BOT_TOKEN, chatId, "Topik maksimal 200 karakter.");
      return res.status(200).send("OK");
    }

    await recordOfficeEvent(
      env.GH_OWNER,
      env.GH_REPO,
      branch,
      env.GH_PAT,
      `Perintah ${command.action} diterima dari Telegram.`
    );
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
