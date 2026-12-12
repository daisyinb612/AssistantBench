"""DashScope Qwen Omni realtime session and turn controls."""

from contextlib import asynccontextmanager
from urllib.parse import urlencode

from websockets.asyncio.client import connect

from .common import DECISION_TOOL, send, wait_event


MODEL = "qwen3.8-omni-flash-realtime"
FOLLOWUP_RESPONSE = True  # The function call and spoken feedback are separate responses.
NATIVE_TURNS = False


@asynccontextmanager
async def session(cfg, instructions):
    url = cfg["base_url"] + "?" + urlencode({"model": cfg["model_name"]})
    async with connect(url, additional_headers={"Authorization": "Bearer " + cfg["api_key"]}) as ws:
        await wait_event(ws, "session.created")
        await send(ws, "session.update", session={
            "modalities": cfg["modalities"], "voice": cfg["voice"], "instructions": instructions,
            "turn_detection": None, "input_audio_format": "pcm16", "output_audio_format": "pcm16",
            "tools": [DECISION_TOOL],
        })
        await wait_event(ws, "session.updated")
        yield ws


async def commit(ws):
    await send(ws, "input_audio_buffer.commit")
    await send(ws, "response.create", response={
        "tool_choice": {"type": "function", "name": DECISION_TOOL["name"]},
        "instructions": "现在先用 report_decision 登记这次判断，包括沉默。遵循本实验量规和会话规则。",
    })


async def answer_call(ws, call_id, message):
    await send(ws, "conversation.item.create", item={
        "type": "function_call_output", "call_id": call_id, "output": message,
    })
