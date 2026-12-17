# openthai2-1-for-openwhispr

Use the [OpenThai 2.1 ASR Streaming](https://openthai.ai/openthai2p1-asr-streaming) model ([weights on Hugging Face](https://huggingface.co/iapp/OpenThai2.1-ASR-Streaming-20261202)) as the speech-to-text engine of [OpenWhispr](https://github.com/OpenWhispr/openwhispr) (macOS app) for Thai dictation, fully on-device.

## How it works

OpenWhispr's Self-Hosted transcription mode POSTs `multipart/form-data` to `{Server URL}/audio/transcriptions` and reads `{"text": "..."}`. OpenThai's bundled server (`serve/` in the HF repo) exposes `POST /v1/transcribe` and `WS /v1/live` instead. A small Python shim translates between them:

```
OpenWhispr -> shim (localhost:8765, OpenAI format) -> OpenThai server (localhost:18081, /v1/transcribe) -> text back as {"text": "..."}
```

The shim is based on OpenWhispr's `examples/custom-asr-shim/shim_template.py` (stdlib only, needs ffmpeg); only its `transcribe()` function is replaced. Audio must be 16 kHz mono; the shim transcodes it with ffmpeg. Language prompt: `th-mix` (English words kept in Latin script) or `th-TH` (all Thai script).

## Setup (Apple silicon)

1. Create a Python 3.12 venv with uv. Install PyTorch (CPU/MPS wheel, not cu130) and NeMo toolkit pinned to commit `cf724ac337d1ebc7d0dda1e23fb80916f52927a5` (`nemo-toolkit[asr] @ git+https://github.com/NVIDIA-NeMo/Speech.git@cf724ac337d1ebc7d0dda1e23fb80916f52927a5`).
2. `hf download iapp/OpenThai2.1-ASR-Streaming-20261202` (two `.nemo` files, 2.56 GB each).
3. Run the server: `CHINDA_DEVICE=mps CHINDA_PRELOAD=1 python -m uvicorn app:app --host 127.0.0.1 --port 18081`. On an M3 Max, MPS runs about 40x real time vs about 6x on one CPU thread.
4. Run the shim on `localhost:8765`.
5. In OpenWhispr: Settings -> Transcription -> Self-Hosted -> Server URL `http://localhost:8765`.

(Exact commands will be filled in as they are verified during implementation.)

## Limits

- OpenWhispr Self-Hosted is batch HTTP only, so there is no live streaming text while speaking.
- Output has no spaces between Thai words and almost no punctuation; numbers are digits; fillers are dropped.
- The bundled server has no authentication: bind it to localhost only.
- Model license: OpenThai Community License 1.0 (free for research, personal, and commercial use up to USD 10M annual revenue). Built on NVIDIA Nemotron 3.5 ASR Streaming 0.6B (OpenMDW-1.1). Not OSI open source.
- The model is not trained on 8 kHz phone audio; accuracy drops with distant microphones and noise.

## Status

Planning. Implementation is tracked with beads issues.
