#!/usr/bin/env python3
"""publish_social_reels.py - post each slot's sliding-animation music reel to Facebook Reels,
Instagram Reels and Threads (video), in addition to the image carousels posted by publish_social.py.

Reel source: the same file the YouTube Shorts publisher renders
  output/reels/<date>/<brand>/<HHMM>_<brand>_reel_music.mp4   (reel_tools/make_reel_with_music.py:
  1080x1920, 3:4 slides fitted whole on black, never cropped, original tech background music).

Slot rule: for each brand only the LATEST slot whose IST time has arrived is considered (today, or
yesterday before 03:00 IST for late runs). Missed earlier slots are never dumped together.
Slots before REELS_START_IST are never posted here (no backfill of slots that passed before this
feature existed).

Duplicate protection: state/social_reels_history.json, key "<date>|<brand>|<slot>|<platform>".
A platform/slot recorded as "posted" is never posted again. Before a retry after a failed or
interrupted attempt, the platform itself is checked for a reel already published since the slot time.

Public video URL (Instagram + Threads need one): the mp4 is committed and pushed to this public repo,
then served from https://raw.githubusercontent.com/<repo>/<commit>/<path> (same idea as the carousel
images, but pinned to the commit that contains the freshly rendered mp4).

Default is dry-run: renders/validates the reels and reports what would be posted. --live posts.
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
from urllib.parse import quote

import requests

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "reel_tools"))
import publish_social as ps  # noqa: E402  (caption/CTA rules, env helpers)
import publish_youtube_reels as yr  # noqa: E402  (slot dirs, reel rendering)

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
GRAPH = "https://graph.facebook.com/v21.0"
RUPLOAD = "https://rupload.facebook.com/video-upload/v21.0"
THREADS = "https://graph.threads.net/v1.0"
HIST = ROOT / "state" / "social_reels_history.json"
REELS_START_IST = dt.datetime(2026, 12, 24, 18, 30, tzinfo=IST)
PLATFORMS = ("facebook_reel", "instagram_reel", "threads_video")
BRAND_ENV = {"deekoya": "DEEKOYA", "arjun": "ARJUN"}
RETRY_AFTER_MIN = 20
MAX_ATTEMPTS = 4


def log(*a):
    print("[social-reels]", *a, flush=True)


def env(name):
    return ps.env(name)


def redact(s) -> str:
    s = str(s)
    s = re.sub(r"(access_token=)[^&\s\"']+", r"\1***", s)
    for k, v in os.environ.items():
        if v and len(v) >= 12 and any(t in k for t in ("TOKEN", "SECRET", "KEY")):
            s = s.replace(v, "***")
    return s[:400]


def load_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_hist(h):
    HIST.parent.mkdir(parents=True, exist_ok=True)
    HIST.write_text(json.dumps(h, ensure_ascii=False, indent=2), encoding="utf-8")


def git(*args, check=True):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=check)


# ------------------------------------------------------------------ slot selection
def latest_due_slots(now: dt.datetime):
    """One entry per brand: the latest slot (today, plus yesterday before 03:00 IST) with slot time <= now."""
    dates = [now.date()]
    if now.hour < 3:
        dates.insert(0, now.date() - dt.timedelta(days=1))
    best: dict[str, tuple] = {}
    for d in dates:
        date = d.isoformat()
        plan = load_json(ROOT / "state" / f"daily_plan_{date}.json", None)
        if not plan:
            continue
        for brand in ("deekoya", "arjun"):
            for it in plan.get("brands", {}).get(brand, []):
                slot = it.get("slot_ist")
                if not slot:
                    continue
                hh, mm = map(int, slot.split(":"))
                t = dt.datetime(d.year, d.month, d.day, hh, mm, tzinfo=IST)
                if t <= now and (brand not in best or t > best[brand][3]):
                    best[brand] = (date, brand, slot, t, it)
    return [best[b] for b in ("deekoya", "arjun") if b in best]


# ------------------------------------------------------------------ public URL
def ensure_public_video(video: Path, extra: list[Path] | None = None) -> str | None:
    """Commit + push the mp4 to the public repo and return a raw.githubusercontent URL pinned to that commit."""
    rel = video.resolve().relative_to(ROOT).as_posix()
    rels = [rel] + [e.resolve().relative_to(ROOT).as_posix() for e in (extra or []) if e.exists()]
    repo = env("GITHUB_REPOSITORY")
    if not repo:
        return None
    branch = env("GITHUB_REF_NAME") or "main"
    try:
        git("config", "user.name", "autopilot-bot", check=False)
        git("config", "user.email", "autopilot-bot@users.noreply.github.com", check=False)
        pushed = False
        p = None
        for attempt in range(4):
            git("add", "-f", "--", *rels)
            if git("diff", "--cached", "--quiet", "--", *rels, check=False).returncode != 0:
                git("commit", "-m", f"reel: {rel}", "--", *rels, check=False)
            git("fetch", "origin", branch)
            if git("merge-base", "--is-ancestor", f"origin/{branch}", "HEAD", check=False).returncode != 0:
                # remote moved (another run committed state): replay our commits on top, keeping local edits
                rb = git("rebase", "--autostash", f"origin/{branch}", check=False)
                if rb.returncode != 0:
                    git("rebase", "--abort", check=False)
                    time.sleep(5)
                    continue
            p = git("push", "origin", f"HEAD:{branch}", check=False)
            if p.returncode == 0:
                pushed = True
                break
            time.sleep(5)
        if not pushed:
            log("push of reel failed:", redact(p.stderr if p else ""))
            return None
        sha = git("log", "-1", "--format=%H", "--", rel).stdout.strip()
        # the file must be in the pushed commit
        if git("cat-file", "-e", f"{sha}:{rel}", check=False).returncode != 0:
            return None
        url = f"https://raw.githubusercontent.com/{repo}/{sha}/{quote(rel)}"
        for _ in range(12):
            try:
                h = requests.head(url, timeout=30, allow_redirects=True)
                if h.status_code == 200:
                    return url
            except Exception:
                pass
            time.sleep(5)
        log("public URL not reachable yet:", url)
        return url
    except Exception as ex:
        log("public URL error:", redact(repr(ex)))
        return None


# ------------------------------------------------------------------ captions
def reel_caption(folder: Path, brand: str, platform: str) -> str:
    return ps.platform_caption(folder, brand, platform, 500 if platform == "threads" else (2200 if platform == "instagram" else None))


# ------------------------------------------------------------------ Facebook Reels
def fb_creds(brand):
    b = BRAND_ENV[brand]
    return env(f"FB_PAGE_ID_{b}"), env(f"FB_PAGE_TOKEN_{b}")


def fb_find_existing(brand, since_utc: dt.datetime) -> str | None:
    page_id, token = fb_creds(brand)
    try:
        r = requests.get(f"{GRAPH}/{page_id}/video_reels", params={"fields": "id,created_time", "limit": 25,
                                                                  "access_token": token}, timeout=60)
        for v in (r.json().get("data", []) if r.status_code == 200 else []):
            t = dt.datetime.strptime(v["created_time"], "%Y-%m-%dT%H:%M:%S%z")
            if t >= since_utc:
                return v["id"]
    except Exception as ex:
        log("fb existing check failed:", redact(repr(ex)))
    return None


def post_facebook_reel(brand: str, video: Path, caption: str) -> dict:
    page_id, token = fb_creds(brand)
    r = requests.post(f"{GRAPH}/{page_id}/video_reels", data={"upload_phase": "start", "access_token": token}, timeout=60)
    if r.status_code != 200 or "video_id" not in r.json():
        return {"status": "error", "step": "start", "detail": redact(r.text)}
    vid = r.json()["video_id"]
    up_url = r.json().get("upload_url") or f"{RUPLOAD}/{vid}"
    size = video.stat().st_size
    with open(video, "rb") as fh:
        u = requests.post(up_url, headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size),
                                           "Content-Type": "application/octet-stream"}, data=fh, timeout=600)
    if u.status_code != 200 or not u.json().get("success", True):
        return {"status": "error", "step": "upload", "video_id": vid, "detail": redact(u.text)}
    f = requests.post(f"{GRAPH}/{page_id}/video_reels", data={
        "upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED",
        "description": caption, "access_token": token}, timeout=120)
    if f.status_code != 200 or not f.json().get("success", True):
        return {"status": "error", "step": "finish", "video_id": vid, "detail": redact(f.text)}
    status = None
    for _ in range(24):
        s = requests.get(f"{GRAPH}/{vid}", params={"fields": "status", "access_token": token}, timeout=60)
        st = (s.json().get("status") or {}) if s.status_code == 200 else {}
        status = st.get("video_status")
        if status in ("ready", "error"):
            break
        pub = (st.get("publishing_phase") or {}).get("status")
        if pub == "complete":
            break
        time.sleep(5)
    if status == "error":
        return {"status": "error", "step": "processing", "video_id": vid}
    return {"status": "posted", "id": vid, "url": f"https://www.facebook.com/reel/{vid}", "video_status": status}


# ------------------------------------------------------------------ Instagram Reels
def ig_creds(brand):
    b = BRAND_ENV[brand]
    return env(f"IG_USER_ID_{b}"), env(f"IG_ACCESS_TOKEN_{b}") or env(f"FB_PAGE_TOKEN_{b}")


def ig_find_existing(brand, since_utc: dt.datetime) -> str | None:
    uid, token = ig_creds(brand)
    try:
        r = requests.get(f"{GRAPH}/{uid}/media", params={"fields": "id,timestamp,media_product_type,permalink",
                                                         "limit": 25, "access_token": token}, timeout=60)
        for m in (r.json().get("data", []) if r.status_code == 200 else []):
            t = dt.datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
            if t >= since_utc and m.get("media_product_type") == "REELS":
                return m["id"]
    except Exception as ex:
        log("ig existing check failed:", redact(repr(ex)))
    return None


def _wait_ig(cid, token, tries=60) -> tuple[bool, str]:
    last = ""
    for _ in range(tries):
        r = requests.get(f"{GRAPH}/{cid}", params={"fields": "status_code,status", "access_token": token}, timeout=60)
        j = r.json() if r.content else {}
        last = f"{j.get('status_code')} {j.get('status', '')}"
        if j.get("status_code") == "FINISHED":
            return True, last
        if j.get("status_code") in ("ERROR", "EXPIRED"):
            return False, last
        time.sleep(5)
    return False, last


def post_instagram_reel(brand: str, video: Path, caption: str, url: str | None) -> dict:
    uid, token = ig_creds(brand)
    if not url:
        return {"status": "error", "step": "public_url", "detail": "no public video URL"}
    r = requests.post(f"{GRAPH}/{uid}/media", data={"media_type": "REELS", "video_url": url, "caption": caption,
                                                   "share_to_feed": "true", "access_token": token}, timeout=120)
    if r.status_code != 200:
        return {"status": "error", "step": "container", "detail": redact(r.text)}
    cid = r.json()["id"]
    ok, st = _wait_ig(cid, token)
    if not ok:
        return {"status": "error", "step": "processing", "container": cid, "detail": redact(st)}
    p = requests.post(f"{GRAPH}/{uid}/media_publish", data={"creation_id": cid, "access_token": token}, timeout=120)
    if p.status_code != 200:
        return {"status": "error", "step": "publish", "container": cid, "detail": redact(p.text)}
    mid = p.json().get("id")
    link = None
    try:
        link = requests.get(f"{GRAPH}/{mid}", params={"fields": "permalink", "access_token": token}, timeout=60).json().get("permalink")
    except Exception:
        pass
    return {"status": "posted", "id": mid, "url": link}


# ------------------------------------------------------------------ Threads video
def th_creds(brand):
    b = BRAND_ENV[brand]
    return env(f"THREADS_USER_ID_{b}"), env(f"THREADS_ACCESS_TOKEN_{b}")


def th_find_existing(brand, since_utc: dt.datetime) -> str | None:
    uid, token = th_creds(brand)
    try:
        r = requests.get(f"{THREADS}/{uid}/threads", params={"fields": "id,timestamp,media_type,permalink",
                                                             "limit": 25, "access_token": token}, timeout=60)
        for m in (r.json().get("data", []) if r.status_code == 200 else []):
            t = dt.datetime.strptime(m["timestamp"].replace("+0000", "+00:00"), "%Y-%m-%dT%H:%M:%S%z")
            if t >= since_utc and m.get("media_type") == "VIDEO":
                return m["id"]
    except Exception as ex:
        log("threads existing check failed:", redact(repr(ex)))
    return None


def post_threads_video(brand: str, video: Path, caption: str, url: str | None) -> dict:
    uid, token = th_creds(brand)
    if not url:
        return {"status": "error", "step": "public_url", "detail": "no public video URL"}
    r = requests.post(f"{THREADS}/{uid}/threads", data={"media_type": "VIDEO", "video_url": url, "text": caption,
                                                      "access_token": token}, timeout=120)
    if r.status_code != 200:
        return {"status": "error", "step": "container", "detail": redact(r.text)}
    cid = r.json()["id"]
    last = ""
    ready = False
    for _ in range(60):
        s = requests.get(f"{THREADS}/{cid}", params={"fields": "status,error_message", "access_token": token}, timeout=60)
        j = s.json() if s.content else {}
        last = f"{j.get('status')} {j.get('error_message', '')}"
        if j.get("status") == "FINISHED":
            ready = True
            break
        if j.get("status") in ("ERROR", "EXPIRED"):
            break
        time.sleep(5)
    if not ready:
        if not last.strip() or last.startswith("None"):
            time.sleep(30)  # status field unavailable: fall back to a fixed wait
        else:
            return {"status": "error", "step": "processing", "container": cid, "detail": redact(last)}
    p = requests.post(f"{THREADS}/{uid}/threads_publish", data={"creation_id": cid, "access_token": token}, timeout=120)
    if p.status_code != 200:
        return {"status": "error", "step": "publish", "container": cid, "detail": redact(p.text)}
    return {"status": "posted", "id": p.json().get("id")}


def configured(platform: str, brand: str) -> bool:
    if platform == "facebook_reel":
        return all(fb_creds(brand))
    if platform == "instagram_reel":
        return all(ig_creds(brand))
    return all(th_creds(brand))


FINDERS = {"facebook_reel": fb_find_existing, "instagram_reel": ig_find_existing, "threads_video": th_find_existing}


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--brand", choices=["deekoya", "arjun"])
    ap.add_argument("--render-check", action="store_true", help="dry-run: also render + validate the reel files")
    a = ap.parse_args()

    now = dt.datetime.now(IST)
    hist = load_json(HIST, {})
    hist.setdefault("note", "Per-slot, per-platform social reel history. status=posted means never post again.")
    hist.setdefault("items", {})
    items = hist["items"]
    log(f"now {now:%Y-%m-%d %H:%M} IST, mode={'LIVE' if a.live else 'dry-run'}")

    import make_reel_with_music as mrw
    for date, brand, slot, slot_t, item in latest_due_slots(now):
        if a.brand and brand != a.brand:
            continue
        if slot_t < REELS_START_IST:
            log(f"{brand} latest due slot {date} {slot} is before {REELS_START_IST:%Y-%m-%d %H:%M} IST; not posting (no backfill)")
            continue
        todo = []
        for p in PLATFORMS:
            k = f"{date}|{brand}|{slot}|{p}"
            rec = items.get(k, {})
            if rec.get("status") == "posted":
                continue
            if not configured(p, brand):
                if not a.live:
                    log(f"DRY {k}: would skip (credentials not set)")
                continue
            if rec.get("attempts", 0) >= MAX_ATTEMPTS:
                log(f"GIVE UP {k}: {rec.get('attempts')} failed attempts")
                continue
            if rec.get("last_attempt"):
                try:
                    if now - dt.datetime.fromisoformat(rec["last_attempt"]) < dt.timedelta(minutes=RETRY_AFTER_MIN):
                        continue
                except Exception:
                    pass
            todo.append(p)
        if not todo:
            log(f"{brand} {date} {slot}: nothing to post (already posted or not configured)")
            continue
        try:
            folder = yr.ensure_carousel(item, brand, date) if a.live else yr.slot_dir(item, brand, date)
            if folder is None:
                log(f"{brand} {date} {slot}: carousel folder not found")
                continue
        except Exception as ex:
            log(f"{brand} {date} {slot}: carousel error {redact(repr(ex))}")
            continue
        video = yr.reel_path(date, brand, slot)
        if a.live or a.render_check or not video.exists():
            try:
                video = yr.render_reel(folder, date, brand, slot)
            except Exception as ex:
                log(f"{brand} {date} {slot}: reel render error {redact(repr(ex))}")
                continue
        info = mrw.verify(video) if video.exists() else {"ok": False}
        if not info.get("ok"):
            log(f"{brand} {date} {slot}: reel invalid {info}")
            continue
        log(f"{brand} {date} {slot}: reel {video.relative_to(ROOT)} {info['video']} audio={info['audio']} "
            f"{info['duration']}s {video.stat().st_size // 1024} KB; platforms: {','.join(todo)}")
        if not a.live:
            for p in todo:
                cap_p = {"facebook_reel": "facebook", "instagram_reel": "instagram", "threads_video": "threads"}[p]
                log(f"DRY {date}|{brand}|{slot}|{p}: would post; caption {len(reel_caption(folder, brand, cap_p))} chars")
            continue

        url = None
        if any(p in todo for p in ("instagram_reel", "threads_video")) or env("GITHUB_REPOSITORY"):
            # also pushes the history file so a posted record survives even if the job dies later
            url = ensure_public_video(video, [HIST])
            log(f"{brand} {date} {slot}: public video URL {url}")
        since = (slot_t - dt.timedelta(minutes=5)).astimezone(dt.timezone.utc)
        for p in todo:
            k = f"{date}|{brand}|{slot}|{p}"
            rec = items.get(k, {})
            # always check the platform first: protects against a lost history commit (e.g. cancelled run)
            found = FINDERS[p](brand, since)
            if found:
                    items[k] = {"status": "posted", "id": found, "source": "found_existing_on_platform",
                                "recorded_at": now.isoformat()}
                    save_hist(hist)
                    log(f"SKIP {k}: already on platform {found}")
                    continue
            items[k] = {**rec, "status": "in_progress", "attempts": rec.get("attempts", 0) + 1,
                        "last_attempt": now.isoformat()}
            save_hist(hist)
            cap_p = {"facebook_reel": "facebook", "instagram_reel": "instagram", "threads_video": "threads"}[p]
            caption = reel_caption(folder, brand, cap_p)
            try:
                if p == "facebook_reel":
                    res = post_facebook_reel(brand, video, caption)
                elif p == "instagram_reel":
                    res = post_instagram_reel(brand, video, caption, url)
                else:
                    res = post_threads_video(brand, video, caption, url)
            except Exception as ex:
                res = {"status": "error", "detail": redact(repr(ex))}
            items[k] = {**items[k], **res, "recorded_at": dt.datetime.now(IST).isoformat()}
            save_hist(hist)
            if env("GITHUB_REPOSITORY"):
                ensure_public_video(video, [HIST])
            log(f"{'POSTED' if res.get('status') == 'posted' else 'ERROR'} {k}: {redact(json.dumps(res, ensure_ascii=False))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
