"""Contract-month features shared by dashboard aggregation and metric queries."""
from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class Rate:
    numerator: float
    denominator: float
    observations: int

    @property
    def value(self):
        return self.numerator/self.denominator if self.denominator>0 else None


def dpd_flags(days, threshold):
    """Nullable indicator: an unobserved DPD must stay unknown."""
    return days.astype("Int64").ge(threshold)


def delinquency_rate(frame, threshold, weighted=False):
    required = ["closing_dpd", "closing_principal_balance"] if weighted else ["closing_dpd"]
    valid = frame.dropna(subset=required)
    hit = dpd_flags(valid.closing_dpd, threshold)
    if weighted:
        principal = valid.closing_principal_balance
        return Rate(float(principal[hit].sum()),float(principal.sum()),len(valid))
    return Rate(int(hit.sum()),len(valid),len(valid))


def age_band(ages):
    return pd.cut(ages,[-1,24,34,44,54,120],labels=["≤24","25—34","35—44","45—54","55+"]).astype("string").fillna("未知")


def age_in_months(observed, originated):
    return pd.PeriodIndex(observed,freq="M").asi8-pd.PeriodIndex(originated,freq="M").asi8
