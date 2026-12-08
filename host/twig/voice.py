"""Voice agent: speech in, the existing assistant, speech out. Open models from Hugging Face, run on the host.

What this is, and is not:
- Models are downloaded on request from huggingface.co into $TWIG_HOME/models/voice (never committed to git),
  size- and SHA-256-verified against the hub's own file listing. Licences are shown; non-commercial ones need --accept-license.
- Speech-to-text engines: faster-whisper (CTranslate2) and the whisper.cpp CLI. Text-to-speech engine: Piper.
  Each is an OPTIONAL dependency (pip install faster-whisper piper-tts). Without it the engine reports "not installed";
  nothing is faked. Catalogue entries whose engine has no adapter here (Kokoro, MMS-TTS, IndicConformer) are listed
  as such and can be downloaded, but not run by this module.
- Language coverage: Whisper recognises ~99 languages. Piper has voices for ~40. Intents (what the assistant understands)
  are written for English, Hindi and Tamil; other languages are transcribed and spoken back, but the assistant answers
  in English and says so.
- The voice agent adds NO authority. It only calls the same assistant as typing; an approval still needs an approver's
  explicit "confirm", exactly as before. Audio is never stored; the journal records the engines used and the language.
- Runs on the host (Linux/macOS). Nothing here runs on a QNX target, and no QNX audio stack is used or claimed.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import wave

from .store import HOME

HUB = "https://huggingface.co"
MODELS = os.path.join(HOME, "models", "voice")
UA = {"User-Agent": "twig-voice/1"}
NC = ("cc-by-nc", "cc-by-nc-4.0", "cc-by-nc-sa-4.0", "cpml", "other")   # licences that forbid commercial use or need reading

# Whisper's 99 languages (ISO 639-1 where one exists)
WHISPER_LANGS = {
    "en": "English", "zh": "Chinese", "de": "German", "es": "Spanish", "ru": "Russian", "ko": "Korean", "fr": "French", "ja": "Japanese",
    "pt": "Portuguese", "tr": "Turkish", "pl": "Polish", "ca": "Catalan", "nl": "Dutch", "ar": "Arabic", "sv": "Swedish", "it": "Italian",
    "id": "Indonesian", "hi": "Hindi", "fi": "Finnish", "vi": "Vietnamese", "he": "Hebrew", "uk": "Ukrainian", "el": "Greek", "ms": "Malay",
    "cs": "Czech", "ro": "Romanian", "da": "Danish", "hu": "Hungarian", "ta": "Tamil", "no": "Norwegian", "th": "Thai", "ur": "Urdu",
    "hr": "Croatian", "bg": "Bulgarian", "lt": "Lithuanian", "la": "Latin", "mi": "Maori", "ml": "Malayalam", "cy": "Welsh", "sk": "Slovak",
    "te": "Telugu", "fa": "Persian", "lv": "Latvian", "bn": "Bengali", "sr": "Serbian", "az": "Azerbaijani", "sl": "Slovenian", "kn": "Kannada",
    "et": "Estonian", "mk": "Macedonian", "br": "Breton", "eu": "Basque", "is": "Icelandic", "hy": "Armenian", "ne": "Nepali", "mn": "Mongolian",
    "bs": "Bosnian", "kk": "Kazakh", "sq": "Albanian", "sw": "Swahili", "gl": "Galician", "mr": "Marathi", "pa": "Punjabi", "si": "Sinhala",
    "km": "Khmer", "sn": "Shona", "yo": "Yoruba", "so": "Somali", "af": "Afrikaans", "oc": "Occitan", "ka": "Georgian", "be": "Belarusian",
    "tg": "Tajik", "sd": "Sindhi", "gu": "Gujarati", "am": "Amharic", "yi": "Yiddish", "lo": "Lao", "uz": "Uzbek", "fo": "Faroese",
    "ht": "Haitian Creole", "ps": "Pashto", "tk": "Turkmen", "nn": "Nynorsk", "mt": "Maltese", "sa": "Sanskrit", "lb": "Luxembourgish",
    "my": "Myanmar", "bo": "Tibetan", "tl": "Tagalog", "mg": "Malagasy", "as": "Assamese", "tt": "Tatar", "haw": "Hawaiian", "ln": "Lingala",
    "ha": "Hausa", "ba": "Bashkir", "jw": "Javanese", "su": "Sundanese", "yue": "Cantonese",
}

# (id, repo, engine, kind, files-or-"*", note). Sizes and hashes are read from the hub at pull time, not typed here.
STT = [
    ("whisper-tiny-ct2", "Systran/faster-whisper-tiny", "faster-whisper", "~75 MB, fastest"),
    ("whisper-base-ct2", "Systran/faster-whisper-base", "faster-whisper", "~145 MB"),
    ("whisper-small-ct2", "Systran/faster-whisper-small", "faster-whisper", "~480 MB, good balance"),
    ("whisper-medium-ct2", "Systran/faster-whisper-medium", "faster-whisper", "~1.5 GB"),
    ("whisper-large-v3-ct2", "Systran/faster-whisper-large-v3", "faster-whisper", "~3 GB, best accuracy"),
    ("whisper-large-v3-turbo-ct2", "deepdml/faster-whisper-large-v3-turbo-ct2", "faster-whisper", "~1.6 GB, near large-v3 accuracy, much faster"),
]
STT_CPP = [(f"whisper-{n}-cpp", "ggerganov/whisper.cpp", "whisper.cpp", f"ggml-{n}.bin", note) for n, note in (
    ("tiny-q5_1", "32 MB"), ("base-q5_1", "60 MB"), ("small-q5_1", "190 MB"), ("medium-q5_0", "540 MB"), ("large-v3-turbo-q5_0", "574 MB"), ("large-v3-q5_0", "1.1 GB"))]
OTHER = [   # downloadable, but this module has no adapter to run them
    ("kokoro-82m", "hexgrad/Kokoro-82M", "kokoro", "tts", "82M-parameter multi-voice TTS (en, ja, zh, es, fr, hi, it, pt); needs the kokoro package"),
    ("indic-conformer-600m", "ai4bharat/indic-conformer-600m-multilingual", "transformers", "stt", "ASR for 22 Indian languages; needs transformers/onnx"),
    ("mms-lid-126", "facebook/mms-lid-126", "transformers", "lid", "spoken-language identification, 126 languages"),
]


def _get(url: str, timeout: int = 30):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout)


def _json(url: str):
    with _get(url) as r:
        return json.load(r)


def repo_info(repo: str) -> dict:
    d = _json(f"{HUB}/api/models/{repo}")
    lic = (d.get("cardData") or {}).get("license") or next((t[8:] for t in d.get("tags", []) if t.startswith("license:")), "unknown")
    return {"repo": repo, "license": lic, "sha": d.get("sha"), "files": [s["rfilename"] for s in d.get("siblings", [])]}


def tree(repo: str, path: str = "") -> list[dict]:
    """File sizes and SHA-256 (LFS oid) from the hub's own listing, used to verify downloads."""
    out, url = [], f"{HUB}/api/models/{repo}/tree/main/{path}?recursive=1"
    while url:
        with _get(url) as r:
            out += json.load(r)
            nxt = re.search(r'<([^>]+)>;\s*rel="next"', r.headers.get("Link", ""))
            url = nxt.group(1) if nxt else None
    return [f for f in out if f.get("type") == "file"]


def piper_voices(refresh: bool = False) -> list[dict]:
    """Every Piper voice on the hub, grouped from file names like en/en_US/lessac/low/en_US-lessac-low.onnx. Cached for a day."""
    cache = os.path.join(MODELS, "piper-index.json")
    if not refresh and os.path.exists(cache) and time.time() - os.path.getmtime(cache) < 86400:
        with open(cache) as f:
            return json.load(f)
    voices = {}
    for f in repo_info("rhasspy/piper-voices")["files"]:
        m = re.fullmatch(r"(\w+)/(\w+)/([\w.]+)/(\w+)/(\w+-[\w.]+-\w+)\.onnx(\.json)?", f)
        if m:
            lang, loc, name, q, vid = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
            v = voices.setdefault(vid, {"id": "piper-" + vid, "repo": "rhasspy/piper-voices", "engine": "piper", "kind": "tts", "lang": lang, "locale": loc,
                                        "voice": name, "quality": q, "files": [], "license": "mit (voice licences vary: see each MODEL_CARD)"})
            v["files"].append(f)
    out = sorted(voices.values(), key=lambda v: (v["lang"], v["locale"], v["voice"], v["quality"]))
    os.makedirs(MODELS, exist_ok=True)
    with open(cache, "w") as f:
        json.dump(out, f)
    return out


def catalog(online: bool = False) -> list[dict]:
    cat = []
    for i, repo, eng, note in STT:
        cat.append({"id": i, "repo": repo, "engine": eng, "kind": "stt", "files": "*", "lang": "multi", "languages": len(WHISPER_LANGS), "note": note, "license": "mit"})
    for i, repo, eng, fn, note in STT_CPP:
        cat.append({"id": i, "repo": repo, "engine": eng, "kind": "stt", "files": [fn], "lang": "multi", "languages": len(WHISPER_LANGS), "note": note, "license": "mit"})
    for i, repo, eng, kind, note in OTHER:
        cat.append({"id": i, "repo": repo, "engine": eng, "kind": kind, "files": "*", "lang": "multi", "note": note, "adapter": False,
                    "license": "see model card"})
    cache = os.path.join(MODELS, "piper-index.json")
    if online or os.path.exists(cache):
        try:
            cat += piper_voices()
        except (urllib.error.URLError, OSError, ValueError):
            pass
    return cat


def find(model_id: str) -> dict:
    for m in catalog(online=model_id.startswith("piper-")):
        if m["id"] == model_id:
            return m
    raise KeyError(f"no such model: {model_id} (see `twig voice models`)")


def model_dir(model_id: str) -> str:
    return os.path.join(MODELS, re.sub(r"[^\w.-]", "_", model_id))


def installed() -> dict[str, dict]:
    out = {}
    if os.path.isdir(MODELS):
        for d in sorted(os.listdir(MODELS)):
            mf = os.path.join(MODELS, d, "twig-model.json")
            if os.path.exists(mf):
                with open(mf) as f:
                    out[d] = json.load(f)
    return out


def pull(model_id: str, accept_license: bool = False, progress=None) -> dict:
    """Download one model, verifying every file's size and SHA-256 against the hub listing. Resumes partial files."""
    m = find(model_id)
    info = repo_info(m["repo"])
    if info["license"].lower().startswith(NC) and not accept_license:
        raise PermissionError(f"{m['repo']} is licensed {info['license']} (non-commercial or restricted); re-run with --accept-license if that suits your use")
    listing = {f["path"]: f for f in tree(m["repo"])}
    if m["engine"] == "faster-whisper":
        want = [p for p in listing if p in ("model.bin", "config.json", "tokenizer.json", "vocabulary.json", "vocabulary.txt", "preprocessor_config.json")]
    elif isinstance(m["files"], list):
        want = m["files"]
    elif m["engine"] == "kokoro":
        want = [p for p in listing if p in ("config.json", "kokoro-v1_0.pth") or p.startswith("voices/")]
    else:
        want = [p for p in listing if "/" not in p and not p.startswith(".") and not p.endswith(".md")]
    d = model_dir(model_id)
    os.makedirs(d, exist_ok=True)
    got = []
    for rel in want:
        meta = listing.get(rel)
        if not meta:
            raise FileNotFoundError(f"{m['repo']} has no file {rel}")
        dest = os.path.join(d, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        size, sha = meta.get("size"), (meta.get("lfs") or {}).get("oid")
        if os.path.exists(dest) and os.path.getsize(dest) == size and (not sha or _sha(dest) == sha):
            got.append({"file": rel, "bytes": size, "sha256": sha, "cached": True})
            continue
        part = dest + ".part"
        have = os.path.getsize(part) if os.path.exists(part) else 0
        req = urllib.request.Request(f"{HUB}/{m['repo']}/resolve/main/{rel}", headers={**UA, **({"Range": f"bytes={have}-"} if have else {})})
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "ab" if have and r.status == 206 else "wb") as o:
            done = have if r.status == 206 else 0
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                o.write(b)
                done += len(b)
                if progress:
                    progress(rel, done, size)
        if size is not None and os.path.getsize(part) != size:
            raise OSError(f"{rel}: got {os.path.getsize(part)} bytes, the hub lists {size}")
        if sha and _sha(part) != sha:
            os.remove(part)
            raise OSError(f"{rel}: SHA-256 does not match the hub's listing; file removed")
        os.replace(part, dest)
        got.append({"file": rel, "bytes": size, "sha256": sha, "cached": False})
    rec = {**{k: v for k, v in m.items() if k != "files"}, "license_checked": info["license"], "revision": info["sha"], "files": got, "pulled_at": int(time.time())}
    with open(os.path.join(d, "twig-model.json"), "w") as f:
        json.dump(rec, f, indent=1)
    return rec


def _sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def remove(model_id: str) -> bool:
    d = model_dir(model_id)
    if os.path.isdir(d) and os.path.realpath(d).startswith(os.path.realpath(MODELS) + os.sep):
        shutil.rmtree(d)
        return True
    return False


# ------------------------------------------------------------------------------------------- engines ----
def _have_py(mod: str) -> bool:
    try:
        __import__(mod)
        return True
    except Exception:
        return False


def _piper_cls():
    for mod in ("piper_tts", "piper"):
        try:
            return getattr(__import__(mod, fromlist=["PiperVoice"]), "PiperVoice")
        except Exception:
            continue
    return None


def engines() -> dict:
    cpp = next((b for b in ("whisper-cli", "whisper-cpp") if shutil.which(b)), None)
    return {
        "faster-whisper": {"role": "stt", "available": _have_py("faster_whisper"), "install": "pip install faster-whisper"},
        "whisper.cpp": {"role": "stt", "available": bool(cpp), "binary": cpp, "install": "build https://github.com/ggml-org/whisper.cpp (whisper-cli)"},
        "piper": {"role": "tts", "available": _piper_cls() is not None or bool(shutil.which("piper")), "install": "pip install piper-tts"},
        "ffmpeg": {"role": "audio decode", "available": bool(shutil.which("ffmpeg")), "install": "apt install ffmpeg (optional: converts webm/ogg/mp3 to wav)"},
    }


def status() -> dict:
    inst = installed()
    return {"engines": engines(), "installed": {k: {"engine": v["engine"], "kind": v["kind"], "repo": v["repo"], "lang": v.get("lang"), "license": v.get("license_checked")} for k, v in inst.items()},
            "stt_languages": WHISPER_LANGS, "tts_languages": sorted({v["lang"] for v in inst.values() if v["kind"] == "tts"}),
            "models_dir": MODELS, "note": __doc__.strip().splitlines()[0]}


_CACHE: dict = {}


def _stt_model(prefer: str | None = None):
    inst = installed()
    ids = [i for i, v in inst.items() if v["kind"] == "stt" and v["engine"] == "faster-whisper"]
    if prefer and prefer in ids:
        ids = [prefer]
    if not ids:
        return None, None
    if not _have_py("faster_whisper"):
        return None, "faster-whisper is not installed (pip install faster-whisper)"
    i = ids[0]
    if i not in _CACHE:
        from faster_whisper import WhisperModel
        _CACHE[i] = WhisperModel(model_dir(i), device="cpu", compute_type="int8")
    return (i, _CACHE[i]), None


def _pcm(data: bytes):
    """Decode whatever the browser recorded (webm/ogg/mp3/wav) to 16 kHz mono float32 samples, in memory."""
    import numpy as np
    if shutil.which("ffmpeg"):
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", "pipe:0", "-f", "f32le", "-ar", "16000", "-ac", "1", "pipe:1"], input=data, capture_output=True, timeout=60)
        if r.returncode:
            raise ValueError("could not decode the audio: " + r.stderr.decode("utf-8", "replace")[:200])
        return np.frombuffer(r.stdout, dtype=np.float32)
    try:
        with wave.open(io.BytesIO(data)) as w:
            if w.getframerate() != 16000 or w.getnchannels() != 1 or w.getsampwidth() != 2:
                raise ValueError("without ffmpeg, audio must be 16 kHz mono 16-bit WAV")
            return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    except wave.Error:
        raise ValueError("install ffmpeg to decode this audio format") from None


def _wav16(data: bytes) -> str:
    """Same decode, written to a temporary 16 kHz WAV for CLI engines; the caller removes it."""
    import numpy as np
    pcm = (np.clip(_pcm(data), -1, 1) * 32767).astype(np.int16)
    f = tempfile.NamedTemporaryFile(delete=False, suffix=".wav")
    with wave.open(f, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm.tobytes())
    return f.name


def transcribe(data: bytes, lang: str | None = None, model: str | None = None) -> dict:
    """Audio bytes -> text, language and the engine that did it. {"blocked": reason} when no installed model can run."""
    if len(data) > 10 * 1024 * 1024:
        raise ValueError("audio too large (10 MB limit)")
    got, why = _stt_model(model)
    if got is None:
        eng = engines()
        cpp = [i for i, v in installed().items() if v["engine"] == "whisper.cpp"]
        if cpp and eng["whisper.cpp"]["available"]:
            return _cpp(data, lang, cpp[0], eng["whisper.cpp"]["binary"])
        return {"blocked": why or "no speech-to-text model installed: run `twig voice pull whisper-tiny-ct2` (and `pip install faster-whisper`)"}
    mid, wm = got
    pcm = _pcm(data)
    t0 = time.time()
    segs, info = wm.transcribe(pcm, language=lang if lang in WHISPER_LANGS else None, vad_filter=True, beam_size=1)
    text = " ".join(s.text.strip() for s in segs).strip()
    return {"text": text, "lang": info.language, "lang_prob": round(float(info.language_probability), 3), "engine": "faster-whisper", "model": mid,
            "seconds": round(time.time() - t0, 2), "audio_s": round(float(info.duration), 2)}


def _cpp(data, lang, mid, binary):
    wav = _wav16(data)
    try:
        f = [x["file"] for x in installed()[mid]["files"] if x["file"].endswith(".bin")][0]
        r = subprocess.run([binary, "-m", os.path.join(model_dir(mid), f), "-f", wav, "-l", lang or "auto", "-nt", "-np"], capture_output=True, timeout=300)
    finally:
        os.remove(wav)
    if r.returncode:
        return {"blocked": "whisper.cpp failed: " + r.stderr.decode("utf-8", "replace")[:200]}
    return {"text": r.stdout.decode("utf-8", "replace").strip(), "lang": lang or "auto", "engine": "whisper.cpp", "model": mid}


def voice_for(lang: str, prefer: str | None = None) -> dict | None:
    """The best installed Piper voice for a language code (higher quality first)."""
    rank = {"high": 3, "medium": 2, "low": 1, "x_low": 0}
    vs = [(rank.get(v.get("quality", ""), 0), i, v) for i, v in installed().items() if v["kind"] == "tts" and v["engine"] == "piper" and v.get("lang") == lang]
    if prefer:
        vs = [x for x in vs if x[1] == prefer] or vs
    if not vs:
        return None
    _, i, v = sorted(vs, key=lambda x: -x[0])[0]
    return {**v, "id": i, "dir": model_dir(i)}


def synthesize(text: str, lang: str = "en", voice: str | None = None) -> dict:
    """Text -> 16-bit WAV bytes (base64 in `audio_b64`). {"blocked": reason} when there is no installed voice or engine."""
    text = text.strip()[:600]
    if not text:
        raise ValueError("nothing to say")
    v = voice_for(lang, voice)
    if v is None:
        have = sorted({x["lang"] for x in installed().values() if x["kind"] == "tts"})
        return {"blocked": f"no installed voice for '{lang}' (installed: {', '.join(have) or 'none'}); `twig voice models --lang {lang}` lists Piper voices"}
    onnx = next(f["file"] for f in v["files"] if f["file"].endswith(".onnx"))
    path = os.path.join(v["dir"], onnx)
    cls = _piper_cls()
    t0 = time.time()
    buf = io.BytesIO()
    if cls is not None:
        key = ("piper", path)
        if key not in _CACHE:
            _CACHE[key] = cls.load(path)
        with wave.open(buf, "wb") as w:
            _CACHE[key].synthesize_wav(text, w)
    elif shutil.which("piper"):
        r = subprocess.run(["piper", "--model", path, "--output_file", "-"], input=text.encode(), capture_output=True, timeout=120)
        if r.returncode:
            return {"blocked": "piper failed: " + r.stderr.decode("utf-8", "replace")[:200]}
        buf.write(r.stdout)
    else:
        return {"blocked": "piper is not installed (pip install piper-tts)"}
    wavb = buf.getvalue()
    with wave.open(io.BytesIO(wavb)) as w:
        dur = w.getnframes() / float(w.getframerate())
    return {"audio_b64": base64.b64encode(wavb).decode(), "mime": "audio/wav", "engine": "piper", "voice": v["id"], "lang": lang, "seconds": round(time.time() - t0, 2), "audio_s": round(dur, 2)}


# ------------------------------------------------------------------------------------------ the agent ----
ASSISTANT_LANGS = ("en", "hi", "ta")


def turn(sys_, user: dict, audio: bytes | None = None, text: str | None = None, lang: str | None = None, speak: bool = True) -> dict:
    """One spoken turn: audio (or text) -> transcript -> the assistant (same one as typing) -> reply text -> reply audio.
    Never approves anything by itself: a pending approval needs the assistant's explicit confirm step."""
    heard = {"text": (text or "").strip(), "lang": lang, "engine": "typed"} if audio is None else transcribe(audio, lang)
    if heard.get("blocked"):
        return {"blocked": heard["blocked"], "stage": "speech-to-text"}
    spoken = (heard.get("text") or "").strip()
    if not spoken:
        return {"heard": heard, "reply": None, "note": "nothing was recognised"}
    said_lang = heard.get("lang") or lang or "en"
    a_lang = said_lang if said_lang in ASSISTANT_LANGS else "en"
    reply = sys_.assistant.handle(spoken[:1000], user, a_lang)
    out = {"heard": heard, "lang": said_lang, "assistant_lang": a_lang, "reply": reply,
           "note": None if said_lang in ASSISTANT_LANGS else f"the assistant's intents are written for en/hi/ta; '{said_lang}' was transcribed and answered in English"}
    tts = synthesize(reply["say"], a_lang) if speak and reply.get("say") else None
    if tts and tts.get("blocked"):
        out["speech_blocked"] = tts["blocked"]
    elif tts:
        out["speech"] = tts
    sys_.journal.append("voice_turn", actor=user["id"], stt=heard.get("engine"), stt_model=heard.get("model"), lang=said_lang,
                        intent=reply.get("intent"), tts=(tts or {}).get("engine"), audio_stored=False)
    return out
