"""Presentation only. Keep Plotly coordinates and the source table in original units."""
from math import ceil, floor, isfinite, log10
import re

from plotly.colors import sample_colorscale


PALETTES = {
    "默认": (),
    "中国传统": ("#205B59", "#398078", "#CDA660", "#C75439", "#912D32"),
    "液态玻璃": ("#332B68", "#744BE8", "#AE8CFF", "#518AFF", "#61DAFF"),
    "朝霞晚霞": ("#633879", "#A54878", "#E45864", "#F78250", "#F6B342"),
    "天空海洋": ("#8BD9F7", "#49B6EA", "#2388D9", "#1750AA", "#12346E"),
}
UNITS = {"原值": 1, "千": 1_000, "万": 10_000, "百万": 1_000_000, "亿": 100_000_000}
PREFIX = "skill_option_chart_"
DISPLAY_UNITS = ["自动", *UNITS]


def format_request(text, current, owner, online):
    """A format-only instruction cannot authorize a chart or change chart parameters."""
    if re.search(r"为什么|怎么|什么|能否|是否|不要改|不改|[？?]", text):
        return {}
    changes = {}
    for part in re.split(r"[，,。；;、]", text):
        value = re.search(r"(?:单位(?:是|为|改为|用|改成|换成)?|用|按|改为|改成|换成|以|切换到|^)(原始值|原值|百万|千|万|亿|自动)(?:元|户|笔)?(?:为单位|显示|计|$)",part.strip())
        if value:
            changes["unit"] = value[1].replace("原始值","原值")
        places = re.search(r"([0-9]+|[零一二两三四五六七八九十])\s*位(?:小数)?",part)
        if places and re.search("小数|保留|百分|占比|率",part):
            raw = places[1].replace("两","二")
            n = int(raw) if raw.isdigit() else "零一二三四五六七八九十".index(raw)
            if n not in range(5):
                raise ValueError("小数位请在 0 到 4 之间选择")
            key = "percent_digits" if re.search("百分|比例|占比|率|%",part) and "非百分" not in part else "digits"
            changes[key] = n
    if changes or not online:
        return changes
    from provider import request_json
    from .data import redact
    answer = request_json(
        "仅解释显示格式调整。返回 JSON 对象，仅含用户明确要修改的 unit、percent_digits（百分比小数位）、"
        "digits（其他数值小数位）。位数必须为0到4的整数。提问、含糊或非调整请求返回空对象。",
        {"请求":redact(text,limit=500),"可选单位":DISPLAY_UNITS,
         "当前":{k:current[k] for k in ("unit","digits","percent_digits")}},
        "chart-format-v1",session_id=owner)
    if (not isinstance(answer,dict) or answer.keys()-{"unit","digits","percent_digits"}
            or answer.get("unit","自动") not in DISPLAY_UNITS
            or any(type(v) is not int or v not in range(5) for k,v in answer.items() if k!="unit")):
        raise ValueError("无法识别显示格式，请在卡片中选择")
    return answer


def palette(style):
    if style["theme"] != "自定义":
        return PALETTES[style["theme"]]
    colors = (style["primary"], style["accent"])
    if not all(re.fullmatch(r"#[0-9a-fA-F]{6}", value) for value in colors):
        raise ValueError("请使用六位十六进制颜色。")
    return colors


def controls(saved):
    import streamlit as st
    state = st.session_state
    with st.popover("图表样式", icon=":material/palette:"):
        theme = st.selectbox("配色风格", [*PALETTES, "自定义"], key=PREFIX+"theme", persist_state="session")
        if theme == "自定义":
            a, b = st.columns(2)
            a.color_picker("主色", "#2657A6", key=PREFIX+"primary", persist_state="session")
            b.color_picker("辅助色", "#E17746", key=PREFIX+"accent", persist_state="session")
        colors = palette(settings(state))
        if colors:
            st.html('<div aria-hidden="true" style="height:12px;border-radius:6px;background:linear-gradient(90deg,'
                    + ",".join(colors) + ')"></div>')
        st.radio("数值标签", ["默认","显示","隐藏"], horizontal=True,
                 key=PREFIX+"labels", persist_state="session")
        a,b = st.columns(2)
        state.setdefault(PREFIX+"percent_digits", 2)
        a.selectbox("百分比小数位", range(5), key=PREFIX+"percent_digits", persist_state="session")
        b.selectbox("其他数值小数位", range(5), index=0, key=PREFIX+"digits", persist_state="session")
        st.caption("仅调整图上显示，原始数值见绘图数据表。")
        if saved:
            return st.button("应用到当前图", key="apply_chart_style", type="primary")
    return False


def settings(state):
    defaults = dict(theme="默认", labels="默认", unit="自动", percent_digits=2, digits=0, primary="#2657A6", accent="#E17746")
    return {key: state.get(PREFIX+key, value) for key,value in defaults.items()}


def _numbers(values, unit, percent=False, fraction=False, include_zero=False, digits=0):
    finite = [float(v) for v in values if v is not None and isfinite(float(v))]
    peak = max(map(abs, finite), default=0)
    if unit == "自动":
        unit = next((name for name, size in reversed(UNITS.items()) if peak >= size), "原值")
    factor = (0.01 if fraction else 1) if percent else UNITS[unit]
    suffix = "%" if percent else (unit if factor != 1 else "")

    def fmt(v):
        if v is None or not isfinite(float(v)):
            return ""
        n = float(v)/factor
        return f"{n:,.{digits}f}" + suffix

    pattern = f".{digits}%" if fraction else f",.{digits}f"
    ticks = dict(tickformat=pattern)
    if percent and not fraction:
        ticks["ticksuffix"] = "%"
    if finite and suffix and not percent:
        lo, hi = min(finite), max(finite)
        # Tick labels and plotted coordinates use different units, including on dual axes.
        if include_zero or lo == hi:
            lo, hi = min(0, lo), max(0, hi)
        if hi > lo:
            rough = (hi-lo)/5
            base = 10 ** floor(log10(rough))
            step = next((k for k in (1,2,2.5,5,10) if k*base >= rough),10)*base
            vals = [i*step for i in range(floor(lo/step),ceil(hi/step)+1)]
            texts = [fmt(v) for v in vals]
            if len(set(texts)) < len(vals):
                unique = dict(zip(reversed(texts),reversed(vals)))
                texts = list(reversed(unique))
                vals = [unique[t] for t in texts]
            ticks = dict(tickmode="array", tickvals=vals, ticktext=texts)
    return fmt, ticks


def apply_style(plot, params, style):
    fig = plot["fig"]
    colors = palette(style)
    dark = style["theme"] == "液态玻璃"
    labels, unit = style["labels"], style["unit"]
    mob = params.get("dimension") == "MOB"
    digits, pct = style.get("digits",0), style.get("percent_digits",2)
    if any(type(n) is not int or n not in range(5) for n in (digits,pct)):
        raise ValueError("小数位请在 0 到 4 之间选择。")
    if dark:
        fig.update_layout(paper_bgcolor="#0D1025", plot_bgcolor="#171935", font_color="#EDF1FF",
                          hoverlabel=dict(bgcolor="#232750",font_color="#FFFFFF"))
        fig.update_xaxes(gridcolor="#303554",zerolinecolor="#444970")
        fig.update_yaxes(gridcolor="#303554",zerolinecolor="#444970")
    if colors:
        fig.update_layout(colorway=list(colors))
    for i, trace in enumerate(fig.data):
        if trace.type == "heatmap":
            if colors:
                trace.colorscale = list(colors)
            values = [v for row in trace.z for v in row]
            percent = str(trace.y[0]).endswith("(%)")
            fmt,ticks = _numbers(values,unit,percent=percent,digits=pct if percent else digits)
            trace.hovertemplate = "%{x} · %{y} · %{text}<extra></extra>"
            trace.colorbar.update(**ticks)
            trace.text = [[fmt(v) for v in row] for row in trace.z]
            trace.texttemplate = None if labels=="隐藏" else "%{text}"
            continue
        pie = trace.type == "pie"
        values = trace.values if pie else trace.y
        if colors:
            ramp = sample_colorscale(list(colors), max(2,len(values)))[:len(values)]
            if pie:
                trace.marker.colors = ramp
            elif params.get("color_by"):
                trace.marker.colorscale = list(colors)
            elif trace.type == "bar":
                trace.marker.color = ramp if len(fig.data)==1 else sample_colorscale(
                    list(colors[:max(2,len(colors)-1)]),max(2,len(values)))[:len(values)]
                if dark:
                    trace.marker.update(opacity=.86, line=dict(width=1,color="#BABEFF"))
            else:
                color = colors[1 if dark and len(colors)>2 else 0] if i==0 else colors[-1]
                if mob:
                    color = sample_colorscale(list(colors),[i/max(1,len(fig.data)-1)])[0]
                elif style["theme"]=="天空海洋" and not i:
                    color = colors[2]
                trace.line.color = color
                trace.marker.color = color if mob or len(fig.data)>1 else ramp
        if pie:
            trace.hovertemplate = "%{label} · %{value:,."+str(digits)+"f} · %{percent:."+str(pct)+"%}<extra></extra>"
            if labels == "显示":
                fmt,_ = _numbers(values,unit,digits=digits)
                trace.text = [fmt(v) for v in values]
                trace.textinfo = "label+text"
                trace.texttemplate = "%{label}<br>%{text} · %{percent:."+str(pct)+"%}"
            elif labels == "隐藏":
                trace.textinfo = "label"
            else:
                trace.texttemplate = "%{label}<br>%{percent:."+str(pct)+"%}"
            continue
        axis = fig.layout.yaxis2 if trace.yaxis=="y2" else fig.layout.yaxis
        percent = mob or (axis.title.text or "").endswith("(%)")
        fmt,ticks = _numbers(values,unit,percent,mob,trace.type=="bar" or params["type"]=="area",
                             pct if percent else digits)
        axis.update(**ticks)
        trace.yhoverformat = f".{pct}%" if mob else f",.{pct if percent else digits}f"
        if not i and fig.layout.xaxis.type == "linear" and not mob:
            xpercent = (fig.layout.xaxis.title.text or "").endswith("(%)")
            _, xticks = _numbers(trace.x, unit, xpercent, digits=pct if xpercent else digits)
            trace.xhoverformat = f",.{pct if xpercent else digits}f"
            fig.layout.xaxis.update(**xticks)
        if labels == "默认":
            continue
        if trace.text is not None:
            trace.hovertext = trace.text
            trace.hoverinfo = "x+y+text+name"
        trace.text = [fmt(v) for v in values] if labels=="显示" else None
        if trace.type == "bar":
            trace.textposition = "outside" if labels=="显示" else "none"
        elif labels=="显示":
            trace.mode += "+text"
            trace.textposition = "bottom center" if trace.yaxis=="y2" else "top center"
        if labels=="显示":
            trace.cliponaxis = False
            fig.update_layout(margin_t=55,margin_b=50)
    return plot
