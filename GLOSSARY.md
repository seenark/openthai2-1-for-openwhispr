# openthai2-1-for-openwhispr

Glue that lets OpenWhispr use the OpenThai 2.1 ASR model for Thai speech-to-text on the same machine.

## Language

**OpenWhispr**:
The macOS dictation app that records audio and asks a transcription endpoint for text.

**OpenThai server**:
The reference ASR service shipped in the model's Hugging Face repo, listening on `:18081`.
_Avoid_: server (alone), backend, ASR server

**Shim**:
The small translator we write that accepts OpenWhispr's OpenAI-format request on `:8765` and forwards it to the OpenThai server.
_Avoid_: proxy, adapter, bridge, server (alone)

**Server URL**:
The OpenWhispr Self-Hosted setting; in this project it always points at the shim, never at the OpenThai server.

**Mode**:
An OpenThai server decoding policy: `standard`, `conversation`, or `meeting`. This project uses `standard`.

**Language prompt**:
The `th-mix` (English words in Latin letters) or `th-TH` (everything in Thai script) value that tells the model how to write its output.
_Avoid_: language, locale

**Latency setting**:
The streaming look-ahead in milliseconds (80, 320, 560, 1120) chosen at decode time. This project uses 560.

**Dictation**:
Short push-to-talk speech that OpenWhispr transcribes and pastes.

**Note Recording**:
OpenWhispr's meeting feature, which sends 3-6 second audio chunks to its own configured endpoint and labels speakers itself. Named as the app names it; "meeting" alone means only the OpenThai server's `meeting` Mode.
_Avoid_: meeting (alone), meeting transcription
