"""Evaluate evidence against the experiment's current Feishu references."""

import argparse
import csv
import io
import json
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen

from .export_graph_views import WORKBOOKS, download_live_csv
from .model_config import load_model


def evaluation_messages(experiment, evidence):
    """Read 02, 03 and 04 for this call. Only reference content goes to the model."""
    references = []
    with tempfile.TemporaryDirectory() as temp:
        for view in WORKBOOKS:
            path = download_live_csv(view, experiment, Path(temp))
            content = path.read_text(encoding="utf-8-sig")
            rows = csv.reader(io.StringIO(content))
            next(rows)  # The exporter has already checked the header.
            if not any(any(row) for row in rows):
                raise ValueError(f"{experiment}/{view} 缺少评测数据")
            references.append(f"{view}\n{content}")
    return [
        {"role": "system", "content": (
            "根据给定实验的三张参考表评价素材。prerequisites 给出步骤和全部直接前置步骤，"
            "step_rubric 给出评分规则，glossary 给出术语和观察要点。用 step_id 对应步骤，"
            "单独检查全程要求。依据观察到的证据记录步骤、动作、错误编号及理由，"
            "区分操作错误与画面不足。返回 JSON。"
        )},
        {"role": "user", "content": f"实验 {experiment}\n\n" + "\n\n".join(references)},
        {"role": "user", "content": evidence},
    ]


def evaluate(experiment, model, evidence):
    """Send text or multimodal evidence to a configured Chat Completions model."""
    config = load_model("vlm_model", model)
    messages = evaluation_messages(experiment, evidence)
    payload = {"model": config["model_name"], "messages": messages}
    if "response_format" in config:
        payload["response_format"] = config["response_format"]
    key_header = config.get("api_key_header", "Authorization")
    key = config["api_key"]
    request = Request(
        config["base_url"].rstrip("/") + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 key_header: f"Bearer {key}" if key_header.lower() == "authorization" else key},
    )
    with urlopen(request, timeout=300) as response:
        return json.load(response)["choices"][0]["message"]["content"]


def main():
    parser = argparse.ArgumentParser(description="读取本实验的飞书 02、03、04 并调用评测模型")
    parser.add_argument("--experiment", required=True, choices=WORKBOOKS["step_rubric"][1])
    parser.add_argument("--model", required=True, help="vlm_model 中的模型别名")
    parser.add_argument("--evidence", type=Path, required=True,
                        help="UTF-8 观察文本，或 Chat Completions 多模态 content 数组的 JSON 文件")
    args = parser.parse_args()
    evidence = args.evidence.read_text(encoding="utf-8-sig")
    if args.evidence.suffix.lower() == ".json":
        evidence = json.loads(evidence)
        if not isinstance(evidence, list) or not evidence:
            parser.error("多模态素材应为非空 content 数组")
    elif not evidence.strip():
        parser.error("观察文本为空")
    print(evaluate(args.experiment, args.model, evidence))


if __name__ == "__main__":
    main()
