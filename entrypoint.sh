#!/bin/sh
set -e

# 1. Port configuration (Hugging Face Spaces uses 7860, Render injects PORT)
export N8N_PORT="${PORT:-${N8N_PORT:-7860}}"
export N8N_LISTEN_ADDRESS="0.0.0.0"

# 2. Automatic Public URL detection for Hugging Face Spaces & Render
if [ -z "$WEBHOOK_URL" ]; then
  if [ -n "$SPACE_HOST" ]; then
    export WEBHOOK_URL="https://${SPACE_HOST}/"
    export N8N_HOST="${SPACE_HOST}"
    export N8N_PROTOCOL="https"
  elif [ -n "$RENDER_EXTERNAL_URL" ]; then
    export WEBHOOK_URL="${RENDER_EXTERNAL_URL}/"
    export N8N_HOST="$(echo "$RENDER_EXTERNAL_URL" | sed -e 's|^https\?://||' -e 's|/.*$||')"
    export N8N_PROTOCOL="https"
  fi
fi

if [ -n "$WEBHOOK_URL" ]; then
  case "$WEBHOOK_URL" in
    */) ;;
    *) export WEBHOOK_URL="${WEBHOOK_URL}/" ;;
  esac
  export N8N_EDITOR_BASE_URL="${WEBHOOK_URL}"
fi

# 3. Core n8n Stability & Environment Settings
export N8N_PROXY_HOPS="${N8N_PROXY_HOPS:-1}"
export N8N_ENFORCE_SETTINGS_FILE_PERMISSIONS="true"
export N8N_BLOCK_ENV_ACCESS_IN_NODE="false"
export NODE_FUNCTION_ALLOW_BUILTIN="*"
export N8N_RUNNERS_ENABLED="${N8N_RUNNERS_ENABLED:-false}"
export EXECUTIONS_DATA_PRUNE="true"
export EXECUTIONS_DATA_MAX_AGE="${EXECUTIONS_DATA_MAX_AGE:-72}"
export EXECUTIONS_DATA_PRUNE_MAX_COUNT="${EXECUTIONS_DATA_PRUNE_MAX_COUNT:-1000}"
export N8N_DIAGNOSTICS_ENABLED="false"
export N8N_PERSONALIZATION_ENABLED="false"
export GENERIC_TIMEZONE="${GENERIC_TIMEZONE:-Asia/Urumqi}"
export TZ="${TZ:-Asia/Urumqi}"

# Optimize Node V8 memory limit automatically on 512MB free containers (Render / Koyeb)
if [ -n "$RENDER" ] || [ -n "$KOYEB_SERVICE_NAME" ]; then
  export NODE_OPTIONS="${NODE_OPTIONS:---max-old-space-size=384}"
fi

if [ "$DB_TYPE" = "postgresdb" ]; then
  export DB_POSTGRESDB_SSL_ENABLED="${DB_POSTGRESDB_SSL_ENABLED:-true}"
  export DB_POSTGRESDB_SSL_REJECT_UNAUTHORIZED="${DB_POSTGRESDB_SSL_REJECT_UNAUTHORIZED:-false}"
fi

STATE_FILE="/home/node/.n8n/translator_state_v2.json"

# 4. Restore permanent state from Private Hugging Face Dataset (if HF_TOKEN & HF_STATE_REPO exist)
if [ -n "$HF_TOKEN" ] && [ -n "$HF_STATE_REPO" ] && [ ! -f "$STATE_FILE" ]; then
  echo "[Persist] Restoring state from private HF dataset ${HF_STATE_REPO}..."
  HTTP_CODE=$(curl -sS -L -w "%{http_code}" -H "Authorization: Bearer ${HF_TOKEN}" \
    "https://huggingface.co/datasets/${HF_STATE_REPO}/resolve/main/translator_state_v2.json" \
    -o "${STATE_FILE}.tmp" || echo "000")
  if [ "$HTTP_CODE" = "200" ] && [ -s "${STATE_FILE}.tmp" ]; then
    mv "${STATE_FILE}.tmp" "$STATE_FILE"
    echo "[Persist] State restored successfully!"
  else
    rm -f "${STATE_FILE}.tmp"
    echo "[Persist] No existing remote state yet (fresh start)."
  fi
fi

# 5. Auto-import and activate workflows if starting on a fresh SQLite container
if [ "$DB_TYPE" != "postgresdb" ] && [ ! -f "/home/node/.n8n/.workflows_bootstrapped" ]; then
  echo "[Bootstrap] Importing and activating n8n workflows automatically..."
  n8n import:workflow --input=/home/node/workflows-templates/1_telegram_admin_bot.json || true
  n8n import:workflow --input=/home/node/workflows-templates/2_news_scraper_translator.json || true
  n8n update:workflow --id=ShadayiAdminBot01 --active=true || n8n update:workflow --all --active=true || true
  n8n update:workflow --id=ShadayiNewsScraper02 --active=true || true
  touch "/home/node/.n8n/.workflows_bootstrapped"
  echo "[Bootstrap] Workflows imported and marked Active!"
fi

echo "===================================================="
echo " Starting Shadayi Turkistan n8n News Translator"
echo " Port        : ${N8N_PORT}"
echo " Webhook URL : ${WEBHOOK_URL:-http://localhost:${N8N_PORT}/}"
echo " Persistence : ${DB_TYPE:-SQLite + HF Private Dataset (${HF_STATE_REPO:-local})}"
echo "===================================================="

# 6. Background tasks: Register Telegram Webhook & Sync state backups every 3 minutes
(
  sleep 18
  if [ -n "$TELEGRAM_BOT_TOKEN" ] && [ -n "$WEBHOOK_URL" ]; then
    SECRET_PARAM=""
    if [ -n "$TELEGRAM_WEBHOOK_SECRET" ]; then
      SECRET_PARAM="&secret_token=${TELEGRAM_WEBHOOK_SECRET}"
    fi
    TARGET_HOOK="${WEBHOOK_URL}webhook/telegram-news-bot"
    curl -sS -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/setWebhook?url=${TARGET_HOOK}${SECRET_PARAM}&drop_pending_updates=false" >/dev/null 2>&1 || true
    echo "[Init] Telegram webhook bound to ${TARGET_HOOK}"
  fi

  # External HTTPS Keep-Alive loop every 8 minutes (prevents 15-min idle sleep)
  if [ -n "$WEBHOOK_URL" ]; then
    (
      while true; do
        sleep 480
        curl -sS -m 20 "${WEBHOOK_URL}healthz" >/dev/null 2>&1 || true
      done
    ) &
  fi

  if [ -n "$HF_TOKEN" ] && [ -n "$HF_STATE_REPO" ]; then
    LAST_HASH=""
    while true; do
      sleep 180
      if [ -f "$STATE_FILE" ]; then
        CUR_HASH=$(md5sum "$STATE_FILE" | awk '{print $1}')
        if [ "$CUR_HASH" != "$LAST_HASH" ]; then
          node -e '
            const fs = require("fs");
            const b64 = fs.readFileSync(process.argv[1]).toString("base64");
            const lines = [
              JSON.stringify({ key: "header", value: { summary: "Auto-sync translator state" } }),
              JSON.stringify({ key: "file", value: { content: b64, path: "translator_state_v2.json", encoding: "base64" } })
            ].join("\n") + "\n";
            fetch(`https://huggingface.co/api/datasets/${process.env.HF_STATE_REPO}/commit/main`, {
              method: "POST",
              headers: { "Authorization": `Bearer ${process.env.HF_TOKEN}`, "Content-Type": "application/x-ndjson" },
              body: lines
            }).then(r => { if (r.ok) console.log("[Persist] Synced state to HF private dataset"); }).catch(() => {});
          ' "$STATE_FILE" && LAST_HASH="$CUR_HASH"
        fi
      fi
    done
  fi
) &

exec n8n start
