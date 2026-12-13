"""Run a direct API baseline against a task's realtime replay WebSocket."""

import argparse
import asyncio
import base64
import hashlib
import json
import math
import re
import time
import uuid
import wave
from dataclasses import dataclass, field
from pathlib import Path

from websockets.asyncio.client import connect

from runbench.methods.output import DecisionRecord, LogRecord
from runbench.model_config import load_model
from . import qwen, seed
from .common import DECISION_TOOL, PROMPT, parse_decision, receive, send


@dataclass
class Turn:
    record: DecisionRecord
    started: float = field(default_factory=time.monotonic)
    reply_id: str | None = None
    feedback_reply_id: str | None = None
    question_id: str | None = None
    awaiting_input_commit: bool = False
    awaiting_tool_done: bool = False
    reported: bool = False
    pcm: bytearray = field(default_factory=bytearray)
    words: list[str] = field(default_factory=list)


class Run:
    def __init__(self, provider, video, result, log, errors, output, run_id=None):
        self.provider = provider
        self.video = video
        self.result = result
        self.log = log
        self.errors = errors
        self.output = output
        self.start = time.monotonic()
        self.run_id = run_id or (output.name if output.name.startswith("test_") else uuid.uuid4().hex)
        self.turn: Turn | None = None
        self.cutoff = self.previous = 0.0
        self.frames = self.packets = 0

    def event(self, kind, *, cutoff=None, turn=None, **detail):
        row = LogRecord(run_id=self.run_id, video_id=self.video,
                        decision_id=turn.record["decision_id"] if turn else None, event_type=kind,
                        elapsed_ms=round((time.monotonic() - self.start) * 1000),
                        observed_until_s=turn.record["observed_until_s"] if turn else cutoff,
                        response_id=turn.reply_id if turn else None, event_detail=detail or None,
                        errotype_id=turn.record["errotype_id"] if turn else None)
        print(json.dumps(row, ensure_ascii=False), file=self.log, flush=True)

    def begin(self, trigger):
        self.event("input_summary", cutoff=self.cutoff, from_s=self.previous, frames=self.frames,
                   audio_packets=self.packets)
        self.previous = self.cutoff
        self.frames = self.packets = 0
        self.turn = Turn(DecisionRecord(video_id=self.video, run_id=self.run_id, errotype_id=None, node_id=None,
            node_start_end_time=None, action_id=None, judge_result="failed", judge_reason=None,
            feedback_0_1=None, feedback_time=None, feedback_content=None, feedback_start_end_time=None,
            feedback_rawaudio=None, observed_until_s=self.cutoff, decision_id=uuid.uuid4().hex))
        self.turn.awaiting_input_commit = not self.provider.NATIVE_TURNS
        self.event("decision_start", turn=self.turn, trigger=trigger)

    def finish(self, failure=None):
        turn = self.turn
        row = turn.record
        if not failure and row["feedback_0_1"] == 0:
            row["judge_result"] = "silent"
        elif not failure and row["feedback_0_1"] == 1:
            text = "".join(turn.words).strip()
            if not text or not turn.pcm or len(turn.pcm) % 2:
                failure = "反馈回复缺少配对的文字或 PCM16 音频"
            else:
                turn.reply_id = turn.feedback_reply_id or turn.reply_id
                path = Path("audio") / (row["decision_id"] + ".wav")
                (self.output / path.parent).mkdir(exist_ok=True)
                with wave.open(str(self.output / path), "wb") as wav:
                    wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                    wav.writeframes(turn.pcm)
                print(text, flush=True)
                shown = time.monotonic() - self.start
                row.update(judge_result="guide", feedback_content=text, feedback_time=shown,
                           feedback_rawaudio=str(path))
                self.event("feedback_display", turn=turn, media_time_s=shown, feedback_content=text,
                           audio_path=str(path), audio_bytes=len(turn.pcm))
        else:
            failure = failure or row["judge_reason"] or "模型未上报有效判断"
        if failure:
            row["judge_reason"] = failure
            self.event("error", turn=turn, reason=failure)
        print(json.dumps(row, ensure_ascii=False), file=self.result, flush=True)
        self.event("decision_end", turn=turn, judge_result=row["judge_result"])
        self.turn = None

    async def model_event(self, ws, event):
        kind = event["type"]
        if kind == "response.created" and self.provider.NATIVE_TURNS:
            question = event.get("question_id")
            if self.turn and self.turn.question_id and question and self.turn.question_id != question:
                self.finish("服务端在上一轮完成前开始新一轮")
            if self.turn is None:
                self.begin("server_turn")
            self.turn.question_id = question
        turn = self.turn
        if turn is None:
            return
        if kind == "input_audio_buffer.committed" and turn.awaiting_input_commit:
            turn.awaiting_input_commit = False
            self.event("input_committed", turn=turn, item_id=event.get("item_id"))
            await self.provider.request_decision(ws, turn.record["observed_until_s"])
            return
        if turn.question_id and event.get("question_id", turn.question_id) != turn.question_id:
            return
        reply = event.get("response") or {}
        turn.reply_id = event.get("response_id") or reply.get("id") or turn.reply_id
        if kind == "response.function_call_arguments.done":
            calls = event.get("items", [event])
            for call in calls:
                try:
                    if turn.reported or len(calls) != 1:
                        raise ValueError("一次判断应上报一个决定")
                    turn.record.update(parse_decision(call, self.errors, turn.record["observed_until_s"]))
                    allowed = turn.record["feedback_0_1"] == 1
                except (ValueError, KeyError, TypeError) as exc:
                    allowed = False
                    turn.record.update(feedback_0_1=None, errotype_id=None, judge_reason=str(exc))
                turn.reported = True
                try:
                    raw = json.loads(call.get("arguments", ""))
                except (ValueError, TypeError):
                    raw = None
                raw = raw if isinstance(raw, dict) else {}
                self.event("model_decision", turn=turn, feedback_0_1=turn.record["feedback_0_1"],
                           requested_action=raw.get("judge_result"), reported_errotype_id=raw.get("errotype_id"),
                           judge_reason=turn.record["judge_reason"],
                           validation_status="rejected" if turn.record["feedback_0_1"] is None else "accepted")
                message = "已确认错误，请根据刚才的音视频直接给学生一句中文指导。" if allowed else "本轮判断已记录。"
                await self.provider.answer_call(ws, call["call_id"], message)
                turn.awaiting_tool_done = allowed and self.provider.FOLLOWUP_RESPONSE
        elif kind == "response.canceled":
            self.finish("模型回复被打断")
        elif kind == "response.done":
            if reply.get("usage"):
                self.event("response_usage", turn=turn, usage=reply["usage"])
            if reply.get("status", "completed") != "completed":
                self.finish("模型回复未完成：" + str(reply.get("status")))
            elif turn.awaiting_tool_done:
                turn.awaiting_tool_done = False
                turn.reply_id = None
                await send(ws, "response.create")
            else:
                self.finish()
        elif turn.record["feedback_0_1"] == 1 and not turn.awaiting_tool_done:
            if not kind.startswith(("response.audio", "response.text", "response.output_audio", "response.output_text")):
                return
            source = event.get("response_id")
            if source:
                if turn.feedback_reply_id and source != turn.feedback_reply_id:
                    raise ValueError("同一次指导收到多个 response_id 的文字或音频")
                turn.feedback_reply_id = source
            if kind in ("response.audio.delta", "response.output_audio.delta"):
                if not turn.pcm and event.get("delta"):
                    self.event("first_audio_received", turn=turn, media_time_s=time.monotonic() - self.start)
                turn.pcm.extend(base64.b64decode(event["delta"], validate=True))
            elif kind in ("response.audio_transcript.delta", "response.output_audio_transcript.delta",
                          "response.output_text.delta", "response.text.delta"):
                turn.words.append(event["delta"])
            elif kind in ("response.audio_transcript.done", "response.output_audio_transcript.done",
                          "response.output_text.done", "response.text.done"):
                final = event.get("transcript") or event.get("text")
                if final:
                    turn.words = [final]


async def drive(replay, ws, run, interval):
    media = asyncio.create_task(replay.recv())
    api = asyncio.create_task(receive(ws))
    initial_images = []
    last_audio_s = 0.0
    muted = False
    try:
        while media is not None or run.turn is not None:
            timeout = 60 if run.turn is None else max(0, 60 - (time.monotonic() - run.turn.started))
            if timeout == 0:
                raise TimeoutError("模型判断超时")
            ready, _ = await asyncio.wait([t for t in (media, api) if t is not None],
                                          timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if not ready:
                raise TimeoutError("等待回放或模型回复超时")
            if api in ready:
                await run.model_event(ws, api.result())
                api = asyncio.create_task(receive(ws))
            if media in ready:
                item = json.loads(media.result())
                kind = item["type"]
                if kind == "end":
                    media = None
                    run.event("session_end", cutoff=item["t_s"])
                else:
                    media = asyncio.create_task(replay.recv())
                if kind == "audio":
                    await send(ws, "input_audio_buffer.append", audio=item["data"])
                    run.packets += 1
                    for img in initial_images:
                        await send(ws, "input_image_buffer.append", image=img)
                    run.frames += len(initial_images)
                    initial_images.clear()
                    run.cutoff = item["t_s"]
                    last_audio_s = run.cutoff
                elif kind == "frame":
                    if run.packets:
                        await send(ws, "input_image_buffer.append", image=item["data"])
                        run.frames += 1
                        run.cutoff = item["t_s"]
                    else:
                        initial_images.append(item["data"])
                elif kind != "end":
                    raise ValueError(f"未知回放事件 {kind}")
            due = run.cutoff == last_audio_s and last_audio_s - run.previous >= interval
            if run.turn is None and run.packets and (media is None or due):
                run.begin("replay_end" if media is None else "timer")
                await run.provider.commit(ws)
            if media is None and run.provider.NATIVE_TURNS and not muted:
                await send(ws, "input_audio_mute.commit")
                muted = True
        if initial_images:
            raise ValueError("有视频帧缺少配套的音频包")
    finally:
        tasks = [t for t in (api, media) if t is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def evaluate(args):
    provider = {"qwen": qwen, "seed": seed}[args.model]
    cfg = load_model("realtime_model", provider.MODEL)
    rubric = args.rubric.read_text(encoding="utf-8-sig")
    errors = set(re.findall(r"\berrotype_\d+\b", rubric))
    if not errors:
        raise ValueError("量规缺少 errotype 编号")
    instructions = PROMPT.format(experiment=args.experiment, rubric=rubric)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    paths = [args.output_dir / name for name in ("result.jsonl", "log.jsonl")]
    if any(path.exists() for path in paths):
        raise FileExistsError("输出目录已经有评测结果，请为新运行指定其他 --output-dir")
    async with provider.session(cfg, instructions) as ws, connect(args.replay_url, max_size=None) as replay:
        item = json.loads(await asyncio.wait_for(replay.recv(), timeout=30))
        if item.get("type") != "start" or not item.get("video_id"):
            raise ValueError("回放缺少带 video_id 的 start 事件")
        with paths[0].open("x", encoding="utf-8") as result, paths[1].open("x", encoding="utf-8") as log:
            run = Run(provider, item["video_id"], result, log, errors, args.output_dir, args.run_id)
            run.event("session_start", model=provider.MODEL, version=cfg["model_name"],
                      prompt_sha256=hashlib.sha256((instructions + json.dumps(DECISION_TOOL)).encode()).hexdigest(),
                      experiment=args.experiment, mode="proactive", fps=2, audio="16 kHz mono PCM16", audio_packet_ms=100,
                      replay_speed=1, decision_interval_s=args.decision_interval_s)
            try:
                await drive(replay, ws, run, args.decision_interval_s)
            except Exception as exc:
                if run.turn is not None:
                    run.finish(str(exc) or type(exc).__name__)
                else:
                    run.event("error", reason=str(exc) or type(exc).__name__)
                raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="直接调用 Qwen 或 Seed 实时模型")
    parser.add_argument("--model", required=True, choices=("qwen", "seed"))
    parser.add_argument("--experiment", required=True, help="实验名称")
    parser.add_argument("--rubric", required=True, type=Path, help="实验量规 CSV")
    parser.add_argument("--replay-url", default="ws://127.0.0.1:8765")
    parser.add_argument("--output-dir", type=Path, default=Path("/app/output"))
    parser.add_argument("--run-id", help="同次评测共用的运行编号；测试运行使用 test_ 前缀")
    parser.add_argument("--decision-interval-s", type=float, default=2.0)
    args = parser.parse_args()
    if not math.isfinite(args.decision_interval_s) or args.decision_interval_s <= 0:
        parser.error("--decision-interval-s 必须是正数")
    asyncio.run(evaluate(args))
