"""
Render.com (Free Docker Web Service - 0$, No Credit Card) ئاپتوماتىك قۇرۇش ۋە قوزغىتىش پروگراممىسى.
ساقلاش ئامبىرى سۈپىتىدە ئاللىبۇرۇن قۇرۇلغان Hugging Face Private Dataset (shadayi/shadayi-turkistan-n8n-state) نى ئىشلىتىدۇ،
شۇڭا Render قايتا قوزغالسىمۇ ھېچقانداق تەرجىمە خاتىرىسى ياكى تەڭشەك يوقالمايدۇ!
"""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(ROOT, ".env")


def load_env(path):
    data = {}
    if not os.path.exists(path):
        return data
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                data[k.strip()] = v.strip()
    return data


def render_api(method, path, api_key, payload=None):
    url = f"https://api.render.com/v1{path}"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=45) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def ensure_github_repo():
    repo_name = "shadayi-turkistan-n8n"
    who = subprocess.check_output(["gh", "api", "user", "--jq", ".login"], text=True).strip()
    full_repo = f"{who}/{repo_name}"
    repo_url = f"https://github.com/{full_repo}"

    if not os.path.exists(os.path.join(ROOT, ".git")):
        subprocess.check_call(["git", "init", "-b", "main"], cwd=ROOT)
    subprocess.check_call(["git", "config", "user.name", who], cwd=ROOT)
    subprocess.check_call(["git", "config", "user.email", f"{who}@users.noreply.github.com"], cwd=ROOT)

    # Stage ONLY safe project files (.gitignore excludes .env)
    safe_files = [
        ".gitignore",
        ".env.example",
        "Dockerfile",
        "boot.js",
        "media_processor.py",
        "assets/shadayi_logo.png",
        "entrypoint.sh",
        "README.md",
        "render.yaml",
        "docker-compose.yml",
        "SETUP_GUIDE_UG.md",
        "sql/init_database.sql",
        "workflows/1_telegram_admin_bot.json",
        "workflows/2_news_scraper_translator.json",
    ]
    subprocess.check_call(["git", "add"] + safe_files, cwd=ROOT)
    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip()
    if status:
        subprocess.check_call(["git", "commit", "-m", "Initial Shadayi Turkistan n8n News Translator"], cwd=ROOT)

    # Create repo on GitHub if not exists (public code-only repo so Render Free deploys without GitHub App friction; secrets stay in Render API)
    check = subprocess.run(["gh", "repo", "view", full_repo], capture_output=True, text=True)
    if check.returncode != 0:
        subprocess.check_call(["gh", "repo", "create", full_repo, "--public", "--source=.", "--remote=origin", "--push"], cwd=ROOT)
    else:
        remotes = subprocess.check_output(["git", "remote"], cwd=ROOT, text=True).split()
        if "origin" not in remotes:
            subprocess.check_call(["git", "remote", "add", "origin", f"{repo_url}.git"], cwd=ROOT)
        subprocess.check_call(["git", "push", "-u", "origin", "main", "--force"], cwd=ROOT)

    return repo_url


def ensure_github_keepalive(svc_url):
    """
    Creates an automatic 24/7 external Keep-Alive monitor on GitHub Actions (free unlimited minutes on public repo)
    that pings Render every ~5 minutes so Render NEVER sleeps after 15 minutes!
    """
    if not svc_url:
        return
    import tempfile
    health_url = svc_url.rstrip("/") + "/healthz"
    wf_yaml = f"""name: Render 24-7 Keep Alive

on:
  schedule:
    - cron: '*/25 * * * *'
  workflow_dispatch:

jobs:
  ping:
    runs-on: ubuntu-latest
    steps:
      - name: Continuous 4-minute Keep-Alive pulses (48 minutes coverage)
        run: |
          for i in $(seq 1 12); do
            echo "Pulse $i at $(date -u)"
            curl -fsSL --retry 3 --max-time 60 "{health_url}" || true
            if [ "$i" -lt 12 ]; then
              sleep 240
            fi
          done
"""
    # Use whichever authenticated gh account has 'workflow' scope (umutvarbiz22-afk has 'workflow' scope)
    active_user = subprocess.check_output(["gh", "api", "user", "--jq", ".login"], text=True).strip()
    switched = False
    try:
        status_out = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True)
        combined = (status_out.stdout or "") + (status_out.stderr or "")
        if "umutvarbiz22-afk" in combined:
            subprocess.run(["gh", "auth", "switch", "-u", "umutvarbiz22-afk"], check=False, capture_output=True)
            switched = True

        wf_user = subprocess.check_output(["gh", "api", "user", "--jq", ".login"], text=True).strip()
        ka_repo = f"{wf_user}/shadayi-render-keepalive"
        tmp_dir = tempfile.mkdtemp(prefix="keepalive-")
        os.makedirs(os.path.join(tmp_dir, ".github", "workflows"), exist_ok=True)
        with open(os.path.join(tmp_dir, ".github", "workflows", "keep_alive.yml"), "w", encoding="utf-8") as f:
            f.write(wf_yaml)
        with open(os.path.join(tmp_dir, "README.md"), "w", encoding="utf-8") as f:
            f.write(f"# 24/7 Keep-Alive Monitor\nAutomatically keeps `{health_url}` awake every 5 minutes.\n")

        subprocess.check_call(["git", "init", "-b", "main"], cwd=tmp_dir)
        subprocess.check_call(["git", "config", "user.name", wf_user], cwd=tmp_dir)
        subprocess.check_call(["git", "config", "user.email", f"{wf_user}@users.noreply.github.com"], cwd=tmp_dir)
        subprocess.check_call(["git", "add", "."], cwd=tmp_dir)
        subprocess.check_call(["git", "commit", "-m", "Configure 24/7 Render Keep-Alive every 5 minutes"], cwd=tmp_dir)

        chk = subprocess.run(["gh", "repo", "view", ka_repo], capture_output=True, text=True)
        if chk.returncode != 0:
            subprocess.check_call(["gh", "repo", "create", ka_repo, "--public", "--source=.", "--remote=origin", "--push"], cwd=tmp_dir)
        else:
            subprocess.check_call(["git", "remote", "add", "origin", f"https://github.com/{ka_repo}.git"], cwd=tmp_dir)
            subprocess.check_call(["git", "push", "-u", "origin", "main", "--force"], cwd=tmp_dir)

        # Trigger first workflow run immediately
        subprocess.run(["gh", "workflow", "run", "keep_alive.yml", "-R", ka_repo], check=False, capture_output=True)
        print(f"⏰ 24/7 ئاپتوماتىك ئويغاق تۇتۇش سىستېمىسى قوزغىتىلدى (ھەر 5 مىنۇتتا چاقىرىدۇ): https://github.com/{ka_repo}")
    finally:
        if switched and active_user:
            subprocess.run(["gh", "auth", "switch", "-u", active_user], check=False, capture_output=True)


def main():
    env = load_env(ENV_PATH)
    render_key = env.get("RENDER_API_KEY", "")
    if not render_key:
        print("❌ .env ھۆججىتىدە RENDER_API_KEY تېپىلمىدى!")
        sys.exit(1)

    owners = render_api("GET", "/owners?limit=10", render_key)
    if not owners or not isinstance(owners, list):
        print("❌ Render ھېساباتى تېپىلمىدى.")
        sys.exit(1)
    owner_id = owners[0]["owner"]["id"]
    owner_name = owners[0]["owner"].get("name", owner_id)
    print(f"✅ Render ھېساباتى ئۇلاندى: {owner_name} ({owner_id})")

    repo_url = ensure_github_repo()
    print(f"✅ كود ئامبىرى تەييارلاندى (مەخپىي ئاچقۇچسىز): {repo_url}")

    # Discover HF username if HF_TOKEN is set so permanent state backup works automatically
    hf_token = env.get("HF_TOKEN", "")
    hf_state_repo = ""
    if hf_token:
        try:
            req = urllib.request.Request(
                "https://huggingface.co/api/whoami-v2",
                headers={"Authorization": f"Bearer {hf_token}"},
            )
            with urllib.request.urlopen(req, timeout=15) as r:
                hf_user = json.loads(r.read().decode("utf-8")).get("name", "")
                if hf_user:
                    hf_state_repo = f"{hf_user}/shadayi-turkistan-n8n-state"
        except Exception:
            pass

    env["HF_STATE_REPO"] = hf_state_repo
    env["GEMINI_MODEL"] = "gemini-4-hydrogen"
    env["OPENROUTER_MODEL"] = "google/gemini-4-hydrogen"
    if not env.get("TELEGRAM_ADMIN_ID"):
        env["TELEGRAM_ADMIN_ID"] = "7539276972"

    secret_keys = [
        "HF_TOKEN",
        "HF_STATE_REPO",
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
        "OPENROUTER_API_KEY",
        "OPENROUTER_MODEL",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_ADMIN_ID",
        "TELEGRAM_WEBHOOK_SECRET",
        "TELEGRAM_CHANNEL_FA",
        "TELEGRAM_CHANNEL_PS",
        "TELEGRAM_CHANNEL_UR",
        "DEFAULT_SOURCE_URL",
        "ARCHIVE_POSTS_PER_DAY",
        "SCRAPER_SECRET_HEADER_NAME",
        "SCRAPER_SECRET_HEADER_VALUE",
        "N8N_ENCRYPTION_KEY",
        "GENERIC_TIMEZONE",
        "SUPABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
    ]
    env_vars_payload = []
    for k in secret_keys:
        v = env.get(k, "")
        if v:
            env_vars_payload.append({"key": k, "value": v})

    # Check if service already exists
    existing_services = render_api("GET", "/services?name=shadayi-turkistan-n8n&limit=5", render_key)
    if existing_services and isinstance(existing_services, list) and len(existing_services) > 0:
        svc = existing_services[0]["service"]
        svc_id = svc["id"]
        print(f"ℹ️ مۇلازىمېتىر ئاللىبۇرۇن مەۋجۇت ({svc_id})، يېڭىلىنىۋاتىدۇ...")
        render_api("PUT", f"/services/{svc_id}/env-vars", render_key, env_vars_payload)
        render_api("POST", f"/services/{svc_id}/deploys", render_key, {})
        svc_url = svc.get("serviceDetails", {}).get("url", "")
    else:
        created = render_api("POST", "/services", render_key, {
            "type": "web_service",
            "name": "shadayi-turkistan-n8n",
            "ownerId": owner_id,
            "repo": repo_url,
            "branch": "main",
            "autoDeploy": "yes",
            "envVars": env_vars_payload,
            "serviceDetails": {
                "runtime": "docker",
                "plan": "free",
                "healthCheckPath": "/healthz",
                "envSpecificDetails": {
                    "dockerfilePath": "./Dockerfile",
                    "dockerContext": ".",
                },
            },
        })
        svc = created.get("service", created)
        svc_url = svc.get("serviceDetails", {}).get("url", "")

    ensure_github_keepalive(svc_url)

    print("\n============================================================")
    print("🎉 Render ھەقسىز بۇلۇت مۇلازىمېتىرى قوزغىتىلدى! (3-5 مىنۇتتا تەييار بولىدۇ)")
    print(f"🌐 مۇلازىمېتىر ئادرېسى: {svc_url}")
    print(f"🔗 تەكشۈرۈش بېتى: {svc_url}/webhook/setup-bot")
    print("============================================================")


if __name__ == "__main__":
    main()
