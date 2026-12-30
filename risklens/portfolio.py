"""Fixed report pages, computed only from approved, well-defined observations."""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .features import delinquency_rate, dpd_flags, age_in_months
from .metrics import bucket, _migration, adjacent_pairs

TABS = ("资产质量总览", "客群与渠道", "逾期迁移", "催收与回收", "放款批次 Vintage")
BUCKETS = ["正常", "M1", "M2", "M3", "M4+"]
DIMENSIONS = {"channel":"渠道", "region":"大区", "product":"产品", "vehicle_type":"车辆类型", "age_band":"年龄段"}


@dataclass
class Panel:
    title: str
    kind: str
    data: pd.DataFrame
    note: str = ""
    unit: str = ""
    delta: str = ""


@dataclass
class Report:
    pages: list = field(default_factory=lambda:[[] for _ in TABS])
    period: str = ""


def present(df, *columns):
    return all(c in df and df[c].notna().any() for c in columns)


def monetary(df):
    return present(df,"currency") and df.currency.notna().all() and df.currency.nunique()==1


def kpi(page, title, value, unit="", delta=""):
    if pd.notna(value):
        page.append(Panel(title, "kpi", pd.DataFrame({"值":[value]}), unit=unit, delta=delta))


def panel(page, title, kind, data, note="", unit=""):
    if not data.empty and data.iloc[:, 1:].notna().any().any():
        page.append(Panel(title,kind,data,note,unit))


def ratio(a,b):
    return a/b if pd.notna(b) and b>0 else np.nan


def summary(g):
    row = {"合同数":g.account_id.nunique()}
    if present(g,"customer_id"):
        row["客户数"] = g.customer_id.nunique()
    if monetary(g) and present(g,"closing_principal_balance"):
        row["未偿本金"] = g.closing_principal_balance.sum(min_count=1)
    if monetary(g) and present(g,"arrears"):
        row["期末逾期欠款"] = g.arrears.sum(min_count=1)
    if present(g,"closing_dpd"):
        for days in (1,30,60):
            rate = delinquency_rate(g,days)
            prefix = "逾期" if days==1 else f"DPD{days}+"
            row["有效DPD合同数"] = rate.denominator
            row[prefix+"合同数"] = rate.numerator
            row["逾期账户率" if days==1 else prefix+"账户占比"] = rate.value
            if "未偿本金" in row:
                weighted = delinquency_rate(g,days,weighted=True)
                if weighted.observations:
                    row["逾期账户未偿本金" if days==1 else prefix+"本金"] = weighted.numerator
                    row[prefix+"本金占比"] = weighted.value
    return row


def summary_table(df, key, label):
    return pd.DataFrame([{label:k, **summary(g)} for k,g in df.groupby(key, observed=True, dropna=False)])


def overview(page, history, latest, currency):
    series = summary_table(history, "month", "观察月")
    current = summary(latest)
    for title in ("合同数","未偿本金","DPD30+账户占比","DPD30+本金占比"):
        if title not in current:
            continue
        change = ""
        prior_month = str(pd.Period(latest.month.iloc[0],freq="M")-1)
        prior = series.loc[series["观察月"].eq(prior_month)]
        if not prior.empty and "占比" in title and pd.notna(prior[title].iloc[0]):
            change = f'较上月 {(current[title]-prior[title].iloc[0])*100:+.2f} 个百分点'
        kpi(page,title,current[title],"%" if "占比" in title else currency if title=="未偿本金" else "份",change)
    if len(series)>1 and "DPD30+账户占比" in series:
        panel(page,"逾期账户占比趋势","line",series[["观察月","逾期账户率","DPD30+账户占比","DPD60+账户占比"]],"分母为当月逾期天数有效的合同数。","%")
    if present(history,"closing_dpd"):
        groups = history.dropna(subset=["closing_dpd"]).copy()
        groups["层级"] = groups.closing_dpd.map(bucket)
        frequency = pd.crosstab(groups.month,groups["层级"],normalize="index")
        frequency = frequency.reindex(columns=BUCKETS,fill_value=0).rename_axis("观察月").reset_index()
        panel(page,"逾期账龄结构","stack",frequency,"M1 为 1–30 天，M2 为 31–60 天，M3 为 61–90 天，M4+ 为 91 天及以上。","%")
    panel(page,"月度资产质量汇总","table",series,"金额按同一币种统计。逾期天数缺失的合同计入合同总数，不参与逾期率计算。")


def segments(page, latest):
    for key, label in DIMENSIONS.items():
        if not present(latest,key):
            continue
        table = summary_table(latest,key,label)
        table[label] = table[label].astype("string").fillna("未知")
        if "DPD30+本金" in table:
            total = table["DPD30+本金"].sum(min_count=1)
            if total>0:
                table["逾期本金贡献率"] = table["DPD30+本金"] / total
        if key in ("channel","region") and "DPD30+账户占比" in table:
            ranked = table.dropna(subset=["DPD30+账户占比"]).sort_values("DPD30+账户占比",ascending=False).head(20)
            panel(page,f"{label}逾期率排名","rank",ranked[[label,"DPD30+账户占比"]],"按最新观察月比较；分母与样本量见对比表。","%")
        panel(page,label+"对比","table",table,"客户数在组内去重；本金贡献率按本月可观测逾期本金计算。")


def migrations(page, df, months, filters):
    if not present(df,"closing_dpd"):
        return
    if not present(df,"opening_dpd"):
        if not adjacent_pairs(df):
            return
        df = df.drop(columns=["opening_dpd"],errors="ignore")
        ends = {m for m,_ in adjacent_pairs(df)}.intersection(months)
        if not ends:
            return
        base,_ = _migration(df,sorted(ends))
    else:
        base = df[df.month.isin(months)]
    base = scope(base,filters).dropna(subset=["opening_dpd"])
    if base.empty:
        return
    base = base.assign(start=base.opening_dpd.map(bucket),end=base.closing_dpd.map(bucket).replace({"Unknown":"未知"}))
    now = base[base.month.eq(max(months))]
    if not now.empty:
        counts = pd.crosstab(now.start,now.end)
        counts = counts.reindex(index=[b for b in BUCKETS if b in counts.index],columns=BUCKETS+["未知"],fill_value=0)
        rates = counts.div(counts.sum(axis=1),axis=0)
        panel(page,"期初 → 期末迁移矩阵","heat",rates.rename_axis("期初层级").reset_index(),"每行以该期初层级的合同数为分母，期末状态缺失单列。","%")
        panel(page,"迁移合同数","table",counts.assign(期初合计=counts.sum(axis=1)).rename_axis("期初层级").reset_index())
    rows = []
    for m,g in base.groupby("month"):
        m1 = g[g.start.eq("M1")]
        overdue = g[g.opening_dpd.gt(0)]
        rows.append({"观察月":m,"M1→M2+恶化率":ratio(m1.closing_dpd.ge(31).sum(),len(m1)),
                     "逾期恢复正常率":ratio(overdue.end.eq("正常").sum(),len(overdue))})
    trends = pd.DataFrame(rows).dropna(axis=1,how="all")
    for c in trends.columns[1:]:
        if trends.iloc[-1,0]==max(months):
            kpi(page,c,trends.iloc[-1][c],"%")
    if len(trends)>1:
        panel(page,"迁移表现趋势","line",trends,unit="%")


def collections(page, history, latest, currency):
    if present(latest,"assigned_date"):
        assigned = latest[valid_date(latest.assigned_date,latest.month)]
        kpi(page,"已分案合同数",len(assigned),"份")
        if present(assigned,"promise"):
            known = assigned.promise.astype("string").str.strip().map({"是":1,"否":0,"1":1,"0":0,"Y":1,"N":0})
            kpi(page,"已分案合同承诺率",known.mean(),"%")
        if present(assigned,"agency"):
            rows = [{"委外机构":k,"分案合同数":len(g),**({"期末逾期欠款":g.arrears.sum(min_count=1)} if monetary(g) and present(g,"arrears") else {})}
                    for k,g in assigned.groupby("agency",observed=True)]
            panel(page,"已分案合同分布","table",pd.DataFrame(rows),"截至所选月末，按当期快照中的机构归属统计。")
    if monetary(history) and present(history,"writeoff_date","post_writeoff_recovered"):
        written = history[valid_date(history.writeoff_date,history.month)]
        cash = written.groupby("month").post_writeoff_recovered.sum(min_count=1)
        if max(history.month) in cash:
            kpi(page,"核后累计回收总额",cash.loc[max(history.month)],currency)
        if cash.count()>1:
            panel(page,"各月末核后累计回收总额","line",cash.rename("累计回收总额").rename_axis("观察月").reset_index(),"逐月展示当月已核销合同的期末累计值，不能跨月相加。",currency)
    fields = ["opening_dpd","opening_overdue_amount","recovered_opening_overdue_amount"]
    if monetary(history) and present(history,*fields):
        cohort = history[history.opening_dpd.between(31,60)].dropna(subset=fields)
        sums = cohort.groupby("month")[fields[1:]].sum()
        sums = sums[sums.opening_overdue_amount.gt(0)]
        rates = sums.recovered_opening_overdue_amount/sums.opening_overdue_amount
        if max(history.month) in rates:
            kpi(page,"固定月初 M2 欠款回收率",rates.loc[max(history.month)],"%")
        if len(rates)>1:
            panel(page,"月初 M2 回收率趋势","line",rates.rename("回收率").rename_axis("观察月").reset_index(),unit="%")


def valid_date(values, months):
    dates = pd.to_datetime(values,errors="coerce",format="mixed")
    return dates.notna() & dates.dt.strftime("%Y-%m").astype("string").le(months).fillna(False)


def vintage_rows(df, end, filters):
    if not present(df,"origination_month","closing_dpd"):
        return
    hist = df[df.month.le(end)].dropna(subset=["origination_month"]).copy()
    # Cohort entries must be observed in their origination month; reject conflicting cohort dates.
    if hist.empty or hist.groupby("account_id").origination_month.nunique().gt(1).any():
        return
    starters = scope(hist[hist.month.eq(hist.origination_month)],filters)
    hist = hist[hist.account_id.isin(starters.account_id)].sort_values(["account_id","month"])
    if hist.empty:
        return
    hist["mob"] = age_in_months(hist.month,hist.origination_month)
    hist = hist[hist.mob.ge(0)].copy()
    hist["hit"] = dpd_flags(hist.closing_dpd,30).fillna(False)
    first_hit = hist[hist.hit].groupby("account_id").mob.min()
    # A negative outcome is known only with complete observations up to that age.
    hist["n_seen"] = hist.closing_dpd.notna().groupby(hist.account_id).cumsum()
    hist["known_negative"] = hist.n_seen.eq(hist.mob+1)
    hist["first_hit"] = hist.account_id.map(first_hit)
    hist["known_negative"] &= hist.first_hit.isna() | hist.first_hit.gt(hist.mob)
    rows = []
    for batch, members in starters.groupby("origination_month"):
        sizes = len(members)
        g = hist[hist.origination_month.eq(batch)]
        misses = g.groupby("mob").known_negative.sum()
        hits = first_hit.reindex(members.account_id).dropna().sort_values().to_numpy()
        for age in range(pd.Period(end,freq="M").ordinal-pd.Period(batch,freq="M").ordinal+1):
            count = np.searchsorted(hits,age,side="right")
            coverage = (count+misses.get(age,0))/sizes
            rows.append({"批次":batch,"MOB":age,"起始合同数":sizes,"覆盖率":coverage,
                         "累计DPD30+":count/sizes if coverage==1 else np.nan})
    return pd.DataFrame(rows)


def vintage(page, df, end, filters):
    long = vintage_rows(df, end, filters)
    if long is None or long.empty:
        return
    wide = long.pivot(index="批次",columns="MOB",values="累计DPD30+")
    wide.columns = [f"MOB{x}" for x in wide.columns]
    note = "MOB0 为放款月。分母固定为放款月已观测的合同；仅统计月末曾达 30 天者。未成熟或观察不完整的单元格留空。"
    if wide.notna().any().any():
        panel(page,"放款批次累计 DPD30+","vintage",wide.rename_axis("放款批次").reset_index(),note,"%")
        # Keep the original fixed denominators and full history. Filter display months
        # only after computing cumulative hits and coverage for every batch and MOB.
        calendar = long.copy()
        calendar["观察月"] = (pd.PeriodIndex(calendar["批次"], freq="M")
                             + calendar["MOB"].to_numpy()).astype(str)
        if filters.get("months"):
            calendar = calendar[calendar["观察月"].isin(filters["months"])]
        if calendar["累计DPD30+"].notna().any():
            panel(page, "账龄—时间图 · 累计 DPD30+", "age_time",
                  calendar[["观察月", "MOB", "批次", "起始合同数", "累计DPD30+"]],
                  "横轴为观察月，纵轴为放款后月龄（MOB）。同一行比较相同账龄，沿右下方追踪同一放款批次。"
                  "颜色越深，累计 DPD30+ 越高。空白表示无对应批次或观察不完整。", "%")
        panel(page,"Vintage 三角表","vtable",wide.rename_axis("放款批次").reset_index(),note,"%")
    panel(page,"批次覆盖明细","table",long[["批次","MOB","起始合同数","覆盖率"]],"覆盖率为已知曾逾期或截至该月龄持续有有效快照的合同占比。")


def scope(df, filters):
    for key in DIMENSIONS:
        if filters.get(key) is not None:
            if key not in df:
                raise ValueError("缺少筛选字段："+key)
            values = filters[key] if isinstance(filters[key], list) else [filters[key]]
            if values:
                df = df[df[key].isin(values)]
    return df


def build_report(df, filters=None):
    result = Report()
    if not present(df,"account_id","month"):
        return result
    filters = filters or {}
    months = sorted(filters.get("months") or df.month.dropna().unique())
    stages = filters.get("stages") or []
    if stages:
        if "closing_dpd" not in df:
            raise ValueError("缺少期末逾期天数，无法按阶段筛选")
        cohort = df[df.month.eq(max(months))]
        members = cohort.loc[cohort.closing_dpd.map(bucket).isin(stages), "account_id"]
        df = df[df.account_id.isin(members)]
    history = scope(df[df.month.isin(months)],filters)
    if history.empty:
        return result
    end = max(months)
    result.period = end
    latest = history[history.month.eq(end)]
    currency = str(history.currency.iloc[0]) if monetary(history) else ""
    # Never aggregate amounts from a mixed-currency scope, including group-level summaries.
    if not currency:
        history = history.drop(columns=["closing_principal_balance","arrears","post_writeoff_recovered","opening_overdue_amount","recovered_opening_overdue_amount"],errors="ignore")
        latest = history[history.month.eq(end)]
    if not latest.empty:
        overview(result.pages[0],history,latest,currency)
        segments(result.pages[1],latest)
    migrations(result.pages[2],df,months,filters)
    collections(result.pages[3],history,latest,currency)
    vintage(result.pages[4],df,end,filters)
    return result
