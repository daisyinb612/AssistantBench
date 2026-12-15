"""Schedule, wire-level isolation and independent scoring without a Qwen account."""

import asyncio
import csv
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from runbench import input_time, score_online
from runbench.api_direct import __main__ as api
from runbench.api_direct import qwen, scheduled
from runbench.api_direct.common import rubric_items
from runbench.api_direct.prompt import CHECKLIST_TOOL
from test_qwen_realtime import Socket


ROOT = Path(__file__).resolve().parents[1]
TIMES = ROOT / "input/input_time/physics/phy_01"
RUBRIC = ROOT / "input/rubrics/physics/phy_01_rubric.csv"


def item(code, result=0, feedback=0):
    return dict(errotype_id=code, judge_result=result, judge_reason="观察到接线" if result != 2 else "接线被遮挡",
                feedback_0_1=feedback, feedback_reason="仍可纠正" if feedback else "无需提醒",
                feedback_content="请检查接线" if feedback else "")


def call(*items):
    return dict(name="report_decision", call_id="mock", arguments=json.dumps({"judgments": items}))


class ScheduleTest(unittest.TestCase):
    def test_build_without_teacher_answers(self):
        data = [dict(video_id="v", node_id=node, node_endtime=stamp, errotype_id=code,
                     judge_result="private", judge_reason="private", feedback_early="private")
                for node, stamp, code in [("N1", "[1, 5]", "x"), ("N2", "3", "y"),
                                          ("N3", "3.0", "z"), ("N4", "", "w"), ("N1", "[1, 5]", "b")]]
        self.assertEqual(input_time.build_rows(data, "v"),
                         [(1, "N2", "3", "y"), (1, "N3", "3", "z"), (2, "N1", "5", "x, b"), (3, "N4", "END", "w")])
        with self.assertRaises(ValueError):
            input_time.build_rows(data + [data[0]], "v")
        for stamp in ["-1", "nan", "Infinity", "[]", "[true]", "[2, null]"]:
            with self.assertRaises(ValueError):
                input_time.end_times(stamp)

    def test_schedule_fails_closed(self):
        index = {"x": ("A1", "N1", "P1"), "y": ("A2", "N2", "P2")}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "v.csv"
            for bad in [[], [(1, "N1", 3, "x")], [(1, "N1", 1, "x, x"), (2, "N2", 2, "y")],
                        [(1, "N1", 1, "y"), (2, "N2", 2, "x")], [(1, "N1", 1, "x"), (2, "N2", 1, "y")],
                        [(1, "N1", "END", "x"), (2, "N2", 4, "y")], [(1, "N1", 5, "x"), (2, "N2", 4, "y")]]:
                input_time.write_schedule(p, bad)
                with self.assertRaises(ValueError):
                    input_time.load_schedule(p, index)

    def test_all_schedules_match_published_rubric(self):
        index = qwen.index_rubric(rubric_items(RUBRIC.read_text(encoding="utf-8-sig"), ordered=True))
        plans = {path.stem: input_time.load_schedule(path, index) for path in TIMES.glob("*.csv")}
        self.assertEqual(len(plans), 34)
        self.assertNotIn("phy_01_009", plans)
        self.assertEqual(sum(map(len, plans.values())), 309)
        self.assertEqual(sum(len(p.codes) for pts in plans.values() for p in pts), 2108)
        self.assertEqual(plans["phy_01_001"][-1].cutoff, 189)
        self.assertEqual(len(plans["phy_01_002"][4].codes), 10)
        self.assertEqual(sum(p.cutoff is None for pts in plans.values() for p in pts), 4)

    def test_filter_by_id_and_keep_valid_siblings(self):
        good = dict(item("a", 1, 1), node_endtime=999, feedback_latest=991)
        bad = [item("b", 0, 1), item("c", True), item("d"), item("d"), item("unused")]
        valid, errors = scheduled.validate_reply(call(good, *bad), ["a", "b", "c", "d", "e"])
        self.assertEqual(valid, {"a": {k:v for k,v in item("a", 1, 1).items() if k != "errotype_id"}})
        self.assertEqual(set(errors), {"b", "c", "d", "e"})


class ScheduledQwenTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        folder = Path(d.name)
        self.api, self.replay = Socket(), Socket()
        self.cfg = dict(base_url="ws://mock", model_name="mock", api_key="mock",
                        modalities=["text", "audio"], voice="mock")
        self.enterContext(patch.object(scheduled, "load_model", return_value=self.cfg))
        self.enterContext(patch.object(scheduled, "connect", self.replay.connect))
        self.enterContext(patch.object(qwen, "connect", self.api.connect))
        self.args = SimpleNamespace(model="qwen", experiment="测电阻", rubric=folder/"rubric.csv", output_dir=folder,
                                    input_time=folder, run_id="test", replay_url="ws://local", trigger_mode=None,
                                    decision_interval_s=None)
        self.args.rubric.write_text("phase,node,action,error type\nP1,N1,A1,[errotype_1] 断路\n"
                                    "P1,N1,A1,[errotype_2] 松动\nP1,N2,A2,[errotype_3] 短路\n", encoding="utf-8")
        input_time.write_schedule(folder/"v.csv", [(1, "N1", "0.015", "errotype_1, errotype_2"),
                                                   (2, "N2", "END", "errotype_3")])

    async def expect(self, kind):
        e = await asyncio.wait_for(self.api.outgoing.get(), 2)
        self.assertEqual(e["type"], kind)
        return e

    def reply(self, *items):
        self.api.emit("response.function_call_arguments.done", **call(*items))
        self.api.emit("response.done", response={"status": "completed"})

    async def prompt(self):
        msg = await self.expect("conversation.item.create")
        self.assertEqual(msg["item"]["role"], "user")
        await self.expect("response.create")
        return msg["item"]["content"][0]["text"]

    async def test_time_barrier_partial_retry_and_scoring(self):
        self.replay.emit("start", video_id="v")
        self.replay.emit("frame", t_s=0, data="initial")
        self.replay.emit("audio", t_s=0.01, data="first")
        self.replay.emit("frame", t_s=0.01, data="now")
        self.replay.emit("audio", t_s=0.02, data="future")
        self.replay.emit("end", t_s=0.02)
        self.api.emit("session.created")
        self.api.emit("session.updated")
        task = asyncio.create_task(api.evaluate(self.args))
        self.addCleanup(task.cancel)
        conf = (await self.expect("session.update"))["session"]
        self.assertIsNone(conf["turn_detection"])
        self.assertEqual(conf["tools"], [CHECKLIST_TOOL])
        self.assertEqual((await self.expect("input_audio_buffer.append"))["audio"], "first")
        for name in ("initial", "now"):
            self.assertEqual((await self.expect("input_image_buffer.append"))["image"], name)
        await self.expect("input_audio_buffer.commit")
        self.api.emit("input_audio_buffer.committed")
        prompt = await self.prompt()
        self.assertIn("0.01 秒", prompt)
        self.assertIn("errotype_1, errotype_2", prompt)
        self.assertNotIn("errotype_3", prompt)
        self.reply(item("errotype_1", 1, 1))
        second = await self.prompt()
        self.assertNotIn("errotype_1", second)
        self.assertIn("errotype_2", second)
        self.assertIn("0.01 秒", second)
        self.reply(item("errotype_2", 2))
        self.assertEqual((await self.expect("input_audio_buffer.append"))["audio"], "future")
        await self.expect("input_audio_buffer.commit")
        self.api.emit("input_audio_buffer.committed")
        for _ in range(2):
            self.assertIn("errotype_3", await self.prompt())
            self.reply()
        await asyncio.wait_for(task, 2)
        self.assertTrue(self.api.outgoing.empty())
        folder = self.args.output_dir
        with (folder/"scheduled_result.csv").open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["judge_result"] for r in rows], ["1", "2", ""])
        self.assertEqual([r["feedback_0_1"] for r in rows], ["1", "0", ""])
        self.assertEqual([r["attempts"] for r in rows], ["1", "2", "2"])
        self.assertEqual([r["status"] for r in rows], ["ok", "ok", "failed"])
        self.assertEqual(rows[2]["node_end_time"], "END")
        self.assertTrue(all(r["feedback_delivered"] == "0" and not r["feedback_time"] for r in rows))
        self.assertEqual(list(rows[0])[:14], list(qwen.V3_COLUMNS[:14]))
        with (folder/"gt.csv").open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=qwen.V3_COLUMNS[:14], extrasaction="ignore")
            w.writeheader()
            w.writerows([rows[0], rows[1], dict(rows[2], judge_result=1, feedback_0_1=1)])
        metrics = score_online.evaluate(folder, folder/"gt.csv")
        self.assertEqual(metrics["judge"]["full_item_accuracy"], 2/3)
        self.assertEqual(metrics["feedback_intent"]["recall"], 0.5)
        self.assertEqual(metrics["failed_items"], 1)
        self.assertNotIn("feedback", metrics)
        self.assertEqual(metrics["by_cutoff"]["node_end"]["judge"]["total"], 2)
        self.assertEqual(metrics["by_cutoff"]["node_end"]["judge"]["full_item_accuracy"], 1)
        self.assertEqual(metrics["by_cutoff"]["video_end"]["judge"]["total"], 1)
        self.assertEqual(metrics["by_cutoff"]["video_end"]["failed_items"], 1)
        events = [json.loads(line) for line in (folder/"log.jsonl").read_text().splitlines()]
        first = next(e for e in events if e["event_type"] == "attempt")
        first["usage"] = {"input_tokens_details": {"text_tokens": 300}}
        (folder/"log.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
        with self.assertRaisesRegex(ValueError, "缺少视频或音频输入"):
            score_online.evaluate(folder, folder/"gt.csv")
        with self.assertRaises(FileExistsError):
            await api.evaluate(self.args)

    async def test_wrong_video_before_model_connection(self):
        self.replay.emit("start", video_id="other")
        self.args.input_time /= "v.csv"
        with self.assertRaisesRegex(ValueError, "video_id"):
            await api.evaluate(self.args)
        self.assertTrue(self.api.outgoing.empty())

    async def test_long_gap_receipt_is_not_a_judgment(self):
        self.enterContext(patch.object(scheduled, "MEDIA_CHUNK_S", 0.01))
        self.enterContext(patch.object(scheduled, "MAX_TURN_S", 0.014))
        self.replay.emit("start", video_id="v")
        self.replay.emit("audio", t_s=0.01, data="segment")
        self.replay.emit("frame", t_s=0.01, data="last")
        self.replay.emit("audio", t_s=0.014, data="before_cutoff")
        self.replay.emit("audio", t_s=0.02, data="after_cutoff")
        self.replay.emit("end", t_s=0.02)
        self.api.emit("session.created")
        self.api.emit("session.updated")
        task = asyncio.create_task(api.evaluate(self.args))
        self.addCleanup(task.cancel)
        await self.expect("session.update")
        await self.expect("input_audio_buffer.append")
        await self.expect("input_audio_buffer.commit")
        self.api.emit("input_audio_buffer.committed")
        self.assertIn("连接检查", await self.prompt())
        self.api.emit("response.done", response={"status": "completed"})
        self.assertEqual((await self.expect("input_audio_buffer.append"))["audio"], "before_cutoff")
        self.assertEqual((await self.expect("input_image_buffer.append"))["image"], "last")
        await self.expect("input_audio_buffer.commit")
        self.api.emit("input_audio_buffer.committed")
        self.assertIn("0.014 秒", await self.prompt())
        self.reply(item("errotype_1"), item("errotype_2"))
        self.assertEqual((await self.expect("input_audio_buffer.append"))["audio"], "after_cutoff")
        await self.expect("input_audio_buffer.commit")
        self.api.emit("input_audio_buffer.committed")
        self.assertIn("0.02 秒", await self.prompt())
        self.reply(item("errotype_3"))
        await asyncio.wait_for(task, 2)
        events = [json.loads(x) for x in (self.args.output_dir / "log.jsonl").read_text().splitlines()]
        self.assertEqual([e["event_type"] for e in events],
                         ["session_start", "keepalive", "round", "attempt", "round", "attempt", "checklist_complete"])

    async def test_provider_error_during_input_aborts_before_first_question(self):
        self.replay.emit("start", video_id="v")
        self.api.emit("session.created")
        self.api.emit("session.updated")
        self.api.emit("error", error={"code": "input_error", "message": "invalid media"})
        with self.assertRaisesRegex(scheduled.RealtimeError, "invalid media"):
            await asyncio.wait_for(api.evaluate(self.args), 2)
        log = (self.args.output_dir / "log.jsonl").read_text()
        self.assertIn("aborted", log)
        self.assertNotIn("checklist_complete", log)

    async def test_out_of_range_is_not_a_completed_session(self):
        self.replay.emit("start", video_id="v")
        self.replay.emit("end", t_s=0.001)
        self.api.emit("session.created")
        self.api.emit("session.updated")
        with self.assertRaisesRegex(ValueError, "超出视频长度"):
            await api.evaluate(self.args)
        with (self.args.output_dir/"scheduled_result.csv").open(encoding="utf-8-sig") as f:
            self.assertEqual([r["status"] for r in csv.DictReader(f)], ["not_run"]*3)
        log = (self.args.output_dir/"log.jsonl").read_text()
        self.assertIn("aborted", log)
        self.assertNotIn("checklist_complete", log)
