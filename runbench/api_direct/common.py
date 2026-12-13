"""Wire events and model-reported judgments shared by both realtime APIs."""

import asyncio
import json
import uuid


PROMPT = """你是{experiment}实验的主动指导员。视频与同步原声持续输入，无需等待用户提问。
每轮先核对最新动作、器材状态与可见性，再依据当下证据判断；judge_reason 简短写可核对的事实或取证局限。
每次判断先调用 report_decision。只有足以确认量规里的具体 errotype 且现在仍可纠正，才选 guide。
正常尝试、证据不足、刚提醒过且没有新证据、或学生已自行纠正时选 silent。每个新判断点都须调用，
即使上一轮已上报或这一轮选择沉默。未知信息省略。调用工具前不要向学生说话。
工具确认可以指导后，直接面向学生给一句可执行的中文纠正建议。沉默时不要发出指导。
实时指导原话用于 feedback_content；视频结束后的逐项评语由复核阶段另行生成。错误编号只取下列量规提供的编号。
同一错误在不同测次或动作有各自的编号。先识别当前测次和动作，再上报对应编号；无法区分时保持沉默。
实验量规：
{rubric}"""

DECISION_TOOL = {
    "type": "function", "name": "report_decision", "description": "登记本次实验判断并确认是否可以给指导",
    "parameters": {"type": "object", "properties": {
        "judge_result": {"type": "string", "enum": ["guide", "silent"]},
        "errotype_id": {"type": "string", "description": "量规中的错误编号，例如 errotype_8"},
        "node_id": {"type": "string", "description": "当前节点编号，例如 N3"},
        "action_id": {"type": "string", "description": "当前动作编号，例如 A3"},
        "judge_reason": {"type": "string", "description": "画面或原声中的判断依据"},
        "node_start_s": {"type": "number", "description": "可确定时填写节点起始视频秒数"},
        "node_end_s": {"type": "number", "description": "节点已结束且可定位时填写结束秒数"},
    }, "required": ["judge_result", "judge_reason"]},
}


async def send(ws, kind, **fields):
    await ws.send(json.dumps({"event_id": uuid.uuid4().hex, "type": kind, **fields}, ensure_ascii=False))


async def receive(ws):
    event = json.loads(await ws.recv())
    if event["type"] == "error":
        error = event.get("error") or event
        raise RuntimeError(f"Realtime API: {error.get('code') or error.get('status_code')} {error.get('message')}")
    return event


async def wait_event(ws, kind):
    async with asyncio.timeout(30):
        while (await receive(ws))["type"] != kind:
            pass


def parse_decision(call, errors, cutoff):
    if call["name"] != "report_decision":
        raise ValueError("未知工具调用")
    data = json.loads(call["arguments"])
    if not isinstance(data, dict) or data.get("judge_result") not in ("guide", "silent"):
        raise ValueError("模型未给出有效判断")
    for key in ("errotype_id", "judge_reason", "node_id", "action_id"):
        if data.get(key) is not None and not isinstance(data[key], str):
            raise ValueError(f"{key} 应为文本")
    if not (data.get("judge_reason") or "").strip():
        raise ValueError("模型未给出判断依据")
    guide = data["judge_result"] == "guide"
    error = data.get("errotype_id")
    if guide and error not in errors:
        raise ValueError("模型请求指导，但未确认量规中的具体 errotype")
    start, end = data.get("node_start_s"), data.get("node_end_s")
    span = None
    if type(start) in (float, int) and 0 <= start <= cutoff:
        span = (start, end if type(end) in (float, int) and start <= end <= cutoff else None)
    return {"feedback_0_1": int(guide), "errotype_id": error if error in errors else None,
            "node_id": data.get("node_id"), "action_id": data.get("action_id"),
            "judge_reason": data.get("judge_reason"), "node_start_end_time": span}
