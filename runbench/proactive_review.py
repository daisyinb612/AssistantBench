"""Run Qwen's post-video, per-errotype review from time-indexed audiovisual observations."""

import argparse
import asyncio
import base64
import csv
import json
import math
import re
import tempfile
import time
from pathlib import Path

from runbench.api_direct import qwen
from runbench.api_direct.common import receive, send, wait_event
from runbench.model_config import load_model
from tasks.phy_01_001.environment.replay.replay import prepare


OBSERVE = """逐段观察实验录像。按发生顺序描述能看清或听清的具体动作、器材状态、表盘、记录和收尾。
指针读数、接线端点、单位或操作时序看不清时，明确说明取证限制。只描述本段可核对的证据。"""
REVIEW = """你负责主动实验指导测试结束后的逐项复核。每个指定的量规编号都要独立判断，并给出针对该项的中文评语。
judge_result 取“检出”“未见该错误”或“证据不足”。检出须有明确错误证据；未见该错误须有足以检查该操作的观察。
对遮挡、刻度模糊、各段观察矛盾或遗漏关键先后的情况，填证据不足。录像质量类条目评价拍摄条件。
若要检出漏做某步，需能连续看清操作机会及前后状态；仅凭片段摘要没有描述这个动作，判证据不足。
若要判断数值、节数或状态是否改变，必须能辨认前后两个状态；只看清一次时判证据不足。
带测次或操作位置的编号只评价指定的那一次，依据和评语注明该测次或动作。第一组、第二组以记录或操作证据区分；
同一次重做不能自动算作第二组。证据无法归属到指定测次时填证据不足，可定位的片段按实际填写。
judge_reason 写可复核的观察或缺失条件；review_feedback 是视频结束后的逐项评语，即使全程没有实时提醒也要填写。
judge_reason 与 review_feedback 各限一至两句、160 字以内，只写最终依据或评语，不写猜测过程。
每段观察有一个整数 segment_id。用 evidence_segment_ids 引用支持本项判断的片段编号，无法定位时返回 []。
客户端按这些编号把原片起止秒数写入 review_evidence_spans_s。
feedback_content、feedback_0_1、呈现时间、语音、run_id 和日志字段由客户端依据真实运行记录填写，不生成模拟提醒。"""
TEXT = {"type": "string"}
OBS_TOOL = {
    "type": "function", "name": "record_observation", "description": "保存当前录像片段的观察与局限",
    "parameters": {"type": "object", "properties": {"observations": TEXT, "limitations": TEXT},
                   "required": ["observations", "limitations"]},
}
ITEM = {
    "errotype_id": TEXT,
    "judge_result": {"type": "string", "enum": ["检出", "未见该错误", "证据不足"]},
    "judge_reason": TEXT,
    "review_feedback": TEXT,
    "evidence_segment_ids": {"type": "array", "items": {"type": "integer"}},
}
REVIEW_TOOL = {
    "type": "function", "name": "submit_review", "description": "返回本组全部编号和逐项复核结果",
    "parameters": {"type": "object", "properties": {"items": {"type": "array", "items": {
        "type": "object", "properties": ITEM, "required": list(ITEM)}}}, "required": ["items"]},
}


async def tool_reply(ws, tool, instructions):
    await send(ws, "response.create", response={
        "tool_choice": {"type": "function", "name": tool["name"]}, "instructions": instructions})
    calls = []
    async with asyncio.timeout(100):
        while True:
            event = await receive(ws)
            if event["type"] == "response.function_call_arguments.done" and event.get("name") == tool["name"]:
                calls.append(json.loads(event["arguments"]))
            if event["type"] == "response.done":
                response = event["response"]
                if response.get("status") != "completed" or len(calls) != 1:
                    raise ValueError(f"{tool['name']} 未返回一次完整的工具调用")
                return calls[0], response["id"]


async def observe(directory, span, cfg):
    start, end = span
    prompt = f"{OBSERVE}\n本段为原视频第 {start:g} 至 {end:g} 秒。调用 record_observation 保存记录。"
    async with qwen.session(cfg, prompt, tools=[OBS_TOOL]) as ws:
        with (directory / "audio.pcm").open("rb") as audio:
            audio.seek(round(start * 16000) * 2)
            clock = time.monotonic()
            for frame_index in range(int(start * 2), math.ceil(end * 2)):
                t = frame_index / 2
                n = round((min(t + 0.5, end) - t) * 16000) * 2
                pcm = audio.read(n)
                if not pcm:
                    raise ValueError(f"视频第 {t:g} 秒缺少对应音频")
                await asyncio.sleep(max(0, clock + t - start + len(pcm) / 32000 - time.monotonic()))
                await send(ws, "input_audio_buffer.append", audio=base64.b64encode(pcm).decode())
                frame = directory / f"{frame_index:06d}.jpg"
                if frame.exists():
                    await send(ws, "input_image_buffer.append", image=base64.b64encode(frame.read_bytes()).decode())
        await qwen.commit(ws)
        await wait_event(ws, "input_audio_buffer.committed")
        data, response_id = await tool_reply(ws, OBS_TOOL, prompt)
    if not str(data.get("observations") or "").strip() or not isinstance(data.get("limitations"), str):
        raise ValueError("缺少片段观察或取证局限")
    return {"start_s": start, "end_s": end, "observations": data["observations"],
            "limitations": data["limitations"], "response_id": response_id}


async def review_group(group, observations, cfg):
    evidence = [dict(segment_id=i, start_s=r["start_s"], end_s=r["end_s"],
                     observations=r["observations"], limitations=r["limitations"])
                for i, r in enumerate(observations, start=1)]
    question = (REVIEW + "\n分段观察：" + json.dumps(evidence, ensure_ascii=False)
                + "\n本组量规：" + json.dumps(group, ensure_ascii=False)
                + "\n现在调用 submit_review，按本组编号顺序逐项填写。")
    async with qwen.session(cfg, REVIEW, tools=[REVIEW_TOOL]) as ws:
        await send(ws, "conversation.item.create", item={"type": "message", "role": "user",
                   "content": [{"type": "input_text", "text": question}]})
        await wait_event(ws, "conversation.item.created")
        data, response_id = await tool_reply(ws, REVIEW_TOOL, "调用 submit_review，按刚提供的分段观察与量规逐项返回。")
    rows = data.get("items", [])
    if sorted(row["errotype_id"] for row in rows) != sorted(group):
        raise ValueError("复核编号缺失、重复或超出本组")
    bounds = {r["segment_id"]: [r["start_s"], r["end_s"]] for r in evidence}
    for row in rows:
        if row.get("judge_result") not in ITEM["judge_result"]["enum"]:
            raise ValueError("无效复核结论")
        if not all(isinstance(row.get(k), str) and 0 < len(row[k].strip()) <= 160
                   for k in ("judge_reason", "review_feedback")):
            raise ValueError("依据和逐项评语各需 1–160 字")
        ids = row.pop("evidence_segment_ids", None)
        if not isinstance(ids, list) or any(type(i) is not int or i not in bounds for i in ids):
            raise ValueError("复核引用了无效的片段编号")
        row["review_evidence_spans_s"] = [bounds[i] for i in sorted(set(ids))]
    return {"items": rows, "response_id": response_id}


async def batches(jobs, worker, output, args):
    gate = asyncio.Semaphore(3)

    async def call(job):
        async with gate:
            for attempt in range(3):
                try:
                    return await worker(job)
                except (ValueError, KeyError, TimeoutError) as error:
                    if attempt == 2:
                        raise
                    print(f"复核重试 {attempt + 1}: {error}", flush=True)
    results = await asyncio.gather(*(call(job) for job in jobs))
    with output.open("x", encoding="utf-8") as handle:
        for row in results:
            row.update(run_id=args.run_id, video_id=args.video_id)
            print(json.dumps(row, ensure_ascii=False), file=handle)
    return results


async def run(args):
    cfg = load_model("realtime_model", qwen.MODEL)
    labels = {}
    with args.rubric.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            match = re.search(r"\[(errotype_\d+)\]", row["error type"])
            if match:
                labels.setdefault(match[1], []).append([row[k] for k in ("node", "action", "error type")])
    if not labels:
        raise ValueError("量规中缺少错误编号")
    prefix = "test_" if args.run_id.startswith("test_") else ""
    path = args.output_dir / (prefix + "observations.jsonl")
    review = args.output_dir / (prefix + "review.jsonl")
    if review.exists():
        raise FileExistsError(review)
    if path.exists():
        observations = [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines()]
        if not observations or any((r["run_id"], r["video_id"]) != (args.run_id, args.video_id) for r in observations):
            raise ValueError("观察记录的运行或视频编号不匹配")
    else:
        args.output_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as media:
            directory = Path(media)
            duration = prepare(args.video, directory, max_width=1280)
            spans = [(s, min(s + 24, duration)) for s in range(0, math.ceil(duration), 24)]
            observations = await batches(spans, lambda s: observe(directory, s, cfg), path, args)
    print(f"完成 {len(observations)} 段音视频观察", flush=True)
    ids = sorted(labels, key=lambda k: int(k.split("_")[1]))
    groups = [{k: labels[k] for k in ids[i:i+5]} for i in range(0, len(ids), 5)]
    await batches(groups, lambda g: review_group(g, observations, cfg), review, args)
    print(f"完成 {len(ids)} 项复核", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Qwen 按错误类型复核视频，生成依据、逐项评语及证据区间")
    parser.add_argument("--video", required=True, type=Path)
    parser.add_argument("--video-id", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--rubric", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    asyncio.run(run(parser.parse_args()))
