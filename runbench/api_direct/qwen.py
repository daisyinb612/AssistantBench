"""DashScope Qwen Omni realtime session and turn controls."""

from contextlib import asynccontextmanager
from urllib.parse import urlencode

from websockets.asyncio.client import connect

from .common import DECISION_TOOL, send, wait_event


MODEL = "qwen3.8-omni-flash-realtime"
FOLLOWUP_RESPONSE = True  # The function call and spoken feedback are separate responses.
NATIVE_TURNS = False


@asynccontextmanager
async def session(cfg, instructions, *, tools=None):
    url = cfg["base_url"] + "?" + urlencode({"model": cfg["model_name"]})
    async with connect(url, additional_headers={"Authorization": "Bearer " + cfg["api_key"]}) as ws:
        await wait_event(ws, "session.created")
        await send(ws, "session.update", session={
            "modalities": cfg["modalities"], "voice": cfg["voice"], "instructions": instructions,
            "turn_detection": None, "input_audio_format": "pcm16", "output_audio_format": "pcm16",
            "tools": [DECISION_TOOL] if tools is None else tools,
        })
        await wait_event(ws, "session.updated")
        yield ws


async def commit(ws):
    await send(ws, "input_audio_buffer.commit")


async def request_decision(ws, cutoff):
    await send(ws, "response.create", response={
        "tool_choice": {"type": "function", "name": DECISION_TOOL["name"]},
        "instructions": (
            f"本轮输入截止于视频第 {cutoff:g} 秒。就本轮最新画面和原声重新判断，"
            "用 report_decision 登记决定，包括沉默。judge_reason 写此刻可核对的具体动作或物体，"
            "无法确认请明确说明。遵循本实验量规和会话规则。"
        ),
    })


async def answer_call(ws, call_id, message):
    await send(ws, "conversation.item.create", item={
        "type": "function_call_output", "call_id": call_id, "output": message,
    })
