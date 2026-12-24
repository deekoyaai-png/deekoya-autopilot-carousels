#!/usr/bin/env python3
"""Sliding-animation vertical reel (1080x1920, uncropped 3:4 slides) WITH original background music.

Usage:
  # one carousel folder (slide_01.png ... slide_10.png)
  python3 make_reel_with_music.py --carousel <folder> --brand deekoya|arjun --out <file_reel_music.mp4>

  # add music to an already rendered silent reel (video is stream-copied, unchanged)
  python3 make_reel_with_music.py --video <silent_reel.mp4> --brand arjun --out <file_reel_music.mp4>

  # a whole day: <day>/deekoya/<slot>_*/ and <day>/arjun/<slot>_*/
  python3 make_reel_with_music.py --day /workspace/social/carousels/dec24

Options: --style deekoya|arjun|neutral (default: brand), --seed-rotate N (vary bed per slot), --keep-silent
Music is synthesised on the box by make_tech_music.py (no samples, no copyrighted songs), ~-14 LUFS, AAC 192k.
"""
import argparse, json, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_sliding_reel as msr
import make_tech_music as mtm

def probe(path):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=codec_type,codec_name,width,height:format=duration", "-of", "json", str(path)],
                       capture_output=True, text=True, check=True)
    return json.loads(p.stdout)

def duration(path):
    return float(probe(path)["format"]["duration"])

def loudness(path):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "ebur128=peak=true", "-f", "null", "-"],
                       capture_output=True, text=True)
    I = None; peak = None
    for line in p.stderr.splitlines():
        s = line.strip()
        if s.startswith("I:") and "LUFS" in s:
            I = float(s.split()[1])
        if s.startswith("Peak:") and "dBFS" in s:
            peak = float(s.split()[1])
    return I, peak

def add_music(video: Path, out: Path, style: str, bed_cache: Path | None = None):
    dur = duration(video)
    with tempfile.TemporaryDirectory() as td:
        bed = Path(td) / "bed.wav"
        if bed_cache and bed_cache.exists() and abs(duration(bed_cache) - dur) < 0.05:
            bed = bed_cache
        else:
            mtm.make_bed(style, dur, bed)
            if bed_cache:
                bed_cache.parent.mkdir(parents=True, exist_ok=True)
                bed_cache.write_bytes(bed.read_bytes())
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-i", str(bed),
                        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                        "-af", f"apad,atrim=0:{dur:.3f},afade=t=out:st={max(dur-1.5,0):.3f}:d=1.5",
                        "-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                        "-t", f"{dur:.3f}", "-movflags", "+faststart", str(out)], check=True)
    return out

def render_carousel(folder: Path, out: Path, style: str, keep_silent=False):
    silent = out.with_name(out.name.replace("_reel_music.mp4", "_reel.mp4"))
    if silent == out:
        silent = out.with_name(out.stem + "_silent.mp4")
    if not (silent.exists() and _valid(silent)):
        msr.render(folder, silent)
    add_music(silent, out, style, HERE / "beds" / f"tech_bed_{style}.wav")
    if not keep_silent and silent.name.endswith("_silent.mp4"):
        silent.unlink(missing_ok=True)
    return out

def _valid(p: Path):
    try:
        probe(p); return True
    except Exception:
        return False

def verify(p: Path):
    info = probe(p)
    v = [s for s in info["streams"] if s["codec_type"] == "video"]
    a = [s for s in info["streams"] if s["codec_type"] == "audio"]
    I, pk = loudness(p) if a else (None, None)
    return dict(file=str(p), video=f'{v[0]["codec_name"]} {v[0]["width"]}x{v[0]["height"]}' if v else None,
                audio=a[0]["codec_name"] if a else None, duration=round(float(info["format"]["duration"]), 2),
                lufs=I, peak_dbfs=pk, ok=bool(v and a and v[0]["width"] == 1080 and v[0]["height"] == 1920))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--carousel"); ap.add_argument("--video"); ap.add_argument("--day")
    ap.add_argument("--brand", choices=["deekoya", "arjun"]); ap.add_argument("--style", choices=list(mtm.STYLES))
    ap.add_argument("--out"); ap.add_argument("--keep-silent", action="store_true")
    a = ap.parse_args()
    results = []
    if a.day:
        day = Path(a.day)
        for brand in ("deekoya", "arjun"):
            for folder in sorted((day / brand).glob("*_*")):
                if not folder.is_dir() or not list(folder.glob("slide_*.png")):
                    continue
                slot = folder.name.split("_")[0]
                out = day / "reels" / brand / f"{slot}_{brand}_reel_music.mp4"
                if out.exists() and _valid(out) and verify(out)["ok"]:
                    results.append(verify(out)); continue
                render_carousel(folder, out, brand, keep_silent=True)
                results.append(verify(out)); print(json.dumps(results[-1]), flush=True)
    else:
        style = a.style or a.brand or "neutral"
        out = Path(a.out)
        if a.video:
            add_music(Path(a.video), out, style, HERE / "beds" / f"tech_bed_{style}.wav")
        else:
            render_carousel(Path(a.carousel), out, style, keep_silent=a.keep_silent)
        results.append(verify(out)); print(json.dumps(results[-1]))
    bad = [r for r in results if not r["ok"]]
    if a.day:
        print(f"{len(results)} reels, {len(bad)} failed")
    return 1 if bad else 0

if __name__ == "__main__":
    sys.exit(main())
