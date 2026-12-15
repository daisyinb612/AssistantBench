"""Build and validate per-video Qwen checkpoints without copying teacher answers."""

import argparse
import csv
import json
import math
from dataclasses import dataclass
from pathlib import Path


HEADER = ("round_id", "node_id", "node_end_time", "judge_errotype")


@dataclass(frozen=True)
class Round:
    number: int
    cutoff: float | None  # None is the explicit END marker.
    codes: tuple[str, ...]


def seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"节点时间无效 {value!r}")
    t = float(value)
    if not math.isfinite(t) or t <= 0:
        raise ValueError(f"节点时间须为有限正数 {value!r}")
    return t


def end_times(raw):
    """A node may have several annotated spans or no interval at all."""
    text = raw.strip()
    if not text:
        return ()
    values = json.loads(text) if text.startswith("[") else [text]
    if not values:
        raise ValueError("空时间数组无法解释，请核对标注")
    return tuple(seconds(v) for v in values)


def build_rows(records, video_id):
    """Read only video_id, node_id, node_endtime and errotype_id from GT."""
    if not video_id or Path(video_id).name != video_id:
        raise ValueError("需要单个视频编号")
    nodes, seen = {}, set()
    for record in records:
        node, code = record["node_id"].strip(), record["errotype_id"].strip()
        if record["video_id"] != video_id or not node or not code or code in seen:
            raise ValueError(f"视频或量规编号缺失、重复或不匹配 {video_id} {node} {code}")
        seen.add(code)
        times = end_times(record["node_endtime"])
        previous, codes = nodes.setdefault(node, (times, []))
        if previous != times:
            raise ValueError(f"同节点时间不一致 {video_id} {node}")
        codes.append(code)
    if not nodes:
        raise ValueError("没有可排程的量规项目")
    rows = []
    last, number = None, 0
    for node, (times, codes) in sorted(nodes.items(), key=lambda item: max(item[1][0], default=math.inf)):
        cutoff = max(times) if times else None
        if not rows or cutoff != last:
            number += 1
        last = cutoff
        stamp = "END" if cutoff is None else str(int(cutoff)) if cutoff.is_integer() else str(cutoff)
        rows.append((number, node, stamp, ", ".join(codes)))
    return rows


def write_schedule(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(HEADER)
        writer.writerows(rows)


def load_schedule(path, index):
    """Each code must occur exactly once in its rubric node, including END items."""
    rounds, seen, nodes = [], set(), set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        if tuple(next(reader, ())) != HEADER:
            raise ValueError(f"输入时间表只允许四列 {HEADER}")
        for number, node, stamp, raw in reader:
            cutoff = None if stamp == "END" else seconds(stamp)
            codes = tuple(code.strip() for code in raw.split(","))
            if node in nodes:
                raise ValueError(f"节点重复 {node}")
            nodes.add(node)
            for code in codes:
                if code in seen or code not in index or index[code][1] != node:
                    raise ValueError(f"量规项重复、未知或节点错误 {node} {code}")
                seen.add(code)
            if rounds and rounds[-1].cutoff == cutoff:
                codes = rounds.pop().codes + codes
            if rounds and (rounds[-1].cutoff is None or (cutoff is not None and cutoff < rounds[-1].cutoff)):
                raise ValueError("时间需递增，END 只能出现在最后一轮")
            if number != str(len(rounds) + 1):
                raise ValueError("轮次从 1 连续编号，同一截止时间须共用轮次")
            rounds.append(Round(int(number), cutoff, codes))
    if not rounds or seen != set(index):
        raise ValueError(f"量规项未完整覆盖 {sorted(set(index) - seen)}")
    return rounds


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从单视频 GT CSV 生成四列时间表，不导出教师答案")
    parser.add_argument("--gt-csv", required=True, type=Path)
    parser.add_argument("--video-id", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    with args.gt_csv.open(encoding="utf-8-sig", newline="") as source:
        rows = build_rows(csv.DictReader(source), args.video_id)
    write_schedule(args.output_dir / (args.video_id + ".csv"), rows)
