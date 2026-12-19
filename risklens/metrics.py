"""Deterministic registered metrics; no model-written numbers."""
import hashlib, json
from datetime import datetime,timedelta
import pandas as pd
import numpy as np
from .features import delinquency_rate
from .data import DIMENSIONS
from .models import MetricRequest

REGISTRY={
 "dpd1plus_count_rate":"逾期账户率（DPD≥1）",
 "dpd1plus_balance_rate":"逾期本金占比（DPD≥1）",
 "dpd30plus_count_rate":"DPD30+账户占比（≥30）",
 "dpd60plus_count_rate":"DPD60+账户占比（≥60）",
 "dpd30plus_balance_rate":"DPD30+本金占比（≥30）",
 "dpd60plus_balance_rate":"DPD60+本金占比（≥60）",
 "m1_share":"月末M1账户占比（1—30）",
 "m2_share":"月末M2账户占比（31—60）",
 "m1_to_m2plus_rate":"月初M1→月末M2+恶化率",
 "m2_recovery_rate":"固定月初M2欠款回收率",
 "migration_matrix":"固定起始客群迁移矩阵",
 "account_count":"账户数",
 "customer_count":"去重客户数",
 "principal_balance":"未偿本金（元）",
 "profile_distribution":"客户/账户/样本画像分布",
 "dpd_distribution":"DPD分布",
}
RATES={k for k in REGISTRY if k.endswith("_rate") or k in ["m1_share","m2_share"]}
def bucket(v):
    if pd.isna(v): return "Unknown"
    if v==0:return "正常"
    if v<=30:return "M1"
    if v<=60:return "M2"
    if v<=90:return "M3"
    return "M4+"
def adjacent_pairs(df):
    months=sorted(df["month"].unique())
    previous={m:(datetime.strptime(m,"%Y-%m")-timedelta(days=1)).strftime("%Y-%m") for m in months}
    return [(m,previous[m]) for m in months if previous[m] in months]
def _risk_capabilities(df):
    columns=set(df); available={}; missing={}
    profile_dims=[]
    latest=df[df.month.eq(max(df.month))]
    identity="customer_id" if "customer_id" in df else ("account_id" if "account_id" in df else None)
    for dim in DIMENSIONS:
        if dim not in df:continue
        known=latest[latest[dim].notna() & ~latest[dim].astype(str).isin(["未知",""])]
        if identity and (known.groupby(identity)[dim].nunique()>1).any():continue
        profile_dims.append(dim)
    for k,v in REGISTRY.items():
        needed=set()
        if k.startswith("dpd") or k in ["m1_share","m2_share","migration_matrix","m1_to_m2plus_rate"]:
            needed={"account_id","closing_dpd"}
        if "balance" in k or k=="principal_balance": needed|={"account_id","closing_principal_balance"}
        if k=="customer_count":needed={"customer_id"}
        if k=="account_count":needed={"account_id"}
        if k=="m2_recovery_rate": needed={"account_id","opening_dpd","opening_overdue_amount","recovered_opening_overdue_amount"}
        if k=="profile_distribution" and not profile_dims:
            missing[k]="缺少一致的可画像维度（同一客户属性冲突需修正）";continue
        absent=needed-columns
        if absent: missing[k]="缺少："+", ".join(sorted(absent));continue
        if k in ["migration_matrix","m1_to_m2plus_rate"] and "opening_dpd" not in df and not adjacent_pairs(df):
            missing[k]="缺少月初DPD或自然相邻月份快照";continue
        if ("balance" in k or k=="principal_balance" or k=="m2_recovery_rate") and df.currency.nunique(dropna=False)!=1:
            missing[k]="币种不唯一，不合计金额";continue
        if "closing_dpd" in needed and df.closing_dpd.notna().sum()==0:
            missing[k]="没有有效DPD";continue
        available[k]=v
    return {"available":available,"unavailable":missing,"months":sorted(df.month.unique()),
            "dimensions":[c for c in DIMENSIONS if c in df],"profile_dimensions":profile_dims,"rows":len(df),
            "definitions":"DPD30+默认≥30，DPD60+≥60；M1=1—30，M2=31—60；迁移Unknown不算正常。",
            "limitations":"仅上传覆盖范围；跨月按维度汇总是账户—月份口径；客户画像取最新截面；不预测、不推断因果。"}
def _migration(df,months):
    if "opening_dpd" in df:
        return df[df.month.isin(months)].copy(),"使用当前文件明确的月初/月末DPD"
    parts=[]
    for current,previous in adjacent_pairs(df):
        if current not in months:continue
        prior=df[df.month.eq(previous)].copy()
        prior=prior.drop(columns=["opening_dpd"],errors="ignore").rename(columns={"closing_dpd":"opening_dpd"})
        now=df[df.month.eq(current)][["account_id","closing_dpd"]]
        # cohort from previous period, preserve lost accounts in denominator.
        cohort=prior.merge(now,on="account_id",how="left",validate="one_to_one")
        cohort["month"]=current
        parts.append(cohort)
    if not parts: raise ValueError("当前范围没有自然相邻月份，不能计算迁移")
    return pd.concat(parts,ignore_index=True),"按严格自然相邻月末配对，使用起始期归属；失联为Unknown"
def _filtered(df,q,months):
    part=df[df.month.isin(months)].copy()
    for c in ["channel","region"]:
        val=getattr(q,c)
        if val is not None:
            if c not in part:raise ValueError("不存在筛选维度："+c)
            if val not in set(df[c].dropna().astype(str)):raise ValueError("筛选值不存在")
            part=part[part[c].eq(val)]
    if part.empty:raise ValueError("当前范围没有数据")
    return part
def _risk_compute(df,params,version="unversioned"):
    q=MetricRequest.model_validate(params)
    caps=capabilities(df)
    if q.metric not in caps["available"]:raise ValueError(caps["unavailable"].get(q.metric,"未注册指标"))
    months=caps["months"][-3:] if q.months is None else q.months
    if not months or len(set(months))!=len(months) or not set(months)<=set(caps["months"]):
        raise ValueError("月份不存在、重复或为空")
    if q.group_by not in ["month"]+caps["dimensions"]:raise ValueError("分组字段不存在或不在白名单")
    note=caps["limitations"]
    src=df
    if q.metric in ["migration_matrix","m1_to_m2plus_rate"]:
        src,detail=_migration(df,months);note+="；"+detail
    part=_filtered(src,q,months)
    warnings=[]
    rows=[]
    if q.metric=="migration_matrix":
        valid=part[part.opening_dpd.notna()].copy()
        if valid.empty:raise ValueError("没有有效起始DPD")
        valid["from_bucket"]=valid.opening_dpd.map(bucket);valid["to_bucket"]=valid.closing_dpd.map(bucket)
        for start,g in valid.groupby("from_bucket",sort=False):
            for end,n in g.groupby("to_bucket",dropna=False).size().items():
                rows.append({"from_bucket":start,"to_bucket":end,"count":int(n),"value":float(n/len(g)),"denominator":len(g)})
    elif q.metric=="dpd_distribution":
        valid=part[part.closing_dpd.notna()]
        for label,n in valid.closing_dpd.map(bucket).value_counts().items():
            rows.append({"group":str(label),"value":int(n),"records":int(n)})
    elif q.metric=="profile_distribution":
        latest=max(months);part=part[part.month.eq(latest)]
        dim=q.group_by
        if dim=="month":raise ValueError("画像请选择地区、年龄段或行业等维度")
        if dim not in caps["profile_dimensions"]:raise ValueError("同一客户/账户画像属性冲突，请先修正或选择其他维度")
        identity="customer_id" if "customer_id" in part else ("account_id" if "account_id" in part else None)
        if identity:
            def choose(series):
                known=series.dropna().astype(str);known=known[~known.isin(["未知",""])]
                if known.nunique()>1:raise ValueError("同一客户/账户画像属性冲突，请先修正")
                return known.iloc[0] if len(known) else "未知"
            values=part.groupby(identity)[dim].agg(choose)
            note+="；画像按"+("客户" if identity=="customer_id" else "账户")+"去重，已知且不冲突值优先"
        else:values=part[dim].fillna("未知");note+="；无客户标识，仅统计样本分布"
        for label,n in values.value_counts(dropna=False).items():
            rows.append({"group":str(label),"value":int(n),"records":int(n),"denominator":len(values)})
        months=[latest]
    else:
        if part[q.group_by].nunique(dropna=False)>30:raise ValueError("分组超过30，请缩小范围")
        for label,g in part.groupby(q.group_by,dropna=False,sort=True):
            n=d=None;coverage=1.
            if q.metric in ["account_count","customer_count"]:
                key="account_id" if q.metric=="account_count" else "customer_id"
                value=int(g[key].nunique());n=value
            elif q.metric=="principal_balance":
                value=float(g.closing_principal_balance.sum(min_count=1));coverage=float(g.closing_principal_balance.notna().mean())
                if not np.isfinite(value):value=None
            elif q.metric=="m1_to_m2plus_rate":
                cohort=g[g.opening_dpd.between(1,30)]
                n=int(cohort.closing_dpd.ge(31).sum());d=len(cohort)
                coverage=float(cohort.closing_dpd.notna().mean()) if d else 0.
                value=n/d if d else None
            elif q.metric=="m2_recovery_rate":
                cohort=g[g.opening_dpd.between(31,60)]
                valid=cohort.dropna(subset=["opening_overdue_amount","recovered_opening_overdue_amount"])
                n=float(valid.recovered_opening_overdue_amount.sum());d=float(valid.opening_overdue_amount.sum())
                value=n/d if d>0 else None;coverage=len(valid)/len(cohort) if len(cohort) else 0.
            elif q.metric in ("m1_share", "m2_share"):
                valid = g.closing_dpd.dropna()
                lower,upper = (1,30) if q.metric=="m1_share" else (31,60)
                n,d = int(valid.between(lower,upper).sum()),len(valid)
                coverage = d/len(g)
                value = n/d if d else None
            else:
                threshold = int(q.metric.split("plus")[0].removeprefix("dpd"))
                rate = delinquency_rate(g, threshold, weighted="balance" in q.metric)
                n,d,value = rate.numerator,rate.denominator,rate.value
                coverage = rate.observations/len(g)
            if d is not None and d<30:warnings.append("低分母组："+str(label))
            if coverage<1:warnings.append("覆盖不完整："+str(label))
            rows.append({"group":"未知" if pd.isna(label) else str(label),"numerator":n,"denominator":d,
                         "value":value,"records":len(g),"coverage":coverage})
    if len(rows)>300:raise ValueError("结果过大，请缩小范围")
    rid=hashlib.sha256(json.dumps([version,q.model_dump()],sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:16]
    return {"result_id":rid,"data_version":version,"metric":q.metric,"metric_name":REGISTRY[q.metric],
            "params":q.model_dump(),"months":months,"rows":rows,"unit":"比例" if q.metric in RATES or q.metric=="migration_matrix" else ("元" if "balance" in q.metric else "数"),
            "warnings":sorted(set(warnings)),"note":note}

def capabilities(df):
    from .adaptive import catalog
    caps: dict
    if "month" in df and "currency" in df:
        caps=_risk_capabilities(df)
    else:
        caps={"available":{}, "unavailable":{k:"业务指标需要明确的观察时点及对应业务字段" for k in REGISTRY},
              "months":[], "dimensions":[], "profile_dimensions":[], "rows":len(df),
              "definitions":"原字段通用分析不依赖预设格式。", "limitations":"按上传记录统计，不冒称客户/账户或业务风险率。"}
    general=catalog(df)
    caps["available"].update(general["available"])
    caps["dimensions"]=list(dict.fromkeys(caps["dimensions"]+general["dimensions"]))
    caps["fields"]=general["fields"]
    return caps

def compute(df,params,version="unversioned"):
    if str(params.get("metric", "")).startswith("generic."):
        from .adaptive import compute_generic
        return compute_generic(df,params,version)
    return _risk_compute(df,params,version)
