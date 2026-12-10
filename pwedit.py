#!/usr/bin/env python3
"""pwedit - local, free short-form video editor driven by an agent.

  python pwedit.py doctor
  python pwedit.py transcribe IN.mp4 WORK/ [--lang es] [--model small]
  python pwedit.py clips WORK/ [--min 20 --max 60 --top 5]
  python pwedit.py plan IN.mp4 WORK/ [--start S --end E] [--keep-fillers] [--keep-retakes] [--max-pause 0.35]
  python pwedit.py render EDIT.json [--out DIR] [--preview]
  python pwedit.py sheet VIDEO.mp4 OUT.png [--zones tiktok]
  python pwedit.py presets

Needs ffmpeg/ffprobe on PATH, Python 3.9+, numpy, Pillow, faster-whisper (transcribe only),
opencv-python (face reframe only; falls back to centre crop without it).
Everything runs on this computer: no upload, no account, no watermark.
"""
import argparse, json, math, os, re, shutil, subprocess, sys, tempfile
from difflib import SequenceMatcher

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.path.join(HERE, "fonts")
YUNET = os.path.join(HERE, "models", "face_detection_yunet_2023mar.onnx")

# ---------------------------------------------------------------- platforms
# Safe zones are approximate (the apps change their overlays); values are fractions of height.
# cap_y = centre of the caption block, hook_y = centre of the hook title, ui_* = zones the app covers.
PLATFORMS = {
    "tiktok":   dict(w=1080, h=1920, cap_y=0.615, hook_y=0.20, font=1.00, ui_top=0.10, ui_bottom=0.26, ui_right=0.16, label="TikTok"),
    "reels":    dict(w=1080, h=1920, cap_y=0.615, hook_y=0.19, font=1.00, ui_top=0.09, ui_bottom=0.24, ui_right=0.15, label="Instagram Reels"),
    "shorts":   dict(w=1080, h=1920, cap_y=0.60,  hook_y=0.19, font=1.00, ui_top=0.08, ui_bottom=0.27, ui_right=0.15, label="YouTube Shorts"),
    "facebook": dict(w=1080, h=1920, cap_y=0.615, hook_y=0.19, font=1.00, ui_top=0.09, ui_bottom=0.25, ui_right=0.15, label="Facebook Reels"),
    "linkedin": dict(w=1080, h=1350, cap_y=0.80,  hook_y=0.11, font=0.80, ui_top=0.0,  ui_bottom=0.06, ui_right=0.0,  label="LinkedIn 4:5"),
    "square":   dict(w=1080, h=1080, cap_y=0.81,  hook_y=0.12, font=0.75, ui_top=0.0,  ui_bottom=0.06, ui_right=0.0,  label="Square 1:1 (X, Facebook feed, Bluesky)"),
    "youtube":  dict(w=1920, h=1080, cap_y=0.84,  hook_y=0.12, font=0.80, ui_top=0.0,  ui_bottom=0.10, ui_right=0.0,  label="YouTube 16:9"),
}
ALIASES = {"instagram": "reels", "ig": "reels", "yt": "shorts", "youtube_shorts": "shorts", "x": "square",
           "twitter": "square", "bluesky": "square", "mastodon": "square", "threads": "reels", "fb": "facebook"}

# ---------------------------------------------------------------- caption presets
# size = ASS font size at 1080 px width. colours are #RRGGBB. 'hl' = how the spoken word is marked.
PRESETS = {
    "bold":     dict(font="Poppins ExtraBold", file="Poppins-ExtraBold.ttf", size=104, upper=True, color="#FFFFFF",
                     outline=8, outc="#000000", shadow=3, hl="color+pop", hlc="#FFE14D", words=3, chars=16,
                     desc="Heavy white caps, spoken word turns yellow and pops. The classic high-retention look."),
    "box":      dict(font="Poppins ExtraBold", file="Poppins-ExtraBold.ttf", size=96, upper=True, color="#FFFFFF",
                     outline=6, outc="#000000", shadow=0, hl="box", hlc="#7C3AED", words=3, chars=16,
                     desc="Spoken word sits on a rounded colour box (brand colour). Reads well on busy footage."),
    "karaoke":  dict(font="Poppins Bold", file="Poppins-Bold.ttf", size=82, upper=False, color="#FFFFFF",
                     outline=5, outc="#000000", shadow=2, hl="karaoke", hlc="#FFFFFF", dim="#9CA3AF", words=5, chars=24,
                     desc="Sentence case; words light up as they are said, upcoming words stay grey. Calm, podcast style."),
    "neon":     dict(font="Anton", file="Anton-Regular.ttf", size=118, upper=True, color="#FFFFFF",
                     outline=6, outc="#000000", shadow=0, hl="color+glow", hlc="#39FF14", words=3, chars=15,
                     desc="Tall condensed caps, spoken word glows green. Energetic, gaming and fitness."),
    "impact":   dict(font="Anton", file="Anton-Regular.ttf", size=170, upper=True, color="#FFFFFF",
                     outline=9, outc="#000000", shadow=4, hl="pop", hlc="#FFFFFF", words=1, chars=12,
                     desc="One huge word at a time with a punch-in. Fast hooks and short clips."),
    "clean":    dict(font="Poppins Bold", file="Poppins-Bold.ttf", size=66, upper=False, color="#FFFFFF",
                     outline=0, outc="#000000", shadow=0, hl="none", hlc="#FFFFFF", words=7, chars=34, bar="#000000B0",
                     desc="Two-line sentence captions on a soft dark bar. Professional: LinkedIn, B2B, interviews."),
    "headline": dict(font="Bebas Neue", file="BebasNeue-Regular.ttf", size=140, upper=True, color="#FFFFFF",
                     outline=6, outc="#000000", shadow=3, hl="underline", hlc="#FF3B30", words=2, chars=14,
                     desc="Bebas caps with a red bar under the spoken word. Editorial, news, explainers."),
    "mrclean":  dict(font="Archivo Black", file="ArchivoBlack-Regular.ttf", size=94, upper=True, color="#FFFFFF",
                     outline=7, outc="#000000", shadow=3, hl="color+pop", hlc="#22D3EE", words=2, chars=14,
                     desc="Wide black-weight caps, spoken word in cyan. Tech and product demos."),
}
FILLERS = {"um", "umm", "uh", "uhh", "uhm", "erm", "er", "ah", "hmm", "hm", "mm", "mmm", "eh", "ehm", "em", "emm",
           "ehh", "mhm", "ahh", "eeh", "eem", "este...", "o sea..."}
CONNECTORS = {"and", "but", "so", "because", "also", "then", "y", "pero", "entonces", "porque", "además", "o", "e",
              "que", "e", "ou", "mas", "então", "aber", "und", "et", "mais", "donc"}
HOOK_WORDS = {"how", "why", "what", "stop", "never", "nobody", "secret", "mistake", "truth", "you", "your", "best",
              "worst", "biggest", "cómo", "como", "por qué", "porque", "qué", "nadie", "nunca", "deja", "error",
              "secreto", "verdad", "tú", "tu", "mejor", "peor", "si", "if"}


# ---------------------------------------------------------------- helpers
def run(cmd, quiet=True):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        sys.stderr.write("\n".join((r.stderr or "").splitlines()[-25:]) + "\n")
        raise SystemExit(f"command failed: {cmd[0]} (exit {r.returncode})")
    return r.stdout


def probe(path):
    out = json.loads(run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path]))
    v = next((s for s in out["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in out["streams"] if s["codec_type"] == "audio"), None)
    if not v:
        raise SystemExit(f"{path}: no video stream")
    num, den = (v.get("avg_frame_rate") or v.get("r_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 30.0
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(sd["rotation"])
    w, h = int(v["width"]), int(v["height"])
    if abs(rot) in (90, 270):
        w, h = h, w
    return dict(w=w, h=h, fps=round(fps, 3) if 5 < fps < 121 else 30.0, dur=float(out["format"]["duration"]), audio=bool(a))


def hexass(c, alpha=None):
    c = c.lstrip("#")
    r, g, b = c[0:2], c[2:4], c[4:6]
    a = c[6:8] if len(c) == 8 else "00"
    if alpha is not None:
        a = alpha
    else:  # #RRGGBBAA where AA is opacity -> ASS alpha is transparency
        a = f"{255 - int(a, 16):02X}" if len(c) == 8 else "00"
    return f"&H{a}{b}{g}{r}".upper()


def fmt_t(t):
    t = max(0.0, t)
    h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def norm_word(w):
    return re.sub(r"[^\wáéíóúüñçàèìòùâêîôûãõ']", "", w.lower())


def load_audio(path, sr=16000):
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
                         capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.int16).astype("float32") / 32768.0, sr


def rms_db(audio, sr, hop=0.02):
    import numpy as np
    n = int(sr * hop)
    k = len(audio) // n
    if k == 0:
        return np.zeros(1)
    fr = audio[: k * n].reshape(k, n)
    return 20 * np.log10(np.sqrt((fr ** 2).mean(axis=1)) + 1e-6)


# ---------------------------------------------------------------- doctor
def cmd_doctor(_):
    ok = True
    for tool in ("ffmpeg", "ffprobe"):
        p = shutil.which(tool)
        print(f"{tool:16s} {'ok ' + p if p else 'MISSING - install ffmpeg (winget install Gyan.FFmpeg / brew install ffmpeg / apt install ffmpeg)'}")
        ok &= bool(p)
    if shutil.which("ffmpeg"):
        f = run(["ffmpeg", "-hide_banner", "-filters"])
        for flt in ("subtitles", "ass", "sidechaincompress", "loudnorm"):
            have = re.search(rf"\s{flt}\s", f) is not None
            print(f"  filter {flt:18s} {'ok' if have else 'MISSING (needs an ffmpeg build with libass)'}")
            ok &= have
    for mod, why in (("numpy", "required"), ("PIL", "required (pip install pillow)"),
                     ("faster_whisper", "for transcribe (pip install faster-whisper)"),
                     ("cv2", "optional: face-tracked reframe (pip install opencv-python-headless)")):
        try:
            __import__(mod); print(f"{mod:16s} ok")
        except Exception:
            print(f"{mod:16s} missing - {why}")
            if why == "required" or why.startswith("required"):
                ok = False
    print(f"fonts            {len([f for f in os.listdir(FONTS) if f.endswith('.ttf')])} bundled (SIL OFL)")
    print(f"face model       {'ok' if os.path.exists(YUNET) else 'missing (centre crop will be used)'}")
    print("READY" if ok else "NOT READY - install what is missing above, with the user's OK")


# ---------------------------------------------------------------- transcribe
def cmd_transcribe(a):
    from faster_whisper import WhisperModel
    os.makedirs(a.work, exist_ok=True)
    model = WhisperModel(a.model, device="cpu", compute_type="int8")
    # The prompt keeps disfluencies in the transcript; without it Whisper silently drops "um"/"eh",
    # and the filler pass would have nothing to cut.
    prompt = {"es": "Eh, bueno, este... mmm, o sea, la verdad es que, eh, sí.",
              "pt": "Eh, então, tipo... hmm, né, é isso."}.get(a.lang or "", "Umm, so, uh... like, hmm, you know, I mean, yeah.")
    segs, info = model.transcribe(a.input, language=a.lang, word_timestamps=True, vad_filter=False,
                                  initial_prompt=prompt, condition_on_previous_text=False, beam_size=5)
    words = []
    for s in segs:
        for w in s.words or []:
            t = w.word.strip()
            if t:
                words.append(dict(w=t, s=round(w.start, 3), e=round(w.end, 3), p=round(w.probability, 3)))
    meta = probe(a.input)
    out = dict(source=os.path.abspath(a.input), language=info.language, duration=meta["dur"], words=words)
    with open(os.path.join(a.work, "words.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=0)
    print(f"{len(words)} words, language {info.language}, {meta['dur']:.1f}s -> {os.path.join(a.work, 'words.json')}")


def load_words(work):
    with open(os.path.join(work, "words.json"), encoding="utf-8") as f:
        return json.load(f)


def sentences(words, gap=0.7):
    out, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        if w["w"][-1:] in ".?!" or nxt is None or nxt["s"] - w["e"] > gap:
            out.append(cur); cur = []
    return out


# ---------------------------------------------------------------- clips (ranking)
def cmd_clips(a):
    import numpy as np
    d = load_words(a.work)
    sents = sentences(d["words"])
    audio, sr = load_audio(d["source"])
    db = rms_db(audio, sr)
    med = float(np.median(db[db > -60])) if (db > -60).any() else -30.0
    cands = []
    for i in range(len(sents)):
        for j in range(i, len(sents)):
            s, e = sents[i][0]["s"], sents[j][-1]["e"]
            dur = e - s
            if dur > a.max:
                break
            if dur < a.min:
                continue
            ws = [w for k in range(i, j + 1) for w in sents[k]]
            first = " ".join(w["w"] for w in sents[i]).lower()
            last = sents[j][-1]["w"]
            seg = db[int(s / 0.02): int(e / 0.02)]
            seg = seg[seg > -60]
            energy = float(np.mean(seg) - med) if len(seg) else 0.0
            pace = len(ws) / max(dur, 0.1)
            reasons, score = [], 50.0
            fw = norm_word(sents[i][0]["w"])
            if fw in CONNECTORS:
                score -= 15; reasons.append(f"starts mid-thought ('{sents[i][0]['w']}')")
            if "?" in first:
                score += 10; reasons.append("opens with a question")
            if re.search(r"\d", first):
                score += 8; reasons.append("number in the first line")
            hw = [h for h in HOOK_WORDS if re.search(rf"\b{re.escape(h)}\b", first)]
            if hw:
                score += min(12, 4 * len(hw)); reasons.append("hook words: " + ", ".join(sorted(hw)[:3]))
            if len(sents[i]) <= 14:
                score += 5; reasons.append("short first line")
            if last[-1:] in ".!?":
                score += 8; reasons.append("ends on a complete sentence")
            else:
                score -= 6
            score += max(-10, min(10, energy * 2)); reasons.append(f"energy {energy:+.1f} dB vs the video")
            if 2.2 <= pace <= 3.8:
                score += 6; reasons.append(f"good pace ({pace:.1f} words/s)")
            elif pace < 1.6:
                score -= 8; reasons.append(f"slow ({pace:.1f} words/s)")
            if 25 <= dur <= 45:
                score += 4
            cands.append(dict(start=round(s, 2), end=round(e, 2), dur=round(dur, 1), score=round(max(0, min(99, score))),
                              reasons=reasons, text=" ".join(w["w"] for w in ws)))
    cands.sort(key=lambda c: -c["score"])
    picked = []
    for c in cands:
        if all(c["end"] <= p["start"] or c["start"] >= p["end"] for p in picked):
            picked.append(c)
        if len(picked) >= a.top:
            break
    path = os.path.join(a.work, "clips.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(picked, f, ensure_ascii=False, indent=1)
    for k, c in enumerate(picked, 1):
        print(f"#{k} score {c['score']} | {c['start']}-{c['end']}s ({c['dur']}s) | {'; '.join(c['reasons'][:4])}")
        print(f"   \"{c['text'][:160]}{'…' if len(c['text']) > 160 else ''}\"")
    print(f"-> {path}  (heuristic: read the text and judge the hook and payoff yourself before choosing)")


# ---------------------------------------------------------------- plan (cuts)
def cmd_plan(a):
    import numpy as np
    d = load_words(a.work)
    meta = probe(a.input)
    fps = meta["fps"]
    words = [w for w in d["words"] if (a.start is None or w["s"] >= a.start - 0.05) and (a.end is None or w["e"] <= a.end + 0.05)]
    removed = []
    # 1) fillers
    if not a.keep_fillers:
        kept = []
        for w in words:
            n = norm_word(w["w"])
            if n in FILLERS or (n in ("este", "like", "tipo") and w["w"].endswith(("...", ","))):
                removed.append(dict(kind="filler", s=w["s"], e=w["e"], text=w["w"]))
            else:
                kept.append(w)
        words = kept
    # 2) retakes: a sentence that the speaker restarts right after -> keep the last attempt
    if not a.keep_retakes:
        sents = sentences(words, gap=0.6)
        drop = set()
        for i in range(len(sents) - 1):
            A = " ".join(norm_word(w["w"]) for w in sents[i]).split()
            B = " ".join(norm_word(w["w"]) for w in sents[i + 1]).split()
            if len(A) < 3 or len(B) < 3:
                continue
            k = min(len(A), len(B), 8)
            r = SequenceMatcher(None, A[:k], B[:k]).ratio()
            incomplete = sents[i][-1]["w"][-1:] not in ".?!"
            if r >= 0.7 or (r >= 0.55 and incomplete):
                drop.add(i)
                removed.append(dict(kind="retake", s=sents[i][0]["s"], e=sents[i][-1]["e"],
                                    text=" ".join(w["w"] for w in sents[i]), similarity=round(r, 2)))
        words = [w for i, s in enumerate(sents) if i not in drop for w in s]
    if not words:
        raise SystemExit("no speech left in that range")
    # 3) speech spans with tight pauses
    pre, post = 0.08, 0.14
    spans = []
    for w in words:
        s, e = w["s"] - pre, w["e"] + post
        if spans and s - spans[-1][1] <= a.max_pause:
            spans[-1][1] = max(spans[-1][1], e)
        else:
            if spans:
                removed.append(dict(kind="pause", s=round(spans[-1][1], 2), e=round(s, 2)))
            spans.append([s, e])
    # 4) refine edges on the waveform: never cut into a word, never keep a long breath
    audio, sr = load_audio(a.input)
    db = rms_db(audio, sr, 0.01)
    floor = float(np.percentile(db, 20)) + 6
    for sp in spans:
        i = int(sp[0] / 0.01)
        while i > 0 and db[i - 1] > floor and sp[0] - (i - 1) * 0.01 < 0.15:
            i -= 1
        sp[0] = i * 0.01
        j = int(sp[1] / 0.01)
        while j < len(db) - 1 and db[j] > floor and j * 0.01 - sp[1] < 0.15:
            j += 1
        sp[1] = j * 0.01
    # snap to frames so audio and video cut on the same instant
    q = lambda t: round(max(0.0, min(meta["dur"], t)) * fps) / fps
    keep = []
    for s, e in spans:
        s, e = q(s), q(e)
        if keep and s <= keep[-1][1] + 1.5 / fps:
            keep[-1][1] = max(keep[-1][1], e)
        elif e - s >= 0.2:
            keep.append([s, e])
    total = sum(e - s for s, e in keep)
    src = (a.end or meta["dur"]) - (a.start or 0)
    plan = dict(source=os.path.abspath(a.input), fps=fps, keep=[[round(s, 3), round(e, 3)] for s, e in keep],
                removed=removed, kept_seconds=round(total, 2), source_seconds=round(src, 2),
                text=" ".join(w["w"] for w in words))
    path = os.path.join(a.work, "plan.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=1)
    kinds = {k: sum(1 for r in removed if r["kind"] == k) for k in ("filler", "retake", "pause")}
    print(f"{len(keep)} segments, {total:.1f}s kept of {src:.1f}s "
          f"({kinds['filler']} fillers, {kinds['retake']} retakes, {kinds['pause']} pauses removed) -> {path}")
    for r in removed:
        if r["kind"] == "retake":
            print(f"  retake dropped @ {r['s']:.1f}s: \"{r['text'][:90]}\"")


# ---------------------------------------------------------------- face track
def face_track(path, meta, step=0.2):
    """Return list of (t, cx, cy) in source pixels, smoothed. Empty list when no face/opencv."""
    try:
        import cv2, numpy as np
    except Exception:
        return []
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        return []
    fps = cap.get(cv2.CAP_PROP_FPS) or meta["fps"]
    every = max(1, int(round(fps * step)))
    det = None
    if os.path.exists(YUNET) and hasattr(cv2, "FaceDetectorYN"):
        det = cv2.FaceDetectorYN.create(YUNET, "", (320, 320), 0.75, 0.3, 50)
    haar = cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml"))
    pts, n, SW, SH = [], 0, meta["w"], meta["h"]
    while True:
        ok = cap.grab()
        if not ok:
            break
        if n % every == 0:
            ok, fr = cap.retrieve()
            if not ok:
                break
            H, W = fr.shape[:2]
            SW, SH = W, H
            sc = 480.0 / max(W, H)
            small = cv2.resize(fr, (int(W * sc), int(H * sc)))
            faces = []
            if det is not None:
                det.setInputSize((small.shape[1], small.shape[0]))
                _, fs = det.detect(small)
                for f in (fs if fs is not None else []):
                    faces.append(((f[0] + f[2] / 2) / sc, (f[1] + f[3] * 0.45) / sc, f[2] / sc))
            else:
                g = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                for x, y, w, h in haar.detectMultiScale(g, 1.15, 5, minSize=(24, 24)):
                    faces.append(((x + w / 2) / sc, (y + h * 0.45) / sc, w / sc))
            # a face in a thumbnail or a poster on the wall is not the speaker
            faces = [f for f in faces if f[2] >= 0.045 * min(W, H)]
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
            cv2.normalize(hist, hist)
            pts.append((n / fps, faces, hist))
        n += 1
    cap.release()
    if sum(1 for p in pts if p[1]) < max(3, 0.15 * len(pts)):
        return []
    # Camera operator rules:
    #  - stay on the current speaker unless another face is clearly bigger (no ping-pong between faces)
    #  - deadband + easing so small head moves do not wobble the frame; follow faster on a big move
    #  - hard cut in the source -> hard cut in the framing (no slow pan across a scene change)
    #  - no face for > 1 s (screen recording, b-roll in the source) -> glide back to the centre
    cxc, cyc = SW / 2, SH * 0.45
    res, sx, sy, fw, lost, prev = [], None, None, SW * 0.12, 0.0, None
    for t, faces, hist in pts:
        cut = prev is not None and cv2.compareHist(prev, hist, cv2.HISTCMP_BHATTACHARYYA) > 0.45
        prev = hist
        tgt = None
        if faces:
            big = max(f[2] for f in faces)
            cands = [f for f in faces if f[2] >= 0.6 * big]
            if sx is not None and not cut:
                near = min(cands, key=lambda f: abs(f[0] - sx) + abs(f[1] - sy))
                top = max(cands, key=lambda f: f[2])
                tgt = top if top[2] > 1.4 * near[2] else near
            else:
                tgt = max(cands, key=lambda f: f[2])
            lost = 0.0
            fw = tgt[2]
        else:
            lost = 1.0 if cut else lost + step
        if tgt is None:
            tx, ty = (cxc, cyc) if lost >= 1.0 or sx is None else (sx, sy)
        else:
            tx, ty = tgt[0], tgt[1]
        if sx is None:
            sx, sy = tx, ty
        elif cut:
            res.append((round(t - 0.01, 3), sx, sy))
            sx, sy = tx, ty
        else:
            dx, dy, dead = tx - sx, ty - sy, fw * 0.25
            k = 0.6 if math.hypot(dx, dy) > fw * 1.2 else (0.2 if tgt is None else 0.35)
            if abs(dx) > dead or tgt is None:
                sx += k * dx
            if abs(dy) > dead or tgt is None:
                sy += k * dy
        res.append((round(t, 3), sx, sy))
    return res


def simplify(keys, tol):
    """Drop keys that sit on the line between their neighbours (within tol)."""
    if len(keys) < 3:
        return list(keys)
    out = [keys[0]]
    for i in range(1, len(keys) - 1):
        (t0, v0), (t1, v1), (t2, v2) = out[-1], keys[i], keys[i + 1]
        if t2 - t0 < 1e-6:
            continue
        guess = v0 + (v2 - v0) * (t1 - t0) / (t2 - t0)
        if abs(guess - v1) > tol:
            out.append(keys[i])
    out.append(keys[-1])
    return out


def _group(ts, n=16):
    # ffmpeg's expression parser gives up on a flat chain of ~100 '+' terms; nested groups are fine.
    if len(ts) <= n:
        return "(" + "+".join(ts) + ")"
    ch = [_group(ts[i:i + n], n) for i in range(0, len(ts), n)]
    return _group(ch, n) if len(ch) > n else "(" + "+".join(ch) + ")"


def piecewise(keys, var="t", tol=None):
    """ffmpeg expression for a piecewise-linear curve through (t, v) keys."""
    if tol is not None:
        keys = simplify(keys, tol)
    expr = _piecewise(keys, var)
    return expr


def _piecewise(keys, var, nd=None):
    if not keys:
        return "0"
    f = lambda v: f"{v:.5g}"
    if len(keys) == 1:
        return f(keys[0][1])
    span = max(v for _, v in keys) - min(v for _, v in keys)
    flat = max(span * 1e-3, 1e-6)
    terms = [f"lt({var},{keys[0][0]:.3f})*{f(keys[0][1])}"]
    for (t0, v0), (t1, v1) in zip(keys, keys[1:]):
        if t1 - t0 < 1e-3:
            continue
        if abs(v1 - v0) <= flat:
            terms.append(f"gte({var},{t0:.3f})*lt({var},{t1:.3f})*{f(v0)}")
        else:
            terms.append(f"gte({var},{t0:.3f})*lt({var},{t1:.3f})*({f(v0)}+{(v1 - v0) / (t1 - t0):.5g}*({var}-{t0:.3f}))")
    terms.append(f"gte({var},{keys[-1][0]:.3f})*{f(keys[-1][1])}")
    return _group(terms)


# ---------------------------------------------------------------- captions (ASS)
_font_cache = {}


def esc(p):
    """Path for an ffmpeg filter argument (forward slashes, escaped drive colon)."""
    return p.replace("\\", "/").replace(":", "\\:")


_CALIB_FILE = os.path.join(tempfile.gettempdir(), "pwedit_font_calibration.json")
_CALIB_TEXT = "Hamburgefontsiv QUICK 0123"


def font_ratio(file, family):
    """PIL em size per ASS font-size unit, measured on THIS machine's libass.

    libass and PIL disagree on what "font size" means (hhea vs OS/2 metrics, and it changes between
    libass builds), and a few percent off is the difference between tidy word spacing and words that
    collide.  So we render a sample once with libass, measure its ink width and compare with PIL.
    """
    from PIL import Image, ImageFont
    try:
        cache = json.load(open(_CALIB_FILE, encoding="utf-8"))
    except Exception:
        cache = {}
    if file in cache:
        return cache[file]
    path = os.path.join(FONTS, file)
    f1000 = ImageFont.truetype(path, 1000)
    asc, desc = f1000.getmetrics()
    ratio = 1000.0 / (asc + desc)  # fallback: hhea
    try:
        tmp = tempfile.mkdtemp(prefix="pwcal_")
        ass = os.path.join(tmp, "c.ass")
        open(ass, "w", encoding="utf-8").write(
            "[Script Info]\nScriptType: v4.00+\nPlayResX: 3000\nPlayResY: 400\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: C,{family},200,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            f"Dialogue: 0,0:00:00.00,0:00:05.00,C,,0,0,0,,{{\\pos(100,50)}}{_CALIB_TEXT}\n")
        png = os.path.join(tmp, "c.png")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=3000x400:d=1",
                        "-vf", f"subtitles=filename='{esc(ass)}':fontsdir='{esc(FONTS)}'", "-frames:v", "1", png],
                       check=True, capture_output=True)
        bb = Image.open(png).convert("L").point(lambda v: 255 if v > 60 else 0).getbbox()
        ink = f1000.getbbox(_CALIB_TEXT)
        if bb and ink:
            ratio = ((bb[2] - bb[0]) / (ink[2] - ink[0])) * 1000.0 / 200.0
        shutil.rmtree(tmp, ignore_errors=True)
        cache[file] = ratio
        json.dump(cache, open(_CALIB_FILE, "w", encoding="utf-8"))
    except Exception:
        pass
    return ratio


def measure(preset, size, text):
    from PIL import ImageFont
    key = (preset["file"], size)
    if key not in _font_cache:
        k = font_ratio(preset["file"], preset["font"])
        _font_cache[key] = ImageFont.truetype(os.path.join(FONTS, preset["file"]), max(8, int(round(size * k))))
    return _font_cache[key].getlength(text)


def pages(words, max_words, max_chars):
    out, cur = [], []
    for i, w in enumerate(words):
        txt = " ".join(x["t"] for x in cur + [w])
        brk = cur and (len(cur) >= max_words or len(txt) > max_chars or w["s"] - cur[-1]["e"] > 0.45)
        if brk:
            out.append(cur); cur = []
        cur.append(w)
        raw = w.get("raw", w["t"])
        # a page never runs across a sentence, and a comma is a natural place to turn the page
        if max_words > 1 and (raw[-1:] in ".?!" or (raw[-1:] in ",;:" and len(cur) >= 2)):
            out.append(cur); cur = []
    if cur:
        out.append(cur)
    return out


def rounded_rect(w, h, r):
    r = min(r, h / 2, w / 2)
    k = r * 0.5523
    return (f"m {r:.0f} 0 l {w - r:.0f} 0 b {w - r + k:.0f} 0 {w:.0f} {r - k:.0f} {w:.0f} {r:.0f} "
            f"l {w:.0f} {h - r:.0f} b {w:.0f} {h - r + k:.0f} {w - r + k:.0f} {h:.0f} {w - r:.0f} {h:.0f} "
            f"l {r:.0f} {h:.0f} b {r - k:.0f} {h:.0f} 0 {h - r + k:.0f} 0 {h - r:.0f} "
            f"l 0 {r:.0f} b 0 {r - k:.0f} {r - k:.0f} 0 {r:.0f} 0")


def wrap_balanced(pg, space, maxw):
    """Lines as (words, width). One line if it fits; else the split with the most even lines
    (no lone word hanging on line two), falling back to greedy for very long pages."""
    def width(ws):
        return sum(w["px"] for w in ws) + space * (len(ws) - 1)
    if width(pg) <= maxw or len(pg) == 1:
        return [(pg, width(pg))]
    best = None
    for k in range(1, len(pg)):
        a, b = pg[:k], pg[k:]
        wa, wb = width(a), width(b)
        if wa <= maxw and wb <= maxw:
            score = max(wa, wb) + (maxw if len(b) == 1 and len(pg) > 2 else 0)
            if best is None or score < best[0]:
                best = (score, [(a, wa), (b, wb)])
    if best:
        return best[1]
    lines, cur, cw = [], [], 0
    for w in pg:
        add = w["px"] + (space if cur else 0)
        if cur and cw + add > maxw:
            lines.append((cur, cw)); cur, cw = [], 0; add = w["px"]
        cur.append(w); cw += add
    lines.append((cur, cw))
    return lines


def hook_size(plat, hook):
    base = 66 if plat["w"] <= plat["h"] else 54
    return base * (min(plat["w"], plat["h"]) / 1080.0) * float((hook or {}).get("scale", 1.0))


def build_ass(words, plat, cap, hook, brand, out_dur):
    P = dict(PRESETS[cap.get("preset", "bold")])
    # brand colour only where it sits on its own shape (box, underline); text highlights need contrast
    if brand.get("accent") and P["hl"] in ("box", "underline"):
        P["hlc"] = brand["accent"]
    if brand.get("caption_highlight"):
        P["hlc"] = brand["caption_highlight"]
    if cap.get("highlight"):
        P["hlc"] = cap["highlight"]
    W, H = plat["w"], plat["h"]
    scale = (W / 1080.0) * plat["font"] * float(cap.get("scale", 1.0))
    scale *= 1.3  # preset sizes are libass units (OS/2 win height), ~0.56 em for Poppins
    size = P["size"] * scale
    if W > H:
        size = P["size"] * (H / 1080.0) * 0.62 * 1.3 * float(cap.get("scale", 1.0))
    upper = cap.get("uppercase", P["upper"])
    max_words = int(cap.get("max_words", P["words"]))
    max_chars = int(cap.get("max_chars", P["chars"]))
    emph = {norm_word(x) for x in cap.get("emphasis", [])}
    cy = float(cap.get("y", plat["cap_y"])) * H
    maxw = W * (0.80 if W <= H else 0.70) - (plat["ui_right"] * W * 0.6)
    cx = W / 2 - (plat["ui_right"] * W * 0.25)
    ws = [dict(t=(w["w"].upper() if upper else w["w"]), raw=w["w"], s=w["s"], e=w["e"], n=norm_word(w["w"])) for w in words]
    for w in ws:
        w["t"] = re.sub(r"[.,;:]+$", "", w["t"]) if P["hl"] != "none" else w["t"]
    lines_out = []
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: W,{P['font']},{size:.0f},{hexass(P['color'])},{hexass(P['color'])},{hexass(P['outc'])},&H80000000,0,0,0,0,100,100,0,0,1,{P['outline'] * scale:.1f},{P['shadow'] * scale:.1f},5,0,0,0,1
Style: Shape,Arial,20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1
Style: Hook,Poppins ExtraBold,{hook_size(plat, hook):.0f},&H00111111,&H00111111,&H00FFFFFF,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    # the outline grows into the gap from both words, so add it back or the words touch
    space = measure(P, size, " ") * 1.1 + 2 * P["outline"] * scale
    line_h = size * 1.08
    pgs = pages(ws, max_words, max_chars)
    for pi, pg in enumerate(pgs):
        start = pg[0]["s"]
        nxt = pgs[pi + 1][0]["s"] if pi + 1 < len(pgs) else out_dur
        end = min(nxt, pg[-1]["e"] + 0.6) if nxt - pg[-1]["e"] < 0.9 else pg[-1]["e"] + 0.25
        # wrap into lines that fit maxw
        for w in pg:
            w["px"] = measure(P, size, w["t"])
        lines = wrap_balanced(pg, space, maxw)
        total_h = line_h * len(lines)
        y0 = cy - total_h / 2 + line_h / 2
        for li, (ln, lw) in enumerate(lines):
            x = cx - lw / 2
            for w in ln:
                w["x"] = x + w["px"] / 2; w["y"] = y0 + li * line_h
                x += w["px"] + space
        if P.get("bar"):
            bw = max(lw for _, lw in lines) + size * 0.9
            bh = total_h + size * 0.45
            lines_out.append(f"Dialogue: 0,{fmt_t(start)},{fmt_t(end)},Shape,,0,0,0,,{{\\an7\\pos({cx - bw / 2:.0f},{cy - bh / 2:.0f})\\1c{hexass(P['bar'][:7])}\\1a&H{255 - int(P['bar'][7:9], 16):02X}&\\bord0\\shad0\\p1}}{rounded_rect(bw, bh, size * 0.3)}{{\\p0}}")
        # one event per word per "beat" (the time a given word is the spoken one)
        beats = []
        for k, w in enumerate(pg):
            bs = start if k == 0 else w["s"]
            be = pg[k + 1]["s"] if k + 1 < len(pg) else end
            beats.append((k, max(bs, start), max(be, bs + 0.04)))
        if P["hl"] == "none":
            beats = [(-1, start, end)]
        for k, bs, be in beats:
            for j, w in enumerate(pg):
                active = j == k
                spoken = j < k or active
                tag = f"\\an5\\pos({w['x']:.0f},{w['y']:.0f})"
                if k <= 0 and j == 0 and False:
                    pass
                if bs == start:  # page entrance
                    tag += "\\fad(40,0)" if P["hl"] != "pop" else ""
                col = None
                if w["n"] in emph or re.search(r"\d", w["t"]):
                    col = P["hlc"] if P["hl"] not in ("box", "karaoke") else brand.get("accent2", "#FFE14D")
                if P["hl"] == "karaoke":
                    col = P["hlc"] if spoken else P["dim"]
                if active:
                    if P["hl"] == "color+pop":
                        col = P["hlc"]
                    if P["hl"] == "color+glow":
                        col = "#FFFFFF"  # white core, coloured tube around it
                    if P["hl"] in ("color+pop", "pop"):
                        tag += "\\fscx88\\fscy88\\t(0,90,\\fscx112\\fscy112)\\t(90,160,\\fscx106\\fscy106)"
                    if P["hl"] == "color+glow":
                        tag += f"\\3c{hexass(P['hlc'])}\\bord{P['outline'] * scale * 1.6:.1f}\\blur{6 * scale:.1f}\\fscx106\\fscy106"
                    if P["hl"] == "box":
                        pad_x, pad_y = size * 0.16, size * 0.10
                        bw, bh = w["px"] + 2 * pad_x, size * 0.98 + 2 * pad_y
                        lines_out.append(
                            f"Dialogue: 1,{fmt_t(bs)},{fmt_t(be)},Shape,,0,0,0,,{{\\an7\\pos({w['x'] - bw / 2:.0f},{w['y'] - bh / 2 - size * 0.02:.0f})"
                            f"\\1c{hexass(P['hlc'])}\\bord0\\shad0\\fscx92\\fscy92\\t(0,70,\\fscx100\\fscy100)\\p1}}{rounded_rect(bw, bh, size * 0.22)}{{\\p0}}")
                        tag += "\\bord0\\shad0"
                    if P["hl"] == "underline":
                        uw, uh = w["px"], size * 0.09
                        lines_out.append(
                            f"Dialogue: 1,{fmt_t(bs)},{fmt_t(be)},Shape,,0,0,0,,{{\\an7\\pos({w['x'] - uw / 2:.0f},{w['y'] + size * 0.40:.0f})"
                            f"\\1c{hexass(P['hlc'])}\\bord0\\shad0\\p1}}{rounded_rect(uw, uh, uh / 2)}{{\\p0}}")
                if col:
                    tag += f"\\1c{hexass(col)}"
                lines_out.append(f"Dialogue: 2,{fmt_t(bs)},{fmt_t(be)},W,,0,0,0,,{{{tag}}}{w['t'].replace('{', '(').replace('}', ')')}")
    if hook and hook.get("text"):
        ht = hook["text"]
        hd = float(hook.get("duration", 2.8))
        hs = hook_size(plat, hook)
        hy = float(hook.get("y", plat["hook_y"])) * H
        # wrap hook to 2 lines max
        hp = {"file": "Poppins-ExtraBold.ttf", "font": "Poppins ExtraBold"}
        words_h, lines_h, cur = ht.split(), [], ""
        for w in words_h:
            t = (cur + " " + w).strip()
            if cur and measure(hp, hs, t) > W * 0.78:
                lines_h.append(cur); cur = w
            else:
                cur = t
        lines_h.append(cur)
        lw = max(measure(hp, hs, l) for l in lines_h)
        bw, bh = lw + hs * 0.9, hs * 1.12 * len(lines_h) + hs * 0.5
        bg = hook.get("bg", brand.get("hook_bg", "#FFFFFF"))
        fg = hook.get("color", brand.get("hook_fg", "#111111"))
        pop = "\\fscx70\\fscy70\\t(0,120,\\fscx104\\fscy104)\\t(120,200,\\fscx100\\fscy100)"
        lines_out.append(f"Dialogue: 3,{fmt_t(0)},{fmt_t(hd)},Shape,,0,0,0,,{{\\an7\\pos({W / 2 - bw / 2:.0f},{hy - bh / 2:.0f})\\1c{hexass(bg)}\\bord0\\shad0\\org({W / 2:.0f},{hy:.0f}){pop}\\fad(0,180)\\p1}}{rounded_rect(bw, bh, hs * 0.35)}{{\\p0}}")
        txt = "\\N".join(l.replace("{", "(").replace("}", ")") for l in lines_h)
        lines_out.append(f"Dialogue: 4,{fmt_t(0)},{fmt_t(hd)},Hook,,0,0,0,,{{\\an5\\pos({W / 2:.0f},{hy:.0f})\\1c{hexass(fg)}\\org({W / 2:.0f},{hy:.0f}){pop}\\fad(0,180)}}{txt}")
    return head + "\n".join(lines_out) + "\n"


# ---------------------------------------------------------------- render
def map_words(words, keep):
    """Move kept words from source time to output time."""
    out, off = [], 0.0
    spans = []
    for s, e in keep:
        spans.append((s, e, off)); off += e - s
    for w in words:
        mid = (w["s"] + w["e"]) / 2
        for s, e, o in spans:
            if s - 0.02 <= mid <= e + 0.02:
                out.append(dict(w=w["w"], s=round(max(w["s"], s) - s + o, 3), e=round(min(w["e"], e) - s + o, 3)))
                break
    # a cut filler at the start of a sentence ("Este, luego...") leaves the next word lowercase
    for i, w in enumerate(out):
        if (i == 0 or out[i - 1]["w"][-1:] in ".?!") and w["w"][:1].islower():
            w["w"] = w["w"][:1].upper() + w["w"][1:]
    return out, off


def zoom_curve(keep, mode, words_out, emphasis, fps):
    """Return list of (t_out, z) keys. jumpcut: alternate 1.00/1.08 per segment; punch: ease in on emphasis words."""
    keys, off = [], 0.0
    for i, (s, e) in enumerate(keep):
        z = 1.0
        if mode in ("jumpcut", "both") and i % 2 == 1:
            z = 1.08
        keys.append((off, z)); off += e - s; keys.append((off - 1.0 / fps, z))
    if mode in ("punch", "both"):
        emph = {norm_word(x) for x in emphasis}
        hits = [w for w in words_out if norm_word(w["w"]) in emph or re.search(r"\d", w["w"])]
        last = -9
        pk = []
        for w in hits:
            if w["s"] - last < 2.5:
                continue
            last = w["s"]; pk.append(w["s"])
        if pk:
            def base(t):
                v = 1.0
                for kt, kz in keys:
                    if kt <= t:
                        v = kz
                return v
            new = []
            for t in pk:
                b = base(t)
                new += [(t - 0.12, b), (t + 0.10, b * 1.12), (t + 0.9, b * 1.12), (t + 1.25, b)]
            allk = sorted(keys + new)
            keys = allk
    return keys


def whoosh(path):
    run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anoisesrc=d=0.42:c=pink:a=0.6", "-af",
         "highpass=f=400,lowpass=f=6000,afade=t=in:d=0.22,afade=t=out:st=0.22:d=0.20,volume=0.35", "-ar", "48000", path])


def cmd_render(a):
    with open(a.edit, encoding="utf-8") as f:
        E = json.load(f)
    base = os.path.dirname(os.path.abspath(a.edit))
    rel = lambda p: p if (not p or os.path.isabs(p)) else os.path.join(base, p)
    src = rel(E["source"])
    meta = probe(src)
    fps = E.get("fps") or (meta["fps"] if meta["fps"] <= 60 else 30)
    work = rel(E.get("work", "work"))
    brand = {}
    if E.get("brand"):
        with open(rel(E["brand"]), encoding="utf-8") as f:
            brand = json.load(f)
    keep = E.get("keep")
    if not keep and os.path.exists(os.path.join(work, "plan.json")):
        with open(os.path.join(work, "plan.json"), encoding="utf-8") as f:
            keep = json.load(f)["keep"]
    if not keep:
        keep = [[0.0, meta["dur"]]]
    words = load_words(work)["words"] if os.path.exists(os.path.join(work, "words.json")) else []
    words_out, dur = map_words(words, keep)
    out_dir = rel(a.out or E.get("out", "out"))
    os.makedirs(out_dir, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="pwedit_")
    cap = E.get("captions", {"preset": brand.get("caption_preset", "bold")})
    if brand.get("caption_preset") and "preset" not in cap:
        cap["preset"] = brand["caption_preset"]
    emphasis = cap.get("emphasis", [])

    # ---- audio master (once for every platform)
    master = os.path.join(tmp, "master.wav")
    inputs = ["-i", src]
    parts, labels = [], []
    if meta["audio"]:
        for i, (s, e) in enumerate(keep):
            fd = min(0.012, (e - s) / 4)
            parts.append(f"[0:a]atrim={s:.4f}:{e:.4f},asetpts=PTS-STARTPTS,afade=t=in:d={fd:.3f},afade=t=out:st={e - s - fd:.4f}:d={fd:.3f}[a{i}]")
            labels.append(f"[a{i}]")
        parts.append(f"{''.join(labels)}concat=n={len(keep)}:v=0:a=1,aresample=48000,highpass=f=70,acompressor=threshold=-18dB:ratio=3:attack=8:release=120,aformat=channel_layouts=stereo[voice]")
    else:
        parts.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{dur:.3f}[voice]")
    mix = "[voice]"
    n_in = 1
    if E.get("sfx") and E.get("zoom", "jumpcut") in ("punch", "both"):
        wh = os.path.join(tmp, "whoosh.wav"); whoosh(wh)
        zk = zoom_curve(keep, E.get("zoom"), words_out, emphasis, fps)
        hits = sorted({round(t + 0.12, 2) for t, z in zk if z > 1.1})[:40]
        hits = [h for k, h in enumerate(hits) if k == 0 or h - hits[k - 1] > 1.0]
        if hits:
            inputs += ["-i", wh]
            sfx = n_in; n_in += 1
            parts.append(f"[{sfx}:a]asplit={len(hits)}" + "".join(f"[w{k}]" for k in range(len(hits))))
            for k, h in enumerate(hits):
                parts.append(f"[w{k}]adelay={int(max(0, h - 0.25) * 1000)}|{int(max(0, h - 0.25) * 1000)}[wd{k}]")
            parts.append(f"{''.join(f'[wd{k}]' for k in range(len(hits)))}amix=inputs={len(hits)}:normalize=0[sfx]")
            parts.append(f"{mix}[sfx]amix=inputs=2:normalize=0:duration=first[vs]")
            mix = "[vs]"
    music = E.get("music")
    if music and music.get("file"):
        inputs += ["-stream_loop", "-1", "-i", rel(music["file"])]
        mi = n_in; n_in += 1
        vol = float(music.get("volume_db", -16))
        parts.append(f"{mix}asplit=2[vk][vm]")
        parts.append(f"[{mi}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{dur:.3f},volume={vol}dB,afade=t=in:d=0.6,afade=t=out:st={max(0, dur - 1.5):.3f}:d=1.5[mus]")
        if music.get("duck", True):
            parts.append("[mus][vk]sidechaincompress=threshold=0.025:ratio=10:attack=15:release=350:makeup=1[md]")
        else:
            parts.append("[mus]anull[md]")
        parts.append("[vm][md]amix=inputs=2:normalize=0:duration=first[mixed]")
        mix = "[mixed]"
    parts.append(f"{mix}anull[pre]")
    graph = ";".join(parts)
    pre = os.path.join(tmp, "pre.wav")
    gpath = os.path.join(tmp, "a.txt")
    with open(gpath, "w", encoding="utf-8") as f:
        f.write(graph)
    run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex_script", gpath, "-map", "[pre]", "-t", f"{dur:.3f}", "-ar", "48000", pre])
    # two-pass loudness to -14 LUFS / -1 dBTP (what TikTok, Reels and Shorts normalise to)
    st = subprocess.run(["ffmpeg", "-hide_banner", "-i", pre, "-af", "loudnorm=I=-14:TP=-1:LRA=11:print_format=json", "-f", "null", "-"],
                        capture_output=True, text=True, encoding="utf-8", errors="replace").stderr
    m = json.loads(st[st.rfind("{"): st.rfind("}") + 1])
    ln = (f"loudnorm=I=-14:TP=-1:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}"
          f":measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
    run(["ffmpeg", "-v", "error", "-y", "-i", pre, "-af", ln + ",aresample=48000", master])

    # ---- face track (source pixels), once
    reframe = E.get("reframe", "auto")
    track = []
    if reframe in ("face", "auto"):
        track = face_track(src, meta)
        if reframe == "auto" and not track:
            reframe = "center"
        elif reframe == "auto":
            reframe = "face"

    plats = [ALIASES.get(p, p) for p in (E.get("platforms") or ["tiktok"])]
    seen, results = set(), []
    for pname in plats:
        if pname in seen or pname not in PLATFORMS:
            if pname not in PLATFORMS:
                print(f"skip unknown platform {pname}; known: {', '.join(PLATFORMS)}")
            continue
        seen.add(pname)
        P = dict(PLATFORMS[pname])
        if a.preview:
            P["w"], P["h"] = P["w"] // 2, P["h"] // 2
        TW, TH = P["w"] - P["w"] % 2, P["h"] - P["h"] % 2
        ar = TW / TH
        sw, sh = meta["w"], meta["h"]
        mode = E.get("fit") or reframe
        src_ar = sw / sh
        if abs(src_ar - ar) < 0.02:
            mode = "scale"
        elif src_ar < ar and mode in ("face", "center") and (ar / src_ar) > 1.6:
            mode = "blur"  # vertical source into a wide frame: cropping would lose the head, so fill with blur
        sel = "+".join(f"between(t,{s:.4f},{e - 0.5 / fps:.4f})" for s, e in keep)
        vf = [f"[0:v]fps={fps},select='{sel}',setpts=N/{fps}/TB"]
        if mode == "blur":
            vf.append(f",split=2[bgs][fgs];[bgs]scale={TW}:{TH}:force_original_aspect_ratio=increase,crop={TW}:{TH},boxblur=24:2,eq=brightness=-0.08[bg];"
                      f"[fgs]scale={TW}:{TH}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[base]")
        elif mode == "scale":
            vf.append(f",scale={TW}:{TH},setsar=1[base]")
        else:
            cw = min(sw, sh * ar); ch = cw / ar
            cw, ch = int(cw) - int(cw) % 2, int(ch) - int(ch) % 2
            if mode == "face" and track:
                # source time -> output time keys
                keys_x, keys_y, off = [], [], 0.0
                for s, e in keep:
                    pts = [p for p in track if s <= p[0] <= e] or [min(track, key=lambda p: abs(p[0] - s))]
                    for t, x, y in pts:
                        keys_x.append((t - s + off, min(max(x - cw / 2, 0), sw - cw)))
                        keys_y.append((t - s + off, min(max(y - ch * 0.42, 0), sh - ch)))
                    off += e - s
                xs = piecewise(keys_x, tol=1.5); ys = piecewise(keys_y, tol=1.5)
            else:
                xs, ys = f"{(sw - cw) / 2:.1f}", f"{max(0, (sh - ch) * 0.4):.1f}"
            vf.append(f",crop={cw}:{ch}:'{xs}':'{ys}',scale={TW}:{TH},setsar=1[base]")
        chain = "".join(vf)
        zmode = E.get("zoom", "jumpcut")
        last = "[base]"
        if zmode and zmode != "none":
            zk = zoom_curve(keep, zmode, words_out, emphasis, fps)
            zexpr = piecewise(sorted(zk), "it", tol=0.002)
            # zoompan on a 2x upscale: sub-pixel steps, so slow eases do not shimmer
            chain += (f";{last}scale={2 * TW}:{2 * TH}:flags=bicubic,zoompan=z='{zexpr}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)*0.42'"
                      f":d=1:s={TW}x{TH}:fps={fps},setsar=1[zm]")
            last = "[zm]"
        extra_in = []
        k_in = 2  # 0 = source, 1 = master audio
        for b in E.get("broll", []) or []:
            bf = rel(b["file"]); at = float(b["at"]); bd = float(b.get("dur", 2.0))
            extra_in += ["-i", bf]
            chain += (f";[{k_in}:v]fps={fps},trim=0:{bd:.3f},setpts=PTS-STARTPTS+{at:.3f}/TB,scale={TW}:{TH}:force_original_aspect_ratio=increase,"
                      f"crop={TW}:{TH},format=yuva420p,fade=t=in:st={at:.3f}:d=0.15:alpha=1,fade=t=out:st={at + bd - 0.15:.3f}:d=0.15:alpha=1[b{k_in}];"
                      f"{last}[b{k_in}]overlay=eof_action=pass:repeatlast=0[ov{k_in}]")
            last = f"[ov{k_in}]"; k_in += 1
        logo = brand.get("logo")
        if logo:
            extra_in += ["-i", rel(logo) if not os.path.isabs(logo) else logo]
            lw = int(TW * float(brand.get("logo_width", 0.14)))
            pos = brand.get("logo_pos", "top-right")
            mx, my = int(TW * 0.05), int(TH * (P["ui_top"] + 0.015))
            ox = f"{mx}" if "left" in pos else f"W-w-{mx + int(P['ui_right'] * TW)}"
            oy = f"{my}" if "top" in pos else f"H-h-{int(TH * (P['ui_bottom'] + 0.015))}"
            chain += f";[{k_in}:v]scale={lw}:-1,format=rgba,colorchannelmixer=aa={float(brand.get('logo_opacity', 0.9))}[lg];{last}[lg]overlay={ox}:{oy}[lgo]"
            last = "[lgo]"; k_in += 1
        prog = E.get("progress")
        if prog:
            bh = max(6, TH // 160)
            # "bottom" means just above the app's own buttons and caption; "edge" is the literal last row
            if prog == "top":
                py = int(TH * P["ui_top"])
            elif prog == "edge" or P["ui_bottom"] < 0.05:
                py = TH - bh
            else:
                py = int(TH * (1 - P["ui_bottom"])) - bh
            colr = (brand.get("accent") or "#FFFFFF").lstrip("#")[:6]
            chain += (f";color=c=0x{colr}:s={TW}x{bh}:r={fps}:d={dur:.3f}[pb];{last}[pb]overlay=x='-{TW}+{TW}*t/{dur:.3f}':y={py}:shortest=1[pg]")
            last = "[pg]"
        ass = os.path.join(tmp, f"{pname}.ass")
        with open(ass, "w", encoding="utf-8") as f:
            f.write(build_ass(words_out, P, cap, E.get("hook"), brand, dur) if (words_out and cap.get("preset") != "none") else
                    build_ass([], P, dict(cap, preset=cap.get("preset") if cap.get("preset") in PRESETS else "bold"), E.get("hook"), brand, dur))
        chain += f";{last}subtitles=filename='{esc(ass)}':fontsdir='{esc(FONTS)}',format=yuv420p[vout]"
        gv = os.path.join(tmp, f"{pname}.txt")
        with open(gv, "w", encoding="utf-8") as f:
            f.write(chain)
        stem = E.get("name") or os.path.splitext(os.path.basename(src))[0]
        out = os.path.join(out_dir, f"{stem}_{pname}{'_preview' if a.preview else ''}.mp4")
        crf = "26" if a.preview else str(E.get("crf", 19))
        run(["ffmpeg", "-v", "error", "-y", "-reinit_filter", "0", "-i", src, "-i", master, *extra_in, "-filter_complex_script", gv,
             "-map", "[vout]", "-map", "1:a", "-t", f"{dur:.3f}", "-c:v", "libx264", "-preset", "veryfast" if a.preview else "medium",
             "-profile:v", "high", "-crf", crf, "-pix_fmt", "yuv420p", "-r", str(fps), "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
             "-movflags", "+faststart", out])
        sheet = os.path.splitext(out)[0] + "_sheet.png"
        make_sheet(out, sheet, pname)
        results.append((pname, out, sheet))
        print(f"{P['label']:38s} {TW}x{TH} {dur:5.1f}s  reframe={mode}  -> {out}")
    if not os.environ.get("PWEDIT_KEEP"):
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"Look at every *_sheet.png before publishing (red = the app's own buttons and text; captions must stay out of it).")
    return results


# ---------------------------------------------------------------- contact sheet
def make_sheet(video, png, zones=None, n=6):
    m = probe(video)
    W, H = m["w"], m["h"]
    tw = 360 if H >= W else 480
    th = int(tw * H / W) // 2 * 2
    tmp = tempfile.mkdtemp(prefix="pwsheet_")
    times = [m["dur"] * (k + 0.5) / n for k in range(n)]
    for k, t in enumerate(times):
        run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", video, "-frames:v", "1", "-vf", f"scale={tw}:{th}", os.path.join(tmp, f"f{k}.png")])
    from PIL import Image, ImageDraw
    pad = 8
    sheet = Image.new("RGB", (n * tw + (n + 1) * pad, th + 2 * pad + 22), (24, 24, 27))
    d = ImageDraw.Draw(sheet)
    Z = PLATFORMS.get(ALIASES.get(zones, zones)) if zones else None
    for k in range(n):
        im = Image.open(os.path.join(tmp, f"f{k}.png")).convert("RGBA")
        if Z:
            ov = Image.new("RGBA", im.size, (0, 0, 0, 0)); od = ImageDraw.Draw(ov)
            red = (255, 40, 40, 70)
            od.rectangle([0, 0, tw, int(th * Z["ui_top"])], fill=red)
            od.rectangle([0, int(th * (1 - Z["ui_bottom"])), tw, th], fill=red)
            od.rectangle([int(tw * (1 - Z["ui_right"])), int(th * 0.35), tw, int(th * (1 - Z["ui_bottom"]))], fill=red)
            im = Image.alpha_composite(im, ov)
        x = pad + k * (tw + pad)
        sheet.paste(im.convert("RGB"), (x, pad))
        d.text((x + 4, th + pad + 4), f"{times[k]:.1f}s", fill=(200, 200, 200))
    sheet.save(png)
    shutil.rmtree(tmp, ignore_errors=True)


def cmd_sheet(a):
    make_sheet(a.video, a.png, a.zones)
    print(a.png)


def cmd_presets(_):
    for k, p in PRESETS.items():
        print(f"{k:9s} {p['font']:18s} {p['desc']}")
    print("\nplatforms: " + ", ".join(f"{k} ({v['w']}x{v['h']})" for k, v in PLATFORMS.items()))


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("doctor").set_defaults(fn=cmd_doctor)
    sp.add_parser("presets").set_defaults(fn=cmd_presets)
    p = sp.add_parser("transcribe"); p.add_argument("input"); p.add_argument("work")
    p.add_argument("--lang"); p.add_argument("--model", default="small"); p.set_defaults(fn=cmd_transcribe)
    p = sp.add_parser("clips"); p.add_argument("work"); p.add_argument("--min", type=float, default=20)
    p.add_argument("--max", type=float, default=60); p.add_argument("--top", type=int, default=5); p.set_defaults(fn=cmd_clips)
    p = sp.add_parser("plan"); p.add_argument("input"); p.add_argument("work")
    p.add_argument("--start", type=float); p.add_argument("--end", type=float)
    p.add_argument("--keep-fillers", action="store_true"); p.add_argument("--keep-retakes", action="store_true")
    p.add_argument("--max-pause", type=float, default=0.35); p.set_defaults(fn=cmd_plan)
    p = sp.add_parser("render"); p.add_argument("edit"); p.add_argument("--out"); p.add_argument("--preview", action="store_true")
    p.set_defaults(fn=cmd_render)
    p = sp.add_parser("sheet"); p.add_argument("video"); p.add_argument("png"); p.add_argument("--zones"); p.set_defaults(fn=cmd_sheet)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
