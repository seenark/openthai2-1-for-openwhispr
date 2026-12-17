#!/usr/bin/env python3
"""Local Shim that lets OpenWhispr's Self-Hosted transcription use the OpenThai server.

Derived from OpenWhispr's custom-asr-shim template
(https://github.com/OpenWhispr/openwhispr/tree/main/examples/custom-asr-shim),
which is released under the MIT License, Copyright (c) OpenWhispr contributors.
The HTTP handling, multipart parser and ffmpeg transcode come from that
template; transcribe() and the configuration are specific to this project.

Inbound:  POST /audio/transcriptions or /v1/audio/transcriptions (multipart).
Outbound: POST {OPENTHAI_URL}/v1/transcribe (multipart) with the 16 kHz mono WAV.

Environment:
  SHIM_PORT            listen port on 127.0.0.1 (default 8765)
  OPENTHAI_URL         OpenThai server base URL (default http://127.0.0.1:18081)
  OPENTHAI_LANG        default Language prompt, th-mix or th-TH (default th-mix)
  OPENTHAI_MODE        Mode sent to the OpenThai server (default standard)
  OPENTHAI_LATENCY_MS  Latency setting in ms (default 560)
  OPENTHAI_TIMEOUT_S   OpenThai server timeout in seconds (default 60)
"""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"
MAX_BODY_BYTES = 25 * 1024 * 1024  # reject anything larger than ~25 MB (HTTP 413)
LANGS = {"th-th": "th-TH", "th-mix": "th-mix"}


def canonical_lang(value: str | None) -> str | None:
    """Return th-TH or th-mix for a trimmed, case-insensitive match, else None."""
    return LANGS.get((value or "").strip().lower())


@dataclass(frozen=True)
class Config:
    port: int = 8765
    openthai_url: str = "http://127.0.0.1:18081"
    default_lang: str = "th-mix"
    mode: str = "standard"
    latency_ms: str = "560"
    timeout_s: float = 60.0
    max_body_bytes: int = MAX_BODY_BYTES

    @classmethod
    def from_env(cls, env=os.environ) -> "Config":
        raw_lang = env.get("OPENTHAI_LANG", "th-mix")
        lang = canonical_lang(raw_lang)
        if lang is None:
            raise ValueError(f"OPENTHAI_LANG must be th-TH or th-mix, got {raw_lang!r}")
        return cls(
            port=int(env.get("SHIM_PORT", "8765")),
            openthai_url=env.get("OPENTHAI_URL", cls.openthai_url).rstrip("/"),
            default_lang=lang,
            mode=env.get("OPENTHAI_MODE", cls.mode),
            latency_ms=env.get("OPENTHAI_LATENCY_MS", cls.latency_ms),
            timeout_s=float(env.get("OPENTHAI_TIMEOUT_S", "60")),
        )


class UpstreamError(Exception):
    """The OpenThai server failed; reported to OpenWhispr as HTTP 502."""


def parse_multipart_form(body: bytes, content_type: str) -> tuple[dict[str, str], dict[str, tuple[str, bytes]]]:
    """Parse multipart/form-data into (text_fields, files). files maps name -> (filename, bytes).
    Stdlib-only; works on Python 3.8-3.13+ (the cgi module was removed in 3.13)."""
    m = re.search(r'boundary="?([^";]+)"?', content_type)
    if not m:
        raise ValueError("missing multipart boundary in Content-Type")
    delim = b"--" + m.group(1).strip().encode()
    fields: dict[str, str] = {}
    files: dict[str, tuple[str, bytes]] = {}
    for chunk in body.split(delim):
        if not chunk or chunk.startswith(b"--"):  # preamble, closing delimiter
            continue
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        if chunk.endswith(b"\r\n"):
            chunk = chunk[:-2]
        if b"\r\n\r\n" not in chunk:
            continue
        raw_headers, content = chunk.split(b"\r\n\r\n", 1)
        disposition = ""
        for line in raw_headers.decode("utf-8", "replace").split("\r\n"):
            if line.lower().startswith("content-disposition:"):
                disposition = line
        name_match = re.search(r'name="([^"]*)"', disposition)
        if not name_match:
            continue
        name = name_match.group(1)
        file_match = re.search(r'filename="([^"]*)"', disposition)
        if file_match is not None:
            files[name] = (file_match.group(1), content)
        else:
            fields[name] = content.decode("utf-8", "replace")
    return fields, files


def build_multipart(fields: dict[str, str], file_field: str, filename: str,
                    content_type: str, data: bytes) -> tuple[bytes, str]:
    boundary = "----openthai-shim-" + uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
            .encode() + value.encode("utf-8") + b"\r\n"
        )
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
        f'filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n'.encode()
        + data + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def convert_audio(input_path: str) -> str:
    """Transcode any input container to 16 kHz mono PCM WAV via ffmpeg.
    Returns the path to a new temp WAV; caller owns cleanup."""
    fd, out_path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", input_path, "-ar", "16000", "-ac", "1",
             "-f", "wav", out_path],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        os.remove(out_path)
        raise
    return out_path


def transcribe(config: Config, audio_path: str, model: str) -> str:
    """Send the WAV to the OpenThai server and return its text. `model` selects the
    Language prompt; OpenWhispr's `language` and `prompt` fields are never forwarded."""
    lang = canonical_lang(model) or config.default_lang
    with open(audio_path, "rb") as f:
        wav = f.read()
    body, content_type = build_multipart(
        {"mode": config.mode, "lang": lang, "latency_ms": config.latency_ms},
        "file", "audio.wav", "audio/wav", wav,
    )
    url = config.openthai_url + "/v1/transcribe"
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": content_type})
    try:
        with urllib.request.urlopen(req, timeout=config.timeout_s) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise UpstreamError(f"OpenThai server returned HTTP {exc.code}: {detail}") from exc
    except (socket.timeout, TimeoutError) as exc:
        raise UpstreamError(
            f"OpenThai server at {config.openthai_url} did not answer within {config.timeout_s:g} s"
        ) from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (socket.timeout, TimeoutError)):
            raise UpstreamError(
                f"OpenThai server at {config.openthai_url} did not answer within {config.timeout_s:g} s"
            ) from exc
        raise UpstreamError(f"OpenThai server unreachable at {config.openthai_url}: {exc.reason}") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise UpstreamError(f"OpenThai server connection failed: {exc}") from exc
    try:
        text = json.loads(raw)["text"]
    except (ValueError, KeyError, TypeError) as exc:
        raise UpstreamError("OpenThai server returned an invalid JSON response") from exc
    if not isinstance(text, str):
        raise UpstreamError("OpenThai server returned a non-string text field")
    return text


class ShimHandler(BaseHTTPRequestHandler):
    """Handles the single POST endpoint OpenWhispr calls."""

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802 (http.server naming)
        config: Config = self.server.config
        if self.path.rstrip("/") not in ("/audio/transcriptions", "/v1/audio/transcriptions"):
            self._send_json(404, {"error": "not found"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"error": "invalid Content-Length"})
            return
        if length <= 0:
            self._send_json(400, {"error": "empty body"})
            return
        if length > config.max_body_bytes:
            self.close_connection = True
            self._send_json(413, {"error": "request body too large"})
            return

        body = self.rfile.read(length)
        content_type = self.headers.get("Content-Type", "")
        try:
            fields, files = parse_multipart_form(body, content_type)
        except ValueError as exc:
            self._send_json(400, {"error": f"bad multipart: {exc}"})
            return

        if "file" not in files:
            self._send_json(400, {"error": "missing 'file' field"})
            return

        filename, file_bytes = files["file"]
        model = fields.get("model", "")

        suffix = os.path.splitext(filename)[1] or ".webm"
        fd, in_path = tempfile.mkstemp(suffix=suffix)
        wav_path = None
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(file_bytes)
            wav_path = convert_audio(in_path)
            status, payload = 200, {"text": transcribe(config, wav_path, model), "object": "transcription"}
        except FileNotFoundError:
            status, payload = 500, {"error": "ffmpeg not found on PATH"}
        except subprocess.CalledProcessError:
            status, payload = 400, {"error": "audio could not be decoded by ffmpeg"}
        except UpstreamError as exc:
            status, payload = 502, {"error": str(exc)}
        except Exception as exc:  # surface, never swallow
            status, payload = 500, {"error": f"transcription failed: {exc}"}
        finally:
            for path in (in_path, wav_path):
                if path and os.path.exists(path):
                    os.remove(path)
        self._send_json(status, payload)

    def log_message(self, format: str, *args) -> None:
        if not getattr(self.server, "quiet", False):
            super().log_message(format, *args)


def make_server(config: Config, quiet: bool = False) -> ThreadingHTTPServer:
    """Bind 127.0.0.1 on config.port (0 picks a free port; read server.server_address)."""
    server = ThreadingHTTPServer((HOST, config.port), ShimHandler)
    server.daemon_threads = True  # let Ctrl+C exit even with a request in flight
    server.config = config
    server.quiet = quiet
    return server


def main() -> None:
    try:
        config = Config.from_env()
    except ValueError as exc:
        sys.exit(f"shim: {exc}")
    server = make_server(config)
    port = server.server_address[1]
    print(f"OpenThai shim listening on http://{HOST}:{port} -> {config.openthai_url}")
    print(f"  Server URL for OpenWhispr: http://{HOST}:{port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
