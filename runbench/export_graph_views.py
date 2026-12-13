"""Export prerequisite tables, step rubrics and available glossaries from experiment graphs."""

import argparse
import csv
import json
import re
import shutil
import subprocess
import tempfile
from graphlib import TopologicalSorter
from pathlib import Path

GRAPH_DIR = Path(__file__).resolve().parents[1] / "input" / "graphs"
WORKBOOKS = {
    "prerequisites": ("WXgjwknrliaFuEkPV5hc46Kzn8g", {
        "phy_01": "4a1afd", "phy_02": "22lnNF", "chem_01": "tDNkpY", "chem_02": "5XIjTh",
    }),
    "step_rubric": ("TEgOwhro6isqBJkD74CcUwZonjb", {
        "phy_01": "239bee", "phy_02": "4Hrv8w", "chem_01": "fdOEda", "chem_02": "VgwlhL",
    }),
    "glossary": ("MqgAwmNhIi3N3oktqYvc5fVVnKd", {
        "phy_01": "464db8", "phy_02": "4erYhK", "chem_01": "k6gxHW", "chem_02": "EMG92a",
    }),
}
STEP_COLUMNS = ["记录类型", "步骤编号", "名称", "全部直接前置步骤", "说明"]
DEPENDENCY_COLUMNS = ["步骤编号", "步骤名称", "全部直接前置步骤"]
RUBRIC_COLUMNS = STEP_COLUMNS + [
    "阶段编号", "阶段名称", "动作编号", "动作要求", "错误编号", "错误类型", "来源", "标注备注"
]
FIELD_NAMES = {
    "记录类型": "record_type",
    "步骤编号": "step_id",
    "步骤名称": "step_name",
    "名称": "step_name",
    "全部直接前置步骤": "predecessor_ids",
    "说明": "description",
    "阶段编号": "phase_id",
    "阶段名称": "phase_name",
    "动作编号": "action_id",
    "动作要求": "action_requirement",
    "错误编号": "error_type_id",
    "错误类型": "error_type",
    "来源": "source",
    "标注备注": "annotation_note",
    "类别": "category",
    "术语": "term",
    "含义或器材用途": "definition",
    "操作与画面判读": "observation",
    "关联步骤": "step_ids",
}


def index_by_id(records):
    indexed = {record["id"]: record for record in records}
    if len(indexed) != len(records):
        raise ValueError("Duplicate IDs in the graph")
    return indexed


def apply_rubric(graph, rows):
    """Use rawrubric for action requirements and unique checks, retaining graph annotations."""
    phases = index_by_id(graph["phases"])
    nodes = index_by_id(graph["nodes"] + graph["global_constraints"])
    actions = index_by_id(graph["actions"])
    requirements, errors = {}, {}
    for action in actions.values():
        action["error_type_ids"] = []
    for row in rows:
        phase_id, phase_name = row["phase"].split(" ", 1)
        node_id, node_name = row["node"].split(" ", 1)
        action_id, requirement = row["action"].split(" ", 1)
        action = actions[action_id]
        node = nodes[node_id]
        if (phase_name != phases[phase_id]["name"] or node_name != node["name"]
                or action["phase_id"] != phase_id or action_id not in node["action_ids"]
                or not requirement or requirements.setdefault(action_id, requirement) != requirement):
            raise ValueError(f"量规与任务图不一致：{row}")
        action["name"] = requirement
        text = row["error type"]
        if text.startswith("— "):
            action["annotation_note"] = text[2:]
            continue
        match = re.fullmatch(r"\[(errotype_[1-9]\d*)\] ([^〔〕]+)(?:〔([^〔〕]+)〕)?", text)
        if not match or match[1] in errors:
            raise ValueError(f"错误编号重复或格式不正确：{text}")
        error_id, label, source = match.groups()
        error = {"id": error_id, "label": label}
        if source:
            error["source_label"] = source
        errors[error_id] = error
        action["error_type_ids"].append(error_id)
    if requirements.keys() != actions.keys() or not errors.keys() >= index_by_id(graph["error_types"]).keys():
        raise ValueError(f"{graph['experiment_id']} 飞书量规缺少动作或检查项")
    graph["error_types"] = sorted(errors.values(), key=lambda item: int(item["id"].split("_")[1]))


def node_ref(value):
    """Normalize step references at the boundary of the prerequisite and glossary sheets."""
    if not re.fullmatch(r"[SN]0*[1-9]\d*", value):
        raise ValueError(f"步骤编号无效：{value}")
    return f"N{int(value[1:])}"


def apply_references(graph, view, rows):
    if view == "step_rubric":
        apply_rubric(graph, rows)
    elif view == "prerequisites":
        nodes = index_by_id(graph["nodes"])
        edges = []
        for row in rows:
            target = node_ref(row["step_id"])
            if nodes.pop(target)["name"] != row["step_name"]:
                raise ValueError(f"前置表与任务图步骤不一致：{target}")
            for source in row["predecessor_ids"].split(","):
                if source:
                    edges.append({"source": node_ref(source), "target": target})
        if nodes:
            raise ValueError(f"前置表缺少步骤：{list(nodes)}")
        graph["edges"] = edges
    elif view == "glossary":
        terms = []
        for row in rows:
            refs = row["step_ids"]
            if refs == "全程":
                row.update(scope="all_steps", step_ids=[])
            else:
                row["step_ids"] = [node_ref(value) for value in refs.split()]
            terms.append(row)
        if not terms:
            raise ValueError("术语表为空")
        graph["glossary"] = terms


def append_actions(rows, step, action_ids, actions, phases, errors):
    for aid in action_ids:
        action = actions[aid]
        phase = phases[action["phase_id"]]
        row = {
            **step,
            "阶段编号": phase["id"],
            "阶段名称": phase["name"],
            "动作编号": aid,
            "动作要求": action["name"],
            "标注备注": action.get("annotation_note", ""),
        }
        if not action["error_type_ids"]:
            rows.append(row)
        for eid in action["error_type_ids"]:
            error = errors[eid]
            rows.append({
                **row,
                "错误编号": f"[{eid}]",
                "错误类型": error["label"],
                "来源": error.get("source_label", ""),
            })


def render_views(path):
    graph = json.loads(path.read_text(encoding="utf-8"))
    if graph["dependency_rule"] != "all_predecessors_required":
        raise ValueError(f"Unsupported dependency rule in {path.name}")

    nodes = index_by_id(graph["nodes"])
    actions = index_by_id(graph["actions"])
    phases = index_by_id(graph["phases"])
    errors = index_by_id(graph["error_types"])
    predecessors = {step: [] for step in nodes}
    for edge in graph["edges"]:
        source, target = edge["source"], edge["target"]
        if source not in nodes or target not in nodes or source in predecessors[target]:
            raise ValueError(f"Invalid edge {source} -> {target} in {path.name}")
        predecessors[target].append(source)

    steps_only = graph.get("prerequisite_view") == "steps_only"
    table, rubric = [], []
    for sid in TopologicalSorter(predecessors).static_order():
        node = nodes[sid]
        step = {
            "记录类型": "步骤",
            "步骤编号": sid,
            "名称": node["name"],
            "全部直接前置步骤": ",".join(sorted(predecessors[sid])),
            "说明": node["description"],
        }
        if steps_only:
            table.append({
                "步骤编号": sid,
                "步骤名称": node["name"],
                "全部直接前置步骤": step["全部直接前置步骤"],
            })
        else:
            table.append(step)
        if steps_only:
            del step["全部直接前置步骤"]
        append_actions(rubric, step, node["action_ids"], actions, phases, errors)

    for constraint in graph["global_constraints"]:
        if constraint["scope"] != "all_steps":
            raise ValueError(f"Unsupported constraint scope in {path.name}")
        row = {"记录类型": "全程要求", "名称": constraint["name"], "说明": constraint["description"]}
        if "id" in constraint:
            row["步骤编号"] = constraint["id"]
        if not steps_only:
            table.append(row)
        append_actions(rubric, row, constraint["action_ids"], actions, phases, errors)

    for note in graph["notes"]:
        row = {
            "记录类型": "标注说明",
            "步骤编号": ",".join(note.get("step_ids", [])),
            "名称": note["title"],
            "说明": note["text"],
        }
        if not steps_only:
            table.append(row)
        rubric.append(row)
    columns = DEPENDENCY_COLUMNS if steps_only else STEP_COLUMNS
    rubric_columns = RUBRIC_COLUMNS
    if steps_only:
        rubric_columns = [
            "记录类型", "步骤编号", "阶段编号", "阶段名称", "动作编号",
            "动作要求", "错误编号", "错误类型", "标注备注",
        ]
    views = {"prerequisites": (columns, table), "step_rubric": (rubric_columns, rubric)}
    if "glossary" in graph:
        columns = ["类别", "术语", "含义或器材用途", "操作与画面判读", "关联步骤"]
        terms = []
        for entry in graph["glossary"]:
            steps = entry["step_ids"]
            if any(sid not in nodes for sid in steps):
                raise ValueError(f"Unknown glossary step in {path.name}: {steps}")
            scope = "全程" if entry.get("scope") == "all_steps" else " ".join(steps)
            terms.append({
                "类别": entry["category"],
                "术语": entry["term"],
                "含义或器材用途": entry["definition"],
                "操作与画面判读": entry["observation"],
                "关联步骤": scope,
            })
        views["glossary"] = columns, terms
    if steps_only:
        return {
            view: (
                [FIELD_NAMES[column] for column in columns],
                [{FIELD_NAMES[key]: row.get(key, "") for key in columns} for row in rows],
            )
            for view, (columns, rows) in views.items()
        }
    return views


def write_view(path, columns, rows, *, line_ending="\n"):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator=line_ending)
        writer.writeheader()
        writer.writerows(rows)


def export_graph_files(*, include_linked):
    for path in sorted(GRAPH_DIR.glob("*_graph.json")):
        experiment = path.stem.removesuffix("_graph")
        linked = experiment in WORKBOOKS["step_rubric"][1]
        if not include_linked and linked:
            continue
        with tempfile.TemporaryDirectory(dir=GRAPH_DIR) as temp:
            for suffix, (columns, rows) in render_views(path).items():
                output = Path(temp) / f"{experiment}_{suffix}.csv"
                write_view(output, columns, rows, line_ending="\n" if linked else "\r\n")
                output.replace(GRAPH_DIR / output.name)


def download_live_csv(view, experiment, directory):
    """Export one current Feishu tab to a private staging directory."""
    wiki, tabs = WORKBOOKS[view]
    tab_id = tabs[experiment]
    cli = shutil.which("lark-cli") or str(Path.home() / ".local/bin/lark-cli")
    suffix = "rubric" if view == "step_rubric" else view
    filename = f"{experiment}_{suffix}.csv"
    command = [
        cli, "sheets", "+workbook-export", "--as", "user",
        "--url", f"https://my.feishu.cn/wiki/{wiki}", "--sheet-id", tab_id,
        "--file-extension", "csv", "--output-path", filename,
    ]
    response = subprocess.run(command, cwd=directory, stdout=subprocess.PIPE, check=True)
    path = directory / filename
    if not json.loads(response.stdout).get("ok") or not path.is_file():
        raise RuntimeError(f"飞书导出未完成：{filename}")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    # Feishu includes trailing cells and rows that only have formatting.
    while rows and not any(rows[-1]):
        rows.pop()
    if not rows or not any(rows[0]):
        raise ValueError(f"飞书标签页缺少表头：{filename}")
    width = max(i for i, cell in enumerate(rows[0], 1) if cell)
    if any(any(row[width:]) for row in rows):
        raise ValueError(f"存在没有表头的数据列：{filename}")
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        for row in rows:
            writer.writerow(row[:width] + [""] * max(0, width - len(row)))
    return path


def stage_experiment(experiment, views, directory):
    """Build a checked snapshot for both online evaluation and local export."""
    graph_path = GRAPH_DIR / f"{experiment}_graph.json"
    graph = json.loads(graph_path.read_text(encoding="utf-8"))
    staged = {graph_path: directory / graph_path.name}
    for view in views:
        source = download_live_csv(view, experiment, directory)
        with source.open(encoding="utf-8-sig", newline="") as stream:
            apply_references(graph, view, csv.DictReader(stream))
        if view == "step_rubric":
            subject = "physics" if experiment.startswith("phy_") else "chemistry"
            staged[GRAPH_DIR.parent / "rubrics" / subject / source.name] = source
    staged[graph_path].write_text(json.dumps(graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    rendered = render_views(staged[graph_path])
    for view in views:
        output = directory / f"{experiment}_{view}.csv"
        write_view(output, *rendered[view])
        staged[GRAPH_DIR / output.name] = output
    return staged


def sync_feishu(views):
    """Publish only after all experiments pass validation."""
    with tempfile.TemporaryDirectory(dir=GRAPH_DIR) as temp:
        staged = {}
        for experiment in WORKBOOKS["step_rubric"][1]:
            staged.update(stage_experiment(experiment, views, Path(temp)))
        for target, source in staged.items():
            source.replace(target)
            print(target.name)


def main():
    parser = argparse.ArgumentParser(description="从飞书刷新四个实验的量规、任务图和 CSV，或从本地 JSON 导出。")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--view", choices=WORKBOOKS, help="只刷新指定的飞书表")
    mode.add_argument("--from-json", action="store_true", help="显式使用本地 JSON 重新生成 CSV")
    args = parser.parse_args()
    if args.from_json:
        export_graph_files(include_linked=True)
    else:
        sync_feishu([args.view] if args.view else WORKBOOKS)
        if not args.view:
            export_graph_files(include_linked=False)


if __name__ == "__main__":
    main()
