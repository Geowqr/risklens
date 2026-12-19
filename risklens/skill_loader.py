"""Load trusted, packaged Agent Skills. No path comes from a prompt or upload."""
from functools import lru_cache
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1] / "skills"
# Stable application keys also bind each document to its existing Python engine.
PACKAGES = {"report": "risk-report", "card": "credit-scorecard", "chart": "statistical-chart"}


def _path(key):
    if key not in PACKAGES:
        raise ValueError("未注册的技能。")
    path = ROOT / PACKAGES[key] / "SKILL.md"
    if not path.is_file() or path.resolve() != path or path.stat().st_size > 32768:
        raise ValueError(f"技能文件缺失、过大或路径异常：{PACKAGES[key]}")
    return path


def _header(stream, key):
    if stream.readline().strip() != "---":
        raise ValueError("技能缺少 YAML 文件头。")
    lines = []
    for line in stream:
        if line.strip() == "---":
            break
        lines.append(line)
    else:
        raise ValueError("技能文件头未闭合。")
    try:
        data = yaml.safe_load("".join(lines))
        name, description, title = data["name"], data["description"], data["metadata"]["title"]
    except (yaml.YAMLError, KeyError, TypeError) as exc:
        raise ValueError("技能元数据无效。") from exc
    if name != PACKAGES[key] or not all(isinstance(v, str) and v.strip() for v in (description, title)):
        raise ValueError("技能名称、描述或标题无效。")
    return {"name": name, "description": description, "title": title}


def catalog():
    result = {}
    for key in PACKAGES:
        with _path(key).open(encoding="utf-8-sig") as stream:
            result[key] = _header(stream, key)
    return result


@lru_cache(maxsize=12)
def _instructions(key, path, modified):
    with path.open(encoding="utf-8-sig") as stream:
        meta = _header(stream, key)
        body = stream.read().strip()
    if not body:
        raise ValueError("技能正文为空。")
    return f"\n\n当前技能 {meta['name']} · {meta['description']}\n{body}\n"


def instructions(key):
    path = _path(key)
    return _instructions(key, path, path.stat().st_mtime_ns)
