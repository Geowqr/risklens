"""Run only on built-in synthetic data. Each case has its own checkpoint."""
import argparse
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import time
from risklens import __version__
from .judge import Client, decision
from .judge_prompts import VERSION
from .judge_controls import controls

ROOT = Path(__file__).resolve().parents[1] / "runtime" / f"judge-{__version__}-{VERSION}"


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
    tmp.replace(path)


def run_directory(run_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", run_id):
        raise ValueError("批次名仅允许英文、数字、下划线或连字符")
    return ROOT if run_id == "default" else ROOT / run_id


def run(item, directory=None):
    directory = directory or ROOT
    name, build = item
    path = directory / (name+".json")
    row = json.loads(path.read_text(encoding="utf8")) if path.exists() else dict(
        case=name, version=__version__, rubric=VERSION, usage=[])
    if "result" in row:
        return
    client = Client(name)
    client.usage = row["usage"]
    start = time.monotonic()
    row.pop("error", None)
    try:
        if "packet" not in row:
            if callable(build):
                row.update(build(client))
            else:
                row.update(packet=build, failures=[])
            save(path, row)
        verdict = client.grade(row["packet"])
        row["result"] = decision(verdict, row["failures"])
    except Exception as exc:
        row["error"] = type(exc).__name__
    row["seconds"] = round(time.monotonic()-start, 2)
    save(path,row)
    print(name, row.get("error",row.get("result",{}).get("score")),flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--group", choices=["controls","agent","all"],default="all")
    parser.add_argument("--limit",type=int)
    parser.add_argument("--run-id", default="default")
    args = parser.parse_args()
    directory = run_directory(args.run_id)
    directory.mkdir(parents=True,exist_ok=True)
    items = list(controls()) if args.group != "agent" else []
    if args.group != "controls":
        from .judge_cases import cases
        items.extend(cases())
    items = items[:args.limit]
    with ThreadPoolExecutor(max_workers=3) as workers:
        list(workers.map(lambda item: run(item, directory), items))
    if any("result" not in json.loads((directory/(name+".json")).read_text(encoding="utf8"))
           for name,_ in items):
        raise SystemExit("部分任务未评分，修复后用相同批次续跑。")


if __name__ == "__main__":
    main()
