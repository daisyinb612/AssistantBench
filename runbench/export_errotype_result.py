"""Export one reviewed video in the column order of the errotype_result worksheet."""

import argparse
import csv
import json
import math
import re
from collections import defaultdict
from pathlib import Path


FIELDS = (
    "video_id", "errotype_id", "node_id", "node_start_end_time", "action_id",
    "judge_result", "judge_reason", "feedback_0_1", "feedback_time",
    "feedback_content", "feedback_start_end_time", "feedback_rawaudio",
    "run_id", "review_feedback", "review_evidence_spans_s",
)
VERDICTS = {
    "detected": "检出", "not_observed": "未见该错误", "insufficient_evidence": "证据不足",
}


def json_lines(path):
    with path.open(encoding="utf-8") as source:
        for line in source:
            if line.strip():
                yield json.loads(line)


def rubric_mapping(path):
    mapping = defaultdict(list)
    with path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            match = re.search(r"\[(errotype_\d+)\]", row["error type"])
            if match:
                mapping[match[1]].append((row["node"].split()[0], row["action"].split()[0]))
    return mapping


def review_items(batches, duration):
    items = {}
    for batch in batches:
        for item in batch["items"]:
            if "errotype_id" not in item:  # Original review format
                label = f"errotype_{item['id']}"
                verdict, reason, feedback = VERDICTS[item["status"]], item["reason"], item["feedback"]
            else:
                label = item["errotype_id"]
                verdict, reason, feedback = item["judge_result"], item["judge_reason"], item["review_feedback"]
            if label in items or verdict not in VERDICTS.values() or not all(
                isinstance(s, str) and s.strip() for s in (reason, feedback)
            ):
                raise ValueError(f"重复或不完整的逐项复核记录：{label}")
            spans = item.get("review_evidence_spans_s", [])
            if not isinstance(spans, list) or any(
                not isinstance(span, list) or len(span) != 2
                or not all(type(t) in (float, int) and math.isfinite(t) for t in span)
                or not 0 <= span[0] < span[1] or (duration is not None and span[1] > duration)
                for span in spans
            ):
                raise ValueError(f"无效的证据区间：{label}")
            items[label] = dict(judge_result=verdict, judge_reason=reason, review_feedback=feedback,
                                review_evidence_spans_s=sorted(spans) or None)
    return items


def make_rows(rubric, review, decisions, *, log=None, run_id=None):
    mapping = rubric_mapping(rubric)
    batches = list(json_lines(review))
    turns = list(json_lines(decisions))
    log_path = log if log is not None else decisions.with_name("log.jsonl")
    events = list(json_lines(log_path)) if log is not None or log_path.exists() else []
    sources = [*turns, *events, *batches]
    videos = {r["video_id"] for r in sources if r.get("video_id")}
    runs = {r["run_id"] for r in sources if r.get("run_id")}
    if run_id:
        runs.add(run_id)
    drained = [row for row in events if row["event_type"] == "stream_complete"]
    if (not turns and not drained) or len(videos) != 1 or len(runs) != 1:
        raise ValueError("请提供同一运行、同一视频的数据；旧数据缺少 run_id 时请指定 --run-id")
    video_id, run_id = videos.pop(), runs.pop()

    ends = [r["observed_until_s"] for r in events if r["event_type"] == "session_end"]
    if len(ends) > 1:
        raise ValueError("日志包含多次回放")
    decision_ids = [r["decision_id"] for r in turns]
    finished = [r["decision_id"] for r in events if r["event_type"] == "decision_end"]
    autonomous = any(row["event_type"] == "session_start" and
                     (row.get("event_detail") or {}).get("trigger_mode") in ("native", "activity") for row in events)
    if autonomous:
        reached_end = len(drained) == 1 and drained[0]["event_detail"]["decisions"] == len(turns)
    else:
        reached_end = bool(turns and ends and turns[-1]["observed_until_s"] >= ends[0])
    complete = bool(ends and reached_end and decision_ids == finished and len(set(decision_ids)) == len(turns))
    assessments = review_items(batches, ends[0] if ends else None)
    if not mapping or mapping.keys() != assessments.keys():
        raise ValueError("逐项复核编号须完整覆盖量规且无额外编号")

    alerts = defaultdict(list)
    for event in turns:
        if event.get("feedback_time") is not None and event.get("feedback_content"):
            alerts[event["errotype_id"]].append(event)
    for label in sorted(mapping, key=lambda k: int(k.split("_")[1])):
        delivered = sorted(alerts[label], key=lambda event: event["feedback_time"])
        first = delivered[0] if delivered else {}
        playback = first.get("feedback_start_end_time")
        if first.get("delivery_status") == "text_only" or (playback and playback[0] == playback[1]):
            playback = None
        content = first.get("feedback_content")
        if len(delivered) > 1:
            content = "\n".join(f"[{e['feedback_time']} s] {e['feedback_content']}" for e in delivered)
        nodes, actions = zip(*mapping[label])
        row = {
            "run_id": run_id, "video_id": video_id, "errotype_id": label,
            "node_id": " / ".join(dict.fromkeys(nodes)), "node_start_end_time": first.get("node_start_end_time"),
            "action_id": " / ".join(dict.fromkeys(actions)), **assessments[label],
            "feedback_0_1": 1 if delivered else (0 if complete else None),
            "feedback_time": first.get("feedback_time"), "feedback_content": content,
            "feedback_start_end_time": playback, "feedback_rawaudio": first.get("feedback_rawaudio"),
        }
        yield {key: row[key] for key in FIELDS}


def main():
    parser = argparse.ArgumentParser(description="合并量规、Qwen 逐项复核和实时判断，导出 errotype_result CSV")
    parser.add_argument("--rubric", required=True, type=Path)
    parser.add_argument("--review", required=True, type=Path, help="逐组复核 JSONL，每条含 items 数组")
    parser.add_argument("--decisions", required=True, type=Path, help="同次实时运行的 result.jsonl")
    parser.add_argument("--log", type=Path, help="默认读取判断文件同目录的 log.jsonl")
    parser.add_argument("--run-id", help="旧文件缺少运行编号时指定")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    rows = list(make_rows(args.rubric, args.review, args.decisions, log=args.log, run_id=args.run_id))
    with args.output.open("x", encoding="utf-8-sig", newline="") as dest:
        writer = csv.DictWriter(dest, fieldnames=FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, separators=(",", ":")) if isinstance(v, list) else v
                             for k, v in row.items()})


if __name__ == "__main__":
    main()
