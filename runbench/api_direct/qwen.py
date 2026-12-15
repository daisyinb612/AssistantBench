"""DashScope Qwen Omni realtime session and turn controls."""

import csv
import json
from contextlib import asynccontextmanager
from urllib.parse import urlencode

from websockets.asyncio.client import connect

from .common import send, validate_times, wait_event
from .prompt import DECISION_TOOL, V3_DECISION_TOOL, V3_REQUEST


MODEL = "qwen3.8-omni-flash-realtime"
DEFAULT_INTERVAL_S = 2.0
FOLLOWUP_RESPONSE = True  # The function call and spoken feedback are separate responses.
NATIVE_TURNS = False


def index_rubric(items):
    """V3 only asks for the error code, so its mapping must be unambiguous."""
    index = {}
    for code, action, node, phase in items:
        if code in index:
            raise ValueError(f"量规中 {code} 对应多组操作、节点或阶段")
        index[code] = (action, node, phase)
    return index


V3_COLUMNS = (*DECISION_TOOL["parameters"]["properties"], "observed_until_s", "feedback_time",
              "feedback_delivered", "decision_id", "run_id")


def rubric_row(index, video_id, code):
    action, node, phase = index[code]
    row = dict.fromkeys(V3_COLUMNS)
    row.update(video_id=video_id, errotype_id=code, action_id=action, node_id=node, phase_id=phase)
    return row


def parse_v3_decision(call, index, video_id, cutoff):
    """Validate the entire tool call before allowing any item or speech through."""
    if call.get("name") != V3_DECISION_TOOL["name"]:
        raise ValueError("未知工具调用")
    data = json.loads(call.get("arguments") or "null")
    fields = V3_DECISION_TOOL["parameters"]["properties"]
    if not isinstance(data, dict) or data.keys() - fields.keys():
        raise ValueError("V3 判断格式或字段错误")
    items = data.get("judgments")
    if not isinstance(items, list):
        raise ValueError("judgments 必须为数组")
    rows = {}
    for item in items:
        if not isinstance(item, dict) or item.keys() - fields["judgments"]["items"]["properties"].keys():
            raise ValueError("量规判断格式或字段错误")
        code = item.get("errotype_id")
        if not isinstance(code, str) or code not in index or code in rows:
            raise ValueError("错误编号必须来自当前量规且同轮不能重复")
        verdict, reason = item.get("judge_result"), item.get("judge_reason")
        if type(verdict) is not int or verdict not in (0, 1, 2):
            raise ValueError("judge_result 必须是整数 0、1 或 2")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("每个量规判断须给出依据")
        validate_times(item, ("node_starttime", "node_endtime"), cutoff)
        row = rubric_row(index, video_id, code)
        row.update(item)
        row.update(judge_reason=reason.strip(), feedback_0_1=0, feedback_content="")
        rows[code] = row

    feedback = data.get("feedback_0_1")
    target = data.get("feedback_errotype_id", "")
    content = data.get("feedback_content", "")
    if type(feedback) is not int or feedback not in (0, 1):
        raise ValueError("feedback_0_1 必须是整数 0 或 1")
    if not isinstance(target, str) or not isinstance(content, str):
        raise ValueError("反馈编号和内容须为文本")
    if feedback:
        if target not in rows or rows[target]["judge_result"] != 1 or not content.strip():
            raise ValueError("反馈必须指定本轮判为 1 的一个编号并提供指导语")
        rows[target].update(feedback_0_1=1, feedback_content=content.strip())
    elif target.strip() or content.strip():
        raise ValueError("不反馈时不得指定反馈编号或内容")
    return list(rows.values())


def summary_priority(row):
    """Keep a single traceable observation, preferring the first delivered reminder."""
    if row["judge_result"] == 1:
        return (3 + row["feedback_0_1"] + row["feedback_delivered"], -row["observed_until_s"])
    return (2 if row["judge_result"] == 0 else 1, row["observed_until_s"])


def write_online_result(output, index, video_id, run_id):
    """Collapse online observations only. Missing judgments stay blank in the GT-shaped view."""
    selected = {}
    with (output / "annotations.jsonl").open(encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            code = row["errotype_id"]
            if code not in selected or summary_priority(row) > summary_priority(selected[code]):
                selected[code] = row
    with (output / "online_result.csv").open("x", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=V3_COLUMNS)
        writer.writeheader()
        for code in index:
            row = selected.get(code)
            if row is None:
                row = rubric_row(index, video_id, code)
                row["run_id"] = run_id
            writer.writerow(row)


@asynccontextmanager
async def session(cfg, instructions, *, tools=None, auto_turns=False):
    url = cfg["base_url"] + "?" + urlencode({"model": cfg["model_name"]})
    async with connect(url, additional_headers={"Authorization": "Bearer " + cfg["api_key"]}) as ws:
        await wait_event(ws, "session.created")
        await send(ws, "session.update", session={
            "modalities": cfg["modalities"], "voice": cfg["voice"], "instructions": instructions,
            "turn_detection": {"type": "semantic_vad"} if auto_turns else None,
            "input_audio_format": "pcm16", "output_audio_format": "pcm16",
            "tools": [DECISION_TOOL] if tools is None else tools,
        })
        await wait_event(ws, "session.updated")
        yield ws


async def commit(ws):
    await send(ws, "input_audio_buffer.commit")


async def request_decision(ws, *, cutoff=None, prompt=None):
    if cutoff is not None:
        prompt = V3_REQUEST.format(cutoff=cutoff)
    if prompt is not None:
        # Otherwise the next response can just acknowledge the previous tool output.
        await send(ws, "conversation.item.create", item={
            "type": "message", "role": "user",
            "content": [{"type": "input_text", "text": prompt}],
        })
    await send(ws, "response.create", response={
        "tool_choice": {"type": "function", "name": DECISION_TOOL["name"]},
    })


async def answer_call(ws, call_id, message):
    await send(ws, "conversation.item.create", item={
        "type": "function_call_output", "call_id": call_id, "output": message,
    })
