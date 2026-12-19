"""Offline funnel regression probes. Only the routing decision is measured."""
from collections import Counter
from time import perf_counter

from risklens.router import route


CASES = {
    "rule": {
        "GENERAL_CHAT": ["您好！", "你是谁？"],
        "shape": ["这份宽表有几列？", "文件里总共有多少行"],
        "format": ["报表日期的格式是什么", "当前年龄是什么类型"],
        "missing": ["渠道有多少空值？"],
        "distinct": ["产品有多少种不同的值？"],
        "KNOWLEDGE_QUERY": ["滚动率的分子是什么？", "什么是 DPD60+？"],
        "FIELD_CORRECTION": ["把费用改为本金", "将当前年龄修正为32"],
        "DASHBOARD_FILTER": ["看板只看最近两个月", "重置筛选"],
        "DATA_ANALYSIS": ["请查询最新月客户数"],
        "report": ["请生成贷后风控分析报告"],
        "card": ["请制作贷后评分卡"],
        "CLARIFY": ["把所有客户记录删除", "请直接批准数据", "帮我清空本次数据"],
    },
    "vector": {
        "shape": ["这次的样本量大概有多大", "导入的这张表规模如何呢"],
        "format": ["报表日期是按月写还是按天写的", "这栏存的是文字还是数字呀"],
        "missing": ["当前年龄这项填齐了吗", "渠道里还有几笔未填写", "合同号里面有多少笔没有填"],
        "distinct": ["渠道的取值有几种啊", "产品忽略重复后有几种取值"],
        "KNOWLEDGE_QUERY": ["用通俗的话讲讲逾期率", "能给我解释下 DPD30+ 吗"],
        "GENERAL_CHAT": ["你能帮忙干点啥呀"],
        "DASHBOARD_FILTER": ["只展示华南地区", "把看板锁定在华北"],
        "DATA_ANALYSIS": ["比一比各渠道的逾期表现", "最近几个月整体风险走势怎么样"],
        "report": ["给我撰写一份贷后分析报告"],
        "card": ["请帮忙搭一张行为评分卡"],
    },
    "model": {
        "CLARIFY": [
            "接着上一个弄吧", "还是刚刚说的那个", "把那块处理一下", "同上", "那一项呢",
            "这列该改为日期吗？", "这是月初还是月末的？", "报表日期的格式和有没有空值都告诉我",
            "先看逾期趋势然后生成分析报告", "分别生成贷后报告和C卡", "这列考虑一下要不要改成数值",
            "按上次的意思调整下", "查一下空值，顺便解释滚动率",
        ]
    },
}


def evaluate():
    calls = []

    def mock_model(*args, **kwargs):
        calls.append(1)
        return {"intent": "CLARIFY"}

    counts, mismatches = Counter(), []
    start = perf_counter()
    for layer, groups in CASES.items():
        for expected, questions in groups.items():
            for question in questions:
                diagnostics = {}
                result, origin = route(question, stage="DASHBOARD_READY",
                                       columns=["合同号","报表日期","渠道","产品","当前年龄"],
                                       request=mock_model, diagnostics=diagnostics)
                actual = result.operation or result.skill or result.intent
                counts[origin] += 1
                if (layer, expected) != (origin, actual):
                    mismatches.append((question, layer, expected, origin, actual, diagnostics))
    return counts, mismatches, len(calls), perf_counter()-start


if __name__ == "__main__":
    counts, mismatches, calls, elapsed = evaluate()
    print(f"共 {sum(counts.values())} 例，规则 {counts['rule']}，向量 {counts['vector']}，模拟模型调用 {calls}，"
          f"与预期不符 {len(mismatches)}，用时 {elapsed:.3f} 秒。")
    for item in mismatches:
        print(*item)
