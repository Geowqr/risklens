"""Offline search over a finite set of prompt routing rules, never user-supplied code."""
import secrets
from .console import schema, check, put, read, QuotaError

# Each task has positive examples, a counterexample and a held-out pair.
RULES = {
    "指标口径": (
        "涉及比例时先核对指标字典、统计对象和分母，区分账户与余额口径。未明确口径时先澄清，缺少证据不报数。",
        ("逾期率","账户占比","余额占比","DPD30+"),
        ("比较逾期率","核对账户占比","分析余额占比","计算DPD30+"),"解释数据清洗",
        ("分产品的账户占比是多少","什么是合同编号")),
    "工具调用": (
        "涉及本批数据的数值计算时先调用适用工具，只引用实际返回的证据。工具不可用时说明限制。",
        ("计算","统计","汇总"),("计算本月逾期","统计合同数","汇总本金"),"介绍工具",
        ("帮我统计本批合同","解释账龄")),
    "前后矛盾": (
        "对照前后回答的观察日期、样本范围、口径和工具证据，明确差异来源。无法核实时请注明。",
        ("不一致","不一样","矛盾"),("两次不一致","为什么不一样","前后矛盾"),"打开看板",
        ("和上次不一样吗","帮我绘图")),
    "意图理解": (
        "用户在纠正意图时，先概括更正后的任务，仍有歧义时只追问必要信息。",
        ("理解错","不是这个意思","我指的是"),("你理解错了","不是这个意思","我指的是账户"),"生成报告",
        ("你又理解错了","查看文件"))
}


def matches(text, terms):
    return any(t.casefold() in text.casefold() for t in terms)


def hint(text, active):
    return "".join("\n"+rule[0] for topic,rule in RULES.items()
                   if matches(text,active.get(topic,[])))


def experiment(topic, current):
    prompt, vocab, positives, negative, holdout = RULES[topic]
    terms = list(current)
    rounds = []
    for step in range(4):
        failed = [s for s in positives if not matches(s,terms)]
        rounds.append({"轮次":step,"命中":len(positives)-len(failed),
                       "遗漏":"、".join(failed) or "无","触发词":"、".join(terms)})
        if not failed or step==3:
            break
        # Cover at most two misses per iteration. Break ties by vocabulary order.
        candidates = [t for t in vocab if t not in terms and any(t in case for case in failed)]
        if not candidates:
            break
        terms.extend(candidates[:2])
    passed = (terms!=current and all(matches(s,terms) for s in positives)
              and not matches(negative,terms) and matches(holdout[0],terms)
              and not matches(holdout[1],terms))
    return dict(topic=topic, before=current, after=terms, prompt=prompt, rounds=rounds,
                status="待审批" if passed else "无可用改进", id=secrets.token_hex(6))


def action(user, op, target):
    with user["ledger"].transaction() as sql:
        schema(sql)
        check(sql,user,op!="实验")
        history = read(sql,"versions",[])
        active = read(sql,"active",{})
        if op=="实验" and target in RULES:
            if any(v["topic"]==target and v["status"]=="待审批" for v in history):
                raise QuotaError("已有待审批版本，请先处理。")
            history.insert(0,experiment(target,active.get(target,[])))
        else:
            v = next((x for x in history if x["id"]==target),None)
            if not v or op not in ("批准","驳回","回滚") or v["status"]!=("已启用" if op=="回滚" else "待审批"):
                raise QuotaError("版本状态已变化。")
            topic = v["topic"]
            if op=="批准":
                fresh = experiment(topic,active.get(topic,[]))
                if fresh["status"]!="待审批" or any(v[k]!=fresh[k] for k in ("before","after","prompt")):
                    raise QuotaError("基线已变化，请重新实验。")
                active[topic]=v["after"]
            if op=="回滚":
                active[topic]=v["before"]
            v["status"]={"批准":"已启用","驳回":"已驳回","回滚":"已回滚"}[op]
            put(sql,"active",active)
        put(sql,"versions",[v for i,v in enumerate(history) if i<50 or v["status"] in ("待审批","已启用")])

