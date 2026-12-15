"""Harbor uv-script metric. Only the standard library is needed on the host."""

import argparse
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from runbench import score_online


def reward_for(score):
    # Harbor accepts flat numeric rewards only. The counts are sufficient to
    # compute non-linear metrics after pooling, even for videos with no errors.
    judge = score["judge"]
    return {
        "reward": judge["full_item_accuracy"],
        **{f"cell_{i}_{j}": count for i, row in enumerate(judge["confusion_matrix"])
           for j, count in enumerate(row)},
        **{k: score["feedback_intent"][k] for k in ("targets", "proposed", "matched")},
    }


def pool(rewards):
    matrix = [[sum(r[f"cell_{i}_{j}"] for r in rewards) for j in range(4)] for i in range(3)]
    counts = {key: sum(r[key] for r in rewards) for key in ("targets", "proposed", "matched")}
    return dict(failed_items=sum(row[3] for row in matrix),
                judge=score_online.judge_from_matrix(matrix),
                feedback_intent=score_online.intent_from_counts(**counts))


def compute(rewards):
    complete = [r for r in rewards if r is not None]
    # Harbor filters failed trials before aggregation. Their count lives in
    # JobStats.n_errored_trials, outside the metric's input.
    result = {"scored_videos": len(complete)}
    if not complete:
        return result
    metrics = pool(complete)
    for key in ("total", "coverage", "full_item_accuracy", "macro_f1", "kappa",
                "error_precision", "error_recall", "error_f1"):
        if metrics["judge"][key] is not None:
            result[key] = metrics["judge"][key]
    for key in ("precision", "recall", "f1"):
        if metrics["feedback_intent"][key] is not None:
            result[f"feedback_intent_{key}"] = metrics["feedback_intent"][key]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-i", type=Path, required=True)
    parser.add_argument("-o", type=Path, required=True)
    args = parser.parse_args()
    result = compute([json.loads(line) for line in args.i.read_text().splitlines()])
    args.o.write_text(json.dumps(result, allow_nan=False))
