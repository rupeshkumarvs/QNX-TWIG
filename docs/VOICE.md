# Voice agent

`twig voice` and the console's **Voice** view: speech in, the same assistant as typing, speech out. Open models from
Hugging Face, on the host. Nothing here runs on a QNX target and no QNX audio stack is used or claimed.

## What works, and what is optional

| Part | Engine | Needs | Status here |
|---|---|---|---|
| Speech to text | faster-whisper (CTranslate2) with Systran/deepdml Whisper models: tiny, base, small, medium, large-v3, large-v3-turbo | `pip install faster-whisper`, `twig voice pull whisper-small-ct2` | exercised end to end |
| Speech to text | whisper.cpp CLI with `ggml-*` models from `ggerganov/whisper.cpp` | the `whisper-cli` binary | adapter written; no binary here, so not run |
| Text to speech | Piper, every voice in `rhasspy/piper-voices` (about 40 languages, 190 voices) | `pip install piper-tts`, `twig voice pull piper-hi_IN-pratham-medium` | exercised end to end |
| Catalogue only | Kokoro-82M, AI4Bharat IndicConformer, MMS language-ID | their own packages | downloadable, **no adapter** in this module |

Whisper recognises about 99 languages. Spoken replies exist only for languages with an installed Piper voice. The
assistant's intents are written for English, Hindi and Tamil: any other language is transcribed and answered in English,
and the reply says so. Tiny models are weak on non-English speech; use `whisper-small-ct2` or `whisper-large-v3-turbo-ct2`.

## Commands

```bash
python3 -m twig voice status                     # engines, installed models, languages
python3 -m twig voice models --lang hi           # catalogue (STT, Piper voices, others)
python3 -m twig voice pull whisper-small-ct2     # download from huggingface.co, verify size and SHA-256
python3 -m twig voice pull piper-hi_IN-pratham-medium
python3 -m twig voice say "तीन अनुमोदन प्रतीक्षा में हैं" --lang hi -o hi.wav
python3 -m twig voice listen hi.wav --lang hi
```

Models are stored under `$TWIG_HOME/models/voice` and are never committed. A pull verifies every file against the hub's
own listing and refuses a mismatch. Licences are read from the hub; non-commercial or restricted ones (for example the
MMS models, `cc-by-nc-4.0`) are refused until you pass `--accept-license`. Downloading is CLI-only: the web console can
list and use models but cannot start a multi-gigabyte download.

## API (all behind sign-in)

`GET /api/voice/status`, `GET /api/voice/models?kind=&lang=`, `POST /api/voice/speak {text, lang}`,
`POST /api/voice/turn {audio_b64 | text, lang, speak}`. A missing model or engine returns HTTP 409 with the reason; no
transcript or audio is ever invented.

## Safety

The voice agent adds no authority. It calls the same assistant, so anything that changes what a target runs still waits
for an approver's explicit confirm. Audio is decoded in memory, never written to disk or the journal; the journal records
`voice_turn` with the engines, the language and `audio_stored: false`.
