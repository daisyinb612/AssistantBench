"""Wire events and model-reported judgments shared by both realtime APIs."""

import asyncio
import csv
import io
import json
import re
import uuid

from .prompt import DECISION_TOOL


class RealtimeError(RuntimeError):
    def __init__(self, error):
        self.code = error.get("code") or error.get("status_code")
        self.message = error.get("message")
        super().__init__(f"Realtime API: {self.code} {self.message}")


async def send(ws, kind, **fields):
    await ws.send(json.dumps({"event_id": uuid.uuid4().hex, "type": kind, **fields}, ensure_ascii=False))


async def receive(ws):
    event = json.loads(await ws.recv())
    if event["type"] == "error":
        raise RealtimeError(event.get("error") or event)
    return event


async def wait_event(ws, kind):
    async with asyncio.timeout(30):
        while (await receive(ws))["type"] != kind:
            pass


def rubric_items(rubric, *, ordered=False):
    items = []
    for row in csv.DictReader(io.StringIO(rubric)):
        match = re.search(r"\berrotype_\d+\b", row["error type"])
        if match:
            items.append((match[0], row["action"].split()[0], row["node"].split()[0], row["phase"].split()[0]))
    if not items:
        raise ValueError("量规缺少 errotype 编号")
    return items if ordered else set(items)


def validate_times(data, fields, cutoff):
    previous = None
    for key in fields:
        value = data.get(key)
        if value is None:
            continue
        if type(value) not in (float, int) or not 0 <= value <= cutoff:
            raise ValueError(f"{key} 必须是已观察到的视频秒数")
        if previous is not None and value < previous:
            raise ValueError(f"时间顺序须满足 {' ≤ '.join(fields)}")
        previous = value


def parse_decision(call, errors, cutoff, video_id):
    if call["name"] != DECISION_TOOL["name"]:
        raise ValueError("未知工具调用")
    data = json.loads(call["arguments"])
    if not isinstance(data, dict):
        raise ValueError("判断必须是一个对象")
    properties = DECISION_TOOL["parameters"]["properties"]
    for key in ("judge_result", "feedback_0_1"):
        if type(data.get(key)) is not int or data[key] not in properties[key]["enum"]:
            raise ValueError(f"{key} 必须是规定的整数值")
    identifiers = ("errotype_id", "action_id", "node_id", "phase_id")
    for key in (*identifiers, "judge_reason", "feedback_content"):
        if not isinstance(data.get(key), str):
            raise ValueError(f"{key} 应为文本")
        data[key] = data[key].strip()
    if not data["judge_reason"]:
        raise ValueError("模型未给出判断依据")
    item = tuple(data[key] for key in identifiers)
    if item not in errors and (any(item) or data["judge_result"] != 2):
        raise ValueError("错误、操作、节点和阶段编号须对应量规中的同一行")
    if data["feedback_0_1"] and data["judge_result"] != 1:
        raise ValueError("实时纠正要求已检出具体错误")
    if bool(data["feedback_0_1"]) != bool(data["feedback_content"]):
        raise ValueError("反馈为 1 时须填写建议，为 0 时须留空")
    validate_times(data, ("node_starttime", "node_endtime"), cutoff)
    validate_times(data, ("feedback_early", "feedback_evid", "feedback_latest"), cutoff)
    data["video_id"] = video_id
    return {key: data.get(key) for key in properties}
