"""Bounded, deterministic analysis of uploaded columns, without a fixed schema.

The model chooses from this catalog; it never supplies Python, SQL, or numbers.
"""
import hashlib
import json
import re

import numpy as np
import pandas as pd

from .data import redact
from .models import MetricRequest


def field_kind(series, label, declared="auto"):
    if re.search(r"(^id$|_id$|编号|账号|账户号|合同号|手机号|电话|身份证|邮箱)", label, re.I):
        return "identifier"
    if declared in {"identifier", "text", "category", "date", "numeric"}:
        return declared
    values=series.astype("string").str.strip().replace("", pd.NA).dropna()
    if values.empty:
        return "text"
    numbers=pd.to_numeric(values, errors="coerce")
    if (numbers.notna() & np.isfinite(numbers.fillna(0))).mean() >= .95:
        return "numeric"
    if values.str.fullmatch(r"\d{4}[-/]\d{1,2}([-/]\d{1,2})?").mean() >= .95:
        return "date"
    return "category" if values.nunique() <= 30 else "text"


def catalog(df):
    if not df.attrs.get("flexible"):
        return {"available": {}, "dimensions": [], "fields": [], "specs": {}}
    labels=df.attrs.get("column_labels", {})
    kinds=df.attrs.get("column_kinds", {})
    available={"generic.records": "上传记录数", "generic.missing": "字段缺失概览"}
    specs={}; fields=[]; dims=[]
    for i, col in enumerate(df):
        if col not in labels:
            continue
        label=labels[col]
        series=df[col].astype("string").str.strip().replace("", pd.NA)
        kind=field_kind(series, label, kinds.get(col, "auto"))
        fields.append({"field": col, "label": redact(label), "kind": kind,
                       "missing": int(series.isna().sum()), "unique": int(series.nunique())})
        if kind == "date" or (kind == "category" and series.nunique() <= 30):
            dims.append(col)
        operations=["mean", "sum", "histogram"] if kind == "numeric" else (["distribution"] if kind == "category" else [])
        for op in operations:
            metric=f"generic.{op}.{i}"
            title={"mean": "均值", "sum": "合计", "distribution": "分布", "histogram":"数值分布"}[op]
            available[metric]=redact(label)+" · "+title
            specs[metric]={"column": col, "operation": op, "kind": kind}
    return {"available": available, "dimensions": dims, "fields": fields, "specs": specs}

def grouped(part, field, cap):
    if field=="all":return [("全部记录",part)]
    meta=next((f for f in cap["fields"] if f["field"]==field),{})
    if meta.get("kind")=="date":
        from .data import parse_month
        def month(value):
            try:return parse_month(value)
            except (ValueError,TypeError):return "日期缺失/无效"
        return part.groupby(part[field].map(month),dropna=False,sort=True)
    return part.groupby(field,dropna=False,sort=True)


def compute_generic(df, params, version):
    q=MetricRequest.model_validate(params)
    cap=catalog(df)
    if q.metric not in cap["available"]:
        raise ValueError("该字段或通用指标不存在")
    distribution=q.metric=="generic.missing" or q.metric.startswith(("generic.distribution.","generic.histogram."))
    if distribution and (q.chart_type not in ["bar","table"] or q.group_by!="all"):
        raise ValueError("分布与缺失概览必须使用全部记录的柱状图或表")
    if q.chart_type=="kpi" and q.group_by!="all":
        raise ValueError("单值卡应统计完整范围，不能只显示最后一个类别")
    if q.chart_type=="heatmap":raise ValueError("通用字段分析没有定义热力矩阵")
    if q.months is not None:
        if "month" not in df or not q.months or not set(q.months) <= set(df.month):
            raise ValueError("通用分析没有对应的月份范围")
    if q.group_by not in ["all", "month"]+cap["dimensions"]:
        raise ValueError("通用分组必须来自已确认的类别字段")
    if q.group_by == "month" and "month" not in df:
        raise ValueError("没有月份字段，请按全部记录或实际类别字段分组")
    part=df.copy()
    if q.months is not None:
        part=part[part.month.isin(q.months)]
    for name in ["channel", "region"]:
        val=getattr(q, name)
        if val is not None:
            if name not in df or val not in set(df[name].dropna().astype(str)):
                raise ValueError("筛选字段或取值不存在")
            part=part[part[name].eq(val)]
    if part.empty:
        raise ValueError("当前范围没有记录")
    rows=[]; warnings=[]
    if q.metric == "generic.missing":
        for f in cap["fields"]:
            s=part[f["field"]].astype("string").str.strip().replace("", pd.NA)
            rows.append({"group": f["label"], "value": int(s.isna().sum()), "denominator": len(part)})
    elif q.metric == "generic.records":
        groups=grouped(part,q.group_by,cap)
        for label, group in groups:
            rows.append({"group": "缺失" if pd.isna(label) else str(label), "value": len(group), "records": len(group)})
    else:
        spec=cap["specs"][q.metric]
        if spec["operation"] == "histogram":
            numeric=pd.to_numeric(part[spec["column"]],errors="coerce")
            valid=numeric[numeric.notna() & np.isfinite(numeric)]
            if len(valid):
                counts,edges=np.histogram(valid,bins=min(10,max(1,valid.nunique())))
                for i,count in enumerate(counts):
                    rows.append({"group":f"{edges[i]:.4g} — {edges[i+1]:.4g}","value":int(count),"valid":len(valid),"records":len(part)})
            else:rows=[{"group":"无有效数值","value":None,"valid":0,"records":len(part)}]
            if len(valid)<len(part):warnings.append(f"{len(part)-len(valid)}条缺失或无效数值未进入分布")
        elif spec["operation"] == "distribution":
            counts=part[spec["column"]].astype("string").str.strip().replace("", pd.NA).fillna("缺失").value_counts(dropna=False)
            for label, count in counts.items():
                rows.append({"group": str(label), "value": int(count), "denominator": len(part)})
        else:
            groups=grouped(part,q.group_by,cap)
            for label, group in groups:
                s=group[spec["column"]].astype("string").str.strip().replace("", pd.NA)
                numeric=pd.to_numeric(s, errors="coerce")
                numeric=numeric.where(np.isfinite(numeric))
                valid=numeric.dropna()
                value=(float(valid.mean()) if spec["operation"] == "mean" else float(valid.sum())) if len(valid) else None
                if value is not None and not np.isfinite(value):
                    value=None
                invalid=int((s.notna() & numeric.isna()).sum())
                if invalid:
                    warnings.append(f"{label}：{invalid}个非数值未参与计算")
                rows.append({"group": "缺失" if pd.isna(label) else str(label), "value": value,
                             "records": len(group), "valid": len(valid), "missing": int(s.isna().sum()), "invalid": invalid})
    if len(rows)>100:
        raise ValueError("分组结果超过100项，请减少类别或字段")
    return {"result_id": hashlib.sha256(json.dumps([version, q.model_dump()], sort_keys=True).encode()).hexdigest()[:16],
            "data_version": version, "metric": q.metric, "metric_name": cap["available"][q.metric],
            "params": q.model_dump(), "months": sorted(part.month.unique()) if "month" in part else [],
            "rows": rows, "unit": "原字段单位" if q.metric.startswith(("generic.mean.", "generic.sum.")) else "条",
            "warnings": warnings, "note": "按上传记录统计；未去重为客户或账户。数值按原字段单位，不推断币种、业务阈值或因果。缺失与非数值明确列示。"}
