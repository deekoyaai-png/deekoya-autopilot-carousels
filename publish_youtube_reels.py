#!/usr/bin/env python3
"""publish_youtube_reels.py - catch-up publisher for the sliding-animation music reels -> YouTube Shorts.

Zero Grok credits: runs on GitHub Actions. Every run (frequent cron) does:
  1. load today's IST plan (state/daily_plan_<date>.json)
  2. for every slot of both brands whose IST time has passed today (and yesterday's slots in the
     first 3 hours after midnight, for late GitHub runs), for every target channel:
       - skip if state/youtube_shorts_history.json already records it
       - skip (and record) if the channel already has a video with the same title since the slot time
       - otherwise render the slot's music reel (reel_tools/) and upload it as a public Short
  3. optionally send the reel as a video to the brand Telegram channel (once per slot)

Channel routing (fixed):
  deekoya slots -> DEEKOYA AI Official (UCbPC9oCDKUQpcx_HZs8scZg) + main Deekoya Ai (UC5I4wmQJq2qKQa4Y5ycq8Vw)
  arjun slots   -> AI by Arjun Dayaveer (UCx97mnHtbnlshsinHXNorLg)
Before every upload the channel of the refresh token is checked; a mismatch aborts that upload.

Default is dry-run. Nothing is uploaded unless --live is passed.
Secrets (env): YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN_DEEKOYA_OFFICIAL,
               YT_REFRESH_TOKEN_DEEKOYA_MAIN, YT_REFRESH_TOKEN_ARJUN
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "reel_tools"))
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
HIST = ROOT / "state" / "youtube_shorts_history.json"

CHANNELS = {
    "deekoya_official": {"id": "UCbPC9oCDKUQpcx_HZs8scZg", "token_env": "YT_REFRESH_TOKEN_DEEKOYA_OFFICIAL",
                         "label": "DEEKOYA AI"},
    "deekoya_main": {"id": "UC5I4wmQJq2qKQa4Y5ycq8Vw", "token_env": "YT_REFRESH_TOKEN_DEEKOYA_MAIN",
                     "label": "DEEKOYA AI"},
    "arjun": {"id": "UCx97mnHtbnlshsinHXNorLg", "token_env": "YT_REFRESH_TOKEN_ARJUN",
              "label": "AI by Arjun Dayaveer"},
}
BRAND_CHANNELS = {"deekoya": ["deekoya_official", "deekoya_main"], "arjun": ["arjun"]}
TG_BOT_ENV = {"deekoya": "TELEGRAM_BOT_TOKEN", "arjun": "TELEGRAM_BOT_TOKEN_ARJUN"}  # DEEKOYA: Deekoya_AI_bot is channel admin
TG_CHAT_ENV = {"deekoya": "TELEGRAM_CHAT_ID_DEEKOYA", "arjun": "TELEGRAM_CHAT_ID_ARJUN"}


def log(*a):
    print("[yt-reels]", *a, flush=True)


def env(name):
    v = os.environ.get(name)
    return v.strip() if v and v.strip() else None


def load_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_hist(h):
    HIST.parent.mkdir(parents=True, exist_ok=True)
    HIST.write_text(json.dumps(h, ensure_ascii=False, indent=2), encoding="utf-8")


def key(date, brand, slot, target):
    return f"{date}|{brand}|{slot}|{target}"


# ------------------------------------------------------------------ YouTube auth
_tokens: dict[str, str] = {}


def access_token(channel: str) -> str:
    if channel in _tokens:
        return _tokens[channel]
    cid, cs, rt = env("YT_CLIENT_ID"), env("YT_CLIENT_SECRET"), env(CHANNELS[channel]["token_env"])
    if not (cid and cs and rt):
        raise RuntimeError(f"YouTube secrets missing for {channel}")
    r = requests.post("https://oauth2.googleapis.com/token", timeout=60, data={
        "client_id": cid, "client_secret": cs, "refresh_token": rt, "grant_type": "refresh_token"})
    if r.status_code != 200:
        raise RuntimeError(f"token refresh failed for {channel}: HTTP {r.status_code} {r.json().get('error')}")
    _tokens[channel] = r.json()["access_token"]
    return _tokens[channel]


def verify_channel(channel: str) -> tuple[bool, str]:
    at = access_token(channel)
    r = requests.get("https://www.googleapis.com/youtube/v3/channels", params={"part": "id,snippet", "mine": "true"},
                     headers={"Authorization": f"Bearer {at}"}, timeout=60)
    items = r.json().get("items", []) if r.status_code == 200 else []
    ids = [c["id"] for c in items]
    if CHANNELS[channel]["id"] in ids and len(ids) == 1:
        return True, items[0]["snippet"]["title"]
    return False, f"token belongs to {ids}, expected {CHANNELS[channel]['id']}"


def recent_uploads(channel: str, since_utc: dt.datetime) -> list[dict]:
    at = access_token(channel)
    h = {"Authorization": f"Bearer {at}"}
    ch = requests.get("https://www.googleapis.com/youtube/v3/channels", params={"part": "contentDetails", "mine": "true"},
                      headers=h, timeout=60).json()
    up = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    pl = requests.get("https://www.googleapis.com/youtube/v3/playlistItems",
                      params={"part": "snippet,contentDetails", "playlistId": up, "maxResults": 50},
                      headers=h, timeout=60).json()
    out = []
    for it in pl.get("items", []):
        pub = it["contentDetails"].get("videoPublishedAt") or it["snippet"].get("publishedAt")
        try:
            t = dt.datetime.fromisoformat(pub.replace("Z", "+00:00"))
        except Exception:
            continue
        if t >= since_utc:
            out.append({"id": it["contentDetails"]["videoId"], "title": it["snippet"]["title"], "published": pub})
    return out


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


# ------------------------------------------------------------------ content
def slot_dir(item: dict, brand: str, date: str) -> Path | None:
    out = item.get("output_dir")
    if out and (ROOT / out).is_dir() and list((ROOT / out).glob("slide_*.png")):
        return ROOT / out
    slot = (item.get("slot_ist") or "").replace(":", "")
    cands = sorted((ROOT / "output" / date / brand).glob(f"{slot}_*"))
    cands = [c for c in cands if list(c.glob("slide_*.png"))]
    return cands[0] if len(cands) == 1 else None


def ensure_carousel(item: dict, brand: str, date: str) -> Path:
    d = slot_dir(item, brand, date)
    if d:
        return d
    import generate_carousel as gc
    r = gc.generate_one(item, brand, date)
    item["output_dir"] = r["dir"]
    return ROOT / r["dir"]


def reel_path(date: str, brand: str, slot: str) -> Path:
    return ROOT / "output" / "reels" / date / brand / f"{slot.replace(':', '')}_{brand}_reel_music.mp4"


def render_reel(folder: Path, date: str, brand: str, slot: str) -> Path:
    out = reel_path(date, brand, slot)
    if out.exists() and out.stat().st_size > 100_000:
        return out
    import make_reel_with_music as mrw
    mrw.render_carousel(folder, out, brand, keep_silent=False)
    v = mrw.verify(out)
    if not v["ok"]:
        raise RuntimeError(f"reel verify failed: {v}")
    return out


def yt_text(folder: Path, brand: str) -> tuple[str, str, list[str]]:
    c = load_json(folder / "caption.json", {})
    base_title = (c.get("title") or c.get("topic") or "AI Update").strip()
    label = "DEEKOYA AI" if brand == "deekoya" else "AI by Arjun Dayaveer"
    suffix = f" | {label} #Shorts"
    title = base_title
    if len(title) + len(suffix) > 100:
        title = title[: 100 - len(suffix) - 1].rstrip() + "…"
    title = (title + suffix).replace("<", "").replace(">", "")
    cap = (c.get("caption") or c.get("description") or base_title).strip()
    tags = [t for t in (c.get("hashtags") or []) if t]
    parts = [cap]
    links = []
    if "https://deekoyaai.in" not in cap:
        links.append("🌐 https://deekoyaai.in")
    if "https://shop.deekoyaai.in" not in cap:
        links.append("🛒 https://shop.deekoyaai.in")
    if links:
        parts.append("\n".join(links))
    desc = "\n\n".join(parts)
    if "#shorts" not in desc.lower():
        desc += "\n\n#Shorts"
    if tags and not any(t.lower() in desc.lower() for t in tags[:1]):
        desc += " " + " ".join(tags)
    desc = desc.replace("<", "").replace(">", "")[:4900]
    yt_tags = [t.lstrip("#") for t in tags][:15] + ["Shorts"]
    return title, desc, yt_tags


def upload_short(channel: str, video: Path, title: str, desc: str, tags: list[str]) -> dict:
    at = access_token(channel)
    meta = {"snippet": {"title": title, "description": desc, "tags": tags, "categoryId": "28"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}}
    size = video.stat().st_size
    r = requests.post("https://www.googleapis.com/upload/youtube/v3/videos",
                      params={"uploadType": "resumable", "part": "snippet,status"},
                      headers={"Authorization": f"Bearer {at}", "Content-Type": "application/json; charset=UTF-8",
                               "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
                      data=json.dumps(meta), timeout=120)
    if r.status_code != 200:
        return {"status": "error", "step": "init", "detail": f"HTTP {r.status_code} {r.text[:300]}"}
    loc = r.headers["Location"]
    for attempt in range(3):
        with open(video, "rb") as fh:
            u = requests.put(loc, data=fh, headers={"Content-Type": "video/mp4"}, timeout=600)
        if u.status_code in (200, 201):
            j = u.json()
            return {"status": "posted", "video_id": j["id"], "url": f"https://www.youtube.com/shorts/{j['id']}",
                    "privacy": j.get("status", {}).get("privacyStatus"), "channel_id": j.get("snippet", {}).get("channelId")}
        time.sleep(10)
    return {"status": "error", "step": "upload", "detail": f"HTTP {u.status_code} {u.text[:300]}"}


# ------------------------------------------------------------------ Telegram reel
def telegram_reel(brand: str, video: Path, caption: str, live: bool) -> dict:
    token = env(TG_BOT_ENV[brand]) or env("TELEGRAM_BOT_TOKEN") or env("TELEGRAM_BOT_TOKEN_DEEKOYA_OFFICIAL")
    chat = env(TG_CHAT_ENV[brand])
    if not (token and chat):
        return {"status": "skipped", "reason": "telegram token/chat not set"}
    if not live:
        return {"status": "dry-run"}
    with open(video, "rb") as fh:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendVideo",
                          data={"chat_id": chat, "caption": caption[:1024], "supports_streaming": "true"},
                          files={"video": (video.name, fh, "video/mp4")}, timeout=300)
    if r.status_code != 200:
        try:
            d = r.json().get("description")
        except Exception:
            d = r.text[:200]
        return {"status": "error", "detail": f"HTTP {r.status_code} {d}"}
    return {"status": "posted", "message_id": r.json().get("result", {}).get("message_id")}


# ------------------------------------------------------------------ main
def due_slots(now: dt.datetime, include_yesterday_until_hour: int = 3):
    dates = [now.date()]
    if now.hour < include_yesterday_until_hour:
        dates.insert(0, now.date() - dt.timedelta(days=1))
    for d in dates:
        date = d.isoformat()
        plan_p = ROOT / "state" / f"daily_plan_{date}.json"
        plan = load_json(plan_p, None)
        if not plan:
            if d == now.date():
                log(f"no plan for {date}")
            continue
        for brand in ("deekoya", "arjun"):
            for it in plan.get("brands", {}).get(brand, []):
                slot = it.get("slot_ist")
                if not slot:
                    continue
                hh, mm = map(int, slot.split(":"))
                slot_t = dt.datetime(d.year, d.month, d.day, hh, mm, tzinfo=IST)
                if slot_t <= now:
                    yield date, brand, slot, slot_t, it, plan, plan_p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--no-telegram", action="store_true")
    ap.add_argument("--max-uploads", type=int, default=8, help="max uploads per run (spread catch-up over runs)")
    ap.add_argument("--render-only", action="store_true", help="render due reels, no API calls")
    a = ap.parse_args()

    now = dt.datetime.now(IST)
    hist = load_json(HIST, {})
    hist.setdefault("youtube", {})
    hist.setdefault("telegram_reel", {})
    log(f"now {now:%Y-%m-%d %H:%M} IST, mode={'LIVE' if a.live else 'dry-run'}")

    verified: dict[str, bool] = {}
    uploads_done = 0
    plans_dirty = {}
    due = list(due_slots(now))
    latest_tg_slot = {}
    for date, brand, slot, slot_t, item, plan, plan_p in due:
        latest_tg_slot[(date, brand)] = slot
    for date, brand, slot, slot_t, item, plan, plan_p in due:
        targets = BRAND_CHANNELS[brand]
        pending = [t for t in targets if hist["youtube"].get(key(date, brand, slot, t), {}).get("status") != "posted"]
        tgk = f"{date}|{brand}|{slot}"
        tg_pending = (not a.no_telegram) and hist["telegram_reel"].get(tgk, {}).get("status") != "posted"
        # Only the latest due slot goes to Telegram, so missed earlier slots are not dumped together.
        if tg_pending and latest_tg_slot.get((date, brand)) != slot:
            tg_pending = False
        if not pending and not tg_pending:
            continue
        try:
            folder = ensure_carousel(item, brand, date)
            plans_dirty[str(plan_p)] = plan
        except Exception as ex:
            log(date, brand, slot, "carousel error", repr(ex)[:200])
            continue
        title, desc, tags = yt_text(folder, brand)
        video = None
        for t in pending:
            k = key(date, brand, slot, t)
            if not a.live or a.render_only:
                log(f"DUE {date} {brand} {slot} -> {t}: '{title}' (folder {folder.relative_to(ROOT)})")
                if a.render_only and video is None:
                    video = render_reel(folder, date, brand, slot)
                    log("   rendered", video.relative_to(ROOT))
                continue
            if uploads_done >= a.max_uploads:
                log("max uploads for this run reached; remaining slots next run")
                break
            try:
                if t not in verified:
                    ok, info = verify_channel(t)
                    verified[t] = ok
                    log(f"channel check {t}: {'OK ' + info if ok else 'MISMATCH ' + info}")
                if not verified[t]:
                    continue
                # duplicate guard: same title already on the channel since the slot time (minus 2h tolerance)
                since = (slot_t - dt.timedelta(hours=2)).astimezone(dt.timezone.utc)
                same = [u for u in recent_uploads(t, since) if norm(u["title"]) == norm(title)]
                if same:
                    hist["youtube"][k] = {"status": "posted", "video_id": same[0]["id"],
                                          "url": f"https://www.youtube.com/shorts/{same[0]['id']}",
                                          "source": "found_existing_on_channel", "title": title,
                                          "recorded_at": now.isoformat()}
                    save_hist(hist)
                    log(f"SKIP {k}: already on channel {same[0]['id']}")
                    continue
                if video is None:
                    video = render_reel(folder, date, brand, slot)
                res = upload_short(t, video, title, desc, tags)
                if res.get("status") == "posted" and res.get("channel_id") not in (None, CHANNELS[t]["id"]):
                    res["warning"] = "uploaded to unexpected channel"
                log(f"UPLOAD {k}: {json.dumps(res, ensure_ascii=False)}")
                if res.get("status") == "posted":
                    uploads_done += 1
                    hist["youtube"][k] = {**res, "title": title, "source": "autopilot", "recorded_at": now.isoformat()}
                    save_hist(hist)
                else:
                    hist["youtube"][k] = {**res, "title": title, "recorded_at": now.isoformat()}
                    save_hist(hist)
                    if "quota" in (res.get("detail") or "").lower():
                        log("quota error; stopping YouTube uploads for this run")
                        a.max_uploads = 0
            except Exception as ex:
                log(f"ERROR {k}: {repr(ex)[:300]}")
        # don't hammer Telegram: retry a failed slot at most once an hour
        last = hist["telegram_reel"].get(tgk, {})
        if tg_pending and last.get("status") == "error" and last.get("recorded_at"):
            try:
                if now - dt.datetime.fromisoformat(last["recorded_at"]) < dt.timedelta(minutes=55):
                    tg_pending = False
            except Exception:
                pass
        if tg_pending and a.live and not a.render_only:
            try:
                if video is None:
                    video = render_reel(folder, date, brand, slot)
                res = telegram_reel(brand, video, desc, True)
                log(f"TELEGRAM {tgk}: {json.dumps(res, ensure_ascii=False)}")
                if res.get("status") in ("posted", "error"):
                    hist["telegram_reel"][tgk] = {**res, "recorded_at": now.isoformat()}
                    save_hist(hist)
            except Exception as ex:
                log(f"TELEGRAM {tgk} error {repr(ex)[:200]}")

    for p, plan in plans_dirty.items():
        Path(p).write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    save_hist(hist)
    return 0


if __name__ == "__main__":
    sys.exit(main())
