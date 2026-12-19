"""Shared source disclosure for all three knowledge-assisted UI entry points."""
import streamlit as st

from .knowledge_catalog import CATEGORIES


def render_knowledge(context, used_sources=None):
    if not context:
        return
    docs = context.get("evidence", [])
    if not docs:
        return
    if used_sources:
        cited = [doc for doc in docs if doc["id"] in used_sources]
        if cited:
            docs = cited
    with st.expander("参考依据 · " + docs[0]["title"] if len(docs) == 1 else "查看参考资料"):
        st.caption("知识版本 " + context["knowledge_version"] + " · " + context["retrieval"])
        for doc in docs:
            used = " · 本次引用" if used_sources and doc["id"] in used_sources else ""
            st.markdown("**" + doc["title"] + "**")
            st.text(doc["text"])
            st.caption(CATEGORIES[doc["category"]] + " · " + doc["version"] + " · " + doc["id"] + used)
            st.caption("来源：" + doc["source"])
