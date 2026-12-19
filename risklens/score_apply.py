"""Run: python score_apply.py scorecard.json snapshots.csv scores.csv
Input is a standardized, unique contract-month table. Keep account_id as text,
month in YYYY-MM, closing_dpd in days and balances in the training currency unit.
"""
import json
import sys
import numpy as np
import pandas as pd


def features(frame, n):
    account = frame.account_id
    ordinal = pd.Series(pd.PeriodIndex(frame.month, freq="M").asi8, index=frame.index)
    consecutive = (ordinal - ordinal.groupby(account).shift(n-1)).eq(n-1)
    dpd = frame.closing_dpd.astype(float)
    lag = dpd.where(dpd >= 0).groupby(account)
    history = pd.concat([lag.shift(k) for k in range(n)], axis=1)
    out = pd.DataFrame(index=frame.index)
    out["窗口有效月数"] = history.count(axis=1).where(consecutive, 0)
    out["观察时点DPD"] = dpd
    if n > 1:
        out["窗口最大DPD"] = history.max(axis=1)
        out["窗口平均DPD"] = history.mean(axis=1)
        out["窗口逾期月数"] = history.gt(0).sum(axis=1)
        out["历史逾期月数"] = history.iloc[:, 1:].gt(0).sum(axis=1)
        out["DPD环比变化"] = dpd - lag.shift(1)
    for col, label in (("closing_principal_balance", "未偿本金"), ("arrears", "逾期欠款")):
        if col in frame:
            amount = frame[col].astype(float)
            out[label] = amount
            if n > 1:
                prior = amount.groupby(account).shift(1)
                out[label+"环比变化率"] = (amount-prior) / prior.where(prior > 0)
    if {"未偿本金", "逾期欠款"} <= set(out):
        out["欠款本金比"] = out["逾期欠款"] / out["未偿本金"].where(out["未偿本金"] > 0)
    return out


def cohort(frame, opts):
    group, n = opts["group"], opts["lookback"]
    x = features(frame, n)
    dates = pd.Series(pd.PeriodIndex(frame.month, freq="M").asi8, index=frame.index)
    g = frame.groupby("account_id", sort=False)
    if group.startswith("月初"):
        if "opening_dpd" not in frame:
            raise ValueError("月初客群需要月初 DPD。")
        # Only the next opening value is known at this decision time.
        adjacent = dates.groupby(frame.account_id).shift(-1).eq(dates+1)
        x["观察时点DPD"] = g.opening_dpd.shift(-1).where(adjacent)
    dpd = x["观察时点DPD"]
    stage = np.ceil(dpd.where(dpd.ge(0)) / 30).clip(upper=7).astype("Int64")
    eligible = stage.gt(0) if group == "全部逾期" else stage.eq(2 if group.endswith("M2") else 1)
    if group == "M1 新进":
        adjacent = dates.groupby(frame.account_id).shift(1).eq(dates-1)
        prior = g.closing_dpd.shift(1).where(adjacent)
        if "opening_dpd" in frame:
            prior = frame.opening_dpd.fillna(prior)
        eligible &= prior.eq(0)
    if opts["target"] == "逾期恶化":
        eligible &= stage.lt(7)
    eligible &= x.pop("窗口有效月数").eq(n)
    return x, stage, eligible.fillna(False)


def predict(x, model):
    linear = np.full(len(x), model["intercept"], dtype=float)
    for name, info in model["variables"].items():
        if name not in x:
            raise ValueError(f"缺少训练使用的字段或衍生变量 {name}")
        v = x[name].to_numpy(dtype=float, na_value=np.nan)
        ids = np.where(np.isfinite(v), np.searchsorted(info["cuts"], v), len(info["cuts"])+1)
        linear += np.asarray(info["woe"])[ids] * info["beta"]
    return 1/(1+np.exp(-np.clip(linear, -35, 35))), np.rint(600+model["factor"]*linear).astype(int)


def score(df, model):
    frame = df.sort_values(["account_id", "month"]).reset_index(drop=True)
    if frame.duplicated(["account_id","month"]).any() or frame[["account_id","month"]].isna().any().any():
        raise ValueError("请检查合同月重复或缺失。")
    x, _, use = cohort(frame, model["options"])
    out = frame.loc[use, ["account_id", "month"]].copy()
    out["概率"], out["评分"] = predict(x.loc[use], model)
    return out


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        model = json.load(f)
    data = pd.read_csv(sys.argv[2], dtype={"account_id":str})
    score(data, model).to_csv(sys.argv[3], index=False, encoding="utf-8-sig")
