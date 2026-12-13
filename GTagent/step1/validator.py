import csv
import json
import math
from collections import Counter
from pathlib import Path

from runbench.export_graph_views import node_ref, render_views

from .feishu import check_graph, read_sheet


TEMPLATE = Path(__file__).parent / "templates" / "node_timeline.csv"
COLUMNS = TEMPLATE.read_text(encoding="utf-8-sig").strip().split(",")
SEGMENT_FIELDS = {"node_id", "start_s", "end_s", "observation", "boundary_evidence", "evidence_status"}


def check_table(label, actual, expected):
    if len(actual) != len(expected):
        raise ValueError(f"{label} 行数不符（含表头）：实际 {len(actual)}，预期 {len(expected)}")
    for index, (row, reference) in enumerate(zip(actual, expected), 1):
        if row != reference:
            raise ValueError(f"{label} 第 {index} 行与任务图不一致：{row} ≠ {reference}")


def check_inputs(root, config):
    sources = config["inputs"]
    graph_path = root / sources["graph"]["file"]
    graph = json.loads(graph_path.read_text(encoding="utf-8-sig"))
    experiment = config["experiment_id"]
    if graph["experiment_id"] != experiment:
        raise ValueError("任务图与实验编号不符")
    report = {"graph": check_graph(sources["graph"], graph)}
    views = render_views(graph_path)
    for name in ("prerequisites", "step_rubric", "glossary"):
        columns, records = views[name]
        expected = [columns] + [[record[key] for key in columns] for record in records]
        source = sources[name]
        with (root / source["file"]).open(encoding="utf-8-sig", newline="") as stream:
            check_table(source["file"], list(csv.reader(stream)), expected)
        remote, info = read_sheet(source["url"], experiment)
        if name == "glossary" and remote and remote[0] == columns:
            index = columns.index("step_ids")
            aliases = {}
            for row in remote[1:]:
                if row[index] == "全程":
                    continue
                refs = row[index].split()
                normalized = [node_ref(ref) for ref in refs]
                aliases.update({old: new for old, new in zip(refs, normalized) if old != new})
                row[index] = " ".join(normalized)
            if aliases:
                info["read_only_aliases"] = aliases
        check_table(f"飞书 {name}", remote, expected)
        report[name] = {**info, "file": source["file"], "data_rows": len(records)}

    nodes = {node["id"]: {"name": node["name"], "description": node["description"], "actions": {}}
             for node in graph["nodes"]}
    for row in views["prerequisites"][1]:
        nodes[row["step_id"]]["predecessors"] = list(filter(None, row["predecessor_ids"].split(",")))
    for row in views["step_rubric"][1]:
        node = nodes[row["step_id"]]
        if node.setdefault("phase_id", row["phase_id"]) != row["phase_id"]:
            raise ValueError(f"节点 {row['step_id']} 对应多个阶段")
        node["actions"][row["action_id"]] = row["action_requirement"]
    report["step_rubric"]["actions"] = sum(len(node["actions"]) for node in nodes.values())
    return report, {"experiment": graph["name"], "nodes": nodes, "glossary": views["glossary"][1]}


def validate_segments(result, nodes, duration):
    if not isinstance(result, dict) or set(result) != {"segments"} or not isinstance(result["segments"], list):
        raise ValueError("模型应返回仅含 segments 数组的 JSON 对象")
    seen = set()
    for item in result["segments"]:
        if not isinstance(item, dict) or set(item) != SEGMENT_FIELDS:
            raise ValueError("片段字段不符合约定")
        node_id = item["node_id"]
        if not isinstance(node_id, str) or node_id not in nodes:
            raise ValueError(f"未知节点：{node_id}")
        start, end = item["start_s"], item["end_s"]
        if (not all(type(value) in (int, float) and math.isfinite(value) for value in (start, end))
                or not 0 <= start < end <= duration):
            raise ValueError(f"{node_id} 时间越界或顺序错误：{start}–{end}")
        if (node_id, start, end) in seen:
            raise ValueError(f"{node_id} 片段重复：{start}–{end}")
        seen.add((node_id, start, end))
        if item["evidence_status"] not in ("clear", "partial", "unclear"):
            raise ValueError(f"{node_id} 证据状态无效")
        for field in ("observation", "boundary_evidence"):
            value = item[field]
            if not isinstance(value, str) or not value.strip() or value.lstrip().startswith(("=", "+", "-", "@")):
                raise ValueError(f"{node_id} 的 {field} 应为非空纯文本")
    return sorted(result["segments"], key=lambda item: (item["start_s"], item["end_s"]))


def export_csv(path, video_id, nodes, duration, result):
    segments = validate_segments(result, nodes, duration)
    if not segments:
        raise ValueError("未得到有效片段，请人工复核，不生成正式 CSV")
    counts = Counter()
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for index, item in enumerate(segments, 1):
            node_id = item["node_id"]
            counts[node_id] += 1
            writer.writerow({**item, "video_id": video_id, "segment_id": f"SEG_{index:03d}",
                             "phase_id": nodes[node_id]["phase_id"], "node_name": nodes[node_id]["name"],
                             "occurrence_index": counts[node_id]})
