"""
cta_links.py - standing CTA link rule (Arjun Dayaveer, 23 Dec 2026).

SHORT captions / titles / descriptions (X, Threads, any character-limited place):
    must contain BOTH https://deekoyaai.in and https://shop.deekoyaai.in
LONG captions / descriptions (Instagram, Facebook, YouTube, Quora, Telegram, manual caption.txt):
    must contain both website links PLUS the brand's other active social media links.
Links that are already present in the caption are not repeated.
Brand link lists live in schedule_config.json -> brands.<brand>.links (with built-in defaults below).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent

WEBSITE = "https://deekoyaai.in"
SHOP = "https://shop.deekoyaai.in"

DEFAULT_LINKS = {
    "deekoya": [
        ("website", "🌐 Website", WEBSITE),
        ("shop", "🛒 AI Store", SHOP),
        ("instagram", "📸 Instagram", "https://www.instagram.com/deekoya_ai/"),
        ("youtube", "▶️ YouTube", "https://www.youtube.com/@deekoyaai.official"),
        ("facebook", "📘 Facebook", "https://www.facebook.com/profile.php?id=61580031655858"),
        ("threads", "🧵 Threads", "https://www.threads.net/@deekoya_ai"),
        ("pinterest", "📌 Pinterest", "https://www.pinterest.com/deekoyaai/"),
        ("quora", "❓ Quora", "https://www.quora.com/profile/DEEKOYA-AI"),
        ("telegram", "✈️ Telegram", "https://t.me/deekoyaai"),
    ],
    "arjun": [
        ("website", "🌐 Website", WEBSITE),
        ("shop", "🛒 AI Store", SHOP),
        ("instagram", "📸 Instagram", "https://www.instagram.com/ai_by_arjun_dayaveer/"),
        ("youtube", "▶️ YouTube", "https://www.youtube.com/@AI_by_Arjun_Dayaveer"),
        ("facebook", "📘 Facebook", "https://www.facebook.com/profile.php?id=1461453170386275"),
        ("pinterest", "📌 Pinterest", "https://www.pinterest.com/aibyarjundayaveer/"),
        ("quora", "❓ Quora", "https://www.quora.com/profile/AI-by-Arjun-Dayaveer"),
        ("telegram", "✈️ Telegram", "https://t.me/aibyarjundayaveer"),
    ],
}

SHORT_PLATFORMS = {"x", "twitter", "threads"}
CTA_HEADER = "🔗 Follow / visit us everywhere:"


def _norm_brand(brand: str) -> str:
    b = (brand or "").strip().lower()
    if b in DEFAULT_LINKS:
        return b
    if "arjun" in b:
        return "arjun"
    return "deekoya"


def brand_links(brand: str) -> list[tuple[str, str, str]]:
    b = _norm_brand(brand)
    try:
        cfg = json.loads((ROOT / "schedule_config.json").read_text(encoding="utf-8"))
        items = cfg.get("brands", {}).get(b, {}).get("links")
        if isinstance(items, list) and items:
            out = []
            for it in items:
                if isinstance(it, dict) and it.get("url"):
                    out.append((it.get("platform", ""), it.get("label", ""), it["url"]))
            if out:
                return out
    except Exception:
        pass
    return list(DEFAULT_LINKS[b])


def _has_url(text: str, url: str) -> bool:
    """True if url already appears in text (trailing slash / http vs https / www ignored)."""
    def key(u: str) -> str:
        u = u.lower().strip()
        u = re.sub(r"^https?://", "", u)
        u = re.sub(r"^www\.", "", u)
        return u.rstrip("/")
    k = key(url)
    t = (text or "").lower()
    t = t.replace("http://", "").replace("https://", "")
    # match the exact URL, not a longer one (e.g. deekoyaai.in must not match deekoyaai.in/posts/x,
    # and must not match shop.deekoyaai.in)
    pat = r"(?<![a-z0-9./_-])(?:www\.)?" + re.escape(k) + r"/?(?![a-z0-9/_.?=&%-])"
    return re.search(pat, t) is not None


def build_cta_block(brand: str, platform: str | None = None, mode: str = "long", existing: str = "") -> str:
    """Return the CTA text to append. Links already present in 'existing' are skipped.
    The current platform's own link is omitted in long mode."""
    links = brand_links(brand)
    platform = (platform or "").lower()
    if mode == "short":
        wanted = [(p, l, u) for (p, l, u) in links if p in ("website", "shop")]
        missing = [u for (_, _, u) in wanted if not _has_url(existing, u)]
        return "\n".join(missing)
    lines = []
    for p, label, url in links:
        if p == platform and p not in ("website", "shop"):
            continue
        if _has_url(existing, url):
            continue
        lines.append(f"{label}: {url}" if label else url)
    if not lines:
        return ""
    return CTA_HEADER + "\n" + "\n".join(lines)


def _split_hashtags(caption: str) -> tuple[str, str]:
    """Split trailing hashtag block so the CTA is inserted before the hashtags."""
    lines = (caption or "").rstrip().split("\n")
    i = len(lines)
    while i > 0 and (not lines[i - 1].strip() or all(tok.startswith("#") for tok in lines[i - 1].split())):
        i -= 1
    body = "\n".join(lines[:i]).rstrip()
    tags = "\n".join(lines[i:]).strip()
    return body, tags


def apply_cta(caption: str, brand: str, platform: str | None = None, mode: str | None = None) -> str:
    """Append the standing CTA block to a caption (idempotent)."""
    platform = (platform or "").lower()
    if mode is None:
        mode = "short" if platform in SHORT_PLATFORMS else "long"
    caption = caption or ""
    block = build_cta_block(brand, platform, mode, existing=caption)
    if not block:
        return caption
    if mode == "short":
        return caption.rstrip() + "\n" + block
    body, tags = _split_hashtags(caption)
    out = body + "\n\n" + block
    if tags:
        out += "\n\n" + tags
    return out


def fit_short(title: str, hashtags: list[str] | None, brand: str, limit: int = 280) -> str:
    """Short-caption text (X) that always ends with both website links, within limit.
    X counts every URL as 23 characters."""
    cta = "\n".join(u for (p, _, u) in brand_links(brand) if p in ("website", "shop"))

    def xlen(s: str) -> int:
        return len(re.sub(r"https?://\S+", "x" * 23, s))

    tags = " ".join((hashtags or [])[:3])
    title = (title or "").strip()
    for use_tags in (True, False):
        tail = (("\n\n" + tags) if (use_tags and tags) else "") + "\n" + cta
        room = limit - xlen(tail) - 1
        t = title if len(title) <= room else title[: max(room - 1, 0)].rstrip() + "…"
        text = t + tail
        if xlen(text) <= limit:
            return text
    return cta
