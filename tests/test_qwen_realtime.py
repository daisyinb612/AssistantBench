"""Exercise both sides of the streaming client without credentials, network or a model."""

import asyncio
import csv
import json
import tempfile
import unittest
import wave
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from runbench import score_online
from runbench.api_direct import __main__ as client
from runbench.api_direct import qwen
from runbench.api_direct.prompt import DECISION_TOOL, V3_DECISION_TOOL


def judgment(code, result, reason="观察依据", **times):
    return dict(errotype_id=code, judge_result=result, judge_reason=reason, **times)


def report(*items, target=None, text="请先断开开关。"):
    data = dict(judgments=list(items), feedback_0_1=int(target is not None))
    if target is not None:
        data.update(feedback_errotype_id=target, feedback_content=text)
    return data


class Socket:
    def __init__(self):
        self.incoming = asyncio.Queue()
        self.outgoing = asyncio.Queue()

    def emit(self, kind, **fields):
        self.incoming.put_nowait(json.dumps({"type": kind, **fields}))

    async def recv(self):
        return await self.incoming.get()

    async def send(self, raw):
        self.outgoing.put_nowait(json.loads(raw))

    @asynccontextmanager
    async def connect(self, *args, **kwargs):
        yield self


class QwenRealtimeTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name)
        self.rubric = self.output / "rubric.csv"
        self.rubric.write_text("phase,node,action,error type\nP1,N2,A5,[errotype_10] 电流表接反\n"
                                "P1,N3,A6,[errotype_11] 电压表接反\nP4,N10,A26,[errotype_62] 开关仍闭合\n",
                                encoding="utf-8")
        self.api, self.replay = Socket(), Socket()
        config = dict(base_url="ws://mock", model_name="mock", api_key="mock",
                      api_key_header="mock", modalities=["text", "audio"], voice="mock")
        self.enterContext(patch.object(client, "load_model", return_value=config))
        self.enterContext(patch.object(client, "connect", self.replay.connect))
        self.enterContext(patch.object(qwen, "connect", self.api.connect))

    async def expect(self, kind):
        message = await asyncio.wait_for(self.api.outgoing.get(), 2)
        self.assertEqual(message["type"], kind)
        return message

    async def start(self, *, interval=None, mode=None):
        args = SimpleNamespace(model="qwen", experiment="测电阻", rubric=self.rubric, output_dir=self.output,
                               run_id="test_qwen", replay_url="ws://mock", trigger_mode=mode,
                               decision_interval_s=interval)
        self.api.emit("session.created")
        self.api.emit("session.updated")
        self.replay.emit("start", video_id="phy_01_001")
        self.task = asyncio.create_task(client.evaluate(args))
        self.addCleanup(self.task.cancel)
        session = (await self.expect("session.update"))["session"]
        self.assertIn(self.rubric.read_text("utf-8-sig"), session["instructions"])
        return session

    async def audio(self, t):
        self.replay.emit("audio", t_s=t, data="AAA=")
        await self.expect("input_audio_buffer.append")

    async def judge(self, t):
        await self.audio(t)
        await self.expect("input_audio_buffer.commit")
        self.api.emit("input_audio_buffer.committed", item_id=str(t))
        message = (await self.expect("conversation.item.create"))["item"]
        self.assertEqual(message["role"], "user")
        self.assertEqual(message["content"][0]["type"], "input_text")
        self.assertIn(f"第 {t:g} 秒", message["content"][0]["text"])
        self.assertIn("report_decision", message["content"][0]["text"])
        request = await self.expect("response.create")
        self.assertEqual(request["response"]["tool_choice"], {"type": "function", "name": "report_decision"})

    def reply(self, decision, status="completed"):
        self.api.emit("response.function_call_arguments.done", name="report_decision", response_id="judge",
                      call_id="example", arguments=json.dumps(decision))
        self.api.emit("response.done", response={"id": "judge", "status": status})

    async def end(self, t):
        self.replay.emit("end", t_s=t)
        await asyncio.wait_for(self.task, 2)
        self.assertTrue(self.api.outgoing.empty())

    def rows(self, name):
        return [json.loads(line) for line in (self.output / (name + ".jsonl")).read_text().splitlines()]

    def summary(self):
        with (self.output / "online_result.csv").open(encoding="utf-8-sig") as stream:
            return list(csv.DictReader(stream))

    def events(self, name):
        return [row["event_detail"] for row in self.rows("log") if row["event_type"] == name]

    async def test_default_wait_error_and_guide(self):
        session = await self.start()
        self.assertIsNone(session["turn_detection"])
        self.assertEqual(session["tools"], [V3_DECISION_TOOL])
        self.replay.emit("frame", t_s=0, data="frame")
        await self.audio(0.1)
        await self.expect("input_image_buffer.append")
        await self.audio(1.9)
        await self.judge(2)
        self.reply(report())
        await self.judge(4)
        self.reply(report(judgment("errotype_10", 1, "已自行改正")))
        await self.judge(6)
        text = "请先断开开关。"
        self.reply(report(judgment("errotype_11", 1), judgment("errotype_10", 1), target="errotype_10", text=text))
        await self.expect("conversation.item.create")
        await self.expect("response.create")
        self.api.emit("response.audio.delta", response_id="voice", delta="AAA=")
        self.api.emit("response.audio_transcript.done", response_id="voice", transcript=text)
        self.api.emit("response.done", response={"id": "voice", "status": "completed"})
        await self.audio(6.4)
        await self.end(6.4)

        self.assertEqual(self.events("session_start")[0]["decision_interval_s"], 2)
        self.assertEqual([len(e["judgments"]) for e in self.events("model_decision")], [0, 1, 2])
        rows = self.rows("result")
        self.assertEqual([r["observed_until_s"] for r in rows], [2, 4, 6])
        self.assertEqual([r["judge_result"] for r in rows], ["silent", "silent", "guide"])
        self.assertIsNone(rows[0]["errotype_id"])
        self.assertEqual(rows[2]["feedback_content"], text)
        self.assertIsNone(rows[2]["feedback_start_end_time"])
        with wave.open(str(self.output / rows[2]["feedback_rawaudio"])) as audio:
            self.assertEqual(audio.getnframes(), 1)
        annotations = self.rows("annotations")
        self.assertEqual([r["feedback_0_1"] for r in annotations], [0, 0, 1])
        self.assertEqual([r["feedback_delivered"] for r in annotations], [0, 0, 1])
        self.assertEqual([r["feedback_delivered"] for r in rows], [0, 0, 1])
        self.assertEqual(rows[-1]["errotype_id"], "errotype_10")
        self.assertEqual(annotations[1]["decision_id"], rows[-1]["decision_id"])
        self.assertIsNone(annotations[1]["feedback_time"])
        self.assertEqual(annotations[2]["feedback_time"], rows[-1]["feedback_time"])
        self.assertEqual(annotations[2]["action_id"], "A5")
        self.assertEqual(annotations[1]["action_id"], "A6")
        for row in annotations:
            self.assertEqual(row["judge_result"], 1)
            self.assertIsNone(row["feedback_latest"])
            self.assertEqual(row["run_id"], "test_qwen")
        self.assertEqual(len(self.events("first_audio_received")), 1)
        self.assertEqual(len(self.events("feedback_display")), 1)
        summary = self.summary()
        self.assertEqual(list(summary[0])[:14], list(DECISION_TOOL["parameters"]["properties"]))
        self.assertEqual([r["judge_result"] for r in summary], ["1", "1", ""])
        self.assertEqual([r["feedback_0_1"] for r in summary], ["1", "0", ""])
        self.assertEqual(summary[0]["decision_id"], rows[-1]["decision_id"])

    async def test_updates_keep_errors_and_do_not_fill_unknown_items(self):
        await self.start()
        for t, items in [
            (2, [judgment("errotype_10", 2), judgment("errotype_11", 1)]),
            (4, [judgment("errotype_10", 0, node_starttime=1, node_endtime=4), judgment("errotype_11", 0)]),
            (6, [judgment("errotype_10", 2)]),
        ]:
            await self.judge(t)
            self.reply(report(*items))
        await self.end(6)
        self.assertEqual([r["judge_result"] for r in self.rows("annotations")], [2, 1, 0, 0, 2])
        summary = self.summary()
        self.assertEqual([r["judge_result"] for r in summary], ["0", "1", ""])
        self.assertEqual(summary[0]["node_endtime"], "4")
        self.assertEqual(summary[2]["decision_id"], "")
        self.assertEqual(len(self.rows("result")), 3)

    async def test_failed_voice_keeps_judge_and_never_counts_as_delivery(self):
        await self.start()
        await self.judge(2)
        self.reply(report(judgment("errotype_10", 1), judgment("errotype_11", 2), target="errotype_10"))
        await self.expect("conversation.item.create")
        await self.expect("response.create")
        self.api.emit("response.done", response={"id": "voice", "status": "cancelled"})
        await self.end(2)
        self.assertEqual(self.rows("result")[0]["judge_result"], "failed")
        self.assertEqual([r["judge_result"] for r in self.summary()], ["1", "2", ""])
        self.assertEqual(self.summary()[0]["feedback_0_1"], "1")
        self.assertEqual(self.summary()[0]["feedback_delivered"], "0")
        self.assertEqual(self.summary()[0]["feedback_time"], "")

    async def test_busy_merges_ticks_and_keeps_grid(self):
        await self.start(interval=1)
        await self.judge(1)
        await self.audio(2)
        self.replay.emit("frame", t_s=2, data="frame")
        await self.expect("input_image_buffer.append")
        await self.audio(3.2)
        self.reply(report())
        await self.expect("input_audio_buffer.commit")
        self.api.emit("input_audio_buffer.committed")
        reminder = await self.expect("conversation.item.create")
        self.assertIn("第 3.2 秒", reminder["item"]["content"][0]["text"])
        await self.expect("response.create")
        self.reply(report())
        await self.judge(4)
        await self.audio(5)
        self.replay.emit("end", t_s=5)
        # Finish the in-flight request after end, without submitting the overdue tick.
        async with asyncio.timeout(2):
            while not self.events("session_end"):
                await asyncio.sleep(0.001)
        self.reply(report())
        await asyncio.wait_for(self.task, 2)
        self.assertTrue(self.api.outgoing.empty())
        self.assertEqual([r["observed_until_s"] for r in self.rows("result")], [1, 3.2, 4])
        self.assertEqual([e["merged_ticks"] for e in self.events("decision_start")], [0, 1, 0])
        self.assertEqual(self.events("timer_skipped")[0]["ticks"], 1)

    async def test_invalid_or_cancelled_decision_never_speaks(self):
        await self.start(interval=4)
        await self.judge(4)
        self.reply(report(judgment("errotype_10", 0), judgment("errotype_999", 1), target="errotype_999"))
        await self.judge(8)
        self.reply(report(judgment("errotype_10", 1), target="errotype_10"),
                   status="cancelled")
        await self.end(8)
        self.assertEqual([r["judge_result"] for r in self.rows("result")], ["failed", "failed"])
        self.assertEqual(self.rows("annotations"), [])
        self.assertFalse(self.events("feedback_display"))

    async def test_verbal_ack_is_not_a_silent_decision(self):
        await self.start()
        await self.judge(2)
        self.api.emit("response.audio_transcript.done", response_id="ack", transcript="没问题。")
        self.api.emit("response.done", response={"id": "ack", "status": "completed"})
        await self.judge(4)
        self.reply(report())
        await self.end(4)
        self.assertEqual([r["judge_result"] for r in self.rows("result")], ["failed", "silent"])
        self.assertEqual(self.rows("annotations"), [])
        self.assertFalse(self.events("feedback_display"))

    async def test_explicit_native_preserves_original_tool(self):
        session = await self.start(mode="native")
        self.assertEqual(session["turn_detection"], {"type": "semantic_vad"})
        self.assertEqual(session["tools"], [DECISION_TOOL])
        with patch.object(client, "END_GRACE_S", 0):
            await self.audio(2)
            await self.end(2)
        self.assertEqual(self.rows("result"), [])
        self.assertFalse((self.output / "online_result.csv").exists())

    async def test_score_counts_missing_items_and_keeps_empty_denominators(self):
        await self.start()
        await self.judge(2)
        self.reply(report(judgment("errotype_10", 0), judgment("errotype_11", 2)))
        await self.end(2.5)
        reference = self.output / "reference.csv"
        with reference.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(DECISION_TOOL["parameters"]["properties"]),
                                    extrasaction="ignore")
            writer.writeheader()
            for row, label in zip(self.summary(), (0, 2, 1), strict=True):
                writer.writerow(dict(row, judge_result=label, feedback_0_1=0))
        metrics = score_online.evaluate(self.output, reference)
        self.assertEqual(metrics["judge"]["accuracy_on_judged"], 1)
        self.assertEqual(metrics["judge"]["full_item_accuracy"], 2 / 3)
        self.assertEqual(metrics["judge"]["coverage"], 2 / 3)
        self.assertEqual(metrics["judge"]["macro_f1"], 2 / 3)
        self.assertEqual(metrics["judge"]["error_recall"], 0)
        self.assertEqual(metrics["judge"]["confusion_matrix"][1], [0, 0, 0, 1])
        self.assertIsNone(metrics["feedback"]["recall"])
        self.assertIsNone(metrics["feedback"]["f1"])

    def test_feedback_uses_each_delivery_but_only_one_hit_per_target(self):
        gt = {("v", "errotype_10"): dict(judge_result="1", node_id="N2", feedback_0_1="1",
                                       feedback_early="4", feedback_evid="5", feedback_latest="9")}
        def alert(cutoff, shown):
            return dict(video_id="v", errotype_id="errotype_10", node_id="N2", feedback_content="提醒",
                        feedback_delivered=1, observed_until_s=cutoff, feedback_time=shown)
        too_early, too_late = alert(3, 5), alert(8, 9.1)
        self.assertEqual(score_online.feedback_metrics(gt, [too_early, too_late], 60)["matched"], 0)
        turns = [too_early, alert(4, 5), alert(6, 9), too_late, {"feedback_delivered": 0}]
        metrics = score_online.feedback_metrics(gt, turns, 60)
        self.assertEqual(metrics["matched"], 1)
        self.assertEqual(metrics["delivered"], 4)
        self.assertEqual(metrics["extra_alerts_per_min"], 3)
        self.assertEqual(metrics["f1"], 0.4)

    async def test_phy01_empty_updates_keep_all_62_rows_blank(self):
        self.rubric = Path(__file__).resolve().parents[1] / "input/rubrics/physics/phy_01_rubric.csv"
        await self.start()
        await self.judge(2)
        self.reply(report())
        await self.end(2)
        self.assertEqual(self.rows("annotations"), [])
        summary = self.summary()
        self.assertEqual(len(summary), 62)
        self.assertEqual(len({r["errotype_id"] for r in summary}), 62)
        self.assertTrue(all(r["judge_result"] == r["feedback_0_1"] == "" for r in summary))

    def test_v3_rejects_inconsistent_fields(self):
        index = qwen.index_rubric({("errotype_10", "A5", "N2", "P1")})
        code = "errotype_10"
        error = judgment(code, 1)
        for data in ({"decision": "WAIT"}, {"judgments": []}, report(target=code),
                     report(judgment(code, 0), target=code),
                     report(judgment(code, 2), target=code),
                     report(error, target=code, text=" "),
                     report(error, target="errotype_11"),
                     report(error, error), report(judgment(code, True)),
                     report(judgment(code, 3)), report(judgment(code, 0, "")),
                     report(judgment(code, 0, feedback_latest=8)),
                     report(judgment(code, 1, node_endtime=3)),
                     report(judgment(code, 0, node_starttime=2, node_endtime=1)),
                     dict(report(error), feedback_0_1=True), dict(report(), feedback_content="x")):
            with self.subTest(data=data), self.assertRaises(ValueError):
                qwen.parse_v3_decision({"name": "report_decision", "arguments": json.dumps(data)}, index, "video", 2)
