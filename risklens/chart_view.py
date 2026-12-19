"""Independent chart workspace. Its state is scoped to the approved artifact."""
import streamlit as st

from .chart_tools import TYPES, html_plot, run_chart, standalone


def draw(plot, key):
    st.text(plot["title"])
    st.plotly_chart(plot["fig"],key=key,theme=None,width="stretch",
                    alt=f"比较{plot['title']}，共 {len(plot['data'])} 组，详细数值见下表。")


def enqueue(action):
    options = st.session_state
    kind = options.get("skill_option_chart_kind")
    dim = options.get("skill_option_chart_dim")
    metrics = options.get("skill_option_chart_metrics",[])
    parts = (["按"+dim] if dim else []) + (["指标为"+"、".join(metrics)] if metrics else [])
    if action == "recommend":
        parts.append("请推荐两种合适的统计图和指标搭配，先不要绘制。")
    else:
        parts.append("请绘制"+(TYPES[kind] if kind else "合适的统计图")+"，未指定的参数请自动选择。")
    options.queued_prompt = "，".join(parts)


def panel(ws, owner):
    from .ui import configured
    meta, _ = standalone(ws.approved_frame(owner))
    st.caption("先选图型，让模型搭配指标；也可以先选数据，听取建议后再画。下方对话框可继续调整月份、维度、颜色和气泡大小。")
    with st.container(horizontal=True):
        st.selectbox("图表类型",list(TYPES),index=None,placeholder="模型自动选择",format_func=TYPES.get,
                     key="skill_option_chart_kind")
        st.selectbox("分析维度",meta["dimension"],index=None,placeholder="模型自动选择",
                     key="skill_option_chart_dim")
    st.multiselect("关注指标",meta["metrics"],placeholder="可不选，也可直接在对话框描述",
                   key="skill_option_chart_metrics")
    if not configured():
        st.info("请先配置大模型 API，才能使用对话推荐和自动绘图。")
    with st.container(horizontal=True):
        st.button("生成统计图",key="chart_generate",type="primary",on_click=enqueue,args=("generate",))
        st.button("推荐图型和指标",key="chart_recommend",on_click=enqueue,args=("recommend",))
    saved = st.session_state.get("skill_outputs",{}).get("chart")
    if saved and saved["artifact"] == ws.artifact_id:
        plot = saved["plot"]
        draw(plot,"standalone_chart")
        with st.expander("查看绘图数据"):
            st.dataframe(plot["data"], hide_index=True,alt=plot["title"]+"的分组值")
        st.download_button("下载交互图 HTML",saved["files"]["统计图.html"],"统计图.html",
                           "text/html",on_click="ignore",key="chart_download")


def respond(ws, owner, text, progress=None):
    from provider import request
    from .ui import message, configured
    from .usage import QuotaError
    if not configured():
        message("assistant","请先配置大模型 API。当前图表未变。")
        return
    saved = st.session_state.get("skill_outputs",{}).get("chart",{})
    current = saved.get("params") if saved.get("artifact")==ws.artifact_id else None
    history = [{"role":m["role"],"content":m["text"]} for m in st.session_state.chat_display[:-1]
               if m.get("chart_version")==ws.artifact_id]
    st.session_state.chat_display[-1]["chart_version"] = ws.artifact_id
    preferred = {k:st.session_state.get("skill_option_chart_"+k) for k in ("kind","dim","metrics")}
    try:
        reply = run_chart(ws,owner,text,history,
                          lambda messages,tools,timeout:request(messages,tools,timeout,session_id=owner),
                          current=current,preferred=preferred,progress=progress)
        result = reply.pop("chart",None)
        if result:
            title = result["plot"]["title"]
            page = '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>统计图</title>' + html_plot(result["plot"]) + "</html>"
            result.update(artifact=ws.artifact_id,title="统计绘图",scope=title,files={"统计图.html":page.encode()})
            st.session_state.setdefault("skill_outputs",{})["chart"] = result
        message("assistant",chart_version=ws.artifact_id,**reply)
    except (QuotaError,ValueError) as exc:
        message("assistant",str(exc)+"。原图保持不变。")
    except Exception as exc:
        message("assistant",f"绘图请求未完成（{type(exc).__name__}），原图保持不变。")
