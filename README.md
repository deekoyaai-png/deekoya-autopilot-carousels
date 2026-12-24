# DEEKOYA AI + AI by Arjun Dayaveer — Autopilot Carousel Engine

Roz **20 carousel posts** apne aap:

| Brand | Posts / day | Template | Slots (IST) |
|---|---|---|---|
| **DEEKOYA AI Official** | 10 | `templates/deekoya_black_lime.html` (black + lime, asli DEEKOYA shield logo) | 08:00, 10:00, 12:00, 14:00, 16:00, 17:30, 19:00, 20:30, 21:30, 23:00 |
| **AI by Arjun Dayaveer** | 10 (**alag topics**) | `templates/arjun_blue_gold.html` (blue + gold, asli Arjun logo) | 08:30, 10:30, 12:30, 14:30, 16:30, 18:30, 19:30, 21:00, 22:00, 23:30 |

* Har carousel **3:4 = 1080×1440**, 10 slides: Slide 1 hook cover + real visual, Slides 2–9 Hinglish breakdown, Slide 10 brand CTA (follow + `deekoyaai.in` + `shop.deekoyaai.in`).
* Topics **sirf https://deekoyaai.in se** (Posts, News, Updates, Blog, Research papers, Tools/Trending/New tools).
* **Zero Grok Bot credits.** Sab kuch free GitHub Actions (ya aapke laptop) par chalta hai. Copy ke liye Google Gemini **free tier** (`GOOGLE_AI_STUDIO_API_KEY`) use hota hai; key na ho ya Gemini down ho to built-in extractive writer sirf source ke sentences use karta hai.
* Images **asli** hoti hain: original source / official page ke og:image aur article images, research papers ke arXiv PDF pages, aur fallback me live source page ka screenshot. Koi AI-generated image nahi.

## Accounts

| Brand | Instagram | Threads | YouTube | Facebook | X |
|---|---|---|---|---|---|
| DEEKOYA AI | **@deekoya_ai** (main) | **@deekoya_ai** (main) | @deekoyaai.official | Deekoya AI Academy | @deekoyaai |
| AI by Arjun Dayaveer | @ai_by_arjun_dayaveer | @ai_by_arjun_dayaveer | @AI_by_Arjun_Dayaveer | AI by Arjun Dayaveer | @AI_Arjun_D |

## Files

| File | Kaam |
|---|---|
| `fetch_deekoya.py` | deekoyaai.in ke RSS + updates + research + trending/new tools se topics lata hai, recency + trending signals (kitne outlets ne same story chalayi, homepage/updates placement, launch keywords) se score karta hai, `state/posted_history.json` se purane topics hataata hai, aur 20 **alag** topics chunta hai (10 + 10). Output: `state/daily_plan_<date>.json`. |
| `generate_carousel.py` | Har topic ka text + asli images collect karta hai, 10-slide Hinglish copy + SEO title/caption/hashtags banata hai (numbers source se verify hote hain), brand template me 1080×1440 PNG render karta hai. Output: `output/<date>/<brand>/<HHMM>_<slug>/` (`slide_01..10.png`, `grid.jpg`, `caption.json`). |
| `publish_social.py` | Facebook Page, Instagram carousel, Threads carousel, Pinterest, Telegram album, X (pehle 4 slides) ke official APIs. Token na ho to platform skip hota hai. Har carousel `output/ready_to_upload/<date>/<brand>/<HHMM>/` me `caption.txt` ke saath copy hota hai (manual upload ke liye). Default **dry-run**; post karne ke liye `--live`. |
| `schedule_config.json` | Dono brands ke 10-10 IST slots (+ UTC), handles, platforms. |
| `.github/workflows/autopilot_carousels.yml` | GitHub Actions cron: 06:30 IST plan+render, phir har slot par publish. |

## Option A — GitHub Actions (free, recommended)

1. GitHub par ek **public** repository banayein (public repo me Actions minutes free hain, aur `raw.githubusercontent.com` se Instagram/Threads ko public image URL mil jaata hai).
2. Is folder ka content repo me push karein:
   ```bash
   cd autopilot_carousels
   git init && git add . && git commit -m "autopilot carousels"
   git branch -M main
   git remote add origin https://github.com/<username>/<repo>.git
   git push -u origin main
   ```
3. Repo → **Settings → Secrets and variables → Actions → New repository secret** me ye secrets daalein (jitne accounts API se chalane hain):

| Secret | Kis liye |
|---|---|
| `GOOGLE_AI_STUDIO_API_KEY` | Gemini free tier se behtar Hinglish copy (optional; na ho to extractive writer) |
| `FB_PAGE_ID_DEEKOYA`, `FB_PAGE_TOKEN_DEEKOYA` | DEEKOYA Facebook Page |
| `FB_PAGE_ID_ARJUN`, `FB_PAGE_TOKEN_ARJUN` | AI by Arjun Dayaveer Facebook Page |
| `IG_USER_ID_DEEKOYA`, `IG_ACCESS_TOKEN_DEEKOYA` | **DEEKOYA AI Instagram @deekoya_ai** (Instagram professional account jo Facebook Page se linked ho; Meta Graph API) |
| `IG_USER_ID_ARJUN`, `IG_ACCESS_TOKEN_ARJUN` | AI by Arjun Dayaveer Instagram |
| `THREADS_USER_ID_DEEKOYA`, `THREADS_ACCESS_TOKEN_DEEKOYA` | **DEEKOYA AI Threads @deekoya_ai** (Threads API) |
| `THREADS_USER_ID_ARJUN`, `THREADS_ACCESS_TOKEN_ARJUN` | AI by Arjun Dayaveer Threads |
| `PINTEREST_TOKEN_*`, `PINTEREST_BOARD_ID_*` | Pinterest |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID_*` | Telegram channel |
| `X_API_KEY_*`, `X_API_SECRET_*`, `X_ACCESS_TOKEN_*`, `X_ACCESS_SECRET_*` | X (OAuth 1.0a, write access) |
| `PUBLIC_BASE_URL` | optional: slides ki public URL ka base (warna public repo ka raw URL use hota hai) |

`*` = `DEEKOYA` ya `ARJUN`.

4. Repo → **Actions** tab → workflow enable karein. **Run workflow** se pehle `dry-run` chala kar check karein.
5. Uske baad roz 06:30 IST par plan banta hai aur har slot par post hota hai. GitHub scheduled runs kabhi-kabhi 5–30 minute late shuru hote hain.

> Zaroori: Instagram aur Threads API ko images **public HTTPS URL** par chahiye. Isliye repo public rakhein, ya `PUBLIC_BASE_URL` set karein. Facebook, Pinterest, Telegram aur X direct file upload karte hain.

## Option B — Apna laptop (Windows)

1. Python 3.11+ install karein (python.org, "Add to PATH" tick karein).
2. Command Prompt me:
   ```bat
   cd autopilot_carousels
   pip install -r requirements.txt
   python -m playwright install chromium
   ```
3. Tokens environment variables me set karein (Windows: `setx FB_PAGE_TOKEN_DEEKOYA "..."` etc.), ya bina tokens ke sirf `ready_to_upload` folders banayein.
4. Roz ka plan + render:
   ```bat
   python fetch_deekoya.py
   python generate_carousel.py
   ```
5. Ek slot publish (dry-run / live):
   ```bat
   python publish_social.py --brand deekoya --slot 1
   python publish_social.py --due --live
   ```
6. **Task Scheduler** me har slot ke liye task banayein (IST): 06:30 par plan+render, aur har slot time par `python publish_social.py --due --live`.
   Laptop us waqt ON rehna chahiye.

Linux/mac laptop par cron:
```cron
0 1 * * *   cd /path/autopilot_carousels && python3 fetch_deekoya.py && python3 generate_carousel.py
30 2,4,6,8,10 * * * cd /path/autopilot_carousels && python3 publish_social.py --due --live
0 3,5,7,9,11,13,14,18 * * * cd /path/autopilot_carousels && python3 publish_social.py --due --live
0 12,15,16 * * * cd /path/autopilot_carousels && python3 publish_social.py --due --live
30 13,15,16,17 * * * cd /path/autopilot_carousels && python3 publish_social.py --due --live
```
(cron UTC me hai; laptop ka cron local time use karta hai, isliye IST laptop par IST times likhein.)

## Ek topic ka sample manually banana

```bash
python generate_carousel.py --url https://deekoyaai.in/posts/<slug> --brand arjun
```

## Notes

* Duplicate protection: post hone ke baad topic `state/posted_history.json` me jaata hai (45 din tak dobara nahi aata). Dono brands ke topics ek din me kabhi same nahi hote.
* Fact safety: LLM copy me aisa koi number ho jo source text me nahi hai, to wo copy reject hokar extractive copy use hoti hai. Phir bhi pehle kuch din output check kar lena achha hai.
* X ek post me max 4 images deta hai, isliye X par pehle 4 slides jaati hain.

## YouTube Shorts autopilot (music sliding reels) - added 24 Dec 2026

`publish_youtube_reels.py` renders each due slot's sliding-animation reel with original background music
(`reel_tools/`, needs `ffmpeg` + `numpy`) and uploads it as a public YouTube Short.

* Fixed routing: DEEKOYA slots (08:00 ... 23:00 IST) go to **both** DEEKOYA AI Official and the main channel Deekoya Ai.
  Arjun slots (08:30 ... 23:30 IST) go only to AI by Arjun Dayaveer. The channel of each refresh token is checked before upload.
* Catch-up: the workflow also runs every 20 minutes (`7,27,47 * * * *`). Each run publishes every slot whose IST time
  has passed today and is not yet recorded in `state/youtube_shorts_history.json` (max 8 uploads per run).
  Yesterday's slots are also caught up during 00:00-03:00 IST. GitHub scheduled runs were starting 4-7 hours late on
  23-24 Dec 2026, so exact slot crons alone are not reliable; catch-up makes late runs still post the right slots, once.
* Duplicate protection: history file per date|brand|slot|channel, plus a check of the channel's recent uploads for the same title.
  The Shorts uploaded by hand on 24 Dec (DEEKOYA 08:00 and 10:00 on both channels, Arjun 08:30) are pre-recorded there.
* Title/description come from the carousel `caption.json`; the description always has https://deekoyaai.in,
  https://shop.deekoyaai.in and #Shorts.
* Telegram: the slot reel is also sent as a video to the brand Telegram channel when the brand bot can post
  (DEEKOYA: `TELEGRAM_BOT_TOKEN_DEEKOYA_OFFICIAL`, Arjun: `TELEGRAM_BOT_TOKEN_ARJUN`, fallback `TELEGRAM_BOT_TOKEN`).
  `publish_social.py` uses the same brand bot choice for carousel albums.
* `fetch_deekoya.py` no longer replaces a plan that already exists for the day (use `--force` to rebuild).
* GitHub secrets used: `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN_DEEKOYA_OFFICIAL`,
  `YT_REFRESH_TOKEN_DEEKOYA_MAIN`, `YT_REFRESH_TOKEN_ARJUN`.
* Note: the Google OAuth app is in Testing mode, so its refresh tokens expire 7 days after they were issued.
  Publishing the app (Audience -> Publish app) is needed for long-term autopilot.
* Dry run: `python publish_youtube_reels.py` (no upload). Live: `python publish_youtube_reels.py --live`.
