#!/usr/bin/env python3
"""
Shadayi Turkistan â€” AI Vision Image & Video Re-Branding & 3-Language Localizer (v2 HD)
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
    "fa": {"title": "طھغŒطھط± ط®ط¨ط±غŒ ط¨ظ‡ ظپط§ط±ط³غŒ", "body": "ظ…طھظ† ع©ط§ظ…ظ„ ط®ط¨ط± ط¨ظ‡ ظپط§ط±ط³غŒ", "hashtags": ["#طھط±ع©ط³طھط§ظ†_ط´ط±ظ‚غŒ"]},
    "ps": {"title": "ط®ط¨ط±ظٹ ط³ط±ظ„غŒع© ظ¾ظ‡ ظ¾عڑطھظˆ", "body": "ط¯ ط®ط¨ط± ط¨ط´ظ¾ع“ ظ…طھظ† ظ¾ظ‡ ظ¾عڑطھظˆ", "hashtags": ["#ط®طھغŒعپ_طھط±ع©ط³طھط§ظ†"]},
    "ur": {"title": "ط§ط±ط¯ظˆ ظ…غŒع؛ ط®ط¨ط± ع©غŒ ط³ط±ط®غŒ", "body": "ط§ط±ط¯ظˆ ظ…غŒع؛ ظ…ع©ظ…ظ„ ط®ط¨ط± ع©ط§ ظ…طھظ†", "hashtags": ["#ظ…ط´ط±ظ‚غŒ_طھط±ع©ط³طھط§ظ†"]}
  }"""

    prompt = f"""Analyze this news graphic/image carefully for automated localization into Persian/Dari (fa), Pashto (ps), and Urdu (ur), modesty privacy blur, and brand logo replacement.
All bounding boxes MUST be integer coordinates [ymin, xmin, ymax, xmax] scaled from 0 to 1000.

1. "old_logos": Detect ALL existing channel/website logos, emblems (including any brand name text directly under the emblem like "ISTIQLAL"), or website URL watermarks (like "www.istiqlalhaber.com").
   - Give [ymin, xmin, ymax, xmax] covering the entire emblem + its label, and set "kind": "logo" or "url_watermark".
2. "modesty_blur_regions": Inspect ALL people visible in the photograph carefully:
   - If ANY woman/female person has uncovered hair / bare head (not wearing a hijab/headscarf covering her hair), add a bounding box [ymin, xmin, ymax, xmax] with "part": "head_face_neck" that generously covers her ENTIRE hair, face, and neck together.
   - If ANY woman/female person has an open/low neckline, exposed chest, collarbone, or cleavage area, add a bounding box [ymin, xmin, ymax, xmax] with "part": "chest_neckline" covering that exposed chest/neckline area.
   - Do NOT add modesty_blur_regions for men, and do NOT blur the face of a woman who is wearing a proper hijab/headscarf covering her hair (unless her chest/neckline is open, in which case only include "chest_neckline").
3. "text_regions": Detect ALL added news headline banners, colored or gradient headline strips across photos (such as purple/blue/red/black headline bars with Uyghur/Arabic/Turkish yellow or white text!), red news summary cards, quote overlays, and category badges (like "ظ…غ‡ع¾ظ‰ظ… ط®غ•غ‹غ•ط±")!
   - IMPORTANT: ALWAYS include ANY Uyghur (ط¦غ‡ظٹط؛غ‡ط±ع†غ•), Arabic, or Turkish headline banner/strip/card added onto the image (even if placed over a movie poster or photograph!) and set "is_template_graphic_text": true!
   - Only exclude tiny physical background scene text in other languages (such as small Chinese movie poster credits, street signs, or podium plaques).
   - Do NOT include logos or website URLs in text_regions.
   - Set "box_2d": [ymin, xmin, ymax, xmax] covering 100% of the letters inside that banner/box/badge: from the TOP of the FIRST line to the BOTTOM of the LAST line (multi-line cards often have 4-6 lines - never cut off the last line!). Prefer the full card/banner rectangle.
   - "original_text" must contain ALL lines, and each translation must translate ALL lines completely.
   - Translate each region completely and naturally into journalistic:
     * "fa": Persian / Dari (ظپط§ط±ط³غŒ / ط¯ط±غŒ)
     * "ps": Pashto (ظ¾عڑطھظˆ)
     * "ur": Urdu (ط§ط±ط¯ظˆ)
4. "new_logo_box": Recommend [ymin, xmin, ymax, xmax] to place our new brand logo (if an old corner/header logo was detected, place it in that exact header/corner area; otherwise pick a clean top-left or top-right corner away from faces and headline banners).
{"5. Set 'content_type' to 'article' if this is an opinion/commentary/essay piece, else 'news', and generate full journalistic post titles, bodies, and hashtags in 'generated_captions'." if need_caption else ""}

Article context hint:
{article_hint[:1500]}

Return STRICT JSON only:
{{
  "has_embedded_text": true,
  "old_logos": [{{"box_2d": [20, 50, 150, 175], "kind": "logo"}}],
  "modesty_blur_regions": [
    {{"box_2d": [120, 340, 380, 520], "part": "head_face_neck"}}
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
  ],
  "new_logo_box": [20, 35, 145, 220]{caption_schema}
}}"""

    errors = []
    if gemini_key:
        model_pool = list(dict.fromkeys([
            gemini_model or "gemini-3.5-flash-lite",
            "gemini-3.5-flash-lite",
            "gemini-3.7-flash",
            "gemini-3.1-flash-lite",
            "gemini-3.5-flash",
        ]))
        for model in model_pool:
            try:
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
                    timeout=75,
                )
                resp = json.loads(raw.decode("utf-8"))
                txt = "".join(p.get("text", "") for p in resp["candidates"][0]["content"]["parts"])
                return clean_json_response(txt)
            except Exception as e:
                errors.append(f"gemini({model}): {e}")

    if openrouter_key:
        for model in ["google/gemini-2.0-flash-001", "google/gemini-2.5-flash"]:
            try:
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
                    timeout=75,
                )
                resp = json.loads(raw.decode("utf-8"))
                txt = resp["choices"][0]["message"]["content"]
                return clean_json_response(txt)
            except Exception as e:
                errors.append(f"openrouter({model}): {e}")

    raise RuntimeError("Vision analysis failed: " + " | ".join(errors))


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
    pad = max(4, int(min(x2 - x1, y2 - y1) * 0.045))
    sx1, sy1 = max(0, x1 - pad), max(0, y1 - pad)
    sx2, sy2 = min(w, x2 + pad), min(h, y2 + pad)

    roi = arr[sy1:sy2, sx1:sx2, :3].astype(np.float32)
    rh, rw = roi.shape[:2]
    if roi.size == 0 or rh < 4 or rw < 4:
        return (200, 22, 40), (255, 255, 255)

    lum = 0.299 * roi[:, :, 0] + 0.587 * roi[:, :, 1] + 0.114 * roi[:, :, 2]

    # Slice horizontally into up to 16 columns so horizontal gradients (e.g. purple -> blue) are modeled smoothly!
    num_slices = max(1, min(16, rw // 24))
    slice_edges = np.linspace(0, rw, num_slices + 1, dtype=int)
    slice_bgs = []
    slice_stds = []
    slice_centers = []

    for i in range(num_slices):
        cx1, cx2 = slice_edges[i], slice_edges[i + 1]
        if cx2 <= cx1:
            continue
        sub = roi[:, cx1:cx2, :]
        sub_lum = lum[:, cx1:cx2]
        # Exclude bright text pixels (both bright white AND bright golden-yellow have higher luminance than dark banners!)
        p65 = np.percentile(sub_lum, 62)
        dark_or_mid = sub_lum <= p65
        if np.count_nonzero(dark_or_mid) > 15:
            cand = sub[dark_or_mid]
            # If saturated colored box (like red card), prefer saturated background pixels over dark navy corners
            sat_cand = cand[(np.max(cand, axis=1) - np.min(cand, axis=1)) > 50]
            if len(sat_cand) > 0.30 * len(cand):
                med = np.median(sat_cand, axis=0)
                std = float(np.mean(np.std(sat_cand, axis=0)))
            else:
                med = np.median(cand, axis=0)
                std = float(np.mean(np.std(cand, axis=0)))
        else:
            med = np.median(sub.reshape(-1, 3), axis=0)
            std = 25.0
        slice_bgs.append(med)
        slice_stds.append(std)
        slice_centers.append(0.5 * (cx1 + cx2))

    mean_local_std = float(np.mean(slice_stds)) if slice_stds else 30.0
    overall_bg = np.median(np.array(slice_bgs), axis=0)
    bg_rgb = tuple(int(round(c)) for c in overall_bg)
    bg_lum = 0.299 * bg_rgb[0] + 0.587 * bg_rgb[1] + 0.114 * bg_rgb[2]

    # Detect original text color (preserve golden-yellow text if banner originally used golden-yellow!)
    bright_pixels = roi[lum > max(150.0, bg_lum + 45.0)]
    text_rgb = (255, 255, 255)
    if len(bright_pixels) > 30:
        med_txt = np.median(bright_pixels, axis=0)
        if med_txt[0] > 195 and med_txt[1] > 145 and med_txt[2] < 95 and (med_txt[0] - med_txt[2]) > 105:
            text_rgb = (255, 218, 68)  # Crisp broadcast golden-yellow matching original banner style!
    elif bg_lum >= 165:
        text_rgb = (16, 22, 38)

    if mean_local_std < 42.0 and len(slice_bgs) >= 1:
        # Build smooth interpolated 2D gradient background across width rw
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
            glyph_mask = ((lum > local_bg_lum + 20) & (diff_from_bg > 26)) | (diff_from_bg > 58)
        else:
            glyph_mask = (lum < local_bg_lum - 20) & (diff_from_bg > 26)

        # Avoid painting outside slanted badge corners (keep pixels that belong to the banner/box)
        near_box = (diff_from_bg < 88) | (lum > local_bg_lum + 20)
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
        return bg_rgb, text_rgb
    else:
        # Complex photo background behind floating headline: inpaint & draw sleek rounded broadcast banner
        inpaint_rect_bilinear(arr, sx1, sy1, sx2, sy2)
        base = Image.fromarray(arr).convert("RGBA")
        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        radius = max(8, int(min(sx2 - sx1, sy2 - sy1) * 0.14))
        card_color = (196, 20, 38, 240) if role in ("badge", "main_card") else (16, 30, 68, 236)
        odraw.rounded_rectangle([sx1, sy1, sx2, sy2], radius=radius, fill=card_color)
        pil_img.paste(Image.alpha_composite(base, overlay).convert("RGB"), (0, 0))
        return card_color[:3], text_rgb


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
    Applies a smooth, natural ~30% optical soft-focus blur over uncovered women's
    hair+face+neck and/or exposed chest/neckline regions using elliptical masks with wide
    Gaussian feathering so the blur melts invisibly into the surrounding photograph
    with zero harsh borders!
    """
    if not modesty_regions:
        return

    w, h = pil_img.size
    valid_px_boxes = []
    for reg in modesty_regions:
        box = reg.get("box_2d") if isinstance(reg, dict) else reg
        if not isinstance(box, list) or len(box) != 4:
            continue
        px = norm_box_to_px(box, w, h, pad_px=0)
        if px:
            x1, y1, x2, y2 = px
            bw, bh = x2 - x1, y2 - y1
            # Expand (~15%) so hair edges, neck sides, and neckline are comfortably covered
            ex = int(round(bw * 0.15))
            ey = int(round(bh * 0.12))
            nx1 = max(0, x1 - ex)
            ny1 = max(0, y1 - ey)
            nx2 = min(w, x2 + ex)
            ny2 = min(h, y2 + ey)
            valid_px_boxes.append((nx1, ny1, nx2, ny2))

    if not valid_px_boxes:
        return

    # Group regions by similar scale or process seamlessly on unified image
    # Note: adjacent head_face_neck + chest_neckline boxes fuse together when drawn onto a shared mask!
    avg_dim = float(np.mean([min(b[2] - b[0], b[3] - b[1]) for b in valid_px_boxes]))
    long_side = float(max(w, h))
    # CONSISTENT standard-strength blur: never weaker than ~2.2% of the image size,
    # so small/tight AI boxes no longer produce a faint, washed-out blur.
    blur_radius = max(16.0, min(36.0, max(avg_dim * 0.13, long_side * 0.022)))
    feather_radius = max(12.0, min(40.0, max(avg_dim * 0.16, long_side * 0.014)))

    mask = Image.new("L", (w, h), 0)
    mdraw = ImageDraw.Draw(mask)
    # Grow each ellipse outward by the feather width so the WHOLE face/hair/neck stays at
    # full blur strength and only the outer rim fades smoothly into the photo.
    grow = int(round(feather_radius * 0.9))
    for nx1, ny1, nx2, ny2 in valid_px_boxes:
        mdraw.ellipse([max(0, nx1 - grow), max(0, ny1 - grow), min(w, nx2 + grow), min(h, ny2 + grow)], fill=255)

    # Wide Gaussian feathering makes the blur boundary melt smoothly into the photo!
    feathered_mask = mask.filter(ImageFilter.GaussianBlur(radius=feather_radius))
    blurred_img = pil_img.filter(ImageFilter.GaussianBlur(radius=blur_radius))

    composited = Image.composite(blurred_img, pil_img, feathered_mask)
    pil_img.paste(composited, (0, 0))
    del mask, feathered_mask, blurred_img, composited
    gc.collect()


def stamp_brand_logo(pil_img, logo_path, new_logo_box, removed_logo_boxes, forbidden_boxes=None):
    """
    Stamps the HD 866x705 'طµط¯ط§غŒ طھط±ع©ط³طھط§ظ† ط´ط±ظ‚غŒ' logo at ~20% width with crisp UnsharpMask
    and universal contrast glow/shadow so it looks vivid, opaque, and sharp on ANY background!
    """
    if not os.path.exists(logo_path):
        return
    logo = Image.open(logo_path).convert("RGBA")
    w, h = pil_img.size

    target_w = max(84, min(195, int(round(w * 0.135))))
    target_h = int(round(logo.height * (target_w / float(logo.width))))

    px_box = None
    if removed_logo_boxes:
        px_box = norm_box_to_px(removed_logo_boxes[0], w, h)
    if not px_box and new_logo_box and len(new_logo_box) == 4:
        px_box = norm_box_to_px(new_logo_box, w, h)

    if px_box:
        bx1, by1, bx2, by2 = px_box
        cx, cy = (bx1 + bx2) // 2, (by1 + by2) // 2
        dest_x = max(14, min(w - target_w - 14, min(bx1, cx - target_w // 2)))
        dest_y = max(10, min(h - target_h - 10, min(by1, cy - target_h // 2)))
    else:
        dest_x = int(round(w * 0.03))
        dest_y = int(round(h * 0.02))

    # Ensure logo does not collide with an upper headline banner if placed near top
    if forbidden_boxes:
        for fx1, fy1, fx2, fy2 in forbidden_boxes:
            overlap_x = not (dest_x + target_w < fx1 or dest_x > fx2)
            overlap_y = not (dest_y + target_h < fy1 or dest_y > fy2)
            if overlap_x and overlap_y and fy1 > target_h * 0.65:
                dest_y = max(4, fy1 - target_h - 4)

    logo_resized = logo.resize((target_w, target_h), Image.Resampling.LANCZOS)
    # Sharpen RGB channels cleanly after downscaling for razor-crisp small calligraphy edges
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
        # Tight crisp dark drop-shadow so yellow & cyan pop cleanly without blurry halo
        halo_a = a_ch.filter(ImageFilter.GaussianBlur(radius=1.6))
        shadow = Image.new("RGBA", logo_resized.size, (6, 14, 34, 0))
        shadow.putalpha(halo_a.point(lambda p: min(220, int(p * 0.82))))
        base_rgba.alpha_composite(shadow, dest=(dest_x + 1, dest_y + 1))
    else:
        # Tight subtle edge separation on very dark backgrounds
        rim_a = a_ch.filter(ImageFilter.GaussianBlur(radius=1.5))
        rim = Image.new("RGBA", logo_resized.size, (255, 255, 255, 0))
        rim.putalpha(rim_a.point(lambda p: min(55, int(p * 0.18))))
        base_rgba.alpha_composite(rim, dest=(dest_x, dest_y))

    base_rgba.alpha_composite(logo_resized, dest=(dest_x, dest_y))
    pil_img.paste(base_rgba.convert("RGB"), (0, 0))


def stamp_website_url_slot(pil_img, lang, url_slots):
    """
    Writes the language-specific website address (e.g. sadaye-turkistansharqi.com/fa)
    into the image's website URL slot (or draws a sleek bottom pill if the image had none).
    """
    _, short_site = LANG_SITE_URLS.get(lang, LANG_SITE_URLS["fa"])
    w, h = pil_img.size

    if url_slots:
        # Use existing website URL slot (widened cleanly so the 29-char domain is big & readable!)
        ux1, uy1, ux2, uy2, bg_rgb = url_slots[0]
        cx = (ux1 + ux2) // 2
        min_w = int(round(w * 0.54))
        slot_h = max(int(round(h * 0.036)), uy2 - uy1 + 4)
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
        # Draw a sleek bottom-center broadcast website pill
        pill_w = int(round(w * 0.54))
        pill_h = max(24, int(round(h * 0.042)))
        nx1 = (w - pill_w) // 2
        nx2 = nx1 + pill_w
        ny2 = h - max(8, int(round(h * 0.016)))
        ny1 = max(4, ny2 - pill_h)

        base = pil_img.convert("RGBA")
        ov = Image.new("RGBA", base.size, (0, 0, 0, 0))
        odraw = ImageDraw.Draw(ov)
        rad = pill_h // 2
        odraw.rounded_rectangle(
            [nx1, ny1, nx2, ny2],
            radius=rad,
            fill=(10, 22, 54, 232),
            outline=(250, 204, 21, 210),
            width=max(1, int(round(w * 0.002))),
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
        if kind == "url_watermark":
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
        px = norm_box_to_px(reg["box_2d"], w, h, pad_px=3)
        if not px:
            continue
        role = reg.get("role", "main_card")
        # Grow the AI box to the real card edges so NO leftover original line survives under the translation
        blocked = [s[:4] for s in url_slots] + [b for j, b in enumerate(other_text_px) if b and j != idx]
        try:
            ex = expand_box_to_card(clean_base, px[0], px[1], px[2], px[3], blocked_boxes=blocked)
        except Exception:
            ex = px
        # Erase over the whole card area, but render the new text with a comfortable inner margin
        _, text_rgb = clean_text_box_preserve_shape(clean_base, ex[0], ex[1], ex[2], ex[3], role=role)
        mx = int((ex[2] - ex[0]) * 0.04)
        my = int((ex[3] - ex[1]) * 0.06)
        render_px = (min(px[0], ex[0] + mx), min(px[1], ex[1] + my), max(px[2], ex[2] - mx), max(px[3], ex[3] - my))
        prepared_regions.append((render_px, text_rgb, role == "badge", reg))
        forbidden_for_logo.append(ex)

    stamp_brand_logo(clean_base, logo_path, new_logo_box, removed_main_logos, forbidden_boxes=forbidden_for_logo)

    # Always generate per-language high-definition image because each language gets its own website URL!
    outputs = {"vision": vision}
    for lang in ("fa", "ps", "ur"):
        canvas = clean_base.copy()
        for px, text_rgb, is_badge, reg in prepared_regions:
            tr_txt = (reg.get(lang) or "").strip()
            if tr_txt:
                render_text_in_box(canvas, tr_txt, px[0], px[1], px[2], px[3], text_rgb=text_rgb, is_badge=is_badge)
        stamp_website_url_slot(canvas, lang, url_slots)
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
    "fa": {"title": "طھغŒطھط± ظˆغŒط¯غŒظˆ ط¨ظ‡ ظپط§ط±ط³غŒ", "body": "ط´ط±ط­ ع©ط§ظ…ظ„ ط®ط¨ط± ظˆغŒط¯غŒظˆغŒغŒ ط¨ظ‡ ظپط§ط±ط³غŒ", "hashtags": ["#طھط±ع©ط³طھط§ظ†_ط´ط±ظ‚غŒ"]},
    "ps": {"title": "ط¯ ظˆغŒع‰غŒظˆ ط³ط±ظ„غŒع© ظ¾ظ‡ ظ¾عڑطھظˆ", "body": "ظ¾ظ‡ ظ¾عڑطھظˆ ع©غگ ط¯ ظˆغŒع‰غŒظˆ ط¨ط´ظ¾ع“ ط®ط¨ط±", "hashtags": ["#ط®طھغŒعپ_طھط±ع©ط³طھط§ظ†"]},
    "ur": {"title": "ط§ط±ط¯ظˆ ظ…غŒع؛ ظˆغŒعˆغŒظˆ ع©غŒ ط³ط±ط®غŒ", "body": "ط§ط±ط¯ظˆ ظ…غŒع؛ ظˆغŒعˆغŒظˆ ط®ط¨ط± ع©غŒ ظ…ع©ظ…ظ„ طھظپطµغŒظ„", "hashtags": ["#ظ…ط´ط±ظ‚غŒ_طھط±ع©ط³طھط§ظ†"]}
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

        model_pool = list(dict.fromkeys([
            gemini_model or "gemini-3.5-flash-lite",
            "gemini-3.5-flash-lite",
            "gemini-3.7-flash",
            "gemini-3.1-flash-lite",
            "gemini-3.5-flash",
        ]))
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
    logo_w = max(76, min(185, int(round(vw * 0.13))))
    corner = meta.get("new_logo_corner", "top_left")
    ov_x = f"{int(vw * 0.03)}" if corner != "top_right" else f"W-w-{int(vw * 0.03)}"
    ov_y = f"{int(vh * 0.022)}"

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
        "fa": ("ًں‡®ًں‡·", "#ظ…ظ‚ط§ظ„ظ‡" if content_type == "article" else "#ط§ط®ط¨ط§ط±", "â¬‡ï¸ڈ ظ…طھظ† ع©ط§ظ…ظ„ ط®ط¨ط± ط¯ط± ظ¾غŒط§ظ… ط¨ط¹ط¯غŒ â¬‡ï¸ڈ"),
        "ps": ("ًں‡¦ًں‡«", "#ظ„غŒع©ظ†ظ‡" if content_type == "article" else "#ط®ط¨ط±ظˆظ†ظ‡", "â¬‡ï¸ڈ ط¨ط´ظ¾ع“ ط®ط¨ط± ظ¾ظ‡ ظ„ط§ظ†ط¯غگ ظ¾غŒط؛ط§ظ… ع©غگ â¬‡ï¸ڈ"),
        "ur": ("ًں‡µًں‡°", "#ظ…ط¶ظ…ظˆظ†" if content_type == "article" else "#ط®ط¨ط±غŒع؛", "â¬‡ï¸ڈ ظ…ع©ظ…ظ„ ط®ط¨ط± ط§ع¯ظ„غ’ ظ¾غŒط؛ط§ظ… ظ…غŒع؛ â¬‡ï¸ڈ"),
    }[lang]
    full_site, _ = LANG_SITE_URLS.get(lang, LANG_SITE_URLS["fa"])
    title = html_escape(gen_obj.get("title") or "")
    cat_tag = meta[1]
    body = html_escape(gen_obj.get("body") or "")
    tags = " ".join(
        (html_escape(t) if str(t).startswith("#") else f"#{html_escape(str(t).replace(' ', '_'))}")
        for t in (gen_obj.get("hashtags") or []) if str(t).strip()
    )
    site_line = f'ًںŒگ <a href="{full_site}">{full_site}</a>'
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


def deliver_single_or_album(bot_token, chat_id, media_kind, file_paths, full_html, short_caption_html):
    plain_len = len(re.sub(r"<[^>]+>", "", full_html))
    fits = plain_len <= 950 and len(full_html) <= 1015
    caption = full_html if fits else short_caption_html[:1000]

    msg_id = None
    if media_kind == "album" and len(file_paths) >= 2:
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
    return bool(msg_id)


# ==============================================================================
# MAIN JOB RUNNER
# ==============================================================================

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

            for idx, src in enumerate(media_sources[:6]):
                in_img = os.path.join(tmp_dir, f"in_{idx}.bin")
                download_media_to_file(src, bot_token, in_img, referer=referer, max_bytes=18 * 1024 * 1024)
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
                deliver_single_or_album(bot_token, d["chat_id"], eff_kind, files, full_h, short_h)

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
                deliver_single_or_album(bot_token, d["chat_id"], "video", [out_mp4], full_h, short_h)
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
