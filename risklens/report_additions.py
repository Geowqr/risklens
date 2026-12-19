"""Add verified definitions and plots to the active report, without model-generated numbers."""
import re
from html import escape

import pandas as pd


def requested(text):
    """Recognize an explicit addition by action and object, independent of filler words."""
    q = re.sub(r"\s+", "", text).strip("。！!")
    if re.search(r"[?？吗呢“”‘’「」]|不|别|无需|勿|禁止|取消|撤销|删除|移除|去掉|替换|假如|假设|如果|能否|可否|是否|如何|怎么|为何|为什么|哪些|什么|失败|报错|出错|没|建议|举例|示例|解释|改写|扩写|精简|看板|评分卡|聊天|对话|仅展示|只看|只展示|除了|排除", q):
        return set()
    if re.search(r"能不能|可不可以|可行|有必要|应不应该|有没有|原因|教程|方法|告诉我|只想|例如|引用|拒绝|暂缓|报表外|[「」《》\"']|只在.*展示", q):
        return set()
    if not re.search(r"补充|补上|增补|补齐|补全|加(?!权|总|法|减)|插入|配上|配图|绘制|画|绘图|制图|生成|做图|可视化|补(?=公式|图)", q):
        return set()
    kinds = set()
    if re.search(r"公式|算式|计算表达式", q):
        kinds.add("formula")
    if re.search(r"图表|统计图|柱状图|条形图|配图|画图|绘图|做图|制图|可视化|(?:画|绘制|加|补)(?:个|一张|几张|一些)?图", q):
        kinds.add("chart")
    return kinds


def chapter_ids(question, sections):
    """An explicit scope must never silently broaden into an all-chapter edit."""
    q = re.sub(r"\s+", "", question)
    numerals = "一二三四五六七八九十"
    q = re.sub(r"[一二三四五六七八九十]+(?=[章、至到和及])",
               lambda m: str(numerals.index(m[0])+1) if len(m[0]) == 1 else "0", q)
    q = re.sub(r"(?<=\d)章([至到-])第?(?=\d)", r"\1", q)
    ids = set()
    for group in re.findall(r"第?([0-9]{1,2}(?:[、,，和及至到-][0-9]{1,2})*)章", q):
        for item in re.split(r"[、,，和及]", group):
            bounds = [int(n) for n in re.split(r"[至到-]", item)]
            ids.update(f"R{i:02}" for i in range(bounds[0], bounds[-1]+1))
            if bounds[0] > bounds[-1]:
                return {"invalid"}
    if ids:
        return ids
    aliases = {"04": ("滚动率", "恢复正常率", "迁移率"), "07": ("vintage", "放款批次")}
    for title, _, _ in sections:
        if title[3:] in q or any(word in q.lower() for word in aliases.get(title[:2], ())):
            ids.add("R"+title[:2])
    return ids


def formulas(key, body, table):
    if key == "R01" and "DPD30+" in body:
        return "DPD30+ 账户占比 = 月末逾期至少 30 天的合同数 ÷ 当月有效 DPD 合同数 × 100%"
    if key == "R06" and "承诺率" in body:
        return "已分案合同承诺率 = 已承诺的分案合同数 ÷ 承诺状态可识别的分案合同数 × 100%"
    if table is None or table.empty:
        return ""
    if key == "R02":
        return "月末未偿本金 = 当月各合同有效未偿本金之和" if "未偿本金" in table else "月末合同数 = 当月快照中的合同数"
    if key == "R03":
        result = ["账户占比 = 达到逾期阈值的合同数 ÷ 当月有效 DPD 合同数 × 100%",
                  "逾期账户率按至少 1 天计算，DPD30+、DPD60+、DPD90+ 分别按至少 30、60、90 天计算。"]
        if any("本金" in c for c in table):
            result.append("本金占比 = 达到阈值的未偿本金之和 ÷ 全部未偿本金之和 × 100%（两项均只计 DPD 和本金有效的合同）")
        return "\n".join(result)
    if key == "R04":
        return ("月末阶段占比 = 该档月末合同数 ÷ 月末有效 DPD 合同数 × 100%\n"
                "滚动率 = 从该档转入紧邻下一档的合同数 ÷ 期初该档可配对合同数 × 100%\n"
                "恢复正常率 = 从该逾期档转回 M0 的合同数 ÷ 期初该档可配对合同数 × 100%")
    if key == "R05" and "DPD30+合同数" in table:
        return "组内 DPD30+ 账户占比 = 组内 DPD30+ 合同数 ÷ 组内有效 DPD 合同数 × 100%"
    if key == "R07":
        return "Vintage 累计逾期率 = 该批次截至指定 MOB 曾在月末逾期至少 30 天的去重合同数 ÷ 该批次放款月已观测合同数 × 100%"
    if key == "R08":
        return "风险贡献占比 = 该组 DPD30+ 合同数 ÷ 当月全部 DPD30+ 合同数 × 100%"
    if key == "R10":
        return "字段缺失条数 = 分析范围内该字段为空的合同月快照数"
    return ""


def chart(key, table):
    if table is None or table.empty:
        return None
    x, y = {
        "R02": ("观察月", "合同数"), "R03": ("观察月", "DPD30+账户占比"),
        "R04": ("阶段", "月末占比"), "R05": ("分组", "DPD30+账户占比"),
        "R06": ("委外机构", "分案合同数"), "R07": ("放款批次", "MOB1"),
        "R08": ("分组", "风险贡献占比"), "R10": ("字段", "缺失条数"),
    }.get(key, (None, None))
    if x not in table or y not in table:
        return None
    labels = table[x].astype(str)
    if "维度" in table:
        labels = table["维度"].astype(str) + " · " + labels
    percent = y.endswith("占比") or y.startswith("MOB")
    values = pd.to_numeric(table[y].astype(str).str.rstrip("%"), errors="coerce")
    data = pd.DataFrame({"类别": labels, "数值": values}).dropna()
    if data.empty:
        return None
    title = "各放款批次 MOB1 累计逾期率" if key == "R07" else x + " · " + y
    if len(data) > 10 and x not in ("观察月", "放款批次"):
        data = data.nlargest(10, "数值")
        title += "（最高 10 项）"
    return title, "%" if percent else "份", data.reset_index(drop=True)


def html_chart(plot):
    title, unit, data = plot
    peak = max(data["数值"].max(), 1e-9)
    rows = []
    for name, value in data.itertuples(index=False, name=None):
        label = f"{value:.2f}%" if unit == "%" else f"{value:,.0f} 份"
        rows.append(f'<div style="display:grid;grid-template-columns:32% 1fr 6em;align-items:center;gap:10px">'
                    f'<span style="overflow-wrap:anywhere">{escape(name)}</span>'
                    f'<span style="background:#eef2fa;border-radius:5px"><i style="display:block;height:12px;'
                    f'border-radius:5px;background:#5065bf;width:{100*value/peak:.3f}%"></i></span>'
                    f'<span style="text-align:right">{label}</span></div>')
    return ('<figure style="margin:1em 0;break-inside:avoid;print-color-adjust:exact">'
            f'<figcaption><strong>{escape(title)}</strong></figcaption>' + "".join(rows) + "</figure>")


def enhance(report, question, kinds):
    from .report_edit import rebuild
    selected = chapter_ids(question, report["sections"])
    features = dict(report.get("features", {}))
    changed = []
    for title, body, table in report.get("base_sections", report["sections"]):
        key = "R" + title[:2]
        if selected and key not in selected:
            continue
        old = set(features.get(key, []))
        new = old.copy()
        if "formula" in kinds and formulas(key, body, table):
            new.add("formula")
        if "chart" in kinds and chart(key, table) is not None:
            new.add("chart")
        if new != old:
            changed.append(key)
            features[key] = sorted(new)
    if not changed:
        return {"text": "所选章节已包含相应内容或缺少适用数据，报告保持不变。", "traces": []}
    comments = report.get("comments", {})
    updated = rebuild({**report, "features": features}, comments)
    updated.pop("previous_charts", None)
    updated.update(previous_comments=comments, previous_features=report.get("features", {}), edited_ids=changed)
    names = "和".join(label for kind, label in [("formula","计算公式"), ("chart","统计图")]
                     if any(kind in features[k] and kind not in report.get("features", {}).get(k, []) for k in changed))
    return {"text": f"已在第 {'、'.join(k[1:] for k in changed)} 章补充{names}，预览与 HTML 已同步。原解读和表格已保留。",
            "updated_report": updated, "traces": []}
