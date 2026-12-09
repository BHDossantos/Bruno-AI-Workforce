"""Build one finished 9:16 video from a scene script. Everything here runs on CPU with ffmpeg;
only `presenter` scenes (and voice, if you want it fast) need a GPU."""
import json, re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import captions, visuals
from .util import FPS, SR, duration, has_gpu, mkdir, run

GAP = 0.30        # breath between lines
LEAD_IN = 0.20    # silence before the first word
MUSIC_CARD_SECONDS = 2.6
SILENT_CARD_SECONDS = 1.0


@dataclass
class Scene:
    kind: str                     # presenter | recorded_presenter | still | clip
    line: str                     # what is said over this scene (also the captions)
    portrait: str | None = None   # presenter: still of the AI presenter
    portrait_prompt: str | None = None  # presenter: make the still with FLUX.1 schnell if no file yet
    prompt: str = "A person talking naturally to camera, warm light, handheld phone video."
    image: str | None = None      # still
    image_prompt: str | None = None  # still: draw it with FLUX.1 schnell (GPU) if the file isn't there yet
    video: str | None = None      # clip
    start: float = 0.0            # video: where to start in the source
    seconds: float | None = None  # recorded_presenter: optional length from start
    audio: str | None = None      # use this recording instead of TTS (e.g. a real voice note)
    voice: str | None = None      # per-scene voice reference (two-person stories)


@dataclass
class Spec:
    brand: str
    scenes: list
    lang: str = "en"
    voice: str | None = None
    music: str | None = None
    music_db: float = -20.0
    label: str | None = "AI dramatization"
    card_title: str = ""
    card_sub: str = ""
    card_image: str | None = None
    card_color: str = "0x111111"
    engine: str = "infinitetalk"
    exaggeration: float = 0.5
    cfg_weight: float = 0.5
    voice_tempo: float = 1.0   # generated or detached narration only; preserves pitch
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        if (isinstance(self.voice_tempo, bool) or not isinstance(self.voice_tempo, (int, float))
                or not 0.65 <= self.voice_tempo <= 1.25):
            raise ValueError("voice_tempo must be a number from 0.65 to 1.25")

    @classmethod
    def load(cls, path: Path):
        d = yaml.safe_load(Path(path).read_text())
        base = Path(path).parent
        def p(v):
            return str((base / v).resolve()) if v and not str(v).startswith("/") else v
        scenes = []
        for s in d.pop("scenes"):
            for k in ("portrait", "image", "video", "audio", "voice"):
                if s.get(k):
                    s[k] = p(s[k])
            scenes.append(Scene(**s))
        if scenes and all(s.kind == "recorded_presenter" for s in scenes):
            d.setdefault("label", None)
        card = d.pop("end_card", {}) or {}
        for k in ("voice", "music"):
            if d.get(k):
                d[k] = p(d[k])
        return cls(scenes=scenes, card_title=card.get("title", ""), card_sub=card.get("sub", ""),
                   card_image=p(card.get("image")), card_color=card.get("color", "0x111111"), **d)


def require_ai_presenter(spec: Spec):
    """Release-check preflight: prevent a recorded clip or still from counting as AI video."""
    if not any(sc.kind == "presenter" for sc in spec.scenes):
        raise ValueError("this script has no AI presenter scene")
    if not has_gpu():
        raise RuntimeError("no CUDA GPU detected; the AI presenter cannot render on this computer")
    from .presenter import check_installation
    check_installation(spec.engine)


def _pad_audio(src, seconds, out, lead=0.0):
    af = f"adelay={int(lead*1000)}:all=1,apad,atrim=0:{seconds:.3f}" if lead else f"apad,atrim=0:{seconds:.3f}"
    run(["ffmpeg", "-y", "-v", "error", "-i", src, "-af", af, "-ar", SR, "-ac", 1, out])
    return out


def _silence(seconds, out):
    run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=mono", "-t", f"{seconds:.3f}", out])
    return out


def _concat(files, out, kind):
    lst = Path(out).with_suffix(".txt")
    lst.write_text("".join(f"file '{Path(f).resolve()}'\n" for f in files))
    if kind == "video":
        run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", 0, "-i", lst, "-c", "copy", out])
    else:
        run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", 0, "-i", lst, "-ar", SR, "-ac", 1, out])
    return out


def _loudnorm_args(inp, filt_prefix):
    """Two-pass EBU R128 to -14 LUFS / -1.5 dBTP (phone target used by qa_gate)."""
    r = run(["ffmpeg", "-v", "info", "-i", inp, "-af", f"{filt_prefix}loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
             "-f", "null", "-"])
    m = json.loads(re.findall(r"\{[^{}]+\}", r.stderr)[-1])
    return (f"loudnorm=I=-14:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
            f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")


def build(spec: Spec, out_mp4: Path, work: Path | None = None) -> dict:
    out_mp4 = Path(out_mp4)
    work = mkdir(work or out_mp4.with_suffix(".work"))
    scene_vids, scene_auds, spans, t = [], [], [], 0.0
    report = {"brand": spec.brand, "scenes": [], "voice_tempo": spec.voice_tempo}

    for i, sc in enumerate(spec.scenes):
        # 1. voice for this line
        if sc.kind == "recorded_presenter":
            if not sc.video:
                raise ValueError(f"scene {i}: recorded_presenter needs a video with original speech")
            if sc.audio or sc.voice:
                raise ValueError(f"scene {i}: recorded_presenter keeps its original audio")
            from .recorded import extract_recorded_audio
            line_wav, talk_d = extract_recorded_audio(sc.video, work / f"s{i}_recorded.wav",
                                                       start=sc.start, seconds=sc.seconds)
            v = work / f"s{i}.mp4"
            visuals.video_clip(Path(sc.video), talk_d, v, start=sc.start, pad=False)
            scene_auds.append(line_wav)
            spans.append((sc.line, t, t + talk_d))
            scene_vids.append(v)
            report["scenes"].append({"kind": sc.kind, "seconds": round(talk_d, 2), "audio": "original"})
            t += talk_d
            continue
        if sc.audio:
            line_wav = sc.audio
        else:
            from .voice import speak
            line_wav = speak(sc.line, work / f"s{i}_voice.wav", lang=spec.lang, voice_ref=sc.voice or spec.voice,
                             exaggeration=spec.exaggeration, cfg_weight=spec.cfg_weight)
        if spec.voice_tempo != 1.0:
            paced = work / f"s{i}_paced.wav"
            run(["ffmpeg", "-y", "-v", "error", "-i", line_wav, "-af", f"atempo={spec.voice_tempo}",
                 "-ar", SR, "-ac", 1, paced])
            line_wav = paced
        talk_d = duration(line_wav)
        lead = LEAD_IN if i == 0 else 0.0
        scene_d = lead + talk_d + GAP
        scene_auds.append(_pad_audio(line_wav, scene_d, work / f"s{i}_pad.wav", lead))
        spans.append((sc.line, t + lead, t + lead + talk_d))

        # 2. picture for this scene
        v = work / f"s{i}.mp4"
        if sc.kind == "presenter" and not has_gpu():
            # No NVIDIA GPU here (e.g. a laptop): keep the video buildable by showing the
            # presenter still with a slow push-in under the same voice line.
            if not (sc.portrait and Path(sc.portrait).exists()):
                raise RuntimeError(f"scene {i}: presenter needs a GPU, or a portrait file to fall back to")
            visuals.still_clip(Path(sc.portrait), scene_d, v, seed=i)
            report.setdefault("notes", []).append(f"scene {i}: no GPU, presenter shown as a still")
        elif sc.kind == "presenter":
            from .presenter import talk
            if not (sc.portrait and Path(sc.portrait).exists()):
                from .portrait import portrait
                sc.portrait = str(portrait(sc.portrait_prompt, Path(sc.portrait or work / f"s{i}_portrait.png"), seed=i))
            raw = talk(Path(sc.portrait), Path(line_wav), work / f"s{i}_talk.mp4", sc.prompt, engine=spec.engine)
            visuals.video_clip(raw, scene_d, v)
        elif sc.kind == "still":
            if not (sc.image and Path(sc.image).exists()):
                if not sc.image_prompt:
                    raise RuntimeError(f"scene {i}: missing image {sc.image}")
                from .portrait import portrait
                sc.image = str(portrait(sc.image_prompt, Path(sc.image or work / f"s{i}_still.png"), seed=100 + i))
            visuals.still_clip(Path(sc.image), scene_d, v, seed=i)
        elif sc.kind == "clip":
            visuals.video_clip(Path(sc.video), scene_d, v, start=sc.start)
        else:
            raise ValueError(f"unknown scene kind {sc.kind}")
        scene_vids.append(v)
        report["scenes"].append({"kind": sc.kind, "seconds": round(scene_d, 2)})
        t += scene_d

    # 3. end card
    card_seconds = MUSIC_CARD_SECONDS if spec.music else SILENT_CARD_SECONDS
    card_v = visuals.color_card(card_seconds, work / "card.mp4", spec.card_color,
                                Path(spec.card_image) if spec.card_image else None)
    scene_vids.append(card_v)
    scene_auds.append(_silence(card_seconds, work / "card.wav"))
    card_start, total = t, t + card_seconds

    picture = _concat(scene_vids, work / "picture.mp4", "video")
    voice = _concat(scene_auds, work / "voice.wav", "audio")

    # 4. captions: real word timings if whisper is available, else spread over each known span
    words = captions.whisper_words(voice, spec.lang)
    timing = "whisper" if words else "script-timed"
    if not words:
        words = [w for line, s, e in spans for w in captions.word_times(line, s, e)]
    ass = captions.build_ass(work / "captions.ass", words, total, spec.label,
                             (spec.card_title, spec.card_sub) if spec.card_title else None, card_start)

    # 5. mix: music ducked under the voice, then loudness to -14 LUFS
    if spec.music:
        mix = (f"[1:a]aloop=loop=-1:size=2e9,atrim=0:{total:.3f},volume={spec.music_db}dB,"
               f"afade=t=out:st={max(0, total-1.8):.3f}:d=1.8[m];"
               f"[0:a]asplit=2[v1][v2];[m][v1]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=400[md];"
               f"[v2][md]amix=inputs=2:normalize=0:duration=first[mx]")
        pre_in = ["-i", voice, "-i", spec.music]
    else:
        mix, pre_in = "[0:a]anull[mx]", ["-i", voice]
    premix = work / "premix.wav"
    run(["ffmpeg", "-y", "-v", "error", *pre_in, "-filter_complex", mix, "-map", "[mx]", "-ar", SR, "-ac", 2, premix])
    ln = _loudnorm_args(premix, "")

    # 6. final encode: picture + captions + mixed audio
    run(["ffmpeg", "-y", "-v", "error", "-i", picture, "-i", premix,
         "-vf", f"ass={ass}", "-af", ln, "-map", "0:v", "-map", "1:a",
         "-c:v", "libx264", "-preset", "medium", "-crf", 19, "-pix_fmt", "yuv420p", "-r", FPS,
         "-c:a", "aac", "-b:a", "192k", "-ar", SR, "-movflags", "+faststart", "-shortest", out_mp4])
    report.update(seconds=round(duration(out_mp4), 2), output=str(out_mp4), captions=timing)
    return report
