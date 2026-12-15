"""Volcengine Doubao Seed Realtime 1.0 (model 1.3.0.0)."""

from contextlib import asynccontextmanager

from websockets.asyncio.client import connect

from .common import send, wait_event
from .prompt import DECISION_TOOL


MODEL = "doubao-seed-realtime-1.0"
FOLLOWUP_RESPONSE = False  # Seed continues the current response after the tool result.
NATIVE_TURNS = True


@asynccontextmanager
async def session(cfg, instructions):
    async with connect(cfg["base_url"], additional_headers={cfg["api_key_header"]: cfg["api_key"]}) as ws:
        await send(ws, "session.create", session={
            "model": cfg["model_name"], "instructions": instructions, "tools": [DECISION_TOOL],
            "audio": {"input": {"format": {"type": "pcm", "rate": 16000}},
                      "output": {"format": {"type": "pcm_s16le", "rate": 24000},
                                 "voice": "zh_female_vv_jupiter_bigtts"}},
        }, extension={"video": {"frame_format": "JPEG", "frame_rate": 2}})
        await wait_event(ws, "session.created")
        yield ws


async def commit(ws):
    await send(ws, "input_audio_buffer.commit")


async def answer_call(ws, call_id, message):
    await send(ws, "conversation.item.create", items=[{
        "role": "tool", "call_id": call_id, "content": [{"type": "input_text", "text": message}],
    }])
