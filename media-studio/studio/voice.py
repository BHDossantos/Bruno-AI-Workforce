"""Text to speech with Chatterbox (Resemble AI, MIT licence, 23 languages incl. it/es/pt/en).

A brand voice is a 10-20 s reference clip (assets/voices/<brand>.wav). Chatterbox clones
its timbre zero-shot, so each brand keeps one consistent presenter voice with no per-call fee.
Only use reference clips we have the rights to: a voice we designed, a hired voice actor
with a signed release, or Bruno himself. Never clone a real person without consent.

Chatterbox embeds Resemble's inaudible Perth watermark in every file; we keep it on.
"""
from pathlib import Path

from .util import SR, configure_model_cache, run

_MODELS = {}


def _model(lang: str, device: str):
    key = (lang == "en", device)
    if key not in _MODELS:
        configure_model_cache()
        if lang == "en":
            from chatterbox.tts import ChatterboxTTS
            _MODELS[key] = ChatterboxTTS.from_pretrained(device=device)
        else:
            from chatterbox.mtl_tts import ChatterboxMultilingualTTS
            _MODELS[key] = ChatterboxMultilingualTTS.from_pretrained(device=device)
    return _MODELS[key]


def speak(text: str, out_wav: Path, lang: str = "en", voice_ref: str | None = None,
          exaggeration: float = 0.5, cfg_weight: float = 0.5, device: str | None = None) -> Path:
    """Render one line. exaggeration ~0.4-0.7 sounds conversational; cfg_weight lower = slower, calmer."""
    import torchaudio as ta
    from .util import best_device
    device = device or best_device()
    m = _model(lang, device)
    kw = dict(exaggeration=exaggeration, cfg_weight=cfg_weight)
    if voice_ref:
        kw["audio_prompt_path"] = str(voice_ref)
    if lang != "en":
        kw["language_id"] = lang
    wav = m.generate(text, **kw)
    raw = Path(out_wav).with_suffix(".raw.wav")
    ta.save(str(raw), wav, m.sr)
    # trim leading/trailing silence, resample, mono
    run(["ffmpeg", "-y", "-v", "error", "-i", raw, "-af",
         "silenceremove=start_periods=1:start_threshold=-50dB,areverse,"
         "silenceremove=start_periods=1:start_threshold=-50dB,areverse",
         "-ar", SR, "-ac", 1, out_wav])
    raw.unlink(missing_ok=True)
    return Path(out_wav)
