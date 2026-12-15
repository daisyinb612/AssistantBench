"""Controlled Qwen judgments at fixed video cutoffs, isolated from live coaching."""

import asyncio
import csv
import hashlib
import json
import math
import time
import uuid
from collections import Counter
from pathlib import Path

from websockets.asyncio.client import connect

from runbench.input_time import load_schedule
from runbench.model_config import load_model
from . import qwen
from .common import RealtimeError, receive, rubric_items, send, wait_event
from .prompt import CHECKLIST_PROMPT, CHECKLIST_REQUEST, CHECKLIST_TOOL


BATCH_SIZE = 5
RETRY_REQUEST = "上次返回的下列项目缺失、重复或字段无效。请重新完整填写，两个理由都要写具体文字。"
REPLY_TIMEOUT = 60
# A large uncommitted turn can be discarded in its entirety by the provider.
# Leave room for the rubric and generated text in the multimodal context.
MEDIA_CHUNK_S = 45
MAX_TURN_S = 60
COLUMNS = (*qwen.V3_COLUMNS, "round_id", "node_end_time", "feedback_reason", "status", "attempts", "failure")


def prompt_fingerprint(instructions):
    digest = instructions + CHECKLIST_REQUEST + RETRY_REQUEST + json.dumps(CHECKLIST_TOOL)
    return hashlib.sha256(digest.encode()).hexdigest()


def validate_reply(call, codes):
    """Keep valid siblings. A duplicate is ambiguous even if one copy is valid."""
    if call.get("name") != CHECKLIST_TOOL["name"]:
        raise ValueError("没有收到指定的工具调用")
    data = json.loads(call.get("arguments") or "null")
    if not isinstance(data, dict) or set(data) != {"judgments"} or not isinstance(data["judgments"], list):
        raise ValueError("judgments 格式无效")
    items = data["judgments"]
    counts = Counter(x["errotype_id"] for x in items
                     if isinstance(x, dict) and isinstance(x.get("errotype_id"), str))
    valid = {}
    errors = {code: "编号重复" if counts[code] > 1 else "未返回有效判断" for code in codes}
    for item in items:
        if not isinstance(item, dict):
            continue
        code = item.get("errotype_id")
        if not isinstance(code, str) or code not in codes or counts[code] != 1:
            continue
        verdict, advise = item.get("judge_result"), item.get("feedback_0_1")
        reason, why = item.get("judge_reason"), item.get("feedback_reason")
        text = item.get("feedback_content", "")
        if type(verdict) is not int or verdict not in (0, 1, 2):
            errors[code] = "三分类无效"
        elif type(advise) is not int or advise not in (0, 1) or (advise and verdict != 1):
            errors[code] = "反馈决定无效"
        elif not all(isinstance(s, str) and s.strip() for s in (reason, why)):
            errors[code] = "未提供判定或反馈依据"
        elif not isinstance(text, str) or bool(text.strip()) != bool(advise):
            errors[code] = "反馈内容与决定不匹配"
        else:
            # Never copy model-supplied times, GT windows or identifiers into the output.
            valid[code] = dict(judge_result=verdict, judge_reason=reason.strip(),
                               feedback_0_1=advise, feedback_reason=why.strip(), feedback_content=text.strip())
            del errors[code]
    return valid, errors


async def read_reply(ws):
    calls = []
    while True:
        event = await receive(ws)
        if event["type"] == "response.function_call_arguments.done":
            calls.extend(event.get("items", [event]))
        elif event["type"] == "response.done":
            reply = event.get("response", {})
            if not calls:
                calls = [x for x in reply.get("output", []) if x.get("type") == "function_call"]
            if reply.get("status") != "completed" or len(calls) != 1:
                raise ValueError("本次没有返回一次完整工具调用")
            return calls[0], reply.get("usage")
        elif event["type"] == "response.canceled":
            raise ValueError("回复取消")


async def ask(ws, codes, cutoff, event, number, attempt):
    prompt = CHECKLIST_REQUEST.format(cutoff=cutoff, count=len(codes), codes=", ".join(codes))
    if attempt == 2:
        prompt = RETRY_REQUEST + prompt
    request_id = uuid.uuid4().hex
    start = time.monotonic()
    call = usage = None
    await qwen.request_decision(ws, prompt=prompt)
    try:
        async with asyncio.timeout(REPLY_TIMEOUT):
            call, usage = await read_reply(ws)
        valid, errors = validate_reply(call, codes)
    except (ValueError, TypeError) as exc:
        valid, errors = {}, dict.fromkeys(codes, str(exc))
    except TimeoutError:
        # Do not consume the previous response as the next batch's answer.
        await send(ws, "response.cancel")
        async with asyncio.timeout(10):
            while (await receive(ws))["type"] not in ("response.done", "response.canceled"):
                pass
        valid, errors = {}, dict.fromkeys(codes, "判断超时")
    event("attempt", round_id=number, decision_id=request_id, attempt=attempt,
          observed_until_s=cutoff, requested=codes, errors=errors, call=call, usage=usage,
          duration_ms=round(1000 * (time.monotonic() - start)))
    return valid, errors, request_id


async def judge_round(ws, point, cutoff, records, event):
    for offset in range(0, len(point.codes), BATCH_SIZE):
        pending = point.codes[offset:offset + BATCH_SIZE]
        for attempt in (1, 2):
            valid, errors, request = await ask(ws, pending, cutoff, event, point.number, attempt)
            for code in pending:
                row = records[code]
                row.update(observed_until_s=cutoff, attempts=attempt, decision_id=request)
                if code in valid:
                    row.update(valid[code], status="ok", failure="")
                else:
                    row.update(status="failed", failure=errors[code])
            if not errors:
                break
            pending = tuple(errors)


async def commit(ws):
    await qwen.commit(ws)
    await wait_event(ws, "input_audio_buffer.committed")


async def forward_while_listening(replay, ws, points, records, event):
    """Drain provider events between widely spaced checkpoints, including early errors."""
    class Channel:
        send = ws.send

        async def recv(self):
            return await queue.get()

    queue = asyncio.Queue()

    async def listen():
        while True:
            raw = await ws.recv()
            payload = json.loads(raw)
            if payload.get("type") == "error":
                raise RealtimeError(payload.get("error") or payload)
            if payload.get("type") in ("input_audio_buffer.committed", "response.done",
                                       "response.function_call_arguments.done", "response.canceled"):
                queue.put_nowait(raw)

    listener = asyncio.create_task(listen())
    driver = asyncio.create_task(drive_checklist(replay, Channel(), points, records, event))
    try:
        await asyncio.wait([listener, driver], return_when=asyncio.FIRST_COMPLETED)
        if listener.done():
            await listener
        await driver
    finally:
        for task in (listener, driver):
            task.cancel()
        await asyncio.gather(listener, driver, return_exceptions=True)


async def drive_checklist(replay, ws, points, records, event):
    """Hold the next packet locally until all queries at the current cutoff finish."""
    pos = packets = frames = 0
    last = committed = 0.0
    first_frame = None
    origin = time.monotonic()
    while pos < len(points):
        item = json.loads(await asyncio.wait_for(replay.recv(), timeout=60))
        kind, timestamp = item["type"], float(item["t_s"])
        if not math.isfinite(timestamp) or timestamp < last or kind not in ("audio", "frame", "end"):
            raise ValueError("回放事件无效或时间倒退")
        if kind == "end" and any(p.cutoff is not None and p.cutoff > timestamp for p in points[pos:]):
            raise ValueError("判断时间超出视频长度")
        # Include *all* events at t (audio and frame can share a timestamp).
        while pos < len(points):
            point = points[pos]
            if kind != "end" and (point.cutoff is None or timestamp <= point.cutoff):
                break
            started = time.monotonic()
            if packets:
                await commit(ws)
                committed = last
                packets = 0
            elif not committed or first_frame is not None:
                raise ValueError("当前视频前缀缺少可提交的音频")
            event("round", round_id=point.number, node_end_time=point.cutoff, observed_until_s=last,
                  frames=frames, requested=point.codes)
            await judge_round(ws, point, last, records, event)
            origin += time.monotonic() - started
            pos += 1
        if pos == len(points):
            break
        if kind == "end":
            raise ValueError("片尾仍有未处理轮次")
        await asyncio.sleep(max(0.0, origin + timestamp - time.monotonic()))
        if kind == "audio":
            await send(ws, "input_audio_buffer.append", audio=item["data"])
            packets += 1
            if first_frame is not None:
                await send(ws, "input_image_buffer.append", image=first_frame)
                first_frame = None
        else:
            frames += 1
            if packets:
                await send(ws, "input_image_buffer.append", image=item["data"])
            elif first_frame is None:
                first_frame = item["data"]
            else:
                raise ValueError("连续画面缺少同步原声")
        last = timestamp
        if packets and last - committed >= MEDIA_CHUNK_S and (
                points[pos].cutoff is None or points[pos].cutoff - committed > MAX_TURN_S):
            started = time.monotonic()
            await commit(ws)
            await send(ws, "conversation.item.create", item={
                "type": "message", "role": "user",
                "content": [{"type": "input_text", "text": "连接检查，仅回复收到，不做量规判断。"}],
            })
            await send(ws, "response.create")
            async with asyncio.timeout(REPLY_TIMEOUT):
                while (reply := await receive(ws))["type"] != "response.done":
                    pass
            response = reply["response"]
            event("keepalive", observed_until_s=last, usage=response.get("usage"),
                  status=response.get("status"))
            if response.get("status") != "completed":
                raise ValueError("分段提交未完成")
            origin += time.monotonic() - started
            committed, packets = last, 0


async def evaluate_checklist(args):
    rubric = args.rubric.read_text(encoding="utf-8-sig")
    index = qwen.index_rubric(rubric_items(rubric, ordered=True))
    instructions = CHECKLIST_PROMPT.format(experiment=args.experiment, rubric=rubric)
    folder = args.output_dir
    folder.mkdir(parents=True, exist_ok=True)
    result, log = folder / "scheduled_result.csv", folder / "log.jsonl"
    if any((folder / name).exists() for name in (result.name, log.name, "online_result.csv", "result.jsonl", "annotations.jsonl")):
        raise FileExistsError("输出目录已有结果，请为本次定点判断指定新目录")
    run_id = args.run_id or uuid.uuid4().hex
    # The local replay keeps running during inference. Buffer it here and pace
    # the provider separately so a slow answer cannot expose subsequent frames.
    async with connect(args.replay_url, max_size=None, max_queue=None) as replay:
        first = json.loads(await asyncio.wait_for(replay.recv(), timeout=30))
        video = first.get("video_id")
        if first.get("type") != "start" or not video or Path(video).name != video or float(first.get("start_s", 0)) != 0:
            raise ValueError("定点判断须从有 video_id 的片头开始回放")
        path = args.input_time
        if path.is_dir():
            path = path / (video + ".csv")
        if path.stem != video:
            raise ValueError("时间表文件名与回放 video_id 不一致")
        points = load_schedule(path, index)
        cfg = load_model("realtime_model", qwen.MODEL)
        records = {code: qwen.rubric_row(index, video, code) for code in index}
        for point in points:
            for code in point.codes:
                records[code].update(run_id=run_id, round_id=point.number, attempts=0,
                                     node_end_time=point.cutoff if point.cutoff is not None else "END",
                                     status="not_run", failure="本轮未执行", feedback_delivered=0)
        with log.open("x", encoding="utf-8") as stream:
            def event(kind, **fields):
                print(json.dumps(dict(event_type=kind, run_id=run_id, video_id=video, **fields),
                                 ensure_ascii=False), file=stream, flush=True)

            event("session_start", model=cfg["model_name"], protocol="qwen_scheduled", rounds=len(points),
                  media_chunk_s=MEDIA_CHUNK_S, max_turn_s=MAX_TURN_S,
                  batch_size=BATCH_SIZE, prompt_sha256=prompt_fingerprint(instructions),
                  input_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            try:
                async with qwen.session(cfg, instructions, tools=[CHECKLIST_TOOL]) as ws:
                    await forward_while_listening(replay, ws, points, records, event)
            except Exception as exc:
                event("aborted", reason=type(exc).__name__)
                raise
            finally:
                # Interrupted files remain inspectable. Scoring requires the completion event.
                with result.open("x", encoding="utf-8-sig", newline="") as output:
                    writer = csv.DictWriter(output, fieldnames=COLUMNS, lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(records.values())
            event("checklist_complete", items=len(records), failed=sum(r["status"] == "failed" for r in records.values()))
