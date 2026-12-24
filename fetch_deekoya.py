#!/usr/bin/env python3
"""
fetch_deekoya.py - pick today's carousel topics from https://deekoyaai.in

What it does (100% free, no Grok Bot credits, no paid APIs):
  1. Collects candidate topics from deekoyaai.in public feeds:
       RSS (posts / news / blog), /updates (today), /research, /trending + /new-tools.
  2. Scores every topic: recency + content depth (editorial /posts/ are richest)
     + trending signals (how many outlets / related stories cover the same story,
       presence on the homepage / updates / trending lists, big-launch keywords).
  3. Removes topics already used (state/posted_history.json) and near-duplicates
     (same story from several outlets).
  4. Enriches the best candidates: article text, sections, FAQ, outbound official
     sources (Google News links are resolved to the publisher URL).
  5. Splits into 20 DISTINCT topics: 10 for DEEKOYA AI Official + 10 DIFFERENT
     ones for AI by Arjun Dayaveer (alternating by rank so both brands get strong
     topics), and writes state/daily_plan_<YYYY-MM-DD>.json (+ daily_plan_latest.json).

Usage:
  python fetch_deekoya.py                 # build today's plan
  python fetch_deekoya.py --per-brand 10 --dry-run
"""
from __future__ import annotations

import argparse
import datetime as dt
import html as htmlmod
import json
import math
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE = "https://deekoyaai.in"
ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state"
UA = "Mozilla/5.0"  # deekoyaai.in rejects some full browser UA strings; this works.
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})

STOP = set("""a an the and or of to in on for with by from at as is are was were be been it its this that these those
new ai says said after over into about how why what who will can could may more most than up out vs via amid
report reports reportedly launch launches launched launching update updates news today""".split())

HOT_WORDS = {
    "launch": 3, "launches": 3, "release": 3, "released": 3, "releases": 3, "unveil": 3, "unveils": 3,
    "introduces": 2, "announces": 2, "openai": 3, "chatgpt": 3, "google": 2, "gemini": 3, "anthropic": 3,
    "claude": 3, "meta": 2, "microsoft": 2, "nvidia": 3, "apple": 2, "deepseek": 3, "grok": 3, "xai": 2,
    "india": 2, "indian": 2, "china": 2, "chinese": 2, "robot": 2, "robotics": 2, "chip": 2, "gpu": 2,
    "open-source": 2, "free": 2, "model": 1, "agent": 2, "agents": 2, "video": 2, "research": 1,
    "benchmark": 1, "sora": 2, "midjourney": 2, "copilot": 2, "perplexity": 2, "qwen": 2, "llama": 2,
}


def log(*a):
    print("[fetch]", *a, flush=True)


def get(url: str, timeout: int = 30, tries: int = 3) -> str | None:
    for i in range(tries):
        try:
            r = SESSION.get(url, timeout=timeout)
            if r.status_code == 200:
                return r.text
            if r.status_code in (403, 404, 410):
                return None
        except requests.RequestException:
            pass
        time.sleep(1.5 * (i + 1))
    return None


def parse_date(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    s = s.strip()
    for fmt in ("%a, %d %b %Y %H:%M:%S %Z", "%a, %d %b %Y %H:%M:%S %z"):
        try:
            d = dt.datetime.strptime(s, fmt)
            return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
        except ValueError:
            pass
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


# ---------------------------------------------------------------- boilerplate
# deekoyaai.in aggregator pages (/news/...) wrap a headline in boilerplate such as
# "X reported on 23 Dec 2026: ...", "This page links to the original article ...",
# "DEEKOYA links the headline and a short excerpt only; we do not republish the full article."
BOILERPLATE_RE = re.compile(
    r"this page links to the original|do not republish|we don.t republish|click to read (the )?full|"
    r"read the full (story|article)|original reporting belongs to|explore more\s*:|related (stories|global ai stories)|"
    r"the full article is at the source link|who reported|tracked by deekoya|full story on|"
    r"this page is generated from public listing data|want to master tools like|visitor posts are moderated|"
    r"no reviews yet|share your own experience|weekly ai digest|stay one shot ahead",
    re.I)
ATTRIB_RE = re.compile(
    r"^\s*(?:Overview:\s*)?(?:(?P<src1>[^·:\n]{2,60}?)\s*·\s*\d{1,2}\s+\w{3,9}\s+\d{4}\s+)?"
    r"(?P<src2>[^:\n“\"]{2,60}?)\s+reported on\s+\d{1,2}\s+\w{3,9}\s+\d{4}\s*:\s*[“\"](?P<quote>.+?)[”\"]\s*\.?\s*",
    re.S)


BOILER_PHRASES = [
    r"This page links to the original article[^.]*\.",
    r"(?:DEEKOYA|Deekoya(?: AI)?)\s+links the headline and a short excerpt only[^.]*\.?",
    r"[^.]*\bwe do not republish the full article\.?",
    r"Original reporting belongs to[^.\n]*\.?",
    r"Explore more\s*:[^\n]*",
    r"(?:Click to |Read the |Read )?(?:the )?full story on[^.\n]*\.?",
    r"Click to read the full (?:story|article)[^.]*\.?",
    r"Read the full (?:story|article)(?: on| at)?[^.\n]*\.?",
    r"The full article is at the source link[^.]*\.",
    r"Who reported[^?]*\?\s*[^.\n]*\.",
    r"This page is generated from public listing data[^.]*\.",
    r"Want to master tools like this\?[^.]*\.",
    r"Visitor posts are moderated[^.]*\.",
]


def strip_boilerplate(text: str) -> str:
    """Remove deekoyaai.in aggregator boilerplate and unwrap 'X reported on <date>: "..."' attributions."""
    if not text:
        return text or ""
    text = htmlmod.unescape(text)
    out_lines = []
    for line in text.split("\n"):
        prefix = ""
        m = re.match(r"^\s*(SOURCE ARTICLE:|SOURCE \([^)]*\):|PAPER:)\s*", line)
        if m:
            prefix = m.group(1) + " "
            line = line[m.end():]
        # truncated meta descriptions: 'X reported on 23 Dec 2026: “....' (no closing quote)
        line = re.sub(r"^\s*(?:Overview:\s*)?(?:[^·:\n]{2,60}?\s*·\s*\d{1,2}\s+\w{3,9}\s+\d{4}\s+)?[^:\n“\"]{2,60}?\s+reported on\s+\d{1,2}\s+\w{3,9}\s+\d{4}\s*:\s*[“\"]", "", line)
        for _ in range(3):
            a = ATTRIB_RE.match(line)
            if not a:
                break
            q = a.group("quote").strip()
            if q and q[-1] not in ".!?…":
                q += "."
            line = q + " " + line[a.end():]
        line = re.sub(r"^\s*Overview:\s*", "", line)
        line = re.sub(r"^\s*TL;DR\s*:?\s*", "", line)
        for pat in BOILER_PHRASES:
            line = re.sub(pat, " ", line, flags=re.I)
        # any leftover sentence that still mentions boilerplate markers is dropped
        parts = re.split(r"(?<=[.!?…”\"])\s+", line)
        keep = [x for x in parts if x.strip() and not BOILERPLATE_RE.search(x)]
        line = " ".join(keep).strip()
        line = re.sub(r"\s+([.,;:])", r"\1", line)
        line = re.sub(r"\s{2,}", " ", line).strip(" .")
        if line:
            if line[-1] not in ".!?…”\"')":
                line += "."
            out_lines.append(prefix + line)
    return "\n".join(out_lines)


def norm_url(u: str) -> str:
    u = u.split("#")[0].split("?")[0].rstrip("/")
    return u.replace("http://127.0.0.1:3012", BASE)


def tokens(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9][a-z0-9\.\-\+]*", title.lower())
    return {w.strip(".-") for w in words if w not in STOP and len(w) > 2}


def similar(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / min(len(a), len(b)) if min(len(a), len(b)) else 0.0


# ---------------------------------------------------------------- candidates
def collect_candidates() -> tuple[list[dict], dict]:
    cands: dict[str, dict] = {}
    signals = {"homepage": set(), "updates": [], "trending_tools": [], "new_tools": []}

    def add(url, title, section, published=None, source=None, rank=None):
        url = norm_url(urljoin(BASE, url))
        if not title or url in cands and cands[url].get("title"):
            if url in cands and rank is not None:
                cands[url].setdefault("list_rank", rank)
            return
        cands[url] = {"url": url, "title": htmlmod.unescape(title).strip(), "section": section,
                      "published": published.isoformat() if published else None, "source": source,
                      "list_rank": rank}

    # 1) RSS: latest posts / news / blog
    rss = get(BASE + "/rss.xml")
    if rss:
        for it in re.findall(r"<item>(.*?)</item>", rss, re.S):
            t = re.search(r"<title>(.*?)</title>", it, re.S)
            l = re.search(r"<link>(.*?)</link>", it)
            p = re.search(r"<pubDate>(.*?)</pubDate>", it)
            s = re.search(r"<source[^>]*>(.*?)</source>", it)
            if not (t and l):
                continue
            link = l.group(1).strip()
            sec = urlparse(link).path.strip("/").split("/")[0]
            add(link, re.sub(r"<!\[CDATA\[|\]\]>", "", t.group(1)), sec,
                parse_date(p.group(1)) if p else None, htmlmod.unescape(s.group(1)) if s else None)
    log("after RSS:", len(cands))

    # 2) Editorial posts sitemap (rich articles) - last 4 days
    pr = get(BASE + "/sitemaps/priority.xml")
    now = dt.datetime.now(dt.timezone.utc)
    if pr:
        for loc, lm in re.findall(r"<loc>([^<]+)</loc>\s*(?:<lastmod>([^<]+)</lastmod>)?", pr):
            if "/posts/" in loc or "/blog/" in loc:
                d = parse_date(lm)
                if d and (now - d).days <= 4:
                    sec = urlparse(loc).path.strip("/").split("/")[0]
                    if norm_url(loc) not in cands:
                        add(loc, "", sec, d)

    # 3) Homepage links (editorial prominence)
    home = get(BASE + "/")
    if home:
        for href in re.findall(r'href="(/(?:posts|news|blog|research|tools|updates)/[^"#?]+)"', home):
            signals["homepage"].add(norm_url(urljoin(BASE, href)))

    # 4) /updates (today's curated news + research)
    upd = get(BASE + "/updates")
    if upd:
        soup = BeautifulSoup(upd, "html.parser")
        main = soup.find("main") or soup
        seen = set()
        for i, a in enumerate(main.find_all("a", href=True)):
            h = a["href"]
            if re.match(r"^/(news|research|posts)/", h) and h not in seen:
                seen.add(h)
                title = a.get_text(" ", strip=True)
                if len(title) > 15:
                    sec = h.split("/")[1]
                    signals["updates"].append(norm_url(urljoin(BASE, h)))
                    add(h, title, sec, None, None, rank=len(seen))

    # 5) Research papers listing (latest)
    res = get(BASE + "/research")
    if res:
        soup = BeautifulSoup(res, "html.parser")
        main = soup.find("main") or soup
        k = 0
        for a in main.find_all("a", href=True):
            if re.match(r"^/research/[^/]+$", a["href"]):
                title = a.get_text(" ", strip=True)
                if len(title) > 12:
                    k += 1
                    add(a["href"], title, "research", None, "arXiv", rank=k)

    # 6) Tools: trending + new tools
    for page, key in (("/trending", "trending_tools"), ("/new-tools", "new_tools")):
        html = get(BASE + page)
        if not html:
            continue
        soup = BeautifulSoup(html, "html.parser")
        main = soup.find("main") or soup
        k = 0
        for a in main.find_all("a", href=True):
            if re.match(r"^/tools/[^/?#]+$", a["href"]):
                u = norm_url(urljoin(BASE, a["href"]))
                if u in signals[key]:
                    continue
                k += 1
                signals[key].append(u)
                title = a.get_text(" ", strip=True)
                add(a["href"], title if len(title) > 2 else a["href"].split("/")[-1], "tools", None, None, rank=k)
                if k >= 25:
                    break
    log("total candidates:", len(cands))
    return list(cands.values()), signals


# ---------------------------------------------------------------- scoring
SECTION_DEPTH = {"posts": 30, "blog": 8, "news": 12, "research": 16, "tools": 14, "updates": 8}


def score_candidates(cands: list[dict], signals: dict) -> list[dict]:
    now = dt.datetime.now(dt.timezone.utc)
    toks = [tokens(c["title"]) for c in cands]
    # coverage: how many OTHER candidates tell the same story (multi-outlet = trending)
    for i, c in enumerate(cands):
        cov = 0
        for j, o in enumerate(cands):
            if i != j and similar(toks[i], toks[j]) >= 0.5:
                cov += 1
        c["coverage"] = cov

    for c, tk in zip(cands, toks):
        s = SECTION_DEPTH.get(c["section"], 5)
        # recency (tools/research listing items have no date -> neutral)
        if c.get("published"):
            age_h = max(0.0, (now - dt.datetime.fromisoformat(c["published"])).total_seconds() / 3600)
            s += 30 * math.exp(-age_h / 36)
            c["age_hours"] = round(age_h, 1)
        else:
            s += 12
        s += min(c["coverage"], 6) * 6
        if c["url"] in signals["homepage"]:
            s += 12
        if c["url"] in signals["updates"]:
            r = signals["updates"].index(c["url"])
            s += max(0, 14 - r * 0.4)
        if c["section"] == "tools":
            if c["url"] in signals["trending_tools"]:
                s += 14 - min(10, signals["trending_tools"].index(c["url"]) * 0.5)
            if c["url"] in signals["new_tools"]:
                s += 8
        hot = sum(v for w, v in HOT_WORDS.items() if w in c["title"].lower())
        s += min(hot, 10)
        if len(c["title"]) < 18:
            s -= 8
        c["score"] = round(s, 2)
        c["_tok"] = sorted(tk)
    return sorted(cands, key=lambda x: -x["score"])


# ---------------------------------------------------------------- history
def load_history() -> dict:
    p = STATE / "posted_history.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"items": []}


def is_used(c: dict, hist: dict, days: int = 45) -> bool:
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
    tk = set(c["_tok"])
    for h in hist.get("items", []):
        try:
            when = dt.datetime.fromisoformat(h.get("date", "")).replace(tzinfo=dt.timezone.utc)
            if when < cutoff:
                continue
        except ValueError:
            pass
        if norm_url(h.get("url", "")) == c["url"]:
            return True
        if similar(tk, set(h.get("tokens") or tokens(h.get("title", "")))) >= 0.6:
            return True
    return False


# ---------------------------------------------------------------- enrichment
def resolve_google_news(link: str) -> str | None:
    """Resolve a news.google.com/rss/articles/... link to the publisher URL."""
    try:
        r = SESSION.get(link, timeout=25)
        soup = BeautifulSoup(r.text, "html.parser")
        d = soup.select_one("[data-n-a-id]")
        if not d:
            return None
        req = ["garturlreq", [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None,
                               None, None, 0, 1], "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0],
               d["data-n-a-id"], int(d["data-n-a-ts"]), d["data-n-a-sg"]]
        payload = json.dumps([[["Fbv4je", json.dumps(req), None, "generic"]]])
        rr = SESSION.post("https://news.google.com/_/DotsSplashUi/data/batchexecute", data={"f.req": payload},
                          headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"}, timeout=25)
        m = re.search(r'garturlres\\",\\"(.*?)\\"', rr.text)
        return m.group(1) if m else None
    except Exception:
        return None


def meta(soup: BeautifulSoup, key: str) -> str | None:
    m = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
    return htmlmod.unescape(m["content"]).strip() if m and m.get("content") else None


def enrich(c: dict) -> dict:
    html = get(c["url"])
    if not html:
        c["ok"] = False
        return c
    soup = BeautifulSoup(html, "html.parser")
    c["title"] = meta(soup, "og:title") or c["title"]
    c["title"] = re.sub(r"\s*\|\s*Deekoya AI.*$", "", c["title"], flags=re.I)
    c["description"] = meta(soup, "og:description") or meta(soup, "description") or ""
    c["published"] = c.get("published") or meta(soup, "article:published_time")
    c["tags"] = [htmlmod.unescape(m["content"]) for m in soup.find_all("meta", attrs={"property": "article:tag"})]
    c["category"] = meta(soup, "article:section")

    faq = []
    for sc in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(sc.string or "")
        except Exception:
            continue
        for d in data if isinstance(data, list) else [data]:
            if isinstance(d, dict) and d.get("@type") == "FAQPage":
                for q in d.get("mainEntity", []):
                    faq.append({"q": q.get("name", ""), "a": (q.get("acceptedAnswer") or {}).get("text", "")})
            if isinstance(d, dict) and d.get("isBasedOn") and not c.get("gnews"):
                c["gnews"] = d["isBasedOn"]
    c["faq"] = faq

    root = soup.find("article") or soup.find("main") or soup.body
    if c.get("section") == "tools" and soup.find("main") is not None:
        # tool pages: <article> wraps only the "alternatives" cards (other tools!), so read <main>
        root = soup.find("main")
    for t in root(["script", "style", "nav", "aside", "form", "footer", "header"]):
        t.decompose()
    # cut off boilerplate tails
    sections, cur = [], {"heading": "Overview", "text": []}
    for el in root.find_all(["h1", "h2", "h3", "p", "li"]):
        txt = el.get_text(" ", strip=True)
        if not txt:
            continue
        if el.name in ("h2", "h3"):
            if cur["text"]:
                sections.append(cur)
            cur = {"heading": txt, "text": []}
            if txt.lower().startswith(("related", "comments", "explore more", "reviews")) or \
                    (c.get("section") == "tools" and re.search(r"alternatives$", txt.strip(), re.I)):
                cur = None
                break
        elif el.name != "h1" and cur is not None:
            if len(txt) > 25:
                cur["text"].append(txt)
    if cur and cur["text"]:
        sections.append(cur)
    c["sections"] = [{"heading": s["heading"], "text": " ".join(dict.fromkeys(s["text"]))[:1800]} for s in sections]
    c["sections"] = [s for s in c["sections"] if strip_boilerplate(s["text"]).strip()]
    for s in c["sections"]:
        s["text"] = strip_boilerplate(s["text"])[:1800]
    c["text"] = strip_boilerplate("\n".join(f"{s['heading']}: {s['text']}" for s in c["sections"]))[:9000]
    c["description"] = strip_boilerplate(c.get("description", ""))

    # outbound sources
    sources = []
    for a in root.find_all("a", href=True):
        h = htmlmod.unescape(a["href"])
        if h.startswith("http") and "deekoyaai" not in h and "127.0.0.1" not in h and not any(
                x in h for x in ("wa.me", "facebook.com", "instagram.com", "youtube.com", "quora.com", "twitter.com", "x.com/")):
            sources.append(h)
    for h in re.findall(r'https://news\.google\.com/rss/articles/[^"\\ <]+', html):
        sources.append(htmlmod.unescape(h))
    resolved = []
    for s in dict.fromkeys(sources):
        if "news.google.com" in s:
            r = resolve_google_news(s)
            if r:
                resolved.append(r)
        else:
            resolved.append(s)
        if len(resolved) >= 4:
            break
    if c["section"] == "research":
        m = re.search(r"https://arxiv\.org/(?:abs|pdf)/[\w\.]+", html)
        if m:
            resolved.insert(0, m.group(0))
            pdf = re.search(r"https://arxiv\.org/pdf/[\w\.]+", html)
            c["arxiv_pdf"] = pdf.group(0) if pdf else m.group(0).replace("/abs/", "/pdf/")
    if c["section"] == "tools":
        site = [a["href"] for a in soup.find_all("a", href=True) if a.get_text(" ", strip=True).lower().startswith("visit ")]
        resolved = site[:1] + resolved
    c["sources"] = list(dict.fromkeys(resolved))[:5]
    c["ok"] = len(c["text"]) > 200
    return c


def fetch_publisher(url: str) -> dict:
    """Get text + lead image from the original publisher / official page."""
    out = {"url": url, "text": "", "image": None, "title": None}
    try:
        r = SESSION.get(url, timeout=25)
        if r.status_code != 200 or "html" not in r.headers.get("content-type", "html"):
            return out
        if re.search(r"/(signup|login|signin|authwall|cold-join)", urlparse(r.url).path + "?" + urlparse(r.url).query, re.I) \
                and urlparse(r.url).path != urlparse(url).path:
            out["login_wall"] = True
            return out
    except requests.RequestException:
        return out
    soup = BeautifulSoup(r.text, "html.parser")
    out["title"] = meta(soup, "og:title")
    img = meta(soup, "og:image") or meta(soup, "twitter:image")
    if img:
        out["image"] = urljoin(url, img)
    body = None
    for sc in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(sc.string or "")
        except Exception:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, dict):
                if isinstance(d.get("@graph"), list):
                    stack.extend(d["@graph"])
                if d.get("articleBody") and not body:
                    body = BeautifulSoup(str(d["articleBody"]), "html.parser").get_text(" ", strip=True)
    if not body:
        root = soup.find("article") or soup.find("main") or soup.body
        if root:
            for t in root(["script", "style", "nav", "aside", "form", "footer", "header"]):
                t.decompose()
            ps = [p.get_text(" ", strip=True) for p in root.find_all(["p", "li", "h2"])]
            body = " ".join(p for p in ps if len(p) > 50)
    out["text"] = strip_boilerplate(body or "")[:9000]
    if is_login_wall(url, out.get("title"), soup):
        out["text"] = ""
        out["image"] = None
        out["figures"] = []
        out["login_wall"] = True
        return out
    # in-article images (figures) as extra authentic visuals
    figs = []
    root = soup.find("article") or soup
    for im in root.find_all("img"):
        src = im.get("src") or im.get("data-src") or ""
        if not src or src.startswith("data:") or src.endswith(".svg"):
            continue
        cls = " ".join(im.get("class") or [])
        anc = " ".join(" ".join(x.get("class") or []) + " " + (x.get("id") or "") for x in im.parents if getattr(x, "get", None))
        if re.search(r"logo|icon|avatar|sprite|pixel|badge|headshot|emoji|gravatar|author", src + " " + cls, re.I):
            continue
        # skip related / recommended / sidebar / footer thumbnails (other articles' images)
        if re.search(r"related|recommend|sidebar|widget|footer|popular|trending|more-from|read-next|mvp-related|thumb-list|share", anc, re.I):
            continue
        if im.find_parent(["aside", "footer", "nav"]):
            continue
        # skip tiny declared thumbnails
        try:
            if im.get("width") and int(str(im.get("width")).replace("px", "")) < 380:
                continue
        except ValueError:
            pass
        figs.append(urljoin(url, src))
    out["figures"] = list(dict.fromkeys(figs))[:8]
    return out


LOGIN_HOSTS = ("linkedin.com", "facebook.com", "instagram.com", "x.com", "twitter.com")


def is_login_wall(url: str, title: str | None, soup=None) -> bool:
    """True when a source URL resolved to a sign-in / sign-up wall (e.g. LinkedIn cold-join)."""
    t = (title or "").lower()
    host = urlparse(url).netloc.replace("www.", "")
    if re.search(r"sign ?up|sign ?in|log ?in|join linkedin|login", t):
        return True
    if soup is not None:
        ogu = meta(soup, "og:url") or ""
        if "linkedin.com" in host and ogu.rstrip("/") in ("https://www.linkedin.com", "https://linkedin.com"):
            return True
        if soup.find("input", attrs={"type": "password"}) and len(soup.get_text(" ", strip=True)) < 4000:
            return True
    return False


def publisher_images_from_html(html: str, base: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    imgs = []
    og = meta(soup, "og:image")
    if og and "og-logo" not in og:
        imgs.append(urljoin(base, og))
    return imgs


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-brand", type=int, default=10)
    ap.add_argument("--date", default=None, help="IST date YYYY-MM-DD (default: today IST)")
    ap.add_argument("--dry-run", action="store_true", help="do not write plan files")
    ap.add_argument("--force", action="store_true", help="rebuild today's plan even if it already exists")
    ap.add_argument("--max-enrich", type=int, default=70)
    args = ap.parse_args()

    STATE.mkdir(exist_ok=True)
    today = args.date or dt.datetime.now(IST).strftime("%Y-%m-%d")
    existing = STATE / f"daily_plan_{today}.json"
    if existing.exists() and not args.force and not args.dry_run:
        # Keep an existing plan for the day (a delayed 06:30 IST plan run must not replace it).
        (STATE / "daily_plan_latest.json").write_text(existing.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"[fetch] plan for {today} already exists, keeping it (use --force to rebuild)")
        return 0
    cands, signals = collect_candidates()
    cands = [c for c in cands if c.get("title")]
    # daily digest roundups ("AI News Today (date): ... & more") are not single topics
    cands = [c for c in cands if not (c["section"] == "blog" and re.search(r"news today|\bdigest\b|& more", c["title"], re.I))]
    ranked = score_candidates(cands, signals)
    hist = load_history()
    ranked = [c for c in ranked if not is_used(c, hist)]

    need = args.per_brand * 2
    picked: list[dict] = []
    section_count = Counter()
    checked = 0
    for c in ranked:
        if len(picked) >= need + 4 or checked >= args.max_enrich:
            break
        # keep variety: at most 60% from one section per brand-pair
        if section_count[c["section"]] >= max(4, int(need * 0.45)):
            continue
        if any(similar(set(c["_tok"]), set(p["_tok"])) >= 0.5 for p in picked):
            continue
        checked += 1
        try:
            enrich(c)
        except Exception as e:  # never let one bad page stop the plan
            log("enrich failed", c["url"], e)
            c["ok"] = False
        if c["section"] in ("news", "blog", "tools", "research") or len(c.get("text", "")) < 1500:
            pubs = []
            for src in c.get("sources", [])[:3]:
                if src.endswith(".pdf") or "arxiv.org/pdf" in src:
                    continue
                pinfo = fetch_publisher(src)
                if pinfo["text"] or pinfo["image"]:
                    pubs.append(pinfo)
            c["publisher_pages"] = pubs
            extra = " ".join(p["text"] for p in pubs)
            if len(extra) > 300:
                c["text"] = (c.get("text", "") + "\nSOURCE ARTICLE: " + extra)[:12000]
                c["ok"] = True
        if not c.get("ok"):
            continue
        if any(similar(tokens(c["title"]), tokens(p["title"])) >= 0.55 for p in picked):
            continue
        picked.append(c)
        section_count[c["section"]] += 1
        log(f"  + [{c['section']}] {c['score']:>6} {c['title'][:80]}")

    if len(picked) < need:
        log(f"WARNING: only {len(picked)} usable topics found (need {need}).")

    # category variety: make sure research papers and AI tools are represented when available
    for sec in ("research", "tools"):
        have = sum(1 for p in picked[:need] if p["section"] == sec)
        if have == 0:
            alt = next((c for c in ranked if c["section"] == sec and c not in picked
                        and not any(similar(set(c["_tok"]), set(p["_tok"])) >= 0.5 for p in picked)), None)
            if alt is not None:
                try:
                    enrich(alt)
                    if alt["section"] in ("tools", "research"):
                        alt["publisher_pages"] = [fetch_publisher(s_) for s_ in alt.get("sources", [])[:1]
                                                 if "arxiv.org/pdf" not in s_]
                except Exception as e:
                    log("enrich failed", alt["url"], e)
                if alt.get("ok") or alt.get("publisher_pages"):
                    if len(picked) >= need:
                        # replace the lowest-ranked news item
                        idx = max((i for i, p in enumerate(picked[:need]) if p["section"] == "news"), default=need - 1)
                        picked[idx] = alt
                    else:
                        picked.append(alt)
                    log(f"  + variety [{sec}] {alt['title'][:80]}")

    # alternate by rank: 1->deekoya, 2->arjun, 3->deekoya, ...
    brands = {"deekoya": [], "arjun": []}
    for i, c in enumerate(picked[:need]):
        brands["deekoya" if i % 2 == 0 else "arjun"].append(c)

    cfg = json.loads((ROOT / "schedule_config.json").read_text(encoding="utf-8"))
    plan = {"date": today, "generated_at": dt.datetime.now(IST).isoformat(), "brands": {}}
    for b, items in brands.items():
        slots = cfg["brands"][b]["slots_ist"]
        out = []
        for k, c in enumerate(items):
            out.append({
                "slot_index": k + 1,
                "slot_ist": slots[k] if k < len(slots) else None,
                "brand": b,
                "url": c["url"],
                "title": c["title"],
                "section": c["section"],
                "category": c.get("category"),
                "score": c["score"],
                "coverage": c.get("coverage"),
                "published": c.get("published"),
                "description": c.get("description"),
                "tags": c.get("tags", []),
                "sections": c.get("sections", []),
                "text": c.get("text", ""),
                "faq": c.get("faq", []),
                "sources": c.get("sources", []),
                "arxiv_pdf": c.get("arxiv_pdf"),
                "publisher_pages": c.get("publisher_pages", []),
                "tokens": c["_tok"],
                "status": "planned",
            })
        plan["brands"][b] = out

    if not args.dry_run:
        (STATE / f"daily_plan_{today}.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        (STATE / "daily_plan_latest.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    for b, items in plan["brands"].items():
        print(f"\n=== {b}: {len(items)} topics")
        for it in items:
            print(f"  {it['slot_ist']}  [{it['section']}] {it['title'][:90]}  (score {it['score']}, sources {len(it['sources'])})")


if __name__ == "__main__":
    sys.exit(main())
