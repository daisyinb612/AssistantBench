"""Pool a completed Harbor job, or regrade an accepted pre-Harbor batch locally."""

import argparse
import csv
import hashlib
import json
import shutil
import tempfile
import tomllib
from collections import Counter
from pathlib import Path

from runbench import score_online
from runbench.api_direct.scheduled import COLUMNS
from .dataset import EXPERIMENTS, ROOT, public_inputs
from .metric import pool, reward_for
from .verify import grade


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def aggregate(scores, expected):
    videos = {}
    run = Counter()
    for score in scores:
        video = score["video_id"]
        if video in videos:
            raise ValueError(f"视频重复计入 {video}")
        videos[video] = score
        run.update(score["run"])
    if videos.keys() != set(expected) or not videos:
        raise ValueError(f"视频集合与实验不一致 {sorted(videos.keys() ^ set(expected))}")
    signatures = {(s["protocol"], s["model"], s["prompt_sha256"]) for s in videos.values()}
    if len(signatures) != 1:
        raise ValueError("同组任务不可混用不同协议、模型或提示词")
    protocol, model, prompt = signatures.pop()
    groups = {}
    for name in ("node_end", "video_end"):
        parts = [v["by_cutoff"][name] for v in videos.values() if name in v["by_cutoff"]]
        if parts:
            groups[name] = pool([reward_for(p) for p in parts])
    return dict(protocol=protocol, model=model, prompt_sha256=prompt, videos=videos,
                run=dict(run), by_cutoff=groups, **pool([reward_for(v) for v in videos.values()]))


def job_outputs(jobs):
    """Only successful Harbor trials with both a verified reward and an artifact count."""
    found = {}
    for job in jobs:
        for result in sorted(job.glob("*/result.json")):
            record = load(result)
            if record.get("exception_info") or not record.get("verifier_result"):
                continue  # A separately rerun video may supply the missing successful trial.
            trial = result.parent
            score = load(trial / "verifier/metrics.json")
            video = score["video_id"]
            if record["verifier_result"]["rewards"] != reward_for(score):
                raise ValueError(f"Harbor reward 与逐项得分不一致 {video}")
            if video in found:
                raise ValueError(f"多次成功运行 {video}，请只纳入一次")
            found[video] = (trial / "artifacts/app/output", score)
    return found


def regrade(source, dest, experiment, plans, rubric):
    selected = load(source / "selected_sessions.json")
    if selected.keys() != plans.keys():
        raise ValueError("历史验收清单中的视频与时间表不一致")
    found = {}
    for video, plan in plans.items():
        folder = Path(selected[video]["folder"])
        if folder not in (Path("sessions") / video, Path("recovery") / video):
            raise ValueError(f"历史会话路径与视频不符 {video}")
        origin = source / folder
        if load(origin / "status.json")["stage"] != "complete":
            raise ValueError(f"历史会话未完成 {video}")
        metadata = tomllib.loads((ROOT / "tasks" / experiment / video / "task.toml").read_text())["metadata"]
        output = dest / video / "output"
        output.mkdir(parents=True)
        for name in ("scheduled_result.csv", "log.jsonl"):
            shutil.copyfile(origin / name, output / name)
        score = grade(dest / video / "verifier", output=output, reference=source / "gt" / plan.name,
                      plan=plan, rubric=rubric, experiment=EXPERIMENTS[experiment][1],
                      duration=metadata["duration_s"])
        if score["run_id"] != source.name:
            raise ValueError(f"混入其他历史批次 {video}")
        score["source_session"] = str(folder)
        found[video] = (output, score)
    return found


def report(experiment, dest, *, source=None, jobs=None):
    if dest.exists():
        raise FileExistsError(f"请使用新的汇总目录 {dest}")
    rubric, plans = public_inputs(experiment)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "summary"
        stage.mkdir()
        if source:
            found = regrade(source, stage, experiment, plans, rubric)
        else:
            found = job_outputs(jobs)
        summary = aggregate([pair[1] for pair in found.values()], plans)
        summary.update(experiment=experiment, origin="direct_api_regrade" if source else "harbor",
                       batches=[source.name] if source else [j.name for j in jobs])
        if source:
            old = load(source / "metrics.json")
            for section in ("judge", "feedback_intent", "by_cutoff", "failed_items", "run"):
                if summary[section] != old[section]:
                    raise ValueError(f"复算与原始批次不一致 {section}")
        with (stage / "scheduled_result.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=COLUMNS)
            writer.writeheader()
            for video in plans:
                output, score = found[video]
                path = output / "scheduled_result.csv"
                rows = score_online.read_items(path)
                if (hashlib.sha256(path.read_bytes()).hexdigest() != score["result_sha256"]
                        or hashlib.sha256(plans[video].read_bytes()).hexdigest() != score["input_sha256"]
                        or len(rows) != score["judge"]["total"]
                        or any(v != video or row["run_id"] != score["run_id"] for (v, _), row in rows.items())):
                    raise ValueError(f"逐项输出与评分不匹配 {video}")
                writer.writerows(rows.values())
        (stage / "metrics.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2,
                                                        allow_nan=False) + "\n", encoding="utf-8")
        stage.rename(dest)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", choices=EXPERIMENTS, default="phy_01")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--source", type=Path, help="历史直连 API 批次，仅复算")
    mode.add_argument("--jobs", nargs="+", type=Path, help="本实验的 Harbor job 目录，可追加补跑的 job")
    parser.add_argument("--dest", type=Path, required=True)
    result = report(**vars(parser.parse_args()))
    print(json.dumps({k: result[k] for k in ("origin", "run", "judge", "feedback_intent")}, indent=2))
