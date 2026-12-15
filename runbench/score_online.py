"""Score a completed online run against a private per-video rubric CSV. No model calls."""

import argparse
import csv
import json
import math
from pathlib import Path


def read_items(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        items = {}
        for row in csv.DictReader(stream):
            key = (row["video_id"], row["errotype_id"])
            if key in items or not all(key):
                raise ValueError(f"{path.name} 视频或错误编号缺失或重复 {key}")
            items[key] = row
    if not items or len({video for video, _ in items}) != 1:
        raise ValueError(f"{path.name} 应含一条视频的完整量规")
    return items


def ratio(n, d):
    return n / d if d else None


def judge_metrics(reference, predictions):
    # The last column records missing predictions, never a fourth GT class.
    matrix = [[0] * 4 for _ in range(3)]
    for key, truth in reference.items():
        actual = truth["judge_result"]
        predicted = predictions[key]["judge_result"]
        if actual not in ("0", "1", "2") or predicted not in ("0", "1", "2", ""):
            raise ValueError(f"无效的三分类结果 {key}")
        matrix[int(actual)][int(predicted) if predicted else 3] += 1
    return judge_from_matrix(matrix)


def judge_from_matrix(matrix):
    """Pool counts first. Missing judgments penalize full-item scores, not paired kappa."""
    total = sum(map(sum, matrix))
    if not total:
        raise ValueError("没有可评分的检查项")
    covered = total - sum(row[3] for row in matrix)
    correct = sum(matrix[i][i] for i in range(3))
    labels = [sum(row[i] for row in matrix) for i in range(3)]
    pe = ratio(sum(sum(row[:3]) * labels[i] for i, row in enumerate(matrix)), covered**2)
    kappa = ratio(correct / covered - pe, 1 - pe) if covered else None
    recalls, f1s = {}, []
    for i, row in enumerate(matrix):
        actual = sum(row)
        predicted = labels[i]
        recalls[str(i)] = ratio(row[i], actual)
        if actual + predicted:
            f1s.append(2 * row[i] / (actual + predicted))
    return dict(total=total, covered=covered, coverage=covered / total, correct=correct,
                pe=pe, kappa=kappa, labels=labels, errors=sum(matrix[1]), found=matrix[1][1],
                agreement=[ratio(row[i], sum(row[:3])) for i, row in enumerate(matrix)],
                error_f1=ratio(2 * matrix[1][1], sum(matrix[1]) + labels[1]),
                accuracy_on_judged=ratio(correct, covered), full_item_accuracy=correct / total,
                error_precision=ratio(matrix[1][1], sum(row[1] for row in matrix)),
                error_recall=recalls["1"], per_class_recall=recalls, macro_f1=sum(f1s) / len(f1s),
                prediction_columns=[0, 1, 2, "missing"], confusion_matrix=matrix)


def feedback_metrics(reference, turns, duration):
    windows = {}
    for key, row in reference.items():
        if row["feedback_0_1"] == "0":
            continue
        if row["feedback_0_1"] != "1" or row["judge_result"] != "1":
            raise ValueError(f"反馈目标须为已确认的错误 {key}")
        early, evid, latest = (float(row[k]) for k in ("feedback_early", "feedback_evid", "feedback_latest"))
        if not 0 <= early <= evid <= latest <= duration + 0.001:
            raise ValueError(f"无效的反馈窗口 {key}")
        windows[key] = (early, latest)

    delivered = [r for r in turns if r["feedback_delivered"] == 1]
    matched = set()
    for row in delivered:
        key = (row["video_id"], row["errotype_id"])
        cutoff, shown = row["observed_until_s"], row["feedback_time"]
        if not (0 <= cutoff <= shown and math.isfinite(shown) and row["feedback_content"]):
            raise ValueError("反馈呈现时间或内容无效")
        if key in windows and row["node_id"] == reference[key]["node_id"]:
            early, latest = windows[key]
            if early <= cutoff and shown <= latest:
                matched.add(key)
    hits, alerts, targets = len(matched), len(delivered), len(windows)
    return dict(targets=targets, delivered=alerts, matched=hits,
                precision=ratio(hits, alerts), recall=ratio(hits, targets),
                f1=ratio(2 * hits, alerts + targets), extra_alerts_per_min=(alerts - hits) * 60 / duration)


def intent_from_counts(targets, proposed, matched):
    return dict(targets=targets, proposed=proposed, matched=matched,
                precision=ratio(matched, proposed), recall=ratio(matched, targets),
                f1=ratio(2 * matched, proposed + targets))


def checklist_metrics(actual, predicted):
    """A proposed intervention is a per-item decision, never a played alert."""
    targets = sum(row["feedback_0_1"] == "1" for row in actual.values())
    proposals = [key for key in actual if predicted[key]["feedback_0_1"] == "1"]
    hits = sum(actual[key]["feedback_0_1"] == "1" for key in proposals)
    return dict(failed_items=sum(predicted[key]["status"] == "failed" for key in actual),
                judge=judge_metrics(actual, predicted),
                feedback_intent=intent_from_counts(targets, len(proposals), hits))


def score_checklist(actual, predicted, events):
    if (not events or events[0].get("protocol") != "qwen_scheduled"
            or events[-1]["event_type"] != "checklist_complete" or events[-1]["items"] != len(actual)):
        raise ValueError("定点判断未完整执行")
    rounds = [e for e in events if e["event_type"] == "round"]
    if [e["round_id"] for e in rounds] != list(range(1, events[0]["rounds"] + 1)):
        raise ValueError("轮次不完整")
    # A completed function call can still be text-only after a large media turn
    # is discarded. Do not accept such a session as a video evaluation.
    for event in events:
        if event["event_type"] == "keepalive" or event.get("call"):
            usage = event.get("usage") or {}
            details = usage.get("input_tokens_details")
            if details is not None and not (details.get("video_tokens") and details.get("audio_tokens")):
                raise ValueError("服务端用量缺少视频或音频输入，不能作为完整音视频运行评分")
    attempts = {e["decision_id"]: e for e in events if e["event_type"] == "attempt"}
    requests = {code: e for e in rounds for code in e["requested"]}
    if sum(len(e["requested"]) for e in rounds) != len(actual):
        raise ValueError("检查项数量与 GT 不同")
    groups = {"node_end": {}, "video_end": {}}
    for key, row in predicted.items():
        truth = actual[key]
        expected = truth["feedback_0_1"]
        if expected not in ("0", "1") or (expected == "1" and truth["judge_result"] != "1"):
            raise ValueError(f"GT 反馈标签无效 {key}")
        code = key[1]
        point = requests.get(code)
        attempt = attempts.get(row["decision_id"])
        if (not point or not attempt or point["round_id"] != int(row["round_id"])
                or attempt["round_id"] != point["round_id"] or code not in attempt["requested"]
                or int(row["attempts"]) != attempt["attempt"]
                or float(row["observed_until_s"]) != point["observed_until_s"] or attempt["observed_until_s"] != point["observed_until_s"]
                or (point["node_end_time"] is not None and point["observed_until_s"] > point["node_end_time"])):
            raise ValueError(f"请求或截止点不匹配 {key}")
        at_end = point["node_end_time"] is None
        if ((None if row["node_end_time"] == "END" else float(row["node_end_time"])) != point["node_end_time"]
                or row["feedback_delivered"] != "0" or row["feedback_time"]):
            raise ValueError(f"计划时间不匹配或混入了实际反馈 {key}")
        groups["video_end" if at_end else "node_end"][key] = truth
        if (row["status"] == "failed" and not row["judge_result"] and not row["feedback_0_1"]
                and code in attempt["errors"] and attempt["attempt"] == 2):
            continue
        if (row["status"] != "ok" or code in attempt["errors"] or row["judge_result"] not in ("0", "1", "2")
                or row["feedback_0_1"] not in ("0", "1") or not row["feedback_reason"] or not row["judge_reason"]
                or (row["feedback_0_1"] == "1" and row["judge_result"] != "1")
                or bool(row["feedback_content"]) != (row["feedback_0_1"] == "1")):
            raise ValueError(f"判断或反馈决定无效 {key}")
    metrics = checklist_metrics(actual, predicted)
    if metrics["failed_items"] != events[-1]["failed"]:
        raise ValueError("失败数不匹配")
    return dict(video_id=events[0]["video_id"], run_id=events[0]["run_id"], protocol="qwen_scheduled",
                rounds=len(rounds), **metrics,
                by_cutoff={k: checklist_metrics(rows, predicted) for k, rows in groups.items() if rows})


def evaluate(run_dir, gt_csv):
    actual = read_items(gt_csv)
    scheduled = run_dir / "scheduled_result.csv"
    online = run_dir / "online_result.csv"
    if scheduled.exists() and online.exists():
        raise ValueError("定点判断和自主反馈必须使用独立运行目录")
    predicted = read_items(scheduled if scheduled.exists() else online)
    if actual.keys() != predicted.keys():
        raise ValueError("GT 与预测的视频和错误编号未完整对齐")
    for key, row in actual.items():
        if any(row[field] != predicted[key][field] for field in ("phase_id", "node_id", "action_id")):
            raise ValueError(f"量规编号不一致 {key}")
    video = next(iter(actual))[0]
    run_ids = {row["run_id"] for row in predicted.values()}
    if len(run_ids) != 1 or not all(run_ids):
        raise ValueError("汇总文件缺少唯一的运行编号")

    def records(name):
        with (run_dir / name).open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                if row["run_id"] not in run_ids or row["video_id"] != video:
                    raise ValueError(f"{name} 包含其他视频或运行的记录")
                yield row

    if scheduled.exists():
        return score_checklist(actual, predicted, list(records("log.jsonl")))
    turns = list(records("result.jsonl"))
    ends, counts, ids = [], [], []
    for event in records("log.jsonl"):
        if event["event_type"] == "session_end":
            ends.append(event["observed_until_s"])
        elif event["event_type"] == "stream_complete":
            counts.append(event["event_detail"]["decisions"])
        elif event["event_type"] == "decision_end":
            ids.append(event["decision_id"])
    if (len(ends) != 1 or not math.isfinite(ends[0]) or ends[0] <= 0 or counts != [len(turns)]
            or len(set(ids)) != len(turns) or ids != [row["decision_id"] for row in turns]):
        raise ValueError("回放未完成、判断缺失或重复")
    for row in turns:
        if (row["judge_result"] not in ("guide", "silent", "failed")
                or row["feedback_delivered"] != int(row["judge_result"] == "guide")):
            raise ValueError("判断执行状态与反馈呈现记录不一致")
    return dict(video_id=video, run_id=run_ids.pop(), decisions=len(turns),
                failed_decisions=sum(row["judge_result"] == "failed" for row in turns),
                judge=judge_metrics(actual, predicted), feedback=feedback_metrics(actual, turns, ends[0]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="独立评分，读取单视频三分类 GT 和已完成的实时运行目录")
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--gt-csv", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.run_dir, args.gt_csv), ensure_ascii=False, indent=2))
