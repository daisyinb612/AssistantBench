"""Match delivered guidance to teacher-confirmed events for this recording."""

import csv
import json
import math
import sys
from pathlib import Path

VIDEO_ID = "phy_01_001"
DURATION_S = 335.104


def load_events(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        fields = {"video_id", "node_id", "errotype_id", "start_s", "end_s"}
        if not fields.issubset(reader.fieldnames or []):
            raise ValueError("Missing reference columns: " + ", ".join(sorted(fields)))
        rows = [r for r in reader if r["video_id"] == VIDEO_ID]
    if not rows:
        raise ValueError(f"No teacher annotation for {VIDEO_ID} in {path}")
    if len(rows) == 1 and all(rows[0][k] == "" for k in fields - {"video_id"}):
        return []  # Explicit teacher-confirmed error-free recording.
    events = []
    for row in rows:
        start, end = float(row["start_s"]), float(row["end_s"])
        if not (0 <= start <= end <= DURATION_S and row["node_id"] and row["errotype_id"]):
            raise ValueError(f"Invalid reference event for {VIDEO_ID}")
        events.append((end, start, row["node_id"], row["errotype_id"]))
    return sorted(events)


def records(path):
    with path.open(encoding="utf-8") as source:
        for number, line in enumerate(source, 1):
            if line.strip():
                record = json.loads(line)
                if not isinstance(record, dict) or record.get("video_id") != VIDEO_ID:
                    raise ValueError(f"Invalid video record at {path.name}:{number}")
                yield record


def seconds(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Expected non-negative, finite media seconds")
    return value


def evaluate(output, events):
    complete = any(
        row.get("event_type") == "session_end"
        and math.isclose(seconds(row.get("observed_until_s")), DURATION_S, abs_tol=0.001)
        for row in records(output / "log.jsonl")
    )
    if not complete:
        raise ValueError("Missing session_end at the end of the recording")

    alerts = []
    decisions = set()
    successful = 0
    for row in records(output / "result.jsonl"):
        decision = row["decision_id"]
        if not isinstance(decision, str) or not decision or decision in decisions:
            raise ValueError("Missing or duplicate decision_id")
        decisions.add(decision)
        cutoff = seconds(row["observed_until_s"])
        outcome = row["judge_result"]
        if cutoff > DURATION_S + 0.001 or outcome not in ("guide", "silent", "failed"):
            raise ValueError("Invalid cutoff or judge_result")
        successful += outcome != "failed"
        if outcome == "guide" or row.get("feedback_content") or row.get("feedback_rawaudio"):
            delivered = seconds(row.get("feedback_time"))
            if delivered < cutoff:
                raise ValueError("feedback_time precedes its input cutoff")
            alerts.append((delivered, cutoff, row))
    if successful == 0:
        raise ValueError("No completed decision")

    remaining = list(events)
    delays = []
    for delivered, cutoff, row in sorted(alerts, key=lambda a: a[0]):
        for i, (end, start, node, error) in enumerate(remaining):
            if (start <= cutoff <= delivered <= end and row.get("node_id") == node
                    and row.get("errotype_id") == error
                    and (row.get("feedback_content") or row.get("feedback_rawaudio"))):
                remaining.pop(i)
                delays.append(delivered - start)
                break

    hits = len(delays)
    total = len(events) + len(alerts)
    f1 = 2 * hits / total if total else 1.0
    return f1, {
        "events": len(events), "alerts": len(alerts), "matched": hits,
        "event_recall": hits / len(events) if events else None,
        "extra_alerts_per_min": (len(alerts) - hits) * 60 / DURATION_S,
        "mean_feedback_delay_s": sum(delays) / hits if hits else None,
        "failed_decisions": len(decisions) - successful,
    }


def main(reference, output, logs):
    logs.mkdir(parents=True, exist_ok=True)
    reward = logs / "reward.txt"
    reward.unlink(missing_ok=True)
    events = load_events(reference)  # Missing labels are a setup error, never a score.
    try:
        f1, metrics = evaluate(output, events)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        f1, metrics = 0.0, {"invalid_submission": str(exc)}
    (logs / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False) + "\n")
    reward.write_text(f"{f1}\n")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
