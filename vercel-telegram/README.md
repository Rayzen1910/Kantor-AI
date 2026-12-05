# Telegram webhook for Kantor-AI

This folder is the Vercel project root for the Telegram webhook. It verifies
Telegram's webhook secret and the allowed Telegram user before dispatching a
GitHub Actions event. GitHub Actions reserves the daily quota in
`kuota_harian.json` with compare-and-swap updates through the GitHub Contents
API, preventing concurrent requests from exceeding the limit. Completed topic
history is also appended through the Contents API so concurrent runs do not
overwrite one another's entries.

## Deploy

1. Import the repository into Vercel and set the project Root Directory to
   `vercel-telegram`.
2. Add these Vercel environment variables:
   - `BOT_TOKEN`: Telegram bot token; use the same value as the GitHub
     `BOT_NARA` secret.
   - `ALLOWED_USER_ID`: Telegram numeric user ID allowed to issue commands.
   - `TELEGRAM_WEBHOOK_SECRET`: random value containing only letters, digits,
     `_`, and `-` (1-256 characters).
   - `GH_OWNER`: GitHub owner, for example `Rayzen1910`.
   - `GH_REPO`: repository name, for example `Kantor-AI`.
   - `GH_PAT`: token with repository contents and workflow/dispatch write
     permissions. Keep it only in Vercel environment variables.
   - `GH_BRANCH` (optional): quota branch; defaults to `main`.
3. Deploy, then register the Telegram webhook using the deployment URL and
   the same webhook secret:

   `https://api.telegram.org/bot<BOT_TOKEN>/setWebhook?url=https://<VERCEL_DOMAIN>/api/telegram&secret_token=<TELEGRAM_WEBHOOK_SECRET>`

## Commands

Send these commands in a direct chat with the bot; production status and video
previews are still sent to the configured Telegram group.

- `/buat_video` or `/buat_video <topik>` starts a production request.
- `/kuota` reports today's quota in WIB.
- `/status` reports live agent status, the approval gate, today's quota, and the next scheduled upload.
- `/approve` starts the approval workflow for the current rendered preview.
- `/reject` closes the current approval queue without uploading the video.
- Send a video with caption `/set_referensi` to analyze and update the
  original visual direction used by the renderer.

GitHub Actions runs the production pipeline without opening `index.html` or
assembling the video manually. It generates per-phrase Indonesian Edge TTS,
renders a 1080x1920 MP4 with Pillow and FFmpeg, and sends a preview to the
configured Telegram group. Each successful agent stage updates
`status_kantor.json` through GitHub Contents API, keeping the latest 30 WIB
activity messages for the lightweight root dashboard. The renderer enforces a
strict 15,000,000-byte limit.

The rendered video is **not uploaded automatically**. It is recorded in
`pending_upload.json` with `WAITING_APPROVAL`; approve it with `/approve` or the
inline button on the Telegram preview, or reject it with `/reject`. Approval
triggers `.github/workflows/approve_yt.yml`, which uploads the approved Telegram
file and selects the next valid peak-hour slot. The scheduler enforces at most
one YouTube upload per WIB date. A new production is held while a preview is
waiting for approval, preventing the single pending record from being replaced.
Reference videos update `style_referensi.json` through the Gemini File API;
the built-in initial visual guide uses general cutout-motion-graphic traits.

The quota is two production attempts per WIB calendar day. A reservation is
made before production and released if generation or packaging fails. If the
package is already recorded but Telegram delivery fails, the quota remains
used to prevent a duplicate production. Topic history is kept
without a rolling limit in `riwayat_topik.json`; the existing entries from
`riwayat_topik.txt` are migrated as seed topics. New automatically selected
topics are checked semantically against the full history, with up to three
topic-generation attempts. Manually supplied topics are also checked and
produce a warning if similar, but production continues.

GitHub Actions secrets for Gemini and Telegram output must also be configured
in the `Kantor-AI` repository.

To schedule an assembled video, send an `.mp4` video to the bot from the
allowed Telegram account. An optional caption becomes the YouTube title.
The hosted Telegram Bot API limits bot downloads to 20 MB; larger files must
be compressed before sending or handled through a separately configured local
Bot API server.
Configure the repository secrets `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, and
`YT_REFRESH_TOKEN` for a YouTube OAuth client with upload and read access.
The upload workflow compares average views for older channel videos by their
WIB publication hour, selects an available 05:00, 09:00, 12:00, 17:00, or
21:00 slot, and keeps at most one scheduled video per WIB date in
`jadwal_upload.json`.

The repository-root `index.html` is a lightweight, mobile-first dashboard with
no 3D canvas or third-party JavaScript. It reads public production JSON and
`style_referensi.json` without a GitHub token and refreshes every 10 seconds.
Dashboard actions open Telegram with `/buat_video`, `/approve`, or `/reject`
prefilled; the user must send the command in Telegram. This avoids exposing a
GitHub PAT in browser storage. GitHub PAT and dispatch permissions remain only
in Vercel server environment variables.
