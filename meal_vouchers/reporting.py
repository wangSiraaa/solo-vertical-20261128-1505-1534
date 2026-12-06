"""报告输出：JSON 落盘与中文 Markdown 讲解稿。"""

from __future__ import annotations

import json
import os
from typing import Any


def write_json(path: str, payload: Any) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2, default=str)
    return path


def _json_dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, default=str)


def render_transcript(report: dict[str, Any]) -> str:
    """把 demo 报告渲染成可直接阅读的中文办理记录。"""
    lines: list[str] = []
    add = lines.append

    add("# 社区餐券换面额 · 转换窗口与公益店办理实录\n")
    add(f"生成时钟（脚本固定）：{report.get('clock', '')}\n")

    add("## 一、规则总览\n")
    for rule in report.get("rules", []):
        add(f"- {rule}")
    add("")

    for section in report.get("sections", []):
        add(f"## {section['title']}\n")
        for para in section.get("paragraphs", []):
            add(para + "\n")
        for table in section.get("tables", []):
            add(table.get("caption", "") + "\n")
            add("| " + " | ".join(table["headers"]) + " |")
            add("| " + " | ".join(["---"] * len(table["headers"])) + " |")
            for row in table["rows"]:
                add("| " + " | ".join(str(c) for c in row) + " |")
            add("")
        for block in section.get("blocks", []):
            add(f"**{block.get('heading', '')}**\n")
            add("```json")
            add(_json_dumps(block.get("data", {})))
            add("```\n")

    add("## 附：结论\n")
    for concl in report.get("conclusions", []):
        add(f"- {concl}")
    add("")
    return "\n".join(lines)
