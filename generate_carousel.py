#!/usr/bin/env python3
"""
generate_carousel.py - turn planned deekoyaai.in topics into 10-slide 3:4 (1080x1440) carousels.

Zero Grok Bot credits: copy is written by
  1. Google Gemini free tier (GOOGLE_AI_STUDIO_API_KEY or GEMINI_API_KEY), or
  2. any OpenAI-compatible endpoint you own (LLM_API_BASE + LLM_API_KEY + LLM_MODEL), or
  3. the built-in extractive writer (no key at all) that only reuses sentences from
     deekoyaai.in and the original source article.
Every number that appears on a slide is checked against the source text; if an LLM slide
contains a number that is not in the sources, the extractive version is used instead.

Visuals are authentic: og:image / figures from the original source or official page,
in-article images on deekoyaai.in, arXiv PDF pages for research papers, and (fallback)
a screenshot of the live source page. No AI-generated imagery.

Usage:
  python generate_carousel.py                          # all topics in state/daily_plan_latest.json
  python generate_carousel.py --brand arjun --slot 3   # one carousel
  python generate_carousel.py --url https://deekoyaai.in/posts/... --brand arjun
Output:
  output/<date>/<brand>/<HHMM>_<slug>/slide_01.png .. slide_10.png, grid.jpg, caption.json, carousel.html, media/
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_deekoya as fd  # reuse fetching helpers

ROOT = Path(__file__).resolve().parent
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
W, H = 1080, 1440
BT = chr(96) * 3

BRANDS = {
    "deekoya": {
        "name": "DEEKOYA AI Official",
        "template": "deekoya_black_lime.html",
        "logo": "assets/deekoya_ai_logo_shield_transparent.png",
        "brand_html": "<b>DEEKOYA</b> <span>AI</span>",
        "tagline": "ONESHOT AI SOLUTION FOR EVERYTHING",
        "footer": "<b>DEEKOYA AI</b> · AI News, Tools &amp; Research",
        "handle": "@deekoya_ai",
        "socials": [("Instagram", "@deekoya_ai", "#E1306C", "◎"), ("Threads", "@deekoya_ai", "#111111", "@"),
                    ("YouTube", "@deekoyaai.official", "#FF0000", "▶"), ("Facebook", "Deekoya AI Academy", "#1877F2", "f"),
                    ("X (Twitter)", "@deekoyaai", "#000000", "𝕏")],
        "cta_title": 'AISE HI <span class="hl2">AI UPDATES</span> KE LIYE<br><span class="hl1">FOLLOW KARO!</span>',
        "hashtags": ["#DeekoyaAI", "#AINews", "#AITools", "#ArtificialIntelligence", "#AIUpdates", "#TechNews", "#AIIndia"],
        "verdict_label": "DEEKOYA AI KI RAI",
    },
    "arjun": {
        "name": "AI by Arjun Dayaveer",
        "template": "arjun_blue_gold.html",
        "logo": "assets/arjun_logo_circle.png",
        "brand_html": "<b>AI by</b> <span>Arjun Dayaveer</span>",
        "tagline": "EXPLORE · LEARN · GROW WITH AI",
        "footer": "<b>AI by Arjun Dayaveer</b> · AI News &amp; Tools",
        "handle": "@ai_by_arjun_dayaveer",
        "socials": [("YouTube", "@AI_by_Arjun_Dayaveer", "#FF0000", "▶"), ("Instagram", "@ai_by_arjun_dayaveer", "#E1306C", "◎"),
                    ("Facebook", "AI by Arjun Dayaveer", "#1877F2", "f"), ("X (Twitter)", "@AI_Arjun_D", "#000000", "𝕏"),
                    ("Medium", "@ai_by_arjun_dayaveer", "#FFFFFF", "M")],
        "cta_title": 'AISE HI <span class="hl2">AI UPDATES</span> KE LIYE<br><span class="hl1">FOLLOW KARO!</span>',
        "hashtags": ["#AIbyArjunDayaveer", "#AINews", "#AITools", "#ArtificialIntelligence", "#GenerativeAI", "#TechNews", "#AIIndia"],
        "verdict_label": "AI BY ARJUN DAYAVEER KI RAI",
    },
}

SECTION_PILL = {"posts": "AI NEWS", "news": "AI NEWS", "blog": "AI BLOG", "research": "AI RESEARCH PAPER",
                "tools": "AI TOOL", "updates": "AI UPDATE"}


def log(*a):
    print("[generate]", *a, flush=True)


def slugify(s: str, n: int = 48) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s[:n].strip("-") or "topic"


def clean_title(t: str, category: str | None = None) -> str:
    t = html.unescape(t or "").strip()
    t = re.sub(r"\s*:\s*[\w &/+-]+?\s+AI tool & alternatives\s*$", "", t, flags=re.I)
    t = re.sub(r"\s*[:\-|]\s*(review[:,]?\s*)?(pricing,?\s*features\s*&?\s*alternatives|pricing.*|features.*|alternatives)\s*$", "", t, flags=re.I)
    t = re.sub(r"\s+AI tool & alternatives$", "", t, flags=re.I)
    t = re.sub(r"\s*\|\s*Deekoya AI.*$", "", t, flags=re.I)
    return t.strip()


# ======================================================================
# 1. Source bundle (text + authentic images)
# ======================================================================
BAD_IMAGE_URL = re.compile(
    r"static\.licdn\.com|/sc/h/|og-logo|logo|favicon|default[-_]?(image|share|og)|placeholder|"
    r"apple-touch-icon|sprite|avatar|profile[-_]photo", re.I)


def is_bad_image_url(url: str) -> bool:
    return bool(BAD_IMAGE_URL.search(url or ""))


def download_image(url: str, dest: Path) -> Path | None:
    try:
        r = requests.get(url, headers={"User-Agent": fd.UA}, timeout=30)
        if r.status_code != 200 or len(r.content) < 4000:
            return None
        im = Image.open(io.BytesIO(r.content))
        im.load()
        if im.width < 600 or im.height < 300:
            return None
        if im.mode in ("P", "RGBA", "LA"):
            bg = Image.new("RGB", im.size, (255, 255, 255))
            im = im.convert("RGBA")
            bg.paste(im, mask=im.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
        small = im.resize((32, 32))
        colors = small.getcolors(1024) or []
        if len(colors) < 12:
            return None
        if is_bad_image_url(url):
            log("skip logo/login-wall image", url[:100])
            return None
        if im.width > 2000:
            im = im.resize((2000, int(im.height * 2000 / im.width)), Image.LANCZOS)
        out = dest.with_suffix(".jpg")
        im.save(out, quality=90)
        return out
    except Exception:
        return None


def dhash(p: Path) -> int:
    im = Image.open(p).convert("L").resize((9, 8), Image.LANCZOS)
    px = list(im.getdata())
    bits = 0
    for r in range(8):
        for c in range(8):
            bits = (bits << 1) | (1 if px[r * 9 + c] > px[r * 9 + c + 1] else 0)
    return bits


def pdf_pages(pdf_url: str, media: Path, max_pages: int = 4) -> list[dict]:
    out = []
    try:
        r = requests.get(pdf_url, headers={"User-Agent": fd.UA}, timeout=60)
        if r.status_code != 200 or not r.content.startswith(b"%PDF"):
            return out
        pdf = media / "paper.pdf"
        pdf.write_bytes(r.content)
        subprocess.run(["pdftoppm", "-r", "80", "-png", "-f", "1", "-l", str(max_pages), str(pdf), str(media / "paper")],
                       check=False, timeout=120)
        for p in sorted(media.glob("paper-*.png")):
            out.append({"path": p.name, "caption": "Research paper · arXiv", "kind": "paper", "source": pdf_url})
        txt = subprocess.run(["pdftotext", "-l", "3", str(pdf), "-"], capture_output=True, text=True, timeout=60).stdout
        (media / "paper.txt").write_text(txt, encoding="utf-8")
    except Exception as e:
        log("pdf failed", e)
    return out


def launch_browser(p):
    exe = "/usr/bin/google-chrome" if Path("/usr/bin/google-chrome").exists() else None
    return p.chromium.launch(executable_path=exe, args=["--no-sandbox"]) if exe else p.chromium.launch()


def screenshot_is_login_wall(orig: str, final: str, title: str, body: str) -> bool:
    fp, op = urlparse(final), urlparse(orig)
    if re.search(r"/(signup|sign-up|login|signin|sign-in|authwall|cold-join|checkpoint|uas/login)", fp.path + "?" + fp.query, re.I) \
            and fp.path != op.path:
        return True
    if re.search(r"\b(sign ?up|sign ?in|log ?in|join now|login)\b", title or "", re.I):
        return True
    hits = len(re.findall(r"sign in|log in|password|join now|sign up|forgot password|continue with google", body or "", re.I))
    if hits >= 3 and len(body or "") < 3000:
        return True
    if re.search(r"performing security verification|verify you are human|checking your browser|attention required|access denied|"
                 r"are not a bot|enable javascript and cookies|captcha", (title or "") + " " + (body or ""), re.I):
        return True
    return False


def screenshot(url: str, dest: Path) -> Path | None:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = launch_browser(p)
            pg = b.new_page(viewport={"width": 1280, "height": 860}, user_agent="Mozilla/5.0")
            resp = pg.goto(url, timeout=45000, wait_until="domcontentloaded")
            pg.wait_for_timeout(3500)
            final = pg.url or url
            title = pg.title() or ""
            body = ""
            try:
                body = pg.inner_text("body")[:3000]
            except Exception:
                pass
            if screenshot_is_login_wall(url, final, title, body):
                log("skip login-wall screenshot", url[:100], "->", final[:100])
                b.close()
                return None
            for sel in ["button:has-text('Accept')", "button:has-text('Agree')", "button:has-text('I agree')"]:
                try:
                    pg.locator(sel).first.click(timeout=1200)
                    break
                except Exception:
                    pass
            pg.screenshot(path=str(dest))
            b.close()
        return dest
    except Exception as e:
        log("screenshot failed", url, str(e)[:120])
        return None


def page_images(url: str) -> tuple[list[str], str]:
    info = fd.fetch_publisher(url)
    imgs = []
    if info.get("image"):
        imgs.append(info["image"])
    imgs += info.get("figures", [])
    return list(dict.fromkeys(imgs)), info.get("text", "")


def fix_mojibake(t: str) -> str:
    if t and re.search("[ÂÃâ][-¿‚-…]", t):
        for enc in ("cp1252", "latin-1"):
            try:
                fixed = t.encode(enc).decode("utf-8")
                t = fixed
                break
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
    return t


def clean_text(t: str) -> str:
    return fd.strip_boilerplate(fix_mojibake(t or ""))


def page_full_text(url: str) -> str:
    """Whole visible article text (some publishers put body copy in <div>s, not <p>s)."""
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        if r.status_code != 200:
            return ""
        soup = BeautifulSoup(r.text, "html.parser")
        for x in soup(["script", "style", "nav", "header", "footer", "aside", "form", "noscript"]):
            x.decompose()
        root = soup.find("article") or soup.body
        lines = [ln.strip() for ln in root.get_text("\n", strip=True).split("\n")]
        out, seen = [], set()
        for ln in lines:
            if len(ln) < 60 or ln in seen:
                continue
            seen.add(ln)
            out.append(ln)
        return clean_text(" ".join(out))[:9000]
    except Exception:
        return ""


def deekoya_tool_text(url: str) -> str:
    """Tool listing pages: overview + FAQ + pricing from the page body (never the alternatives cards)."""
    try:
        c = {"url": url, "title": "", "section": "tools"}
        fd.enrich(c)
        parts = [c.get("text", "")]
        for f in c.get("faq", []):
            if "alternative" in (f.get("q", "") + f.get("a", "")).lower():
                continue
            parts.append(f.get("q", "") + " " + f.get("a", ""))
        return clean_text("\n".join(x for x in parts if x))[:5000]
    except Exception as ex:
        log("tool text failed", ex)
        return ""


def build_bundle(topic: dict, out_dir: Path) -> dict:
    media = out_dir / "media"
    media.mkdir(parents=True, exist_ok=True)
    title = clean_title(topic["title"])
    base_text = clean_text(topic.get("text", ""))
    text_parts = [base_text]
    candidates: list[tuple[str, str]] = []

    dk_candidates: list[tuple[str, str]] = []
    dk_html = fd.get(topic["url"]) or ""
    if dk_html:
        soup = BeautifulSoup(dk_html, "html.parser")
        og = fd.meta(soup, "og:image")
        if og and "og-logo" not in og:
            dk_candidates.append((urljoin(topic["url"], og), "deekoyaai.in"))
        root = soup.find("article") or soup.find("main")
        if root:
            for im in root.find_all("img"):
                src = im.get("src") or ""
                if src and "/api/icon" not in src and "shield" not in src and not src.startswith("data:"):
                    dk_candidates.append((urljoin(topic["url"], src), "deekoyaai.in"))

    sources = list(topic.get("sources", []))
    for src in sources[:3]:
        if "arxiv.org" in src:
            continue
        imgs, ptxt = page_images(src)
        dom = urlparse(src).netloc.replace("www.", "")
        for u in imgs[:6]:
            candidates.append((u, dom))
        ptxt = clean_text(ptxt)
        if ptxt and ptxt[:200] not in " ".join(text_parts):
            text_parts.append("SOURCE (" + dom + "): " + ptxt)
        elif not ptxt or len(ptxt) < 1200:
            full = page_full_text(src)
            if len(full) > len(ptxt) + 300 and full[:200] not in " ".join(text_parts):
                text_parts.append("SOURCE (" + dom + "): " + full)

    candidates += dk_candidates
    images: list[dict] = []
    hashes: list[int] = []
    for i, (u, cap) in enumerate(candidates):
        if len(images) >= 9:
            break
        p = download_image(u, media / ("img_%02d" % i))
        if not p:
            continue
        h = dhash(p)
        if any(bin(h ^ x).count("1") <= 6 for x in hashes):
            continue
        hashes.append(h)
        images.append({"path": p.name, "caption": cap, "kind": "photo", "source": u})

    if topic.get("section") == "research" and topic.get("arxiv_pdf"):
        pages = pdf_pages(topic["arxiv_pdf"], media)
        images = pages[:1] + images + pages[1:]
        pt = media / "paper.txt"
        if pt.exists():
            text_parts.append("PAPER: " + pt.read_text(encoding="utf-8")[:6000])

    if len(images) < 3:
        for src in (sources[:1] + [topic["url"]]):
            if "arxiv.org/pdf" in src:
                continue
            shot = screenshot(src, media / ("shot_%d.png" % len(images)))
            if shot:
                dom = urlparse(src).netloc.replace("www.", "")
                images.append({"path": shot.name, "caption": dom, "kind": "screenshot", "source": src})
            if len(images) >= 3:
                break

    if topic.get("section") == "tools":
        tt = deekoya_tool_text(topic["url"])
        if len(tt) > 200:
            text_parts.insert(0, tt)
        # the plan's own text for tool pages was the alternatives card ("Canva: Design platform ...") -> drop it
        if len(tt) > 200 and base_text in text_parts:
            text_parts.remove(base_text)

    joined = "\n".join(clean_text(t) for t in text_parts if t)
    bundle = {
        "title": title,
        "url": topic["url"],
        "section": topic.get("section", "posts"),
        "description": clean_text(topic.get("description", "")),
        "published": topic.get("published"),
        "tags": topic.get("tags", []),
        "sections": ([{"heading": "Overview", "text": tt}] if topic.get("section") == "tools" and len(locals().get("tt", "")) > 200
                     else [{"heading": x.get("heading", ""), "text": clean_text(x.get("text", ""))}
                           for x in topic.get("sections", []) if clean_text(x.get("text", "")).strip()]),
        "faq": [{"q": f.get("q", ""), "a": clean_text(f.get("a", ""))} for f in topic.get("faq", [])],
        "sources": sources,
        "text": joined[:16000],
        "images": images,
    }
    (out_dir / "bundle.json").write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    return bundle


# ======================================================================
# 2. Copy writing
# ======================================================================
def sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text or "")
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"“])", text)
    out = []
    for s in parts:
        s = s.strip(" -•")
        if 35 <= len(s) <= 320 and not re.search(r"reported on .* This page links|Original reporting belongs|Explore more|deekoyaai\.in/|cookie|subscribe|newsletter|sign up", s, re.I):
            out.append(s)
    return list(dict.fromkeys(out))


def short(s: str, n: int) -> str:
    s = (s or "").strip()
    if len(s) <= n:
        return s
    cut = s[:n].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "…"


def numbers_in(s: str) -> list[str]:
    return [n.replace(",", "") for n in re.findall(r"\d[\d,\.]*", s or "")]


def source_numbers(bundle: dict) -> set[str]:
    txt = bundle["text"] + " " + bundle["title"] + " " + bundle.get("description", "")
    return {n.rstrip(".") for n in numbers_in(txt)}


def verify_numbers(copy: dict, bundle: dict) -> list[str]:
    src = source_numbers(bundle)
    bad = []
    blob = json.dumps({k: v for k, v in copy.items() if k != "hashtags"}, ensure_ascii=False)
    blob = re.sub(r"https?://[^\s\"']+", " ", blob)  # URL ids/slugs are not factual numbers
    for n in numbers_in(blob):
        n = n.rstrip(".")
        if len(n) <= 1:
            continue
        if n not in src and n.rstrip("0").rstrip(".") not in src:
            bad.append(n)
    return sorted(set(bad))


def key_facts(bundle: dict) -> list[tuple[str, str]]:
    facts = []
    pat = re.compile(r"(\$\s?\d[\d,\.]*\s?(?:billion|million|bn|mn|B|M|K)?|\d[\d,\.]*\s?(?:%|percent|billion|million|trillion|x|B|M|K)\b|\b\d+(?:\.\d+)?\s?(?:billion|million|trillion)[- ]parameter)", re.I)
    for s in sentences(bundle["text"]):
        m = pat.search(s)
        if not m:
            continue
        val = m.group(1).strip()
        label = short(re.sub(re.escape(m.group(1)), "", s).strip(" ,.-"), 34)
        val = val.replace(" percent", "%")
        if any(val.lower() == f[0].lower() for f in facts):
            continue
        facts.append((val, label))
        if len(facts) >= 6:
            break
    return facts


STOP_END = {"a", "an", "the", "of", "to", "in", "on", "for", "with", "by", "and", "or", "from", "at", "as", "is", "that", "its"}


def split_point(s: str) -> dict:
    """Turn a source sentence into a short headline + the full sentence."""
    s = s.strip()
    m = re.match(r"^(.{8,48}?)(?::| - | – | — )\s+(.+)$", s)
    if m and len(m.group(1).split()) <= 7:
        return {"title": m.group(1).strip(), "desc": short(m.group(2), 190)}
    words = s.split()
    t = words[:5]
    while len(t) > 2 and t[-1].lower().strip(",.") in STOP_END:
        t = t[:-1]
    return {"title": " ".join(t).rstrip(",.:;"), "desc": short(s, 200)}


def extractive_copy(bundle: dict, brand: str) -> dict:
    title = bundle["title"]
    sents = sentences(bundle["text"])
    facts = key_facts(bundle)
    secs = [s for s in bundle.get("sections", []) if s.get("text")]

    def sec_text(*names) -> list[str]:
        out = []
        for s in secs:
            if any(n in s["heading"].lower() for n in names):
                out += sentences(s["text"])
        return out

    used: set[str] = set()

    def take(pool: list[str], n: int) -> list[str]:
        res = []
        for s in pool:
            if s in used:
                continue
            used.add(s)
            res.append(s)
            if len(res) >= n:
                break
        return res

    overview = take(sec_text("overview", "quick answer", "what happened", "abstract") or sents, 2) or sents[:2]
    overview = [re.sub(r"^(Quick answer|TL;DR|In brief)\s*:\s*", "", o, flags=re.I) for o in overview]
    takeaways = sec_text("key takeaways")
    what = take(sec_text("what happened", "what is new") or sents, 1)
    background = take(sec_text("background", "who is involved"), 3)
    details = take(sec_text("technical", "capabilities", "features", "improvements", "architecture") or sents, 4)
    benefits = take(sec_text("benefit", "pros"), 3)
    limits = take(sec_text("limitation", "limits", "cons"), 3)
    why = take(sec_text("why it matters", "impact on the global"), 3)
    india = take(sec_text("india", "users and businesses"), 3)
    nxt = take(sec_text("what happens next"), 2)
    rest = take(sents, 20)

    def pts(items: list[str], fallback: list[str], n: int = 3) -> list[dict]:
        items = [x for x in items if x] or fallback
        out = []
        for s in items[:n]:
            out.append(split_point(s))
        return out

    slides = []
    slides.append({"type": "cover", "kicker": "", "title": title,
                   "subtitle": short(overview[0] if overview else bundle.get("description", ""), 150),
                   "stats": [{"value": v, "label": l} for v, l in facts[:3]]})
    slides.append({"type": "image_points", "kicker": "KYA HUA?", "title": "Kya hai ye update?",
                   "lead": short(" ".join(overview), 260),
                   "points": pts([x for x in takeaways if x not in used] or what, rest, 3)})
    slides.append({"type": "points", "kicker": "BACKGROUND", "title": "Background aur context",
                   "lead": "", "points": pts(background, rest, 4)})
    slides.append({"type": "stats_image", "kicker": "KEY DETAILS · NUMBERS", "title": "Key details aur numbers",
                   "lead": "", "stats": [{"value": v, "label": l} for v, l in facts[:3]],
                   "points": pts(details, rest, 2)})
    slides.append({"type": "image_points", "kicker": "FEATURES · CAPABILITIES", "title": "Kya naya hai?",
                   "lead": "", "points": pts(details[2:] or details, rest, 3)})
    slides.append({"type": "points", "kicker": "FAAYDE · LIMITS", "title": "Benefits aur limitations",
                   "lead": "", "points": pts(benefits, rest, 2) + pts(limits, rest, 2)})
    slides.append({"type": "image_points", "kicker": "YE KYUN IMPORTANT HAI?", "title": "Why it matters",
                   "lead": "", "points": pts(why, rest, 3)})
    slides.append({"type": "points", "kicker": "INDIA · CREATORS · BUSINESS", "title": "Aapke liye iska matlab",
                   "lead": "", "points": pts(india, rest, 3)})
    slides.append({"type": "verdict", "kicker": "QUICK VERDICT", "title": "Quick verdict",
                   "pros": [short(x, 90) for x in (benefits or takeaways or sents)[:4]],
                   "limits": [short(x, 90) for x in (limits or nxt or sents[-3:])[:4]],
                   "verdict": short(" ".join(nxt or why or overview), 240)})
    slides.append({"type": "cta"})

    tags = [re.sub(r"[^A-Za-z0-9]", "", t) for t in bundle.get("tags", [])][:5]
    hashtags = ["#" + t for t in tags if t] + BRANDS[brand]["hashtags"]
    hashtags = list(dict.fromkeys(hashtags))[:14]
    cap_lines = ["🔥 " + title, "", short(" ".join(overview), 400), ""]
    for t in (takeaways or details or sents)[:5]:
        cap_lines.append("✅ " + short(t, 160))
    cap_lines += ["", "📌 Save karo aur apne dost ko share karo!",
                  "🔔 Daily AI news, tools & research ke liye follow karo " + BRANDS[brand]["handle"], "",
                  "🌐 AI tools, news & research: https://deekoyaai.in",
                  "🛒 AI products & deals: https://shop.deekoyaai.in", "",
                  "Source: " + bundle["url"], "", " ".join(hashtags)]
    return {
        "writer": "extractive",
        "category": SECTION_PILL.get(bundle["section"], "AI UPDATE"),
        "slides": slides,
        "seo_title": short(title, 95),
        "description": short(" ".join(overview), 300),
        "caption": "\n".join(cap_lines),
        "hashtags": hashtags,
    }


LLM_PROMPT = """You write Instagram/Facebook carousel copy for an Indian AI-news brand. Use ONLY facts present in SOURCE TEXT.
Never invent numbers, dates, prices, benchmarks, quotes or names. If a detail is not in the source, leave it out.
Never write website boilerplate (e.g. "This page links to the original article", "we do not republish", "reported on <date>", "Source:", "Overview:").
Every slide must carry real facts about the topic. Stats chips on the cover must have short labels (max 5 words) describing the number.
Language: simple Hinglish (Hindi written in Roman script mixed with English tech terms), headlines short and punchy (max ~7 words).
Return STRICT JSON only, no markdown, with this shape:
{
 "category": "AI MODEL LAUNCH | AI TOOL | AI RESEARCH PAPER | AI NEWS | AI UPDATE | HARDWARE | INDIA AI",
 "slides": [
  {"type":"cover","title":"hook title <= 60 chars","subtitle":"1 line <= 120 chars","stats":[{"value":"<=10 chars","label":"<=40 chars"}]},
  {"type":"image_points","kicker":"KYA LAUNCH HUA?","title":"...","lead":"<= 240 chars","points":[{"title":"<=42 chars","desc":"<=160 chars"}]},
  {"type":"points","kicker":"YE ITNA TREND KYUN?","title":"...","lead":"","points":[{"title":"...","desc":"..."}]},
  {"type":"stats_image","kicker":"...","title":"...","stats":[{"value":"...","label":"..."}],"points":[{"title":"...","desc":"..."}]},
  {"type":"image_points","kicker":"...","title":"...","lead":"","points":[{"title":"...","desc":"..."}]},
  {"type":"image_points","kicker":"...","title":"...","lead":"","points":[{"title":"...","desc":"..."}]},
  {"type":"points","kicker":"...","title":"...","lead":"","points":[{"title":"...","desc":"..."}]},
  {"type":"points","kicker":"PRICING · ACCESS · INDIA","title":"...","lead":"","points":[{"title":"...","desc":"..."}]},
  {"type":"verdict","kicker":"PROS · LIMITS · VERDICT","title":"Quick verdict","pros":["..."],"limits":["..."],"verdict":"<= 220 chars"}
 ],
 "seo_title":"<= 95 chars",
 "description":"<= 300 chars",
 "caption":"ready-to-post caption with line breaks, 4-6 bullet lines starting with ✅, CTA to save/share/follow, links https://deekoyaai.in and https://shop.deekoyaai.in, source URL",
 "hashtags":["#... 10-14 tags"]
}
The "slides" array must contain exactly 9 items (slide 10 is the brand CTA added automatically).
Slide flow: 1 hook cover, 2 what happened, 3 why it is trending/searched, 4 key details/benchmarks/numbers, 5-6 features/how it works,
7 why it matters / impact for creators, businesses, India, 8 pricing/availability/access (or next steps), 9 verdict.
"""


def call_gemini(prompt: str) -> str | None:
    key = os.environ.get("GOOGLE_AI_STUDIO_API_KEY") or os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    models = [os.environ.get("GEMINI_MODEL")] if os.environ.get("GEMINI_MODEL") else []
    models += ["gemini-flash-lite-latest", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-latest", "gemini-3.5-flash"]
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.3, "responseMimeType": "application/json"}}
    for model in dict.fromkeys(models):
        if model in GEMINI_EXHAUSTED:
            continue
        url = "https://generativelanguage.googleapis.com/v1beta/models/" + model + ":generateContent"
        for attempt in range(3):
            try:
                r = requests.post(url, json=body, headers={"x-goog-api-key": key, "Content-Type": "application/json"}, timeout=90)
                if r.status_code == 200:
                    log("gemini model used:", model)
                    GEMINI_LAST[0] = model
                    time.sleep(4)  # gentle pacing for the free tier
                    return r.json()["candidates"][0]["content"]["parts"][0]["text"]
                log("gemini", model, "HTTP", r.status_code, r.text[:160].replace("\n", " "))
                if r.status_code in (401, 403):
                    return None
                if r.status_code in (400, 404):
                    break
                if r.status_code == 429:
                    if "quota" in r.text.lower() and attempt >= 1:
                        GEMINI_EXHAUSTED.add(model)
                        break
                    time.sleep(12 * (attempt + 1))  # gentle backoff
                    continue
            except Exception as e:
                log("gemini error", e)
            time.sleep(4 * (attempt + 1))
    return None


GEMINI_EXHAUSTED: set = set()
GEMINI_LAST: list = [None]


def call_openai_compatible(prompt: str) -> str | None:
    base, key, model = os.environ.get("LLM_API_BASE"), os.environ.get("LLM_API_KEY"), os.environ.get("LLM_MODEL")
    if not (base and key and model):
        return None
    try:
        r = requests.post(base.rstrip("/") + "/chat/completions", timeout=120,
                          headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                          json={"model": model, "temperature": 0.3, "response_format": {"type": "json_object"},
                                "messages": [{"role": "user", "content": prompt}]})
        if r.status_code == 200:
            return r.json()["choices"][0]["message"]["content"]
        log("LLM HTTP", r.status_code, r.text[:200])
    except Exception as e:
        log("LLM error", e)
    return None


def parse_json(s: str | None) -> dict | None:
    if not s:
        return None
    s = s.strip()
    s = s.replace(BT + "json", "").replace(BT, "").strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", s, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                return None
    return None


def scrub_copy(obj):
    if isinstance(obj, str):
        return clean_text(obj) if fd.BOILERPLATE_RE.search(obj) or "reported on" in obj or "â€" in obj else fix_mojibake(obj)
    if isinstance(obj, list):
        out = []
        for x in obj:
            y = scrub_copy(x)
            if isinstance(x, str) and not str(y).strip():
                continue
            out.append(y)
        return out
    if isinstance(obj, dict):
        return {k: scrub_copy(v) for k, v in obj.items()}
    return obj


def drop_truncated_tail(text: str) -> str:
    """Remove a dangling cut-off fragment such as 'For characters a.' at the end of a source excerpt."""
    return re.sub(r"(?<=[.!?])\s+[A-Z][^.!?]{0,40}?\s\w{1,2}\.\s*$", "", text or "")


def write_copy(bundle: dict, brand: str, writer: str = "auto") -> dict:
    bundle = dict(bundle)
    bundle["text"] = drop_truncated_tail(clean_text(bundle.get("text", "")))
    fallback = scrub_copy(extractive_copy(bundle, brand))
    if writer == "extractive":
        fallback["writer"] = "extractive"
        return fallback
    prompt = (LLM_PROMPT + "\nBRAND: " + BRANDS[brand]["name"] + " (follow handle " + BRANDS[brand]["handle"] + ")\n"
              "TOPIC TITLE: " + bundle["title"] + "\nDEEKOYA URL: " + bundle["url"] + "\nSECTION: " + bundle["section"] +
              "\n\nSOURCE TEXT:\n" + bundle["text"][:14000])
    for name, fn in (("gemini", call_gemini), ("openai_compatible", call_openai_compatible)):
        if writer not in ("auto", name):
            continue
        data = parse_json(fn(prompt))
        if not data or not isinstance(data.get("slides"), list) or len(data["slides"]) < 9:
            continue
        data["slides"] = data["slides"][:9] + [{"type": "cta"}]
        data["slides"][0]["type"] = "cover"
        data["slides"][8]["type"] = "verdict"
        data["writer"] = name
        if name == "gemini" and GEMINI_LAST[0]:
            data["model"] = GEMINI_LAST[0]
        data = scrub_copy(data)
        bad = verify_numbers(data, bundle)
        if bad and name == "gemini":
            log(name + " copy has numbers not found in sources " + str(bad[:8]) + " -> retrying once")
            retry = parse_json(fn(prompt + "\n\nIMPORTANT: your previous answer used numbers that are NOT in the source text: " +
                                  ", ".join(bad[:10]) + ". Rewrite without any number that is not literally present in SOURCE TEXT."))
            if retry and isinstance(retry.get("slides"), list) and len(retry["slides"]) >= 9:
                retry["slides"] = retry["slides"][:9] + [{"type": "cta"}]
                retry["slides"][0]["type"] = "cover"
                retry["slides"][8]["type"] = "verdict"
                retry["writer"] = name
                if GEMINI_LAST[0]:
                    retry["model"] = GEMINI_LAST[0]
                retry = scrub_copy(retry)
                if not verify_numbers(retry, bundle):
                    data, bad = retry, []
                else:
                    bad = verify_numbers(retry, bundle)
        if bad:
            log(name + " copy has numbers not found in sources " + str(bad[:8]) + " -> using extractive copy")
            fallback["llm_rejected_numbers"] = bad
            return fallback
        for k in ("seo_title", "description", "caption", "hashtags", "category"):
            data.setdefault(k, fallback.get(k))
        return data
    return fallback


# ======================================================================
# 3. HTML rendering
# ======================================================================
def e(s) -> str:
    return html.escape(str(s or ""), quote=True)


def highlight(title: str) -> str:
    words = e(title).split()
    if not words:
        return ""
    out = []
    n = len(words)
    for i, w in enumerate(words):
        if re.search(r"\d", w) or (n > 3 and i >= n - 2 and i >= n // 2):
            cls = "hl1" if (i % 2 == 0 or n <= 4) else "hl2"
            out.append('<span class="' + cls + '">' + w + "</span>")
        else:
            out.append(w)
    return " ".join(out)


def header(brand: dict, i: int, total: int, logo_rel: str) -> str:
    return ('<header><div class="brand"><img src="' + logo_rel + '"><div><div class="nm">' + brand["brand_html"] + '</div>'
            '<div class="tg">' + brand["tagline"] + '</div></div></div><div class="cnt"><b>%02d</b> / %d</div></header>') % (i, total)


def footer(brand: dict, last: bool = False) -> str:
    return '<footer><div class="l">' + brand["footer"] + '</div><div class="sw">' + ("FOLLOW +" if last else "SWIPE →") + '</div></footer>'


def points_html(points: list, start: int = 1) -> str:
    pts = []
    for p in points or []:
        if isinstance(p, str):
            p = split_point(p)
        pts.append(p)
    if not pts:
        return ""
    out = ['<div class="pts">']
    for k, p in enumerate(pts[:4]):
        g = " g" if k % 2 else ""
        out.append('<div class="pt' + g + '"><div class="ic">' + str(start + k) + '</div><div><div class="t">' + e(p.get("title")) +
                   '</div><div class="d">' + e(p.get("desc")) + '</div></div></div>')
    out.append("</div>")
    return "".join(out)


def norm_stats(stats) -> list[dict]:
    out = []
    for s in stats or []:
        if isinstance(s, dict) and s.get("value"):
            out.append(s)
    return out[:3]


def stats_html(stats, cls: str = "stats") -> str:
    stats = norm_stats(stats)
    if not stats:
        return ""
    cells = []
    for k, s in enumerate(stats):
        col = "hl1" if k % 2 == 0 else "hl2"
        if cls == "chips":
            cells.append('<div class="chip"><b class="' + col + '">' + e(s["value"]) + '</b><span>' + e(s.get("label")) + '</span></div>')
        else:
            cells.append('<div class="stat"><div class="v ' + col + '">' + e(s["value"]) + '</div><div class="k">' + e(s.get("label")) + '</div></div>')
    return '<div class="' + cls + '">' + "".join(cells) + "</div>"


def img_tag(img: dict | None) -> str:
    return '<img src="media/' + img["path"] + '">' if img else ""


def render_slide(sl: dict, i: int, total: int, brand: dict, bundle: dict, logo_rel: str, img: dict | None,
                 extra_imgs: list[dict]) -> str:
    t = sl.get("type", "points")
    head = header(brand, i, total, logo_rel)
    if t == "cover":
        date = ""
        if bundle.get("published"):
            try:
                date = " · " + dt.datetime.fromisoformat(bundle["published"].replace("Z", "+00:00")).astimezone(IST).strftime("%d %b %Y").upper()
            except ValueError:
                pass
        pill = e(sl.get("category") or SECTION_PILL.get(bundle["section"], "AI UPDATE")) + date
        if img:
            hero = ('<div class="hero frame goldf cover' + (' paper' if img.get('kind') == 'paper' else '') + '">' + img_tag(img) + '<div class="cap">Source: ' + e(img["caption"]) + '</div>'
                    '<div class="trend">🔥 TRENDING</div></div>')
        else:
            hero = '<div class="hero frame goldf noimg"><img class="biglogo" src="' + logo_rel + '"></div>'
        title = sl.get("title") or bundle["title"]
        size = 112 if len(title) <= 40 else 96 if len(title) <= 70 else 80
        return ('<div class="page s1" id="s%d"><div class="bg"></div><div class="slide">' % i + head + '<div class="content">'
                '<div style="margin-top:26px"><span class="pill"><i></i>' + pill + '</span></div>' + hero +
                '<h1 style="font-size:%dpx">' % size + highlight(title) + '</h1>'
                '<div class="sub">' + e(sl.get("subtitle")) + '</div>' + stats_html(sl.get("stats"), "chips") +
                '</div></div>' + footer(brand) + '</div>')
    if t == "cta":
        soc = []
        nsoc = brand["socials"]
        for k, (n, h, col, ic) in enumerate(nsoc):
            full = " full" if k == len(nsoc) - 1 and len(nsoc) % 2 else ""
            iccol = ' style="background:#fff;color:#000"' if n == "Medium" else ' style="background:' + col + '"'
            soc.append('<div class="so' + full + '"><div class="ic"' + iccol + '>' + ic + '</div><div><div class="n">' + e(n) +
                       '</div><div class="h">' + e(h) + '</div></div></div>')
        return ('<div class="page" id="s%d"><div class="bg"></div><div class="slide">' % i + head + '<div class="content cta">'
                '<img class="biglogo" src="' + logo_rel + '"><h2>' + brand["cta_title"] + '</h2>'
                '<div class="socials"><div class="hd">' + e(brand["handle"]) + '</div><div class="grid">' + "".join(soc) + '</div></div>'
                '<div class="links"><div class="lk l1"><small>AI TOOLS · NEWS · RESEARCH</small><b>deekoyaai.in</b></div>'
                '<div class="lk l2"><small>AI PRODUCTS &amp; DEALS</small><b>shop.deekoyaai.in</b></div></div>'
                '<div class="cues"><div>📌 SAVE karo</div><div>📤 SHARE karo</div><div>💬 Comment karo</div></div>'
                '</div></div>' + footer(brand, True) + '</div>')

    body = ['<div class="kicker">' + e(sl.get("kicker")) + '</div>', '<h2>' + highlight(sl.get("title") or "") + '</h2>']
    if sl.get("lead"):
        body.append('<div class="lead">' + e(sl["lead"]) + '</div>')
    if t == "verdict":
        pros = "".join("<li>" + e(x) + "</li>" for x in (sl.get("pros") or [])[:4])
        lims = "".join("<li>" + e(x) + "</li>" for x in (sl.get("limits") or [])[:4])
        body.append('<div class="two"><div class="card" style="border-color:var(--a-line)"><div class="h hl1">■ PROS</div>'
                    '<ul class="p" style="padding-left:26px">' + pros + '</ul></div>'
                    '<div class="card" style="border-color:var(--b-line)"><div class="h hl2">▲ LIMITS</div>'
                    '<ul class="p" style="padding-left:26px">' + lims + '</ul></div></div>')
        tiles = [x for x in ([img] + extra_imgs) if x][:2]
        if tiles:
            tl = "".join('<div class="tile"><img src="media/' + x["path"] + '"><div class="lb"><small>' + e(x["caption"]).upper() +
                         '</small></div></div>' for x in tiles)
            cols = "" if len(tiles) == 2 else ' style="grid-template-columns:1fr"'
            body.append('<div class="tiles"' + cols + '>' + tl + '</div>')
        if sl.get("verdict"):
            body.append('<div class="note"><span class="lab">' + brand["verdict_label"] + '</span>' + e(sl["verdict"]) + '</div>')
    else:
        if t == "stats_image":
            body.append(stats_html(sl.get("stats")))
        if img and t in ("image_points", "stats_image", "image", "points"):
            hgt = 380 if t in ("stats_image", "points") else 440
            body.append('<div class="frame fleximg" style="margin-top:34px;height:%dpx">' % hgt + img_tag(img) +
                        '<div class="cap bl">Source: ' + e(img["caption"]) + '</div></div>')
        body.append(points_html(sl.get("points") or []))
        dom = (" + " + e(urlparse(bundle["sources"][0]).netloc.replace("www.", ""))) if bundle.get("sources") else ""
        body.append('<div class="src">Source: deekoyaai.in' + dom + '</div>')
    return ('<div class="page" id="s%d"><div class="bg"></div><div class="slide">' % i + head + '<div class="content">' + "".join(body) +
            '</div></div>' + footer(brand) + '</div>')


def build_html(copy: dict, bundle: dict, brand_key: str, out_dir: Path) -> Path:
    brand = BRANDS[brand_key]
    base = (ROOT / "templates" / "base_carousel.html").read_text(encoding="utf-8")
    theme = (ROOT / "templates" / brand["template"]).read_text(encoding="utf-8")
    theme_vars = re.search(r":root\{(.*?)\}", theme, re.S).group(1)
    theme_extra = "\n".join(re.findall(r"<style>(.*?)</style>", theme, re.S)[1:])
    if theme_extra.strip():
        base = base.replace("</style></head>", theme_extra + "\n</style></head>", 1)
    Image.open(ROOT / brand["logo"]).save(out_dir / "media" / "brand_logo.png")
    slides = copy["slides"][:9] + [{"type": "cta"}]
    total = len(slides)
    images = list(bundle.get("images", []))
    pool = images[:]
    html_slides = []
    for idx, sl in enumerate(slides, 1):
        img = None
        extra: list[dict] = []
        t = sl.get("type")
        if idx == 1:
            sl = dict(sl)
            sl["category"] = copy.get("category")
        if t in ("cover", "image_points", "stats_image", "image", "points") and pool:
            img = pool.pop(0)
        elif t == "points" and images:
            img = images[(idx - 1) % len(images)]
        if t == "verdict":
            extra = pool[:2]
            pool = pool[2:]
            if not extra and len(images) >= 2:
                extra = images[-2:]
        html_slides.append(render_slide(sl, idx, total, brand, bundle, "media/brand_logo.png", img, extra))
    doc = (base.replace("{{THEME_VARS}}", theme_vars)
               .replace("{{FONTS}}", (ROOT / "assets" / "fonts").as_uri())
               .replace("{{BRAND_NAME}}", brand["name"])
               .replace("{{SLIDES}}", "\n".join(html_slides)))
    p = out_dir / "carousel.html"
    p.write_text(doc, encoding="utf-8")
    return p


def render_pngs(html_path: Path, out_dir: Path, total: int = 10) -> dict:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = launch_browser(p)
        pg = b.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
        pg.goto(html_path.as_uri())
        pg.wait_for_function("window.__fitDone === true", timeout=30000)
        pg.wait_for_timeout(500)
        qa = pg.evaluate("window.__qa")
        for i in range(1, total + 1):
            el = pg.locator("#s%d" % i)
            el.scroll_into_view_if_needed()
            el.screenshot(path=str(out_dir / ("slide_%02d.png" % i)))
        b.close()
    for i in range(1, total + 1):
        im = Image.open(out_dir / ("slide_%02d.png" % i))
        assert im.size == (W, H), (i, im.size)
    return qa


def make_grid(out_dir: Path, name: str = "grid.jpg", total: int = 10):
    w, h, pad, lab = 324, 432, 18, 28
    sheet = Image.new("RGB", (5 * w + 6 * pad, 2 * (h + lab) + 3 * pad), (5, 10, 24))
    d = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype(str(ROOT / "assets/fonts/Montserrat-VariableFont_wght.ttf"), 18)
    except Exception:
        font = None
    for i in range(total):
        im = Image.open(out_dir / ("slide_%02d.png" % (i + 1))).convert("RGB").resize((w, h), Image.LANCZOS)
        x = pad + (i % 5) * (w + pad)
        y = pad + (i // 5) * (h + lab + pad)
        sheet.paste(im, (x, y))
        d.text((x + 6, y + h + 5), "Slide %02d / %d" % (i + 1, total), fill=(246, 196, 83), font=font)
    sheet.save(out_dir / name, quality=90)


# ======================================================================
# 4. Orchestration
# ======================================================================
def generate_one(topic: dict, brand_key: str, date: str, writer: str = "auto") -> dict:
    slot = (topic.get("slot_ist") or "0000").replace(":", "")
    out_dir = ROOT / "output" / date / brand_key / (slot + "_" + slugify(clean_title(topic["title"])))
    out_dir.mkdir(parents=True, exist_ok=True)
    log(brand_key + " " + str(topic.get("slot_ist")) + " :: " + clean_title(topic["title"])[:80])
    bundle = build_bundle(topic, out_dir)
    copy = write_copy(bundle, brand_key, writer)
    (out_dir / "copy.json").write_text(json.dumps(copy, ensure_ascii=False, indent=2), encoding="utf-8")
    html_path = build_html(copy, bundle, brand_key, out_dir)
    qa = render_pngs(html_path, out_dir)
    make_grid(out_dir)
    caption = {
        "brand": BRANDS[brand_key]["name"],
        "topic": bundle["title"],
        "source_url": bundle["url"],
        "official_sources": bundle.get("sources", []),
        "format": "10-slide carousel, 1080x1440 (3:4)",
        "title": copy.get("seo_title"),
        "description": copy.get("description"),
        "caption": copy.get("caption"),
        "hashtags": copy.get("hashtags"),
        "writer": copy.get("writer"),
        "images_used": [i["source"] for i in bundle["images"]],
        "qa_issues": {k: v for k, v in (qa or {}).items() if v},
    }
    # Standing CTA rule: long caption (Instagram/Facebook/YouTube/Quora/Telegram/manual) gets both
    # website links + the brand's other social links; short caption (X/Threads) gets both website links.
    import cta_links
    base_caption = caption["caption"] or caption["title"] or ""
    tags = caption.get("hashtags") or []
    if tags and not any(t in base_caption for t in tags[:1]):
        base_caption = base_caption.rstrip() + "\n\n" + " ".join(tags)
    caption["caption_long"] = cta_links.apply_cta(base_caption, brand_key, None, "long")
    caption["caption_short"] = cta_links.fit_short(caption["title"] or bundle["title"], tags, brand_key)
    (out_dir / "caption.json").write_text(json.dumps(caption, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "caption.txt").write_text(caption["caption_long"], encoding="utf-8")
    (out_dir / "caption_short.txt").write_text(caption["caption_short"], encoding="utf-8")
    log("   -> " + str(out_dir.relative_to(ROOT)) + " | writer=" + str(copy.get("writer")) + " | images=" + str(len(bundle["images"])) +
        " | qa=" + (json.dumps(caption["qa_issues"]) if caption["qa_issues"] else "ok"))
    return {"dir": str(out_dir.relative_to(ROOT)), "brand": brand_key, "slot_ist": topic.get("slot_ist"),
            "url": topic["url"], "title": bundle["title"], "images": len(bundle["images"]), "writer": copy.get("writer")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", default=str(ROOT / "state" / "daily_plan_latest.json"))
    ap.add_argument("--brand", choices=["deekoya", "arjun"])
    ap.add_argument("--slot", type=int, help="1-10 slot index")
    ap.add_argument("--url", help="build a carousel for one deekoyaai.in URL (needs --brand)")
    ap.add_argument("--writer", default="auto", choices=["auto", "gemini", "openai_compatible", "extractive"])
    args = ap.parse_args()

    results = []
    if args.url:
        if not args.brand:
            ap.error("--url needs --brand")
        c = {"url": fd.norm_url(args.url), "title": "", "section": urlparse(args.url).path.strip("/").split("/")[0],
             "published": None, "slot_ist": dt.datetime.now(IST).strftime("%H:%M")}
        fd.enrich(c)
        if c["section"] in ("news", "blog", "tools", "research"):
            c["publisher_pages"] = [fd.fetch_publisher(s) for s in c.get("sources", [])[:2] if "arxiv.org/pdf" not in s]
            extra = " ".join(p["text"] for p in c["publisher_pages"])
            if extra:
                c["text"] = c.get("text", "") + "\nSOURCE ARTICLE: " + extra
        results.append(generate_one(c, args.brand, dt.datetime.now(IST).strftime("%Y-%m-%d"), args.writer))
    else:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        date = plan["date"]
        for b, items in plan["brands"].items():
            if args.brand and b != args.brand:
                continue
            for it in items:
                if args.slot and it.get("slot_index") != args.slot:
                    continue
                try:
                    r = generate_one(it, b, date, args.writer)
                    it["output_dir"] = r["dir"]
                    it["status"] = "generated"
                    results.append(r)
                except Exception as ex:
                    log("FAILED", it["url"], repr(ex)[:300])
                    it["status"] = "failed"
        Path(args.plan).write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        dated = ROOT / "state" / ("daily_plan_" + plan["date"] + ".json")
        dated.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
