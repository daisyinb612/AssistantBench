import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from xml.etree.ElementTree import ParseError


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from GTagent.step1.feishu import check_output
from GTagent.step1.validator import COLUMNS, TEMPLATE, check_inputs, export_csv
from GTagent.step1.video_utils import resolve_video


def preflight(config, video_id):
    output = config["output"]
    target = output["videos"][video_id]
    clock = target["start_hhmmss"]
    if datetime.strptime(clock, "%H%M%S").strftime("%H%M%S") != clock:
        raise ValueError("起始时间应为六位 HHMMSS")
    tab = f"{video_id}_{clock}"
    video, media = resolve_video(ROOT, config, video_id)
    sources, context = check_inputs(ROOT, config)
    destination = check_output(output, target["url"], tab, COLUMNS)
    folder = HERE.parent / "runs" / config["experiment_id"] / tab / "step1"
    csv_path = folder / f"{tab}.csv"
    preview = folder / "preview" / csv_path.name
    preview.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(TEMPLATE, preview)
    report = {
        "checked_at": datetime.now(timezone.utc).isoformat(), "check": "passed", "feishu_access": "read_only",
        "experiment_id": config["experiment_id"], "media": {**media, "start_hhmmss": clock},
        "inputs": sources, "output": {**destination, "preview": str(preview.relative_to(ROOT)),
                                      "planned_csv": str(csv_path.relative_to(ROOT))},
    }
    report_path = folder / "preflight.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"只读预检通过：{video_id} / {media['duration_s']} 秒 / {len(context['nodes'])} 个节点")
    for name, source in sources.items():
        print(f"  {name} (rev {source['revision']}): {source['url']}")
        if source.get("read_only_aliases"):
            print("    step_ids 仅在内存中转换：", source["read_only_aliases"])
    print(f"输出：{tab}，{len(COLUMNS)} 列，0 行数据，{destination['url']}")
    if tab not in destination["fields_link_label"]:
        print(f"提示：字段文档链接正确，显示文字为「{destination['fields_link_label']}」")
    print(f"报告：{report_path.relative_to(ROOT)}\n表头：{preview.relative_to(ROOT)}")
    return video, media["duration_s"], context, csv_path


def main():
    parser = argparse.ArgumentParser(description="Step 1：预检飞书映射，或显式调用模型生成本地 Node Timeline")
    parser.add_argument("--experiment", required=True, choices=[path.stem for path in (HERE / "config").glob("*.json")])
    parser.add_argument("--video-id", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="仅做只读预检（默认）")
    mode.add_argument("--run", action="store_true", help="预检后将音视频发给指定模型，仅输出本地 CSV")
    parser.add_argument("--model", help="经确认支持音视频的 vlm_model 别名，仅与 --run 同用")
    args = parser.parse_args()
    if args.run != bool(args.model):
        parser.error("调用模型必须同时指定 --run 和 --model")
    config = json.loads((HERE / "config" / f"{args.experiment}.json").read_text(encoding="utf-8"))
    if config["experiment_id"] != args.experiment or args.video_id not in config["output"]["videos"]:
        parser.error("实验或视频尚未绑定飞书输出工作表")
    video, duration, context, path = preflight(config, args.video_id)
    if args.run:
        from GTagent.step1.pipeline import analyze

        if path.exists():
            raise ValueError(f"已有本地结果，拒绝覆盖：{path}")
        result = analyze(args.model, video, duration, context)
        export_csv(path, args.video_id, context["nodes"], duration, result)
        print(f"待人工复核：{path.relative_to(ROOT)}（未写入飞书）")


if __name__ == "__main__":
    try:
        main()
    except subprocess.TimeoutExpired as error:
        sys.exit(f"Step 1 停止：{error.cmd[0]} 超时")
    except (ValueError, KeyError, OSError, ParseError) as error:
        sys.exit(f"Step 1 停止：{error}")
