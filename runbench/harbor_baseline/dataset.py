"""Prepare one local Harbor dataset, with only public metadata in the task tree."""

import argparse
import json
import math
import re
import subprocess
from pathlib import Path

from .verify import check_reference
from runbench.api_direct.common import rubric_items
from runbench.api_direct.qwen import index_rubric

ROOT = Path(__file__).resolve().parents[2]
EXPERIMENTS = {
    "phy_01": ("physics", "测电阻"),
    "phy_02": ("physics", "探究电流与电压的关系"),
    "chem_01": ("chemistry", "粗盐溶解"),
    "chem_02": ("chemistry", "二氧化碳制取"),
}


def public_inputs(experiment):
    subject, _ = EXPERIMENTS[experiment]
    rubric = ROOT / "input/rubrics" / subject / f"{experiment}_rubric.csv"
    times = ROOT / "input/input_time" / subject / experiment
    plans = {p.stem: p for p in sorted(times.glob("*.csv"))}
    if not plans or any(not re.fullmatch(experiment + r"_\d{3}", v) for v in plans):
        raise ValueError("缺少时间表或视频编号不规范")
    return rubric, plans


def probe(video):
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration",
        "-of", "json", str(video),
    ]))
    duration = float(info["format"]["duration"])
    if not (math.isfinite(duration) and duration > 0 and
            {"video", "audio"} <= {s["codec_type"] for s in info["streams"]}):
        raise ValueError("缺少原声、画面或有效时长")
    return duration


def bind(source, target):
    return f"""      - type: bind
        source: ../../../../{source}
        target: {target}
        read_only: true
        bind:
          create_host_path: false
"""


def task_files(experiment, video, duration, rounds, count):
    subject, name = EXPERIMENTS[experiment]
    private = f".harbor-data/{experiment}/{video}"
    public = bind(f"input/rubrics/{subject}/{experiment}_rubric.csv", "/app/input/rubric.csv")
    public += bind(f"input/input_time/{subject}/{experiment}/{video}.csv", f"/app/input/{video}.csv")
    config = f'''schema_version = "1.4"
artifacts = ["/app/output"]

[task]
name = "ebench/{video.replace('_', '-')}-scheduled"
description = "{name}，按节点判断每个量规项及反馈意愿。"

[metadata]
experiment_id = "{experiment}"
video_id = "{video}"
duration_s = {duration}
protocol = "qwen_scheduled"
rounds = {len(rounds)}
items = {count}
end_items = {sum(len(p.codes) for p in rounds if p.cutoff is None)}

[agent]
timeout_sec = {math.ceil(duration) + 1200}

[environment]
build_timeout_sec = 1200
cpus = 2
memory_mb = 2048

[verifier]
environment_mode = "separate"
timeout_sec = 120
'''
    instruction = f"""# {video} · {name}

从片头连接 `ws://replay:8765`，按原速接收 2 fps 画面和 16 kHz 单声道原声。
读取 `/app/input/rubric.csv` 和 `/app/input/{video}.csv`。共 {len(rounds)} 轮、{count} 项。
每轮只用截至 node_end_time 的输入，END 在片尾判断。每批最多 5 项，无效项原时点补问一次。
逐项判断 0 正确、1 错误、2 证据不足，附理由。仅确认错误且建议反馈时填写反馈文本，不播放语音。
在 `/app/output/` 写入 `scheduled_result.csv` 和 `log.jsonl`，遵循项目的 qwen_scheduled 协议。
"""
    def main_service(target):
        return f"""services:
  main:
    image: ${{MAIN_IMAGE_NAME}}
    build:
      context: ../../../../runbench
      dockerfile: harbor_baseline/Dockerfile
      target: {target}
    environment:
      VIDEO_ID: "{video}"
      EXPERIMENT: "{name}"
"""
    environment = main_service("baseline") + f"""    depends_on:
      replay:
        condition: service_healthy
    volumes:
{public}  replay:
    build: ../../../../runbench/harbor_baseline/replay
    command: ["python", "replay.py", "/source/video.mp4", "--video-id", "{video}", "--max-width", "1280"]
    volumes:
{bind(private + '/video.mp4', '/source/video.mp4')}    healthcheck:
      test: ["CMD", "python", "-c", "import socket; socket.create_connection(('localhost', 8765), timeout=2).close()"]
      interval: 5s
      timeout: 3s
      retries: 180
"""
    verifier = main_service("verifier") + f"""      DURATION_S: "{duration}"
    network_mode: none
    volumes:
{public}{bind(private + '/gt.csv', '/reference/gt.csv')}"""
    return {"task.toml": config, "instruction.md": instruction,
            "environment/docker-compose.yaml": environment, "tests/docker-compose.yaml": verifier}


def prepare(experiment, *, source=None, video_dir=None, gt_dir=None, check=False):
    rubric, plans = public_inputs(experiment)
    index = index_rubric(rubric_items(rubric.read_text(encoding="utf-8-sig"), ordered=True))
    media = ROOT / "input/raw_videos" / EXPERIMENTS[experiment][0] / f"{experiment}_raw_videolist"
    manifest = None
    if source:
        manifest = json.loads((source / "manifest.json").read_text())
        if {v for v, row in manifest.items() if not row["skip"]} != plans.keys():
            raise ValueError("原批次与公开时间表的有效视频集合不一致")
        gt_dir = source / "gt"
    if not source and not (video_dir and gt_dir):
        raise ValueError("需提供 --source 或按 video_id 命名的 --video-dir 和 --gt-dir")

    links, files, seen = {}, {}, set()
    total = end = 0
    dataset = ROOT / "tasks" / experiment
    extras = {p.parent.name for p in dataset.glob("*/task.toml")} - plans.keys()
    if extras:
        raise ValueError(f"发现不在时间表内的额外任务 {sorted(extras)}")
    for video, plan in plans.items():
        if source:
            stamp = manifest[video]["stamp"]
            if not re.fullmatch(r"\d+", stamp):
                raise ValueError(f"{video} 原始视频索引无效")
            recording, = media.glob(stamp + "_*.mp4")
        else:
            recording = video_dir / f"{video}.mp4"
        recording = recording.resolve(strict=True)
        if recording in seen:
            raise ValueError(f"{video} 重复使用了其他任务的视频")
        seen.add(recording)
        duration = probe(recording)
        if source and not math.isclose(duration, manifest[video]["duration"], abs_tol=0.001):
            raise ValueError(f"{video} 片长与原批次不一致")
        gt = (gt_dir / f"{video}.csv").resolve(strict=True)
        rounds = check_reference(video, plan, index, gt, duration)
        private = ROOT / ".harbor-data" / experiment / video
        links[private / "video.mp4"] = recording
        links[private / "gt.csv"] = gt
        for rel, text in task_files(experiment, video, duration, rounds, len(index)).items():
            files[dataset / video / rel] = text
        total += len(rounds)
        end += sum(len(p.codes) for p in rounds if p.cutoff is None)

    # Verify the entire dataset before creating or switching any bindings.
    for link, target in links.items():
        if link.is_symlink() or link.exists() or check:
            if not link.is_symlink() or link.resolve() != target:
                raise ValueError(f"本地数据映射缺失或冲突 {link}")
    for path, text in files.items():
        if check and (not path.is_file() or path.read_text() != text):
            raise ValueError(f"任务定义与数据不匹配 {path}")
    if not check:
        for link, target in links.items():
            link.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if not link.is_symlink():
                link.symlink_to(target)
        for path, text in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists() or path.read_text() != text:
                path.write_text(text, encoding="utf-8")
    return dict(dataset=experiment, videos=len(plans), rounds=total, items=len(plans)*len(index), end_items=end)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", choices=EXPERIMENTS, default="phy_01")
    parser.add_argument("--source", type=Path, help="已验收 API 批次目录，含 manifest.json 和 gt/")
    parser.add_argument("--video-dir", type=Path)
    parser.add_argument("--gt-dir", type=Path)
    parser.add_argument("--check", action="store_true", help="只校验，不生成文件")
    args = parser.parse_args()
    if args.source and (args.video_dir or args.gt_dir):
        parser.error("--source 与 --video-dir/--gt-dir 不能混用")
    print(json.dumps(prepare(**vars(args))))
