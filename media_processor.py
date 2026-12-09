#!/usr/bin/env python3
"""
Shadayi Turkistan — AI Vision Image & Video Re-Branding & 3-Language Localizer
------------------------------------------------------------------------------
Handles:
  1. Single Photo / News Graphic Cards (e.g. Istiqlal Haber red cards, quote cards, watermarked photos)
  2. Multi-Photo Albums (localizes & re-brands every card in the album per language via sendMediaGroup)
  3. Videos with Burned-in Subtitles & Corner Logos (erases old logo via delogo, covers old burned-in
     subtitle bar via drawbox, overlays transparent "صدای ترکستان شرقی" logo, and burns HarfBuzz-shaped
     RTL Persian, Pashto, and Urdu timed subtitles via libass!)
"""

import base64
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
# AI VISION IMAGE ANALYSIS (GEMINI 3.5 FLASH + OPENROUTER VISION FALLBACK)
# ==============================================================================

def call_vision_image_analysis(image_bytes, mime_type, gemini_key, gemini_model, openrouter_key, article_hint="", need_caption=False):
    b64 = base64.b64encode(image_bytes).decode("ascii")
    caption_schema = ""
    if need_caption:
        caption_schema = """,
  "generated_captions": {
    "fa": {"title": "تیتر خبری به فارسی", "body": "متن کامل خبر به فارسی", "hashtags": ["#ترکستان_شرقی"]},
    "ps": {"title": "خبري سرلیک په پښتو", "body": "د خبر بشپړ متن په پښتو", "hashtags": ["#ختیځ_ترکستان"]},
    "ur": {"title": "اردو میں خبر کی سرخی", "body": "اردو میں مکمل خبر کا متن", "hashtags": ["#مشرقی_ترکستان"]}
  }"""

    prompt = f"""Analyze this news graphic/image carefully for automated localization into Persian (fa), Pashto (ps), and Urdu (ur), and brand logo replacement.
All bounding boxes MUST be integer coordinates [ymin, xmin, ymax, xmax] scaled from 0 to 1000.

1. "old_logos": Detect ALL existing channel/website logos, emblems (including any brand name text directly under the emblem like "ISTIQLAL"), or website URL watermarks (like "www.istiqlalhaber.com").
   - Give [ymin, xmin, ymax, xmax] covering the entire emblem + its label, and set "kind": "logo" or "url_watermark".
   - Ignore small browser/Telegram UI icons like a magnifying glass zoom icon if the image is a screenshot.
2. "text_regions": Detect ONLY graphic news template text boxes/badges/banners/headline cards burned onto the graphic (for example: top red category badge like "مۇھىم خەۋەر", bottom red news text box, lower-third headline banner).
   - CRITICAL: Do NOT include incidental real-world text inside a photograph (street signs, podium plaques, flags, documents). Only include graphic news template text overlays/boxes and set "is_template_graphic_text": true!
   - Do NOT include logos or website URLs in text_regions.
   - Set "box_2d": [ymin, xmin, ymax, xmax] covering 100% of the letters inside that colored box/badge while staying slightly inside the box's outer rounded corners or slanted borders.
   - Translate each region completely and naturally into journalistic:
     * "fa": Persian (فارسی)
     * "ps": Pashto (پښتو)
     * "ur": Urdu (اردو)
3. "new_logo_box": Recommend [ymin, xmin, ymax, xmax] to place our new brand logo (if an old corner/header logo was detected, place it in that exact header/corner area; otherwise pick a clean top corner away from faces and text).
{"4. Also generate full journalistic post titles, bodies, and hashtags in 'generated_captions' based on all text in the image." if need_caption else ""}

Article context hint:
{article_hint[:1500]}

Return STRICT JSON only:
{{
  "has_embedded_text": true,
  "old_logos": [{{"box_2d": [20, 50, 150, 175], "kind": "logo"}}],
  "text_regions": [
    {{
      "box_2d": [68, 580, 112, 800],
      "role": "badge",
      "is_template_graphic_text": true,
      "original_text": "...",
      "fa": "...",
      "ps": "...",
      "ur": "..."
    }}
  ],
  "new_logo_box": [20, 45, 145, 200]{caption_schema}
}}"""

    errors = []
    if gemini_key:
        for model in dict.fromkeys([gemini_model or "gemini-3.5-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite"]):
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
# PIXEL INPAINTING, SHAPE-PRESERVING BOX REPAINTING & RTL TEXT RENDERING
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


def clean_text_box_preserve_shape(pil_img, x1, y1, x2, y2, role="main_card"):
    arr = np.array(pil_img)
    h, w = arr.shape[:2]
    pad = max(4, int(min(x2 - x1, y2 - y1) * 0.045))
    sx1, sy1 = max(0, x1 - pad), max(0, y1 - pad)
    sx2, sy2 = min(w, x2 + pad), min(h, y2 + pad)

    roi = arr[sy1:sy2, sx1:sx2, :3].astype(np.float32)
    if roi.size == 0:
        return (200, 22, 40), (255, 255, 255)

    lum = 0.299 * roi[:, :, 0] + 0.587 * roi[:, :, 1] + 0.114 * roi[:, :, 2]
    sat = np.max(roi, axis=2) - np.min(roi, axis=2)

    non_white_mask = ~((lum > 175) & (sat < 90))
    if np.count_nonzero(non_white_mask) > 40:
        bg_candidates = roi[non_white_mask]
        high_sat = bg_candidates[(np.max(bg_candidates, axis=1) - np.min(bg_candidates, axis=1)) > 55]
        if len(high_sat) > 0.22 * len(bg_candidates):
            bg_med = np.median(high_sat, axis=0)
            bg_std = float(np.mean(np.std(high_sat, axis=0)))
        else:
            bg_med = np.median(bg_candidates, axis=0)
            bg_std = float(np.mean(np.std(bg_candidates, axis=0)))
    else:
        bg_med = np.median(roi.reshape(-1, 3), axis=0)
        bg_std = 20.0

    bg_rgb = tuple(int(round(c)) for c in bg_med)
    bg_lum = 0.299 * bg_rgb[0] + 0.587 * bg_rgb[1] + 0.114 * bg_rgb[2]
    text_rgb = (255, 255, 255) if bg_lum < 155 else (18, 24, 38)

    if bg_std < 44.0:
        diff_from_bg = np.linalg.norm(roi - bg_med[None, None, :], axis=2)
        if bg_lum < 155:
            glyph_mask = (lum > bg_lum + 22) & (diff_from_bg > 28)
        else:
            glyph_mask = (lum < bg_lum - 22) & (diff_from_bg > 28)

        # 4px radius dilation completely removes anti-aliased letter halos and Arabic dots
        mask_img = Image.fromarray((glyph_mask.astype(np.uint8) * 255), mode="L").filter(ImageFilter.MaxFilter(9))
        dilated = np.array(mask_img) > 0

        near_box = (diff_from_bg < 90) | glyph_mask
        valid_zone = np.array(
            Image.fromarray((near_box.astype(np.uint8) * 255), mode="L").filter(ImageFilter.MaxFilter(5))
        ) > 0

        paint_mask = dilated & valid_zone
        roi_out = arr[sy1:sy2, sx1:sx2, :3]
        roi_out[paint_mask] = np.array(bg_rgb, dtype=np.uint8)
        arr[sy1:sy2, sx1:sx2, :3] = roi_out
        pil_img.paste(Image.fromarray(arr), (0, 0))
        return bg_rgb, text_rgb
    else:
        inpaint_rect_bilinear(arr, sx1, sy1, sx2, sy2)
        base = Image.fromarray(arr).convert("RGBA")
        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        radius = max(8, int(min(sx2 - sx1, sy2 - sy1) * 0.12))
        card_color = (198, 20, 38, 238) if role in ("badge", "main_card") else (18, 25, 48, 230)
        odraw.rounded_rectangle([sx1, sy1, sx2, sy2], radius=radius, fill=card_color)
        pil_img.paste(Image.alpha_composite(base, overlay).convert("RGB"), (0, 0))
        return card_color[:3], (255, 255, 255)


def render_rtl_text_in_box(pil_img, text, x1, y1, x2, y2, text_rgb=(255, 255, 255), is_badge=False):
    text = (text or "").strip()
    if not text:
        return

    box_w = max(20, x2 - x1)
    box_h = max(16, y2 - y1)
    pad_x = max(6, int(box_w * (0.04 if is_badge else 0.05)))
    pad_y = max(2, int(box_h * (0.06 if is_badge else 0.05)))
    avail_w = max(16, box_w - 2 * pad_x)
    avail_h = max(12, box_h - 2 * pad_y)

    if HAS_PANGOCAIRO:
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, box_w, box_h)
        ctx = cairo.Context(surface)
        layout = PangoCairo.create_layout(ctx)
        layout.set_auto_dir(True)
        layout.set_alignment(Pango.Alignment.CENTER)
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        layout.set_width(avail_w * Pango.SCALE)
        layout.set_spacing(int(3 * Pango.SCALE))
        layout.set_text(text, -1)

        max_pt = min(68, max(14, int(avail_h * (0.64 if is_badge else 0.36))))
        min_pt = 9
        best_pt = min_pt
        lo, hi = min_pt, max_pt
        while lo <= hi:
            mid = (lo + hi) // 2
            layout.set_font_description(Pango.FontDescription(f"Noto Sans Arabic Bold {mid}"))
            pw, ph = layout.get_pixel_size()
            if pw <= avail_w + 4 and ph <= avail_h + 2:
                best_pt = mid
                lo = mid + 1
            else:
                hi = mid - 1

        layout.set_font_description(Pango.FontDescription(f"Noto Sans Arabic Bold {best_pt}"))
        pw, ph = layout.get_pixel_size()
        draw_x = (box_w - avail_w) / 2.0
        draw_y = max(1.0, (box_h - ph) / 2.0)

        if sum(text_rgb) > 500:
            ctx.save()
            ctx.translate(draw_x + 1.2, draw_y + 1.5)
            ctx.set_source_rgba(0, 0, 0, 0.30)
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


def stamp_brand_logo(pil_img, logo_path, new_logo_box, removed_logo_boxes):
    if not os.path.exists(logo_path):
        return
    logo = Image.open(logo_path).convert("RGBA")
    w, h = pil_img.size

    target_w = max(96, min(230, int(round(w * 0.155))))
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
        dest_x = int(round(w * 0.035))
        dest_y = int(round(h * 0.022))

    logo_resized = logo.resize((target_w, target_h), Image.Resampling.LANCZOS)
    arr = np.array(pil_img)
    patch = arr[dest_y : min(h, dest_y + target_h), dest_x : min(w, dest_x + target_w), :3]
    mean_lum = float(np.mean(patch)) if patch.size > 0 else 40.0

    base_rgba = pil_img.convert("RGBA")
    if mean_lum > 125.0:
        alpha = logo_resized.split()[3]
        shadow_alpha = alpha.filter(ImageFilter.GaussianBlur(radius=3))
        shadow = Image.new("RGBA", logo_resized.size, (8, 15, 35, 0))
        shadow.putalpha(shadow_alpha.point(lambda p: int(p * 0.75)))
        base_rgba.alpha_composite(shadow, dest=(dest_x + 1, dest_y + 2))

    base_rgba.alpha_composite(logo_resized, dest=(dest_x, dest_y))
    pil_img.paste(base_rgba.convert("RGB"), (0, 0))


def process_single_image_three_langs(img_path, out_dir, prefix, logo_path, gemini_key, gemini_model, openrouter_key, article_hint="", need_caption=False):
    with open(img_path, "rb") as f:
        img_bytes = f.read()

    pil_orig = Image.open(img_path).convert("RGB")
    w, h = pil_orig.size
    mime = "image/png" if img_path.lower().endswith(".png") else "image/jpeg"

    vision = call_vision_image_analysis(
        img_bytes, mime, gemini_key, gemini_model, openrouter_key, article_hint, need_caption=need_caption
    )
    old_logos = vision.get("old_logos") or []
    text_regions = [
        r for r in (vision.get("text_regions") or [])
        if r.get("is_template_graphic_text", True) and isinstance(r.get("box_2d"), list) and len(r["box_2d"]) == 4
    ]
    new_logo_box = vision.get("new_logo_box")

    clean_base = pil_orig.copy()
    arr_base = np.array(clean_base)
    removed_main_logos = []
    logo_pad = max(8, int(round(w * 0.014)))

    for lg in old_logos:
        box = lg.get("box_2d")
        if not isinstance(box, list) or len(box) != 4:
            continue
        kind = lg.get("kind", "logo")
        if kind == "url_watermark":
            px = norm_box_to_px(box, w, h, pad_px=3)
            if px:
                clean_text_box_preserve_shape(clean_base, px[0], px[1], px[2], px[3], role="badge")
                arr_base = np.array(clean_base)
        else:
            px = norm_box_to_px(box, w, h, pad_px=logo_pad)
            if px:
                inpaint_rect_bilinear(arr_base, px[0], px[1], px[2], px[3])
                clean_base = Image.fromarray(arr_base)
                removed_main_logos.append(box)

    prepared_regions = []
    for reg in text_regions:
        px = norm_box_to_px(reg["box_2d"], w, h, pad_px=3)
        if not px:
            continue
        role = reg.get("role", "main_card")
        _, text_rgb = clean_text_box_preserve_shape(clean_base, px[0], px[1], px[2], px[3], role=role)
        prepared_regions.append((px, text_rgb, role == "badge", reg))

    stamp_brand_logo(clean_base, logo_path, new_logo_box, removed_main_logos)

    if not prepared_regions:
        common_out = os.path.join(out_dir, f"{prefix}_common.jpg")
        clean_base.save(common_out, "JPEG", quality=93)
        return {"fa": common_out, "ps": common_out, "ur": common_out, "vision": vision}

    outputs = {"vision": vision}
    for lang in ("fa", "ps", "ur"):
        canvas = clean_base.copy()
        for px, text_rgb, is_badge, reg in prepared_regions:
            tr_txt = (reg.get(lang) or "").strip()
            if tr_txt:
                render_rtl_text_in_box(canvas, tr_txt, px[0], px[1], px[2], px[3], text_rgb=text_rgb, is_badge=is_badge)
        out_p = os.path.join(out_dir, f"{prefix}_{lang}.jpg")
        canvas.save(out_p, "JPEG", quality=93)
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
2. "has_burned_subtitles": true if the video has burned-in text/subtitles/lower-third news banners written on the video, else false.
3. "subtitle_box_2d": Give ONE [ymin, xmin, ymax, xmax] box covering the entire bottom burned-in text/banner area across the video so we can paint a clean broadcast bar over all old burned-in text (default [785, 30, 960, 970] if no burned-in text).
4. "subtitle_bg_hex": Hex color of the existing lower-third text bar (e.g. "#C8102E" if red bar, or "#111827" dark broadcast bar).
5. "new_logo_corner": "top_left" or "top_right" (pick the corner where old_logos[0] was removed, or cleanest top corner).
6. "segments": Read and translate ALL written/burned-in text (and spoken narration if text is brief) across the entire video timeline into Persian (fa), Pashto (ps), and Urdu (ur) with exact start_sec and end_sec timestamps!
{"7. Also generate complete post titles, bodies, and hashtags in 'generated_captions'." if need_caption else ""}

Context hint:
{article_hint[:1000]}

Return STRICT JSON only:
{{
  "old_logos": [[20, 25, 135, 175]],
  "has_burned_subtitles": true,
  "subtitle_box_2d": [780, 30, 960, 970],
  "subtitle_bg_hex": "#C8102E",
  "new_logo_corner": "top_left",
  "segments": [
    {{"start_sec": 0.0, "end_sec": 4.5, "fa": "...", "ps": "...", "ur": "..."}}
  ]{caption_schema}
}}"""

        model = gemini_model or "gemini-3.5-flash"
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
    margin_v = max(12, vh - sy2 + int(box_h * 0.15))
    margin_lr = max(24, int(vw * 0.07))
    font_size = max(20, min(52, int(round(vw * 0.038))))

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {vw}
PlayResY: {vh}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Noto Sans Arabic,{font_size},&H00FFFFFF,&H000000FF,&H00141414,&H64000000,-1,0,0,0,100,100,0,0,1,2,1,2,{margin_lr},{margin_lr},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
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

    segments = meta.get("segments") or []
    if segments:
        ass_path = os.path.join(tmp_dir, f"subs_{lang}.ass")
        write_ass_subtitle_file(ass_path, segments, lang, vw, vh, sub_px)
        escaped_ass = ass_path.replace("\\", "/").replace(":", "\\:")
        filters.append(f"ass='{escaped_ass}'")

    base_chain = ",".join(filters) if filters else "null"
    logo_w = max(76, min(210, int(round(vw * 0.15))))
    corner = meta.get("new_logo_corner", "top_left")
    ov_x = f"{int(vw * 0.03)}" if corner != "top_right" else f"W-w-{int(vw * 0.03)}"
    ov_y = f"{int(vh * 0.025)}"

    filter_complex = (
        f"[0:v]{base_chain}[vbase];"
        f"[1:v]scale={logo_w}:-1[vlogo];"
        f"[vbase][vlogo]overlay={ov_x}:{ov_y}[vout]"
    )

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
        "-crf", "25",
        "-pix_fmt", "yuv420p",
        "-c:a", "copy",
        "-movflags", "+faststart",
        out_mp4,
    ]
    subprocess.check_call(cmd)


# ==============================================================================
# TELEGRAM MULTIPART UPLOADERS (SINGLE PHOTO, ALBUM, VIDEO)
# ==============================================================================

def html_escape(s):
    return (
        str(s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def build_caption_from_generated(lang, gen_obj, source_url=""):
    meta = {
        "fa": ("🇮🇷", "منبع خبر", "⬇️ متن کامل خبر در پیام بعدی ⬇️"),
        "ps": ("🇦🇫", "د خبر سرچینه", "⬇️ بشپړ خبر په لاندې پیغام کې ⬇️"),
        "ur": ("🇵🇰", "خبر کا ماخذ", "⬇️ مکمل خبر اگلے پیغام میں ⬇️"),
    }[lang]
    title = html_escape(gen_obj.get("title") or "")
    body = html_escape(gen_obj.get("body") or "")
    tags = " ".join(
        (html_escape(t) if str(t).startswith("#") else f"#{html_escape(str(t).replace(' ', '_'))}")
        for t in (gen_obj.get("hashtags") or []) if str(t).strip()
    )
    src_line = f'🔗 <a href="{html_escape(source_url)}">{meta[1]}</a>' if source_url.startswith("http") else ""
    footer = "\n\n".join(x for x in [src_line, tags] if x)
    full_html = f"{meta[0]} <b>{title}</b>\n\n{body}" + (f"\n\n{footer}" if footer else "")
    short_html = f"{meta[0]} <b>{title}</b>\n\n{body[:480]}\n\n{meta[2]}"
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
    """files_list: list of (field_name, file_path, mime_type)"""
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
                "disable_web_page_preview": bool(msg_id),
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
    deliveries = job["deliveries"]  # list of {lang, chat_id, full_html, short_caption_html}

    tmp_dir = tempfile.mkdtemp(prefix="shadayi_media_")
    try:
        if media_type in ("photo", "album"):
            localized_per_lang = {"fa": [], "ps": [], "ur": []}
            gen_captions = None

            for idx, src in enumerate(media_sources[:6]):
                in_img = os.path.join(tmp_dir, f"in_{idx}.jpg")
                download_media_to_file(src, bot_token, in_img, referer=referer, max_bytes=15 * 1024 * 1024)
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
                for lang in ("fa", "ps", "ur"):
                    if loc.get(lang):
                        localized_per_lang[lang].append(loc[lang])

            eff_kind = "album" if len(localized_per_lang["fa"]) >= 2 else "photo"
            for d in deliveries:
                lang = d["lang"]
                files = localized_per_lang.get(lang) or []
                if not files:
                    continue
                full_h = d.get("full_html") or ""
                short_h = d.get("short_caption_html") or ""
                if need_caption and gen_captions and gen_captions.get(lang):
                    full_h, short_h = build_caption_from_generated(lang, gen_captions[lang], referer)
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
                    full_h, short_h = build_caption_from_generated(lang, gen_captions[lang], referer)
                deliver_single_or_album(bot_token, d["chat_id"], "video", [out_mp4], full_h, short_h)
                if os.path.exists(out_mp4):
                    os.remove(out_mp4)

            return {"ok": True, "mode": "video", "segments": len(meta.get("segments") or []), "generated_captions": gen_captions}

        else:
            raise RuntimeError(f"Unsupported media_type: {media_type}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(json.dumps({"ok": False, "error": "Usage: media_processor.py <job.json>"}))
        sys.exit(1)
    try:
        res = run_job(sys.argv[1])
        print(json.dumps(res))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        sys.exit(1)
