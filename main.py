"""
Mindflex Therapy Agent — LiveKit Agents worker.

When the mobile client joins a LiveKit room, this worker auto-dispatches
to the room (matched by `agent_name="mindflex-therapy"`) and runs the
full voice loop:

    Cartesia Ink-Whisper (STT) → Claude Sonnet 4.5 (LLM) → Cartesia Sonic-3 (TTS)

Per-call configuration is read from the human participant's metadata JSON:
    { character, language, user_name, voice_id }

The system prompt is built dynamically per call from Supabase:
    main_prompt + character core_prompt + tone, with a voice-call overlay
    that keeps responses short and conversational.

Run locally:
    python main.py dev
"""

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Optional

import httpx
from dotenv import load_dotenv
from loguru import logger

from livekit.agents import (
    Agent,
    AgentSession,
    JobContext,
    WorkerOptions,
    cli,
)
from livekit.plugins import anthropic, cartesia, silero

from voices import get_voice_id

load_dotenv(Path(__file__).parent / ".env", override=True)

# ─── Config ────────────────────────────────────────────────────────────────────

ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"]
CARTESIA_API_KEY = os.environ["CARTESIA_API_KEY"]
SUPABASE_URL = os.environ.get(
    "SUPABASE_URL", "https://yqlbkenkttyxzlbyyjtx.supabase.co"
)
SUPABASE_ANON_KEY = os.environ["SUPABASE_ANON_KEY"]

# livekit-plugins-anthropic uses the Anthropic SDK directly — bare model ID
# (no "anthropic/" prefix). Override via env if needed.
LLM_MODEL = os.environ.get("LLM_MODEL", "claude-sonnet-4-5")
AGENT_NAME = os.environ.get("AGENT_NAME", "mindflex-therapy")

GENDER_MAP = {
    "Marcus": "männlich",
    "Sarah": "weiblich",
    "Liam": "männlich",
    "Emily": "weiblich",
}

VOICE_OVERLAY = """

## Voice Call Mode
You are on a VOICE CALL. Respond as if speaking out loud:
- 1-3 sentences MAX
- Natural and warm, like a close friend
- ONE question at a time
- NO bullet points, lists, markdown, emojis, or special formatting
- NO mentioning reminders or structured interventions
- If distressed, be calm and brief
"""

FALLBACK_PROMPT = (
    "You are a warm, supportive therapist on a voice call. Speak naturally and briefly."
    + VOICE_OVERLAY
)

# ─── Supabase fetch ────────────────────────────────────────────────────────────

_http_client: Optional[httpx.AsyncClient] = None


def _client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            base_url=f"{SUPABASE_URL}/rest/v1",
            headers={
                "apikey": SUPABASE_ANON_KEY,
                "Authorization": f"Bearer {SUPABASE_ANON_KEY}",
            },
            timeout=10.0,
        )
    return _http_client


async def fetch_main_prompt() -> str:
    try:
        resp = await _client().get(
            "/system_config",
            params={"select": "value", "key": "eq.main_prompt"},
        )
        data = resp.json()
        if data:
            return data[0]["value"]
    except Exception as e:
        logger.error(f"main_prompt fetch failed: {e}")
    return ""


async def fetch_character(name: str) -> tuple[str, str]:
    try:
        resp = await _client().get(
            "/therapy_agents",
            params={"select": "core_prompt,tone", "name": f"eq.{name}"},
        )
        data = resp.json()
        if data:
            return (
                data[0].get("core_prompt", ""),
                data[0].get("tone", "warm and supportive"),
            )
    except Exception as e:
        logger.error(f"character fetch failed: {e}")
    return "", "warm and supportive"


def template(prompt: str, character: str, tone: str, gender: str, language: str) -> str:
    prompt = re.sub(r"\{\{\s*characterName\s*\}\}", character, prompt)
    prompt = re.sub(r"\{\{\s*characterDescription\s*\}\}", tone, prompt)
    prompt = re.sub(r"\{\{\s*gender\s*\}\}", gender, prompt)
    prompt = re.sub(r"\{\{\s*language\s*\}\}", language, prompt)
    prompt = re.sub(r"\{\{\s*localTime\s*\}\}", "", prompt)
    return prompt


async def build_system_prompt(character: str, language: str, user_name: str) -> str:
    main_prompt, (core_prompt, tone) = await asyncio.gather(
        fetch_main_prompt(),
        fetch_character(character),
    )
    if not main_prompt:
        return FALLBACK_PROMPT
    gender = GENDER_MAP.get(character, "neutral")
    out = template(main_prompt, character, tone, gender, language)
    if core_prompt:
        out += f"\n\n## Character Identity\n{core_prompt}"
    out += "\n\n## User Context"
    if user_name:
        out += f"\nThe user's name is {user_name}. Address them by name."
    out += f"\nThe user speaks {language}. Always respond in {language}."
    out += VOICE_OVERLAY
    return out


# ─── Agent class ──────────────────────────────────────────────────────────────


class TherapyAgent(Agent):
    def __init__(self, instructions: str):
        super().__init__(instructions=instructions)


# ─── Entrypoint (called by LiveKit when this worker is dispatched) ────────────


async def entrypoint(ctx: JobContext):
    await ctx.connect()
    logger.info(f"agent connected to room={ctx.room.name}")

    # Wait for the human participant so we can read their per-call metadata
    participant = await ctx.wait_for_participant()
    logger.info(f"participant joined: identity={participant.identity}")

    md_raw = participant.metadata or "{}"
    try:
        md = json.loads(md_raw)
    except Exception:
        logger.warning(f"failed to parse participant metadata: {md_raw!r}")
        md = {}

    character = md.get("character", "Sarah")
    language = md.get("language", "English")
    user_name = md.get("user_name", "")
    voice_id = md.get("voice_id") or get_voice_id(character, language)

    logger.info(
        f"call config → character={character} lang={language} "
        f"user={user_name!r} voice_id={voice_id}"
    )

    system_prompt = await build_system_prompt(character, language, user_name)
    logger.info(f"system prompt built ({len(system_prompt)} chars)")

    # Map app language → STT language code (ISO-639-1ish, what Cartesia accepts)
    stt_lang = "en" if language.lower().startswith("english") else "de"

    # VAD pulled from prewarm (loaded once per worker, reused across jobs).
    vad = ctx.proc.userdata.get("vad") or silero.VAD.load()

    session = AgentSession(
        vad=vad,
        stt=cartesia.STT(model="ink-whisper", language=stt_lang),
        llm=anthropic.LLM(model=LLM_MODEL, temperature=0.7),
        tts=cartesia.TTS(model="sonic-3", voice=voice_id),
    )

    await session.start(
        room=ctx.room,
        agent=TherapyAgent(instructions=system_prompt),
    )
    # No initial greeting — the user speaks first.


def prewarm(proc):
    """Run once per worker process at startup, BEFORE the first job arrives.

    Loading Silero VAD here (≈1s on warm cache, several seconds cold) avoids
    the 10s per-job init timeout that fires when load happens inside entrypoint.
    """
    proc.userdata["vad"] = silero.VAD.load()
    logger.info("prewarm: silero VAD loaded")


if __name__ == "__main__":
    cli.run_app(
        WorkerOptions(
            entrypoint_fnc=entrypoint,
            prewarm_fnc=prewarm,
            agent_name=AGENT_NAME,
            # Default is 10s. Cold-start of the per-job Python subprocess
            # (imports + Silero VAD load) takes ~35s on a warm macbook, much
            # more if the VAD model needs to download. 120s buys headroom.
            initialize_process_timeout=120.0,
            # Dev default is 0 idle processes — meaning every single job pays
            # the ~35s cold-start cost. That made the app feel like the agent
            # wasn't joining. Keep 1 warm subprocess ready at all times so the
            # first call after the worker starts is slow, but every call after
            # joins within ~1s. Cost: ~500MB RAM permanently.
            num_idle_processes=1,
        )
    )
