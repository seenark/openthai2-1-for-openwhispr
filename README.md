# openthai2-1-for-openwhispr

Use the [OpenThai 2.1 ASR Streaming](https://openthai.ai/openthai2p1-asr-streaming) model ([weights on Hugging Face](https://huggingface.co/iapp/OpenThai2.1-ASR-Streaming-20261202)) as the speech-to-text engine of [OpenWhispr](https://github.com/OpenWhispr/openwhispr) (macOS app) for Thai dictation, fully on-device.

## How it works

OpenWhispr's Self-Hosted transcription mode POSTs `multipart/form-data` to `{Server URL}/audio/transcriptions` and reads `{"text": "..."}`. OpenThai's bundled server (`serve/` in the HF repo) exposes `POST /v1/transcribe` and `WS /v1/live` instead. A small Python Shim translates between them:

```
OpenWhispr -> shim (localhost:8765, OpenAI format) -> OpenThai server (localhost:18081, /v1/transcribe) -> text back as {"text": "..."}
```

The Shim is based on OpenWhispr's `examples/custom-asr-shim/shim_template.py` (stdlib only, needs ffmpeg); only its `transcribe()` function is replaced. Audio must be 16 kHz mono; the shim transcodes it with ffmpeg. Language prompt: `th-mix` (English words kept in Latin script) or `th-TH` (all Thai script).

## Setup (Apple silicon)

Requirements: [mise](https://mise.jdx.dev), `ffmpeg` on the PATH (`brew install ffmpeg`), about 6 GB of free disk.

```sh
mise install        # uv, Python 3.12, hf
mise run setup      # .venv with PyTorch 2.13 + NeMo (pinned commit), downloads the model
mise run run        # OpenThai server (:18081, Apple GPU) + Shim (:8765), foreground, Ctrl+C stops both
```

`mise run serve` and `mise run shim` start them separately; `mise run test` runs the Shim tests. `setup` downloads only `openthai2.0-asr-streaming_raw.nemo` (2.56 GB) and `serve/` from the pinned Hugging Face revision into `openthai/` (git-ignored), not the full 10.3 GB repo. Use `CHINDA_DEVICE=cpu mise run serve` to fall back to the CPU. The first start takes about 20 s to load the model once the files are cached.

Then in OpenWhispr: Settings -> Transcription -> Self-Hosted -> Server URL `http://localhost:8765`. Note Recording has its own Self-Hosted settings; set the same URL there.

## Language prompt

The Shim reads the **Model** field in OpenWhispr's Self-Hosted settings (Dictation and Note Recording each have their own):

| Model | Language prompt |
|---|---|
| `th-mix` | English words kept in Latin letters |
| `th-TH` | everything in Thai script |
| empty or anything else | `OPENTHAI_LANG` (default `th-mix`) |

Switching needs no restart. OpenWhispr's own `language` and `prompt` (custom dictionary) fields are ignored.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `OPENTHAI_LANG` | `th-mix` | default Language prompt |
| `OPENTHAI_URL` | `http://127.0.0.1:18081` | OpenThai server |
| `OPENTHAI_MODE` | `standard` | OpenThai server mode |
| `OPENTHAI_LATENCY_MS` | `560` | latency setting (80, 320, 560, 1120) |
| `OPENTHAI_TIMEOUT_S` | `60` | Shim to OpenThai server timeout |
| `SHIM_PORT` | `8765` | Shim port (listens on 127.0.0.1 only) |
| `CHINDA_DEVICE` | `mps` | `mps` (Apple GPU) or `cpu` for the OpenThai server |

The Shim returns 400 for a request without audio, 413 for a body over about 25 MB, and 502 when the OpenThai server is unreachable, times out or errors.

## Measured speed

Measured on an Apple M1 Max (64 GB), `mode=standard`, warm runs, 3 each; real-time factor = audio seconds / server processing time. Test audio was macOS `say` Thai speech, so treat it as indicative.

| Device | 6.8 s clip | 46 s clip |
|---|---|---|
| Apple GPU (`mps`) | about 11x | about 13x |
| CPU (1 thread) | about 2.0x | about 2.75x |

Through the Shim with a webm/opus upload: a 4 s chunk returned in about 0.5 s, a 6.8 s clip in about 2 s, a 46 s clip in about 4.7 s (curl wall time, includes ffmpeg). GPU and CPU gave byte-identical text on the long clip. The model card's M3 Max figures (about 40x GPU) were not reproduced on this machine.

## Verification status

Tested: Shim behaviour (22 automated tests), the Shim plus real OpenThai server with real audio via `curl`. Not yet tested: the OpenWhispr app itself (Dictation and Note Recording in the GUI), including which Model value it sends when the field is blank.

## Limits

- OpenWhispr Self-Hosted is batch HTTP only, so there is no live streaming text while speaking.
- Output has no spaces between Thai words and almost no punctuation; numbers are digits; fillers are dropped.
- The OpenThai server has no authentication: keep it, and the Shim, on localhost.
- Speaker labels in Note Recording come from OpenWhispr's own on-device diarization, not from this project.
- The model is not trained on 8 kHz phone audio; accuracy drops with distant microphones and noise.
- License: OpenThai Community License 1.1 (free for research, personal and commercial use by organisations up to USD 10M annual revenue). Built on NVIDIA Nemotron 3.5 ASR Streaming 0.6B (OpenMDW-1.1). Not OSI open source. Model weights are downloaded, never redistributed here.

## Credits

`shim/shim.py` is derived from OpenWhispr's `examples/custom-asr-shim/shim_template.py` (MIT).
