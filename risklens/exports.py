"""All exports share the same approved result objects."""
import io, json, html
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px
from .metrics import RATES

def summary(ws,owner):
    ws.approved_frame(owner)
    lines=["# RiskLens 分析摘要",f"数据版本：{ws.content_hash[:12]}",f"批准文件：{ws.artifact_id}",
           f"看板来源：{getattr(ws,'plan_source','尚未生成')}",f"筛选：{json.dumps(ws.filters,ensure_ascii=False)}",""]
    for item in ws.cards:
        r=item["result"];lines += ["## "+r["metric_name"],"月份："+", ".join(r["months"])]
        for row in r["rows"][:10]:
            lines.append("- "+json.dumps(row,ensure_ascii=False,allow_nan=False))
        lines += ["注意："+r["note"]]+["- "+w for w in r["warnings"]]
    lines += ["","结论仅描述上传数据；原因需业务验证，不构成预测或因果结论。"]
    return "\n".join(lines)
def figure(result,chart):
    df=pd.DataFrame(result["rows"])
    if df.empty or chart in ["table","kpi"]:return None
    if result["metric"]=="migration_matrix":
        buckets=["正常","M1","M2","M3","M4+","Unknown"]
        mat=df.pivot_table(index="from_bucket",columns="to_bucket",values="value",aggfunc="sum",fill_value=0)
        mat=mat.reindex(index=[b for b in buckets if b in mat.index],columns=buckets,fill_value=0)
        return go.Figure(go.Heatmap(z=mat.values,x=list(mat.columns),y=list(mat.index),colorscale="Blues",zmin=0,zmax=1,hovertemplate="%{y} → %{x}: %{z:.1%}<extra></extra>"))
    if "group" not in df or chart in ["table","kpi"]:return None
    if chart=="line":fig=px.line(df,x="group",y="value",markers=True)
    else:fig=px.bar(df,x="group",y="value",text_auto=".2f")
    fig.update_layout(xaxis_title="",yaxis_title=result["unit"],margin=dict(t=15,b=20,l=15,r=15),height=330)
    if result["metric"] in RATES:fig.update_yaxes(tickformat=".1%")
    return fig
def excel(ws,owner,corrected=False):
    ws._owner(owner)
    frame=ws.approved_frame(owner) if ws.receipt else ws.candidate
    if frame is None:raise ValueError("没有文件")
    if not corrected:ws.approved_frame(owner)
    buf=io.BytesIO()
    def safe(df):
        out=df.copy()
        for c in out.select_dtypes(include=["object","string"]):
            out[c]=out[c].map(lambda v:"'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v)
        return out
    # pandas supports BytesIO; its WriteExcelBuffer protocol misstates truncate's positional-only signature.
    with pd.ExcelWriter(buf,engine="openpyxl") as writer:  # ty: ignore[invalid-argument-type]
        if corrected:safe(frame).to_excel(writer,sheet_name="修正版",index=False)
        else:
            for i,item in enumerate(ws.cards):safe(pd.DataFrame(item["result"]["rows"])).to_excel(writer,sheet_name=f"结果{i+1}",index=False)
            pd.DataFrame([{"artifact_id":ws.artifact_id,"data_version":ws.content_hash,"approved_at":ws.receipt.approved_at}]).to_excel(writer,sheet_name="版本与批准",index=False)
        safe(pd.DataFrame(ws.report["changes"])).to_excel(writer,sheet_name="字段与修正",index=False)
        pd.DataFrame([{"字段":c,"缺失":n} for c,n in ws.report["missing"].items()]).to_excel(writer,sheet_name="质量报告",index=False)
    return buf.getvalue()
def snapshot(ws,owner):
    ws.approved_frame(owner)
    if ws.portfolio is not None:
        from .portfolio_view import offline
        if ws.portfolio_html is None:
            ws.portfolio_html = offline(ws.portfolio, ws.content_hash, ws.artifact_id)
        return ws.portfolio_html
    from plotly.offline import get_plotlyjs
    sections=[]
    for i,item in enumerate(ws.cards):
        r=item["result"];card=item["card"];fig=figure(r,card["chart_type"]);graph=""
        if fig:
            fig.update_layout(template="plotly_white",paper_bgcolor="rgba(0,0,0,0)",plot_bgcolor="rgba(0,0,0,0)")
            payload=fig.to_json().replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")
            graph=f'<div id="chart{i}"></div><script>const f{i}={payload};Plotly.newPlot("chart{i}",f{i}.data,f{i}.layout,{{responsive:true,displaylogo:false,toImageButtonOptions:{{format:"png"}}}});</script>'
        elif card["chart_type"]=="kpi":
            value=(r["rows"][-1] if r["rows"] else {}).get("value")
            text="未定义" if value is None else (f"{value:.1%}" if r["metric"] in RATES else f"{value:,.2f}".rstrip("0").rstrip("."))
            graph='<div class="kpi">'+html.escape(text)+'</div>'
        table=pd.DataFrame(r["rows"]).to_html(index=False,escape=True)
        evidence=table if card["chart_type"]=="table" else '<details><summary>查看结果与依据</summary>'+table+'</details>'
        sections.append(f'<section class="span-{card["span"]}"><h2>'+html.escape(r["metric_name"])+"</h2><p>"+
                        html.escape(card.get("explanation", ""))+"</p>"+graph+evidence+"<p class=note>"+html.escape(r["note"])+"</p></section>")
    title=html.escape(ws.dashboard_plan.title)
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>'+title+' · RiskLens</title><style>'
        'body{font-family:Segoe UI,Arial,"Microsoft YaHei",sans-serif;margin:0;background:#f6f7f8;color:#202126}main{max-width:1400px;margin:0 auto;padding:32px}'
        'header{padding:16px 0 28px}.brand{color:#0f766e;font-weight:750;letter-spacing:1px}.grid{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:20px}'
        'section{padding:24px;border:1px solid #d1d2d6;border-radius:18px;background:#fff;overflow:auto}.span-6{grid-column:span 6}.span-12{grid-column:span 12}'
        'h1{font-size:32px}h2{font-size:19px;margin:0 0 10px}.kpi{font-size:44px;font-weight:750;margin:24px 0}p,.note{line-height:1.65}.note{font-size:12px;color:#555d68}'
        'table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #ddd;padding:9px;text-align:left}details{margin-top:12px}'
        '@media(max-width:760px){main{padding:16px}.span-6{grid-column:span 12}}'
        '</style><script>'+get_plotlyjs()+'</script></head><body><main><header><div class=brand>RISKLENS / DATA TO INSIGHT</div><h1>'+title+'</h1><p>'+
        html.escape(ws.dashboard_plan.description or "依据已批准数据生成的分析看板。")+'</p><p class=note>数据版本 '+html.escape(ws.content_hash[:12])+
        ' · 批准文件 '+html.escape(ws.artifact_id)+' · '+html.escape(ws.plan_source)+'</p></header><div class=grid>'+"".join(sections)+'</div></main></body></html>').encode("utf-8")
