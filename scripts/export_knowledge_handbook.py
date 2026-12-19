"""Render the editable JSON knowledge into a readable handbook and retrieval examples."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from risklens.knowledge import retrieve
from risklens.knowledge_catalog import CATEGORIES, catalog


def main():
    docs, version = catalog()
    lines = ["# RiskLens 知识库内容手册", "", "本文件由七份 JSON 自动生成，包含六类知识，文件清单见 risklens/knowledge_catalog.py。",
             "修改知识请修改 JSON，再运行 python scripts/export_knowledge_handbook.py 更新这份手册。",
             "", f"知识指纹：`{version}`；共 {len(docs)} 条。项目口径的适用范围为当前 RiskLens 原型。", ""]
    for category, label in CATEGORIES.items():
        selected = [doc for doc in docs if doc["category"] == category]
        lines += [f"## {label}（{len(selected)} 条）", ""]
        for doc in selected:
            lines += [f"### {doc['title']}", "", f"编号：`{doc['id']}`；版本：{doc['version']}；生效日期：{doc['effective_date']}。", ""]
            for value in (doc["content"], doc["formula"], doc["handling"]):
                if value:
                    lines += [value, ""]
            if doc["fields"]:
                lines += ["相关字段：" + doc["fields"] + "。", ""]
            if doc["pages"]:
                lines += ["适用页面：" + "、".join(doc["pages"]) + "。", ""]
            lines += ["来源：" + doc["source"], "", "检索词：" + "、".join(doc["terms"]), ""]
    destination = ROOT / "docs" / "RAG知识库内容手册.md"
    destination.write_text("\n".join(lines), encoding="utf-8")
    questions = ["DPD30+本金占比的分母是什么？", "本金未收是什么字段？", "身份证号字段为何排除？",
                 "DPD缺失能填0吗？", "五页看板设计思路", "Vintage页面设计"]
    examples = {"knowledge_version": version, "mode": "本地知识检索，未调用生成模型",
                "examples": [{"question": q, "hits": retrieve(q)} for q in questions]}
    (ROOT / "knowledge_base" / "检索示例.json").write_text(json.dumps(examples, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Exported {len(docs)} records to {destination.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
