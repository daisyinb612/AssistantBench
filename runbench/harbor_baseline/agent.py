"""Run the same scheduled Qwen client inside Harbor's main environment."""

from uuid import uuid4

from harbor.agents.base import BaseAgent

from runbench.api_direct.qwen import MODEL
from runbench.model_config import load_model


class QwenScheduled(BaseAgent):
    @staticmethod
    def name():
        return "ebench-qwen-scheduled"

    def version(self):
        return "1.0.0"

    async def setup(self, environment):
        if self.model_name and self.model_name != MODEL:
            raise ValueError(f"此适配器只支持 {MODEL}")
        probe = await environment.exec(
            command='test -s /app/input/rubric.csv && test -s "/app/input/$VIDEO_ID.csv" '
                    '&& test -n "$EXPERIMENT" && test -n "$VIDEO_ID"'
        )
        if probe.return_code:
            raise RuntimeError("Harbor 任务缺少实验信息、公开量规或时间表")

    async def run(self, instruction, environment, context):
        config = load_model("realtime_model", MODEL)
        run_id = str(self.context_id or uuid4())
        # Never interpolate provider credentials into shell arguments or task files.
        result = await environment.exec(
            command='python -m runbench.api_direct --model qwen --experiment "$EXPERIMENT" '
                    '--rubric /app/input/rubric.csv --input-time "/app/input/$VIDEO_ID.csv" '
                    '--replay-url ws://replay:8765 --output-dir /app/output --run-id "$RUN_ID"',
            cwd="/app", env={config["api_key_env"]: config["api_key"], "RUN_ID": run_id},
        )
        if result.return_code:
            raise RuntimeError(f"定点判断失败，退出码 {result.return_code}，请检查本次试验的 log.jsonl")
        context.metadata = {"run_id": run_id, "model": MODEL, "protocol": "qwen_scheduled"}
