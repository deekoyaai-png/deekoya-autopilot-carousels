#!/usr/bin/env python3
"""Original instrumental upbeat tech/electronic beds for sliding carousel reels.
Pure numpy synthesis (adapted from /workspace/up_motion/audio.py). No samples, no copyrighted songs.

Styles:
  deekoya  - driving 124 BPM minor-key tech house (lime/black brand: punchy, energetic)
  arjun    - bright 120 BPM uplifting electronic (blue/gold brand: open, optimistic)
  neutral  - 122 BPM synthwave-style pulse, usable for either brand

Usage:
  python3 make_tech_music.py --style deekoya --duration 30.5 --out bed.wav
  python3 make_tech_music.py --all --duration 30.5 --outdir beds/
Output WAV is stereo 48 kHz, faded in/out, loudness-normalised to about -14 LUFS (two-pass ffmpeg loudnorm).
"""
import argparse, json, subprocess, wave
from pathlib import Path
import numpy as np

SR = 48000

STYLES = {
    # bpm, progression (semitone offsets from root), root Hz, chord type, seed, lead pattern
    "deekoya": dict(bpm=124, root=55.00, prog=[0, 0, -4, -2], minor=True, seed=11, lead="arp16", bright=2600),
    "arjun":   dict(bpm=120, root=65.41, prog=[0, -3, -5, -1], minor=False, seed=23, lead="arp8", bright=3400),
    "neutral": dict(bpm=122, root=58.27, prog=[0, 5, 3, -2], minor=True, seed=37, lead="arp16", bright=3000),
}

def midi(root_hz, semis):
    return root_hz * 2 ** (semis / 12)

def lp_fft(x, fc, order=4):
    X = np.fft.rfft(x); f = np.fft.rfftfreq(len(x), 1 / SR)
    X /= (1 + (f / fc) ** order) ** 0.5
    return np.fft.irfft(X, len(x))

def hp_fft(x, fc, order=4):
    X = np.fft.rfft(x); f = np.fft.rfftfreq(len(x), 1 / SR)
    X *= 1 / (1 + (fc / np.maximum(f, 1)) ** order) ** 0.5
    return np.fft.irfft(X, len(x))

def saw(n, f, ph=0.0):
    t = np.arange(n) / SR
    return 2 * ((t * f + ph) % 1) - 1

def synth(style: str, dur: float):
    cfg = STYLES[style]
    bpm = cfg["bpm"]; beat = 60 / bpm; bar = 4 * beat
    N = int(round(SR * dur)); t = np.arange(N) / SR
    rng = np.random.default_rng(cfg["seed"])
    noise = rng.standard_normal(N)

    def place(buf, start, sig):
        i = int(round(start * SR))
        if i >= N or i + len(sig) <= 0: return
        if i < 0: sig = sig[-i:]; i = 0
        n = min(len(sig), N - i)
        buf[i:i + n] += sig[:n]

    def chord_at(time):
        idx = int(time // bar) % len(cfg["prog"])
        return cfg["prog"][idx]

    third = 3 if cfg["minor"] else 4

    # ---- pad
    pad = np.zeros(N)
    nb = int(np.ceil(dur / bar)) + 1
    for k in range(nb):
        a = k * bar; r = cfg["prog"][k % 4]
        n = int((bar + 0.4) * SR); x = np.arange(n) / SR
        e = np.minimum(1, x / 0.25) * np.clip((bar + 0.4 - x) / 0.5, 0, 1)
        seg = np.zeros(n)
        for s in (0, third, 7, 12):
            f = midi(cfg["root"] * 4, r + s)
            seg += saw(n, f * 0.996) + saw(n, f * 1.004)
        place(pad, a, seg * e / 8)
    pad = lp_fft(pad, cfg["bright"] * 0.55) * 0.22

    # ---- kick (four on the floor)
    kick = np.zeros(N)
    n = int(0.32 * SR); x = np.arange(n) / SR
    f = 48 + 110 * np.exp(-x * 38); ph = np.cumsum(2 * np.pi * f / SR)
    k_sig = np.sin(ph) * np.exp(-x * 8.5)
    for bt in np.arange(0, dur, beat):
        place(kick, bt, k_sig * 0.9)

    # ---- sidechain-ish pump envelope for bass/pad
    pump = np.ones(N)
    for bt in np.arange(0, dur, beat):
        i = int(bt * SR); n2 = min(int(beat * SR), N - i); x = np.arange(n2) / SR
        pump[i:i + n2] = 0.35 + 0.65 * (1 - np.exp(-x * 14))
    pad *= pump

    # ---- bass: offbeat 8ths (tech feel)
    bass = np.zeros(N)
    n = int(beat * 0.45 * SR); x = np.arange(n) / SR
    for bt in np.arange(beat / 2, dur, beat):
        r = chord_at(bt)
        f = midi(cfg["root"] * 2, r)
        sig = (np.sin(2 * np.pi * f * x) + 0.35 * saw(n, f)) * np.exp(-x * 6)
        place(bass, bt, sig * 0.42)
    bass = lp_fft(bass, 900) * pump

    # ---- hats
    hat = np.zeros(N); hn = hp_fft(noise, 7500)
    n = int(0.05 * SR); x = np.arange(n) / SR
    for j, bt in enumerate(np.arange(beat / 2, dur, beat)):
        i = int(bt * SR); seg = hn[i:i + n]; place(hat, bt, seg * np.exp(-x[:len(seg)] * 70) * 0.30)
    n = int(0.03 * SR); x = np.arange(n) / SR
    for bt in np.arange(beat / 4, dur, beat / 2):  # 16th shakers, quiet
        i = int(bt * SR); seg = hn[i:i + n]; place(hat, bt, seg * np.exp(-x[:len(seg)] * 110) * 0.08)
    # clap on 2 and 4
    clap = np.zeros(N); cn = hp_fft(lp_fft(noise, 3500), 900)
    n = int(0.16 * SR); x = np.arange(n) / SR
    for bt in np.arange(beat, dur, 2 * beat):
        i = int(bt * SR); seg = cn[i:i + n]; place(clap, bt, seg * np.exp(-x[:len(seg)] * 28) * 0.35)

    # ---- lead arpeggio
    lead = np.zeros(N)
    step = beat / 4 if cfg["lead"] == "arp16" else beat / 2
    notes_cycle = [0, third, 7, 12, 7, third, 12, 7 + 12] if cfg["lead"] == "arp16" else [12, 7 + 12, 12 + third, 7 + 12]
    n = int(step * 0.9 * SR); x = np.arange(n) / SR
    start_lead = bar  # lead enters after first bar
    for j, bt in enumerate(np.arange(start_lead, dur, step)):
        r = chord_at(bt)
        f = midi(cfg["root"] * 8, r + notes_cycle[j % len(notes_cycle)])
        sig = (saw(n, f) * 0.5 + np.sin(2 * np.pi * f * x) * 0.5) * np.exp(-x * (9 if cfg["lead"] == "arp16" else 5))
        place(lead, bt, sig * 0.11)
    lead = lp_fft(lead, cfg["bright"])

    # ---- riser into the lead entry + soft whooshes on each bar (matches slide changes loosely)
    riser = np.zeros(N)
    i1 = int(bar * SR)
    if i1 < N:
        fr = np.linspace(300, 5000, i1)
        seg = noise[:i1].copy()
        # simple time-varying lowpass via chunking
        out = np.zeros(i1); chunks = 40; cs = i1 // chunks
        for c in range(chunks):
            s0, s1 = c * cs, (c + 1) * cs if c < chunks - 1 else i1
            out[s0:s1] = lp_fft(seg, fr[(s0 + s1) // 2])[s0:s1]
        riser[:i1] = out * (np.arange(i1) / i1) ** 2 * 0.35

    mix = pad + kick * 0.75 + bass * 0.9 + hat * 0.8 + clap * 0.7 + lead + riser

    # ---- stereo: small Haas offset on lead/pad for width
    d = int(0.011 * SR)
    L = mix + 0.18 * np.roll(lead + pad, d)
    R = mix + 0.18 * np.roll(lead + pad, -d)
    st = np.stack([L, R], 1)

    # ---- fades
    fi, fo = 0.6, 2.0
    fade = np.clip(t / fi, 0, 1) * np.clip((dur - t) / fo, 0, 1)
    fade = fade ** 0.8
    st *= fade[:, None]
    st = np.tanh(st * 1.1) / np.tanh(1.1)
    st /= max(np.abs(st).max(), 1e-9) / 0.9
    return st

def write_wav(path, st):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((np.clip(st, -1, 1) * 32767).astype("<i2").tobytes())

def measure(path):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af",
                        "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True)
    txt = p.stderr; j = txt[txt.rfind("{"):txt.rfind("}") + 1]
    return json.loads(j)

def normalize(src, dst, target=-14.0):
    m = measure(src)
    af = (f"loudnorm=I={target}:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true,"
          f"aresample={SR}")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-af", af, "-ar", str(SR), "-c:a", "pcm_s16le", str(dst)], check=True)
    return measure(dst)

def make_bed(style, dur, out):
    out = Path(out); out.parent.mkdir(parents=True, exist_ok=True)
    raw = out.with_suffix(".raw.wav")
    write_wav(raw, synth(style, dur))
    info = normalize(raw, out)
    raw.unlink()
    return info

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--style", choices=list(STYLES), default="neutral")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--duration", type=float, default=30.5)
    ap.add_argument("--out")
    ap.add_argument("--outdir", default=".")
    a = ap.parse_args()
    if a.all:
        for s in STYLES:
            info = make_bed(s, a.duration, Path(a.outdir) / f"tech_bed_{s}.wav")
            print(s, "LUFS", info["input_i"], "TP", info["input_tp"])
    else:
        info = make_bed(a.style, a.duration, a.out or f"tech_bed_{a.style}.wav")
        print(a.style, "LUFS", info["input_i"], "TP", info["input_tp"])
