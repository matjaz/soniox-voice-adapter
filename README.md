# Soniox voice adapter for OpenBot

A small local server that lets OpenBot's **Settings > Voice > Voice server** use
[Soniox](https://soniox.com) for dictation (STT `stt-rt-v6`) and spoken replies
(TTS `tts-rt-v2`). It exposes the OpenAI audio API shape on
`http://127.0.0.1:8790/v1` and translates each call to Soniox.

| OpenBot calls | Adapter does |
|---|---|
| `GET /v1/models` | Lists `soniox-stt-rt-v6` and `soniox-tts-rt-v2` |
| `GET /v1/audio/voices` | Lists Soniox voices (built-in list if the key cannot list models) |
| `POST /v1/audio/speech` | Soniox REST TTS, returns 24 kHz PCM16 WAV |
| `POST /v1/audio/transcriptions` | Sends the WAV to Soniox real-time STT over WebSocket, returns `{"text": ...}` |

## Requirements
- macOS, [uv](https://docs.astral.sh/uv/) (installs `aiohttp` on first run)
- A Soniox API key with Speech-to-Text and Text-to-Speech permissions

## Install
```sh
./install.sh /path/to/file/with/soniox-key
```
This writes `~/Library/LaunchAgents/com.openbot.soniox-voice-adapter.plist`, starts the
adapter at login and restarts it if it stops. The key file is read on every request and
never copied into this project.

Run by hand instead: `SONIOX_API_KEY=... uv run --script adapter.py`

## OpenBot settings
- Address: `http://127.0.0.1:8790/v1`
- API key: empty (the adapter listens only on this computer)
- Dictation model: `soniox-stt-rt-v6`
- Spoken replies model: `soniox-tts-rt-v2`, any voice (default `Maya`)

## Options
Environment variables (in the plist template or the shell):

| Variable | Default | Meaning |
|---|---|---|
| `SONIOX_API_KEY_FILE` | | File with the key (preferred) |
| `SONIOX_API_KEY` | | Key itself, if no file |
| `SONIOX_TTS_LANGUAGE` | `sl` | Language of spoken replies |
| `SONIOX_TTS_VOICE` | `Maya` | Voice used when the requested one is unknown |
| `SONIOX_STT_LANGUAGES` | `sl,en` | Dictation language hints when OpenBot sends none |
| `SONIOX_REGION` | US | `eu`, `jp` or `in` for a regional Soniox project |
| `ADAPTER_PORT` | `8790` | Local port |

## Operations
- Log: `~/Library/Logs/soniox-voice-adapter.log`
- Restart: `launchctl kickstart -k gui/$(id -u)/com.openbot.soniox-voice-adapter`
- Remove: `./uninstall.sh`

## Limits
- No streaming: OpenBot's Voice server sends whole recordings and waits for whole WAV
  replies, so each step waits for the previous one (about 1.5 to 3 s each in tests).
  See openbot-hub/openbot#31572.
- Spoken replies use one fixed language (`SONIOX_TTS_LANGUAGE`); Soniox handles mixed
  words, but a fully English reply is read with a Slovenian accent.
