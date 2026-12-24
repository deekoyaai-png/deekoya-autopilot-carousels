#!/usr/bin/env python3
"""
publish_social.py - publish one generated carousel to social platforms via official APIs.

Zero Grok Bot credits: runs on GitHub Actions (free) or on your own laptop.

Supported (only when the matching tokens are set as environment variables / GitHub secrets):
  Facebook Page carousel post   FB_PAGE_ID_<BRAND>, FB_PAGE_TOKEN_<BRAND>      (direct file upload)
  Instagram carousel            IG_USER_ID_<BRAND>, IG_ACCESS_TOKEN_<BRAND>    (needs public image URLs)
  Threads carousel              THREADS_USER_ID_<BRAND>, THREADS_ACCESS_TOKEN_<BRAND>
  Pinterest carousel pin        PINTEREST_TOKEN_<BRAND>, PINTEREST_BOARD_ID_<BRAND>
  Telegram album (up to 10)     TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID_<BRAND>
  X post (first 4 slides)       X_API_KEY_<BRAND>, X_API_SECRET_<BRAND>, X_ACCESS_TOKEN_<BRAND>, X_ACCESS_SECRET_<BRAND>
<BRAND> is DEEKOYA or ARJUN.

Every carousel is ALSO copied to output/ready_to_upload/<date>/<brand>/<HHMM>/ with caption.txt,
so platforms without API tokens can be posted manually.

Safety: nothing is posted unless --live is passed (default is dry-run).

Usage:
  python publish_social.py --brand deekoya --slot 1            # dry run
  python publish_social.py --brand deekoya --slot 1 --live     # actually post where tokens exist
  python publish_social.py --due                               # publish the slot closest to current IST time
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import secrets
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import quote

import requests

ROOT = Path(__file__).resolve().parent
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
GRAPH = "https://graph.facebook.com/v21.0"
THREADS = "https://graph.threads.net/v1.0"

BRAND_ENV = {"deekoya": "DEEKOYA", "arjun": "ARJUN"}


def log(*a):
    print("[publish]", *a, flush=True)


def env(name: str) -> str | None:
    v = os.environ.get(name)
    return v.strip() if v and v.strip() else None


def load_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def slides_in(d: Path) -> list[Path]:
    return sorted(d.glob("slide_*.png"))


def caption_text(d: Path) -> str:
    c = load_json(d / "caption.json", {})
    cap = c.get("caption") or c.get("title") or ""
    tags = c.get("hashtags") or []
    if tags and not any(t in cap for t in tags[:1]):
        cap = cap.rstrip() + "\n\n" + " ".join(tags)
    return cap


def platform_caption(d: Path, brand: str, platform: str | None = None, limit: int | None = None) -> str:
    """Caption with the standing CTA rule applied for this platform.
    long platforms: both websites + brand's other social links; short (x/threads): both websites.
    Pinterest keeps the existing caption logic unchanged (deekoyaai.in spam-block safety on @deekoyaai).
    Idempotent: links already in the caption are not repeated."""
    import cta_links
    base = caption_text(d)
    if platform == "pinterest":
        return base[:limit] if limit else base
    mode = "short" if (platform or "").lower() in cta_links.SHORT_PLATFORMS else "long"
    if limit is None:
        return cta_links.apply_cta(base, brand, platform, mode)
    # keep the CTA even when the platform truncates: trim the body, not the CTA.
    # The CTA is computed from the text that is actually kept, so a required link that was
    # cut out of the body is added back.
    full = cta_links.apply_cta(base, brand, platform, mode)
    if len(full) <= limit:
        return full
    body, tags = cta_links._split_hashtags(base)

    def assemble(bd: str, tg: str) -> str:
        kept = bd + (("\n\n" + tg) if tg else "")
        block = cta_links.build_cta_block(brand, platform, mode, existing=kept)
        return kept.rstrip() + (("\n\n" + block) if block else "")

    for tg in (tags, ""):
        out = assemble(body, tg)
        if len(out) <= limit:
            return out
        # shrink body until it fits together with its CTA
        room = len(body)
        while room > 0:
            room = max(room - max(len(out) - limit, 1), 0)
            out = assemble(body[:room].rstrip() + ("…" if room < len(body) else ""), tg)
            if len(out) <= limit:
                return out
    return cta_links.build_cta_block(brand, platform, mode)[:limit]


def public_url(p: Path) -> str | None:
    """Public HTTPS URL for a generated slide (Instagram/Threads need public image URLs).
    PUBLIC_BASE_URL wins; otherwise, in GitHub Actions on a PUBLIC repo, use raw.githubusercontent.com."""
    rel = p.resolve().relative_to(ROOT).as_posix()
    base = env("PUBLIC_BASE_URL")
    if base:
        return base.rstrip("/") + "/" + quote(rel)
    repo, ref = env("GITHUB_REPOSITORY"), env("GITHUB_SHA") or env("GITHUB_REF_NAME")
    if repo and ref:
        return f"https://raw.githubusercontent.com/{repo}/{ref}/{quote(rel)}"
    return None


def export_manual(d: Path, brand: str, date: str, slot: str) -> Path:
    dest = ROOT / "output" / "ready_to_upload" / date / brand / slot.replace(":", "")
    dest.mkdir(parents=True, exist_ok=True)
    for s in slides_in(d):
        shutil.copy2(s, dest / s.name)
    for f in ("caption.json", "grid.jpg"):
        if (d / f).exists():
            shutil.copy2(d / f, dest / f)
    (dest / "caption.txt").write_text(platform_caption(d, brand, None, None), encoding="utf-8")
    import cta_links
    c = load_json(d / "caption.json", {})
    (dest / "caption_short.txt").write_text(
        cta_links.fit_short(c.get("title") or "", c.get("hashtags") or [], brand), encoding="utf-8")
    return dest


# ---------------------------------------------------------------- Facebook
def post_facebook(d: Path, brand: str, live: bool) -> dict:
    b = BRAND_ENV[brand]
    page_id, token = env(f"FB_PAGE_ID_{b}"), env(f"FB_PAGE_TOKEN_{b}")
    if not (page_id and token):
        return {"status": "skipped", "reason": f"FB_PAGE_ID_{b}/FB_PAGE_TOKEN_{b} not set"}
    if not live:
        return {"status": "dry-run", "slides": len(slides_in(d))}
    media_ids = []
    for s in slides_in(d):
        with open(s, "rb") as fh:
            r = requests.post(f"{GRAPH}/{page_id}/photos", data={"published": "false", "access_token": token},
                              files={"source": fh}, timeout=120)
        if r.status_code != 200:
            return {"status": "error", "step": "upload", "detail": r.text[:300]}
        media_ids.append(r.json()["id"])
    data = {"message": platform_caption(d, brand, "facebook"), "access_token": token}
    for i, m in enumerate(media_ids):
        data[f"attached_media[{i}]"] = json.dumps({"media_fbid": m})
    r = requests.post(f"{GRAPH}/{page_id}/feed", data=data, timeout=120)
    if r.status_code != 200:
        return {"status": "error", "step": "feed", "detail": r.text[:300]}
    return {"status": "posted", "id": r.json().get("id")}


# ---------------------------------------------------------------- Instagram
def _wait_container(base: str, cid: str, token: str, tries: int = 20) -> bool:
    for _ in range(tries):
        r = requests.get(f"{base}/{cid}", params={"fields": "status_code", "access_token": token}, timeout=60)
        st = r.json().get("status_code") if r.status_code == 200 else None
        if st == "FINISHED":
            return True
        if st == "ERROR":
            return False
        time.sleep(5)
    return False


def post_instagram(d: Path, brand: str, live: bool) -> dict:
    b = BRAND_ENV[brand]
    uid, token = env(f"IG_USER_ID_{b}"), env(f"IG_ACCESS_TOKEN_{b}") or env(f"FB_PAGE_TOKEN_{b}")
    if not (uid and token):
        return {"status": "skipped", "reason": f"IG_USER_ID_{b} (+token) not set"}
    urls = [public_url(s) for s in slides_in(d)][:10]
    if not all(urls):
        return {"status": "skipped", "reason": "no public image URL (set PUBLIC_BASE_URL or use a public GitHub repo)"}
    if not live:
        return {"status": "dry-run", "urls": urls}
    children = []
    for u in urls:
        r = requests.post(f"{GRAPH}/{uid}/media", data={"image_url": u, "is_carousel_item": "true", "access_token": token}, timeout=120)
        if r.status_code != 200:
            return {"status": "error", "step": "child", "detail": r.text[:300]}
        children.append(r.json()["id"])
    for c in children:
        _wait_container(GRAPH, c, token)
    r = requests.post(f"{GRAPH}/{uid}/media", data={"media_type": "CAROUSEL", "children": ",".join(children),
                                                   "caption": platform_caption(d, brand, "instagram", 2200), "access_token": token}, timeout=120)
    if r.status_code != 200:
        return {"status": "error", "step": "carousel", "detail": r.text[:300]}
    cid = r.json()["id"]
    _wait_container(GRAPH, cid, token)
    r = requests.post(f"{GRAPH}/{uid}/media_publish", data={"creation_id": cid, "access_token": token}, timeout=120)
    if r.status_code != 200:
        return {"status": "error", "step": "publish", "detail": r.text[:300]}
    return {"status": "posted", "id": r.json().get("id")}


# ---------------------------------------------------------------- Threads
def post_threads(d: Path, brand: str, live: bool) -> dict:
    b = BRAND_ENV[brand]
    uid, token = env(f"THREADS_USER_ID_{b}"), env(f"THREADS_ACCESS_TOKEN_{b}")
    if not (uid and token):
        return {"status": "skipped", "reason": f"THREADS_USER_ID_{b}/THREADS_ACCESS_TOKEN_{b} not set"}
    urls = [public_url(s) for s in slides_in(d)][:10]
    if not all(urls):
        return {"status": "skipped", "reason": "no public image URL"}
    if not live:
        return {"status": "dry-run", "urls": urls}
    children = []
    for u in urls:
        r = requests.post(f"{THREADS}/{uid}/threads", data={"media_type": "IMAGE", "image_url": u,
                                                          "is_carousel_item": "true", "access_token": token}, timeout=120)
        if r.status_code != 200:
            return {"status": "error", "step": "child", "detail": r.text[:300]}
        children.append(r.json()["id"])
    time.sleep(20)
    r = requests.post(f"{THREADS}/{uid}/threads", data={"media_type": "CAROUSEL", "children": ",".join(children),
                                                      "text": platform_caption(d, brand, "threads", 500), "access_token": token}, timeout=120)
    if r.status_code != 200:
        return {"status": "error", "step": "carousel", "detail": r.text[:300]}
    cid = r.json()["id"]
    time.sleep(10)
    r = requests.post(f"{THREADS}/{uid}/threads_publish", data={"creation_id": cid, "access_token": token}, timeout=120)
    if r.status_code != 200:
        return {"status": "error", "step": "publish", "detail": r.text[:300]}
    return {"status": "posted", "id": r.json().get("id")}


# ---------------------------------------------------------------- Pinterest
def post_pinterest(d: Path, brand: str, live: bool) -> dict:
    b = BRAND_ENV[brand]
    token, board = env(f"PINTEREST_TOKEN_{b}"), env(f"PINTEREST_BOARD_ID_{b}")
    if not (token and board):
        return {"status": "skipped", "reason": f"PINTEREST_TOKEN_{b}/PINTEREST_BOARD_ID_{b} not set"}
    if not live:
        return {"status": "dry-run"}
    c = load_json(d / "caption.json", {})
    items = [{"content_type": "image/png", "data": base64.b64encode(s.read_bytes()).decode(),
              "title": (c.get("title") or "")[:100]} for s in slides_in(d)[:5]]
    body = {"board_id": board, "title": (c.get("title") or "")[:100], "description": caption_text(d)[:800],
            "link": c.get("source_url") or "https://deekoyaai.in",
            "media_source": {"source_type": "multiple_image_base64", "items": items}}
    r = requests.post("https://api.pinterest.com/v5/pins", json=body, headers={"Authorization": f"Bearer {token}"}, timeout=180)
    if r.status_code not in (200, 201):
        # fallback: single-image pin with the cover slide
        body["media_source"] = {"source_type": "image_base64", "content_type": "image/png",
                                "data": base64.b64encode(slides_in(d)[0].read_bytes()).decode()}
        r = requests.post("https://api.pinterest.com/v5/pins", json=body, headers={"Authorization": f"Bearer {token}"}, timeout=180)
        if r.status_code not in (200, 201):
            return {"status": "error", "detail": r.text[:300]}
        return {"status": "posted", "id": r.json().get("id"), "note": "single image fallback"}
    return {"status": "posted", "id": r.json().get("id")}


# ---------------------------------------------------------------- Telegram
TG_BOT_ENV = {"deekoya": "TELEGRAM_BOT_TOKEN", "arjun": "TELEGRAM_BOT_TOKEN"}  # Deekoya_AI_bot is admin of both channels


def telegram_bot_token(brand: str) -> str | None:
    return env(TG_BOT_ENV[brand]) or env("TELEGRAM_BOT_TOKEN") or env("TELEGRAM_BOT_TOKEN_DEEKOYA_OFFICIAL")

def post_telegram(d: Path, brand: str, live: bool) -> dict:
    b = BRAND_ENV[brand]
    # Brand bot first (DEEKOYA: TELEGRAM_BOT_TOKEN_DEEKOYA_OFFICIAL, Arjun: TELEGRAM_BOT_TOKEN_ARJUN), fallback TELEGRAM_BOT_TOKEN
    token, chat = telegram_bot_token(brand), env(f"TELEGRAM_CHAT_ID_{b}")
    if not (token and chat):
        return {"status": "skipped", "reason": f"{TG_BOT_ENV[brand]}/TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID_{b} not set"}
    if not live:
        return {"status": "dry-run"}
    slides = slides_in(d)[:10]
    files, media = {}, []
    for i, s in enumerate(slides):
        files[f"p{i}"] = (s.name, open(s, "rb"), "image/png")
        item = {"type": "photo", "media": f"attach://p{i}"}
        if i == 0:
            item["caption"] = platform_caption(d, brand, "telegram", 1024)
        media.append(item)
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMediaGroup",
                          data={"chat_id": chat, "media": json.dumps(media)}, files=files, timeout=240)
    finally:
        for f in files.values():
            f[1].close()
    if r.status_code != 200:
        return {"status": "error", "detail": r.text[:300]}
    return {"status": "posted", "count": len(slides)}


# ---------------------------------------------------------------- X (OAuth 1.0a, no extra library)
def _oauth1_header(method: str, url: str, ck: str, cs: str, tk: str, ts: str, extra: dict | None = None) -> str:
    params = {"oauth_consumer_key": ck, "oauth_nonce": secrets.token_hex(16), "oauth_signature_method": "HMAC-SHA1",
              "oauth_timestamp": str(int(time.time())), "oauth_token": tk, "oauth_version": "1.0"}
    allp = dict(params)
    if extra:
        allp.update(extra)
    enc = lambda s: quote(str(s), safe="-._~")
    base = "&".join([method.upper(), enc(url), enc("&".join(f"{enc(k)}={enc(v)}" for k, v in sorted(allp.items())))])
    key = enc(cs) + "&" + enc(ts)
    params["oauth_signature"] = base64.b64encode(hmac.new(key.encode(), base.encode(), hashlib.sha1).digest()).decode()
    return "OAuth " + ", ".join(f'{enc(k)}="{enc(v)}"' for k, v in sorted(params.items()))


def post_x(d: Path, brand: str, live: bool) -> dict:
    b = BRAND_ENV[brand]
    ck, cs = env(f"X_API_KEY_{b}"), env(f"X_API_SECRET_{b}")
    tk, ts = env(f"X_ACCESS_TOKEN_{b}"), env(f"X_ACCESS_SECRET_{b}")
    if not all([ck, cs, tk, ts]):
        return {"status": "skipped", "reason": f"X_*_{b} OAuth 1.0a keys not set"}
    if not live:
        return {"status": "dry-run", "note": "X allows max 4 images per post; first 4 slides are used"}
    ids = []
    up = "https://upload.twitter.com/1.1/media/upload.json"
    for s in slides_in(d)[:4]:
        with open(s, "rb") as fh:
            r = requests.post(up, headers={"Authorization": _oauth1_header("POST", up, ck, cs, tk, ts)},
                              files={"media": fh}, timeout=120)
        if r.status_code != 200:
            return {"status": "error", "step": "upload", "detail": r.text[:300]}
        ids.append(r.json()["media_id_string"])
    c = load_json(d / "caption.json", {})
    import cta_links
    text = cta_links.fit_short(c.get("title") or "", c.get("hashtags") or [], brand)
    url = "https://api.x.com/2/tweets"
    r = requests.post(url, headers={"Authorization": _oauth1_header("POST", url, ck, cs, tk, ts),
                                    "Content-Type": "application/json"},
                      json={"text": text[:280], "media": {"media_ids": ids}}, timeout=120)
    if r.status_code not in (200, 201):
        return {"status": "error", "step": "tweet", "detail": r.text[:300]}
    return {"status": "posted", "id": r.json().get("data", {}).get("id")}


PUBLISHERS = {"facebook": post_facebook, "instagram": post_instagram, "threads": post_threads,
              "pinterest": post_pinterest, "telegram": post_telegram, "x": post_x}


# ---------------------------------------------------------------- slot selection
def slot_time(now: dt.datetime, slot_ist: str) -> dt.datetime:
    hh, mm = map(int, slot_ist.split(":"))
    return now.replace(hour=hh, minute=mm, second=0, microsecond=0)


def pick_due(plan: dict, brand: str, now: dt.datetime) -> dict | None:
    """Latest slot whose IST time has already arrived. Never pick a future slot."""
    best, best_t = None, None
    for it in plan["brands"].get(brand, []):
        if not it.get("slot_ist"):
            continue
        slot_t = slot_time(now, it["slot_ist"])
        if slot_t > now:
            continue
        if best_t is None or slot_t > best_t:
            best, best_t = it, slot_t
    return best


def telegram_already_posted(brand: str, slot_ist: str, plan_date: str) -> bool:
    hist = load_json(ROOT / "state" / "posted_history.json", {"items": []})
    for v in hist.get("items", []):
        if v.get("brand") != brand or v.get("slot_ist") != slot_ist:
            continue
        if (v.get("results") or {}).get("telegram") != "posted":
            continue
        try:
            recorded = dt.datetime.fromisoformat(v["date"]).astimezone(IST).date().isoformat()
        except Exception:
            continue
        if recorded == plan_date:
            return True
    return False


def mark_history(item: dict, brand: str, results: dict):
    p = ROOT / "state" / "posted_history.json"
    hist = load_json(p, {"items": []})
    hist.setdefault("items", []).append({
        "date": dt.datetime.now(dt.timezone.utc).isoformat(), "brand": brand, "url": item["url"],
        "title": item["title"], "tokens": item.get("tokens", []), "slot_ist": item.get("slot_ist"),
        "results": {k: v.get("status") for k, v in results.items()}})
    hist["items"] = hist["items"][-2000:]
    p.write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", default=str(ROOT / "state" / "daily_plan_latest.json"))
    ap.add_argument("--brand", choices=["deekoya", "arjun"])
    ap.add_argument("--slot", type=int)
    ap.add_argument("--due", action="store_true", help="auto-detect brand+slot from the GitHub cron / current IST time")
    ap.add_argument("--platforms", default="facebook,instagram,threads,pinterest,telegram,x")
    ap.add_argument("--live", action="store_true", help="actually publish (default: dry-run)")
    ap.add_argument("--cron", default=os.environ.get("SCHEDULE_CRON", ""), help="the cron string that triggered the run")
    args = ap.parse_args()

    plan = load_json(Path(args.plan), None)
    if not plan:
        log("no plan found; run fetch_deekoya.py first")
        return 1
    cfg = load_json(ROOT / "schedule_config.json", {})
    now = dt.datetime.now(IST)

    jobs = []
    if args.due:
        brands = [args.brand] if args.brand else ["deekoya", "arjun"]
        cron_utc = None
        if args.cron:
            parts = args.cron.split()
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                cron_utc = f"{int(parts[1]):02d}:{int(parts[0]):02d}"
        for b in brands:
            it = None
            cron_stale = False
            if cron_utc:
                slots_utc = cfg["brands"][b]["slots_utc"]
                if cron_utc in slots_utc:
                    idx = slots_utc.index(cron_utc) + 1
                    it = next((x for x in plan["brands"][b] if x.get("slot_index") == idx), None)
                    if it and it.get("slot_ist"):
                        late_min = (now - slot_time(now, it["slot_ist"])).total_seconds() / 60
                        # GitHub cron is often hours late. Do not publish that old slot again.
                        if late_min < -2 or late_min > 90:
                            log(f"{b} cron {cron_utc} maps to {it.get('slot_ist')}, {late_min:.0f} min off; using current slot")
                            it = None
                            cron_stale = True
            if it is None and (not cron_utc or args.brand or cron_stale or cron_utc not in cfg["brands"][b].get("slots_utc", [])):
                it = pick_due(plan, b, now)
            if it and it.get("slot_ist") and slot_time(now, it["slot_ist"]) > now:
                log(f"{b} slot {it.get('slot_ist')} is still in the future; not posting early")
                it = None
            if it and telegram_already_posted(b, it.get("slot_ist"), plan.get("date") or now.date().isoformat()):
                log(f"{b} slot {it.get('slot_ist')} already posted on Telegram today; skipping duplicate")
                it = None
            if it:
                jobs.append((b, it))
    else:
        if not (args.brand and args.slot):
            ap.error("use --due or --brand + --slot")
        it = next((x for x in plan["brands"][args.brand] if x.get("slot_index") == args.slot), None)
        if it:
            jobs.append((args.brand, it))

    if not jobs:
        log("nothing due for this run")
        return 0

    for brand, item in jobs:
        out = item.get("output_dir")
        d = ROOT / out if out else None
        if not d or not d.exists() or len(slides_in(d)) < 7:
            log(f"{brand} slot {item.get('slot_ist')}: carousel not generated, generating now")
            import generate_carousel as gc
            r = gc.generate_one(item, brand, plan["date"])
            item["output_dir"] = r["dir"]
            d = ROOT / r["dir"]
        manual = export_manual(d, brand, plan["date"], item.get("slot_ist") or "0000")
        results = {"manual_export": {"status": "ready", "dir": str(manual.relative_to(ROOT))}}
        for name in [p.strip() for p in args.platforms.split(",") if p.strip()]:
            if cfg.get("platforms", {}).get(name, True) is False:
                continue
            try:
                results[name] = PUBLISHERS[name](d, brand, args.live)
            except Exception as ex:
                results[name] = {"status": "error", "detail": repr(ex)[:300]}
        item["publish_results"] = results
        item["status"] = "published" if args.live else "dry-run"
        log(brand, item.get("slot_ist"), item["title"][:70])
        for k, v in results.items():
            log("   ", k, "->", json.dumps(v, ensure_ascii=False)[:220])
        if args.live:
            mark_history(item, brand, results)

    Path(args.plan).write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
