"""Piper text-to-speech, offline, for the jarvis container only.

GET  /voices      -> list of installed voices
POST /synthesize  -> {"text", "voice", "length_scale"} returns audio/wav

Multi-speaker models appear once per speaker as "<model>#<speaker>".
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import threading
import unicodedata
import wave
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from piper import PiperVoice, SynthesisConfig

try:
    import numpy as np
    import sherpa_onnx
except ImportError:  # The natural voices are missing then, Piper still speaks.
    sherpa_onnx = None

VOICES_DIR = Path(os.environ.get("PIPER_VOICES", "/voices"))
PORT = int(os.environ.get("PIPER_PORT", "5000"))
MAX_TEXT = 1500
VOICE_ID = re.compile(r"^([a-z]{2}_[A-Z]{2}-[A-Za-z0-9_]+-(?:x_low|low|medium|high))(?:#([A-Za-z0-9_]+))?$")
MAX_SPEAKERS = 12
FEMALE = {"dii", "kerstin", "ramona", "eva_k", "glados", "glados_turret", "jenny_dioco", "southern_english_female", "alba", "cori",
          "hfc_female", "amy", "kristin", "ljspeech", "kathleen", "lessac"}
SKIP_SPEAKERS = {"angry", "disgusted", "drunk"}
# A loaded voice takes 60 to 150 MB. Somebody trying out all voices in the settings must not fill the memory.
MAX_LOADED = 3

# Supertonic 3: ten voices in one model, for both languages. Slower than Piper and far more natural.
SUPERTONIC_DIR = VOICES_DIR / "supertonic"
SUPERTONIC = {
    "f1": "Clara · ruhig und etwas tiefer", "f2": "Mia · hell und lebhaft", "f3": "Nora · klar wie eine Sprecherin",
    "f4": "Lena · bestimmt und deutlich", "f5": "Emma · sanft und freundlich",
    "m1": "Jonas · lebhaft", "m2": "Viktor · tief und ernst", "m3": "Adrian · souverän",
    "m4": "Felix · weich und jung", "m5": "Theo · warm und ruhig",
}
SUPERTONIC_ID = re.compile(r"^(de_DE|en_GB)-supertonic_([fm][1-5])-high$")
SUPERTONIC_STEPS = max(2, min(12, int(os.environ.get("SUPERTONIC_STEPS", "5"))))
PHONEMES = re.compile(r"\[\[[^\]]*\]\]")


def real_cores() -> int:
    """The cores this container may use, without hyperthreads (as jarvis/cores.py, which is in the other image)."""
    try:
        mine = os.sched_getaffinity(0)
        count = len({Path(f"/sys/devices/system/cpu/cpu{n}/topology/thread_siblings_list").read_text().strip() for n in mine})
    except (AttributeError, OSError):
        count = os.cpu_count() or 4
    try:
        limit, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()[:2]
        if limit != "max":
            count = min(count, -(-int(limit) // int(period)))
    except (OSError, ValueError, ZeroDivisionError):
        pass
    return max(1, count)


# Measured on four cores: one sentence takes 1.27 s with one thread, 1.01 s with two, 0.91 s with four. Three sentences
# at once (rooms, or sentences of one answer) take 1.2, 1.1 and 1.8 s. So two threads, and several sentences side by side.
NATURAL_THREADS = min(2, real_cores())
NATURAL_AT_ONCE = max(2, real_cores() - 1)
# All real cores. Without spinning idle threads, see open_piper(): they took 2.4 times the processor time.
PIPER_THREADS = real_cores()
# Supertonic puts 0.3 to 0.6 s of silence before and after every sentence. Before the first word that is plain waiting.
SILENT = 0.002
HEAD_S, TAIL_S = 0.03, 0.08
# Piper's voices are at this level; Supertonic is 7 dB quieter at the same volume.
LEVEL, PEAK, MAX_GAIN = 0.16, 0.95, 4.0

log = logging.getLogger("piper")
_cache: OrderedDict[str, PiperVoice] = OrderedDict()
_lock = threading.Lock()
_natural = None
_natural_lock = threading.Lock()
_natural_slots = threading.BoundedSemaphore(NATURAL_AT_ONCE)


def installed() -> list[dict]:
    voices = []
    for model in sorted(VOICES_DIR.glob("*.onnx")):
        config_path = model.with_suffix(".onnx.json")
        if not config_path.exists():
            continue
        try:
            config = json.loads(config_path.read_text("utf-8"))
        except ValueError:
            continue
        voice_id = model.stem
        lang, _, rest = voice_id.partition("-")
        name, _, quality = rest.rpartition("-")
        base = {
            "lang": lang.split("_")[0],
            "locale": lang,
            "quality": quality,
            "sample_rate": config.get("audio", {}).get("sample_rate", 22050),
        }
        title = {"glados": "GLaDOS", "glados_turret": "GLaDOS Geschützturm"}.get(name, name.replace("_", " ").title())
        speakers = [s for s in (config.get("speaker_id_map") or {}) if s not in SKIP_SPEAKERS][:MAX_SPEAKERS]
        if len(speakers) > 1:
            for speaker in speakers:
                numbered = speaker.isdigit() or (speaker[:1] == "p" and speaker[1:].isdigit())
                label = f"Sprecher {speaker}" if numbered else speaker.title()
                voices.append({**base, "id": f"{voice_id}#{speaker}", "name": f"{title} · {label}", "gender": ""})
        else:
            voices.append({**base, "id": voice_id, "name": title, "gender": "f" if name in FEMALE else "m"})
    if sherpa_onnx is not None and (SUPERTONIC_DIR / "voice.bin").exists():
        for locale in ("de_DE", "en_GB"):
            for key, title in SUPERTONIC.items():
                voices.append({"lang": locale[:2], "locale": locale, "quality": "high", "sample_rate": 44100, "natural": True, "gender": key[0],
                               "id": f"{locale}-supertonic_{key}-high", "name": title})
    return voices


def natural_voices():
    global _natural
    with _natural_lock:
        if _natural is None:
            part = lambda name: str(SUPERTONIC_DIR / name)  # noqa: E731
            _natural = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=sherpa_onnx.OfflineTtsModelConfig(
                supertonic=sherpa_onnx.OfflineTtsSupertonicModelConfig(
                    duration_predictor=part("duration_predictor.int8.onnx"), text_encoder=part("text_encoder.int8.onnx"),
                    vector_estimator=part("vector_estimator.int8.onnx"), vocoder=part("vocoder.int8.onnx"),
                    tts_json=part("tts.json"), unicode_indexer=part("unicode_indexer.bin"), voice_style=part("voice.bin")),
                num_threads=NATURAL_THREADS, provider="cpu")))
        return _natural


def natural(text: str, voice_id: str, length_scale: float) -> bytes:
    """A sentence from Supertonic, without the silence around it and as loud as the Piper voices."""
    match = SUPERTONIC_ID.match(voice_id)
    if match is None or sherpa_onnx is None or not (SUPERTONIC_DIR / "voice.bin").exists():
        raise KeyError(voice_id)
    config = sherpa_onnx.GenerationConfig()
    config.sid = list(SUPERTONIC).index(match.group(2))
    config.num_steps = SUPERTONIC_STEPS
    config.speed = 1.05 / length_scale
    # As a whole: extra["lang"] = ... changes only a copy, and German would be spoken with English sounds.
    config.extra = {"lang": match.group(1)[:2]}
    with _natural_slots:
        audio = natural_voices().generate(PHONEMES.sub(" ", text), config)
    samples = levelled(trimmed(np.asarray(audio.samples, dtype=np.float32), audio.sample_rate))
    if not samples.size:
        raise ValueError("no speech in this text")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(audio.sample_rate)
        wav.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return buffer.getvalue()


def trimmed(samples, rate: int):
    loud = np.flatnonzero(np.abs(samples) > SILENT)
    if not loud.size:
        return samples[:0]
    return samples[max(0, loud[0] - int(HEAD_S * rate)):loud[-1] + 1 + int(TAIL_S * rate)]


def levelled(samples):
    voiced = samples[np.abs(samples) > 0.01]
    if not voiced.size:
        return samples
    gain = min(LEVEL / float(np.sqrt(np.mean(voiced**2))), PEAK / float(np.max(np.abs(voiced))), MAX_GAIN)
    return samples * gain


def open_piper(model: Path) -> PiperVoice:
    try:
        import onnxruntime
        from piper.config import PiperConfig
    except ImportError:
        return PiperVoice.load(str(model))
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = PIPER_THREADS
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return PiperVoice(config=PiperConfig.from_dict(json.loads(Path(f"{model}.json").read_text("utf-8"))),
                      session=onnxruntime.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"]))


def load(voice_id: str) -> PiperVoice:
    match = VOICE_ID.match(voice_id)
    if not match:
        raise KeyError(voice_id)
    voice_id = match.group(1)
    with _lock:
        voice = _cache.get(voice_id)
        if voice is None:
            model = VOICES_DIR / f"{voice_id}.onnx"
            if not model.exists():
                raise KeyError(voice_id)
            voice = open_piper(model)
            _cache[voice_id] = voice
            while len(_cache) > MAX_LOADED:
                _cache.popitem(last=False)
        _cache.move_to_end(voice_id)
        return voice


def speaker_id(voice: PiperVoice, voice_id: str) -> int | None:
    match = VOICE_ID.match(voice_id)
    speaker = match.group(2) if match else None
    if not speaker:
        return None
    mapping = getattr(voice.config, "speaker_id_map", None) or {}
    if speaker not in mapping:
        raise KeyError(voice_id)
    return int(mapping[speaker])


def synthesize(text: str, voice_id: str, length_scale: float) -> bytes:
    if "-supertonic_" in voice_id:
        return natural(text, voice_id, length_scale)
    voice = load(voice_id)
    config = SynthesisConfig(speaker_id=speaker_id(voice, voice_id), length_scale=length_scale)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        voice.synthesize_wav(text, wav, syn_config=config)
    return buffer.getvalue()


class Handler(BaseHTTPRequestHandler):
    server_version = "piper"
    timeout = 30  # A caller that went away in the middle of a request does not keep a thread for good.

    def log_message(self, fmt: str, *args) -> None:  # no request logging: texts are private
        return

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: object) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json")

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/voices":
            self._json(200, installed())
        elif self.path == "/health":
            self._json(200, {"ok": True})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/synthesize":
            self._json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 64 * 1024:
                raise ValueError("request too large")
            body = json.loads(self.rfile.read(length) or b"{}")
            # espeak reads a decomposed umlaut ("u" plus combining dots) as the bare vowel.
            text = unicodedata.normalize("NFC", str(body.get("text", ""))).strip()
            voice_id = str(body.get("voice", ""))
            scale = float(body.get("length_scale", 1.0))
            if not text or len(text) > MAX_TEXT:
                raise ValueError("text empty or too long")
            scale = max(0.5, min(2.0, scale))
            audio = synthesize(text, voice_id, scale)
        except KeyError:
            self._json(404, {"error": "voice not installed"})
            return
        except (ValueError, TypeError) as exc:
            self._json(400, {"error": str(exc)})
            return
        except Exception:  # noqa: BLE001
            log.exception("synthesis failed")
            self._json(500, {"error": "synthesis failed"})
            return
        self._send(200, audio, "audio/wav")


def warm(voices: set[str]) -> None:
    """After a restart the first answer must not wait for the model: the voices both assistants start with."""
    for voice in ("de_DE-supertonic_f4-high", "de_DE-thorsten-high"):
        if voice in voices:
            try:
                synthesize("Guten Tag.", voice, 1.0)
            except Exception:  # noqa: BLE001
                log.exception("voice %s could not be loaded ahead", voice)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    voices = installed()
    log.info("%d voices installed: %s", len(voices), ", ".join(v["id"] for v in voices))
    threading.Thread(target=warm, args=({v["id"] for v in voices},), daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
