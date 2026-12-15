"""No provider credentials, videos, private labels or Docker daemon required."""

import asyncio
import importlib.util
import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from runbench import input_time, score_online
from runbench.api_direct import qwen, scheduled
from runbench.api_direct.common import rubric_items
from runbench.harbor_baseline import dataset, metric, report, verify
from test_qwen_realtime import Socket

ROOT = dataset.ROOT
HAS_HARBOR = importlib.util.find_spec("harbor") is not None


class DatasetTest(unittest.TestCase):
    def test_public_plan_and_generated_tasks(self):
        rubric, plans = dataset.public_inputs("phy_01")
        index = qwen.index_rubric(rubric_items(rubric.read_text(encoding="utf-8-sig"), ordered=True))
        path = ROOT / "tasks/phy_01"
        self.assertEqual(set(plans), {p.parent.name for p in path.glob("*/task.toml")})
        self.assertEqual(len(plans), 34)
        self.assertNotIn("phy_01_009", plans)
        totals = [0, 0, 0]
        for video, plan in plans.items():
            data = tomllib.loads((path / video / "task.toml").read_text())
            meta = data["metadata"]
            self.assertEqual(data["verifier"]["environment_mode"], "separate")
            self.assertEqual(meta["video_id"], video)
            points = input_time.load_schedule(plan, index)
            files = dataset.task_files("phy_01", video, meta["duration_s"], points, len(index))
            for name, content in files.items():
                self.assertEqual((path / video / name).read_text(), content)
            self.assertNotIn("gt.csv", files["environment/docker-compose.yaml"])
            self.assertNotIn("video.mp4", files["tests/docker-compose.yaml"])
            self.assertIn("gt.csv", files["tests/docker-compose.yaml"])
            for i, field in enumerate(("rounds", "items", "end_items")):
                totals[i] += meta[field]
        self.assertEqual(totals, [309, 2108, 80])

    def test_shared_replay_build_context(self):
        shared = ROOT / "runbench" / "harbor_baseline" / "replay"
        for name in ("Dockerfile", "replay.py"):
            self.assertTrue((shared / name).is_file())
        for experiment in dataset.EXPERIMENTS:
            video = f"{experiment}_001"
            env = ROOT / "tasks" / experiment / video / "environment"
            files = dataset.task_files(experiment, video, 1.0, [], 0)
            compose = files["environment/docker-compose.yaml"]
            build, = [s.strip().split(": ", 1)[1] for s in compose.splitlines()
                      if s.strip().startswith("build: ")]
            self.assertEqual((env / build).resolve(), shared)

    def test_pool_counts_and_reject_invalid_batches(self):
        def make(video, matrix, counts):
            score = dict(judge=score_online.judge_from_matrix(matrix),
                         feedback_intent=score_online.intent_from_counts(*counts))
            return dict(video_id=video, protocol="qwen_scheduled", model="m", prompt_sha256="p",
                        by_cutoff={"node_end": score}, run={"rounds": 1}, **score)

        first = make("a", [[9, 0, 0, 0], [0]*4, [0]*4], (0, 0, 0))
        second = make("b", [[0]*4, [0, 1, 0, 1], [0]*4], (2, 1, 1))
        pooled = report.aggregate([first, second], {"a", "b"})
        self.assertEqual(pooled["judge"]["full_item_accuracy"], 10/11)
        self.assertEqual(pooled["judge"]["error_f1"], 2/3)
        self.assertEqual(pooled["feedback_intent"]["f1"], 2/3)
        self.assertEqual(pooled["failed_items"], 1)
        job = metric.compute([metric.reward_for(first), None, metric.reward_for(second)])
        self.assertEqual(job["scored_videos"], 2)
        self.assertEqual(job["macro_f1"], pooled["judge"]["macro_f1"])
        for scores in ([first], [first, first, second], [first, dict(second, prompt_sha256="x")]):
            with self.assertRaises(ValueError):
                report.aggregate(scores, {"a", "b"})

    @unittest.skipUnless(HAS_HARBOR, "install runbench/harbor_baseline/requirements.txt")
    def test_harbor_job_plan(self):
        from harbor.agents.factory import AgentFactory
        from harbor.job_plan import JobPlan
        from harbor.models.job.config import JobConfig
        from harbor.models.task.task import Task
        from harbor.models.task.verifier_mode import resolve_verifier_environment_definition

        config = JobConfig.model_validate_json((ROOT / "runbench/harbor_baseline/phy_01.json").read_text())
        plan = asyncio.run(JobPlan.from_config(config))
        self.assertEqual(len(plan.trial_configs), 34)
        self.assertEqual(AgentFactory.get_agent_class_from_config(config.agents[0]).name(), "ebench-qwen-scheduled")
        for trial in plan.trial_configs:
            task = Task(trial.task.path)
            self.assertEqual(task.config.metadata["video_id"], trial.task.path.name)
            self.assertTrue(resolve_verifier_environment_definition(task.config, task.paths).bundled_tests)


class VerifierTest(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(HAS_HARBOR, "install runbench/harbor_baseline/requirements.txt")
    async def test_adapter_uses_only_runtime_key_and_propagates_failure(self):
        from runbench.harbor_baseline.agent import QwenScheduled
        from harbor.models.agent.context import AgentContext

        agent = QwenScheduled(logs_dir=Path("."))
        env = SimpleNamespace(exec=AsyncMock(return_value=SimpleNamespace(return_code=0)))
        await agent.setup(env)
        ctx = AgentContext()
        cfg = dict(api_key_env="DASHSCOPE_API_KEY", api_key="synthetic-key")
        with patch("runbench.harbor_baseline.agent.load_model", return_value=cfg):
            await agent.run("", env, ctx)
            args = env.exec.await_args.kwargs
            self.assertEqual(ctx.metadata["run_id"], args["env"]["RUN_ID"])
            self.assertNotIn("synthetic-key", args["command"])
            self.assertIn("--input-time", args["command"])
            self.assertIn("ws://replay:8765", args["command"])
            env.exec.return_value.return_code = 1
            with self.assertRaises(RuntimeError):
                await agent.run("", env, ctx)

    async def test_client_to_verifier_and_job_archive(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        trial = root / "job/v__trial"
        output = trial / "artifacts/app/output"
        rubric = root / "rubric.csv"
        rubric.write_text("phase,node,action,error type\nP1,N1,A1,[errotype_1] 断路\n")
        gt, plan = root / "gt.csv", root / "v.csv"
        gt.write_text("video_id,errotype_id,action_id,node_id,node_endtime,phase_id,judge_result,feedback_0_1\n"
                      "v,errotype_1,A1,N1,0.1,P1,1,1\n")
        input_time.write_schedule(plan, [(1, "N1", "0.1", "errotype_1")])
        replay, api = Socket(), Socket()
        replay.emit("start", video_id="v")
        replay.emit("frame", t_s=0, data="f")
        replay.emit("audio", t_s=0.1, data="a")
        replay.emit("end", t_s=0.2)
        api.emit("session.created")
        api.emit("session.updated")

        async def respond():
            while True:
                message = await api.outgoing.get()
                if message["type"] == "input_audio_buffer.commit":
                    api.emit("input_audio_buffer.committed")
                if message["type"] == "response.create":
                    item = dict(errotype_id="errotype_1", judge_result=1, judge_reason="可见断点",
                                feedback_0_1=1, feedback_reason="仍可纠正", feedback_content="请核对接线")
                    api.emit("response.function_call_arguments.done", name="report_decision",
                             arguments=json.dumps({"judgments": [item]}))
                    usage = {"input_tokens_details": {"video_tokens": 1, "audio_tokens": 2}, "total_tokens": 3}
                    api.emit("response.done", response={"status": "completed", "usage": usage})
                    return

        cfg = dict(model_name=qwen.MODEL, voice="v", modalities=["text"], api_key="test", base_url="ws://mock")
        args = SimpleNamespace(rubric=rubric, input_time=plan, experiment="测电阻", output_dir=output,
                               run_id="test", replay_url="ws://mock")
        with (patch.object(scheduled, "load_model", return_value=cfg),
              patch.object(scheduled, "connect", replay.connect), patch.object(qwen, "connect", api.connect)):
            await asyncio.wait_for(asyncio.gather(scheduled.evaluate_checklist(args), respond()), 3)
        logs = trial / "verifier"
        kwargs = dict(output=output, reference=gt, plan=plan, rubric=rubric, experiment=args.experiment, duration=0.2)
        score = verify.grade(logs, **kwargs)
        rewards = report.load(logs / "reward.json")
        self.assertEqual(rewards["reward"], 1)
        self.assertEqual(score["feedback_intent"]["matched"], 1)
        (trial / "result.json").write_text(json.dumps({"verifier_result": {"rewards": rewards}}))
        with patch.object(report, "public_inputs", return_value=(rubric, {"v": plan})):
            summary = report.report("phy_01", root / "archive", jobs=[root / "job"])
            self.assertEqual(summary["origin"], "harbor")
            with self.assertRaises(ValueError):
                report.report("phy_01", root / "dup", jobs=[root / "job"]*2)
            self.assertFalse((root / "dup").exists())
        csv_path = output / "scheduled_result.csv"
        original = csv_path.read_text(encoding="utf-8-sig")
        csv_path.write_text(original.replace("可见断点", "改写"))
        with self.assertRaisesRegex(ValueError, "原始回复"):
            verify.grade(logs, **kwargs)
        self.assertFalse((logs / "reward.json").exists())
        csv_path.write_text(original)
        plan.write_bytes(plan.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            verify.grade(logs, **kwargs)
