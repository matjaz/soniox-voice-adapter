# /// script
# requires-python = ">=3.11"
# dependencies = ["aiohttp>=3.9"]
# ///
"""Soniox <-> OpenAI-compatible voice adapter for OpenBot's "Voice server" setting.

Endpoints (base http://127.0.0.1:8790/v1):
  GET  /v1/models                -> one STT and one TTS model
  GET  /v1/audio/voices          -> Soniox TTS voices
  POST /v1/audio/speech          -> Soniox REST TTS, returns WAV (PCM16 mono)
  POST /v1/audio/transcriptions  -> Soniox real-time STT over WebSocket, returns {"text": ...}

Settings (environment variables):
  SONIOX_API_KEY_FILE   path to a file with the Soniox API key (read on every request)
  SONIOX_REGION         "" (US, default), "eu", "jp" or "in"
  SONIOX_TTS_LANGUAGE   default TTS language, default "sl"
  SONIOX_TTS_VOICE      fallback voice when the requested one is unknown, default "Maya"
  SONIOX_STT_LANGUAGES  comma list of language hints when OpenBot sends none, default "sl,en"
  ADAPTER_PORT          default 8790
"""

import asyncio
import json
import logging
import os
import re
import struct
import time

import aiohttp
from aiohttp import web

PORT = int(os.environ.get("ADAPTER_PORT", "8790"))
REGION = os.environ.get("SONIOX_REGION", "").strip().lower()
SUFFIX = f".{REGION}" if REGION else ""
API_BASE = f"https://api{SUFFIX}.soniox.com"
TTS_URL = f"https://tts-rt{SUFFIX}.soniox.com/tts"
STT_WS_URL = f"wss://stt-rt{SUFFIX}.soniox.com/transcribe-websocket"

STT_MODEL = "stt-rt-v6"
TTS_MODEL = "tts-rt-v2"
STT_ID = "soniox-stt-rt-v6"
TTS_ID = "soniox-tts-rt-v2"
TTS_LANGUAGE = os.environ.get("SONIOX_TTS_LANGUAGE", "sl")
TTS_VOICE = os.environ.get("SONIOX_TTS_VOICE", "Maya")
STT_LANGUAGES = [x.strip() for x in os.environ.get("SONIOX_STT_LANGUAGES", "sl,en").split(",") if x.strip()]
SAMPLE_RATE = 24000
TTS_TEXT_LIMIT = 4500  # Soniox REST limit is 5000 characters
AUDIO_CHUNK = 1_000_000  # Soniox limit is ~2 MB per WebSocket message

FALLBACK_VOICES = ["Maya", "Daniel", "Noah", "Nina", "Emma", "Jack", "Adrian", "Claire", "Grace", "Owen",
                   "Mina", "Kenji", "Rafael", "Mateo", "Lucia", "Sofia", "Oliver", "Arthur", "Isla", "Victoria",
                   "Cooper", "Mason", "Ruby", "Elise", "Arjun", "Rohan", "Priya", "Meera"]

log = logging.getLogger("soniox-adapter")
_voices_cache: dict = {"at": 0.0, "voices": []}


def api_key() -> str:
    path = os.environ.get("SONIOX_API_KEY_FILE", "")
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            key = f.read().strip()
        if key:
            return key
    key = os.environ.get("SONIOX_API_KEY", "").strip()
    if not key:
        raise web.HTTPUnauthorized(text=json.dumps({"error": {"message": "Soniox API key is missing"}}),
                                   content_type="application/json")
    return key


def error(status: int, message: str) -> web.Response:
    return web.json_response({"error": {"message": message}}, status=status)


def wav_from_pcm16(pcm: bytes, rate: int) -> bytes:
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVE"
    header += b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
    header += b"data" + struct.pack("<I", len(pcm))
    return header + pcm


def split_text(text: str, limit: int = TTS_TEXT_LIMIT) -> list[str]:
    if len(text) <= limit:
        return [text]
    parts, current = [], ""
    for sentence in re.split(r"(?<=[.!?…])\s+|\n+", text):
        while len(sentence) > limit:  # a single huge sentence: hard split on a space
            cut = sentence.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            parts.append(sentence[:cut])
            sentence = sentence[cut:].lstrip()
        if len(current) + len(sentence) + 1 > limit:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        parts.append(current)
    return [p for p in parts if p.strip()]


async def soniox_voices(session: aiohttp.ClientSession) -> list[dict]:
    if _voices_cache["voices"] and time.time() - _voices_cache["at"] < 3600:
        return _voices_cache["voices"]
    async with session.get(f"{API_BASE}/v1/tts-models",
                           headers={"Authorization": f"Bearer {api_key()}"}) as r:
        if r.status != 200:
            # Keys without model-listing permission still can generate speech: use the documented voices.
            log.info("Voice list unavailable (%s), using built-in list", r.status)
            voices = [{"id": v, "name": v} for v in FALLBACK_VOICES]
            _voices_cache.update(at=time.time(), voices=voices)
            return voices
        body = await r.json()
    models = body.get("models", [])
    model = next((m for m in models if m.get("id") == TTS_MODEL), models[0] if models else {})
    voices = [{"id": v["id"], "name": v["id"], "gender": v.get("gender"), "description": v.get("description")}
              for v in model.get("voices", []) if v.get("id")]
    _voices_cache.update(at=time.time(), voices=voices)
    return voices


async def handle_models(request: web.Request) -> web.Response:
    return web.json_response({"object": "list", "data": [
        {"id": STT_ID, "object": "model", "owned_by": "soniox", "task": "automatic-speech-recognition"},
        {"id": TTS_ID, "object": "model", "owned_by": "soniox", "task": "text-to-speech"},
    ]})


async def handle_voices(request: web.Request) -> web.Response:
    try:
        voices = await soniox_voices(request.app["session"])
    except web.HTTPException as e:
        return error(502, f"Soniox voices failed: {e.text}")
    return web.json_response({"voices": voices})


async def handle_speech(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return error(400, "Invalid JSON body")
    text = str(body.get("input", "")).strip()
    if not text:
        return error(400, "Missing input")
    session = request.app["session"]
    voice = str(body.get("voice") or TTS_VOICE)
    try:
        names = {v["id"].lower(): v["id"] for v in await soniox_voices(session)}
        voice = names.get(voice.lower(), TTS_VOICE)
    except web.HTTPException:
        pass
    language = str(body.get("language") or TTS_LANGUAGE)
    pcm = bytearray()
    started = time.time()
    for chunk in split_text(text):
        payload = {"model": TTS_MODEL, "language": language, "voice": voice, "audio_format": "pcm_s16le",
                   "sample_rate": SAMPLE_RATE, "text": chunk}
        if isinstance(body.get("speed"), (int, float)):
            payload["speed"] = max(0.7, min(1.3, float(body["speed"])))
        async with session.post(TTS_URL, json=payload,
                                headers={"Authorization": f"Bearer {api_key()}"}) as r:
            if r.status != 200:
                detail = await r.text()
                log.warning("TTS failed %s: %s", r.status, detail[:300])
                return error(401 if r.status == 401 else 502, f"Soniox TTS failed ({r.status}): {detail[:300]}")
            pcm.extend(await r.read())
    log.info("TTS %d chars, voice %s, %.2fs", len(text), voice, time.time() - started)
    return web.Response(body=wav_from_pcm16(bytes(pcm), SAMPLE_RATE), content_type="audio/wav")


async def handle_transcriptions(request: web.Request) -> web.Response:
    reader = await request.multipart()
    audio, language = b"", None
    async for part in reader:
        if part.name == "file":
            audio = await part.read(decode=False)
        elif part.name == "language":
            language = (await part.text()).strip() or None
        else:
            await part.read()
    if not audio:
        return error(400, "Missing file")
    hints = [language] if language and language != "automatic" else STT_LANGUAGES
    config = {"model": STT_MODEL, "audio_format": "auto", "language_hints": hints}
    started = time.time()
    tokens: list[str] = []
    try:
        async with request.app["session"].ws_connect(
                STT_WS_URL, headers={"Authorization": f"Bearer {api_key()}"}, heartbeat=20) as ws:
            await ws.send_str(json.dumps(config))
            for i in range(0, len(audio), AUDIO_CHUNK):
                await ws.send_bytes(audio[i:i + AUDIO_CHUNK])
            await ws.send_str("")  # empty text frame ends the stream
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    if msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                        break
                    continue
                data = json.loads(msg.data)
                if data.get("error_code") or data.get("error_type"):
                    status = 401 if data.get("error_code") == 401 else 502
                    return error(status, f"Soniox STT failed: {data.get('error_message', data)}")
                for t in data.get("tokens", []):
                    if t.get("is_final") and t.get("text") not in ("<end>", "<fin>"):
                        tokens.append(t["text"])
                if data.get("finished"):
                    break
    except web.HTTPException:
        raise
    except Exception as e:  # network problems
        log.warning("STT error: %s", e)
        return error(502, f"Soniox STT connection failed: {e}")
    text = "".join(tokens).strip()
    log.info("STT %.1f KB, %d chars, %.2fs", len(audio) / 1024, len(text), time.time() - started)
    return web.json_response({"text": text})


async def handle_root(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok", "service": "soniox-voice-adapter", "base": f"http://127.0.0.1:{PORT}/v1"})


async def on_startup(app: web.Application) -> None:
    app["session"] = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120))


async def on_cleanup(app: web.Application) -> None:
    await app["session"].close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    app = web.Application(client_max_size=64 * 1024 * 1024)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    app.router.add_get("/", handle_root)
    for prefix in ("/v1", ""):
        app.router.add_get(f"{prefix}/models", handle_models)
        app.router.add_get(f"{prefix}/audio/voices", handle_voices)
        app.router.add_get(f"{prefix}/audio/speech/voices", handle_voices)
        app.router.add_post(f"{prefix}/audio/speech", handle_speech)
        app.router.add_post(f"{prefix}/audio/transcriptions", handle_transcriptions)
    web.run_app(app, host="127.0.0.1", port=PORT, print=None, access_log=None)


if __name__ == "__main__":
    main()
