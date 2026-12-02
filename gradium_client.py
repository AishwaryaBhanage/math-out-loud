"""Gradium clients: a real one and a mock with the same methods.

Everything in the real client follows docs.gradium.ai as read on 26 Nov 2026.
It has NOT been run against the live API yet. Points the docs leave open are
marked OPEN QUESTION and must be checked with the first live call.

Both clients expose:
    speak_rest(text, voice_id, ...)    -> Clip
    speak_stream(text, voice_id, ...)  -> Clip   (WebSocket; needed for dictionaries)
    transcribe(clip_or_wav_bytes, ...) -> Transcript
    credits()                          -> dict
"""
import base64
import io
import json
import os
import re
import struct
import time
import wave
from dataclasses import dataclass, field

from call_log import BudgetExceeded, estimate_stt_credits, estimate_tts_credits

REST_BASE = "https://api.gradium.ai/api"
WS_BASE = "wss://api.gradium.ai/api"
# Named in the contest FAQ. It is not in the Gradium docs, which document
# `request_id` in the WebSocket `ready` message instead. We log both.
SESSION_HEADER = "X-Gradium-Session-Id"
# The contest starter notebook posts to /post/speech/tts and gets a session ID
# back. The docs show /speech/tts. We use the path that is proven to work.
TTS_REST_PATH = "/post/speech/tts"
# Docs path; not yet proven by a live call. If it fails, try "/post/speech/asr".
STT_REST_PATH = "/speech/asr"


class GradiumError(RuntimeError):
    pass


class KeyProblem(RuntimeError):
    """The API key is missing, wrong or expired. Never retried."""


@dataclass
class Clip:
    wav: bytes                  # playable with IPython.display.Audio(clip.wav)
    sample_rate: int
    seconds: float
    text_sent: str
    settings: dict
    session_id: str = None      # X-Gradium-Session-Id header, when present
    request_id: str = None      # `request_id` from the WebSocket `ready` message
    first_audio_s: float = None  # time from sending text to first audio chunk
    first_sound_s: float = None  # ... to the first chunk that is not silence
    word_times: list = field(default_factory=list)  # [(text, start_s, stop_s)]
    model: dict = field(default_factory=dict)       # model_name / model_ext from `ready`


@dataclass
class Transcript:
    text: str
    segments: list              # [(text, start_s)]
    session_id: str = None
    seconds: float = 0.0


def pcm_to_wav(pcm, sample_rate):
    """Wrap raw 16-bit mono PCM in a WAV header."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buffer.getvalue()


def clean_wav(raw):
    """Rebuild a WAV from Gradium's reply with a correct length in its header.

    A streamed WAV can carry a placeholder length, which would make the
    duration (and so the speech-to-text cost estimate) wrong.
    """
    fmt, data = raw.find(b"fmt "), raw.find(b"data")
    if not raw.startswith(b"RIFF") or fmt < 0 or data < 0:
        raise GradiumError("reply is not a WAV file")
    channels, sample_rate = struct.unpack_from("<HI", raw, fmt + 10)
    bits = struct.unpack_from("<H", raw, fmt + 22)[0]
    if channels != 1 or bits != 16:
        raise GradiumError(f"expected 16-bit mono, got {bits}-bit, {channels} channel(s)")
    pcm = raw[data + 8:]
    return pcm_to_wav(pcm[:len(pcm) - len(pcm) % 2], sample_rate), sample_rate


def pad_silence(wav, seconds):
    """Append silence to a WAV. Used before transcription (see transcribe)."""
    with wave.open(io.BytesIO(wav), "rb") as w:
        sample_rate, pcm = w.getframerate(), w.readframes(w.getnframes())
    return pcm_to_wav(pcm + bytes(2 * int(seconds * sample_rate)), sample_rate)


def is_audible(pcm_chunk, threshold=500):
    """True if a 16-bit PCM chunk contains anything louder than near-silence."""
    usable = len(pcm_chunk) - len(pcm_chunk) % 2
    samples = struct.unpack(f"<{usable // 2}h", pcm_chunk[:usable])
    return any(abs(sample) > threshold for sample in samples)


def wav_seconds(wav):
    with wave.open(io.BytesIO(wav), "rb") as w:
        return w.getnframes() / w.getframerate()


class GradiumClient:
    def __init__(self, log, api_key=None, max_retries=2, timeout=60):
        self.log = log
        self.api_key = api_key or os.environ.get("GRADIUM_API_KEY")
        if not self.api_key:
            raise KeyProblem("No Gradium key. Save it in the notebook's Gradium tab.")
        self.max_retries = max_retries
        self.timeout = timeout

    # -- helpers ---------------------------------------------------------

    @staticmethod
    def _raise_for_status(response):
        if response.status_code in (401, 403):
            # Retrying cannot fix a bad key, so this is not a GradiumError.
            raise KeyProblem(f"Gradium refused the key (status {response.status_code}). "
                             "Check it in the notebook's Gradium tab.")
        if response.status_code != 200:
            raise GradiumError(f"HTTP {response.status_code}: {response.text[:200]}")

    def _with_retry(self, call, *, purpose, kind, text, settings):
        """Run `call`; on failure log it, wait, and try again."""
        import requests
        import websocket

        last_error = None
        for attempt in range(self.max_retries + 1):
            try:
                return call()
            except (BudgetExceeded, KeyProblem):
                raise
            except (requests.RequestException, websocket.WebSocketException,
                    GradiumError, OSError) as error:
                last_error = error
                # Whether a failed call is charged is unknown, so it is logged
                # with 0 credits; compare against credits() to find out.
                self.log.record(purpose=purpose, kind=kind, text=text,
                                settings=settings, ok=False, error=repr(error),
                                extra={"attempt": attempt + 1})
                if attempt < self.max_retries:
                    time.sleep(2 ** attempt)
        raise GradiumError(f"{kind} failed after {self.max_retries + 1} attempts: {last_error}")

    # -- text to speech, REST -------------------------------------------

    def speak_rest(self, text, voice_id, json_config=None, purpose="unspecified"):
        """POST /speech/tts. Cannot use pronunciation dictionaries (docs)."""
        import requests

        settings = {"voice_id": voice_id, "output_format": "wav",
                    "json_config": json_config or {}}
        self.log.check(estimate_tts_credits(text), purpose)

        def call():
            body = {"text": text, "voice_id": voice_id,
                    "output_format": "wav", "only_audio": True}
            if json_config:
                # OPEN QUESTION: the OpenAPI spec types json_config as a JSON
                # string, the guides show an object. We follow the spec.
                body["json_config"] = json.dumps(json_config)
            response = requests.post(REST_BASE + TTS_REST_PATH, json=body,
                                     headers={"x-api-key": self.api_key},
                                     timeout=self.timeout)
            self._raise_for_status(response)
            wav, sample_rate = clean_wav(response.content)
            return Clip(wav=wav, sample_rate=sample_rate,
                        seconds=wav_seconds(wav), text_sent=text, settings=settings,
                        session_id=response.headers.get(SESSION_HEADER))

        clip = self._with_retry(call, purpose=purpose, kind="tts_rest",
                                text=text, settings=settings)
        self.log.record(purpose=purpose, kind="tts_rest", text=text, settings=settings,
                        session_id=clip.session_id, chars=len(text),
                        seconds=clip.seconds, credits=estimate_tts_credits(text))
        return clip

    # -- text to speech, streaming WebSocket ----------------------------

    def speak_stream(self, text, voice_id, json_config=None, pronunciation_id=None,
                     purpose="unspecified"):
        """wss://.../speech/tts: setup -> ready -> text -> end_of_stream."""
        import websocket

        settings = {"voice_id": voice_id, "output_format": "pcm",
                    "json_config": json_config or {},
                    "pronunciation_id": pronunciation_id}
        self.log.check(estimate_tts_credits(text), purpose)

        def call():
            ws = websocket.create_connection(
                f"{WS_BASE}/speech/tts",
                header=[f"x-api-key: {self.api_key}"], timeout=self.timeout)
            try:
                # OPEN QUESTION: does the handshake carry the session-ID header?
                handshake = {k.lower(): v for k, v in (ws.getheaders() or {}).items()}
                session_id = handshake.get(SESSION_HEADER.lower())

                setup = {"type": "setup", "voice_id": voice_id, "output_format": "pcm"}
                if json_config:
                    setup["json_config"] = json_config
                if pronunciation_id:
                    setup["pronunciation_id"] = pronunciation_id
                ws.send(json.dumps(setup))

                ready = json.loads(ws.recv())
                if ready.get("type") != "ready":
                    raise GradiumError(f"expected 'ready', got: {ready}")

                sent_at = time.perf_counter()
                ws.send(json.dumps({"type": "text", "text": text}))
                ws.send(json.dumps({"type": "end_of_stream"}))

                pcm, word_times, first_audio_s, first_sound_s = bytearray(), [], None, None
                while True:
                    raw = ws.recv()
                    if not raw:          # server closed the connection
                        break
                    message = json.loads(raw)
                    kind = message.get("type")
                    if kind == "audio":
                        if first_audio_s is None:
                            first_audio_s = time.perf_counter() - sent_at
                        chunk = base64.b64decode(message["audio"])
                        if first_sound_s is None and is_audible(chunk):
                            first_sound_s = time.perf_counter() - sent_at
                        pcm.extend(chunk)
                    elif kind == "text":
                        word_times.append((message.get("text"),
                                           message.get("start_s"), message.get("stop_s")))
                    elif kind == "error":
                        raise GradiumError(f"{message.get('code')}: {message.get('message')}")
                    elif kind == "end_of_stream":
                        break
            finally:
                ws.close()

            wav = pcm_to_wav(bytes(pcm), ready["sample_rate"])
            return Clip(wav=wav, sample_rate=ready["sample_rate"],
                        seconds=wav_seconds(wav), text_sent=text, settings=settings,
                        session_id=session_id, request_id=ready.get("request_id"),
                        first_audio_s=first_audio_s, first_sound_s=first_sound_s,
                        word_times=word_times,
                        model={"model_name": ready.get("model_name"),
                               "model_ext": ready.get("model_ext")})

        clip = self._with_retry(call, purpose=purpose, kind="tts_stream",
                                text=text, settings=settings)
        self.log.record(purpose=purpose, kind="tts_stream", text=text, settings=settings,
                        session_id=clip.session_id, request_id=clip.request_id,
                        chars=len(text), seconds=clip.seconds,
                        credits=estimate_tts_credits(text),
                        extra={"first_audio_s": clip.first_audio_s,
                               "first_sound_s": clip.first_sound_s, "model": clip.model})
        return clip

    # -- speech to text --------------------------------------------------

    def transcribe(self, audio, language="en", trailing_silence_s=0.0,
                   purpose="unspecified"):
        """POST /speech/asr with WAV bytes; the reply is newline-delimited JSON.

        `trailing_silence_s` appends silence first. In the first live test the
        transcript lost its last word when the audio ended right after speech.
        """
        import requests

        wav = audio.wav if isinstance(audio, Clip) else audio
        if trailing_silence_s:
            wav = pad_silence(wav, trailing_silence_s)
        seconds = wav_seconds(wav)
        settings = {"json_config": {"language": language},
                    "trailing_silence_s": trailing_silence_s}
        self.log.check(estimate_stt_credits(seconds), purpose)

        def call():
            response = requests.post(
                REST_BASE + STT_REST_PATH, data=wav,
                params={"json_config": json.dumps({"language": language})},
                headers={"x-api-key": self.api_key, "Content-Type": "audio/wav"},
                timeout=self.timeout)
            self._raise_for_status(response)
            segments = []
            for line in response.text.splitlines():
                if not line.strip():
                    continue
                message = json.loads(line)
                if message.get("type") == "error":
                    raise GradiumError(message.get("message"))
                if message.get("type") == "text":
                    segments.append((message.get("text", ""), message.get("start_s")))
            text = " ".join(s[0].strip() for s in segments).strip()
            return Transcript(text=text, segments=segments, seconds=seconds,
                              session_id=response.headers.get(SESSION_HEADER))

        transcript = self._with_retry(call, purpose=purpose, kind="stt",
                                      text="", settings=settings)
        self.log.record(purpose=purpose, kind="stt", text=transcript.text,
                        settings=settings, session_id=transcript.session_id,
                        seconds=seconds, credits=estimate_stt_credits(seconds))
        return transcript

    # -- credits ---------------------------------------------------------

    def credits(self):
        """GET /usages/credits: remaining_credits, allocated_credits, plan_name, ..."""
        import requests

        response = requests.get(f"{REST_BASE}/usages/credits",
                                headers={"x-api-key": self.api_key}, timeout=self.timeout)
        if response.status_code != 200:
            raise GradiumError(f"HTTP {response.status_code}: {response.text[:200]}")
        return response.json()


class MockGradiumClient:
    """Same methods as GradiumClient, no network, no credits.

    It 'speaks' silence of a realistic length and 'transcribes' by returning the
    text that was spoken, so all parsing, checking and receipt logic can be
    tested. `mishear` lets a test simulate a wrong transcript; `fail_next`
    simulates failed requests.
    """
    CHARS_PER_SECOND = 13       # from the contest FAQ: 145K credits is about 3 hours
    SAMPLE_RATE = 16_000

    def __init__(self, log, mishear=None, fail_next=0):
        self.log = log
        self.mishear = mishear
        self.fail_next = fail_next
        self._spoken = {}       # wav bytes -> text, so transcribe can look it up
        self._count = 0

    def _maybe_fail(self):
        if self.fail_next > 0:
            self.fail_next -= 1
            raise GradiumError("mock failure")

    def _speak(self, text, voice_id, json_config, kind, purpose, pronunciation_id=None):
        self._maybe_fail()
        self._count += 1
        seconds = max(len(text) / self.CHARS_PER_SECOND, 0.1)
        samples = int(seconds * self.SAMPLE_RATE)
        # The counter in the first two bytes makes every clip's bytes unique.
        pcm = self._count.to_bytes(2, "little") + bytes(2 * samples - 2)
        wav = pcm_to_wav(pcm, self.SAMPLE_RATE)
        words = re.sub(r"<[^>]+>", " ", text).split()
        step = seconds / max(len(words), 1)
        clip = Clip(
            wav=wav, sample_rate=self.SAMPLE_RATE, seconds=seconds, text_sent=text,
            settings={"voice_id": voice_id, "json_config": json_config or {},
                      "pronunciation_id": pronunciation_id},
            session_id=f"mock-{self._count:04d}", request_id=f"mock-req-{self._count:04d}",
            first_audio_s=0.0 if kind == "tts_stream" else None,
            word_times=[(w, i * step, (i + 1) * step) for i, w in enumerate(words)])
        self._spoken[wav] = " ".join(words)
        self.log.record(purpose=purpose, kind=kind, text=text, settings=clip.settings,
                        session_id=clip.session_id, request_id=clip.request_id,
                        chars=len(text), seconds=seconds,
                        credits=estimate_tts_credits(text), live=False)
        return clip

    def speak_rest(self, text, voice_id, json_config=None, purpose="unspecified"):
        return self._speak(text, voice_id, json_config, "tts_rest", purpose)

    def speak_stream(self, text, voice_id, json_config=None, pronunciation_id=None,
                     purpose="unspecified"):
        return self._speak(text, voice_id, json_config, "tts_stream", purpose, pronunciation_id)

    def transcribe(self, audio, language="en", trailing_silence_s=0.0,
                   purpose="unspecified"):
        self._maybe_fail()
        wav = audio.wav if isinstance(audio, Clip) else audio
        text = self._spoken.get(wav, "")
        if self.mishear:
            text = self.mishear(text)
        seconds = wav_seconds(wav)
        self._count += 1
        transcript = Transcript(text=text, segments=[(text, 0.0)],
                                session_id=f"mock-{self._count:04d}", seconds=seconds)
        self.log.record(purpose=purpose, kind="stt", text=text,
                        settings={"json_config": {"language": language}},
                        session_id=transcript.session_id, seconds=seconds,
                        credits=estimate_stt_credits(seconds), live=False)
        return transcript

    def credits(self):
        return {"remaining_credits": None, "allocated_credits": None, "plan_name": "mock"}
