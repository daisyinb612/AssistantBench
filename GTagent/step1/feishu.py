"""Read-only access to the Step 1 Feishu documents and sheets."""

import json
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree


def lark(service, command, *args, cwd=None):
    result = subprocess.run(
        ["lark-cli", service, command, "--as", "user", *args],
        capture_output=True, text=True, cwd=cwd, timeout=90,
    )
    if result.returncode:
        raise ValueError(f"飞书 {command} 失败，请检查 lark-cli 登录状态、链接和读取权限")
    response = json.loads(result.stdout)
    if not response.get("ok"):
        raise ValueError(f"飞书 {command} 未成功")
    return response["data"]


def document(url):
    token = urlsplit(url).path.split("/")[-1]
    doc = lark("docs", "+fetch", "--doc", token)["document"]
    return ElementTree.fromstring(f'<root>{doc["content"]}</root>'), doc["revision_id"]


def check_graph(source, graph):
    root, revision = document(source["url"])
    filename = Path(source["file"]).name
    matches = [item for item in root.iter("source") if item.get("name") == filename]
    if len(matches) != 1:
        raise ValueError(f"01 文档应恰好包含一个 {filename} 附件")
    with tempfile.TemporaryDirectory() as temp:
        lark("docs", "+media-download", "--token", matches[0].attrib["token"],
             "--output", filename, cwd=temp)
        remote = json.loads((Path(temp) / filename).read_text(encoding="utf-8-sig"))
    if remote != graph:
        raise ValueError(f"01 飞书附件与本地 {filename} 不一致")
    return {**source, "revision": revision, "nodes": len(graph["nodes"]), "edges": len(graph["edges"])}


def column_name(number):
    name = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        name = chr(65 + remainder) + name
    return name


def read_sheet(url, tab, workbook=None):
    link = urlsplit(url)
    sheet_id, = parse_qs(link.query)["sheet"]
    base_url = link._replace(query="").geturl()
    info = lark("sheets", "+workbook-info", "--url", base_url)
    if workbook and info["title"] != workbook:
        raise ValueError(f"输出工作簿名称不符：{info['title']} ≠ {workbook}")
    sheet = next((sheet for sheet in info["sheets"] if sheet["sheet_id"] == sheet_id), None)
    if not sheet or sheet["sheet_name"] != tab:
        raise ValueError(f"{url} 对应的工作表不是 {tab}")
    height, width = sheet["row_count"], sheet["column_count"]
    area = f"A1:{column_name(width)}{height}"
    data = lark("sheets", "+cells-get", "--url", base_url, "--sheet-id", sheet_id,
                "--range", area, "--include", "value,formula")
    block, = data["ranges"]
    if (data["revision"] != info["revision"] or data["has_more"] or block["truncated"]
            or block["actual_range"] != area or block["row_indices"] != list(range(1, height + 1))
            or block["col_indices"] != [column_name(index) for index in range(1, width + 1)]
            or len(block["cells"]) != height or any(len(row) != width for row in block["cells"])):
        raise ValueError(f"{tab} 读取不完整或版本变动，不能确认 {area}")
    rows = []
    for cells in block["cells"]:
        if any(cell.get("formula") for cell in cells):
            raise ValueError(f"{tab} 存在公式，预期为静态数值或文本")
        rows.append([str(cell.get("value", "")) for cell in cells])
    while rows and not any(rows[-1]):
        rows.pop()
    used = max((index for row in rows for index, value in enumerate(row, 1) if value), default=0)
    metadata = {"url": url, "workbook": info["title"], "tab": tab, "sheet_id": sheet_id,
                "revision": data["revision"], "checked_range": area}
    return [row[:used] for row in rows], metadata


def check_output(output, url, tab, columns):
    rows, metadata = read_sheet(url, tab, output["workbook"])
    if not rows or rows[0] != columns:
        raise ValueError(f"{tab} 表头与 node_timeline.csv 不一致")
    if len(rows) != 1:
        raise ValueError(f"{tab} 已有数据，停止处理以免重复标注")
    doc, revision = document(output["fields_doc"])
    fields = ["".join(cell.itertext()).strip() for cell in doc.findall(".//tbody/tr/td[2]")]
    label = next(("".join(link.itertext()) for link in doc.iter("a") if link.get("href") == url), None)
    if fields != columns or label is None:
        raise ValueError("字段文档与目标工作表链接或表头不一致")
    return {**metadata, "columns": columns, "data_rows": 0,
            "fields_doc": output["fields_doc"], "fields_revision": revision, "fields_link_label": label}
