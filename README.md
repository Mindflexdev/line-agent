# Mindflex Therapy Agent (LiveKit)

LiveKit Agents worker that powers real-time therapy voice calls in the
Mindflex mobile app.

## Stack

- **Transport**: LiveKit (WebRTC) — `wss://*.livekit.cloud`
- **STT**: Cartesia Ink-Whisper
- **LLM**: Anthropic Claude Sonnet 4.5
- **TTS**: Cartesia Sonic-3 (per-character voice)
- **VAD**: Silero (built into livekit-agents)

## How it fits

```
mindflex-app  ── WebRTC ──►  LiveKit Cloud SFU  ◄── WebRTC ── this worker
                  ▲
                  │ HTTP POST /voice/token
                  │
            mindflex-voice (mints LiveKit JWT)
```

When a client joins a room, this worker auto-dispatches by `agent_name`
("mindflex-therapy"), reads per-call config from the participant's
metadata JSON (character / language / user_name / voice_id), fetches
the system prompt from Supabase, and starts an `AgentSession`.

## Run locally

```bash
cd mindflex-line-agent
python -m venv .venv
source .venv/bin/activate
pip install -e .
python main.py dev
```

The `dev` subcommand runs the worker in foreground and registers it with
the LiveKit Cloud project specified in `.env`.

## Required env

```
LIVEKIT_URL=wss://your-project.livekit.cloud
LIVEKIT_API_KEY=...
LIVEKIT_API_SECRET=...
ANTHROPIC_API_KEY=...
CARTESIA_API_KEY=...
SUPABASE_URL=https://yqlbkenkttyxzlbyyjtx.supabase.co
SUPABASE_ANON_KEY=...
LLM_MODEL=claude-sonnet-4-5            # optional, default
AGENT_NAME=mindflex-therapy            # optional, default
```
