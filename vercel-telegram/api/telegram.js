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

async function sendTelegramMessage(token, chatId, text, extraOptions = {}) {
  const { delayMs, ...telegramOptions } = extraOptions || {};
  const response = await fetch(`${TELEGRAM_API}/bot${token}/sendMessage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ chat_id: chatId, text, ...telegramOptions })
  });
  if (!response.ok) {
    throw new Error(`Telegram sendMessage failed with HTTP ${response.status}`);
  }
  const result = await response.json();
  if (!result.ok) {
    throw new Error(`Telegram sendMessage failed: ${result.description || "invalid response"}`);
  }
  return result;
}

async function sendTelegramChatAction(token, chatId, action) {
  try {
    await fetch(`${TELEGRAM_API}/bot${token}/sendChatAction`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chat_id: chatId, action })
    });
  } catch {
    // Non-fatal: typing/record_voice indicator should never block agent reply
  }
}

function resolveAgentTokens(env) {
  const nara = env.TELEGRAM_BOT_TOKEN_NARA || env.BOT_NARA || env.TELEGRAM_BOT_TOKEN || env.BOT_TOKEN || "";
  return {
    nara,
    bima: env.TELEGRAM_BOT_TOKEN_BIMA || env.BOT_BIMA || nara,
    kirana: env.TELEGRAM_BOT_TOKEN_KIRANA || env.BOT_KIRANA || nara,
    raka: env.TELEGRAM_BOT_TOKEN_RAKA || env.BOT_RAKA || nara
  };
}

function resolveAgentUsernames(env) {
  return {
    nara: env.BOT_USERNAME_NARA || "@Nara_bot",
    bima: env.BOT_USERNAME_BIMA || "@Bima_bot",
    kirana: env.BOT_USERNAME_KIRANA || "@Kirana_bot",
    raka: env.BOT_USERNAME_RAKA || "@Raka_bot"
  };
}

async function postAsAgent(env, agentKey, chatId, text, extraOptions = {}) {
  const tokens = resolveAgentTokens(env);
  const token = tokens[agentKey] || tokens.nara;
  const action = agentKey === "raka" ? "record_voice" : "typing";
  await sendTelegramChatAction(token, chatId, action);
  const defaultDelay = process.env.NODE_ENV === "test" ? 0 : Number(env.CHAT_ACTION_DELAY_MS || 450);
  const delayMs = extraOptions && Number.isFinite(extraOptions.delayMs) ? extraOptions.delayMs : defaultDelay;
  if (delayMs > 0) {
    await new Promise((resolve) => setTimeout(resolve, Math.min(delayMs, 1500)));
  }
  return sendTelegramMessage(token, chatId, text, extraOptions);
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

async function claimUpdateId(owner, repo, branch, token, updateId, mutateOffice, commitMessage) {
  const idKey = String(updateId || "");
  let duplicate = false;
  let updatedOffice = null;
  await updateRepositoryJson(
    owner,
    repo,
    branch,
    token,
    "status_kantor.json",
    (status) => {
      const office = status && typeof status === "object" ? { ...status } : {};
      const seen = Array.isArray(office.processed_update_ids) ? office.processed_update_ids.map(String) : [];
      if (idKey && seen.includes(idKey)) {
        duplicate = true;
        return null;
      }
      if (idKey) {
        office.processed_update_ids = [...seen, idKey].slice(-30);
      }
      const next = mutateOffice ? mutateOffice(office) : office;
      updatedOffice = next;
      return next;
    },
    commitMessage || "chore: update office group state"
  );
  return { duplicate, office: updatedOffice };
}

function parseCommand(text) {
  const gasCommand = text.match(/^\/gas(?:@\w+)?(?:\s+([\s\S]*))?$/i);
  if (gasCommand) {
    return { action: "gas", topik: (gasCommand[1] || "").trim() };
  }
  const naturalGas = text.match(/^gas\s+(?:bikin\s+(?:episode\s+)?)?([\s\S]+)$/i);
  if (naturalGas) {
    return { action: "gas", topik: naturalGas[1].trim() };
  }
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

function detectTargetAgent(message, env) {
  const text = message && typeof message.text === "string" ? message.text.trim() : "";
  if (!text) return null;
  const usernames = resolveAgentUsernames(env);
  const agents = ["nara", "bima", "kirana", "raka"];

  // 1. Direct mention via configured bot username or @Name
  for (const key of agents) {
    const uname = usernames[key].replace(/^@/, "").toLowerCase();
    const escaped = uname.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    if (new RegExp(`@${escaped}\\b`, "i").test(text)) {
      return { agentKey: key, instruction: text };
    }
  }

  // 2. Reply to a specific bot's message
  const replied = message.reply_to_message;
  if (replied) {
    const replyUser = String((replied.from && (replied.from.username || replied.from.first_name)) || "").toLowerCase();
    const replyText = String(replied.text || "").toLowerCase();
    for (const key of agents) {
      const uname = usernames[key].replace(/^@/, "").toLowerCase();
      if (replyUser.includes(key) || (uname && replyUser.includes(uname))) {
        return { agentKey: key, instruction: text };
      }
    }
    if (replied.from && replied.from.is_bot) {
      if (/siap bos!.*arsip|poin riset/.test(replyText)) return { agentKey: "nara", instruction: text };
      if (/masuk nar!|draf naskah|hook/.test(replyText)) return { agentKey: "bima", instruction: text };
      if (/noted bim!|cutout|scene/.test(replyText)) return { agentKey: "kirana", instruction: text };
      if (/siap kir!|paragraf utuh|gas render/.test(replyText)) return { agentKey: "raka", instruction: text };
    }
  }

  // 3. Direct conversational name addressing (e.g. "Bim, ganti hook..." or "Nara tolong...")
  const directMatch = text.match(/^(?:@)?(nara|nar|bima|bim|kirana|kir|raka|rak)\b[\s,:;-]*(.*)$/i);
  if (directMatch) {
    const alias = directMatch[1].toLowerCase();
    const map = { nara: "nara", nar: "nara", bima: "bima", bim: "bima", kirana: "kirana", kir: "kirana", raka: "raka", rak: "raka" };
    return { agentKey: map[alias], instruction: text };
  }
  return null;
}

function buildAgentReply(agentKey, instruction) {
  const cleanNote = instruction.slice(0, 140);
  if (agentKey === "nara") {
    return `Siap Bos! Aku cek ulang poin riset & faktanya sesuai catatanmu ("${cleanNote}"). Bentar ku-update ke draf riset ya!`;
  }
  if (agentKey === "bima") {
    return `Siap Bos, kubenerin dulu bagian hook & alur naskahnya sesuai arahan ("${cleanNote}") biar makin nendang!`;
  }
  if (agentKey === "kirana") {
    return `Oke Bos! Kusesuaikan konsep visual cutout & daftar scene-nya ya ("${cleanNote}").`;
  }
  return `Siap Bos! Kurekamin ulang bagian VO 1 paragraf utuhnya biar intonasinya pas ("${cleanNote}").`;
}

module.exports = async function handler(req, res) {
  if (req.method !== "POST") {
    return res.status(405).send("Method Not Allowed");
  }

  const rawEnv = process.env;
  const primaryToken = rawEnv.TELEGRAM_BOT_TOKEN_NARA
    || rawEnv.BOT_NARA
    || rawEnv.TELEGRAM_BOT_TOKEN
    || rawEnv.BOT_TOKEN
    || "";
  const env = { ...rawEnv, BOT_TOKEN: primaryToken };
  const envWithPrimary = env;
  const required = [
    "ALLOWED_USER_ID",
    "TELEGRAM_WEBHOOK_SECRET",
    "GH_OWNER",
    "GH_REPO",
    "GH_PAT"
  ];
  const missing = required.filter((name) => !env[name]);
  if (!primaryToken) missing.unshift("TELEGRAM_BOT_TOKEN_NARA/BOT_TOKEN");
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
    const callbackData = String(callback.data || "");
    const gasMatch = callbackData.match(/^(gas_render|revisi_konsep)(?::([^:]+))?$/);
    if (gasMatch) {
      const action = gasMatch[1];
      try {
        await answerCallbackQuery(
          primaryToken,
          callback.id,
          action === "gas_render" ? "Gas! Memulai produksi & render..." : "Siap, menunggu arahan revisi..."
        );
        const office = await readRepositoryJson(env.GH_OWNER, env.GH_REPO, branch, env.GH_PAT, "status_kantor.json");
        const topic = (office && office.batch_aktif && office.batch_aktif.judul) || "";
        if (action === "gas_render") {
          const claimed = await claimUpdateId(
            env.GH_OWNER,
            env.GH_REPO,
            branch,
            env.GH_PAT,
            update.update_id,
            (state) => {
              const ts = getJakartaTimestamp();
              state.updated_at = ts;
              state.batch_aktif = { ...(state.batch_aktif || {}), tahap: "ANTREAN_RENDER" };
              state.logs = [...(Array.isArray(state.logs) ? state.logs : []), {
                waktu: ts,
                agen: "Raka",
                pesan: `Konfirmasi Gas Render diterima untuk: ${topic || "topik otomatis"}.`
              }].slice(-30);
              return state;
            },
            "chore: confirm gas render from Telegram group"
          );
          if (claimed.duplicate) return res.status(200).send("OK");
          await dispatchRepositoryEvent(env.GH_OWNER, env.GH_REPO, env.GH_PAT, "buat_video", {
            action: "buat_video",
            topik: topic,
            update_id: String(update.update_id)
          });
          await postAsAgent(
            envWithPrimary,
            "raka",
            chatId,
            `Siap Bos! ✅ Gas Render diterima — tim langsung masuk tahap produksi & render final${topic ? ` untuk '${topic}'` : ""}!`
          );
          return res.status(200).send("OK");
        }
        await recordOfficeEvent(env.GH_OWNER, env.GH_REPO, branch, env.GH_PAT, "User meminta revisi konsep di grup.");
        await postAsAgent(
          envWithPrimary,
          "raka",
          chatId,
          "Oke Bos! ✏️ Mau revisi bagian mana nih? Reply aja pesan agen yang mau diubah (Nara/Bima/Kirana/Raka), atau kirim /gas <topik baru>."
        );
        return res.status(200).send("OK");
      } catch (error) {
        console.error("Telegram gas callback failed:", error);
        return res.status(503).send("Temporary failure");
      }
    }

    const callbackMatch = callbackData.match(/^(approve_video|reject_video)(?::([^:]+))?$/);
    if (!callbackMatch) {
      await answerCallbackQuery(primaryToken, callback.id, "Aksi tidak dikenali.");
      return res.status(200).send("Ignored");
    }
    const action = callbackMatch[1] === "approve_video" ? "approve" : "reject";
    const requestId = callbackMatch[2] || "";
    try {
      await answerCallbackQuery(
        primaryToken,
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
        primaryToken,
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
        await sendTelegramMessage(primaryToken, chatId, "Approval gagal diproses. Periksa status GitHub Actions.");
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
    const target = detectTargetAgent(message, envWithPrimary);
    if (!target) {
      return res.status(200).send("Ignored");
    }
    try {
      const replyText = buildAgentReply(target.agentKey, target.instruction);
      const agentLabel = target.agentKey.charAt(0).toUpperCase() + target.agentKey.slice(1);
      const claimed = await claimUpdateId(
        env.GH_OWNER,
        env.GH_REPO,
        branch,
        env.GH_PAT,
        update.update_id,
        (office) => {
          const ts = getJakartaTimestamp();
          office.updated_at = ts;
          office.agen = office.agen && typeof office.agen === "object" ? office.agen : {};
          office.agen[agentLabel] = {
            ...(office.agen[agentLabel] || {}),
            status: "SELESAI",
            tugas_terakhir: target.instruction.slice(0, 180),
            output_terakhir: replyText
          };
          office.logs = [...(Array.isArray(office.logs) ? office.logs : []), {
            waktu: ts,
            agen: agentLabel,
            pesan: `Merespons arahan langsung: ${target.instruction.slice(0, 180)}`
          }].slice(-30);
          return office;
        },
        `chore: record direct ${target.agentKey} chat reply`
      );
      if (claimed.duplicate) {
        return res.status(200).send("OK");
      }
      await postAsAgent(envWithPrimary, target.agentKey, chatId, replyText, {
        reply_to_message_id: message.message_id
      });
      return res.status(200).send("OK");
    } catch (error) {
      console.error("Direct agent reply failed:", error);
      return res.status(503).send("Temporary failure");
    }
  }

  let dispatchAccepted = false;
  try {
    if (command.action === "gas") {
      if (command.topik && command.topik.length > 200) {
        await sendTelegramMessage(primaryToken, chatId, "Topik maksimal 200 karakter.");
        return res.status(200).send("OK");
      }
      const topicLabel = command.topik || "Topik Edukasi Viral Terbaru";
      const usernames = resolveAgentUsernames(envWithPrimary);
      const claimed = await claimUpdateId(
        env.GH_OWNER,
        env.GH_REPO,
        branch,
        env.GH_PAT,
        update.update_id,
        (office) => {
          const ts = getJakartaTimestamp();
          office.updated_at = ts;
          office.status_sistem = "BEKERJA";
          office.batch_aktif = {
            judul: command.topik || "",
            seri: "JADI GINI",
            tahap: "KONSEP_SIAP",
            request_id: String(update.update_id)
          };
          office.agen = office.agen && typeof office.agen === "object" ? office.agen : {};
          office.agen.Nara = { status: "SELESAI", tugas_terakhir: `Riset arsip: ${topicLabel}`, output_terakhir: "Poin riset & anti-duplikat aman." };
          office.agen.Bima = { status: "SELESAI", tugas_terakhir: `Racik naskah: ${topicLabel}`, output_terakhir: "Draf naskah + jembatan 'Nah, jadi gini...' siap." };
          office.agen.Kirana = { status: "SELESAI", tugas_terakhir: `Storyboard cutout: ${topicLabel}`, output_terakhir: "5 scene scrapbook kertas krim + selotip kuning siap." };
          office.agen.Raka = { status: "SELESAI", tugas_terakhir: `Siapkan VO 1 paragraf: ${topicLabel}`, output_terakhir: "VO siap, menunggu konfirmasi Gas Render." };
          office.logs = [...(Array.isArray(office.logs) ? office.logs : []), {
            waktu: ts,
            agen: "Nara",
            pesan: `Estafet 4 agen dimulai di grup untuk: ${topicLabel}`
          }].slice(-30);
          return office;
        },
        "chore: record 4-agent group relay start"
      );
      if (claimed.duplicate) {
        return res.status(200).send("OK");
      }

      await postAsAgent(
        envWithPrimary,
        "nara",
        chatId,
        `Siap Bos! Bentar aku cek arsip dulu biar nggak dobel... Oke aman, belum pernah dibahas untuk "${topicLabel}". Ini poin riset & fakta kuncinya ya. Lanjut ke ${usernames.bima} buat diracik jadi naskah!`
      );
      await postAsAgent(
        envWithPrimary,
        "bima",
        chatId,
        `Masuk Nar! Lagi kuolah biar hook-nya nendang... Nah beres nih draf naskahnya (udah kuselipin jembatan "Nah, jadi gini..."). ${usernames.kirana} siap-siap kebayang visualnya ya!`
      );
      await postAsAgent(
        envWithPrimary,
        "kirana",
        chatId,
        `Noted Bim! Kebayang banget ini dibikin cutout kertas krim + Polaroid selotip kuning. Total disiapin 5 scene dinamis ya. ${usernames.raka} gas rekamin VO-nya dong!`
      );
      await postAsAgent(
        envWithPrimary,
        "raka",
        chatId,
        `Siap Kir! Udah kurekamin 1 paragraf utuh biar nadanya ngalir natural. Gimana Bos, udah oke buat lanjut render final atau mau revisi?`,
        {
          reply_markup: {
            inline_keyboard: [[
              { text: "✅ Gas Render", callback_data: `gas_render:${update.update_id}` },
              { text: "✏️ Revisi", callback_data: `revisi_konsep:${update.update_id}` }
            ]]
          }
        }
      );
      return res.status(200).send("OK");
    }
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
