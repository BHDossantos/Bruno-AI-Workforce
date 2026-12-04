#!/usr/bin/env python3
"""Content QA gate (Livia + Jen). Automatic checks a short-form video and its caption
must pass before it is queued. Human gates (voice sounds human, would a stranger watch)
are still judged by both reviewers; this script catches the mechanical failures.

usage: python3 qa_gate.py VIDEO --brand bnb|thrust|foundation|learnnoelia|savorymind|lovera|brunod
                          [--caption-file F | --caption TEXT] [--voice ENGINE] [--json]
Exit code 0 = all automatic gates pass, 1 = at least one fail.
"""
import argparse, json, re, subprocess, sys

BRANDS = {
    "bnb":         {"cta": [r"bnbglobal\.net"]},
    "thrust":      {"cta": [r"\(603\) 930-8272|603[- .]?930[- .]?8272"]},
    "foundation":  {"cta": [r"espositodossantosfoundation\.org"]},
    "learnnoelia": {"cta": [r"learnnoelia\.com"]},
    "savorymind":  {"cta": [r"savorymind\.net"]},
    "lovera":      {"cta": [r"joinlovera\.com"]},
    "brunod":      {"cta": [r"spotify|bruno ?d|@brunodmusic"]},
}
# Synthetic voices that already failed the human-voice gate with Bruno (Nov 26-27).
BANNED_VOICES = {"kokoro", "espeak", "piper", "festival", "gtts", "silent", "none"}
CLAIM_RULES = [  # phrase -> must also carry a "concept"/"dramatization" label in caption or be verified
    (r"grade[sd]? in seconds|graded in seconds", "grading speed claim: label Concept or verify live"),
    (r"guarantee|guaranteed", "guarantee claim"),
    (r"#1|number one|best in", "superlative claim"),
]

def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)

def probe(path):
    r = run(["ffprobe", "-v", "error", "-show_entries",
             "stream=codec_type,width,height:format=duration", "-of", "json", path])
    return json.loads(r.stdout)

def loudness(path):
    r = run(["ffmpeg", "-nostats", "-i", path, "-af", "ebur128=peak=true", "-f", "null", "-"])
    i = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
    tp = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", r.stderr)
    return (float(i[-1]) if i else None, float(tp[-1]) if tp else None)

def silences(path, min_d=1.5):
    r = run(["ffmpeg", "-nostats", "-i", path, "-af", f"silencedetect=n=-45dB:d={min_d}", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", r.stderr)]
    durs = [float(x) for x in re.findall(r"silence_duration: ([\d.]+)", r.stderr)]
    return list(zip(starts, durs))

def frozen(path, min_d=1.8):
    r = run(["ffmpeg", "-nostats", "-i", path, "-vf", f"freezedetect=n=0.003:d={min_d}", "-map", "0:v", "-f", "null", "-"])
    s = [float(x) for x in re.findall(r"freeze_start: ([\d.]+)", r.stderr)]
    d = [float(x) for x in re.findall(r"freeze_duration: ([\d.]+)", r.stderr)]
    return list(zip(s, d))

def first_frame_busy(path):
    """Share of edge pixels on frame 0 (%). Text, faces and objects make edges; an empty gradient doesn't.
    Calibrated Nov 27 on the six drama clips: empty openers 0.1-0.4, visible hook >= 0.9."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vframes", "1", "-vf",
                        "scale=270:480,format=gray,edgedetect=low=0.1:high=0.3,format=gray",
                        "-f", "rawvideo", "-"], capture_output=True)
    px = r.stdout
    return 100.0 * sum(1 for x in px if x > 128) / len(px) if px else 0.0

def check(path, brand, caption=None, voice=None):
    res = []
    def gate(name, ok, why): res.append({"gate": name, "pass": bool(ok), "detail": why})
    p = probe(path)
    v = [s for s in p["streams"] if s["codec_type"] == "video"]
    a = [s for s in p["streams"] if s["codec_type"] == "audio"]
    dur = float(p["format"]["duration"])
    w, h = (v[0]["width"], v[0]["height"]) if v else (0, 0)
    gate("vertical 9:16", v and abs(w / h - 9 / 16) < 0.01 and h >= 1280, f"{w}x{h}")
    gate("length 7-60s", 7 <= dur <= 60, f"{dur:.1f}s")
    gate("has audio", bool(a), "audio stream present" if a else "NO audio stream")
    if a:
        I, TP = loudness(path)
        gate("loudness -16..-12 LUFS", I is not None and -16.5 <= I <= -11.5, f"{I} LUFS (phone target -14)")
        gate("true peak <= -1 dBTP", TP is not None and TP <= -0.9, f"{TP} dBTP")
        sil = [s for s in silences(path) if s[0] < dur - 2.5]  # ignore the end card tail
        gate("no dead air >1.5s", not sil, "ok" if not sil else "; ".join(f"{s:.1f}s for {d:.1f}s" for s, d in sil))
    fr = [f for f in frozen(path) if f[0] + f[1] < dur - 2.0]  # a still end card that runs to the end is fine
    gate("no frozen/empty picture >1.8s before end card", not fr,
         "ok" if not fr else "; ".join(f"{s:.1f}s for {d:.1f}s" for s, d in fr))
    busy = first_frame_busy(path)
    gate("frame 0 shows the hook (not an empty background)", busy >= 0.8, f"edge pixels {busy:.2f}% (need >= 0.8)")
    if voice is not None:
        gate("voice not a flagged synthetic engine", voice.lower() not in BANNED_VOICES, voice)
    if caption is not None:
        tags = re.findall(r"#\w+", caption)
        gate("caption <=5 hashtags, at end", len(tags) <= 5 and (not tags or caption.strip().endswith(tags[-1])),
             f"{len(tags)} hashtags")
        gate("caption has no labels", not re.search(r"^(caption|tags)\s*:", caption, re.I | re.M), "ok")
        ctas = BRANDS[brand]["cta"]
        gate("caption has this brand's own CTA", any(re.search(c, caption, re.I) for c in ctas), "/".join(ctas))
        labelled = re.search(r"concept|dramati[sz]ation", caption, re.I)
        for pat, why in CLAIM_RULES:
            if re.search(pat, caption, re.I):
                gate("claim check: " + why, bool(labelled), "labelled" if labelled else "unlabelled claim")
    return res

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("video"); ap.add_argument("--brand", required=True, choices=BRANDS)
    ap.add_argument("--caption"); ap.add_argument("--caption-file"); ap.add_argument("--voice")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    cap = open(a.caption_file).read() if a.caption_file else a.caption
    r = check(a.video, a.brand, cap, a.voice)
    ok = all(x["pass"] for x in r)
    if a.json: print(json.dumps({"video": a.video, "pass": ok, "gates": r}, indent=1))
    else:
        for x in r: print(("PASS " if x["pass"] else "FAIL ") + x["gate"] + " :: " + x["detail"])
        print("RESULT:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)
