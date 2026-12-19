"""Interpretable contract-month collection scorecard using training-only WOE."""
import json
from pathlib import Path
import numpy as np
import pandas as pd

from .skill_report import stage_no, pct
from .skill_exports import workbook, html_report, word_report
from .score_apply import predict, cohort

TARGETS = ["恢复正常", "逾期恶化", "欠款回收"]
GROUPS = ["月末 M1", "月初 M1", "月初 M2", "M1 新进", "月末 M2", "全部逾期"]
METHODS = ["等频分箱", "决策树分箱", "卡方分箱"]
EXTRAS = ["Word 建模报告", "HTML 评估报告", "评分明细（含合同号）", "可复用评分脚本与参数"]


def samples(df, opts):
    if "closing_dpd" not in df:
        raise ValueError("缺少月末 DPD，无法定义逾期样本和表现。")
    group, target, h = opts["group"], opts["target"], opts["horizon"]
    if group.startswith("月初") and target == "欠款回收" and h != 1:
        raise ValueError("月初对应欠款回收仅支持当月表现，请选 1 个月。")
    if target == "欠款回收" and (h != 1 or not {"recovered_opening_overdue_amount","opening_overdue_amount"} <= set(df)):
        raise ValueError("回收目标需要月初逾期欠款和对应月初欠款回收金额，且表现期为 1 个月。")
    frame = df.sort_values(["account_id", "month"]).reset_index(drop=True)
    if "currency" in frame and frame.currency.nunique(dropna=False) > 1:
        raise ValueError("存在多种币种或部分币种缺失，请统一币种后建模。")
    x, base, use = cohort(frame, opts)
    account = frame.account_id
    dates = pd.PeriodIndex(frame.month, freq="M").asi8
    index = pd.MultiIndex.from_arrays([account, dates])
    if not index.is_unique:
        raise ValueError("合同月快照重复，请重新核对。")

    def offset(field, k):
        values = frame[field].copy()
        values.index = index
        return values.reindex(pd.MultiIndex.from_arrays([account, dates + k])).reset_index(drop=True)


    future = offset("closing_dpd", h)
    if target == "欠款回收":
        amount = offset("opening_overdue_amount", 1)
        cash = offset("recovered_opening_overdue_amount", 1)
        success = cash.gt(0).where(amount.gt(0) & cash.notna())
    elif target == "恢复正常":
        success = future.eq(0).where(future.ge(0))
    else:
        success = stage_no(future).gt(base).where(future.ge(0))

    obs = frame.loc[use, ["month", "account_id"]].copy()
    obs["target"] = success[use].astype("Float64")
    return obs, x.loc[use]


def split(obs, h):
    known = obs.dropna(subset=["target"])
    months = sorted(known.month.unique())
    if len(months) < 3:
        raise ValueError("成熟样本的观察月份不足 3 个。请补充连续快照或缩短观察窗口。")
    # Exclude observations whose outcome would still be unknown at the next split.
    start_test = months[-max(1, len(months)//5)]
    prior = [m for m in months if pd.Period(m, "M") + h <= pd.Period(start_test, "M")]
    if len(prior) < 2:
        raise ValueError("表现窗口过长，无法分开训练、验证和测试时间段。")
    start_val = prior[-max(1, len(prior)//4)]
    train_end = str(pd.Period(start_val, "M") - h)
    groups = {"训练": known[known.month.le(train_end)], "验证": known[known.month.isin(prior) & known.month.ge(start_val)],
              "测试": known[known.month.ge(start_test)]}
    for name, part in groups.items():
        if part.empty or part.target.value_counts().reindex([0, 1], fill_value=0).min() < (10 if name=="训练" else 2):
            raise ValueError(f"{name}期正负样本不足。训练期每类至少 10 条，验证和测试期每类至少 2 条。请扩大样本或更改客群。")
    return groups


def check(df, opts):
    obs, _ = samples(df, opts)
    groups = split(obs, opts["horizon"])
    counts = "、".join(f"{k} {len(v):,} 条" for k, v in groups.items())
    definition = {"恢复正常": "期末 DPD = 0", "逾期恶化": "期末进入更深账龄阶段", "欠款回收": "对应期初逾期欠款回收金额大于 0"}
    files = "、".join(["规则与评估 Excel", *opts.get("extras", EXTRAS)])
    return (f"{opts['group']} · {opts['target']}（{definition[opts['target']]}） · {opts['direction']}\n"
            f"生成文件 · {files}\n"
            f"观察 {opts['lookback']} 个月 · 表现 {opts['horizon']} 个月 · {opts['bins']} + WOE + LR\n"
            f"{counts}。另有 {obs.target.isna().sum()} 条缺少表现，不参与训练和评估。")


def cuts(values, y, method):
    """Continuous thresholds selected exclusively on training rows."""
    valid = np.isfinite(values)
    v, target = values[valid], y[valid]
    if len(np.unique(v)) < 2:
        return []
    edges = np.unique(np.quantile(v, np.linspace(0, 1, 6 if method == METHODS[0] else 21)[1:-1]))
    edges = edges[edges < v.max()].tolist()
    if method == METHODS[0]:
        return edges
    if method == METHODS[1]:
        # Greedy CART reduction in sample-weighted binary Gini impurity.
        splits = []
        for _ in range(4):
            best = 0
            choice = None
            for edge in edges:
                if edge in splits:
                    continue
                mask = np.searchsorted(splits, v) == np.searchsorted(splits, edge)
                l, r = target[mask & (v <= edge)], target[mask & (v > edge)]
                if min(len(l), len(r)) < max(5, .04*len(v)):
                    continue
                gain = 2*len(l)*len(r)/(len(l)+len(r))*(l.mean()-r.mean())**2
                if gain > best:
                    best, choice = gain, edge
            if choice is None:
                break
            splits = sorted([*splits, choice])
        return splits
    while len(edges) > 4:
        ids = np.searchsorted(edges, v)
        pos = np.bincount(ids, weights=target, minlength=len(edges)+1)
        neg = np.bincount(ids, minlength=len(edges)+1) - pos
        a, b, c, d = pos[:-1], neg[:-1], pos[1:], neg[1:]
        denom = (a+b)*(a+c)*(b+d)*(c+d)
        chi = (a*d-b*c)**2*(a+b+c+d)/np.maximum(denom, 1)
        edges.pop(int(chi.argmin()))
    return edges


def fit(x, y, opts):
    candidates = []
    for name in x:
        values = x[name].to_numpy(dtype=float, na_value=np.nan)
        edges = cuts(values, y, opts["bins"])
        n = len(edges)+2
        ids = np.where(np.isfinite(values), np.searchsorted(edges, values), n-1)
        count = np.bincount(ids, minlength=n)
        pos = np.bincount(ids, weights=y, minlength=n)
        a = (pos+.5)/(y.sum()+n*.5)
        b = (count-pos+.5)/(len(y)-y.sum()+n*.5)
        woe = np.where(count > 0, np.log(a/b), 0.)
        iv = float(np.dot(a-b, woe))
        if iv < .005 or np.std(woe[ids]) < 1e-8:
            continue
        candidates.append((iv, name, edges, woe, count, pos, woe[ids]))
    selected, cols = {}, []
    for iv, name, edges, woe, count, pos, encoded in sorted(candidates, reverse=True):
        if any(abs(np.corrcoef(encoded, col)[0,1]) > .9 for col in cols):
            continue
        if len(cols) >= max(1, int(min(y.sum(), len(y)-y.sum())//10)):
            break
        selected[name] = dict(iv=iv, cuts=edges, woe=woe.tolist(), count=count.tolist(), positive=pos.tolist())
        cols.append(encoded)
    if not cols:
        raise ValueError("训练期未找到可用的区分特征，请增加历史快照或切换观察窗口。")
    design = np.column_stack([np.ones(len(y)), *cols])
    beta = np.zeros(design.shape[1])
    reg = np.eye(len(beta))
    reg[0, 0] = 0
    for _ in range(80):
        p = 1/(1+np.exp(-np.clip(design @ beta, -35, 35)))
        hessian = (design.T * (p*(1-p))) @ design + reg
        step = np.linalg.solve(hessian, design.T @ (p-y) + reg @ beta)
        beta -= step
        if np.max(np.abs(step)) < 1e-7:
            break
    else:
        raise ValueError("逻辑回归未收敛，未发布评分卡。")
    for name, coefficient in zip(selected, beta[1:]):
        selected[name]["beta"] = float(coefficient)
    sign = -1 if opts["target"] == "逾期恶化" else 1
    if opts["direction"] == "高分高风险":
        sign *= -1
    return dict(options=opts, intercept=float(beta[0]), factor=float(sign*20/np.log(2)), variables=selected)


def evaluate(y, p, ref):
    # Group ties before computing the empirical ROC and KS.
    data = pd.DataFrame({"目标":y, "概率":p})
    freq = data.groupby("概率", sort=True).目标.agg(["sum","count"]).iloc[::-1]
    tpr = np.r_[0, freq["sum"].cumsum()/y.sum()]
    fpr = np.r_[0, (freq["count"]-freq["sum"]).cumsum()/(len(y)-y.sum())]
    edges = np.unique(np.quantile(ref, np.arange(.1, 1, .1)))
    def dist(values):
        bins = np.bincount(np.searchsorted(edges, values), minlength=len(edges)+1)+.5
        return bins/bins.sum()
    a, b = dist(ref), dist(p)
    return {"样本数":len(y), "目标率":pct(y.mean()), "AUC":round(float(np.trapezoid(tpr,fpr)),4),
            "KS":round(float(np.max(abs(tpr-fpr))),4), "PSI":round(float(((a-b)*np.log(a/b)).sum()),4),
            "前10% Lift":round(float(y[p >= np.quantile(p,.9)].mean()/y.mean()),3)}, pd.DataFrame({"FPR":fpr,"TPR":tpr})


def generate(df, opts, scope):
    obs, x = samples(df, opts)
    parts = split(obs, opts["horizon"])
    train = parts["训练"]
    model = fit(x.loc[train.index], train.target.to_numpy(dtype=float), opts)
    prob, points = predict(x, model)
    obs["概率"], obs["评分"] = prob, points
    rows, metrics, roc = [], [], {}
    for key, group in parts.items():
        stats, curve = evaluate(group.target.to_numpy(dtype=float), obs.loc[group.index,"概率"].to_numpy(),
                                obs.loc[train.index,"概率"].to_numpy())
        metrics.append({"时期":key, "起止":f"{group.month.min()} 至 {group.month.max()}", **stats})
        roc[key+" ROC"] = curve
    for name, info in model["variables"].items():
        limits = ["−∞", *[f"{v:.5g}" for v in info["cuts"]], "+∞"]
        for i, woe in enumerate(info["woe"]):
            interval = "缺失" if i==len(limits)-1 else f"({limits[i]}, {limits[i+1]}]"
            rows.append([name, interval, info["count"][i], int(info["positive"][i]), round(woe,5),
                         round(info["iv"],5), round(info["beta"],5), round(model["factor"]*woe*info["beta"],3)])
    rules = pd.DataFrame(rows, columns=["特征","分箱","训练样本","目标样本","WOE","变量IV","系数","分值"])
    performance = pd.DataFrame(metrics)
    auc = metrics[-1]["AUC"]
    notice = ""
    if auc < .55:
        notice = f"测试集 AUC 为 {auc:.4f}，" + ("接近随机水平" if auc >= .45 else "低于随机水平，请核查标签方向") + "。请勿据此制定催收策略。"
    base = 600+model["factor"]*model["intercept"]
    edges = np.unique(np.quantile(obs.loc[train.index,"评分"], [.2,.4,.6,.8]))
    obs["分组"] = np.searchsorted(edges, points) + 1
    groups = obs.loc[parts["测试"].index].groupby("分组").agg(样本数=("评分","size"),最低分=("评分","min"),
                      最高分=("评分","max"),实际目标率=("target","mean"),预测均值=("概率","mean")).reset_index()
    for col in ("实际目标率","预测均值"):
        groups[col] = groups[col].map(pct)
    iv = rules[["特征","变量IV","系数"]].drop_duplicates()
    overview = pd.DataFrame({"说明":["符合条件","已知表现","未知表现"],"合同月数":[len(obs),obs.target.count(),obs.target.isna().sum()]})
    sections = [
        ("01 数据概览", notice + "只使用完整观察窗口。表现未知的记录仅可评分，不用于训练或评估。", overview),
        ("02 变量分析", "按训练期 IV 排序，剔除 IV 小于 0.005 及 WOE 相关系数绝对值超过 0.9 的冗余变量。",iv),
        ("03 分箱结果", "左开右闭，缺失值单列。WOE 按目标事件与非事件分布之比取自然对数。",rules),
        ("04 模型评估", "按时间留出验证和测试，PSI 以训练期为基准。Lift 按目标概率前 10% 计算，含边界同分。",performance),
        ("05 评分卡", f"基础分 {base:.3f}，叠加各变量分值后四舍五入。中性分 600，赔率每翻倍相差 20 分。{opts['direction']}。", rules[["特征","分箱","分值"]]),
        ("06 风险分层", "使用训练期评分分位点划分测试集。分组编号随评分递增，同分可能合并。仅供离线评估。",groups)]
    title = "贷后催收评分卡分析"
    scored = obs.rename(columns={"month":"特征截止月","account_id":"合同号","target":"实际目标"})
    scored["样本用途"] = np.where(scored["实际目标"].isna(),"未成熟或缺失","时间隔离")
    for key, part in parts.items():
        scored.loc[part.index,"样本用途"] = key
    extras = opts.get("extras", EXTRAS)
    files = {"C卡规则与评估.xlsx": workbook({
        "模型评估": performance,
        "评分参数": pd.DataFrame([{"基础分":base, "方向":opts["direction"], "目标":opts["target"],
                                "建模客群":opts["group"], "观察月数":opts["lookback"],
                                "表现月数":opts["horizon"], "评估提示":notice}]),
        "分箱和分值":rules, "风险分层":groups, **roc})}
    if EXTRAS[0] in extras:
        files["C卡建模报告.docx"] = word_report(title, scope, sections)
    if EXTRAS[1] in extras:
        files["C卡模型评估.html"] = html_report(title, scope, sections)
    if EXTRAS[2] in extras:
        files["评分明细.xlsx"] = workbook({"合同月评分":scored})
    if EXTRAS[3] in extras:
        files["scorecard.json"] = json.dumps(model, ensure_ascii=False, indent=2, allow_nan=False).encode()
        files["score_apply.py"] = Path(__file__).with_name("score_apply.py").read_bytes()
    return {"sections":sections, "notice":notice, "files":files}
