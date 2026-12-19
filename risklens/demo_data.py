"""Reproducible synthetic month-end lease portfolio. No external data."""
from pathlib import Path

import numpy as np
import pandas as pd

from .governance import SELECTED, SOURCE

DEMO_CSV = Path(__file__).resolve().parents[1] / "sample_data.csv"


def simulate(seed=20261210):
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2025-11-30", periods=13, freq="ME")
    n = 600 * len(dates)
    cohort = np.repeat(np.arange(len(dates)), 600)
    channels = rng.choice(["直营", "经销商", "平台合作"], n, p=[.31,.49,.20])
    regions = rng.choice(["华东", "华南", "华北", "西南", "华中"], n)
    cars = rng.choice(["乘用车","轻型商用车","重卡"], n, p=[.64,.27,.09])
    products = np.where(cars=="乘用车","个人汽车租赁","经营车辆租赁")
    customers = rng.integers(10000, 34999, n)
    age = rng.integers(22, 64, 34999)[customers]
    initial = rng.integers(55000, 290000, n)
    term = rng.choice([24,36,48], n)
    dpd = np.zeros(n, dtype=int)
    principal = initial.copy()
    written = np.full(n, "", dtype=object)
    recovered = np.zeros(n, dtype=int)
    agency_a = np.arange(n) % 2 == 0
    frames = []
    for t, date in enumerate(dates):
        indices = np.flatnonzero(cohort <= t)
        opening = dpd.copy()
        active = (cohort <= t) & (written == "")
        r = rng.random(n)
        onset = .045 + .03*(channels=="平台合作") + .035*(cohort==4)
        fresh = active & (opening==0)
        dpd[fresh] = np.where(r[fresh]<onset[fresh], rng.integers(1,30,fresh.sum()), 0)
        late = active & (opening>0)
        dpd[late] = np.where(r[late]<.46, 0, opening[late] + date.days_in_month)
        principal[active & (dpd==0)] -= (initial // term)[active & (dpd==0)]
        charge = active & (dpd>=120) & (r>.65)
        written[charge] = date.strftime("%Y-%m-%d")
        principal[written!=""] = 0
        post = (written!="") & (rng.random(n)<.27)
        recovered[post] += rng.integers(100, 1900, post.sum())
        assigned = (dpd>15) & active
        assigned_day = date.strftime("%Y-%m-") + "15"
        # Only accounts with overdue days sufficient to have been assigned by that date.
        promise = assigned & (rng.random(n)<.42)
        values = {
            1:date.strftime("%Y-%m-%d"), 3:[f"RL-{i+1:06d}" for i in indices],
            13:cars[indices], 21:[dates[c].strftime("%Y-%m") for c in cohort[indices]],
            25:channels[indices], 26:regions[indices], 47:products[indices],
            52:[f"S-{i}" for i in customers[indices]], 59:age[indices],
            84:dpd[indices], 107:principal[indices],
            109:np.minimum(principal, np.ceil(dpd/30) * (initial//term))[indices].astype(int),
            140:written[indices], 151:recovered[indices],
            163:np.where(assigned, assigned_day, "")[indices],
            165:np.where(assigned, np.where(agency_a, "委外甲组", "委外乙组"), "")[indices],
            167:np.where(assigned, np.where(promise,"是","否"), "")[indices], 175:np.where(cohort[indices]==t, "", opening[indices].astype(str)),
        }
        frames.append(pd.DataFrame({SOURCE[k][1]:values[k] for k in SELECTED}))
    return pd.concat(frames, ignore_index=True).astype(str)


def demo_frame():
    if DEMO_CSV.is_file():
        return pd.read_csv(DEMO_CSV, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    return simulate()


if __name__ == "__main__":
    simulate().to_csv(DEMO_CSV, index=False, encoding="utf-8-sig")
