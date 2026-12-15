"""Grade one scheduled trial in a separate Harbor verifier. No model calls."""

import csv
import hashlib
import json
import math
import os
from pathlib import Path

from runbench import input_time, score_online
from runbench.api_direct import qwen, scheduled
from runbench.api_direct.common import rubric_items
from runbench.api_direct.prompt import CHECKLIST_PROMPT
from .metric import reward_for


def check_reference(video, plan, index, reference, duration):
    rounds = input_time.load_schedule(plan, index)
    if not math.isfinite(duration) or duration <= 0 or any(
            p.cutoff is not None and p.cutoff > duration for p in rounds):
        raise ValueError(f"{video} 时间表超出片长")
    labels = score_online.read_items(reference)
    if labels.keys() != {(video, code) for code in index}:
        raise ValueError(f"{video} GT 与量规不匹配")
    for (_, code), row in labels.items():
        if (tuple(row[k] for k in ("action_id", "node_id", "phase_id")) != index[code]
                or row["judge_result"] not in ("0", "1", "2")
                or row["feedback_0_1"] not in ("0", "1")
                or (row["feedback_0_1"] == "1" and row["judge_result"] != "1")):
            raise ValueError(f"{video} GT 量规或标签无效 {code}")
    expected = input_time.build_rows(labels.values(), video)
    with plan.open(encoding="utf-8-sig", newline="") as stream:
        if list(csv.reader(stream))[1:] != [list(map(str, row)) for row in expected]:
            raise ValueError(f"{video} GT 的节点时间与公开时间表不一致")
    return rounds


def check_attempts(point, observed, attempts, predictions):
    """Replay validation of each five-item batch and its optional partial retry."""
    for offset in range(0, len(point.codes), scheduled.BATCH_SIZE):
        pending = list(point.codes[offset:offset + scheduled.BATCH_SIZE])
        for number in (1, 2):
            attempt = next(attempts, None)
            if (not attempt or attempt["attempt"] != number or attempt["requested"] != pending
                    or attempt["round_id"] != point.number or attempt["observed_until_s"] != observed):
                raise ValueError(f"第 {point.number} 轮分批或重试不一致")
            if attempt.get("call"):
                try:
                    valid, errors = scheduled.validate_reply(attempt["call"], pending)
                except (ValueError, TypeError) as exc:
                    valid, errors = {}, dict.fromkeys(pending, str(exc))
            else:
                valid, errors = {}, attempt["errors"]
            if errors != attempt["errors"] or set(valid) | set(errors) != set(pending):
                raise ValueError("原始回复与失败记录不一致")
            for code, item in valid.items():
                row = predictions[code]
                if (row["decision_id"] != attempt["decision_id"] or row["status"] != "ok"
                        or any(str(value) != row[key] for key, value in item.items())):
                    raise ValueError(f"逐项输出与原始回复不一致 {code}")
            if not errors:
                break
            pending = [code for code in pending if code in errors]
        for code in errors:
            row = predictions[code]
            if row["status"] != "failed" or row["decision_id"] != attempt["decision_id"]:
                raise ValueError(f"缺少补问失败记录 {code}")


def verify(output, reference, plan, rubric, experiment, duration):
    video = plan.stem
    text = rubric.read_text(encoding="utf-8-sig")
    index = qwen.index_rubric(rubric_items(text, ordered=True))
    points = check_reference(video, plan, index, reference, duration)
    instructions = CHECKLIST_PROMPT.format(experiment=experiment, rubric=text)
    predictions = score_online.read_items(output / "scheduled_result.csv")
    events = [json.loads(line) for line in (output / "log.jsonl").read_text().splitlines()]
    if not events:
        raise ValueError("缺少运行日志")
    start = events[0]
    if (start["event_type"] != "session_start" or start["video_id"] != video
            or start["model"] != qwen.MODEL or start["batch_size"] != scheduled.BATCH_SIZE
            or start["prompt_sha256"] != scheduled.prompt_fingerprint(instructions)
            or start["input_sha256"] != hashlib.sha256(plan.read_bytes()).hexdigest()):
        raise ValueError("视频、模型、批次、提示词或时间表与任务不匹配")
    score = score_online.evaluate(output, reference)
    rows = {code: row for (_, code), row in predictions.items()}
    if any(row[field] for row in rows.values() for field in
           ("node_starttime", "node_endtime", "feedback_early", "feedback_evid", "feedback_latest")):
        raise ValueError("定点判断不能填写 GT 窗口或预测节点时间")
    # Match the public plan independently of what the agent claims in its log.
    rounds = [e for e in events if e["event_type"] == "round"]
    asks = [e for e in events if e["event_type"] == "attempt"]
    if len({a["decision_id"] for a in asks}) != len(asks):
        raise ValueError("重复的判断编号")
    calls = [e for e in events if e["event_type"] in ("attempt", "keepalive")]
    for call in calls:
        if call["event_type"] == "keepalive" or call.get("call"):
            details = (call.get("usage") or {}).get("input_tokens_details") or {}
            if not (details.get("video_tokens", 0) > 0 and details.get("audio_tokens", 0) > 0):
                raise ValueError("无法证实完整的音视频输入")
    attempts = iter(asks)
    for point, event in zip(points, rounds, strict=True):
        cap = point.cutoff if point.cutoff is not None else duration
        observed = event["observed_until_s"]
        if (event["round_id"] != point.number or event["node_end_time"] != point.cutoff
                or list(point.codes) != event["requested"] or not 0 <= cap - observed < 0.11
                or not 0 < event["frames"] <= math.floor(cap * 2) + 1):
            raise ValueError(f"第 {point.number} 轮与输入时间表不一致")
        check_attempts(point, observed, attempts, rows)
    if next(attempts, None) or any(e["event_type"] not in ("attempt", "keepalive", "round")
                                   for e in events[1:-1]):
        raise ValueError("日志包含中断、重复会话或额外回复")
    usage = [e["usage"] for e in calls if "total_tokens" in (e.get("usage") or {})]
    score.update(model=start["model"], prompt_sha256=start["prompt_sha256"],
                 input_sha256=start["input_sha256"], media_chunk_s=start.get("media_chunk_s"),
                 max_turn_s=start.get("max_turn_s"),
                 result_sha256=hashlib.sha256((output / "scheduled_result.csv").read_bytes()).hexdigest())
    score["run"] = dict(rounds=len(points), attempts=len(asks), calls=len(calls),
                        keepalive=len(calls) - len(asks), retries=sum(a["attempt"] == 2 for a in asks),
                        retry_items=sum(len(a["requested"]) for a in asks if a["attempt"] == 2),
                        usage_received=len(usage), tokens=sum(u["total_tokens"] for u in usage),
                        input_tokens=sum(u.get("input_tokens", 0) for u in usage),
                        output_tokens=sum(u.get("output_tokens", 0) for u in usage))
    return score


def grade(logs, **kwargs):
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "reward.txt").unlink(missing_ok=True)
    reward = logs / "reward.json"
    metrics = logs / "metrics.json"
    reward.unlink(missing_ok=True)
    metrics.unlink(missing_ok=True)
    score = verify(**kwargs)
    metrics.write_text(json.dumps(score, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
    # Technical failures raise before a reward is written. Item-level failures
    # after the allowed retry remain in the all-item denominator.
    reward.write_text(json.dumps(reward_for(score), allow_nan=False) + "\n")
    return score


if __name__ == "__main__":
    grade(Path("/logs/verifier"), output=Path("/app/output"), reference=Path("/reference/gt.csv"),
          plan=Path("/app/input") / (os.environ["VIDEO_ID"] + ".csv"),
          rubric=Path("/app/input/rubric.csv"), experiment=os.environ["EXPERIMENT"],
          duration=float(os.environ["DURATION_S"]))
