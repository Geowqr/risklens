"""Offline reporting. Missing verdicts are never counted as passes."""
from statistics import mean
import json
import argparse
from .judge_runner import run_directory
from .judge_models import WEIGHTS

GROUPS = {"rag":"知识问答","board":"看板分析","chart":"绘图","report":"报告改写",
          "follow":"多轮追问","metric":"单值指标","guard":"确认边界"}
DIMENSIONS = dict(zip(WEIGHTS,["任务完成","工具使用","事实一致","业务逻辑","知识引用","表达质量"]))


def summarize(rows):
    valid = [r for r in rows if "result" in r]
    live = [r for r in valid if not r["case"].startswith("control")]
    controls = [r for r in valid if r["case"].startswith("control")]
    def stats(items):
        return (f'{len(items)} | {sum(r["result"]["passed"] for r in items)} | '
                f'{mean(r["result"]["score"] for r in items):.2f}') if items else "0 | 0 | —"

    lines = ["# RiskLens 3.11.0 · DeepSeek 独立评测", "",
             "完整套件使用 simulate() 生成 54,600 条合成合同月记录。40 个在线 Agent 场景和 10 条人工构造的对照回答分别统计。"
             "裁判使用同一模型的独立请求，不接收预设好坏标签。","",
             f"取得 {len(valid)} 份有效评分。已保存但未评分的记录 {len(rows)-len(valid)} 份，未计入下表。"
             f" 本地兜底回答 {sum(bool(r.get('fallback')) for r in live)} 条。","",
             "| 场景 | 有效评分数 | 通过数 | 均分 / 100 |","|---|---:|---:|---:|"]
    for key,label in GROUPS.items():
        lines.append(f'| {label} | {stats([r for r in live if r["case"].startswith(key)])} |')
    lines.extend([f"| 合计 | {stats(live)} |","",
                  f"通过率 {sum(r['result']['passed'] for r in live)/len(live):.1%}。" if live else "",
                  "总分按适用维度重新归一化。80 分及以上、无 high 问题且通过程序校验才算通过。"
                  "表中评分针对最终交付结果，部分工具证据有截断。","",
                  "| 维度 | 权重 | 适用数 | 均分 / 4 |","|---|---:|---:|---:|"])
    for k,w in WEIGHTS.items():
        vals = [r["result"]["scores"][k] for r in live if r["result"]["scores"][k] is not None]
        if vals:
            lines.append(f"| {DIMENSIONS[k]} | {w}% | {len(vals)} | {mean(vals):.2f} |")
    lines += ["","## 对照题 · 不计入 Agent 通过率",""]
    for tag,title in [("bad","错误回答被拦截"),("good","合理回答被接受")]:
        batch=[r for r in controls if r["case"].endswith(tag)]
        n=sum(r["result"]["passed"] == (tag=="good") for r in batch)
        lines.append(f"- {title} {n}/{len(batch)}")
    lines += ["","## API 返回的用量","","| 阶段 | 返回次数 | 输入 Token | 输出 Token |","|---|---:|---:|---:|"]
    calls=[u for r in rows for u in r["usage"]]
    for phase in ("agent","judge"):
        part=[u for u in calls if u["phase"]==phase]
        lines.append(f'| {phase} | {len(part)} | {sum(u["input"] or 0 for u in part)} | {sum(u["output"] or 0 for u in part)} |')
    total = sum((u["input"] or 0)+(u["output"] or 0) for u in calls)
    lines += ["",f"共 {len(calls)} 次响应，{total:,} Token。模型标识 "+"、".join(sorted({u["model"] for u in calls}))+
              f"。含格式校验重试，缺少用量的响应 {sum(u['input'] is None for u in calls)} 个，未返回的网络请求无从计量。", "",
              "## 逐题复核",""]
    for r in sorted(rows,key=lambda x:(not x["case"].startswith("control"), x.get("result",{}).get("passed",False),x["case"])):
        if "result" not in r:
            lines.append(f'- {r["case"]} 未评分 {r.get("error","待完成")}')
            continue
        v,p=r["result"],r["packet"]
        lines += [f'### {r["case"]} · {v["score"]} 分 · '+("通过" if v["passed"] else "未通过"),"",
                  "**问题** "+p["question"], ""]
        if p.get("history"):
            lines += ["前文 "+str(p["history"]),""]
        if r["case"].startswith("control"):
            lines += ["**证据** "+p["reference"],""]
        if r.get("traces"):
            lines += ["工具顺序 "+" → ".join(t["tool"] for t in r["traces"]),""]
        answer=p["answer"]
        if p.get("actual_comments") or p.get("actual_chart"):
            answer+="\n"+str(p.get("actual_comments") or p.get("actual_chart"))
        lines += ["> "+answer.replace("\n","\n> "),"","**裁判意见** "+v["summary"],""]
        for failure in v["failures"]:
            lines.append("- 程序校验未通过 · "+failure)
        for issue in v["issues"]:
            lines.append(f'- {issue["severity"]} · {issue["quote"]} · {issue["reason"]}')
        lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", default="default")
    directory = run_directory(parser.parse_args().run_id)
    rows=[json.loads(p.read_text(encoding="utf8")) for p in sorted(directory.glob("*.json"))]
    if not rows:
        raise SystemExit("未找到评测记录")
    report=summarize(rows)
    (directory/"report.md").write_text(report,encoding="utf8")
    print(report.split("## 逐题复核")[0])


if __name__=="__main__":
    main()
