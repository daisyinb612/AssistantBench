"""Run a direct API baseline against a task's realtime replay WebSocket."""

import argparse
import asyncio
import base64
import hashlib
import json
import math
import time
import uuid
import wave
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path

from websockets.asyncio.client import connect

from runbench.methods.output import DecisionRecord, LogRecord
from runbench.model_config import load_model
from . import qwen, seed
from .common import RealtimeError, parse_decision, receive, rubric_items, send
from .prompt import DECISION_TOOL, GUIDE_REPLY, PROMPT, RECORDED_REPLY, V3_DECISION_TOOL, V3_PROMPT, V3_REQUEST


END_GRACE_S = 2.0


def uses_v3(provider, trigger_mode):
    return provider is qwen and trigger_mode == "interval"


@dataclass
class Turn:
    record: DecisionRecord
    annotations: list[dict] = field(default_factory=list)
    started: float = field(default_factory=time.monotonic)
    reply_id: str | None = None
    feedback_reply_id: str | None = None
    question_id: str | None = None
    awaiting_input_commit: bool = False
    awaiting_tool_done: bool = False
    pending_calls: list[dict] = field(default_factory=list)
    reported: bool = False
    pcm: bytearray = field(default_factory=bytearray)
    words: list[str] = field(default_factory=list)


class Run:
    def __init__(self, provider, video, result, log, annotations, errors, output, run_id=None, *, trigger_mode="native"):
        self.provider = provider
        self.trigger_mode = trigger_mode
        self.server_turns = trigger_mode == "native" or provider.NATIVE_TURNS
        self.video = video
        self.result = result
        self.log = log
        self.annotations = annotations
        self.errors = errors
        self.v3_rubric = qwen.index_rubric(errors) if uses_v3(provider, trigger_mode) else None
        self.output = output
        self.start = time.monotonic()
        self.run_id = run_id or (output.name if output.name.startswith("test_") else uuid.uuid4().hex)
        self.turn: Turn | None = None
        self.last_silent_call_id = None
        self.cutoff = self.previous = 0.0
        self.frames = self.packets = 0
        self.decisions = 0

    def event(self, kind, *, cutoff=None, turn=None, **detail):
        row = LogRecord(run_id=self.run_id, video_id=self.video,
                        decision_id=turn.record["decision_id"] if turn else None, event_type=kind,
                        elapsed_ms=round((time.monotonic() - self.start) * 1000),
                        observed_until_s=turn.record["observed_until_s"] if turn else cutoff,
                        response_id=turn.reply_id if turn else None, event_detail=detail or None,
                        errotype_id=turn.record["errotype_id"] if turn else None)
        print(json.dumps(row, ensure_ascii=False), file=self.log, flush=True)

    def summarize_input(self):
        self.event("input_summary", cutoff=self.cutoff, from_s=self.previous, frames=self.frames,
                   audio_packets=self.packets)
        self.previous = self.cutoff
        self.frames = self.packets = 0

    def begin(self, trigger, **timing):
        self.summarize_input()
        self.decisions += 1
        self.turn = Turn(DecisionRecord(video_id=self.video, run_id=self.run_id, errotype_id=None, node_id=None,
            node_start_end_time=None, action_id=None, judge_result="failed", judge_reason=None,
            feedback_0_1=None, feedback_time=None, feedback_content=None, feedback_start_end_time=None,
            feedback_rawaudio=None, observed_until_s=self.cutoff, decision_id=uuid.uuid4().hex))
        self.turn.awaiting_input_commit = not self.server_turns
        self.event("decision_start", turn=self.turn, trigger=trigger, **timing)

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
        if self.v3_rubric is not None:
            row["feedback_delivered"] = int(row["judge_result"] == "guide")
        for annotation in turn.annotations:
            if not annotation["errotype_id"]:
                continue
            if self.v3_rubric is not None:
                # A single voice response belongs only to the designated error.
                target = annotation["feedback_0_1"] == 1
                annotation.update(run_id=self.run_id, decision_id=row["decision_id"],
                                  observed_until_s=row["observed_until_s"],
                                  feedback_time=row["feedback_time"] if target else None,
                                  feedback_delivered=row["feedback_delivered"] if target else 0)
            print(json.dumps(annotation, ensure_ascii=False), file=self.annotations, flush=True)
        print(json.dumps(row, ensure_ascii=False), file=self.result, flush=True)
        self.event("decision_end", turn=turn, judge_result=row["judge_result"],
                   duration_ms=round((time.monotonic() - turn.started) * 1000))
        self.turn = None

    def record_call(self, turn, call):
        if self.v3_rubric is not None:
            turn.annotations = qwen.parse_v3_decision(call, self.v3_rubric, self.video,
                                                       turn.record["observed_until_s"])
            annotation = next((item for item in turn.annotations if item["feedback_0_1"]), None)
            if annotation is None and len(turn.annotations) == 1:
                annotation = turn.annotations[0]
            if annotation is None:
                turn.record["feedback_0_1"] = 0
                return
        else:
            annotation = parse_decision(call, self.errors, turn.record["observed_until_s"], self.video)
            turn.annotations = [annotation]
        start = annotation["node_starttime"]
        turn.record.update(
            errotype_id=annotation["errotype_id"] or None, action_id=annotation["action_id"] or None,
            node_id=annotation["node_id"] or None, judge_reason=annotation["judge_reason"],
            node_start_end_time=(start, annotation["node_endtime"]) if start is not None else None,
            feedback_0_1=annotation["feedback_0_1"],
        )

    async def model_event(self, ws, event):
        kind = event["type"]
        reply = event.get("response") or {}
        response_id = event.get("response_id") or reply.get("id")
        if kind == "response.created" and self.server_turns:
            question = event.get("question_id")
            if self.turn:
                new_question = question and self.turn.question_id and self.turn.question_id != question
                new_reply = response_id and self.turn.reply_id and self.turn.reply_id != response_id
                if new_question or (self.provider is qwen and new_reply):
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
            if self.v3_rubric is not None:
                await self.provider.request_decision(ws, cutoff=turn.record["observed_until_s"])
            else:
                await self.provider.request_decision(ws)
            return
        if turn.question_id and event.get("question_id", turn.question_id) != turn.question_id:
            return
        if self.provider is qwen and response_id and turn.reply_id and response_id != turn.reply_id:
            return
        turn.reply_id = response_id or turn.reply_id
        calls = []
        if kind == "response.function_call_arguments.done":
            calls = event.get("items", [event])
            # Wait for a completed Qwen turn before acknowledging calls that may be cancelled.
            if self.provider is qwen and (self.server_turns or self.v3_rubric is not None):
                turn.pending_calls.extend(calls)
                return
        elif kind == "response.done" and reply.get("status", "completed") == "completed":
            calls, turn.pending_calls = turn.pending_calls, []
        if calls:
            for call in calls:
                try:
                    if turn.reported or len(calls) != 1:
                        raise ValueError("一次判断应上报一个决定")
                    if not call.get("call_id"):
                        raise ValueError("工具调用缺少 call_id")
                    self.record_call(turn, call)
                    allowed = turn.record["feedback_0_1"] == 1
                except (ValueError, KeyError, TypeError) as exc:
                    allowed = False
                    turn.annotations = []
                    turn.record.update(feedback_0_1=None, errotype_id=None, judge_reason=str(exc))
                turn.reported = True
                try:
                    raw = json.loads(call.get("arguments", ""))
                except (ValueError, TypeError):
                    raw = None
                raw = raw if isinstance(raw, dict) else {}
                if self.v3_rubric is not None:
                    details = dict(judgments=raw.get("judgments"), feedback_errotype_id=raw.get("feedback_errotype_id"))
                else:
                    details = dict(judge_result=raw.get("judge_result"), reported_errotype_id=raw.get("errotype_id"))
                self.event("model_decision", turn=turn, feedback_0_1=turn.record["feedback_0_1"],
                           judge_latency_ms=round((time.monotonic() - turn.started) * 1000), **details,
                           judge_reason=turn.record["judge_reason"],
                           validation_status="rejected" if turn.record["feedback_0_1"] is None else "accepted")
                # An acknowledgement queues a follow-up in Qwen. Only queue it
                # when we are also going to request the actual spoken reminder.
                if self.v3_rubric is not None and not allowed:
                    continue
                message = GUIDE_REPLY if allowed else RECORDED_REPLY
                if not call.get("call_id"):
                    continue
                await self.provider.answer_call(ws, call["call_id"], message)
                self.last_silent_call_id = None if allowed else call["call_id"]
                turn.awaiting_tool_done = allowed and self.provider.FOLLOWUP_RESPONSE
        if kind == "response.canceled":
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


async def drive(replay, ws, run, interval=None, *, reconnect=None):
    detector = None
    if run.trigger_mode == "activity":
        from .activity import ActivityDetector
        detector = ActivityDetector()
    pending_trigger = None
    media = asyncio.create_task(replay.recv())
    api = asyncio.create_task(receive(ws))
    initial_images = []
    last_image = None
    retry_image = None
    last_audio_s = run.cutoff
    v3 = run.v3_rubric is not None
    if v3:
        # Keep the grid on the video clock, including when replay starts at an offset.
        last_tick = math.floor(last_audio_s / interval + 1e-9)
    drain_until = 0.0
    muted = False
    try:
        while True:
            timeout = 60 if run.turn is None else max(0, 60 - (time.monotonic() - run.turn.started))
            if media is None and run.turn is None:
                timeout = drain_until - time.monotonic()
                if timeout <= 0:
                    break
            if timeout == 0:
                raise TimeoutError("模型判断超时")
            ready, _ = await asyncio.wait([t for t in (media, api) if t is not None],
                                          timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if not ready:
                if media is None and run.turn is None:
                    break
                raise TimeoutError("等待回放或模型回复超时")
            if api in ready:
                previous_decisions = run.decisions
                try:
                    event = api.result()
                except RealtimeError as exc:
                    if run.provider is not qwen or not run.server_turns:
                        raise
                    if exc.code == "response_idle_timeout" and reconnect and run.turn is None:
                        run.event("session_idle_timeout", cutoff=run.cutoff, reason=str(exc))
                        if media is None:
                            break
                        run.summarize_input()
                        last_image = None
                        run.last_silent_call_id = None
                        ws = await reconnect()
                        run.event("session_reconnected", cutoff=run.cutoff, context_reset=True)
                    elif run.last_silent_call_id and exc.message == f"Unknown function call id: {run.last_silent_call_id}":
                        run.event("silent_ack_rejected", cutoff=run.cutoff, reason=str(exc))
                        run.last_silent_call_id = None
                    elif exc.message == "Error append image before append audio." and last_image and media is not None:
                        retry_image, last_image = last_image, None
                        run.event("image_retry_pending", cutoff=run.cutoff, reason=str(exc))
                    else:
                        raise
                else:
                    await run.model_event(ws, event)
                if run.decisions != previous_decisions:
                    pending_trigger = None
                api = asyncio.create_task(receive(ws))
            if media in ready:
                item = json.loads(media.result())
                kind = item["type"]
                if kind == "end":
                    media = None
                    run.event("session_end", cutoff=item["t_s"])
                    if run.server_turns:
                        drain_until = time.monotonic() + END_GRACE_S
                else:
                    media = asyncio.create_task(replay.recv())
                if kind == "audio":
                    await send(ws, "input_audio_buffer.append", audio=item["data"])
                    run.packets += 1
                    if retry_image is not None:
                        await send(ws, "input_image_buffer.append", image=retry_image)
                        retry_image = None
                        run.event("image_resent", cutoff=item["t_s"])
                    for img in initial_images:
                        await send(ws, "input_image_buffer.append", image=img)
                        last_image = img
                    run.frames += len(initial_images)
                    initial_images.clear()
                    run.cutoff = item["t_s"]
                    last_audio_s = run.cutoff
                    if detector:
                        pending_trigger = detector.audio(item["data"], run.cutoff) or pending_trigger
                elif kind == "frame":
                    if detector:
                        pending_trigger = detector.frame(item["data"]) or pending_trigger
                    if run.packets:
                        await send(ws, "input_image_buffer.append", image=item["data"])
                        last_image = item["data"]
                        run.frames += 1
                        run.cutoff = item["t_s"]
                    else:
                        initial_images.append(item["data"])
                elif kind != "end":
                    raise ValueError(f"未知回放事件 {kind}")
            timing = {}
            if v3:
                # At most one outstanding decision. Use the newest input when free,
                # never replay old requests or launch a new one after the video ends.
                tick = math.floor(last_audio_s / interval + 1e-9)
                if media is None:
                    pending_trigger = None
                    if tick > last_tick:
                        run.event("timer_skipped", cutoff=last_audio_s, ticks=tick - last_tick, reason="replay_end")
                        last_tick = tick
                elif tick > last_tick and run.turn is None and run.packets and run.cutoff == last_audio_s:
                    pending_trigger = "timer"
                    timing = dict(scheduled_s=tick * interval, merged_ticks=tick - last_tick - 1)
                    last_tick = tick
            elif run.trigger_mode == "interval":
                if media is None:
                    pending_trigger = "replay_end"
                elif run.cutoff == last_audio_s and last_audio_s - run.previous >= interval:
                    pending_trigger = "timer"
            elif media is None:
                pending_trigger = None
            if pending_trigger and run.turn is None and run.packets and (media is None or run.cutoff == last_audio_s):
                run.begin(pending_trigger, **timing)
                pending_trigger = None
                await run.provider.commit(ws)
            if media is None and run.provider.NATIVE_TURNS and not muted:
                await send(ws, "input_audio_mute.commit")
                muted = True
        if initial_images or retry_image is not None:
            raise ValueError("有视频帧缺少配套的音频包")
        if run.packets or run.frames:
            run.summarize_input()
        run.event("stream_complete", cutoff=run.cutoff, decisions=run.decisions)
    finally:
        tasks = [t for t in (api, media) if t is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def evaluate(args):
    if getattr(args, "input_time", None) is not None:
        from .scheduled import evaluate_checklist
        if args.model != "qwen" or args.trigger_mode is not None or args.decision_interval_s is not None:
            raise ValueError("--input-time 仅适用于 Qwen，不能同时指定其他触发方式")
        return await evaluate_checklist(args)
    provider = {"qwen": qwen, "seed": seed}[args.model]
    interval = args.decision_interval_s
    if provider is qwen and args.trigger_mode is None and interval is None:
        interval = qwen.DEFAULT_INTERVAL_S
    trigger_mode = "interval" if interval is not None else (args.trigger_mode or "native")
    v3 = uses_v3(provider, trigger_mode)
    prompt, tool = (V3_PROMPT, V3_DECISION_TOOL) if v3 else (PROMPT, DECISION_TOOL)
    cfg = load_model("realtime_model", provider.MODEL)
    rubric = args.rubric.read_text(encoding="utf-8-sig")
    errors = rubric_items(rubric, ordered=v3)
    instructions = prompt.format(experiment=args.experiment, rubric=rubric)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    paths = [args.output_dir / name for name in ("result.jsonl", "log.jsonl", "annotations.jsonl")]
    if any(path.exists() for path in paths) or (args.output_dir / "scheduled_result.csv").exists() or (
            v3 and (args.output_dir / "online_result.csv").exists()):
        raise FileExistsError("输出目录已经有评测结果，请为新运行指定其他 --output-dir")
    options = {"auto_turns": trigger_mode == "native", "tools": [tool]} if provider is qwen else {}
    async with AsyncExitStack() as sessions:
        async def open_session():
            return await sessions.enter_async_context(provider.session(cfg, instructions, **options))

        ws = await open_session()
        replay = await sessions.enter_async_context(connect(args.replay_url, max_size=None))
        item = json.loads(await asyncio.wait_for(replay.recv(), timeout=30))
        if item.get("type") != "start" or not item.get("video_id"):
            raise ValueError("回放缺少带 video_id 的 start 事件")
        with (paths[0].open("x", encoding="utf-8") as result,
              paths[1].open("x", encoding="utf-8") as log,
              paths[2].open("x", encoding="utf-8") as annotations):
            run = Run(provider, item["video_id"], result, log, annotations, errors, args.output_dir, args.run_id,
                      trigger_mode=trigger_mode)
            offset = float(item.get("start_s", 0))
            if not math.isfinite(offset) or offset < 0:
                raise ValueError("回放起点必须是非负秒数")
            run.start -= offset
            run.previous = run.cutoff = offset
            run.event("session_start", model=provider.MODEL, version=cfg["model_name"],
                      prompt_sha256=hashlib.sha256((instructions + json.dumps(tool) + (V3_REQUEST if v3 else "")).encode()).hexdigest(),
                      experiment=args.experiment, mode="proactive", fps=2, audio="16 kHz mono PCM16", audio_packet_ms=100,
                      replay_speed=1, trigger_mode=trigger_mode, decision_interval_s=interval,
                      decision_protocol="qwen_v3" if v3 else "rubric")
            try:
                await drive(replay, ws, run, interval, reconnect=open_session)
            except Exception as exc:
                if run.turn is not None:
                    run.finish(str(exc) or type(exc).__name__)
                else:
                    run.event("error", reason=str(exc) or type(exc).__name__)
                raise
        if v3:
            qwen.write_online_result(run.output, run.v3_rubric, run.video, run.run_id)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="直接调用 Qwen 或 Seed 实时模型")
    parser.add_argument("--model", required=True, choices=("qwen", "seed"))
    parser.add_argument("--experiment", required=True, help="实验名称")
    parser.add_argument("--rubric", required=True, type=Path, help="实验量规 CSV")
    parser.add_argument("--replay-url", default="ws://127.0.0.1:8765")
    parser.add_argument("--output-dir", type=Path, default=Path("/app/output"))
    parser.add_argument("--run-id", help="同次评测共用的运行编号；测试运行使用 test_ 前缀")
    trigger = parser.add_mutually_exclusive_group()
    trigger.add_argument("--input-time", type=Path, help="Qwen 按四列时间表逐项强制作答，传入视频 CSV 或其目录")
    trigger.add_argument("--trigger-mode", choices=("native", "activity"),
                         help="native 仅由服务端开轮（Seed 默认），activity 根据音画变化触发判断")
    trigger.add_argument("--decision-interval-s", type=float,
                         help="定时判断间隔（秒），Qwen 默认使用 V3 每 2 秒判断一次")
    args = parser.parse_args()
    if args.decision_interval_s is not None and (not math.isfinite(args.decision_interval_s) or args.decision_interval_s <= 0):
        parser.error("--decision-interval-s 必须是正数")
    asyncio.run(evaluate(args))
