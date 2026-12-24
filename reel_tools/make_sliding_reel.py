#!/usr/bin/env python3
"""Sliding-animation vertical reel from a 10-slide 3:4 carousel. No crop: each slide is fit whole on 1080x1920 black."""
import subprocess, sys
from pathlib import Path

W, H, FPS = 1080, 1920, 30
HOLD = 3.0      # seconds each slide is fully on screen
TRANS = 0.6     # slide transition duration

def render(src: Path, dst: Path):
    slides = sorted(src.glob("slide_*.png"))
    if not slides:
        raise SystemExit(f"no slides in {src}")
    n = len(slides)
    clip = HOLD + TRANS
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for i, s in enumerate(slides):
        dur = clip if i < n - 1 else HOLD + 0.5
        cmd += ["-loop", "1", "-framerate", str(FPS), "-t", f"{dur}", "-i", str(s)]
    fc = []
    for i in range(n):
        fc.append(f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos,"
                  f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={FPS},format=yuv420p,settb=AVTB[v{i}]")
    prev = "v0"
    for i in range(1, n):
        out = f"x{i}"
        off = i * HOLD
        fc.append(f"[{prev}][v{i}]xfade=transition=slideleft:duration={TRANS}:offset={off:.3f}[{out}]")
        prev = out
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd += ["-filter_complex", ";".join(fc), "-map", f"[{prev}]", "-r", str(FPS),
            "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", "-an", str(dst)]
    subprocess.run(cmd, check=True)
    return n

if __name__ == "__main__":
    render(Path(sys.argv[1]), Path(sys.argv[2]))
