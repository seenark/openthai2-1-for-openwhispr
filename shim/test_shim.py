#!/usr/bin/env python3
"""Behaviour tests for the Shim: the real Shim over HTTP, a fake OpenThai server, real ffmpeg.

Run from the repo root:
    mise exec -- python -m unittest discover -s shim -v
"""

from __future__ import annotations

import http.client
import io
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import shim  # noqa: E402

HAVE_FFMPEG = shutil.which("ffmpeg") is not None


def make_wav(rate: int = 16000, channels: int = 1, seconds: float = 0.3) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate))) * channels
            for i in range(int(rate * seconds))
        )
        w.writeframes(frames)
    return buf.getvalue()


def ffmpeg_encode(wav: bytes, args: list, suffix: str) -> bytes:
    with tempfile.TemporaryDirectory() as d:
        src, dst = os.path.join(d, "in.wav"), os.path.join(d, "out" + suffix)
        with open(src, "wb") as f:
            f.write(wav)
        subprocess.run(["ffmpeg", "-y", "-i", src, *args, dst], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with open(dst, "rb") as f:
            return f.read()


def multipart(parts) -> tuple[bytes, str]:
    """parts: (name, filename|None, bytes, content_type|None)."""
    boundary = "----testboundary7MA4YWxk"
    out = []
    for name, filename, content, ctype in parts:
        disp = f'Content-Disposition: form-data; name="{name}"'
        if filename is not None:
            disp += f'; filename="{filename}"'
        head = f"--{boundary}\r\n{disp}\r\n"
        if ctype:
            head += f"Content-Type: {ctype}\r\n"
        out.append(head.encode() + b"\r\n" + content + b"\r\n")
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


class FakeOpenThai:
    """Records every /v1/transcribe request and answers with a configurable reply."""

    def __init__(self):
        self.requests = []  # (path, fields, files)
        self.status = 200
        self.reply = b'{"text": "ok"}'
        self.delay = 0.0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                fields, files = shim.parse_multipart_form(body, self.headers["Content-Type"])
                outer.requests.append((self.path, fields, files))
                if outer.delay:
                    time.sleep(outer.delay)
                try:
                    self.send_response(outer.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(outer.reply)))
                    self.end_headers()
                    self.wfile.write(outer.reply)
                except OSError:
                    pass  # the Shim gave up waiting

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]

    def close(self):
        if self.thread.is_alive():
            self.server.shutdown()
            self.server.server_close()


class ShimTestCase(unittest.TestCase):
    config_overrides: dict = {}

    @classmethod
    def setUpClass(cls):
        if not HAVE_FFMPEG:
            raise unittest.SkipTest("ffmpeg not on PATH")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_tempdir = tempfile.tempdir
        tempfile.tempdir = self.tmp.name  # private TMPDIR so leaks are countable
        self.fake = FakeOpenThai()
        self.start_shim()

    def start_shim(self, **overrides):
        cfg = {"port": 0, "openthai_url": self.fake.url, **self.config_overrides, **overrides}
        self.shim = shim.make_server(shim.Config(**cfg), quiet=True)
        self.shim_thread = threading.Thread(target=self.shim.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.shim_thread.start()
        self.port = self.shim.server_address[1]

    def tearDown(self):
        self.shim.shutdown()
        self.shim.server_close()
        self.fake.close()
        tempfile.tempdir = self._old_tempdir
        self.tmp.cleanup()

    def post(self, parts, path="/audio/transcriptions", raw=None, content_type=None):
        if raw is None:
            raw, content_type = multipart(parts)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            conn.request("POST", path, body=raw, headers={"Content-Type": content_type})
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read())
        finally:
            conn.close()

    def dictate(self, audio=None, model=None, extra=(), path="/audio/transcriptions"):
        parts = [("file", "audio.wav", audio or make_wav(), "audio/wav")]
        if model is not None:
            parts.append(("model", None, model.encode(), None))
        parts.extend(extra)
        return self.post(parts, path=path)

    def sent(self):
        self.assertEqual(len(self.fake.requests), 1)
        return self.fake.requests[0]

    def assert_no_temp_files(self):
        self.assertEqual(os.listdir(self.tmp.name), [])


class TranscribeTests(ShimTestCase):
    def test_returns_openthai_text_unchanged(self):
        thai = "สวัสดีครับ ทดสอบ OpenThai 123"
        self.fake.reply = json.dumps({"text": thai}, ensure_ascii=False).encode()
        status, body = self.dictate()
        self.assertEqual(status, 200)
        self.assertEqual(body, {"text": thai, "object": "transcription"})
        self.assert_no_temp_files()

    def test_empty_text_is_returned_empty(self):
        self.fake.reply = b'{"text": ""}'
        status, body = self.dictate()
        self.assertEqual((status, body["text"]), (200, ""))

    def test_both_url_forms(self):
        for path in ("/audio/transcriptions", "/v1/audio/transcriptions"):
            with self.subTest(path=path):
                status, body = self.dictate(path=path)
                self.assertEqual((status, body["text"]), (200, "ok"))

    def test_forwards_16k_mono_wav_with_default_mode_and_latency(self):
        self.dictate(model="th-mix")
        path, fields, files = self.sent()
        self.assertEqual(path, "/v1/transcribe")
        self.assertEqual((fields["mode"], fields["latency_ms"]), ("standard", "560"))
        self.assertEqual(fields["lang"], "th-mix")
        filename, data = files["file"]
        self.assertEqual(filename, "audio.wav")
        with wave.open(io.BytesIO(data)) as w:
            self.assertEqual((w.getframerate(), w.getnchannels()), (16000, 1))

    def test_transcodes_other_wav_formats_to_16k_mono(self):
        for rate, channels in ((8000, 1), (44100, 2)):
            with self.subTest(rate=rate, channels=channels):
                self.fake.requests.clear()
                status, _ = self.dictate(audio=make_wav(rate, channels))
                self.assertEqual(status, 200)
                with wave.open(io.BytesIO(self.sent()[2]["file"][1])) as w:
                    self.assertEqual((w.getframerate(), w.getnchannels()), (16000, 1))
        self.assert_no_temp_files()

    def test_transcodes_webm_and_ogg(self):
        encoders = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"],
                                  capture_output=True, text=True).stdout
        cases = [("audio.webm", "audio/webm", ["-c:a", "libopus"], ".webm", "libopus"),
                 ("audio.ogg", "audio/ogg", ["-c:a", "libvorbis"], ".ogg", "libvorbis")]
        ran = 0
        for filename, ctype, args, suffix, encoder in cases:
            if encoder not in encoders:
                continue
            ran += 1
            with self.subTest(container=suffix):
                self.fake.requests.clear()
                self.fake.reply = "{\"text\": \"เสียง\"}".encode()
                blob = ffmpeg_encode(make_wav(48000, 2, 0.5), args, suffix)
                status, body = self.post([("file", filename, blob, ctype)])
                self.assertEqual((status, body["text"]), (200, "เสียง"))
                with wave.open(io.BytesIO(self.sent()[2]["file"][1])) as w:
                    self.assertEqual((w.getframerate(), w.getnchannels()), (16000, 1))
        if not ran:
            self.skipTest("ffmpeg has neither libopus nor libvorbis")

    def test_language_and_prompt_fields_are_ignored(self):
        self.dictate(model="th-TH", extra=[("language", None, b"en", None),
                                            ("prompt", None, b"custom dictionary", None)])
        _, fields, _ = self.sent()
        self.assertEqual(set(fields), {"mode", "lang", "latency_ms"})
        self.assertEqual(fields["lang"], "th-TH")
        self.assertNotIn(b"custom dictionary", b"".join(v.encode() for v in fields.values()))


class LanguagePromptTests(ShimTestCase):
    def lang_for(self, model):
        self.fake.requests.clear()
        status, _ = self.dictate(model=model)
        self.assertEqual(status, 200)
        return self.sent()[1]["lang"]

    def test_model_selects_language_prompt(self):
        cases = {"th-TH": "th-TH", "th-mix": "th-mix", "TH-MIX": "th-mix",
                 "th-th": "th-TH", " th-mix ": "th-mix", "\tTh-Th\n": "th-TH"}
        for model, expected in cases.items():
            with self.subTest(model=model):
                self.assertEqual(self.lang_for(model), expected)

    def test_other_blank_or_missing_model_uses_default_th_mix(self):
        for model in ("", "   ", "gpt-transcribe", "whisper-1", "th", "th-TH-extra", None):
            with self.subTest(model=model):
                self.assertEqual(self.lang_for(model), "th-mix")


class DefaultLangOverrideTests(ShimTestCase):
    config_overrides = {"default_lang": "th-TH"}

    def test_unrecognised_model_uses_configured_default(self):
        for model in (None, "", "gpt-transcribe"):
            with self.subTest(model=model):
                self.fake.requests.clear()
                self.dictate(model=model)
                self.assertEqual(self.sent()[1]["lang"], "th-TH")

    def test_recognised_model_beats_configured_default(self):
        self.dictate(model="th-mix")
        self.assertEqual(self.sent()[1]["lang"], "th-mix")


class ConfigFromEnvTests(unittest.TestCase):
    def test_defaults(self):
        cfg = shim.Config.from_env({})
        self.assertEqual((cfg.port, cfg.openthai_url, cfg.default_lang, cfg.mode, cfg.latency_ms, cfg.timeout_s),
                         (8765, "http://127.0.0.1:18081", "th-mix", "standard", "560", 60.0))

    def test_env_overrides_reach_the_openthai_request(self):
        fake = FakeOpenThai()
        self.addCleanup(fake.close)
        cfg = shim.Config.from_env({"OPENTHAI_URL": fake.url + "/", "OPENTHAI_MODE": "conversation",
                                    "OPENTHAI_LATENCY_MS": "1120", "OPENTHAI_LANG": " TH-th ",
                                    "SHIM_PORT": "0"})
        server = shim.make_server(cfg, quiet=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        body, ctype = multipart([("file", "a.wav", make_wav(), "audio/wav")])
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
        conn.request("POST", "/v1/audio/transcriptions", body=body, headers={"Content-Type": ctype})
        self.assertEqual(conn.getresponse().status, 200)
        conn.close()
        _, fields, _ = fake.requests[0]
        self.assertEqual((fields["mode"], fields["latency_ms"], fields["lang"]),
                         ("conversation", "1120", "th-TH"))

    def test_invalid_default_lang_fails_at_startup(self):
        for bad in ("en", "", "th"):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                shim.Config.from_env({"OPENTHAI_LANG": bad})

    def test_binds_loopback_only(self):
        server = shim.make_server(shim.Config(port=0), quiet=True)
        self.addCleanup(server.server_close)
        self.assertEqual(server.server_address[0], "127.0.0.1")


class ErrorTests(ShimTestCase):
    def test_missing_file_is_400(self):
        status, body = self.post([("model", None, b"th-mix", None)])
        self.assertEqual(status, 400)
        self.assertIn("file", body["error"])
        self.assertEqual(self.fake.requests, [])

    def test_oversized_body_is_413(self):
        self.shim.config = shim.Config(port=0, openthai_url=self.fake.url, max_body_bytes=4096)
        status, _ = self.dictate(audio=b"\0" * 8192)
        self.assertEqual(status, 413)
        self.assertEqual(self.fake.requests, [])
        self.assert_no_temp_files()

    def test_undecodable_audio_is_400(self):
        status, body = self.post([("file", "audio.webm", b"this is not audio", "audio/webm")])
        self.assertEqual(status, 400)
        self.assertIn("decoded", body["error"])
        self.assertEqual(self.fake.requests, [])
        self.assert_no_temp_files()

    def test_openthai_down_is_502_naming_the_cause(self):
        self.fake.close()
        status, body = self.dictate()
        self.assertEqual(status, 502)
        self.assertIn("unreachable", body["error"])
        self.assertIn(self.fake.url, body["error"])
        self.assert_no_temp_files()

    def test_openthai_timeout_is_502(self):
        self.shim.config = shim.Config(port=0, openthai_url=self.fake.url, timeout_s=0.3)
        self.fake.delay = 1.5
        started = time.monotonic()
        status, body = self.dictate()
        self.assertEqual(status, 502)
        self.assertIn("did not answer", body["error"])
        self.assertLess(time.monotonic() - started, 1.4)
        self.assert_no_temp_files()

    def test_openthai_error_status_is_surfaced(self):
        self.fake.status = 500
        self.fake.reply = b'{"detail": "model exploded"}'
        status, body = self.dictate()
        self.assertEqual(status, 502)
        self.assertIn("500", body["error"])
        self.assertIn("model exploded", body["error"])
        self.assert_no_temp_files()

    def test_invalid_json_from_openthai_is_502(self):
        for reply in (b"not json", b'{"nope": 1}', b'{"text": 5}'):
            with self.subTest(reply=reply):
                self.fake.reply = reply
                status, body = self.dictate()
                self.assertEqual(status, 502)
                self.assertIn("OpenThai", body["error"])
        self.assert_no_temp_files()


if __name__ == "__main__":
    unittest.main()
