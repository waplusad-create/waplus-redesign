#!/usr/bin/env python3
"""와플러스 무료 샘플 오디오북 — TTS 생성 + 마스터링 (2026-12-02)

edge-tts로 문단별 음성을 만들고, numpy로 문장 간 공백과 구간 노이즈를 정리한 뒤
ffmpeg로 loudnorm(-16 LUFS) + 페이드 + MP3 192k 인코딩.
"""
import asyncio, subprocess, os, sys, re, wave
import numpy as np
import edge_tts, imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
SR = 44100
os.makedirs("_work", exist_ok=True)

VOICE = sys.argv[1] if len(sys.argv) > 1 else "ko-KR-InJoonNeural"
RATE = sys.argv[2] if len(sys.argv) > 2 else "-4%"
TAG = sys.argv[3] if len(sys.argv) > 3 else "injoon"
FINAL = "waplus-beauty-marketing-sample.mp3" if TAG == "main" else f"waplus-beauty-marketing-sample-{TAG}.mp3"

text = open("script-tts.txt").read().strip()
segs = [s.strip() for s in re.split(r"\n\s*\n", text) if s.strip()]

# 1) TTS
async def gen():
    for i, s in enumerate(segs, 1):
        out = f"_work/{TAG}_seg{i:02d}.mp3"
        if os.path.exists(out) and os.path.getsize(out) > 1000:
            continue
        await edge_tts.Communicate(s, VOICE, rate=RATE, volume="+0%").save(out)
asyncio.run(gen())

# 2) decode
def load(mp3):
    wav = mp3.replace(".mp3", ".wav")
    subprocess.run([FFMPEG, "-y", "-i", mp3, "-ar", str(SR), "-ac", "1", wav],
                   check=True, capture_output=True)
    w = wave.open(wav); n = w.getnframes()
    a = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
    w.close()
    return a

def db_env(a, win=0.02):
    w = int(SR * win)
    k = len(a) // w
    r = np.sqrt((a[:k*w].reshape(k, w) ** 2).mean(axis=1) + 1e-12)
    return 20 * np.log10(r), win

TH = -42.0          # silence threshold (dBFS)
PAUSE_TARGET = 0.55 # sentence pause after tightening
PAUSE_KEEP = 0.50   # internal pauses shorter than this are left alone
PARA_GAP = 0.85
LEAD = 0.70
TAIL_TAIL = 1.40

def clean(a):
    """trim edges, shorten long internal pauses, zero the silent floor"""
    db, win = db_env(a)
    voiced = db > TH
    # leading / trailing trim
    idx = np.where(voiced)[0]
    if len(idx) == 0:
        return a
    s = max(0, int((idx[0] * win - 0.06) * SR))
    e = min(len(a), int(((idx[-1] + 1) * win + 0.10) * SR))
    a = a[s:e].copy()
    db, win = db_env(a)
    voiced = db > TH
    out = []; pos = 0
    runs = []
    cur = voiced[0]; st = 0
    for i in range(1, len(voiced)):
        if voiced[i] != cur:
            runs.append((cur, st, i)); cur = voiced[i]; st = i
    runs.append((cur, st, len(voiced)))
    for v, st, en in runs:
        a0, a1 = st * win, min(len(a) / SR, en * win)
        if v:
            chunk = a[int(a0*SR):int(a1*SR)].copy()
            # 6 ms micro-fades at speech edges (they sit below the threshold)
            f = min(int(0.006 * SR), len(chunk) // 4)
            if f > 1:
                r = np.linspace(0, 1, f, dtype=np.float32)
                chunk[:f] *= r
                chunk[-f:] *= r[::-1]
            out.append(chunk)
        else:
            dur = a1 - a0
            if dur >= PAUSE_KEEP:
                out.append(np.zeros(int(PAUSE_TARGET * SR), dtype=np.float32))
    return np.concatenate(out) if out else a

pieces = []
pieces.append(np.zeros(int(LEAD * SR), dtype=np.float32))
for i, mp3 in enumerate(sorted(f"_work/{TAG}_seg{i:02d}.mp3" for i in range(1, len(segs) + 1))):
    a = clean(load(mp3))
    pieces.append(a)
    print(f"seg{i+1}: {len(a)/SR:.2f}s clean")
    if i < len(segs) - 1:
        pieces.append(np.zeros(int(PARA_GAP * SR), dtype=np.float32))
pieces.append(np.zeros(int(TAIL_TAIL * SR), dtype=np.float32))
mix = np.concatenate(pieces)

# 3) fades
fin = int(0.6 * SR); fout = int(1.5 * SR)
mix[:fin] *= np.linspace(0, 1, fin, dtype=np.float32) ** 1.5
mix[-fout:] *= (np.linspace(0, 1, fout, dtype=np.float32)[::-1]) ** 1.2

wav_out = f"_work/{TAG}_mix.wav"
w = wave.open(wav_out, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
w.writeframes((np.clip(mix, -1, 1) * 32767).astype(np.int16).tobytes()); w.close()
print("mix duration", round(len(mix)/SR, 2), "s")

subprocess.run([FFMPEG, "-y", "-i", wav_out,
                "-af", "loudnorm=I=-16:TP=-1.5:LRA=9",
                "-ar", str(SR), "-ac", "1", "-c:a", "libmp3lame", "-b:a", "192k",
                "-metadata", "title=AI 시대, 승리하는 뷰티 마케팅 전략 — 무료 샘플 오디오북",
                "-metadata", "artist=와플러스 손재형 대표 (WAPLUS)",
                "-metadata", "album=WAPLUS AUDIOBOOK SAMPLE",
                "-metadata", "genre=Speech",
                "-metadata", "comment=waplus.co.kr 무료 샘플 오디오북",
                FINAL], check=True, capture_output=True)
print("final:", FINAL)
