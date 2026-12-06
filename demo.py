"""可重复的模拟数据，不来自任何真实客户。"""
import numpy as np
import pandas as pd


def make_demo():
    rng = np.random.default_rng(20261205)
    records = []
    accounts = []
    for i in range(240):
        accounts.append((f'DEMO_{i:04d}', ['A', 'B', 'C'][i % 3],
                         ['华东', '华中', '华南'][(i // 3) % 3],
                         int(rng.choice([0, 5, 15, 25, 40, 55, 75],
                                        p=[.4, .12, .1, .1, .12, .1, .06]))))
    for mi, month in enumerate(pd.period_range('2026-06', '2026-11', freq='M')):
        next_accounts = []
        for account, channel, region, opening in accounts:
            adverse = .20 + (.25 if channel == 'A' and mi >= 4 else 0)
            roll = rng.random()
            if roll < .35:
                closing = 0
            elif roll < .35 + adverse:
                closing = min(opening + 30, 120)
            else:
                closing = opening
            due = float(rng.integers(800, 6000)) if opening > 0 else 0.0
            recovered = round(due * rng.uniform(.1, .9), 2)
            records.append({'account_id': account, 'month': str(month),
                            'opening_dpd': opening, 'closing_dpd': closing,
                            'channel': channel, 'region': region,
                            'opening_overdue_amount': due,
                            'recovered_opening_overdue_amount': recovered})
            next_accounts.append((account, channel, region, closing))
        accounts = next_accounts
    return pd.DataFrame(records)
