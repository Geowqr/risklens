"""Versioned local knowledge files. Uploaded records never enter this catalog."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / "knowledge_base"
FILES = ("metrics.json", "fields.json", "quality.json", "dashboards.json", "strategies.json", "cases.json", "supplement.json")
CATEGORIES = {"metric": "指标口径", "field": "字段字典", "quality": "数据质量规则", "dashboard": "五页看板设计规范", "strategy":"风控策略", "case":"分析案例"}


class KnowledgeRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    title: str = Field(min_length=1)
    category: Literal["metric", "field", "quality", "dashboard", "strategy", "case"]
    version: str = Field(min_length=1)
    status: Literal["active", "retired"] = "active"
    effective_date: str
    source: str = Field(min_length=1)
    pages: list[str] = Field(default_factory=list)
    fields: str = ""
    targets: list[str] = Field(default_factory=list)
    terms: list[str] = Field(min_length=1)
    content: str = ""
    formula: str = ""
    handling: str = ""
    source_positions: list[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_content(self):
        if not (self.content.strip() or self.formula.strip()):
            raise ValueError("知识条目必须有正文或公式")
        return self


@lru_cache(maxsize=2)
def _read_catalog(signature):
    records = []
    seen = set()
    digest = hashlib.sha256()
    for filename, _, _ in signature:
        content = (DIRECTORY / filename).read_bytes()
        digest.update(filename.encode())
        digest.update(content)
        for raw in json.loads(content):
            doc = KnowledgeRecord.model_validate(raw).model_dump()
            if doc["id"] in seen:
                raise ValueError("知识条目编号重复：" + doc["id"])
            seen.add(doc["id"])
            if doc["status"] != "active":
                continue
            doc["text"] = "。".join(part.rstrip("。") for part in
                (doc["content"], doc["formula"], doc["handling"],
                 "所需字段为" + doc["fields"] if doc["fields"] else "") if part)
            records.append(doc)
    return tuple(records), digest.hexdigest()[:12]


def catalog():
    signature = tuple((name, (DIRECTORY / name).stat().st_mtime_ns,
                       (DIRECTORY / name).stat().st_size) for name in FILES)
    return _read_catalog(signature)


def source_refs(docs):
    return [{key: doc[key] for key in ("id", "title", "category", "version", "source")} for doc in docs]
