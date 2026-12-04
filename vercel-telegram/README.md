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

GitHub Actions runs the production pipeline without opening `index.html`.
Successful runs create and send `output/paket_jadi_gini.txt` and the Edge TTS
Indonesian voice-over `output/raka_vo.mp3` to the configured Telegram group.

The quota is two production attempts per WIB calendar day. A reservation is
made before production and released if generation or packaging fails. If the
package is already recorded but Telegram delivery fails, the quota remains
used to prevent a duplicate production. Topic history is kept
without a rolling limit in `riwayat_topik.json`; the existing entries from
`riwayat_topik.txt` are migrated as seed topics. New automatically selected
topics are checked semantically against the full history, with up to three
topic-generation attempts. Manually supplied topics skip the duplicate gate.

GitHub Actions secrets for Gemini and Telegram output must also be configured
in the `Kantor-AI` repository.
