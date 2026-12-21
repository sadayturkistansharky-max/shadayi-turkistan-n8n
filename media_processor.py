#!/usr/bin/env python3
"""
Shadayi Turkistan — AI Vision Image & Video Re-Branding & 3-Language Localizer (v2 HD)
--------------------------------------------------------------------------------------
Upgrades in v2:
  1. Universal Image Format Normalization: Converts PNG, WebP, RGBA, CMYK, BMP -> clean RGB JPEG
     in memory before Vision API calls (eliminates all PNG/WebP mimeType 400 errors!).
  2. Gradient & Multi-Color Banner Support: Column-wise local background reconstruction handles
     solid red cards, slanted badges, AND purple-to-blue gradient headline strips with white or
     golden-yellow Uyghur/Arabic/Turkish text.
  3. High-Definition Vivid Logo Stamping: Full-resolution 866x705 opaque master logo, 20% width,
     universal contrast glow/shadow for both dark & light backgrounds, UnsharpMask crispness, and
     4:4:4 full-chroma JPEG encoding (quality=96, subsampling=0).
  4. Official Language Website Branding on Media & Text:
     - fa: https://sadaye-turkistansharqi.com/fa  (sadaye-turkistansharqi.com/fa)
     - ps: https://sadaye-turkistansharqi.com/ps  (sadaye-turkistansharqi.com/ps)
     - ur: https://sadaye-turkistansharqi.com/ur  (sadaye-turkistansharqi.com/ur)
"""

import base64
import gc
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

# Acquire single-worker lock BEFORE importing NumPy/PIL/Cairo/Pango so queued processes never double RAM!
_EARLY_LOCK_HANDLE = None
if __name__ == "__main__":
    try:
        _lock_path = os.path.join(tempfile.gettempdir(), "shadayi_media_processor.lock")
        _EARLY_LOCK_HANDLE = open(_lock_path, "w")
        import fcntl
        fcntl.flock(_EARLY_LOCK_HANDLE.fileno(), fcntl.LOCK_EX)
    except Exception:
        pass

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HAS_PANGOCAIRO = False
try:
    import cairo
    import gi
    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Pango, PangoCairo
    HAS_PANGOCAIRO = True
except Exception:
    HAS_PANGOCAIRO = False

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_LOGO_PATH = os.path.join(SCRIPT_DIR, "assets", "shadayi_logo.png")
if not os.path.exists(DEFAULT_LOGO_PATH) and os.path.exists("/home/node/assets/shadayi_logo.png"):
    DEFAULT_LOGO_PATH = "/home/node/assets/shadayi_logo.png"

LANG_SITE_URLS = {
    "fa": ("https://sadaye-turkistansharqi.com/fa", "sadaye-turkistansharqi.com/fa"),
    "ps": ("https://sadaye-turkistansharqi.com/ps", "sadaye-turkistansharqi.com/ps"),
    "ur": ("https://sadaye-turkistansharqi.com/ur", "sadaye-turkistansharqi.com/ur"),
}

COMMENT_BTN_LABELS = {
    "fa": "💬 ثبت نظر و مشاهده نظرات (0)",
    "ps": "💬 نظر ورکول او نظرونه کتل (0)",
    "ur": "💬 تبصرہ کریں اور تبصرے دیکھیں (0)",
}

ALBUM_COMMENT_BAR_PROMPTS = {
    "fa": "💬 دیدگاه خود را بنویسید یا نظرات مخاطبان را ببینید 👇",
    "ps": "💬 خپل نظر ولیکئ یا د نورو لوستونکو نظرونه وګورئ 👇",
    "ur": "💬 اپنا تبصرہ لکھیں یا دیگر قارئین کے تبصرے دیکھیں 👇",
}

_CACHED_BOT_USERNAME = ""


def resolve_bot_username(bot_token, explicit_username=""):
    global _CACHED_BOT_USERNAME
    clean_exp = (explicit_username or "").strip().lstrip("@")
    if clean_exp:
        _CACHED_BOT_USERNAME = clean_exp
        return clean_exp
    if _CACHED_BOT_USERNAME:
        return _CACHED_BOT_USERNAME
    try:
        resp = tg_send_json(bot_token, "getMe", {})
        if resp.get("ok") and resp.get("result", {}).get("username"):
            _CACHED_BOT_USERNAME = resp["result"]["username"].strip()
            return _CACHED_BOT_USERNAME
    except Exception:
        pass
    return "shadayi_turkistanbot"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


# ==============================================================================
# HTTP & DOWNLOAD HELPERS
# ==============================================================================

def http_request(url, method="GET", headers=None, data=None, timeout=75):
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, dict(resp.headers), resp.read()


def download_media_to_file(source, bot_token, dest_path, referer="", max_bytes=38 * 1024 * 1024):
    if source.startswith("tgfile:"):
        file_id = source.split(":", 1)[1]
        _, _, raw = http_request(
            f"https://api.telegram.org/bot{bot_token}/getFile?file_id={urllib.parse.quote(file_id)}",
            timeout=25,
        )
        info = json.loads(raw.decode("utf-8"))
        if not info.get("ok") or not info.get("result", {}).get("file_path"):
            raise RuntimeError(f"Telegram getFile failed: {info}")
        file_size = int(info["result"].get("file_size") or 0)
        if file_size > max_bytes:
            raise RuntimeError(f"Telegram file exceeds size cap ({file_size} > {max_bytes})")
        dl_url = f"https://api.telegram.org/file/bot{bot_token}/{info['result']['file_path']}"
        hdrs = {}
    else:
        dl_url = source
        hdrs = {}
        if referer:
            try:
                p = urllib.parse.urlparse(referer)
                if p.scheme and p.netloc:
                    hdrs["Referer"] = f"{p.scheme}://{p.netloc}/"
            except Exception:
                pass

    req = urllib.request.Request(dl_url, headers={"User-Agent": USER_AGENT, **hdrs})
    total = 0
    with urllib.request.urlopen(req, timeout=75) as resp, open(dest_path, "wb") as out_f:
        cl = int(resp.headers.get("Content-Length") or 0)
        if cl > max_bytes:
            raise RuntimeError(f"Remote media too large ({cl} bytes)")
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise RuntimeError("Remote media exceeded max_bytes during stream")
            out_f.write(chunk)
    return dest_path


def clean_json_response(raw_text):
    s = (raw_text or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```$", "", s, flags=re.I).strip()
    first = s.find("{")
    last = s.rfind("}")
    if first != -1 and last > first:
        s = s[first : last + 1]
    return json.loads(s)


# ==============================================================================
# AI VISION IMAGE ANALYSIS (ALWAYS NORMALIZED JPEG -> GEMINI 3.5 + OPENROUTER)
# ==============================================================================

PRIMARY_GEMINI_MODELS = [
    "gemini-4-hydrogen",
    "gemini-3-flash-preview",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

PRIMARY_OPENROUTER_VISION_MODELS = [
    "google/gemini-4-hydrogen",
    "~google/gemini-hydrogen-latest",
    "google/gemini-3.8-flash",
    "google/gemini-omni-1.2-flash",
    "google/gemma-4-31b-it:free",
    "nvidia/nemotron-3.5-super-vl:free",
]


def _call_single_gemini_vision(model, b64, mime_type, prompt, gemini_key, timeout=45):
    payload = json.dumps({
        "contents": [{
            "role": "user",
            "parts": [
                {"inlineData": {"mimeType": mime_type, "data": b64}},
                {"text": prompt},
            ],
        }],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }).encode("utf-8")
    _, _, raw = http_request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(model)}:generateContent?key={urllib.parse.quote(gemini_key)}",
        method="POST",
        headers={"Content-Type": "application/json"},
        data=payload,
        timeout=timeout,
    )
    resp = json.loads(raw.decode("utf-8"))
    txt = "".join(p.get("text", "") for p in resp["candidates"][0]["content"]["parts"])
    return clean_json_response(txt)


def _call_single_openrouter_vision(model, b64, mime_type, prompt, openrouter_key, timeout=85):
    payload = json.dumps({
        "model": model,
        "temperature": 0.1,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64}"}},
                {"type": "text", "text": prompt},
            ],
        }],
    }).encode("utf-8")
    _, _, raw = http_request(
        "https://openrouter.ai/api/v1/chat/completions",
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {openrouter_key}",
        },
        data=payload,
        timeout=timeout,
    )
    resp = json.loads(raw.decode("utf-8"))
    txt = resp["choices"][0]["message"]["content"]
    return clean_json_response(txt)


def _invoke_vision_json(b64, mime_type, prompt, gemini_key, gemini_model, openrouter_key, timeout=85):
    """
    Steady gemini-4-hydrogen routing:
      1. Google AI Studio -> gemini-4-hydrogen
      2. If Google AI Studio is rate-limited/overloaded -> OpenRouter -> google/gemini-4-hydrogen
      3. Emergency backup chain only if both gemini-4-hydrogen endpoints fail simultaneously.
    """
    errors = []

    # 1. Primary steady model on Google AI Studio: gemini-4-hydrogen (retry once on brief 503 spike; full 85s timeout so long runs finish on Google!)
    if gemini_key:
        for attempt in range(2):
            try:
                return _call_single_gemini_vision("gemini-4-hydrogen", b64, mime_type, prompt, gemini_key, timeout=timeout)
            except Exception as e:
                err_s = str(e)
                if attempt == 0 and "503" in err_s:
                    time.sleep(2.5)
                    continue
                errors.append(f"gemini(gemini-4-hydrogen): {e}")
                break

    # 2. Immediate steady failover to OpenRouter: google/gemini-4-hydrogen
    if openrouter_key:
        try:
            return _call_single_openrouter_vision("google/gemini-4-hydrogen", b64, mime_type, prompt, openrouter_key, timeout=timeout)
        except Exception as e:
            errors.append(f"openrouter(google/gemini-4-hydrogen): {e}")

    # 3. Emergency safety backups (only if both gemini-4-hydrogen endpoints are down)
    if openrouter_key:
        for model in PRIMARY_OPENROUTER_VISION_MODELS[1:]:
            try:
                return _call_single_openrouter_vision(model, b64, mime_type, prompt, openrouter_key, timeout=timeout)
            except Exception as e:
                errors.append(f"openrouter({model}): {e}")

    if gemini_key:
        for model in PRIMARY_GEMINI_MODELS[1:]:
            try:
                return _call_single_gemini_vision(model, b64, mime_type, prompt, gemini_key, timeout=timeout)
            except Exception as e:
                errors.append(f"gemini({model}): {e}")

    raise RuntimeError("Vision analysis failed: " + " | ".join(errors))


def detect_uncovered_women_precise(b64, mime_type, gemini_key, gemini_model, openrouter_key):
    """
    Dedicated second-pass person scanner for multi-person / crowd / group photographs.
    Scans row-by-row from left to right so EVERY uncovered woman gets her OWN tight individual
    head+face+neck (and any open neckline) bounding box, and ZERO men or crowd blobs are blurred!
    """
    prompt = """You are a high-precision human face & modesty detector inspecting a news photograph.
All coordinates MUST be integers [ymin, xmin, ymax, xmax] scaled 0..1000.

Scan EVERY single person in the image systematically from LEFT to RIGHT across ALL rows (front seated row, standing far-left/far-right edges, middle row, back row):
1. Identify ONLY female individuals (women/girls) whose hair/head is uncovered (bare head, no hijab/headscarf covering hair) OR whose chest/neckline is visibly open/low.
2. For EACH uncovered woman, output ONE TIGHT INDIVIDUAL box around ONLY THAT SINGLE WOMAN:
   - "part": "head_face_neck" -> tightly frames ONLY her hair, face, and neck (do NOT include her shoulders/jacket/body, and NEVER include any man or adjacent person in her box!).
   - "part": "chest_neckline" -> ONLY if she has an open/exposed chest, collarbone, or low neckline, tightly frame just that exposed neckline area.
3. STRICT PROHIBITIONS:
   - NEVER output a wide box covering multiple people or a group/row! Every woman MUST have her own separate small box!
   - NEVER include men or boys (even men with glasses or longer hair — look carefully at facial features and clothing).
   - Do NOT blur the face of a woman wearing a proper headscarf/hijab covering her hair.

Return STRICT JSON only:
{
  "modesty_blur_regions": [
    {"box_2d": [230, 375, 315, 455], "part": "head_face_neck"}
  ]
}"""
    res = _invoke_vision_json(b64, mime_type, prompt, gemini_key, gemini_model, openrouter_key, timeout=75)
    return res.get("modesty_blur_regions") or []


def call_vision_image_analysis(pil_rgb_img, gemini_key, gemini_model, openrouter_key, article_hint="", need_caption=False):
    # Always encode PIL RGB image to clean JPEG bytes so PNG/WebP/RGBA never cause MIME 400 errors!
    vis_img = pil_rgb_img
    if max(vis_img.size) > 1600:
        scale = 1600.0 / max(vis_img.size)
        vis_img = vis_img.resize((int(vis_img.width * scale), int(vis_img.height * scale)), Image.Resampling.LANCZOS)
    jpeg_buf = io.BytesIO()
    vis_img.save(jpeg_buf, format="JPEG", quality=92)
    b64 = base64.b64encode(jpeg_buf.getvalue()).decode("ascii")
    mime_type = "image/jpeg"

    caption_schema = ""
    if need_caption:
        caption_schema = """,
  "content_type": "news",
  "generated_captions": {
    "fa": {"title": "تیتر خبری به فارسی معیار", "body": "متن کامل و دقیق خبر به فارسی روان خبری", "hashtags": ["#ترکستان_شرقی"]},
    "ps": {"title": "په معیاري پښتو خبري سرلیک", "body": "په معیاري او روانه پښتو د خبر بشپړ متن", "hashtags": ["#ختیځ_ترکستان"]},
    "ur": {"title": "معیاری صحافتی اردو میں خبر کی سرخی", "body": "فصیح صحافتی اردو میں خبر کا مکمل متن", "hashtags": ["#مشرقی_ترکستان"]}
  }"""

    prompt = f"""You are a senior multilingual broadcast-graphics editor localizing a news image into Persian/Dari (fa), Pashto (ps), and Urdu (ur).
All bounding boxes MUST be integer coordinates [ymin, xmin, ymax, xmax] scaled from 0 to 1000.

1. "old_logos": Detect ALL existing channel/agency/website logos, emblems, corner credits, and watermarks in ANY language (e.g. "ISTIQLAL", "RFA", "中新网", "新华社", "Chinanews.com", "www.istiqlalhaber.com", TV corner bugs).
   - IMPORTANT: If a corner watermark has stacked lines (such as "中新网" above "Chinanews.com" or an emblem above "ISTIQLAL"), enclose ALL of it together in ONE single box so 100% of the watermark is erased! NEVER put media agency watermarks in "text_regions"!
   - Set "kind": "url_watermark" ONLY if it is a centered bottom template website bar (like "www.istiqlalhaber.com" at the bottom of a news card); for all corner logos/agency credits set "kind": "logo".

2. "people_count_estimate" & "modesty_blur_regions":
   - Set "people_count_estimate" to the approximate number of visible people in the photograph.
   - Inspect EVERY person carefully from left to right:
     * For EACH woman/female person with uncovered hair / bare head (no hijab covering her hair), add ONE TIGHT INDIVIDUAL box [ymin, xmin, ymax, xmax] with "part": "head_face_neck" framing ONLY that single woman's hair, face, and neck (NEVER group multiple people into one box, and NEVER include men!).
     * If ANY woman has an open/exposed chest, collarbone, or low neckline, add a tight box with "part": "chest_neckline" covering only that area.

3. "text_regions": Detect ONLY graphic news overlays, headline banners/strips (top, middle, or bottom colored/gradient banners), news summary cards (e.g. red summary boxes), quote cards & speaker name/title labels, and category badges (like "مۇھىم خەۋەر").
   - CRITICAL EXCLUSIONS (set "is_template_graphic_text": false or omit completely):
     * Do NOT include media watermarks or URLs (put those in "old_logos").
     * Do NOT include dense screenshots of external webpages, government bill-tracker tables, printed legal documents, forms, certificates, or book pages embedded as photographic evidence (e.g. an English Congress.gov webpage table with many small fields like Sponsor/Committees/Tracker), nor tiny movie-poster credit blocks or street signs!
   - Set "box_2d": [ymin, xmin, ymax, xmax] covering 100% of the letters inside that banner/card/badge from the TOP of the FIRST line to the BOTTOM of the LAST line.
   - NO DUPLICATE TRANSLITERATION LINES: If a banner displays the SAME headline twice in two scripts (for example, Uyghur Arabic script on top AND its Latin/ULY transliteration like "Xitay-Ottura Asiya..." right below it inside the same banner), combine BOTH lines into ONE single "box_2d" so both lines are erased cleanly and the translated headline is rendered ONCE (never repeat the same translated sentence twice!).
   - EDITORIAL TRANSLATION QUALITY (HIGHEST PRIORITY):
     * Translate 100% of the lines in each region with BBC/Al-Jazeera broadcast-editor fluency — NEVER produce awkward word-for-word literal calques!
     * "fa" (Persian/Dari): فارسی معیار، روان و فصیح روزنامه‌نگاری («ترکستان شرقی»، «اویغور»، دستور زبان و واژگان کاملاً طبیعی خبری).
     * "ps" (Pashto): معیاري، فصیحه او روانه خبري پښتو («ختیځ ترکستان»، سوچه او طبیعي خبري جملې).
     * "ur" (Urdu): فصیح، سلیس اور معیاری صحافتی اردو («مشرقی ترکستان»، درست اردو محاورہ و گرامر، بے ربط لفظی ترجمے سے مکمل پاک).

{"4. Set 'content_type' to 'article' if this is an opinion/commentary/essay piece, else 'news', and generate full journalistic post titles, bodies, and hashtags in 'generated_captions'." if need_caption else ""}

Article context hint:
{article_hint[:1500]}

Return STRICT JSON only:
{{
  "has_embedded_text": true,
  "people_count_estimate": 2,
  "old_logos": [{{"box_2d": [20, 50, 150, 175], "kind": "logo"}}],
  "modesty_blur_regions": [
    {{"box_2d": [234, 378, 314, 454], "part": "head_face_neck"}}
  ],
  "text_regions": [
    {{
      "box_2d": [170, 45, 235, 915],
      "role": "banner",
      "is_template_graphic_text": true,
      "original_text": "...",
      "fa": "...",
      "ps": "...",
      "ur": "..."
    }}
  ]{caption_schema}
}}"""

    res = _invoke_vision_json(b64, mime_type, prompt, gemini_key, gemini_model, openrouter_key, timeout=85)
    # Retry once if the model flagged embedded graphic text yet omitted text_regions
    if res.get("has_embedded_text") and not (res.get("text_regions") or []):
        try:
            res2 = _invoke_vision_json(b64, mime_type, prompt, gemini_key, gemini_model, openrouter_key, timeout=85)
            if res2.get("text_regions"):
                res = res2
        except Exception:
            pass

    # If multi-person/crowd photo (>=3 people) or any modesty box looks suspiciously wide like a group box,
    # run dedicated row-by-row precision woman scanner so EVERY woman is individually blurred and ZERO men/crowds get blurred!
    ppl_est = int(res.get("people_count_estimate") or 0)
    raw_mod = res.get("modesty_blur_regions") or []
    has_suspicious_crowd_box = any(
        isinstance(m.get("box_2d"), list) and len(m["box_2d"]) == 4
        and ((m["box_2d"][3] - m["box_2d"][1]) > 180 and (m["box_2d"][3] - m["box_2d"][1]) > 1.45 * max(1, m["box_2d"][2] - m["box_2d"][0]))
        for m in raw_mod if isinstance(m, dict)
    )
    if ppl_est >= 3 or has_suspicious_crowd_box:
        try:
            refined_mod = detect_uncovered_women_precise(b64, mime_type, gemini_key, gemini_model, openrouter_key)
            res["modesty_blur_regions"] = refined_mod
        except Exception:
            pass

    return res


# ==============================================================================
# SOLID & GRADIENT BOX REPAINTING, HD LOGO STAMPING & WEBSITE URL BRANDING
# ==============================================================================

def norm_box_to_px(box, w, h, pad_px=0):
    ymin, xmin, ymax, xmax = [int(v) for v in box]
    x1 = max(0, int(round(xmin * w / 1000.0)) - pad_px)
    y1 = max(0, int(round(ymin * h / 1000.0)) - pad_px)
    x2 = min(w, int(round(xmax * w / 1000.0)) + pad_px)
    y2 = min(h, int(round(ymax * h / 1000.0)) + pad_px)
    if x2 <= x1 + 2 or y2 <= y1 + 2:
        return None
    return x1, y1, x2, y2


def inpaint_rect_bilinear(arr, x1, y1, x2, y2):
    h, w = arr.shape[:2]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    bw, bh = x2 - x1, y2 - y1
    if bw <= 1 or bh <= 1:
        return

    ring = 5
    top_y = max(0, y1 - ring)
    bot_y = min(h - 1, y2 + ring - 1)
    left_x = max(0, x1 - ring)
    right_x = min(w - 1, x2 + ring - 1)

    top_row = arr[top_y, x1:x2, :3].astype(np.float32)
    bot_row = arr[bot_y, x1:x2, :3].astype(np.float32)
    left_col = arr[y1:y2, left_x, :3].astype(np.float32)
    right_col = arr[y1:y2, right_x, :3].astype(np.float32)

    yy = np.linspace(0.0, 1.0, bh, dtype=np.float32)[:, None, None]
    xx = np.linspace(0.0, 1.0, bw, dtype=np.float32)[None, :, None]

    v_interp = (1.0 - yy) * top_row[None, :, :] + yy * bot_row[None, :, :]
    h_interp = (1.0 - xx) * left_col[:, None, :] + xx * right_col[:, None, :]

    dy = np.minimum(yy, 1.0 - yy) + 1e-3
    dx = np.minimum(xx, 1.0 - xx) + 1e-3
    patch = (dx / (dx + dy)) * v_interp + (dy / (dx + dy)) * h_interp
    arr[y1:y2, x1:x2, :3] = np.clip(patch, 0, 255).astype(np.uint8)


def _strip_bg_match_ratio(inside_strip, new_strip, slices=8):
    """Fraction of pixels in new_strip matching the local card background estimated from inside_strip."""
    n = inside_strip.shape[0]
    if n < 4:
        return 0.0
    edges = np.linspace(0, n, min(slices, n) + 1, dtype=int)
    matched = 0
    total = 0
    for i in range(len(edges) - 1):
        a, b = edges[i], edges[i + 1]
        if b <= a:
            continue
        ins = inside_strip[a:b].astype(np.float32)
        nw = new_strip[a:b].astype(np.float32)
        lum = 0.299 * ins[:, 0] + 0.587 * ins[:, 1] + 0.114 * ins[:, 2]
        thr = np.percentile(lum, 60)
        bgpx = ins[lum <= thr]
        bg = np.median(bgpx, axis=0) if len(bgpx) else np.median(ins, axis=0)
        d = np.linalg.norm(nw - bg[None, :], axis=1)
        nlum = 0.299 * nw[:, 0] + 0.587 * nw[:, 1] + 0.114 * nw[:, 2]
        bglum = 0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]
        # background-like pixels OR bright glyph pixels sitting on a dark/colored card
        ok = (d < 58) | ((bglum < 160) & (nlum > bglum + 60) & (nlum > 175))
        matched += int(np.count_nonzero(ok))
        total += len(nw)
    return matched / float(max(1, total))


def expand_box_to_card(pil_img, x1, y1, x2, y2, blocked_boxes=None, max_grow_frac=0.30):
    """
    Vision boxes often miss the first/last line of a multi-line news card.
    Grow each side row-by-row / column-by-column while the strip still belongs to the same
    solid/gradient card (background-colored or glyph pixels), stopping at the card's real edge.
    """
    arr = np.asarray(pil_img)[:, :, :3]
    h, w = arr.shape[:2]
    max_dy = int(h * max_grow_frac)
    max_dx = int(w * max_grow_frac * 0.5)
    blocked_boxes = blocked_boxes or []
    MIN_RATIO = 0.80

    def hits_blocked(nx1, ny1, nx2, ny2):
        for bx1, by1, bx2, by2 in blocked_boxes:
            if nx1 < bx2 and nx2 > bx1 and ny1 < by2 and ny2 > by1:
                return True
        return False

    step = 2
    grown = 0
    while y2 + step < h and grown < max_dy:
        if _strip_bg_match_ratio(arr[y2 - 1, x1:x2], arr[min(h - 1, y2 + step - 1), x1:x2]) < MIN_RATIO:
            break
        if hits_blocked(x1, y2, x2, y2 + step):
            break
        y2 += step
        grown += step
    grown = 0
    while y1 - step >= 0 and grown < max_dy:
        if _strip_bg_match_ratio(arr[y1, x1:x2], arr[y1 - step, x1:x2]) < MIN_RATIO:
            break
        if hits_blocked(x1, y1 - step, x2, y1):
            break
        y1 -= step
        grown += step
    grown = 0
    while x2 + step < w and grown < max_dx:
        if _strip_bg_match_ratio(arr[y1:y2, x2 - 1], arr[y1:y2, min(w - 1, x2 + step - 1)]) < MIN_RATIO:
            break
        if hits_blocked(x2, y1, x2 + step, y2):
            break
        x2 += step
        grown += step
    grown = 0
    while x1 - step >= 0 and grown < max_dx:
        if _strip_bg_match_ratio(arr[y1:y2, x1], arr[y1:y2, x1 - step]) < MIN_RATIO:
            break
        if hits_blocked(x1 - step, y1, x1, y2):
            break
        x1 -= step
        grown += step
    return x1, y1, x2, y2


def clean_text_box_preserve_shape(pil_img, x1, y1, x2, y2, role="main_card"):
    """
    Erases 100% of burned-in white OR yellow/gold/colored text on BOTH solid cards (red boxes,
    slanted badges) AND smooth gradient banners (like purple-to-blue headline strips!).
    Returns (representative_bg_rgb, recommended_text_rgb).
    """
    arr = np.array(pil_img)
    h, w = arr.shape[:2]
    # Keep outer padding tiny (2px) so nearby outer photo pixels never pollute card background estimation
    # or overlap adjacent stacked quote/author boxes!
    pad = 2
    sx1, sy1 = max(0, x1 - pad), max(0, y1 - pad)
    sx2, sy2 = min(w, x2 + pad), min(h, y2 + pad)

    roi = arr[sy1:sy2, sx1:sx2, :3].astype(np.float32)
    rh, rw = roi.shape[:2]
    if roi.size == 0 or rh < 4 or rw < 4:
        return (200, 22, 40), (255, 255, 255)

    # Sample background strictly from the interior of [x1, y1, x2, y2] so borders don't inflate variance
    ix1 = min(rw - 2, max(0, (x1 - sx1) + max(1, int((x2 - x1) * 0.03))))
    iy1 = min(rh - 2, max(0, (y1 - sy1) + max(1, int((y2 - y1) * 0.04))))
    ix2 = max(ix1 + 2, min(rw, (x2 - sx1) - max(1, int((x2 - x1) * 0.03))))
    iy2 = max(iy1 + 2, min(rh, (y2 - sy1) - max(1, int((y2 - y1) * 0.04))))
    inner_roi = roi[iy1:iy2, ix1:ix2, :]
    inner_lum = 0.299 * inner_roi[:, :, 0] + 0.587 * inner_roi[:, :, 1] + 0.114 * inner_roi[:, :, 2]
    ih, iw = inner_roi.shape[:2]

    lum = 0.299 * roi[:, :, 0] + 0.587 * roi[:, :, 1] + 0.114 * roi[:, :, 2]

    # Detect whether card is light-colored (white/cream card with dark text) or dark/colored card with light text
    med_all_lum = float(np.median(inner_lum))
    is_light_card = med_all_lum >= 170.0

    # Slice horizontally into up to 16 columns so horizontal gradients (e.g. purple -> blue) are modeled smoothly!
    num_slices = max(1, min(16, iw // 20))
    slice_edges = np.linspace(0, iw, num_slices + 1, dtype=int)
    slice_bgs = []
    slice_stds = []
    slice_centers = []

    for i in range(num_slices):
        cx1, cx2 = slice_edges[i], slice_edges[i + 1]
        if cx2 <= cx1:
            continue
        sub = inner_roi[:, cx1:cx2, :]
        sub_lum = inner_lum[:, cx1:cx2]
        if is_light_card:
            # Exclude dark ink pixels on white/light cards
            p38 = np.percentile(sub_lum, 38)
            bg_mask = sub_lum >= p38
        else:
            # Exclude bright text pixels on dark/red/blue/purple cards
            p62 = np.percentile(sub_lum, 62)
            bg_mask = sub_lum <= p62
        if np.count_nonzero(bg_mask) > 12:
            cand = sub[bg_mask]
            if not is_light_card:
                sat_cand = cand[(np.max(cand, axis=1) - np.min(cand, axis=1)) > 50]
                if len(sat_cand) > 0.30 * len(cand):
                    med = np.median(sat_cand, axis=0)
                    std = float(np.mean(np.std(sat_cand, axis=0)))
                else:
                    med = np.median(cand, axis=0)
                    std = float(np.mean(np.std(cand, axis=0)))
            else:
                med = np.median(cand, axis=0)
                std = float(np.mean(np.std(cand, axis=0)))
        else:
            med = np.median(sub.reshape(-1, 3), axis=0)
            std = 25.0
        slice_bgs.append(med)
        slice_stds.append(std)
        slice_centers.append(float(ix1) + 0.5 * (cx1 + cx2))

    mean_local_std = float(np.mean(slice_stds)) if slice_stds else 30.0
    overall_bg = np.median(np.array(slice_bgs), axis=0)
    bg_rgb = tuple(int(round(c)) for c in overall_bg)
    bg_lum = 0.299 * bg_rgb[0] + 0.587 * bg_rgb[1] + 0.114 * bg_rgb[2]

    # Detect if original banner used golden-yellow broadcast text
    used_golden_yellow = False
    if bg_lum < 145.0:
        bright_pixels = inner_roi[inner_lum > max(150.0, bg_lum + 45.0)]
        if len(bright_pixels) > 25:
            med_txt = np.median(bright_pixels, axis=0)
            if med_txt[0] > 195 and med_txt[1] > 145 and med_txt[2] < 95 and (med_txt[0] - med_txt[2]) > 105:
                used_golden_yellow = True

    if mean_local_std < 45.0 and len(slice_bgs) >= 1:
        x_coords = np.arange(rw, dtype=np.float32)
        bg_field = np.zeros((rh, rw, 3), dtype=np.float32)
        centers_arr = np.array(slice_centers, dtype=np.float32)
        bgs_arr = np.array(slice_bgs, dtype=np.float32)
        for c in range(3):
            col_curve = np.interp(x_coords, centers_arr, bgs_arr[:, c])
            bg_field[:, :, c] = col_curve[None, :]

        local_bg_lum = 0.299 * bg_field[:, :, 0] + 0.587 * bg_field[:, :, 1] + 0.114 * bg_field[:, :, 2]
        diff_from_bg = np.linalg.norm(roi - bg_field, axis=2)

        if bg_lum < 160:
            glyph_mask = ((lum > local_bg_lum + 18) & (diff_from_bg > 24)) | (diff_from_bg > 54)
            near_box = (diff_from_bg < 90) | (lum > local_bg_lum + 18)
        else:
            glyph_mask = ((lum < local_bg_lum - 18) & (diff_from_bg > 24)) | (diff_from_bg > 54)
            near_box = (diff_from_bg < 90) | (lum < local_bg_lum - 18)

        valid_zone = np.array(
            Image.fromarray((near_box.astype(np.uint8) * 255), mode="L").filter(ImageFilter.MaxFilter(5))
        ) > 0
        dilated = np.array(
            Image.fromarray((glyph_mask.astype(np.uint8) * 255), mode="L").filter(ImageFilter.MaxFilter(9))
        ) > 0

        paint_mask = dilated & valid_zone
        roi_out = arr[sy1:sy2, sx1:sx2, :3].copy()
        bg_uint8 = np.clip(np.round(bg_field), 0, 255).astype(np.uint8)
        roi_out[paint_mask] = bg_uint8[paint_mask]
        arr[sy1:sy2, sx1:sx2, :3] = roi_out
        pil_img.paste(Image.fromarray(arr), (0, 0))
        final_bg = bg_rgb
    else:
        # Complex photo background behind floating headline: inpaint & draw sleek rounded broadcast banner
        inpaint_rect_bilinear(arr, x1, y1, x2, y2)
        base = Image.fromarray(arr).convert("RGBA")
        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        radius = max(6, int(min(x2 - x1, y2 - y1) * 0.12))
        card_color = (196, 20, 38, 242) if role in ("badge", "main_card") else (16, 30, 68, 242)
        odraw.rounded_rectangle([x1, y1, x2, y2], radius=radius, fill=card_color)
        pil_img.paste(Image.alpha_composite(base, overlay).convert("RGB"), (0, 0))
        final_bg = card_color[:3]

    # MANDATORY CONTRAST GUARANTEE: NEVER allow dark text on a dark card or white text on a white card!
    final_lum = 0.299 * final_bg[0] + 0.587 * final_bg[1] + 0.114 * final_bg[2]
    if final_lum < 148.0:
        final_text_rgb = (255, 218, 68) if used_golden_yellow else (255, 255, 255)
    else:
        final_text_rgb = (15, 23, 42)
    return final_bg, final_text_rgb


def render_text_in_box(pil_img, text, x1, y1, x2, y2, text_rgb=(255, 255, 255), is_badge=False, font_family="Noto Sans Arabic Bold"):
    text = (text or "").strip()
    if not text:
        return

    box_w = max(20, x2 - x1)
    box_h = max(14, y2 - y1)
    pad_x = max(5, int(box_w * (0.035 if is_badge else 0.045)))
    pad_y = max(2, int(box_h * (0.06 if is_badge else 0.05)))
    avail_w = max(14, box_w - 2 * pad_x)
    avail_h = max(10, box_h - 2 * pad_y)

    if HAS_PANGOCAIRO:
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, box_w, box_h)
        ctx = cairo.Context(surface)
        layout = PangoCairo.create_layout(ctx)
        layout.set_auto_dir(True)
        layout.set_alignment(Pango.Alignment.CENTER)
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        layout.set_width(avail_w * Pango.SCALE)
        layout.set_spacing(int(2.5 * Pango.SCALE))
        layout.set_text(text, -1)

        max_pt = min(68, max(12, int(avail_h * (0.68 if is_badge else 0.42))))
        min_pt = 8
        best_pt = min_pt
        lo, hi = min_pt, max_pt
        while lo <= hi:
            mid = (lo + hi) // 2
            layout.set_font_description(Pango.FontDescription(f"{font_family} {mid}"))
            pw, ph = layout.get_pixel_size()
            if pw <= avail_w + 4 and ph <= avail_h + 2:
                best_pt = mid
                lo = mid + 1
            else:
                hi = mid - 1

        layout.set_font_description(Pango.FontDescription(f"{font_family} {best_pt}"))
        pw, ph = layout.get_pixel_size()
        draw_x = (box_w - avail_w) / 2.0
        draw_y = max(0.5, (box_h - ph) / 2.0)

        if sum(text_rgb) > 380:
            ctx.save()
            ctx.translate(draw_x + 1.3, draw_y + 1.6)
            ctx.set_source_rgba(0, 0, 0, 0.38)
            PangoCairo.show_layout(ctx, layout)
            ctx.restore()

        ctx.save()
        ctx.translate(draw_x, draw_y)
        ctx.set_source_rgba(text_rgb[0] / 255.0, text_rgb[1] / 255.0, text_rgb[2] / 255.0, 1.0)
        PangoCairo.show_layout(ctx, layout)
        ctx.restore()
        surface.flush()

        buf = np.frombuffer(surface.get_data(), dtype=np.uint8).reshape((box_h, box_w, 4)).copy()
        b, g, r, a = buf[:, :, 0], buf[:, :, 1], buf[:, :, 2], buf[:, :, 3]
        rgba = np.zeros_like(buf)
        nz = a > 0
        af = a[nz].astype(np.float32) / 255.0
        rgba[nz, 0] = np.clip(r[nz] / af, 0, 255).astype(np.uint8)
        rgba[nz, 1] = np.clip(g[nz] / af, 0, 255).astype(np.uint8)
        rgba[nz, 2] = np.clip(b[nz] / af, 0, 255).astype(np.uint8)
        rgba[:, :, 3] = a

        base_rgba = pil_img.convert("RGBA")
        base_rgba.alpha_composite(Image.fromarray(rgba, mode="RGBA"), dest=(x1, y1))
        pil_img.paste(base_rgba.convert("RGB"), (0, 0))
        return

    draw = ImageDraw.Draw(pil_img)
    draw.text((x1 + pad_x, y1 + pad_y), text, fill=text_rgb)


def apply_feathered_modesty_blur(pil_img, modesty_regions):
    """
    Surgical, per-woman elliptical soft-focus blur:
    - Each uncovered woman's hair+face+neck (and any open chest/neckline) is blurred AT HER EXACT
      INDIVIDUAL SCALE using a local cropped patch so:
        1) Close-up portraits get a rich, uniform, high-quality veil covering 100% of hair, face & neck;
        2) Women in group/crowd photos get blurred strictly on THEIR OWN head/neck without EVER
           spilling a blurry cloud onto neighboring people!
    """
    if not modesty_regions:
        return

    w, h = pil_img.size
    for reg in modesty_regions:
        box = reg.get("box_2d") if isinstance(reg, dict) else reg
        part = (reg.get("part") or "head_face_neck") if isinstance(reg, dict) else "head_face_neck"
        if not isinstance(box, list) or len(box) != 4:
            continue
        px = norm_box_to_px(box, w, h, pad_px=0)
        if not px:
            continue
        x1, y1, x2, y2 = px
        bw, bh = x2 - x1, y2 - y1
        if bw < 6 or bh < 6:
            continue

        # Guardrail: reject any hallucinated wide crowd rectangle that spans multiple people
        if part == "head_face_neck":
            if bw > w * 0.42 or bh > h * 0.48 or (bw > w * 0.15 and bw > bh * 1.65):
                continue

        # Tight individual margin (~8%) covers hair edges & neck cleanly without touching neighbors
        ex = max(2, int(round(bw * 0.08)))
        ey = max(2, int(round(bh * 0.08)))
        nx1 = max(0, x1 - ex)
        ny1 = max(0, y1 - ey)
        nx2 = min(w, x2 + ex)
        ny2 = min(h, y2 + ey)
        ew, eh = nx2 - nx1, ny2 - ny1
        dim = float(min(ew, eh))

        # Calibrate blur & feather strictly to THIS individual woman's head/neck pixel size!
        blur_r = max(4.2, min(23.0, dim * 0.21))
        feather_r = max(2.0, min(12.5, dim * 0.12))
        core_grow = max(1, int(round(feather_r * 0.35)))
        margin = int(round(feather_r * 2.5 + blur_r + 6))

        cx1 = max(0, nx1 - margin)
        cy1 = max(0, ny1 - margin)
        cx2 = min(w, nx2 + margin)
        cy2 = min(h, ny2 + margin)

        patch = pil_img.crop((cx1, cy1, cx2, cy2))
        blurred_patch = patch.filter(ImageFilter.GaussianBlur(radius=blur_r))

        mask = Image.new("L", (cx2 - cx1, cy2 - cy1), 0)
        mdraw = ImageDraw.Draw(mask)
        mdraw.ellipse(
            [
                max(0, (nx1 - cx1) - core_grow),
                max(0, (ny1 - cy1) - core_grow),
                min(cx2 - cx1, (nx2 - cx1) + core_grow),
                min(cy2 - cy1, (ny2 - cy1) + core_grow),
            ],
            fill=255,
        )
        feathered_mask = mask.filter(ImageFilter.GaussianBlur(radius=feather_r))
        comp_patch = Image.composite(blurred_patch, patch, feathered_mask)
        pil_img.paste(comp_patch, (cx1, cy1))
        del patch, blurred_patch, mask, feathered_mask, comp_patch

    gc.collect()


def get_fixed_top_left_logo_rect(w, h, logo_w_orig=866, logo_h_orig=705):
    target_w = max(78, min(178, int(round(w * 0.128))))
    target_h = int(round(logo_h_orig * (target_w / float(max(1, logo_w_orig)))))
    dest_x = max(12, int(round(w * 0.024)))
    dest_y = max(10, int(round(h * 0.020)))
    return dest_x, dest_y, dest_x + target_w, dest_y + target_h


def stamp_brand_logo(pil_img, logo_path, new_logo_box=None, removed_logo_boxes=None, forbidden_boxes=None):
    """
    ALWAYS stamps the HD 866x705 'صدای ترکستان شرقی' logo at a FIXED, CONSISTENT TOP-LEFT position
    with crisp UnsharpMask and contrast shadow/rim so it never wanders around different corners!
    """
    if not os.path.exists(logo_path):
        return None
    logo = Image.open(logo_path).convert("RGBA")
    w, h = pil_img.size

    lx1, ly1, lx2, ly2 = get_fixed_top_left_logo_rect(w, h, logo.width, logo.height)
    target_w, target_h = lx2 - lx1, ly2 - ly1
    dest_x, dest_y = lx1, ly1

    logo_resized = logo.resize((target_w, target_h), Image.Resampling.LANCZOS)
    r_ch, g_ch, b_ch, a_ch = logo_resized.split()
    rgb_sharp = Image.merge("RGB", (r_ch, g_ch, b_ch)).filter(
        ImageFilter.UnsharpMask(radius=0.9, percent=145, threshold=1)
    )
    sr, sg, sb = rgb_sharp.split()
    logo_resized = Image.merge("RGBA", (sr, sg, sb, a_ch))

    arr = np.array(pil_img)
    patch = arr[dest_y : min(h, dest_y + target_h), dest_x : min(w, dest_x + target_w), :3]
    mean_lum = float(np.mean(patch)) if patch.size > 0 else 45.0

    base_rgba = pil_img.convert("RGBA")
    if mean_lum > 95.0:
        halo_a = a_ch.filter(ImageFilter.GaussianBlur(radius=1.6))
        shadow = Image.new("RGBA", logo_resized.size, (6, 14, 34, 0))
        shadow.putalpha(halo_a.point(lambda p: min(220, int(p * 0.82))))
        base_rgba.alpha_composite(shadow, dest=(dest_x + 1, dest_y + 1))
    else:
        rim_a = a_ch.filter(ImageFilter.GaussianBlur(radius=1.5))
        rim = Image.new("RGBA", logo_resized.size, (255, 255, 255, 0))
        rim.putalpha(rim_a.point(lambda p: min(55, int(p * 0.18))))
        base_rgba.alpha_composite(rim, dest=(dest_x, dest_y))

    base_rgba.alpha_composite(logo_resized, dest=(dest_x, dest_y))
    pil_img.paste(base_rgba.convert("RGB"), (0, 0))
    return (lx1, ly1, lx2, ly2)


def stamp_website_url_slot(pil_img, lang, url_slots, occupied_boxes=None):
    """
    Writes the language-specific website address (e.g. sadaye-turkistansharqi.com/fa)
    into the image's website URL slot, or draws a compact non-overlapping bottom pill.
    """
    _, short_site = LANG_SITE_URLS.get(lang, LANG_SITE_URLS["fa"])
    w, h = pil_img.size
    occupied_boxes = occupied_boxes or []

    if url_slots:
        ux1, uy1, ux2, uy2, bg_rgb = url_slots[0]
        cx = (ux1 + ux2) // 2
        min_w = int(round(w * 0.48))
        slot_h = max(int(round(h * 0.034)), uy2 - uy1 + 4)
        cy = (uy1 + uy2) // 2
        nx1 = max(16, min(ux1, cx - min_w // 2))
        nx2 = min(w - 16, max(ux2, cx + min_w // 2))
        ny1 = max(4, cy - slot_h // 2)
        ny2 = min(h - 4, cy + slot_h // 2)

        base = pil_img.convert("RGBA")
        ov = Image.new("RGBA", base.size, (0, 0, 0, 0))
        odraw = ImageDraw.Draw(ov)
        rad = max(8, (ny2 - ny1) // 2)
        fill_rgba = (bg_rgb[0], bg_rgb[1], bg_rgb[2], 248)
        odraw.rounded_rectangle([nx1, ny1, nx2, ny2], radius=rad, fill=fill_rgba)
        pil_img.paste(Image.alpha_composite(base, ov).convert("RGB"), (0, 0))

        bg_lum = 0.299 * bg_rgb[0] + 0.587 * bg_rgb[1] + 0.114 * bg_rgb[2]
        txt_col = (255, 255, 255) if bg_lum < 165 else (14, 22, 42)
        render_text_in_box(pil_img, short_site, nx1, ny1, nx2, ny2, text_rgb=txt_col, is_badge=True, font_family="Noto Sans Bold")
    else:
        # Compact refined bottom website pill — automatically avoids colliding with any bottom quote/subtitle box!
        pill_w = max(185, int(round(w * 0.36)))
        pill_h = max(20, int(round(h * 0.033)))
        ny2 = h - max(6, int(round(h * 0.014)))
        ny1 = max(4, ny2 - pill_h)
        margin_x = max(10, int(round(w * 0.022)))

        candidates_x = [
            (w - pill_w) // 2,          # bottom-center (default)
            w - pill_w - margin_x,      # bottom-right
            margin_x,                   # bottom-left
        ]
        chosen_x1 = candidates_x[0]
        best_overlap = None
        for cx1 in candidates_x:
            cx2 = cx1 + pill_w
            ov_area = 0
            for bx1, by1, bx2, by2 in occupied_boxes:
                ix = max(0, min(cx2, bx2) - max(cx1, bx1))
                iy = max(0, min(ny2, by2) - max(ny1, by1))
                ov_area += ix * iy
            if best_overlap is None or ov_area < best_overlap:
                best_overlap = ov_area
                chosen_x1 = cx1
            if ov_area == 0:
                break

        nx1 = chosen_x1
        nx2 = nx1 + pill_w

        base = pil_img.convert("RGBA")
        ov = Image.new("RGBA", base.size, (0, 0, 0, 0))
        odraw = ImageDraw.Draw(ov)
        rad = pill_h // 2
        odraw.rounded_rectangle(
            [nx1, ny1, nx2, ny2],
            radius=rad,
            fill=(10, 22, 54, 232),
            outline=(250, 204, 21, 205),
            width=max(1, int(round(w * 0.0018))),
        )
        pil_img.paste(Image.alpha_composite(base, ov).convert("RGB"), (0, 0))
        render_text_in_box(pil_img, short_site, nx1, ny1, nx2, ny2, text_rgb=(255, 255, 255), is_badge=True, font_family="Noto Sans Bold")


def process_single_image_three_langs(img_path, out_dir, prefix, logo_path, gemini_key, gemini_model, openrouter_key, article_hint="", need_caption=False):
    # Open ANY format (PNG, WebP, JPEG, RGBA, Palette, CMYK) safely!
    raw_im = Image.open(img_path)
    if raw_im.mode in ("RGBA", "LA") or (raw_im.mode == "P" and "transparency" in raw_im.info):
        white_bg = Image.new("RGBA", raw_im.size, (255, 255, 255, 255))
        pil_orig = Image.alpha_composite(white_bg, raw_im.convert("RGBA")).convert("RGB")
        del white_bg
    else:
        pil_orig = raw_im.convert("RGB")
    raw_im.close()

    # Cap to Telegram's native max sendPhoto HD resolution (1280px) so RAM stays <45MB on 512MB containers
    if max(pil_orig.size) > 1280:
        sc = 1280.0 / float(max(pil_orig.size))
        pil_orig = pil_orig.resize(
            (max(1, int(round(pil_orig.width * sc))), max(1, int(round(pil_orig.height * sc)))),
            Image.Resampling.LANCZOS,
        )
    w, h = pil_orig.size

    vision = call_vision_image_analysis(
        pil_orig, gemini_key, gemini_model, openrouter_key, article_hint, need_caption=need_caption
    )
    old_logos = vision.get("old_logos") or []
    modesty_regions = vision.get("modesty_blur_regions") or []
    text_regions = [
        r for r in (vision.get("text_regions") or [])
        if r.get("is_template_graphic_text", True) and isinstance(r.get("box_2d"), list) and len(r["box_2d"]) == 4
    ]
    new_logo_box = vision.get("new_logo_box")

    clean_base = pil_orig.copy()
    # Apply seamless feathered 30% modesty blur to uncovered women in the photograph FIRST,
    # so any translated cards/banners and our brand logo drawn afterwards stay 100% razor-sharp!
    if modesty_regions:
        apply_feathered_modesty_blur(clean_base, modesty_regions)
    arr_base = np.array(clean_base)
    removed_main_logos = []
    url_slots = []
    logo_pad = max(8, int(round(w * 0.015)))

    for lg in old_logos:
        box = lg.get("box_2d")
        if not isinstance(box, list) or len(box) != 4:
            continue
        kind = lg.get("kind", "logo")
        ymin_n, xmin_n, ymax_n, xmax_n = [int(v) for v in box]
        # Only treat centered bottom template URL footers as reusable URL slots; erase corner watermarks cleanly!
        is_centered_bottom_url = (kind == "url_watermark" and ymin_n >= 760 and 150 <= ((xmin_n + xmax_n) // 2) <= 850)
        if is_centered_bottom_url:
            px = norm_box_to_px(box, w, h, pad_px=3)
            if px:
                bg_rgb, _ = clean_text_box_preserve_shape(clean_base, px[0], px[1], px[2], px[3], role="badge")
                arr_base = np.array(clean_base)
                url_slots.append((px[0], px[1], px[2], px[3], bg_rgb))
        else:
            px = norm_box_to_px(box, w, h, pad_px=logo_pad)
            if px:
                inpaint_rect_bilinear(arr_base, px[0], px[1], px[2], px[3])
                clean_base = Image.fromarray(arr_base)
                removed_main_logos.append(box)

    prepared_regions = []
    forbidden_for_logo = []
    other_text_px = [norm_box_to_px(r["box_2d"], w, h, pad_px=0) for r in text_regions]
    for idx, reg in enumerate(text_regions):
        px = norm_box_to_px(reg["box_2d"], w, h, pad_px=2)
        if not px:
            continue
        role = reg.get("role", "main_card")
        # Grow box to full card edges only on main cards/banners (with a 6px buffer from adjacent text/URL boxes)
        blocked = [
            (max(0, bx[0] - 6), max(0, bx[1] - 6), min(w, bx[2] + 6), min(h, bx[3] + 6))
            for bx in ([s[:4] for s in url_slots] + [b for j, b in enumerate(other_text_px) if b and j != idx])
        ]
        if role in ("main_card", "banner") and len(text_regions) <= 3:
            try:
                ex = expand_box_to_card(clean_base, px[0], px[1], px[2], px[3], blocked_boxes=blocked)
            except Exception:
                ex = px
        else:
            ex = px
        _, text_rgb = clean_text_box_preserve_shape(clean_base, ex[0], ex[1], ex[2], ex[3], role=role)
        mx = int((ex[2] - ex[0]) * 0.035)
        my = int((ex[3] - ex[1]) * 0.05)
        render_px = (min(px[0], ex[0] + mx), min(px[1], ex[1] + my), max(px[2], ex[2] - mx), max(px[3], ex[3] - my))
        prepared_regions.append((render_px, text_rgb, role == "badge", reg))
        forbidden_for_logo.append(ex)

    logo_rect = stamp_brand_logo(clean_base, logo_path, new_logo_box, removed_main_logos, forbidden_boxes=forbidden_for_logo)

    # If any upper banner sits in the top-left where our fixed logo was stamped, shift its text start to the right of the logo!
    if logo_rect:
        lx1, ly1, lx2, ly2 = logo_rect
        adjusted_regions = []
        for (rx1, ry1, rx2, ry2), text_rgb, is_badge, reg in prepared_regions:
            if ry1 < ly2 + 6 and ry2 > ly1 - 4 and rx1 < lx2 + 8 and (rx2 - (lx2 + 10)) >= int(w * 0.34):
                rx1 = lx2 + 10
            adjusted_regions.append(((rx1, ry1, rx2, ry2), text_rgb, is_badge, reg))
        prepared_regions = adjusted_regions

    # Always generate per-language high-definition image because each language gets its own website URL!
    outputs = {"vision": vision}
    for lang in ("fa", "ps", "ur"):
        canvas = clean_base.copy()
        rendered_norm_texts = []
        for px, text_rgb, is_badge, reg in prepared_regions:
            tr_txt = (reg.get(lang) or "").strip()
            if not tr_txt:
                continue
            norm_t = re.sub(r"[\s\W_]+", "", tr_txt, flags=re.UNICODE).lower()
            # Skip rendering if an identical translation (e.g. from a Latin transliteration sub-line) was just rendered right nearby
            is_dup_line = any(
                norm_t and norm_t == prev_nt and abs(px[1] - prev_px[3]) < int(h * 0.12)
                for prev_nt, prev_px in rendered_norm_texts
            )
            if is_dup_line:
                continue
            rendered_norm_texts.append((norm_t, px))
            render_text_in_box(canvas, tr_txt, px[0], px[1], px[2], px[3], text_rgb=text_rgb, is_badge=is_badge)
        stamp_website_url_slot(canvas, lang, url_slots, occupied_boxes=forbidden_for_logo)
        out_p = os.path.join(out_dir, f"{prefix}_{lang}.jpg")
        # 4:4:4 full chroma (subsampling=0) + quality=96 keeps cyan/yellow logo & text razor sharp!
        canvas.save(out_p, "JPEG", quality=96, subsampling=0)
        outputs[lang] = out_p

    return outputs


# ==============================================================================
# MULTIMODAL VIDEO ANALYSIS & FFMPEG 3-LANGUAGE VIDEO RE-BRANDING
# ==============================================================================

def gemini_upload_and_analyze_video(video_path, gemini_key, gemini_model, article_hint="", need_caption=False):
    if not gemini_key:
        raise RuntimeError("GEMINI_API_KEY required for multimodal video localization")

    file_size = os.path.getsize(video_path)
    init_headers = {
        "X-Goog-Upload-Protocol": "resumable",
        "X-Goog-Upload-Command": "start",
        "X-Goog-Upload-Header-Content-Length": str(file_size),
        "X-Goog-Upload-Header-Content-Type": "video/mp4",
        "Content-Type": "application/json",
    }
    init_body = json.dumps({"file": {"display_name": "news_clip.mp4"}}).encode("utf-8")
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/upload/v1beta/files?key={urllib.parse.quote(gemini_key)}",
        data=init_body,
        headers=init_headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        upload_url = resp.headers.get("X-Goog-Upload-URL") or resp.headers.get("x-goog-upload-url")

    if not upload_url:
        raise RuntimeError("Failed to obtain Gemini File API upload URL")

    with open(video_path, "rb") as vf:
        video_data = vf.read()

    up_req = urllib.request.Request(
        upload_url,
        data=video_data,
        headers={
            "Content-Length": str(file_size),
            "X-Goog-Upload-Offset": "0",
            "X-Goog-Upload-Command": "upload, finalize",
        },
        method="POST",
    )
    with urllib.request.urlopen(up_req, timeout=120) as resp:
        file_info = json.loads(resp.read().decode("utf-8")).get("file", {})

    file_name = file_info.get("name")
    file_uri = file_info.get("uri")
    try:
        for _ in range(35):
            _, _, st_raw = http_request(
                f"https://generativelanguage.googleapis.com/v1beta/{file_name}?key={urllib.parse.quote(gemini_key)}",
                timeout=20,
            )
            st_obj = json.loads(st_raw.decode("utf-8"))
            state = st_obj.get("state")
            if state == "ACTIVE":
                break
            if state == "FAILED":
                raise RuntimeError("Gemini video processing returned FAILED")
            time.sleep(2)

        caption_schema = ""
        if need_caption:
            caption_schema = """,
  "generated_captions": {
    "fa": {"title": "تیتر ویدیو به فارسی", "body": "شرح کامل خبر ویدیویی به فارسی", "hashtags": ["#ترکستان_شرقی"]},
    "ps": {"title": "د ویډیو سرلیک په پښتو", "body": "په پښتو کې د ویډیو بشپړ خبر", "hashtags": ["#ختیځ_ترکستان"]},
    "ur": {"title": "اردو میں ویڈیو کی سرخی", "body": "اردو میں ویڈیو خبر کی مکمل تفصیل", "hashtags": ["#مشرقی_ترکستان"]}
  }"""

        prompt = f"""Watch this news video carefully from start to finish for automated video localization and brand logo replacement.
All bounding boxes MUST be integer coordinates [ymin, xmin, ymax, xmax] scaled from 0 to 1000.

1. "old_logos": Detect ALL persistent corner channel/TV/website watermark logos in the video frames [ymin, xmin, ymax, xmax].
2. "stationary_modesty_blur_boxes": If there is a stationary/seated female presenter or interviewee with uncovered hair (or open chest/neckline) remaining in roughly the same area of the frame, give [ymin, xmin, ymax, xmax] covering her hair+face+neck (and exposed neckline). Leave empty [] if only men or fast-moving crowd.
3. "has_burned_subtitles": true if the video has burned-in text/subtitles/lower-third news banners written on the video, else false.
3. "subtitle_box_2d": Give ONE [ymin, xmin, ymax, xmax] box covering the entire bottom burned-in text/banner area across the video so we can paint a clean broadcast bar over all old burned-in text (default [785, 30, 960, 970] if no burned-in text).
4. "subtitle_bg_hex": Hex color of the existing lower-third text bar (e.g. "#C8102E" if red bar, or "#111827" dark broadcast bar).
5. "new_logo_corner": "top_left" or "top_right" (pick the corner where old_logos[0] was removed, or cleanest top corner).
6. "segments": Read and translate ALL written/burned-in text (and spoken narration if text is brief) across the entire video timeline into Persian/Dari (fa), Pashto (ps), and Urdu (ur) with exact start_sec and end_sec timestamps!
{"7. Also generate complete post titles, bodies, and hashtags in 'generated_captions'." if need_caption else ""}

Context hint:
{article_hint[:1000]}

Return STRICT JSON only:
{{
  "old_logos": [[20, 25, 135, 175]],
  "stationary_modesty_blur_boxes": [],
  "has_burned_subtitles": true,
  "subtitle_box_2d": [780, 30, 960, 970],
  "subtitle_bg_hex": "#C8102E",
  "new_logo_corner": "top_left",
  "segments": [
    {{"start_sec": 0.0, "end_sec": 4.5, "fa": "...", "ps": "...", "ur": "..."}}
  ]{caption_schema}
}}"""

        model_pool = list(dict.fromkeys(
            PRIMARY_GEMINI_MODELS[:5]
            + ([gemini_model] if gemini_model else [])
            + PRIMARY_GEMINI_MODELS[5:]
        ))
        last_err = None
        for model in model_pool:
            try:
                gen_payload = json.dumps({
                    "contents": [{
                        "role": "user",
                        "parts": [
                            {"fileData": {"mimeType": "video/mp4", "fileUri": file_uri}},
                            {"text": prompt},
                        ],
                    }],
                    "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
                }).encode("utf-8")

                _, _, gen_raw = http_request(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(model)}:generateContent?key={urllib.parse.quote(gemini_key)}",
                    method="POST",
                    headers={"Content-Type": "application/json"},
                    data=gen_payload,
                    timeout=140,
                )
                gen_obj = json.loads(gen_raw.decode("utf-8"))
                txt = "".join(p.get("text", "") for p in gen_obj["candidates"][0]["content"]["parts"])
                return clean_json_response(txt)
            except Exception as e:
                last_err = e
        raise last_err or RuntimeError("All Gemini video models failed")
    finally:
        if file_name:
            try:
                http_request(
                    f"https://generativelanguage.googleapis.com/v1beta/{file_name}?key={urllib.parse.quote(gemini_key)}",
                    method="DELETE",
                    timeout=15,
                )
            except Exception:
                pass


def probe_video_dimensions(video_path):
    cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-of", "json",
        video_path,
    ]
    info = json.loads(subprocess.check_output(cmd, text=True))
    st = info["streams"][0]
    return int(st["width"]), int(st["height"])


def fmt_ass_time(sec):
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def write_ass_subtitle_file(ass_path, segments, lang, vw, vh, sub_box_px):
    _, sy1, _, sy2 = sub_box_px
    box_h = max(40, sy2 - sy1)
    margin_v = max(16, vh - sy2 + int(box_h * 0.18))
    margin_lr = max(24, int(vw * 0.07))
    font_size = max(20, min(52, int(round(vw * 0.038))))
    site_font = max(14, min(28, int(round(vw * 0.022))))
    _, short_site = LANG_SITE_URLS.get(lang, LANG_SITE_URLS["fa"])

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {vw}
PlayResY: {vh}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Noto Sans Arabic,{font_size},&H00FFFFFF,&H000000FF,&H00141414,&H64000000,-1,0,0,0,100,100,0,0,1,2,1,2,{margin_lr},{margin_lr},{margin_v},1
Style: SiteTag,Noto Sans,{site_font},&H0015CCFA,&H000000FF,&H00101828,&H960A1636,-1,0,0,0,100,100,0,0,3,6,0,2,20,20,6,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 1,0:00:00.00,9:59:59.00,SiteTag,,0,0,0,,{short_site}
"""
    lines = [header]
    for seg in segments:
        txt = (seg.get(lang) or "").strip().replace("\n", "\\N")
        if not txt:
            continue
        st = fmt_ass_time(seg.get("start_sec", 0))
        en = fmt_ass_time(max(float(seg.get("start_sec", 0)) + 0.5, float(seg.get("end_sec", 3))))
        lines.append(f"Dialogue: 0,{st},{en},Default,,0,0,0,,{txt}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def render_localized_video_single_lang(video_path, out_mp4, logo_path, meta, lang, vw, vh, tmp_dir):
    filters = []

    for box in (meta.get("old_logos") or []):
        b = box.get("box_2d") if isinstance(box, dict) else box
        if isinstance(b, list) and len(b) == 4:
            px = norm_box_to_px(b, vw, vh, pad_px=6)
            if px:
                x1, y1, x2, y2 = px
                x1 = max(2, min(vw - 12, x1))
                y1 = max(2, min(vh - 12, y1))
                dw = max(8, min(vw - x1 - 2, x2 - x1))
                dh = max(8, min(vh - y1 - 2, y2 - y1))
                filters.append(f"delogo=x={x1}:y={y1}:w={dw}:h={dh}")

    sub_box = meta.get("subtitle_box_2d") or [785, 30, 960, 970]
    sub_px = norm_box_to_px(sub_box, vw, vh, pad_px=6) or (0, int(vh * 0.78), vw, int(vh * 0.96))
    if meta.get("has_burned_subtitles"):
        hex_col = (meta.get("subtitle_bg_hex") or "#C8102E").lstrip("#")
        if not re.fullmatch(r"[0-9a-fA-F]{6}", hex_col):
            hex_col = "C8102E"
        sx1, sy1, sx2, sy2 = sub_px
        filters.append(f"drawbox=x={sx1}:y={sy1}:w={sx2 - sx1}:h={sy2 - sy1}:color=0x{hex_col}@0.96:t=fill")

    ass_path = os.path.join(tmp_dir, f"subs_{lang}.ass")
    write_ass_subtitle_file(ass_path, meta.get("segments") or [], lang, vw, vh, sub_px)
    escaped_ass = ass_path.replace("\\", "/").replace(":", "\\:")
    filters.append(f"ass='{escaped_ass}'")

    base_chain = ",".join(filters) if filters else "null"
    logo_w = max(76, min(180, int(round(vw * 0.128))))
    # ALWAYS place brand logo at FIXED TOP-LEFT corner on videos as well!
    ov_x = f"{max(12, int(vw * 0.024))}"
    ov_y = f"{max(10, int(vh * 0.020))}"

    graph_parts = [f"[0:v]{base_chain}[vcur0]"]
    cur_label = "vcur0"
    step_idx = 0
    for mbox in (meta.get("stationary_modesty_blur_boxes") or [])[:3]:
        b = mbox.get("box_2d") if isinstance(mbox, dict) else mbox
        if isinstance(b, list) and len(b) == 4:
            px = norm_box_to_px(b, vw, vh, pad_px=int(min(vw, vh) * 0.02))
            if px:
                bx1, by1, bx2, by2 = px
                bw = max(16, (bx2 - bx1) // 2 * 2)
                bh = max(16, (by2 - by1) // 2 * 2)
                bx1 = max(0, min(vw - bw, bx1))
                by1 = max(0, min(vh - bh, by1))
                sigma = max(5, min(22, int(min(bw, bh) * 0.095)))
                nxt_label = f"vcur{step_idx + 1}"
                graph_parts.append(
                    f"[{cur_label}]split[va{step_idx}][vb{step_idx}];"
                    f"[vb{step_idx}]crop={bw}:{bh}:{bx1}:{by1},gblur=sigma={sigma},format=yuva420p,"
                    f"geq=lum='p(X,Y)':cb='p(X,Y)':cr='p(X,Y)':"
                    f"a='255*clip(1-((2*X/W-1)*(2*X/W-1)+(2*Y/H-1)*(2*Y/H-1)),0,1)'[vm{step_idx}];"
                    f"[va{step_idx}][vm{step_idx}]overlay={bx1}:{by1}[{nxt_label}]"
                )
                cur_label = nxt_label
                step_idx += 1

    graph_parts.append(f"[1:v]scale={logo_w}:-1[vlogo]")
    graph_parts.append(f"[{cur_label}][vlogo]overlay={ov_x}:{ov_y}[vout]")
    filter_complex = ";".join(graph_parts)

    cmd = [
        "ffmpeg", "-y", "-nostdin", "-loglevel", "error",
        "-threads", "1",
        "-i", video_path,
        "-i", logo_path,
        "-filter_complex", filter_complex,
        "-map", "[vout]",
        "-map", "0:a?",
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-crf", "24",
        "-pix_fmt", "yuv420p",
        "-c:a", "copy",
        "-movflags", "+faststart",
        out_mp4,
    ]
    subprocess.check_call(cmd)


# ==============================================================================
# TELEGRAM MULTIPART UPLOADERS & LOCALIZED WEBSITE FOOTER
# ==============================================================================

def html_escape(s):
    return (
        str(s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def build_caption_from_generated(lang, gen_obj, content_type="news"):
    meta = {
        "fa": ("🇮🇷", "#مقاله" if content_type == "article" else "#اخبار", "⬇️ متن کامل خبر در پیام بعدی ⬇️"),
        "ps": ("🇦🇫", "#لیکنه" if content_type == "article" else "#خبرونه", "⬇️ بشپړ خبر په لاندې پیغام کې ⬇️"),
        "ur": ("🇵🇰", "#مضمون" if content_type == "article" else "#خبریں", "⬇️ مکمل خبر اگلے پیغام میں ⬇️"),
    }[lang]
    full_site, _ = LANG_SITE_URLS.get(lang, LANG_SITE_URLS["fa"])
    title = html_escape(gen_obj.get("title") or "")
    cat_tag = meta[1]
    body = html_escape(gen_obj.get("body") or "")
    tags = " ".join(
        (html_escape(t) if str(t).startswith("#") else f"#{html_escape(str(t).replace(' ', '_'))}")
        for t in (gen_obj.get("hashtags") or []) if str(t).strip()
    )
    site_line = f'🌐 <a href="{full_site}">{full_site}</a>'
    footer = "\n\n".join(x for x in [site_line, tags] if x)
    full_html = f"{meta[0]} <b>{title}</b>\n{cat_tag}\n\n{body}\n\n{footer}"
    short_html = f"{meta[0]} <b>{title}</b>\n{cat_tag}\n\n{body[:440]}\n\n{site_line}\n\n{meta[2]}"
    return full_html, short_html


def tg_send_json(bot_token, method, payload):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{bot_token}/{method}",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return json.loads(e.read().decode("utf-8", errors="replace"))


def tg_upload_multipart(bot_token, method, files_list, fields):
    boundary = f"----ShadayiBoundary{int(time.time() * 1000)}"
    body_parts = []
    for k, v in fields.items():
        if v is None:
            continue
        val_str = json.dumps(v) if isinstance(v, (dict, list)) else str(v)
        body_parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
            f"{val_str}\r\n".encode("utf-8")
        )

    for field_name, file_path, mime_type in files_list:
        filename = os.path.basename(file_path)
        with open(file_path, "rb") as bf:
            file_bytes = bf.read()
        body_parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
            f"Content-Type: {mime_type}\r\n\r\n".encode("utf-8")
        )
        body_parts.append(file_bytes)
        body_parts.append(b"\r\n")

    body_parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    full_body = b"".join(body_parts)

    req = urllib.request.Request(
        f"https://api.telegram.org/bot{bot_token}/{method}",
        data=full_body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=140) as r:
        return json.loads(r.read().decode("utf-8"))


def split_html_chunks(text, max_len=3850):
    if len(text) <= max_len:
        return [text]
    chunks, cur = [], ""
    for p in text.split("\n\n"):
        cand = f"{cur}\n\n{p}" if cur else p
        if len(cand) <= max_len:
            cur = cand
        else:
            if cur:
                chunks.append(cur)
            cur = p[:max_len]
    if cur:
        chunks.append(cur)
    return chunks


def attach_public_comment_button(bot_token, chat_id, lang, root_msg_id, btn_msg_id, bot_username=""):
    if not root_msg_id:
        return
    b_user = resolve_bot_username(bot_token, bot_username)
    label = COMMENT_BTN_LABELS.get(lang, COMMENT_BTN_LABELS["fa"])

    # If the post was a short multi-photo album with no follow-up text message, send a sleek 1-line comment bar reply
    if not btn_msg_id:
        bar_resp = tg_send_json(bot_token, "sendMessage", {
            "chat_id": chat_id,
            "text": ALBUM_COMMENT_BAR_PROMPTS.get(lang, ALBUM_COMMENT_BAR_PROMPTS["fa"]),
            "reply_parameters": {"message_id": root_msg_id},
        })
        if bar_resp.get("ok") and bar_resp.get("result"):
            btn_msg_id = bar_resp["result"].get("message_id")

    if btn_msg_id:
        deep_link = f"https://t.me/{b_user}?start=cmt_{lang}_{root_msg_id}_{btn_msg_id}"
        tg_send_json(bot_token, "editMessageReplyMarkup", {
            "chat_id": chat_id,
            "message_id": btn_msg_id,
            "reply_markup": {
                "inline_keyboard": [[{"text": label, "url": deep_link}]]
            },
        })


def deliver_single_or_album(bot_token, chat_id, media_kind, file_paths, full_html, short_caption_html, lang="fa", bot_username=""):
    plain_len = len(re.sub(r"<[^>]+>", "", full_html))
    fits = plain_len <= 950 and len(full_html) <= 1015
    caption = full_html if fits else short_caption_html[:1000]

    is_album = (media_kind == "album" and len(file_paths) >= 2)
    msg_id = None
    if is_album:
        media_arr = []
        files_list = []
        for idx, fp in enumerate(file_paths[:10]):
            attach_name = f"photo{idx}"
            item = {"type": "photo", "media": f"attach://{attach_name}"}
            if idx == 0:
                item["caption"] = caption
                item["parse_mode"] = "HTML"
            media_arr.append(item)
            files_list.append((attach_name, fp, "image/jpeg"))
        resp = tg_upload_multipart(bot_token, "sendMediaGroup", files_list, {
            "chat_id": chat_id,
            "media": media_arr,
        })
        if resp.get("ok") and isinstance(resp.get("result"), list) and resp["result"]:
            msg_id = resp["result"][0].get("message_id")
    else:
        fp = file_paths[0]
        method = "sendVideo" if media_kind == "video" else "sendPhoto"
        field = "video" if media_kind == "video" else "photo"
        mime = "video/mp4" if media_kind == "video" else "image/jpeg"
        extra = {"supports_streaming": "true"} if media_kind == "video" else {}
        resp = tg_upload_multipart(bot_token, method, [(field, fp, mime)], {
            "chat_id": chat_id,
            "caption": caption,
            "parse_mode": "HTML",
            **extra,
        })
        if resp.get("ok") and resp.get("result"):
            msg_id = resp["result"].get("message_id")

    root_msg_id = msg_id
    btn_msg_id = None if is_album else msg_id

    if not msg_id or not fits:
        reply_id = msg_id
        for chunk in split_html_chunks(full_html):
            m = tg_send_json(bot_token, "sendMessage", {
                "chat_id": chat_id,
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                **({"reply_parameters": {"message_id": reply_id}} if reply_id else {}),
            })
            if m.get("ok") and m.get("result"):
                reply_id = m["result"]["message_id"]
                if not root_msg_id:
                    root_msg_id = reply_id
                btn_msg_id = reply_id

    try:
        attach_public_comment_button(bot_token, chat_id, lang, root_msg_id, btn_msg_id, bot_username=bot_username)
    except Exception:
        pass

    return bool(root_msg_id)


# ==============================================================================
# MAIN JOB RUNNER
# ==============================================================================

def _visual_signature(img_path):
    """Computes full-image + 1.91:1 social-crop 24x24 normalized signatures and pixel area to detect duplicate/cropped copies of the same photo."""
    im = Image.open(img_path).convert("L")
    w, h = im.size
    area = w * h

    def _norm_vec(pil_gray):
        arr = np.asarray(pil_gray.resize((24, 24), Image.Resampling.BILINEAR), dtype=np.float32)
        std = float(np.std(arr))
        if std < 4.0:
            return arr / 255.0
        return (arr - float(np.mean(arr))) / std

    full_sig = _norm_vec(im)
    # Also compute a center 1.91:1 (1200x630 og:image) band signature so a social-crop copy matches the uncropped original!
    target_h = min(h, max(8, int(round(w / 1.905))))
    cy1 = max(0, (h - target_h) // 2)
    crop_sig = _norm_vec(im.crop((0, cy1, w, cy1 + target_h)))
    im.close()
    return area, w, h, full_sig, crop_sig


def deduplicate_downloaded_images(img_paths):
    """
    Eliminates duplicate or social-crop copies (e.g. og:image 1200x630 crop + full 16:9 article image,
    or a before/after duplicate pair), ALWAYS keeping the larger / fuller uncropped image!
    """
    if len(img_paths) <= 1:
        return img_paths
    entries = []
    for p in img_paths:
        try:
            area, w, h, fsig, csig = _visual_signature(p)
            entries.append({"path": p, "area": area, "w": w, "h": h, "fsig": fsig, "csig": csig})
        except Exception:
            entries.append({"path": p, "area": 0, "w": 0, "h": 0, "fsig": None, "csig": None})

    kept = []
    for ent in entries:
        if ent["fsig"] is None:
            kept.append(ent)
            continue
        dup_idx = None
        for k_i, k_ent in enumerate(kept):
            if k_ent["fsig"] is None:
                continue
            d_full = float(np.mean(np.abs(ent["fsig"] - k_ent["fsig"])))
            d_crop1 = float(np.mean(np.abs(ent["fsig"] - k_ent["csig"])))
            d_crop2 = float(np.mean(np.abs(ent["csig"] - k_ent["fsig"])))
            if min(d_full, d_crop1, d_crop2) < 0.34:
                dup_idx = k_i
                break
        if dup_idx is None:
            kept.append(ent)
        else:
            # Prefer the taller / larger-area uncropped original over a 1200x630 social crop!
            prev = kept[dup_idx]
            ent_is_better = (ent["h"] > prev["h"] * 1.04 and ent["w"] >= prev["w"] * 0.92) or (ent["area"] > prev["area"] * 1.08)
            if ent_is_better:
                try:
                    os.remove(prev["path"])
                except Exception:
                    pass
                kept[dup_idx] = ent
            else:
                try:
                    os.remove(ent["path"])
                except Exception:
                    pass
    return [k["path"] for k in kept]


def run_job(job_path):
    with open(job_path, "r", encoding="utf-8") as f:
        job = json.load(f)

    bot_token = job["bot_token"]
    gemini_key = job.get("gemini_key", "")
    gemini_model = job.get("gemini_model", "gemini-3.5-flash")
    openrouter_key = job.get("openrouter_key", "")
    logo_path = job.get("logo_path") or DEFAULT_LOGO_PATH
    media_type = job["media_type"]  # 'photo' | 'album' | 'video'
    media_sources = job.get("media_sources") or ([job["media_source"]] if job.get("media_source") else [])
    referer = job.get("source_url", "")
    article_hint = job.get("article_hint", "")
    need_caption = bool(job.get("need_caption", False))
    deliveries = job["deliveries"]

    tmp_dir = tempfile.mkdtemp(prefix="shadayi_media_")
    try:
        if media_type in ("photo", "album"):
            localized_per_lang = {"fa": [], "ps": [], "ur": []}
            gen_captions = None
            gen_ctype = "news"

            downloaded_imgs = []
            for idx, src in enumerate(media_sources[:6]):
                in_img = os.path.join(tmp_dir, f"in_{idx}.bin")
                download_media_to_file(src, bot_token, in_img, referer=referer, max_bytes=18 * 1024 * 1024)
                downloaded_imgs.append(in_img)

            # Visually deduplicate so og:image crops + article images of the SAME photo NEVER send 2 copies!
            unique_imgs = deduplicate_downloaded_images(downloaded_imgs)

            for idx, in_img in enumerate(unique_imgs):
                loc = process_single_image_three_langs(
                    in_img,
                    tmp_dir,
                    f"card{idx}",
                    logo_path,
                    gemini_key,
                    gemini_model,
                    openrouter_key,
                    article_hint=article_hint,
                    need_caption=(need_caption and idx == 0),
                )
                if idx == 0 and loc.get("vision", {}).get("generated_captions"):
                    gen_captions = loc["vision"]["generated_captions"]
                    gen_ctype = "article" if str(loc["vision"].get("content_type", "")).lower() == "article" else "news"
                for lang in ("fa", "ps", "ur"):
                    if loc.get(lang):
                        localized_per_lang[lang].append(loc[lang])
                try:
                    if os.path.exists(in_img):
                        os.remove(in_img)
                except Exception:
                    pass
                del loc
                gc.collect()

            eff_kind = "album" if len(localized_per_lang["fa"]) >= 2 else "photo"
            for d in deliveries:
                lang = d["lang"]
                files = localized_per_lang.get(lang) or []
                if not files:
                    continue
                full_h = d.get("full_html") or ""
                short_h = d.get("short_caption_html") or ""
                if need_caption and gen_captions and gen_captions.get(lang):
                    full_h, short_h = build_caption_from_generated(lang, gen_captions[lang], gen_ctype)
                deliver_single_or_album(bot_token, d["chat_id"], eff_kind, files, full_h, short_h, lang=lang, bot_username=job.get("bot_username", ""))

            return {"ok": True, "mode": eff_kind, "cards": len(localized_per_lang["fa"]), "generated_captions": gen_captions}

        elif media_type == "video":
            in_vid = os.path.join(tmp_dir, "input_vid.mp4")
            download_media_to_file(media_sources[0], bot_token, in_vid, referer=referer, max_bytes=35 * 1024 * 1024)
            vw, vh = probe_video_dimensions(in_vid)
            meta = gemini_upload_and_analyze_video(
                in_vid, gemini_key, gemini_model, article_hint=article_hint, need_caption=need_caption
            )
            gen_captions = meta.get("generated_captions")

            for d in deliveries:
                lang = d["lang"]
                out_mp4 = os.path.join(tmp_dir, f"out_{lang}.mp4")
                render_localized_video_single_lang(in_vid, out_mp4, logo_path, meta, lang, vw, vh, tmp_dir)
                full_h = d.get("full_html") or ""
                short_h = d.get("short_caption_html") or ""
                if need_caption and gen_captions and gen_captions.get(lang):
                    full_h, short_h = build_caption_from_generated(lang, gen_captions[lang], "news")
                deliver_single_or_album(bot_token, d["chat_id"], "video", [out_mp4], full_h, short_h, lang=lang, bot_username=job.get("bot_username", ""))
                if os.path.exists(out_mp4):
                    os.remove(out_mp4)

            return {"ok": True, "mode": "video", "segments": len(meta.get("segments") or []), "generated_captions": gen_captions}

        else:
            raise RuntimeError(f"Unsupported media_type: {media_type}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def acquire_process_lock():
    """Serializes media_processor runs on 512MB containers so two parallel cron/webhook jobs never double RAM."""
    if _EARLY_LOCK_HANDLE is not None:
        return _EARLY_LOCK_HANDLE
    lock_file = os.path.join(tempfile.gettempdir(), "shadayi_media_processor.lock")
    lf = open(lock_file, "w")
    try:
        import fcntl
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
    except Exception:
        pass
    return lf


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(json.dumps({"ok": False, "error": "Usage: media_processor.py <job.json>"}))
        sys.exit(1)
    lock_handle = acquire_process_lock()
    try:
        res = run_job(sys.argv[1])
        print(json.dumps(res))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        sys.exit(1)
    finally:
        try:
            lock_handle.close()
        except Exception:
            pass
