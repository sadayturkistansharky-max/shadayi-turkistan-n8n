/**
 * Lightweight Pure Node.js Bootstrapper for Shadayi Turkistan n8n Server
 * Engineered for 512MB Free Cloud Containers (Render / Koyeb) + HF Private Dataset Persistence.
 */
const fs = require('fs');
const http = require('http');
const path = require('path');
const crypto = require('crypto');
const { spawn, spawnSync } = require('child_process');

const N8N_DIR = process.env.N8N_USER_FOLDER || '/home/node/.n8n';
const TEMPLATES_DIR = '/home/node/workflows-templates';
const STATE_FILE = path.join(N8N_DIR, 'translator_state_v2.json');
const BOOTSTRAP_MARKER = path.join(N8N_DIR, '.workflows_bootstrapped_v4');

function ensureEnvDefaults() {
  const port = process.env.PORT || process.env.N8N_PORT || '7860';
  process.env.N8N_PORT = String(port);
  process.env.N8N_LISTEN_ADDRESS = '0.0.0.0';

  if (!process.env.WEBHOOK_URL) {
    if (process.env.SPACE_HOST) {
      process.env.WEBHOOK_URL = `https://${process.env.SPACE_HOST}/`;
      process.env.N8N_HOST = process.env.SPACE_HOST;
      process.env.N8N_PROTOCOL = 'https';
    } else if (process.env.RENDER_EXTERNAL_URL) {
      const clean = process.env.RENDER_EXTERNAL_URL.replace(/\/+$/, '');
      process.env.WEBHOOK_URL = `${clean}/`;
      process.env.N8N_HOST = clean.replace(/^https?:\/\//, '');
      process.env.N8N_PROTOCOL = 'https';
    }
  }

  if (process.env.WEBHOOK_URL) {
    if (!process.env.WEBHOOK_URL.endsWith('/')) {
      process.env.WEBHOOK_URL += '/';
    }
    process.env.N8N_EDITOR_BASE_URL = process.env.WEBHOOK_URL;
  }

  process.env.N8N_PROXY_HOPS = process.env.N8N_PROXY_HOPS || '1';
  process.env.N8N_ENFORCE_SETTINGS_FILE_PERMISSIONS = 'true';
  process.env.N8N_BLOCK_ENV_ACCESS_IN_NODE = 'false';
  process.env.NODE_FUNCTION_ALLOW_BUILTIN = '*';
  // Keep Code nodes in-process so a second 240MB Task Runner process is not spawned on 512MB RAM
  process.env.N8N_RUNNERS_ENABLED = 'false';
  process.env.N8N_DIAGNOSTICS_ENABLED = 'false';
  process.env.N8N_PERSONALIZATION_ENABLED = 'false';
  process.env.N8N_VERSION_NOTIFICATIONS_ENABLED = 'false';
  process.env.N8N_TEMPLATES_ENABLED = 'false';
  process.env.EXECUTIONS_DATA_PRUNE = 'true';
  process.env.EXECUTIONS_DATA_SAVE_ON_SUCCESS = 'none';
  process.env.EXECUTIONS_DATA_MAX_AGE = '24';
  process.env.EXECUTIONS_DATA_PRUNE_MAX_COUNT = '200';
  process.env.GENERIC_TIMEZONE = process.env.GENERIC_TIMEZONE || 'Asia/Urumqi';
  process.env.TZ = process.env.TZ || 'Asia/Urumqi';

  if (process.env.RENDER || process.env.KOYEB_SERVICE_NAME) {
    process.env.NODE_OPTIONS = '--max-old-space-size=320';
  }

  if (process.env.DB_TYPE === 'postgresdb') {
    process.env.DB_POSTGRESDB_SSL_ENABLED = process.env.DB_POSTGRESDB_SSL_ENABLED || 'true';
    process.env.DB_POSTGRESDB_SSL_REJECT_UNAUTHORIZED = process.env.DB_POSTGRESDB_SSL_REJECT_UNAUTHORIZED || 'false';
  }
}

async function restoreStateFromHf() {
  const token = (process.env.HF_TOKEN || '').trim();
  const repo = (process.env.HF_STATE_REPO || '').trim();
  if (!token || !repo || fs.existsSync(STATE_FILE)) return;

  console.log(`[Persist] Checking permanent backup in ${repo}...`);
  try {
    const res = await fetch(`https://huggingface.co/datasets/${repo}/resolve/main/translator_state_v2.json`, {
      headers: { 'Authorization': `Bearer ${token}` },
      redirect: 'follow',
    });
    if (res.ok) {
      const txt = await res.text();
      JSON.parse(txt);
      fs.mkdirSync(N8N_DIR, { recursive: true });
      fs.writeFileSync(STATE_FILE, txt, 'utf8');
      console.log('[Persist] State restored from HF private dataset!');
    } else {
      console.log(`[Persist] Fresh state (${res.status}).`);
    }
  } catch (e) {
    console.warn('[Persist] State restore skipped:', e.message);
  }
}

function runN8nCli(args) {
  const cliEnv = Object.assign({}, process.env, { NODE_OPTIONS: '--max-old-space-size=256' });
  const res = spawnSync('n8n', args, {
    stdio: 'inherit',
    env: cliEnv,
  });
  return res.status === 0;
}

function bootstrapWorkflowsIfNeeded() {
  fs.mkdirSync(N8N_DIR, { recursive: true });
  if (process.env.DB_TYPE !== 'postgresdb' && !fs.existsSync(BOOTSTRAP_MARKER)) {
    console.log('[Bootstrap] Importing and activating both workflows in batch...');
    runN8nCli(['import:workflow', '--separate', `--input=${TEMPLATES_DIR}`]);
    runN8nCli(['update:workflow', '--all', '--active=true']);
    fs.writeFileSync(BOOTSTRAP_MARKER, new Date().toISOString(), 'utf8');
    console.log('[Bootstrap] Workflows imported and marked Active!');
  }
}

async function waitForHealthAndBindTelegram() {
  const port = process.env.N8N_PORT || '7860';
  const localHealth = `http://127.0.0.1:${port}/healthz`;
  for (let i = 0; i < 60; i++) {
    await new Promise(r => setTimeout(r, 2000));
    try {
      const r = await fetch(localHealth);
      if (r.ok) break;
    } catch (_) {}
  }

  const botToken = (process.env.TELEGRAM_BOT_TOKEN || '').trim();
  const webhookBase = (process.env.WEBHOOK_URL || '').trim();
  const secret = (process.env.TELEGRAM_WEBHOOK_SECRET || '').trim();

  if (botToken && webhookBase) {
    const hookUrl = `${webhookBase}webhook/telegram-news-bot`;
    try {
      const r = await fetch(`https://api.telegram.org/bot${botToken}/setWebhook`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          url: hookUrl,
          allowed_updates: ['message', 'callback_query'],
          drop_pending_updates: false,
          ...(secret ? { secret_token: secret } : {}),
        }),
      });
      const d = await r.json();
      console.log('[Telegram] setWebhook result:', d.ok, hookUrl);
    } catch (e) {
      console.warn('[Telegram] setWebhook warning:', e.message);
    }
  }
}

function startBackgroundLoops() {
  const token = (process.env.HF_TOKEN || '').trim();
  const repo = (process.env.HF_STATE_REPO || '').trim();
  const webhookBase = (process.env.WEBHOOK_URL || '').trim();

  if (token && repo) {
    let lastHash = '';
    setInterval(async () => {
      try {
        if (!fs.existsSync(STATE_FILE)) return;
        const buf = fs.readFileSync(STATE_FILE);
        const curHash = crypto.createHash('sha256').update(buf).digest('hex');
        if (curHash === lastHash) return;

        const ndjson = [
          JSON.stringify({ key: 'header', value: { summary: 'Auto-sync translator state' } }),
          JSON.stringify({ key: 'file', value: { content: buf.toString('base64'), path: 'translator_state_v2.json', encoding: 'base64' } }),
        ].join('\n') + '\n';

        const r = await fetch(`https://huggingface.co/api/datasets/${repo}/commit/main`, {
          method: 'POST',
          headers: {
            'Authorization': `Bearer ${token}`,
            'Content-Type': 'application/x-ndjson',
          },
          body: ndjson,
        });
        if (r.ok) {
          lastHash = curHash;
          console.log('[Persist] State backed up to HF dataset.');
        }
      } catch (_) {}
    }, 180 * 1000);
  }

  if (webhookBase) {
    setInterval(() => {
      fetch(`${webhookBase}healthz`).catch(() => {});
    }, 480 * 1000);
  }
}

(async () => {
  ensureEnvDefaults();
  const port = Number(process.env.N8N_PORT || '7860');

  // Hold port open during initial 15s CLI workflow import so Render port-scanner succeeds immediately
  const preServer = http.createServer((req, res) => {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end('{"status":"starting"}');
  });
  await new Promise(resolve => preServer.listen(port, '0.0.0.0', resolve));

  await restoreStateFromHf();
  bootstrapWorkflowsIfNeeded();

  await new Promise(resolve => preServer.close(resolve));

  console.log('====================================================');
  console.log(' Starting Shadayi Turkistan n8n (Lightweight 1.120.4)');
  console.log(' Port        :', port);
  console.log(' Webhook URL :', process.env.WEBHOOK_URL || '(local)');
  console.log(' HF Backup   :', process.env.HF_STATE_REPO || '(disabled)');
  console.log('====================================================');

  const child = spawn('n8n', ['start'], {
    stdio: 'inherit',
    env: process.env,
  });

  process.on('SIGTERM', () => child.kill('SIGTERM'));
  process.on('SIGINT', () => child.kill('SIGINT'));
  child.on('exit', (code) => process.exit(code ?? 0));

  waitForHealthAndBindTelegram();
  startBackgroundLoops();
})();
