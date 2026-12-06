"""指标完全由 pandas 计算；不调用模型。"""
import re
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

FIELDS = {
    'account_id': ['账户编号', '合同号', '借据号'],
    'month': ['月份', '统计月', '账期'],
    'closing_dpd': ['月末DPD', '月末逾期天数'],
    'opening_dpd': ['月初DPD', '月初逾期天数'],
    'channel': ['渠道', '获客渠道'],
    'region': ['地区', '区域'],
    'opening_overdue_amount': ['月初逾期欠款'],
    'recovered_opening_overdue_amount': ['月初欠款回收金额'],
}
METRICS = {
    'm1_share': '月末 M1 账户占比',
    'm2_share': '月末 M2 账户占比',
    'm1_to_m2plus_rate': '月初 M1→月末 M2+ 恶化率',
    'm2_recovery_rate': '月初 M2 客群欠款回收率',
}


class Query(BaseModel):
    model_config = ConfigDict(extra='forbid')
    metric: Literal['m1_share', 'm2_share', 'm1_to_m2plus_rate', 'm2_recovery_rate'] = 'm1_share'
    group_by: Literal['month', 'channel', 'region'] = 'month'
    months: list[str] | None = Field(default=None, max_length=24)
    channel: str | None = Field(default=None, max_length=80)
    region: str | None = Field(default=None, max_length=80)
    chart_type: Literal['line', 'bar'] = 'line'


def normalize(raw, mapping):
    chosen = [v for v in mapping.values() if v]
    if len(chosen) != len(set(chosen)):
        raise ValueError('同一原始列不能映射到多个标准字段。')
    required = ['account_id', 'month', 'closing_dpd']
    if any(not mapping.get(k) for k in required):
        raise ValueError('至少映射账户编号、月份、月末 DPD。')
    df = raw[[v for v in chosen]].rename(columns={v: k for k, v in mapping.items() if v}).copy()
    if df.empty or len(df) > 50_000:
        raise ValueError('数据为空或超过 50,000 行。')
    if df['account_id'].isna().any():
        raise ValueError('账户编号不能缺失。')
    df['account_id'] = df['account_id'].astype(str).str.strip()
    if df['account_id'].eq('').any():
        raise ValueError('账户编号不能是空字符串。')
    df['month'] = df['month'].astype(str).str.strip()
    if not df['month'].str.fullmatch(r'\d{4}-\d{2}').all():
        raise ValueError('起步版月份使用 YYYY-MM，例如 2026-11。')
    try:
        pd.to_datetime(df['month'], format='%Y-%m', errors='raise')
    except ValueError:
        raise ValueError('存在无效月份。') from None
    if df.duplicated(['account_id', 'month']).any():
        raise ValueError('账户＋月份重复，请先核对，起步版不自动去重。')
    for c in ['closing_dpd', 'opening_dpd', 'opening_overdue_amount',
              'recovered_opening_overdue_amount']:
        if c in df:
            x = pd.to_numeric(df[c], errors='coerce')
            if x.isna().any() or not np.isfinite(x).all() or x.lt(0).any():
                raise ValueError(f'{c} 必须完整、非负且为有限数值；不填补为零。')
            if c.endswith('dpd') and (x % 1 != 0).any():
                raise ValueError('DPD 必须为非负整数。')
            df[c] = x
    a, b = 'opening_overdue_amount', 'recovered_opening_overdue_amount'
    if a in df and b in df and (df[b] > df[a] + 1e-6).any():
        raise ValueError('对应回收金额超过月初欠款，请核对金额口径与单位。')
    for c in ['channel', 'region']:
        if c in df:
            if df[c].isna().any():
                raise ValueError(f'{c} 存在缺失；请修正或不映射该维度。')
            df[c] = df[c].astype(str).str.strip()
            if (df[c].str.len() > 80).any() or df[c].eq('').any():
                raise ValueError('分组标签应为 1—80 字符的脱敏业务类别。')
    return df


def available_metrics(df):
    names = ['m1_share', 'm2_share']
    if 'opening_dpd' in df:
        names.append('m1_to_m2plus_rate')
        if {'opening_overdue_amount', 'recovered_opening_overdue_amount'} <= set(df):
            names.append('m2_recovery_rate')
    return names


def inspect_dataset(df):
    # 不发送原始账户编号、原始文件或逐行记录。
    return {'rows': len(df), 'months': sorted(df['month'].unique().tolist()),
            'metrics': {k: METRICS[k] for k in available_metrics(df)},
            'channels': sorted(df['channel'].unique().tolist())[:30] if 'channel' in df else [],
            'regions': sorted(df['region'].unique().tolist())[:30] if 'region' in df else [],
            'definitions': 'M1=DPD1—30，M2=31—60；M2+=31及以上。回收率采用固定月初M2客群、对应月初欠款口径。',
            'limitations': '仅上传数据覆盖范围；不是客户级预测、因果分析或生产催收系统。'}


def query_metrics(df, params):
    q = Query.model_validate(params)
    if q.metric not in available_metrics(df):
        raise ValueError('缺少该指标所需字段。')
    if q.group_by not in df:
        raise ValueError('当前数据没有此分组维度。')
    selected = sorted(df['month'].unique())[-3:] if q.months is None else q.months
    if not selected or not set(selected) <= set(df['month']):
        raise ValueError('月份不存在或未选择月份。')
    part = df[df['month'].isin(selected)].copy()
    for key in ['channel', 'region']:
        value = getattr(q, key)
        if value is not None:
            if key not in df or value not in set(df[key]):
                raise ValueError(f'{key} 筛选值不存在。')
            part = part[part[key].eq(value)]
    if part.empty:
        raise ValueError('该筛选范围没有数据。')
    if part[q.group_by].nunique() > 30:
        raise ValueError('起步版最多展示30个分组，请先缩小范围。')
    records = []
    for label, g in part.groupby(q.group_by, sort=True):
        if q.metric in ['m1_share', 'm2_share']:
            low, high = (1, 30) if q.metric == 'm1_share' else (31, 60)
            n = float(g['closing_dpd'].between(low, high).sum())
            d = float(len(g))
        elif q.metric == 'm1_to_m2plus_rate':
            cohort = g[g['opening_dpd'].between(1, 30)]
            n, d = float(cohort['closing_dpd'].ge(31).sum()), float(len(cohort))
        else:
            cohort = g[g['opening_dpd'].between(31, 60)]
            n = float(cohort['recovered_opening_overdue_amount'].sum())
            d = float(cohort['opening_overdue_amount'].sum())
        records.append({'分组': str(label), '分子': n, '分母': d,
                        '比例': n / d if d else None, '记录数': len(g)})
    return {'metric': q.metric, 'metric_name': METRICS[q.metric],
            'params': q.model_dump(), 'months': list(selected), 'rows': records,
            'note': '比例未定义时为空。跨月按渠道/地区汇总的账户类指标采用账户—月份记录数，不是跨月去重客户数。'}


def compare_channels(df, params):
    q = Query.model_validate(params)
    if 'channel' not in df:
        raise ValueError('缺少渠道字段。')
    ms = sorted(df['month'].unique())[-2:] if q.months is None else sorted(q.months)
    if len(ms) != 2:
        raise ValueError('渠道变化比较需要恰好两个可用月份。')
    outputs = []
    for month in ms:
        p = q.model_dump()
        p.update(months=[month], group_by='channel', chart_type='bar')
        outputs.append({r['分组']: r for r in query_metrics(df, p)['rows']})
    rows = []
    for channel in sorted(set(outputs[0]) | set(outputs[1])):
        before, after = outputs[0].get(channel), outputs[1].get(channel)
        a = None if before is None else before['比例']
        b = None if after is None else after['比例']
        delta = None if a is None or b is None else b - a
        rows.append({'渠道': channel, '前期比例': a, '本期比例': b,
                     '变化': delta, '前期分母': None if before is None else before['分母'],
                     '本期分母': None if after is None else after['分母']})
    rows.sort(key=lambda r: (r['变化'] is not None, r['变化'] or 0), reverse=True)
    return {'metric': q.metric, 'metric_name': METRICS[q.metric],
            'months': ms, 'rows': rows, 'note': '变化为比例差；乘100后为百分点。缺失组不补0。'}


def safe_csv(frame):
    out = frame.copy()
    for col in out.select_dtypes(include=['object', 'string']).columns:
        out[col] = out[col].map(lambda v: "'" + v if isinstance(v, str)
                               and re.match(r'^\s*[=+@\-]', v) else v)
    return out.to_csv(index=False).encode('utf-8-sig')
