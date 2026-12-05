const { timingSafeEqual } = require("node:crypto");

const GITHUB_API = "https://api.github.com";
const VALID_AGENTS = new Set(["nara", "bima", "kirana", "raka", "arka", "dira", "tari", "sora"]);
const ALLOWED_READ_FILES = new Set([
  "skills_agen.json",
  "config/voice_settings.json",
  "config/reference_style.json",
  "status_kantor.json",
  "kuota_harian.json",
  "pending_upload.json",
  "jadwal_upload.json",
  "riwayat_topik.json",
  "style_referensi.json"
]);

function setCorsAndNoCacheHeaders(res) {
  res.setHeader("Access-Control-Allow-Origin", "*");
  res.setHeader("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS");
  res.setHeader("Access-Control-Allow-Headers", "Content-Type, X-Dashboard-Pin");
  res.setHeader("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0");
}

function isValidPin(received, expected) {
  if (!expected) return true;
  if (!received) return false;
  const a = Buffer.from(String(received));
  const b = Buffer.from(String(expected));
  return a.length === b.length && timingSafeEqual(a, b);
}

function githubHeaders(token) {
  return {
    Authorization: `Bearer ${token}`,
    Accept: "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28"
  };
}

function normalizeSkillPath(filePath) {
  const normalized = String(filePath || "").replace(/\\/g, "/");
  const parts = normalized.split("/");
  if (
    !normalized
    || normalized.startsWith("/")
    || /^[A-Za-z]:/.test(normalized)
    || parts.some((part) => !part || part === "." || part === "..")
    || /[\u0000-\u001f]/.test(normalized)
  ) {
    throw new Error(`Path skill tidak aman: ${normalized}`);
  }
  return normalized;
}

function encodeContentsUrl(owner, repo, filePath) {
  const encodedPath = filePath.split("/").map(encodeURIComponent).join("/");
  return `${GITHUB_API}/repos/${owner}/${repo}/contents/${encodedPath}`;
}

async function readGithubEntry(owner, repo, branch, token, filePath) {
  const url = `${encodeContentsUrl(owner, repo, filePath)}?ref=${encodeURIComponent(branch)}&t=${Date.now()}`;
  const response = await fetch(url, {
    cache: "no-store",
    headers: githubHeaders(token)
  });
  if (response.status === 404) return null;
  if (!response.ok) {
    const err = await response.json().catch(() => ({}));
    throw new Error(`GitHub read ${filePath} gagal (HTTP ${response.status}): ${err.message || ""}`.trim());
  }
  return response.json();
}

async function readGithubJson(owner, repo, branch, token, filePath) {
  const entry = await readGithubEntry(owner, repo, branch, token, filePath);
  if (!entry || !entry.content) return null;
  return JSON.parse(Buffer.from(entry.content.replace(/\s+/g, ""), "base64").toString("utf8"));
}

async function writeGithubBase64(owner, repo, branch, token, filePath, base64Content, message) {
  const url = encodeContentsUrl(owner, repo, filePath);
  for (let attempt = 0; attempt < 5; attempt += 1) {
    const current = await readGithubEntry(owner, repo, branch, token, filePath);
    const payload = {
      message,
      content: base64Content,
      branch,
      ...(current && current.sha ? { sha: current.sha } : {})
    };
    const response = await fetch(url, {
      method: "PUT",
      headers: { ...githubHeaders(token), "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if ((response.status === 409 || response.status === 422) && attempt < 4) continue;
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(`GitHub write ${filePath} gagal (HTTP ${response.status}): ${result.message || ""}`.trim());
    }
    return result;
  }
  throw new Error(`Konflik berulang saat menyimpan ${filePath}.`);
}

async function deleteGithubFile(owner, repo, branch, token, filePath, message) {
  const current = await readGithubEntry(owner, repo, branch, token, filePath);
  if (!current || !current.sha) return;
  const response = await fetch(encodeContentsUrl(owner, repo, filePath), {
    method: "DELETE",
    headers: { ...githubHeaders(token), "Content-Type": "application/json" },
    body: JSON.stringify({ message, sha: current.sha, branch })
  });
  if (!response.ok && response.status !== 404) {
    const err = await response.json().catch(() => ({}));
    throw new Error(`GitHub delete ${filePath} gagal (HTTP ${response.status}): ${err.message || ""}`.trim());
  }
}

function parseBody(req) {
  if (!req.body) return {};
  if (typeof req.body === "string") return JSON.parse(req.body);
  return req.body;
}

function audioMimeType(filePath) {
  if (/\.wav$/i.test(filePath)) return "audio/wav";
  if (/\.ogg$/i.test(filePath)) return "audio/ogg";
  if (/\.m4a$/i.test(filePath)) return "audio/mp4";
  return "audio/mpeg";
}

module.exports = async function handler(req, res) {
  setCorsAndNoCacheHeaders(res);
  if (req.method === "OPTIONS") {
    return res.status(204).send("");
  }

  const env = process.env;
  const token = env.GH_SYNC_TOKEN || env.GH_PAT || env.GITHUB_TOKEN || "";
  const owner = env.GH_OWNER || "Rayzen1910";
  const repo = env.GH_REPO || "Kantor-AI";
  const branch = env.GH_BRANCH || "main";

  if (!token) {
    return res.status(500).json({ ok: false, error: "GH_SYNC_TOKEN belum dikonfigurasi di Vercel." });
  }

  try {
    if (req.method === "GET") {
      const query = req.query || {};
      if (query.action === "voice_audio") {
        const audioPath = String(query.path || "");
        if (!/^assets\/voice_sample\.(mp3|wav|ogg|m4a)$/i.test(audioPath)) {
          return res.status(400).json({ ok: false, error: "Path audio tidak valid." });
        }
        const entry = await readGithubEntry(owner, repo, branch, token, audioPath);
        if (!entry || !entry.content) {
          return res.status(404).json({ ok: false, error: "File sampel suara tidak ditemukan." });
        }
        const audioBuffer = Buffer.from(entry.content.replace(/\s+/g, ""), "base64");
        res.setHeader("Content-Type", audioMimeType(audioPath));
        return res.status(200).send(audioBuffer);
      }

      if (query.file) {
        const file = String(query.file);
        if (!ALLOWED_READ_FILES.has(file)) {
          return res.status(400).json({ ok: false, error: "File tidak diizinkan." });
        }
        const data = await readGithubJson(owner, repo, branch, token, file);
        return res.status(200).json({ ok: true, file, data });
      }

      const [skills, voice] = await Promise.all([
        readGithubJson(owner, repo, branch, token, "skills_agen.json"),
        readGithubJson(owner, repo, branch, token, "config/voice_settings.json")
      ]);
      return res.status(200).json({
        ok: true,
        skills: skills || {},
        voice: voice || {},
        fetched_at: new Date().toISOString()
      });
    }

    if (req.method !== "POST" && req.method !== "DELETE") {
      return res.status(405).json({ ok: false, error: "Method Not Allowed" });
    }

    const body = parseBody(req);
    const query = req.query || {};
    const receivedPin = req.headers["x-dashboard-pin"] || body.pin || query.pin || "";
    if (!isValidPin(receivedPin, env.DASHBOARD_PIN || "")) {
      return res.status(401).json({ ok: false, error: "PIN dashboard tidak valid." });
    }

    const action = String(body.action || query.action || (req.method === "DELETE" ? "reset_skill" : ""));

    if (action === "save_skill") {
      const agent = String(body.agent || "").toLowerCase();
      if (!VALID_AGENTS.has(agent)) {
        return res.status(400).json({ ok: false, error: "Nama agen tidak valid." });
      }
      const incomingSkill = body.skill && typeof body.skill === "object" ? body.skill : null;
      if (!incomingSkill || !String(incomingSkill.nama_skill || "").trim()) {
        return res.status(400).json({ ok: false, error: "Data skill tidak valid." });
      }

      const currentSkills = (await readGithubJson(owner, repo, branch, token, "skills_agen.json")) || {};
      const previousSkill = currentSkills[agent] && typeof currentSkills[agent] === "object" ? currentSkills[agent] : {};

      if (Array.isArray(body.files)) {
        const nextNames = new Set(body.files.map((item) => normalizeSkillPath(item.path)));
        for (const oldName of Array.isArray(previousSkill.daftar_file) ? previousSkill.daftar_file : []) {
          const safeOld = normalizeSkillPath(oldName);
          if (!/\.(md|txt|json)$/i.test(safeOld) || nextNames.has(safeOld)) continue;
          await deleteGithubFile(owner, repo, branch, token, `skills/${agent}/${safeOld}`, `chore: replace ${agent} skill files`);
        }
        for (const item of body.files) {
          const safePath = normalizeSkillPath(item.path);
          if (!/\.(md|txt|json)$/i.test(safePath)) {
            return res.status(400).json({ ok: false, error: `Ekstensi file tidak diizinkan: ${safePath}` });
          }
          const text = String(item.text || "").trim();
          if (!text) {
            return res.status(400).json({ ok: false, error: `Isi file kosong: ${safePath}` });
          }
          await writeGithubBase64(
            owner,
            repo,
            branch,
            token,
            `skills/${agent}/${safePath}`,
            Buffer.from(`${text}\n`, "utf8").toString("base64"),
            `feat: install ${agent} skill file`
          );
        }
      }

      const nextSkill = {
        ...previousSkill,
        ...incomingSkill,
        nama_skill: String(incomingSkill.nama_skill || "Custom Skill").trim().slice(0, 80),
        deskripsi: String(incomingSkill.deskripsi || "").trim().slice(0, 500),
        instruksi_lengkap: String(incomingSkill.instruksi_lengkap || "").slice(0, 30000),
        daftar_file: Array.isArray(incomingSkill.daftar_file) ? incomingSkill.daftar_file : (previousSkill.daftar_file || []),
        updated_at: new Date().toISOString()
      };
      const nextSkills = { ...currentSkills, [agent]: nextSkill };
      await writeGithubBase64(
        owner,
        repo,
        branch,
        token,
        "skills_agen.json",
        Buffer.from(`${JSON.stringify(nextSkills, null, 2)}\n`, "utf8").toString("base64"),
        String(body.message || `feat: configure ${agent} custom skill`)
      );
      return res.status(200).json({ ok: true, skills: nextSkills, skill: nextSkill });
    }

    if (action === "reset_skill") {
      const agent = String(body.agent || query.agent || "").toLowerCase();
      if (!VALID_AGENTS.has(agent)) {
        return res.status(400).json({ ok: false, error: "Nama agen tidak valid." });
      }
      const currentSkills = (await readGithubJson(owner, repo, branch, token, "skills_agen.json")) || {};
      const previous = currentSkills[agent] && typeof currentSkills[agent] === "object" ? currentSkills[agent] : {};
      const nextSkill = {
        nama_skill: "Default",
        deskripsi: `Instruksi bawaan agen ${agent}.`,
        instruksi_lengkap: "",
        daftar_file: [],
        updated_at: new Date().toISOString()
      };
      const nextSkills = { ...currentSkills, [agent]: nextSkill };
      await writeGithubBase64(
        owner,
        repo,
        branch,
        token,
        "skills_agen.json",
        Buffer.from(`${JSON.stringify(nextSkills, null, 2)}\n`, "utf8").toString("base64"),
        `chore: reset ${agent} custom skill`
      );
      for (const oldName of Array.isArray(previous.daftar_file) ? previous.daftar_file : []) {
        const safePath = normalizeSkillPath(oldName);
        if (/\.(md|txt|json)$/i.test(safePath)) {
          await deleteGithubFile(owner, repo, branch, token, `skills/${agent}/${safePath}`, `chore: remove ${agent} skill file`);
        }
      }
      return res.status(200).json({ ok: true, skills: nextSkills, skill: nextSkill });
    }

    if (action === "upload_voice") {
      const fileName = String(body.fileName || "").trim();
      const audioBase64 = String(body.audioBase64 || "").replace(/\s+/g, "");
      const extMatch = fileName.match(/\.(mp3|wav|ogg|m4a)$/i);
      if (!extMatch || !audioBase64) {
        return res.status(400).json({ ok: false, error: "Pilih file audio .mp3, .wav, .ogg, atau .m4a yang valid." });
      }
      const audioBytes = Buffer.from(audioBase64, "base64");
      if (!audioBytes.length || audioBytes.length > 15 * 1024 * 1024) {
        return res.status(400).json({ ok: false, error: "Ukuran sampel suara harus antara 1 byte dan 15 MB." });
      }
      const ext = `.${extMatch[1].toLowerCase()}`;
      const targetPath = `assets/voice_sample${ext}`;
      const previous = (await readGithubJson(owner, repo, branch, token, "config/voice_settings.json")) || {};
      if (previous.sample_path && previous.sample_path !== targetPath && /^assets\/voice_sample\./i.test(previous.sample_path)) {
        await deleteGithubFile(owner, repo, branch, token, previous.sample_path, "chore: replace Raka voice sample");
      }
      await writeGithubBase64(
        owner,
        repo,
        branch,
        token,
        targetPath,
        audioBase64,
        `feat: upload Raka voice sample (${fileName.slice(0, 80)})`
      );
      const updatedVoice = {
        ...previous,
        active: true,
        nama_sampel: fileName.slice(0, 80),
        file_name: fileName.slice(0, 80),
        sample_path: targetPath,
        updated_at: new Date().toISOString()
      };
      await writeGithubBase64(
        owner,
        repo,
        branch,
        token,
        "config/voice_settings.json",
        Buffer.from(`${JSON.stringify(updatedVoice, null, 2)}\n`, "utf8").toString("base64"),
        "feat: update Raka voice settings"
      );
      return res.status(200).json({ ok: true, voice: updatedVoice });
    }

    if (action === "reset_voice") {
      const previous = (await readGithubJson(owner, repo, branch, token, "config/voice_settings.json")) || {};
      const updatedVoice = {
        ...previous,
        active: false,
        nama_sampel: "Default",
        file_name: "",
        sample_path: "",
        updated_at: new Date().toISOString()
      };
      await writeGithubBase64(
        owner,
        repo,
        branch,
        token,
        "config/voice_settings.json",
        Buffer.from(`${JSON.stringify(updatedVoice, null, 2)}\n`, "utf8").toString("base64"),
        "chore: reset Raka voice sample to default"
      );
      if (previous.sample_path && /^assets\/voice_sample\./i.test(previous.sample_path)) {
        await deleteGithubFile(owner, repo, branch, token, previous.sample_path, "chore: remove Raka voice sample");
      }
      return res.status(200).json({ ok: true, voice: updatedVoice });
    }

    return res.status(400).json({ ok: false, error: `Aksi tidak dikenal: ${action}` });
  } catch (error) {
    console.error("repo-sync error:", error);
    return res.status(500).json({ ok: false, error: error.message || "Gagal menyinkronkan ke GitHub." });
  }
};
